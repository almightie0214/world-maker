"""Muse MCP 도구(/mcp)와 muse 토큰 제한, session.start의 GPU 경주."""

from __future__ import annotations

import json
import threading
import time
from types import SimpleNamespace

import pytest

from world_maker import colabcli
from world_maker.kinds import session


@pytest.fixture
def muse(api):
    api.tokens["muse"] = api.world.config.token("muse")
    # create_app이 토큰을 시작 때 읽으므로 muse 토큰이 생긴 뒤 다시 만든다.
    from conftest import Api
    fresh = Api(api.world)
    fresh.tokens["muse"] = api.tokens["muse"]
    return fresh


def rpc(api, method, params=None, role="muse", mid=1):
    r = api("POST", "/mcp", role=role, json={"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}})
    assert r.status_code == 200, r.text
    return r.json()


def tool(api, name, **args):
    result = rpc(api, "tools/call", {"name": name, "arguments": args})["result"]
    text = result["content"][0]["text"]
    return (json.loads(text) if not result["isError"] else text), result["isError"]


def test_handshake_and_tool_list(muse):
    init = rpc(muse, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}})
    assert init["result"]["capabilities"] == {"tools": {}}
    note = muse("POST", "/mcp", role="muse", json={"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert note.status_code == 202
    names = [t["name"] for t in rpc(muse, "tools/list")["result"]["tools"]]
    assert names == ["status", "catalog", "generate", "write_prompt", "make_character", "video_storyboard", "video_stills",
                     "video_render",
                     "wait", "cancel"]
    assert rpc(muse, "nope")["error"]["code"] == -32601


def test_muse_token_reads_and_uses_tools_only(muse):
    assert muse("GET", "/state", role="muse").status_code == 200
    assert muse("GET", "/me", role="muse").json() == {"role": "muse"}
    for method, path, body in [("POST", "/jobs", {"kind": "session.start", "params": {}}),
                               ("POST", "/sessions/x/stop", None), ("PUT", "/settings", {})]:
        assert muse(method, path, role="muse", json=body).status_code == 403
    assert muse("POST", "/inputs", role="muse", files={"file": ("a.png", b"\x89PNG\r\n\x1a\n")}).status_code == 201
    assert muse("POST", "/mcp", role="runtime", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 403


def test_generate_seeds_then_wait_returns_verified_files(muse):
    muse.add_session()
    out, err = tool(muse, "generate", workflow="krea-txt2img", values={"prompt": "a lighthouse"}, seeds=[1, 2])
    assert not err and len(out["jobs"]) == 2
    seeds = [muse.world.jobs.get(j)["params"]["values"]["seed"] for j in out["jobs"]]
    assert seeds == [1, 2] and {muse.world.jobs.get(j)["created_by"] for j in out["jobs"]} == {"agent"}
    pending, _ = tool(muse, "wait", jobs=out["jobs"], timeout=0)
    assert pending["done"] is False
    muse.run_all()
    done, _ = tool(muse, "wait", jobs=out["jobs"], timeout=0)
    assert done["done"] is True
    for view in done["jobs"]:
        assert view["state"] == "succeeded" and view["outputs"][0]["verified"] is True
        assert muse("GET", view["outputs"][0]["url"], role="muse").status_code == 200


def test_generate_rejection_rolls_back_the_batch(muse):
    text, err = tool(muse, "generate", workflow="krea-txt2img", values={"prompt": "x"}, seeds=[1, "bad"])
    assert err and text.startswith("거절:")
    assert [j["state"] for j in muse.world.jobs.all()] == ["cancelled"]
    text, err = tool(muse, "generate", workflow="krea-txt2img", seeds=[1], axis="seed", arms=[1, 2])
    assert err


def test_status_reports_recent_failure(muse):
    jid = muse.world.submit("gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}}, "agent")["id"]
    muse.world.jobs.update(jid, state="failed", error="ComfyUI GET /view: 300초 안에 끝나지 않음")
    out, _ = tool(muse, "status")
    assert out["recent_failed"][0] == {"id": jid, "kind": "gen.image",
                                       "error": "ComfyUI GET /view: 300초 안에 끝나지 않음",
                                       "at": muse.world.jobs.get(jid)["updated_at"]}


# ---------- GPU 경주 ----------

@pytest.fixture
def race_ctx(world, monkeypatch):
    monkeypatch.setenv("TS_AUTHKEY", "tskey-test")
    world.race_grace = 0.0
    logs = []
    ctx = SimpleNamespace(world=world, log=logs.append, check_cancel=lambda: None, logs=logs,
                          checkpoint=lambda **kw: None)
    return ctx


def runner(outcomes: dict[str, object]):
    """outcomes: GPU → 0/1 종료 코드, 또는 기다렸다 0을 돌려줄 threading.Event."""
    calls, lock = [], threading.Lock()

    def run(argv):
        verb, name = argv[3], argv[argv.index("-s") + 1]
        with lock:
            calls.append((verb, name))
        if verb == "new":
            out = outcomes[argv[argv.index("--gpu") + 1]]
            if isinstance(out, threading.Event):
                out.wait(5)
                return 0
            return out
        return 0
    return run, calls


def stopped(calls):
    return sorted(n.rsplit("-", 1)[1] for v, n in calls if v == "stop")


def test_race_keeps_highest_caught_and_releases_the_rest(race_ctx):
    race_ctx.world.race_grace = 30.0  # 셋 다 곧 끝나므로 '모두 끝남'에서 결정된다 — 순서에 흔들리지 않게
    all_started = threading.Barrier(3)
    raw_run, calls = runner({"H100": 1, "G4": 0, "A100": 0})

    def synced_run(argv):
        if argv[3] == "new":
            all_started.wait(timeout=5)
        return raw_run(argv)

    assert session._race(race_ctx, "wm-x", ["H100", "G4", "A100"], synced_run, sets=1) == ("G4", "wm-x-g4")
    assert sorted(n for v, n in calls if v == "new") == ["wm-x-a100", "wm-x-g4", "wm-x-h100"]
    assert stopped(calls) == ["a100", "h100"]


def test_race_all_fail_releases_all(race_ctx):
    run, calls = runner({"H100": 1, "G4": 1, "A100": 1})
    assert session._race(race_ctx, "wm-x", ["H100", "G4", "A100"], run, sets=1) is None
    assert stopped(calls) == ["a100", "g4", "h100"]


def test_race_top_choice_decides_without_waiting(race_ctx):
    slow = threading.Event()
    run, calls = runner({"H100": 0, "G4": slow, "A100": 1})
    race_ctx.world.race_grace = 30.0  # 1순위가 잡혔으니 G4를 기다리지 않는다
    try:
        start = time.monotonic()
        assert session._race(race_ctx, "wm-x", ["H100", "G4", "A100"], run, sets=1)[0] == "H100"
        assert time.monotonic() - start < 5
    finally:
        slow.set()


def test_race_lower_choice_waits_for_pending_higher(race_ctx):
    late = threading.Event()
    run, calls = runner({"H100": late, "G4": 0, "A100": 1})
    race_ctx.world.race_grace = 30.0
    threading.Timer(0.3, late.set).start()  # 기다리는 동안 H100이 잡힌다
    assert session._race(race_ctx, "wm-x", ["H100", "G4", "A100"], run, sets=1)[0] == "H100"
    for _ in range(100):
        if "g4" in stopped(calls):
            break
        threading.Event().wait(0.05)
    assert "g4" in stopped(calls)


def test_race_late_runtime_is_released_when_it_arrives(race_ctx):
    late = threading.Event()
    run, calls = runner({"H100": late, "G4": 1, "A100": 0})
    race_ctx.world.race_grace = 0.0  # A100이 잡히는 즉시 결정, H100은 아직 colab new 중
    assert session._race(race_ctx, "wm-x", ["H100", "G4", "A100"], run, sets=1)[0] == "A100"
    assert "h100" not in stopped(calls)  # 아직 colab new 중 — 죽이지 않는다
    late.set()
    for _ in range(100):
        if stopped(calls) == ["g4", "h100"]:
            break
        threading.Event().wait(0.05)
    assert stopped(calls) == ["g4", "h100"]


def test_race_names_keep_first_set_name_for_old_recovery():
    # 재개 해제는 race_sets로 모든 세트 이름을 다시 만든다. 첫 세트는 예전 이름 그대로다.
    assert session.race_names("wm-x", ["H100", "G4"], 2) == ["wm-x-h100", "wm-x-g4", "wm-x-1-h100", "wm-x-1-g4"]


def test_race_overlaps_next_set_before_previous_ends(race_ctx):
    """A세트가 colab new 중이어도 gpu_retry_wait 뒤 B세트를 보낸다. B가 잡으면 A는 끝나는 대로 해제한다."""
    hold, calls, lock = threading.Event(), [], threading.Lock()

    def run(argv):
        verb, name = argv[3], argv[argv.index("-s") + 1]
        with lock:
            calls.append((verb, name))
        if verb != "new":
            return 0
        if name.startswith("wm-x-1-"):
            return 0 if name.endswith("g4") else 1
        hold.wait(5)
        return 1
    race_ctx.world.gpu_retry_wait = 0.1
    try:
        assert session._race(race_ctx, "wm-x", ["H100", "G4"], run) == ("G4", "wm-x-1-g4")
        assert ("stop", "wm-x-h100") not in calls  # A세트는 아직 colab new 중 — 죽이지 않는다
    finally:
        hold.set()
    for _ in range(100):
        if {("stop", "wm-x-h100"), ("stop", "wm-x-g4")} <= set(calls):
            break
        threading.Event().wait(0.05)
    assert {("stop", "wm-x-h100"), ("stop", "wm-x-g4"), ("stop", "wm-x-1-h100")} <= set(calls)
    assert ("stop", "wm-x-1-g4") not in calls


def test_race_caps_sets_in_flight(race_ctx):
    hold = threading.Event()
    run, calls = runner({"H100": hold, "G4": hold})
    race_ctx.world.gpu_retry_wait = 0.01
    deadline = time.monotonic() + 0.5

    def check_cancel():
        if time.monotonic() > deadline:
            raise RuntimeError("cancelled")
    race_ctx.check_cancel = check_cancel
    try:
        with pytest.raises(RuntimeError):
            session._race(race_ctx, "wm-x", ["H100", "G4"], run)
        assert sum(1 for v, _ in calls if v == "new") == session.RACE_SETS * 2
    finally:
        hold.set()


def test_start_job_uses_winner_name_and_gpu(api, monkeypatch):
    monkeypatch.setenv("TS_AUTHKEY", "tskey-test")
    world = api.world
    world.gpu_race, world.race_grace = colabcli.RACE, 0.0
    world.app_url = "http://100.64.0.1:8765"
    usage = world.billing.usage
    monkeypatch.setattr(world.billing, "usage", lambda: {**usage(), "active_assignments": 0})
    calls = []

    def colab_run(argv, timeout=600):
        calls.append((argv[3], argv[argv.index("-s") + 1] if "-s" in argv else None))
        if argv[3] == "new":
            return (0 if argv[argv.index("--gpu") + 1] == "G4" else 1), ""
        return (1, "") if argv[3] == "ls" else (0, "")
    world.colab_run = colab_run

    class Proc:
        def poll(self):
            return None

        def kill(self):
            pass

    def spawn(argv, log_path):
        name = argv[argv.index("-s") + 1]
        calls.append(("exec", name))
        api("POST", "/sessions", role="runtime", json={
            "name": name, "gpu": "NVIDIA RTX PRO 6000 Blackwell Server Edition",
            "comfy_url": "http://100.64.0.9:8188", "sidecar_url": "http://100.64.0.9:8189",
            "sidecar_token": "t"})
        return Proc()
    world.colab_spawn = spawn
    jid = world.submit("session.start", {}, "agent")["id"]
    assert api.workers["provision"].run_once()
    job = world.jobs.get(jid)
    assert job["state"] == "succeeded", job["error"]
    name = colabcli.session_name(jid) + "-g4"
    assert job["result"] == {"session_id": job["session_id"], "gpu": "G4", "colab_session": name}
    assert {n for v, n in calls if v in ("upload", "exec")} == {name}
    assert world.sessions.get(job["session_id"])["host"] == name


def test_job_opened_start_races_only_gpus_that_fit(api, monkeypatch):
    """작업이 연 시작(fit)은 순위 중 작업을 돌릴 수 있는 GPU만 요청한다 — L4가 먼저 잡혀 못 쓰는 세션이 생기지 않게."""
    monkeypatch.setenv("TS_AUTHKEY", "tskey-test")
    world = api.world
    world.gpu_race, world.race_grace = ("L4", "G4", "H100"), 0.0
    world.app_url = "http://100.64.0.1:8765"
    usage = world.billing.usage
    monkeypatch.setattr(world.billing, "usage", lambda: {**usage(), "active_assignments": 0})
    asked = []

    def colab_run(argv, timeout=600):
        if argv[3] == "new":
            asked.append(argv[argv.index("--gpu") + 1])
            return (0 if asked[-1] == "G4" else 1), ""
        return (1, "") if argv[3] == "ls" else (0, "")
    world.colab_run = colab_run

    class Proc:
        def poll(self):
            return None

        def kill(self):
            pass

    def spawn(argv, log_path):
        api("POST", "/sessions", role="runtime", json={
            "name": argv[argv.index("-s") + 1], "gpu": "G4", "comfy_url": "http://100.64.0.9:8188",
            "sidecar_url": "http://100.64.0.9:8189", "sidecar_token": "t"})
        return Proc()
    world.colab_spawn = spawn
    jid = world.submit("session.start", {"gpu": "A100", "fit": True}, "agent")["id"]
    assert api.workers["provision"].run_once()
    job = world.jobs.get(jid)
    assert job["state"] == "succeeded", job["error"]
    assert sorted(asked) == ["G4", "H100"] and job["result"]["gpu"] == "G4"
    assert job["start_stage"]["gpus"] == ["G4"]

def test_wait_wakes_on_job_change_not_on_a_timer(muse):
    import time
    from world_maker import mcp
    world = muse.world
    job = world.jobs.create("video.render", {}, "agent", None)
    finisher = threading.Timer(0.2, lambda: world.jobs.update(job["id"], state="succeeded", result={}))
    finisher.start()
    t0 = time.monotonic()
    out = mcp.call(world, "wait", {"jobs": [job["id"]], "timeout": 30})
    assert out["done"] is True and time.monotonic() - t0 < 5
    assert out["jobs"][0]["error_code"] is None
