from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from world_maker import colabcli
from world_maker.config import Config

SECRET = "tskey-auth-SECRET"


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("TS_AUTHKEY", SECRET)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("WORLD_MAKER_COLAB_CLI", raising=False)
    return Config.load(tmp_path)


def recorder(fail: str | None = None):
    calls, uploaded = [], {}

    def run(argv):
        calls.append(argv)
        verb = argv[3]
        if verb == "upload":
            uploaded[argv[-1]] = open(argv[-2], encoding="utf-8").read()
        if verb == "exec":
            uploaded["script"] = open(argv[-1], encoding="ascii").read()
        return 1 if verb == fail else 0
    return run, calls, uploaded


def test_create_upload_order_and_secrets(cfg):
    run, calls, uploaded = recorder()
    name = colabcli.session_name("job_20261116_ABC123")
    colabcli.create(cfg, "L4", name, run)
    colabcli.upload(cfg, name, "http://100.64.0.1:8765", run)
    argv = colabcli.exec_argv(cfg, "L4", name, colabcli.delivery_mark())
    try:
        run(argv)
    finally:
        Path(argv[-1]).unlink()
    assert [c[3] for c in calls] == ["new", "upload", "upload", "exec"]
    assert calls[0][3:] == ["new", "-s", name, "--gpu", "L4"]
    assert calls[0][1:3] == ["--config", str(cfg.home / "colab-cli" / f"{name}.state.json")]
    assert SECRET not in json.dumps(calls) and SECRET not in uploaded["script"]
    env = json.loads(uploaded["/content/wm_env.json"])
    assert env == {"TS_AUTHKEY": SECRET, "WM_APP_URL": "http://100.64.0.1:8765",
                   "WM_APP_RUNTIME_TOKEN": cfg.token("runtime")}
    compile(uploaded["script"], "exec", "exec")
    assert not list(cfg.home.glob("*.env.json")) and not list(cfg.home.glob("tmp*.py"))


def test_up_submits_to_server_without_colab_new(cfg, monkeypatch, capsys):
    import httpx
    calls = []
    def server(req):
        calls.append(req)
        assert req.headers["authorization"] == f"Bearer {cfg.token('user')}"
        if req.method == "POST":
            assert json.loads(req.content) == {"kind": "session.start", "params": {"gpu": "L4"}}
            return httpx.Response(202, json={"id": "job-1", "state": "queued"})
        if req.url.path.endswith("/logs"):
            return httpx.Response(200, text="GPU 준비\n", headers={"X-Log-Offset": "12"})
        return httpx.Response(200, json={"id": "job-1", "state": "succeeded"})
    real_client = httpx.Client
    monkeypatch.setattr(colabcli.httpx, "Client", lambda **kw: real_client(**kw, transport=httpx.MockTransport(server)))
    monkeypatch.setattr(colabcli, "create", lambda *args: pytest.fail("터미널에서 colab new 금지"))
    assert colabcli.up(cfg, "L4", "http://127.0.0.1:8765") == 0
    assert [r.url.path for r in calls] == ["/jobs", "/jobs/job-1/logs", "/jobs/job-1"]
    assert "GPU 준비" in capsys.readouterr().out


def test_runner_reports_cli_failure_as_exit_code():
    code, out = colabcli.run_captured(["wm-no-such-colab-cli"])
    assert code != 0 and "실행하지 못했습니다" in out


@pytest.mark.parametrize("host, url, app_url", [
    ("100.64.0.1", "http://100.64.0.1:8765", "http://100.64.0.1:8765"),
    ("fd7a:115c:a1e0::1", "http://[fd7a:115c:a1e0::1]:8765", "http://[fd7a:115c:a1e0::1]:8765"),
    ("127.0.0.1", "http://127.0.0.1:8765", None), ("127.0.0.2", "http://127.0.0.2:8765", None),
    ("::1", "http://[::1]:8765", None),  # 루프백에만 열린 서버로는 런타임이 등록하러 올 수 없다
])
def test_server_urls(host, url, app_url):
    from world_maker.cli import server_urls
    assert server_urls(host, 8765) == (url, app_url)


def test_rejected_before_any_call(cfg, monkeypatch):
    run, calls, _ = recorder()
    with pytest.raises(ValueError):
        colabcli.create(cfg, "no-such", "wm-test", run)
    monkeypatch.delenv("TS_AUTHKEY", raising=False)
    with pytest.raises(ValueError):
        colabcli.create(cfg, "A100", "wm-test", run)
    assert calls == []
    (cfg.home / "ts_authkey.secret").write_text("tskey-from-file\n", encoding="utf-8")
    colabcli.create(cfg, "A100", "wm-test", run)
    assert calls[0][3:] == ["new", "-s", "wm-test", "--gpu", "A100"]


# ---------- session.start (에이전트가 API 로 띄우기) ----------

class FakeProc:
    def __init__(self, code=None):
        self.code, self.killed = code, False

    def poll(self):
        return self.code

    def kill(self):
        self.killed = True


@pytest.fixture
def start(api, monkeypatch, tmp_path):
    """가짜 exec도 생산 코드의 커널 스크립트를 실행해야 표식이 생긴다."""
    from world_maker.kinds import session
    from world_maker.worker import JobContext

    monkeypatch.setenv("TS_AUTHKEY", SECRET)
    root = tmp_path / "runtime"
    root.mkdir()
    monkeypatch.setenv("WM_ROOT", str(root))
    monkeypatch.setattr(sys, "path", list(sys.path))
    world = api.world
    world.app_url, world.start_timeout = "http://100.64.0.1:8765", 0
    api.calls, api.on_spawn, api.proc, api.raises = [], lambda: None, FakeProc(), None
    api.procs, api.proc_names, api.scripts, api.paths, api.marks, api.sent_marks = [], [], [], [], [], []
    delivery_mark = colabcli.delivery_mark

    def new_mark():
        mark = delivery_mark()
        api.sent_marks.append(mark)
        return mark
    monkeypatch.setattr(colabcli, "delivery_mark", new_mark)
    api.execute = lambda: True
    api.on_query, api.on_sleep = lambda: None, lambda: None
    api.new_failures, api.stop_code, api.upload_code = 0, 0, 0
    api.new_held = []
    api.query_code, api.queries, api.sleeps, api.clock = 0, [], [], [0.0]
    api.root = root

    def runtime_run(*, gpu, name, mark):
        assert (root / "wm_delivered" / mark).is_file()
        api.marks.append(mark)
    monkeypatch.setitem(sys.modules, "wm_runtime", SimpleNamespace(run=runtime_run))
    api.run_script = lambda index=-1: exec(compile(api.scripts[index], "kernel", "exec"), {})
    monkeypatch.setattr(session, "time", SimpleNamespace(monotonic=lambda: api.clock[0]))

    def sleep(ctx, seconds):
        api.sleeps.append(seconds)
        api.clock[0] += seconds
        api.on_sleep()
    monkeypatch.setattr(JobContext, "sleep", sleep)

    def colab_run(argv, timeout=600):
        api.calls.append(argv[3])
        if "-s" in argv:
            assert argv[argv.index("-s") + 1] == api.runtime_name()
        if argv[3] == api.raises:
            raise OSError("예상하지 못한 실패")
        if argv[3] == "new":
            api.new_held.append(world.held_runtimes())
            if api.new_failures:
                api.new_failures -= 1
                return 1, "GPU allocation refused"
        if argv[3] == "stop":
            return api.stop_code, ""
        if argv[3] == "upload":
            return api.upload_code, ""
        if argv[3] == "ls":
            assert argv[3:] == ["ls", "-s", api.runtime_name(), "/content/wm_delivered"]
            api.queries.append((api.clock[0], timeout))
            api.on_query()
            folder = root / "wm_delivered"
            return api.query_code, "\n".join(p.name for p in folder.iterdir()) if folder.exists() else ""
        return 0, ""
    world.colab_run = colab_run

    def spawn(argv, log_path):
        api.calls.append(argv[3])
        assert argv[argv.index("-s") + 1] == api.runtime_name()
        assert log_path.name == api.runtime_name() + ".log"
        if api.procs and api.proc_names[-1] == api.runtime_name():  # 같은 시작의 다시 보내기만 앞 exec 를 끝낸다
            assert api.procs[-1].killed or api.procs[-1].code is not None
        if api.paths:
            assert not api.paths[-1].exists()
        api.scripts.append(Path(argv[-1]).read_text(encoding="ascii"))
        api.paths.append(Path(argv[-1]))
        api.log_path = log_path
        proc = api.proc if not api.procs else FakeProc(code=api.proc.code)
        api.procs.append(proc)
        api.proc_names.append(api.runtime_name())
        if api.execute():
            api.run_script()
        api.on_spawn()
        return proc
    world.colab_spawn = spawn
    usage = world.billing.usage
    monkeypatch.setattr(world.billing, "usage", lambda: {**usage(), "active_assignments": 0})
    api.runtime_name = lambda: colabcli.session_name(next(j["id"] for j in world.jobs.all() if j["kind"] == "session.start" and j["state"] not in ("failed", "cancelled", "succeeded")))
    def add_session():
        return api("POST", "/sessions", role="runtime", json={
            "name": api.runtime_name(), "gpu": "NVIDIA A100-SXM4-40GB",
            "comfy_url": "http://100.64.0.9:8188", "sidecar_url": "http://100.64.0.9:8189", "sidecar_token": "test-sidecar-token"}).json()
    api.add_session = add_session
    return api


@pytest.fixture
def stage_trace(start, monkeypatch):
    """단계 저장마다 실제 job 이벤트 뒤 공개 GET과 디스크 기록을 함께 읽는다."""
    from datetime import datetime, timedelta, timezone
    from queue import Empty
    from world_maker.kinds import session

    ticks, trace = [], []

    def now():
        stamp = (datetime(2026, 11, 17, tzinfo=timezone.utc) + timedelta(seconds=len(ticks))).isoformat()
        ticks.append(stamp)
        return stamp
    monkeypatch.setattr(session, "now", now)
    update = start.world.jobs.update

    def recorded(jid, **fields):
        if "start_stage" not in fields:
            return update(jid, **fields)
        before = start.world.jobs.get(jid).get("start_stage")
        sub = start.world.events.subscribe()
        try:
            result = update(jid, **fields)
            stage = fields["start_stage"]
            if stage != before:
                event = sub.get(timeout=0)
                assert event == {"type": "job", "seq": sub.seq + 1, "id": jid, "state": "running"}
                public = start("GET", f"/jobs/{jid}").json()
                assert "runtime" not in public and "plan" not in public
                assert public["start_stage"] == stage
                saved = json.loads((start.world.config.home / "jobs" / f"{jid}.json").read_text(encoding="utf-8"))
                assert saved["start_stage"] == stage
                if before is None or stage["step"] != before["step"]:
                    assert stage["since"] == ticks[-1]
                else:
                    assert stage["since"] == before["since"]
                trace.append(stage)
            else:
                with pytest.raises(Empty):
                    sub.get(timeout=0)
            return result
        finally:
            sub.close()
    monkeypatch.setattr(start.world.jobs, "update", recorded)
    return trace


def submit_start(api, **params):
    return api("POST", "/jobs", role="agent", json={"kind": "session.start", "params": params})


def test_session_start_public_stage_transitions(start, stage_trace):
    jid = submit_start(start).json()["id"]
    assert "start_stage" not in start("GET", f"/jobs/{jid}").json()
    start.world.start_timeout = 20
    run = start.world.colab_run
    def checked_run(argv, **kwargs):
        stage = start("GET", f"/jobs/{jid}").json()["start_stage"]
        assert stage["step"] == {"new": "gpu", "upload": "deliver", "ls": "deliver"}[argv[3]]
        return run(argv, **kwargs)
    start.world.colab_run = checked_run
    start.on_sleep = start.add_session  # 닿음 확인 뒤 등록한다.
    assert start.workers["provision"].run_once()
    public = start("GET", f"/jobs/{jid}").json()
    assert public["state"] == "succeeded", public["error"]
    assert [s["step"] for s in stage_trace] == ["gpu", "deliver", "register"]
    assert len({s["since"] for s in stage_trace}) == 3
    assert all(s["gpu_retries"] == s["resends"] == 0 for s in stage_trace)
    assert public["start_stage"] == stage_trace[-1]


def test_session_start_by_agent_without_gate(start):
    start.on_spawn = start.add_session  # 런타임이 runtime 토큰으로 자기 세션을 등록한다
    r = submit_start(start)
    assert r.status_code == 202 and r.json()["state"] == "queued" and r.json()["gate"] is None
    assert submit_start(start).status_code == 400  # 열린 시작 작업은 하나
    start.run_all()
    j = start("GET", f"/jobs/{r.json()['id']}").json()
    assert j["state"] == "succeeded", j["error"]
    [s] = start.world.active_sessions()
    assert re.fullmatch(r"wm-[a-z0-9-]+", s["host"])  # 실제 store.new_id의 '_'도 호스트 이름에서는 '-'다.
    assert s["host"] == "wm-" + j["id"].lower().replace("_", "-")
    assert f"name={json.dumps(s['host'])}" in start.scripts[0]
    assert j["result"] == {"session_id": s["id"], "gpu": "A100", "colab_session": colabcli.session_name(j["id"])}
    assert start.calls == ["new", "upload", "upload", "exec", "ls"] and not start.proc.killed  # 등록 뒤에도 stdout 통로 유지
    assert s["cu_start"] == 289.81 and s["cu_end"] is None  # 런타임을 만들기 전 잔액
    # 시작·생성·종료가 세션 하나로 묶인다
    gen = start("POST", "/jobs", json={"kind": "gen.image", "params": {"workflow": "krea-txt2img", "values": {"prompt": "p"}}}).json()
    start.run_all()
    stop = start("POST", f"/sessions/{s['id']}/stop").json()
    other = start("POST", "/jobs", json={"kind": "gen.image", "params": {"workflow": "krea-txt2img", "values": {"prompt": "q"}}}).json()
    mine = [x["id"] for x in start("GET", f"/jobs?session_id={s['id']}").json()]
    assert set(mine) == {stop["id"], gen["id"], j["id"]} and other["id"] not in mine
    assert [x["id"] for x in start("GET", "/jobs?kind=session.start&limit=1").json()] == [j["id"]]
    assert SECRET not in start("GET", f"/jobs/{j['id']}/logs").text
    assert not list(start.world.config.home.glob("tmp*"))


@pytest.mark.parametrize("proc", [FakeProc(code=1), FakeProc()])  # exec 가 죽음 / 등록이 안 옴(시간 초과)
@pytest.mark.parametrize("end", ["timeout", "cancel"])
def test_session_start_failure_releases_runtime(start, proc, end):
    start.proc = proc
    jid = submit_start(start, gpu="L4").json()["id"]
    seen = []
    if end == "cancel":
        start.world.start_timeout = 20
        def cancel():
            seen.append(start("GET", f"/jobs/{jid}").json()["start_stage"])
            assert seen[-1]["step"] == "register"
            start.world.cancel(jid, "agent")
        start.on_sleep = cancel
    start.run_all()
    j = start("GET", f"/jobs/{jid}").json()
    assert j["state"] == ("failed" if end == "timeout" else "cancelled") and start.calls[-1] == "stop"
    if end == "timeout":
        assert "세션이 등록되지 않았습니다" in j["error"]
    else:
        assert seen and j["start_stage"] == seen[-1]
    assert j["start_stage"]["step"] == "register"
    assert proc.killed is (proc.code is None)
    assert submit_start(start, gpu="L4").status_code == 202  # 끝났으니 다시 접수된다


@pytest.mark.parametrize("verb", ["new", "upload"])
def test_session_start_releases_runtime_on_any_error_after_creation_begins(start, verb):
    start.raises = verb  # 실패 코드가 아니라 예외로 끝나도 해제 지점은 같다
    jid = submit_start(start, gpu="L4").json()["id"]
    start.run_all()
    public = start("GET", f"/jobs/{jid}").json()
    assert public["state"] == "failed" and start.calls[-1] == "stop"
    assert public["start_stage"]["step"] == ("gpu" if verb == "new" else "deliver")
    assert "colab stop 을 실행했습니다" in start("GET", f"/jobs/{jid}/logs").text


def test_session_start_ends_and_releases_when_server_shuts_down(start):
    start.on_spawn = start.world.events.close  # 등록을 기다리는 중에 서버가 내려간다
    jid = submit_start(start, gpu="L4").json()["id"]
    start.workers["provision"].run_once()
    j = start.world.jobs.get(jid)
    assert j["state"] == "failed" and "서버 종료" in j["error"] and start.calls[-1] == "stop"


def test_session_start_does_not_claim_release_when_stop_fails(start):
    start.proc = FakeProc(code=1)
    run = start.world.colab_run
    start.world.colab_run = lambda argv, **kw: (run(argv, **kw)[0] or (argv[3] == "stop") * 1, "")
    jid = submit_start(start, gpu="L4").json()["id"]
    start.run_all()
    assert "colab stop 실패 (exit 1)" in start("GET", f"/jobs/{jid}/logs").text


@pytest.mark.parametrize("path", ["/", "/ui/assets/app.js", "/ui/assets/style.css"])
def test_ui_files_are_revalidated(world, tmp_path, path):
    from fastapi.testclient import TestClient

    from world_maker.app import create_app
    from world_maker.webbuild import WebBuild

    world.config.web_dir = tmp_path / "web"
    dist = world.config.web_dir / "builds" / "fake-fingerprint"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text('<script src="/ui/assets/app.js"></script>', encoding="utf-8")
    (dist / "assets" / "app.js").write_text("export {};", encoding="utf-8")
    (dist / "assets" / "style.css").write_text("body {}", encoding="utf-8")
    build = WebBuild(ok=True, built=True, error=None, log=world.config.web_dir / "build.log", dist=dist)
    client = TestClient(create_app(world, start_worker=False, web_build=build))
    r = client.get(path)
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache" and r.headers["etag"]
    if path.startswith("/ui/"):
        cached = client.get(path, headers={"If-None-Match": r.headers["etag"]})
        assert cached.status_code == 304 and cached.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("outcome", ["built", "skipped", "failed"])
def test_serve_builds_before_app_and_starts_on_failure(cfg, monkeypatch, capsys, outcome):
    from world_maker import app, cli, core, webbuild

    build = webbuild.WebBuild(ok=outcome != "failed", built=outcome == "built",
                             error="npm 없음" if outcome == "failed" else None,
                             log=cfg.web_dir / "build.log", dist=None)
    calls = []
    world = SimpleNamespace(events=SimpleNamespace(close=lambda: None))
    application = SimpleNamespace(state=SimpleNamespace(world=world))
    monkeypatch.setattr(cli.Config, "load", lambda _: cfg)

    def ensure(web_dir):
        assert web_dir == cfg.web_dir
        calls.append("build")
        return build

    def make_world(config):
        assert config is cfg and calls == ["build"]
        calls.append("world")
        return world

    def create(world_arg, *, web_build):
        assert world_arg is world and web_build is build
        assert calls == ["build", "world"]
        calls.append("app")
        return application

    class FakeSocket:
        def __init__(self, *args):
            pass

        def bind(self, address):
            assert address == ("127.0.0.1", 8765)

    class FakeServer:
        def __init__(self, config):
            assert config.app is application

        def run(self, *, sockets):
            assert len(sockets) == 1
            calls.append("serve")

    monkeypatch.setattr(webbuild, "ensure_web_build", ensure)
    monkeypatch.setattr(core, "World", make_world)
    monkeypatch.setattr(app, "create_app", create)
    monkeypatch.setattr(app, "AppServer", FakeServer)
    monkeypatch.setattr(cli.socket, "socket", FakeSocket)
    cli.cmd_serve(SimpleNamespace(home=cfg.home, bind="local", port=8765))
    assert calls == ["build", "world", "app", "serve"]
    output = capsys.readouterr().out
    message = {"built": "화면: 빌드함", "skipped": "화면: 소스가 같아 빌드 건너뜀", "failed": "화면: 빌드 실패"}
    assert message[outcome] in output
    if outcome == "failed":
        assert build.error in output and str(build.log) in output


def test_models_listed_for_ui(api):
    result = api("GET", "/models").json()
    assert "L4" in result["gpus"] and "smoke" in result["bundles"]
    assert api("GET", "/builds").status_code == 404


def test_session_start_rejected_at_admission(start):
    assert submit_start(start, gpu="no-such").status_code == 400
    assert submit_start(start, gpu="../A100").status_code == 400
    start.world.app_url = None  # 루프백만 열린 서버
    assert submit_start(start).status_code == 400
    assert start.calls == []


def finish_start(start):
    jid = submit_start(start).json()["id"]
    assert start.workers["provision"].run_once()
    return start.world.jobs.get(jid)


def assert_exec_cleaned(start):
    """앞서 보낸 exec 는 모두 끝낸다. 시작이 성공했으면 마지막 exec 만 살아 있다 (stdout 통로)."""
    [last] = [j for j in start.world.jobs.all() if j["kind"] == "session.start"][-1:]
    kept = start.procs[-1:] if last["state"] == "succeeded" else []
    assert all(p.killed or p.code is not None for p in start.procs if p not in kept)
    assert all(not p.killed for p in kept)
    assert all(not p.exists() for p in start.paths)
    assert not list(start.world.config.home.glob("tmp*.py"))


def test_exec_script_marks_before_secrets_and_runtime(cfg, tmp_path, monkeypatch):
    root = tmp_path / "kernel"
    root.mkdir()
    monkeypatch.setenv("WM_ROOT", str(root))
    monkeypatch.setattr(sys, "path", list(sys.path))
    mark = colabcli.delivery_mark()
    assert mark != colabcli.delivery_mark() and mark.isalnum() and mark.isascii()
    calls = []

    def runtime_run(*, gpu, name, mark):
        assert (root / "wm_delivered" / mark).exists()
        assert not (root / "wm_env.json").exists()
        calls.append((gpu, name, mark))
    monkeypatch.setitem(sys.modules, "wm_runtime", SimpleNamespace(run=runtime_run))
    # 환경 읽기 자체가 실패해도 그보다 먼저 표식이 생긴다.
    script = colabcli.exec_script("A100", "wm-한글", mark)
    assert script.isascii()
    (root / "wm_env.json").write_text("invalid json", encoding="ascii")
    with pytest.raises(json.JSONDecodeError):
        exec(script, {})
    assert (root / "wm_delivered" / mark).exists() and calls == []
    (root / "wm_env.json").write_text("{}", encoding="ascii")
    exec(script, {})
    assert calls == [("A100", "wm-한글", mark)]


@pytest.mark.parametrize("attempt", [2, 4])
def test_session_start_resends_on_same_runtime(start, stage_trace, attempt):
    start.world.start_timeout = 20
    start.execute = lambda: len(start.procs) == attempt
    start.on_sleep = lambda: start.add_session() if start.marks else None
    done = finish_start(start)
    assert done["state"] == "succeeded", done["error"]
    assert start.calls.count("new") == 1 and start.calls.count("upload") == 2
    assert start.calls.count("exec") == attempt and "stop" not in start.calls
    deliveries = [s for s in stage_trace if s["step"] == "deliver"]
    assert [s["resends"] for s in deliveries] == list(range(attempt))
    assert len({s["since"] for s in deliveries}) == 1
    assert done["start_stage"]["step"] == "register" and done["start_stage"]["resends"] == attempt - 1
    assert len(set(start.scripts)) == attempt
    logs = start("GET", f"/jobs/{done['id']}/logs").text
    assert logs.count("준비 스크립트 다시 보냄") == attempt - 1
    assert start.queries[1][0] - start.queries[0][0] == start.world.deliver_poll
    assert all(timeout == start.world.deliver_query_timeout for _, timeout in start.queries)
    assert "colab ls:" not in logs
    assert_exec_cleaned(start)


@pytest.mark.parametrize("mode", ["timeout", "exit", "other_mark", "query_failure"])
def test_session_start_exhausts_deliveries(start, mode):
    start.execute = lambda: False
    if mode == "exit":
        start.proc.code = 1
    elif mode == "other_mark":
        (start.root / "wm_delivered").mkdir()
        (start.root / "wm_delivered" / "previous-task").touch()
    elif mode == "query_failure":
        start.execute = lambda: True
        start.query_code = 1
    done = finish_start(start)
    assert done["state"] == "failed"
    assert "준비 스크립트가 런타임에서 돌기 시작한 것을 확인하지 못했습니다" in done["error"]
    assert "4번" in done["error"]
    assert start.calls.count("exec") == 4 and start.calls[-1] == "stop"
    assert start.calls.count("new") == 1 and start.calls.count("upload") == 2
    assert start.clock[0] == (0 if mode == "exit" else 4 * start.world.deliver_timeout)
    assert_exec_cleaned(start)


@pytest.mark.parametrize("index", [0, 1])
def test_session_start_accepts_late_delivery_with_fresh_deadline(start, index):
    start.execute = lambda: False
    start.world.start_timeout = 20

    def query():
        if len(start.procs) == 2 and start.clock[0] >= start.world.deliver_timeout + 10 and not start.marks:
            start.run_script(index)
    start.on_query = query
    start.on_sleep = lambda: start.add_session() if start.marks else None
    done = finish_start(start)
    assert done["state"] == "succeeded", done["error"]
    assert start.calls.count("exec") == 2 and "stop" not in start.calls
    assert start.clock[0] > start.world.deliver_timeout
    assert_exec_cleaned(start)


@pytest.mark.parametrize("registered", [True, False])
@pytest.mark.parametrize("old_exec", [True, False])
def test_session_start_ignores_exec_exit_after_delivery(start, registered, old_exec):
    start.world.start_timeout = 20
    start.execute = lambda: len(start.procs) == 2

    def sleeping():
        if start.marks:
            start.procs[0 if old_exec else -1].code = 7
            if registered:
                start.add_session()
    start.on_sleep = sleeping
    done = finish_start(start)
    assert start.calls.count("exec") == 2
    if registered:
        assert done["state"] == "succeeded", done["error"]
        assert "stop" not in start.calls
    else:
        assert done["state"] == "failed" and "세션이 등록되지 않았습니다" in done["error"]
        assert start.clock[0] >= start.world.deliver_timeout + start.world.start_timeout
        assert start.calls[-1] == "stop"
    assert_exec_cleaned(start)


@pytest.mark.parametrize("reached", [True, False])
@pytest.mark.parametrize("text", ["own", "other", "anonymous", "cli"])
def test_session_start_only_matching_runtime_failure_is_a_signal(start, reached, text):
    start.world.start_timeout = 20
    start.execute = lambda: reached

    def spawn():
        mark = start.sent_marks[-1]
        lines = {"own": colabcli.failure_line(mark), "other": colabcli.failure_line("previous-task"),
                 "anonymous": "[wm] 준비 실패", "cli": "[colab] Connection was lost"}
        start.log_path.write_text(lines[text] + "\n", encoding="utf-8")
    start.on_spawn = spawn
    # 무관한 줄은 기한을 기다리거나 재전송해야 한다. 등록으로 성공시켜 조기 실패와 구별한다.
    start.on_sleep = lambda: start.add_session()
    done = finish_start(start)
    if text == "own":
        assert done["state"] == "failed" and "런타임 준비 실패" in done["error"]
        assert start.calls[-1] == "stop" and start.sleeps == []
    else:
        assert done["state"] == "succeeded", done["error"]
        assert "stop" not in start.calls
    assert start.calls.count("exec") == 1
    assert_exec_cleaned(start)


@pytest.mark.parametrize("event", ["register", "cancel", "shutdown"])
@pytest.mark.parametrize("during_query", [True, False])
def test_session_start_observes_events_before_resend_or_failure(start, event, during_query):
    start.execute = lambda: False
    start.world.start_resends = 0
    start.query_code = 1

    def signal():
        start.log_path.write_text(colabcli.failure_line(start.sent_marks[-1]) + "\n", encoding="utf-8")
        if during_query:
            start.clock[0] += start.world.deliver_timeout + 1
        if event == "register":
            start.add_session()
        elif event == "cancel":
            jid = next(j["id"] for j in start.world.jobs.all() if j["kind"] == "session.start")
            start.world.cancel(jid, "agent")
        else:
            start.world.events.close()
    if during_query:
        start.on_query = signal
    else:
        start.on_sleep = signal
    done = finish_start(start)
    assert done["state"] == {"register": "succeeded", "cancel": "cancelled", "shutdown": "failed"}[event]
    if event == "shutdown":
        assert "서버 종료" in done["error"]
    elif event == "cancel":
        assert "런타임 준비 실패" not in start("GET", f"/jobs/{done['id']}/logs").text
    assert start.calls.count("exec") == 1
    assert start("GET", f"/jobs/{done['id']}").json()["start_stage"]["step"] == "deliver"
    assert ("stop" in start.calls) is (event != "register")
    assert_exec_cleaned(start)


@pytest.mark.parametrize("previous_step", [None, "deliver", "register"])
def test_session_start_resumes_waiting_without_cli(start, previous_step):
    old = start("POST", "/sessions", role="runtime", json={
        "name": "before", "gpu": "A100", "comfy_url": "http://100.64.0.8:8188"}).json()
    jid = submit_start(start).json()["id"]
    start.world.jobs.update(jid, state="running", runtime={"phase": "waiting"})
    previous = {"step": previous_step, "since": "2026-11-17T00:00:00+00:00",
                "gpu_retries": 2, "resends": 1} if previous_step else None
    if previous:
        start.world.jobs.update(jid, start_stage=previous)
    from world_maker.core import World
    from conftest import Api
    resumed = World(start.world.config, transport_factory=start.world.transport_factory, gpu_race=(), comfy_ws=None,
                    colab_run=start.world.colab_run, colab_spawn=start.world.colab_spawn,
                    app_url=start.world.app_url, start_timeout=20)
    resumed_api = Api(resumed)
    assert resumed.jobs.get(jid)["runtime"]["phase"] == "waiting"
    assert resumed_api("GET", f"/jobs/{jid}").json().get("start_stage") == previous
    def registered():
        public = resumed_api("GET", f"/jobs/{jid}").json()
        stage = public["start_stage"]
        assert stage["step"] == "register"
        assert stage["gpu_retries"] == (2 if previous else 0) and stage["resends"] == (1 if previous else 0)
        if previous_step == "register":
            assert stage["since"] == previous["since"]
        elif previous:
            assert stage["since"] != previous["since"]
        return resumed_api("POST", "/sessions", role="runtime", json={
            "name": colabcli.session_name(jid), "gpu": "A100", "comfy_url": "http://100.64.0.9:8188"})
    start.on_sleep = registered
    assert resumed_api.workers["provision"].run_once()
    done = resumed_api("GET", f"/jobs/{jid}").json()
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["session_id"] != old["id"]
    assert done["start_stage"]["step"] == "register" and "runtime" not in done
    assert start.calls == []


def test_cli_execution_environment_and_full_query_output(cfg, monkeypatch, tmp_path):
    import subprocess

    mark = colabcli.delivery_mark()
    output = mark + "\n" + "other\n" * 500
    calls = []

    def run(argv, **kw):
        calls.append(kw)
        return SimpleNamespace(returncode=0, stdout=output, stderr="stderr\n")
    monkeypatch.setattr(colabcli.subprocess, "run", run)
    assert colabcli.run_captured(["colab"]) == (0, output + "stderr\n")
    assert calls[-1]["timeout"] == 600
    assert colabcli.delivered(cfg, "wm-test", [mark], colabcli.run_captured, 15)
    assert calls[-1]["timeout"] == 15
    assert all(c["env"]["REQUEST_TIMEOUT"] == "30" for c in calls)

    def popen(argv, **kw):
        assert kw["env"]["REQUEST_TIMEOUT"] == "30"
        return FakeProc()
    monkeypatch.setattr(colabcli.subprocess, "Popen", popen)
    assert isinstance(colabcli.spawn(["colab"], tmp_path / "exec.log"), FakeProc)

    def timeout(argv, **kw):
        raise subprocess.TimeoutExpired(argv, kw["timeout"])
    monkeypatch.setattr(colabcli.subprocess, "run", timeout)
    code, message = colabcli.run_captured(["colab"], timeout=15)
    assert code != 0 and "15초" in message
    assert not colabcli.delivered(cfg, "wm-test", [mark], colabcli.run_captured, 15)


def test_session_start_truncates_only_logged_cli_output(start):
    run = start.world.colab_run
    output = "not-for-log" + "x" * 2000

    def captured(argv, **kw):
        code, out = run(argv, **kw)
        return code, output if argv[3] == "new" else out
    start.world.colab_run = captured
    start.on_spawn = start.add_session
    done = finish_start(start)
    assert done["state"] == "succeeded", done["error"]
    logs = start("GET", f"/jobs/{done['id']}/logs").text
    assert "not-for-log" not in logs and "x" * 2000 in logs


@pytest.mark.parametrize("stage", ["script", "spawn"])
def test_session_start_cleans_script_when_send_fails(start, monkeypatch, stage):
    def fail(*args, **kwargs):
        raise OSError("send failed")
    if stage == "script":
        monkeypatch.setattr(colabcli, "exec_script", fail)
    else:
        start.world.colab_spawn = fail
    done = finish_start(start)
    assert done["state"] == "failed" and "send failed" in done["error"]
    assert start("GET", f"/jobs/{done['id']}").json()["start_stage"]["step"] == "deliver"
    assert start.calls[-1] == "stop"
    assert_exec_cleaned(start)


@pytest.mark.parametrize("stop_code", [0, 7])
@pytest.mark.parametrize("balance", [289.81, None])
def test_session_start_retries_gpu_without_owning_while_waiting(start, stage_trace, monkeypatch, stop_code, balance):
    start.new_failures, start.stop_code = 2, stop_code
    start.world.gpu_retry_wait = 120
    usage_calls = []

    def usage():
        usage_calls.append(True)
        return {"ok": True, "balance": balance, "active_assignments": 0} if len(usage_calls) == 1 else {
            "ok": True, "balance": 123.0, "active_assignments": 0}
    monkeypatch.setattr(start.world.billing, "usage", usage)
    waits = []

    def sleeping():
        job = start.world.jobs.all()[0]
        assert job["state"] == "running" and job["runtime"]["phase"] == "creating"
        assert job["runtime"]["colab_runtime"] is False
        public = start("GET", f"/jobs/{job['id']}").json()["start_stage"]
        assert public["step"] == "gpu" and public["gpu_retries"] == len(waits) + 1
        assert public["since"] == next(s["since"] for s in stage_trace if s["step"] == "gpu")
        assert start.world.held_runtimes() == 0
        assert submit_start(start).status_code == 400
        waits.append(list(start.calls))
        start.world.gpu_retry_wait = 180  # 현재 대기는 그대로, 다음 대기부터 새 값
    start.on_sleep = sleeping
    start.on_spawn = start.add_session
    done = finish_start(start)
    assert done["state"] == "succeeded", done["error"]
    assert start.new_held == [1, 1, 1]
    assert start.sleeps == [120, 180]
    assert waits == [["new", "stop"], ["new", "stop", "new", "stop"]]
    assert start.calls == ["new", "stop", "new", "stop", "new", "upload", "upload", "exec", "ls"]
    assert done["runtime"]["cu_start"] == balance and len(usage_calls) == 1  # GPU 재요청은 잔액을 다시 읽지 않는다
    assert done["runtime"]["colab_runtime"] is False
    assert [s["step"] for s in stage_trace] == ["gpu", "gpu", "gpu", "deliver", "register"]
    assert done["start_stage"]["gpu_retries"] == 2
    logs = start("GET", f"/jobs/{done['id']}/logs").text
    assert logs.count("GPU를 받지 못했습니다") == 2
    assert "2분 뒤 다시 요청합니다(1번째)" in logs and "3분 뒤 다시 요청합니다(2번째)" in logs
    if stop_code:
        assert logs.count("colab stop 실패 (exit 7)") == 2
    assert_exec_cleaned(start)


@pytest.mark.parametrize("event", ["cancel", "shutdown"])
def test_session_start_gpu_wait_rechecks_without_releasing_again(start, event):
    start.new_failures = 100
    attempts = 9 if event == "cancel" else 1  # 굽기의 횟수 제한보다 많이 실패해도 계속한다.
    seen = []

    def sleeping():
        assert start.world.held_runtimes() == 0
        assert start.calls == ["new", "stop"] * (len(seen) + 1)
        seen.append(True)
        if len(seen) != attempts:
            return
        if event == "cancel":
            start.world.cancel(start.world.jobs.all()[0]["id"], "agent")
        elif event == "shutdown":
            start.world.events.close()
    start.on_sleep = sleeping
    done = finish_start(start)
    assert len(seen) == attempts
    assert done["state"] == ("cancelled" if event == "cancel" else "failed")
    if event == "shutdown":
        assert "서버 종료" in done["error"]
    assert start.calls == ["new", "stop"] * attempts
    assert done["runtime"]["colab_runtime"] is False


def test_session_start_matches_only_its_host_registration(start):
    start.new_failures = 1
    old, mine = [], []
    start.world.start_timeout = 20
    def sleeping():
        if "exec" in start.calls:
            mine.append(start.add_session())
        else:
            old.append(start("POST", "/sessions", role="runtime", json={
                "name": "other-runtime", "comfy_url": "http://100.64.0.7:8188", "gpu": "A100"}).json())
    start.on_sleep = sleeping
    done = finish_start(start)
    assert done["state"] == "succeeded", done["error"]
    assert len(old) == len(mine) == 1
    assert done["result"]["session_id"] == mine[0]["id"] != old[0]["id"]
    assert start.calls.count("new") == 2 and start.calls.count("stop") == 1


def test_session_start_execution_check_failure_is_not_gpu_retry(start, monkeypatch):
    jid = submit_start(start).json()["id"]
    monkeypatch.delenv("TS_AUTHKEY")
    assert not (start.world.config.home / "ts_authkey.secret").exists()
    assert start.workers["provision"].run_once()
    done = start.world.jobs.get(jid)
    assert done["state"] == "failed" and "Tailscale 인증 키" in done["error"]
    assert start.calls == ["stop"] and start.sleeps == []


def test_session_start_upload_failure_is_not_gpu_retry(start):
    start.upload_code = 1
    done = finish_start(start)
    assert done["state"] == "failed" and "업로드 실패" in done["error"]
    assert start("GET", f"/jobs/{done['id']}").json()["start_stage"]["step"] == "deliver"
    assert start.calls == ["new", "upload", "stop"] and start.sleeps == []


@pytest.mark.parametrize("balance", [222.0, None])
@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("event", ["continue", "cancel", "shutdown"])
def test_session_start_resumes_creating_without_wait_or_replacing_balance(start, monkeypatch, balance, held, event):
    from world_maker.core import World
    from world_maker.worker import Worker

    jid = submit_start(start).json()["id"]
    start.world.jobs.update(jid, state="running", runtime={
        "phase": "creating", "colab_runtime": held, "cu_start": balance})
    if event == "cancel":
        start.world.cancel(jid, "agent")  # 취소 요청도 재시작을 넘어 영속화된다.
    resumed = World(start.world.config, transport_factory=start.world.transport_factory, gpu_race=(), comfy_ws=None,
                    colab_run=start.world.colab_run, colab_spawn=start.world.colab_spawn,
                    app_url=start.world.app_url, billing=start.world.billing)
    monkeypatch.setattr(resumed.billing, "usage", lambda: {"ok": True, "balance": 111.0, "active_assignments": 0})
    from conftest import Api
    resumed_api = Api(resumed)
    start.on_spawn = lambda: resumed_api("POST", "/sessions", role="runtime", json={
        "name": colabcli.session_name(jid), "comfy_url": "http://100.64.0.9:8188", "gpu": "A100"})
    assert resumed.held_runtimes() == int(held)
    assert resumed.jobs.cancel_requested(jid) is (event == "cancel")
    if event == "shutdown":
        resumed.events.close()
    assert Worker(resumed, "provision").run_once()
    done = resumed.jobs.get(jid)
    assert done["state"] == {"continue": "succeeded", "cancel": "cancelled", "shutdown": "failed"}[event], done["error"]
    assert done["runtime"]["cu_start"] == balance
    assert done["runtime"]["colab_runtime"] is False
    assert resumed.held_runtimes() == 0
    if event == "continue":
        assert start.calls == ["stop", "new", "upload", "upload", "exec", "ls"]
    else:
        assert start.calls == ["stop"]  # 재개 정리는 하되 새 확보·업로드·전달은 하지 않는다.
        if event == "shutdown":
            assert "서버 종료" in done["error"]
    assert start.sleeps == []


# api 픽스처는 gpu_race=() 로 경주를 끈다(conftest).
SETTINGS0 = {"gpu_retry_wait": 300, "gpu_race": [], "race_grace": 15.0, "idle_stop_after": 600.0}


@pytest.mark.parametrize("role, status", [("user", 200), ("agent", 200), ("runtime", 403)])
def test_settings_read_permissions(api, role, status):
    response = api("GET", "/settings", role=role)
    assert response.status_code == status
    if status == 200:
        assert response.json() == {**SETTINGS0, "gpu_retry_wait": 300}


def test_settings_write_permissions(api):
    assert api("PUT", "/settings", role="runtime", json={"gpu_retry_wait": 120}).status_code == 403
    assert not (api.world.config.home / "settings.json").exists()
    assert api("PUT", "/settings", role="agent", json={"gpu_retry_wait": 120}).status_code == 200  # 에이전트도 바꾼다
    assert api.world.gpu_retry_wait == 120


@pytest.mark.parametrize("values", [
    {"session_limit": 0}, {"gpu_retry_wait": 120, "other": 1}, {"other": 120},  # 없앤 상한도 모르는 키다
    *({"gpu_retry_wait": value} for value in
      [59.9, 3600.1, 0, -1, True, False, "120", None, float("nan"), float("inf"), -float("inf")]),
    [], [120], "120", 120, None,
    {"gpu_race": ["X100"]}, {"gpu_race": ["A100", "A100"]}, {"gpu_race": "A100"}, {"gpu_race": [1]},
    {"race_grace": -1}, {"race_grace": 601}, {"race_grace": True}, {"idle_stop_after": 59}, {"idle_stop_after": "600"},
])
def test_settings_reject_invalid_body(api, values):
    response = api("PUT", "/settings", role="user", content=json.dumps(values),
                   headers={"Content-Type": "application/json"})
    assert response.status_code == 400, response.text
    assert api.world.gpu_retry_wait == 300
    assert not (api.world.config.home / "settings.json").exists()


@pytest.mark.parametrize("seconds", [60, 3600, 90.5])
def test_settings_persist_and_reload(api, seconds):
    from world_maker.core import World

    response = api("PUT", "/settings", role="user", json={"gpu_retry_wait": seconds})
    assert response.status_code == 200, response.text
    assert response.json() == {**SETTINGS0, "gpu_retry_wait": seconds}
    assert api.world.gpu_retry_wait == seconds
    assert api("GET", "/settings").json() == response.json()
    path = api.world.config.home / "settings.json"
    assert json.loads(path.read_text(encoding="utf-8")) == response.json()
    assert World(api.world.config).gpu_retry_wait == seconds


@pytest.mark.parametrize("contents", [
    "not json", "[]", "null", '{"other": 120}',
    *('{"gpu_retry_wait": ' + value + '}' for value in
      ["0", "-1", "59.9", "3601", "true", '"300"', "null", "NaN", "Infinity"]),
])
def test_settings_startup_rejects_invalid_file(config, contents):
    from world_maker.core import World

    path = config.home / "settings.json"
    path.write_text(contents, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        World(config)
    assert str(path) in str(error.value)
    assert len(str(error.value)) > len(str(path)) + 2


def test_settings_race_and_idle_persist(api):
    from world_maker.core import World

    body = {"gpu_race": ["G4", "H100", "L4"], "race_grace": 30, "idle_stop_after": 900}
    response = api("PUT", "/settings", role="user", json=body)
    assert response.status_code == 200, response.text
    assert response.json() == {**SETTINGS0, **body}
    assert api.world.gpu_race == ("G4", "H100", "L4") and api.world.idle_stop_after == 900
    reloaded = World(api.world.config)
    assert reloaded.gpu_race == ("G4", "H100", "L4") and reloaded.race_grace == 30
    assert api("PUT", "/settings", role="user", json={"gpu_race": []}).json()["gpu_race"] == []


def test_settings_startup_default_without_file(config):
    from world_maker.core import World

    assert not (config.home / "settings.json").exists()
    assert World(config).gpu_retry_wait == 300


@pytest.mark.parametrize("stage", ["write", "replace"])
def test_settings_failed_atomic_write_keeps_file_and_memory(api, monkeypatch, stage):
    from world_maker import files
    from world_maker.core import World

    assert api("PUT", "/settings", role="user", json={"gpu_retry_wait": 120}).status_code == 200
    path = api.world.config.home / "settings.json"
    before = path.read_bytes()
    error = OSError("settings disk failure")
    if stage == "replace":
        real_replace = files.os.replace

        def fail_replace(src, dst):
            if Path(dst) == path:
                assert Path(src).is_file()
                assert api.world.gpu_retry_wait == 120
                raise error
            return real_replace(src, dst)
        monkeypatch.setattr(files.os, "replace", fail_replace)
    else:
        def fail_write(fd):
            assert path.with_name("settings.json.tmp").is_file()
            assert api.world.gpu_retry_wait == 120
            raise error
        monkeypatch.setattr(files.os, "fsync", fail_write)
    with pytest.raises(OSError) as caught:
        api("PUT", "/settings", role="user", json={"gpu_retry_wait": 180})
    assert caught.value is error
    assert path.read_bytes() == before and api.world.gpu_retry_wait == 120
    assert not path.with_name("settings.json.tmp").exists()
    assert World(api.world.config).gpu_retry_wait == 120


def test_settings_concurrent_saves_serialize_file_and_memory(api, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from world_maker import core

    first_written, second_entered, release = threading.Event(), threading.Event(), threading.Event()
    lock = api.world.admit

    class ObservedLock:
        def __enter__(self):
            if first_written.is_set():
                second_entered.set()
            lock.acquire()

        def __exit__(self, *args):
            lock.release()
    monkeypatch.setattr(api.world, "admit", ObservedLock())
    real_write = core.atomic_write
    path = api.world.config.home / "settings.json"
    writes = []

    def write(target, payload):
        real_write(target, payload)
        writes.append(json.loads(payload))
        if len(writes) == 1:
            first_written.set()
            assert release.wait(5)
    monkeypatch.setattr(core, "atomic_write", write)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(api.world.save_settings, {"gpu_retry_wait": 120}, "user")
        try:
            assert first_written.wait(5)
            second = pool.submit(api.world.save_settings, {"gpu_retry_wait": 180}, "user")
            assert second_entered.wait(5)
            assert not second.done()
            assert writes == [{**SETTINGS0, "gpu_retry_wait": 120}] and api.world.gpu_retry_wait == 300
        finally:
            release.set()
        first.result(timeout=5)
        second.result(timeout=5)
    assert writes == [{**SETTINGS0, "gpu_retry_wait": 120}, {**SETTINGS0, "gpu_retry_wait": 180}]
    assert json.loads(path.read_text(encoding="utf-8")) == {**SETTINGS0, "gpu_retry_wait": 180}
    assert api.world.gpu_retry_wait == core.World(api.world.config).gpu_retry_wait == 180


@pytest.mark.parametrize("key,value", [("race_grace", 3), ("gpu_retry_wait", 120)])
def test_settings_partial_updates_preserve_other_key(api, key, value):
    from world_maker.core import World
    api.world.save_settings({"race_grace": 4, "gpu_retry_wait": 180}, "user")
    expected = {**SETTINGS0, "race_grace": 4, "gpu_retry_wait": 180, key: value}
    assert api("PUT", "/settings", role="user", json={key: value}).json() == expected
    assert World(api.world.config).settings() == expected
    path = api.world.config.home / "settings.json"
    path.write_text('{"gpu_retry_wait": 240, "session_limit": 1}', encoding="utf-8")  # 없앤 상한이 남은 예전 파일도 뜬다
    # 파일에 없는 키는 World 기본값이다 (경주 순서는 colabcli.RACE)
    assert World(api.world.config).settings() == {**SETTINGS0, "gpu_race": list(colabcli.RACE), "gpu_retry_wait": 240}


@pytest.mark.parametrize("queued_stop", [False, True])
def test_colab_create_wait_does_not_block_control_or_inputs(api, colab, monkeypatch, queued_stop):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    world = api.world
    session = api.add_session()
    world.app_url = "http://100.64.0.1:8765"
    monkeypatch.setenv("TS_AUTHKEY", SECRET)
    stop = world.submit("session.stop", {"session_id": session["id"]}, "user") if queued_stop else None
    opening = world.submit("session.start", {"gpu": "A100"}, "user")
    entered, release, independent_done = (threading.Event() for _ in range(3))
    def colab_run(argv, **kwargs):
        if argv[3] == "new":
            entered.set()
            assert release.wait(5)
            raise OSError("test ends delayed colab new")
        return 0, ""
    monkeypatch.setattr(world, "colab_run", colab_run)
    def independent():
        nonlocal stop
        if stop is None:
            response = api("POST", f"/sessions/{session['id']}/stop", role="user")
            assert response.status_code == 202, response.text
            stop = response.json()
        assert api.workers["control"].run_once()
        assert world.jobs.get(stop["id"])["state"] == "succeeded"
        response = api("POST", "/inputs", files={"file": ("while-new.bin", b"input during creation")})
        assert response.status_code == 201, response.text
        assert api("GET", "/health", role=None).status_code == 200
        independent_done.set()
    with api.client, ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(api.workers["provision"].run_once)
        other = None
        try:
            assert entered.wait(2)
            assert world.jobs.get(opening["id"])["runtime"]["colab_runtime"] is True
            other = pool.submit(independent)
            assert independent_done.wait(2), "colab new 대기가 접수·control·입력 API를 막았습니다"
            other.result(timeout=2)
            assert not slow.done() and not release.is_set()
        finally:
            release.set()
        assert slow.result(timeout=2)
        if other:
            other.result(timeout=2)
    assert world.jobs.get(opening["id"])["state"] == "failed"
    assert world.jobs.get(stop["id"])["state"] == "succeeded"
