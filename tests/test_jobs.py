from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from conftest import Api, make_world
from fakes import COMFY_URL, SIDECAR_TOKEN, SIDECAR_URL

DAY = datetime.now().strftime("%m%d")  # 결과 파일 이름의 그날 접두 (gen._local_name 과 같은 규칙)


def submit(api, kind, params, role="agent"):
    r = api("POST", "/jobs", role=role, json={"kind": kind, "params": params})
    assert r.status_code == 202, r.text
    return r.json()


def job(api, jid):
    return api("GET", f"/jobs/{jid}").json()


def test_auth_roles(api):
    assert api("GET", "/jobs", role=None).status_code == 401
    assert api("GET", "/jobs", role="runtime").status_code == 403
    assert api("GET", "/jobs", role="agent").status_code == 200
    assert api("GET", "/me", role="user").json() == {"role": "user"}
    assert api("GET", "/health", role=None).json()["ok"] is True
    s = api.add_session(role="runtime")
    assert "sidecar_token" not in s and s["has_sidecar"] is True


@pytest.fixture
def jobs_for_filter(api):
    jobs = []
    for archived in (False, True):
        for session_id in ("ses_one", "ses_two", None):
            for kind in ("gen.image", "gen.ab", "session.stop"):
                for state in ("queued", "failed", "running"):
                    j = api.world.jobs.create(kind, {"session_id": session_id}, "user", None)
                    jobs.append(api.world.jobs.update(
                        j["id"], state=state, archived=archived,
                        created_at=(datetime(2026, 11, 17, tzinfo=timezone.utc)
                                    + timedelta(seconds=len(jobs))).isoformat()))
    return list(reversed(jobs))


@pytest.mark.parametrize("archived", [False, True])
def test_jobs_filter_accepts_several_values(api, jobs_for_filter, archived):
    query = ("/jobs?kind=gen.image&kind=gen.ab&state=queued&state=failed"
             f"&archived={str(archived).lower()}")
    response = api("GET", query)
    assert response.status_code == 200, response.text
    expected = [j["id"] for j in jobs_for_filter
                if j["archived"] == archived and j["kind"] in ("gen.image", "gen.ab")
                and j["state"] in ("queued", "failed")]
    assert len(expected) == 12
    assert [j["id"] for j in response.json()] == expected

    response = api("GET", query + "&session_id=ses_one")
    assert response.status_code == 200, response.text
    expected = [j["id"] for j in jobs_for_filter
                if j["archived"] == archived and j["session_id"] == "ses_one"
                and j["kind"] in ("gen.image", "gen.ab") and j["state"] in ("queued", "failed")]
    assert len(expected) == 4
    assert [j["id"] for j in response.json()] == expected


def test_jobs_filter_limit_after_filter(api):
    old = api.world.jobs.create("gen.image", {}, "user", None)
    api.world.jobs.update(old["id"], state="failed", created_at="2026-11-17T00:00:00+00:00")
    for minute, (kind, state) in enumerate((("gen.ab", "running"), ("session.stop", "failed")), 1):
        j = api.world.jobs.create(kind, {}, "user", None)
        api.world.jobs.update(j["id"], state=state, created_at=f"2026-11-17T00:0{minute}:00+00:00")
    assert [j["id"] for j in api("GET", "/jobs").json()][-1] == old["id"]
    response = api("GET", "/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1")
    assert response.status_code == 200, response.text
    assert [j["id"] for j in response.json()] == [old["id"]]


def test_jobs_filter_single_value_unchanged(api, jobs_for_filter):
    visible = [j for j in jobs_for_filter if not j["archived"]]
    response = api("GET", "/jobs")
    assert response.status_code == 200, response.text
    assert [j["id"] for j in response.json()] == [j["id"] for j in visible]
    for query, expected in (
        ("state=failed", [j["id"] for j in visible if j["state"] == "failed"]),
        ("kind=gen.image", [j["id"] for j in visible if j["kind"] == "gen.image"]),
        ("state=failed&kind=gen.image", [j["id"] for j in visible
                                         if j["state"] == "failed" and j["kind"] == "gen.image"]),
        ("state=unknown", []),
        ("kind=unknown", []),
        ("state=queued,failed", []),
        ("kind=gen.image,gen.ab", []),
        ("state=unknown&state=failed", [j["id"] for j in visible if j["state"] == "failed"]),
        ("kind=unknown&kind=gen.image", [j["id"] for j in visible if j["kind"] == "gen.image"]),
    ):
        response = api("GET", "/jobs?" + query)
        assert response.status_code == 200, response.text
        assert [j["id"] for j in response.json()] == expected, query


def test_gen_image_without_lokr_bypasses_lora_node(api, colab):
    api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img",
                                  "values": {"prompt": "a lighthouse", "seed": 7}})
    assert j["state"] == "queued" and j["created_by"] == "agent"
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded", j["error"]
    graph = colab.prompts["p1"]
    assert "4" not in graph
    assert graph["8"]["inputs"]["model"] == ["1", 0]
    assert graph["8"]["inputs"]["seed"] == 7
    assert graph["5"]["inputs"]["text"] == "a lighthouse"
    # 고정 조건이 전부 결과에 남는다
    assert j["result"]["values"]["steps"] == 16 and j["result"]["values"]["lokr"] is None
    [out] = j["outputs"]  # temp 미리보기는 결과가 아님
    assert out["name"] == f"{DAY}-001.png" and out["verified"] is True  # 로컬 이름은 앱이 만든다 (그날 일련번호)
    assert out["remote"] == "wm/krea_00001_.png"  # 원격 이름은 메타데이터
    data = api("GET", f"/jobs/{j['id']}/outputs/{out['name']}").content
    assert hashlib.sha256(data).hexdigest() == out["sha256"]
    manifest = json.loads(api("GET", f"/jobs/{j['id']}/manifest").content)
    assert manifest["outputs"][0]["sha256"] == out["sha256"]
    logs = api("GET", f"/jobs/{j['id']}/logs")
    assert "회수" in logs.text and int(logs.headers["x-log-offset"]) > 0


def test_gen_image_uploads_lokr_and_verifies(api, colab, config):
    (config.loras_dir / "hero_lokr.safetensors").write_bytes(b"lokr-weights" * 100)
    api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img",
                                  "values": {"prompt": "x", "lokr": "hero_lokr.safetensors",
                                             "lokr_strength": 0.8}})
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded", j["error"]
    assert colab.loras["hero_lokr.safetensors"] == b"lokr-weights" * 100
    g = colab.prompts["p1"]
    assert g["4"]["inputs"]["lora_name"] == "hero_lokr.safetensors"
    assert g["4"]["inputs"]["strength_model"] == 0.8
    assert g["8"]["inputs"]["model"] == ["4", 0]
    [inp] = j["inputs"]
    assert inp["remote_verified"] and inp["sha256"] == hashlib.sha256(b"lokr-weights" * 100).hexdigest()


def test_gen_ab_single_axis(api, colab, config):
    (config.loras_dir / "a.safetensors").write_bytes(b"A")
    api.add_session()
    j = submit(api, "gen.ab", {"workflow": "krea-txt2img",
                               "values": {"prompt": "p", "seed": 1, "lokr": "a.safetensors"},
                               "axis": "lokr_strength", "arms": [0.6, 0.8, 1.0]})
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded", j["error"]
    strengths = [colab.prompts[f"p{i}"]["4"]["inputs"]["strength_model"] for i in (1, 2, 3)]
    assert strengths == [0.6, 0.8, 1.0]
    assert {colab.prompts[f"p{i}"]["8"]["inputs"]["seed"] for i in (1, 2, 3)} == {1}
    assert [a["value"] for a in j["result"]["arms"]] == [0.6, 0.8, 1.0]
    assert "lokr_strength" not in j["result"]["fixed"]
    assert [o["name"].split("/")[0] for o in j["outputs"]] == ["arm0-0.6", "arm1-0.8", "arm2-1.0"]


def test_gen_ab_rejects_axis_in_values(api):
    r = api("POST", "/jobs", json={"kind": "gen.ab", "params": {
        "workflow": "krea-txt2img", "values": {"seed": 1}, "axis": "seed", "arms": [1, 2]}})
    assert r.status_code == 400


def test_validation_at_submit(api):
    bad = [
        {"workflow": "nope"},
        {"workflow": "krea-txt2img", "values": {"unknown": 1}},
        {"workflow": "krea-txt2img", "values": {"seed": "abc"}},
        {"workflow": "krea-txt2img", "values": {"lokr": "missing.safetensors"}},
        {"workflow": "krea-txt2img", "values": {"sampler": "bogus"}},
    ]
    for params in bad:
        r = api("POST", "/jobs", json={"kind": "gen.image", "params": params})
        assert r.status_code == 400, params
    assert api("POST", "/jobs", json={"kind": "nope", "params": {}}).status_code == 400


def test_output_checksum_mismatch_fails(api, colab):
    api.add_session()
    colab.tamper_sha = True
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "failed" and "검증 실패" in j["error"]


def test_comfy_execution_error(api, colab):
    api.add_session()
    colab.fail_with = "CUDA out of memory"
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "failed" and "CUDA out of memory" in j["error"]


def test_raw_graph(api, colab):
    session = api.add_session()
    graph = {"1": {"class_type": "SaveImage", "inputs": {"filename_prefix": "raw"}}}
    j = submit(api, "gen.image", {"graph": graph, "session_id": session["id"]}, role="agent")  # 에이전트도 그래프를 직접 준다
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded"
    assert j["outputs"][0]["verified"] is True


def test_image_input_sha_checked(api, colab, config):
    wf = {"name": "img2img-test", "params": {
        "image": {"node": "1", "input": "image", "type": "image"}},
        "graph": {"1": {"class_type": "LoadImage", "inputs": {"image": ""}},
                  "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "t"}}}}
    config.workflows_dir = config.home / "wf"
    config.workflows_dir.mkdir()
    (config.workflows_dir / "t.json").write_text(json.dumps(wf))
    api.add_session()
    up = api("POST", "/inputs", files={"file": ("pose.png", b"pose-bytes", "image/png")}).json()
    assert up["sha256"] == hashlib.sha256(b"pose-bytes").hexdigest()
    j = submit(api, "gen.image", {"workflow": "img2img-test", "values": {"image": up["ref"]}})
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded", j["error"]
    rname = f"wm_{up['sha256'][:16]}.png"
    assert colab.inputs[rname] == b"pose-bytes"
    assert colab.prompts["p1"]["1"]["inputs"]["image"] == rname
    assert j["inputs"][0]["remote_verified"] is True

    # 디스크의 입력이 바뀌면(입력 대체) 생성 전에 실패한다
    next(config.inputs_dir.glob(f"{up['sha256']}.*")).write_bytes(b"swapped")
    j2 = submit(api, "gen.image", {"workflow": "img2img-test", "values": {"image": up["ref"]}})
    api.run_all()
    j2 = job(api, j2["id"])
    assert j2["state"] == "failed" and "SHA-256 불일치" in j2["error"]
    assert len(colab.prompts) == 1


def test_jobs_open_session_and_join_same_gpu(api, monkeypatch):
    monkeypatch.setenv("TS_AUTHKEY", "test-key")
    api.world.app_url = "http://100.64.0.1:8765"
    one = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}}, role="user")
    two = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    assert api.workers["gen"].run_once() is False
    starts = [j for j in api.world.jobs.all() if j["kind"] == "session.start"]
    assert len(starts) == 1
    start = starts[0]
    assert start["params"] == {"gpu": "A100", "fit": True} and start["created_by"] == "user"
    assert all(api.world.jobs.get(j["id"])["runtime"]["start"] == start["id"] for j in (one, two))
    api.add_session()  # 등록만 먼저 도착해도 시작 작업이 소유를 넘기기 전에는 진행하지 않는다.
    assert not api.workers["gen"].run_once()
    assert all(job(api, j["id"])["state"] == "queued" for j in (one, two))
    api.world.jobs.update(start["id"], state="failed", error="GPU 할당 오류")
    api.workers["gen"].run_once()
    api.workers["gen"].run_once()
    assert all(job(api, j["id"])["state"] == "failed" and "GPU 할당 오류" in job(api, j["id"])["error"] for j in (one, two))


def test_cancel_queued_and_running(api, colab):
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    assert api("POST", f"/jobs/{j['id']}/cancel").json()["state"] == "cancelled"

    api.add_session()
    colab.delay_polls = 10**6  # 끝나지 않는 prompt
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    world = api.world
    orig = world.jobs.append_log

    def cancel_on_queue(jid, line):  # 큐 등록 직후 취소 요청을 넣는다
        orig(jid, line)
        if "큐 등록" in line:
            world.cancel(jid, "user")
    world.jobs.append_log = cancel_on_queue
    api.run_all()
    world.jobs.append_log = orig
    assert job(api, j["id"])["state"] == "cancelled"
    assert colab.deleted == ["p1"] and colab.interrupted == 1


def test_resume_after_restart(config, colab):
    api = Api(make_world(config, colab))
    api.add_session()
    colab.delay_polls = 10**6
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    world = api.world
    orig = world.jobs.append_log

    class Crash(BaseException):
        pass

    def crash_after_queue(jid, line):
        orig(jid, line)
        if "큐 등록" in line:
            raise Crash()  # 앱이 죽은 것처럼
    world.jobs.append_log = crash_after_queue
    try:
        api.worker.run_once()
    except Crash:
        pass
    assert world.jobs.get(j["id"])["state"] == "running"

    colab.pending_polls = {k: 0 for k in colab.pending_polls}
    api2 = Api(make_world(config, colab))  # 파일에서 복원
    api2.run_all()
    done = api2("GET", f"/jobs/{j['id']}").json()
    assert done["state"] == "succeeded", done["error"]
    assert len(colab.prompts) == 1  # 다시 큐에 넣지 않고 이어서 기다렸다
    assert "재개" in api2("GET", f"/jobs/{j['id']}/logs").text


def test_session_stop_runs_without_gate(api, colab):
    # 2026-11-10: 확인을 기다리는 동안에도 과금이 계속돼 게이트를 없앴다 — 에이전트의 요청도 바로 돈다.
    s = api.add_session()
    r = api("POST", f"/sessions/{s['id']}/stop", role="agent")
    assert r.status_code == 202
    stop = r.json()
    assert stop["state"] == "queued" and stop["gate"] is None
    api.run_all()
    done = job(api, stop["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["billing_verified"] is True
    assert done["result"]["billing"]["rate_per_hr"] == 0.0
    assert colab.shutdown_called
    after = api("GET", f"/sessions/{s['id']}").json()
    assert after["state"] == "stopped" and after["cu_end"] == done["result"]["billing"]["balance"]


def _stop(api, sidecar=True):
    s = api.add_session(sidecar=sidecar)
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    return s, job(api, stop["id"])


@pytest.mark.parametrize("mode", ["missing", "auth", "garbage"])
def test_session_stop_without_billing_reading(api, colab, mode):
    colab.cli_mode = mode
    s, done = _stop(api)
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["billing_verified"] is False  # 못 읽었으면 확인된 것으로 치지 않는다
    assert done["result"]["billing"]["ok"] is False and done["result"]["billing"]["error"]
    assert api("GET", f"/sessions/{s['id']}").json()["state"] == "stopped"


def test_session_stop_still_billing_fails(api, colab):
    colab.cli_mode = "stuck"
    s, done = _stop(api)
    assert done["state"] == "failed" and "0/hr 이 아닙니다" in done["error"]
    assert "1.54" in done["error"]
    assert api("GET", f"/sessions/{s['id']}").json()["state"] == "stopped"  # ComfyUI 는 내려감


def test_billing_is_read_from_monitor_cache(api, colab):
    assert api("GET", "/billing").json()["ok"] is False  # 감시 전: API 는 CLI 를 직접 부르지 않는다
    assert colab.cli_calls == 0
    api.world.monitor.refresh_billing()
    b = api("GET", "/billing").json()
    assert b == {**b, "ok": True, "balance": 289.81, "rate_per_hr": 1.54, "active_assignments": 1}
    api("GET", "/billing?refresh=true")
    assert colab.cli_calls == 1  # refresh 는 감시자를 당길 뿐, 요청 스레드에서 실행하지 않음
    assert api("GET", "/state").json()["billing"]["ok"] is True
    colab.cli_mode = "missing"
    b = api.world.monitor.refresh_billing()
    assert b["ok"] is False and "google-colab-cli" in b["error"]


def test_session_stop_timeout_keeps_session(api, colab):
    s = api.add_session(sidecar=False)
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()  # ComfyUI 가 계속 살아 있음
    assert job(api, stop["id"])["state"] == "failed"
    assert api("GET", f"/sessions/{s['id']}").json()["state"] == "active"


def test_state_and_probe(api):
    s = api.add_session()
    st = api("GET", "/state").json()
    assert st["sessions"][0]["id"] == s["id"] and st["sessions"][0]["report_due"] is False
    assert api("GET", f"/sessions/{s['id']}").json()["probe"]["comfy"] is None  # 아직 확인 전
    api.world.monitor.refresh_probes()
    probe = api("GET", f"/sessions/{s['id']}").json()["probe"]
    assert probe["comfy"] is True and "A100" in probe["gpu"]
    assert probe["sidecar"]["comfy_alive"] is True


# ---------- 독립 리뷰 지적 회귀 테스트 ----------

@pytest.mark.parametrize("sub,fname", [
    ("", "../../user.token"), ("", "/tmp/wm-evil.png"), ("../..", "user.token"),
    ("wm", "..\\..\\x.png"), ("/etc", "passwd"), ("", "manifest.json"), ("", "x.png\n"),
    ("", "A.PNG"),
])
def test_remote_names_never_become_local_paths(api, colab, config, sub, fname):
    """원격 이름은 메타데이터일 뿐 — 어떤 이름이 와도 결과는 files/ 아래 앱이 만든 이름으로만 쓰인다."""
    before = config.token_path("user").read_text()
    api.add_session()
    colab.save_name = (sub, fname)
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    j = job(api, j["id"])
    assert config.token_path("user").read_text() == before
    out_dir = config.outputs_dir / j["id"]
    written = sorted(p.relative_to(out_dir).as_posix() for p in out_dir.rglob("*") if p.is_file())
    if j["state"] == "succeeded":
        [o] = j["outputs"]
        assert o["remote"] == "/".join(p for p in (sub, fname) if p)
        assert re.fullmatch(r"\d{4}-\d{3}\.(png|bin)", o["name"])
        assert written == ["files/" + o["name"], "manifest.json"]
    else:  # 가짜가 이상한 이름을 /view 로 못 돌려준 경우 등 — 무엇이든 로컬에 남지 않아야 함
        assert all(w.startswith("files/") or w == "manifest.json" for w in written)


@pytest.mark.parametrize("url", ["http://8.8.8.8:8188", "https://100.64.0.9:8188", "file:///etc",
                                 "http://100.64.0.9:8188/x", "http://evil.example.com:8188",
                                 "http://public-funnel.ts.net:8188"])
def test_session_urls_must_be_tailnet(api, url):
    r = api("POST", "/sessions", role="runtime", json={"gpu": "NVIDIA A100", "name": "x", "comfy_url": url})
    assert r.status_code == 400, url
    r = api("POST", "/sessions", role="runtime", json={"gpu": "NVIDIA A100",
        "name": "x", "comfy_url": "http://100.64.0.9:8188", "sidecar_url": url, "sidecar_token": "t"})
    assert r.status_code == 400, url
    ok = api("POST", "/sessions", role="runtime", json={"gpu": "NVIDIA A100", "name": "y", "comfy_url": "http://wm-colab.tail1234.ts.net:8188"})
    assert ok.status_code == 201


def test_reregister_refreshes_only_the_same_runtime(api, colab):
    a = api.add_session()
    again = api.add_session()  # 노트북 재실행: 같은 주소 + 같은 사이드카 토큰 → 같은 기록 갱신
    assert again["id"] == a["id"]
    b = api("POST", "/sessions", role="runtime", json={"gpu": "NVIDIA A100",
        "name": "wm-colab", "comfy_url": a["comfy_url"], "sidecar_url": a["sidecar_url"],
        "sidecar_token": "other-token"}).json()
    assert b["id"] != a["id"]
    assert api("GET", f"/sessions/{a['id']}").json()["state"] == "active"  # 등록은 다른 세션을 안 바꿈


def test_any_role_registers_sessions(api):
    body = {"gpu": "NVIDIA A100", "name": "l", "comfy_url": "http://100.64.0.9:8188"}
    assert api("POST", "/sessions", role="agent", json={**body, "name": "a"}).status_code == 201
    assert api("POST", "/sessions", role="user", json=body).status_code == 201
    assert api("POST", "/sessions", role="runtime", json={**body, "name": "m"}).status_code == 201
    assert api("POST", "/sessions", role="user", json={"gpu": "NVIDIA A100", "name": "loop", "comfy_url": "http://127.0.0.1:8188"}).status_code == 201


def test_cancel_between_pick_and_run(api, colab, monkeypatch):
    api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    transition = api.world.jobs.transition
    def cancel(jid, allowed, **fields):
        if jid == j["id"] and fields.get("state") == "running":
            api.world.cancel(jid, "user")
        return transition(jid, allowed, **fields)
    monkeypatch.setattr(api.world.jobs, "transition", cancel)
    assert api.workers["gen"].run_once()
    assert job(api, j["id"])["state"] == "cancelled"
    assert colab.prompts == {}


def test_confirm_after_reject_stays_cancelled(api):
    s = api.add_session()
    stop = api("POST", f"/sessions/{s['id']}/stop", role="agent").json()
    api("POST", f"/jobs/{stop['id']}/cancel", role="user")
    assert api("POST", f"/jobs/{stop['id']}/confirm", role="user").status_code == 400
    assert job(api, stop["id"])["state"] == "cancelled"


def test_stop_ignores_single_probe_blip(api, colab):
    s = api.add_session(sidecar=False)
    colab.blips = 1  # 한 번 끊겼다가 계속 살아 있음
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    assert job(api, stop["id"])["state"] == "failed"
    assert api("GET", f"/sessions/{s['id']}").json()["state"] == "active"


def test_stop_resumes_billing_after_restart(config, colab):
    api = Api(make_world(config, colab))
    s = api.add_session()
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    # 런타임을 내린 직후(요금 확인 단계) 앱이 죽었다고 치자
    colab.alive = False
    w = api.world
    w.sessions.update(s["id"], state="stopped")
    w.jobs.update(stop["id"], state="running", runtime={"phase": "billing", "shutdown_requested": True})
    api2 = Api(make_world(config, colab))
    api2.run_all()
    done = api2("GET", f"/jobs/{stop['id']}").json()
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["billing_verified"] is True and done["result"]["shutdown_requested"] is True


@pytest.mark.parametrize("params", [
    {"graph": {"1": "not a node"}},
    {"workflow": "krea-txt2img", "values": ["prompt", "x"]},
])
def test_bad_image_params_rejected(api, params):
    assert api("POST", "/jobs", json={"kind": "gen.image", "params": params}).status_code == 400


def test_bad_ab_params_rejected(api):
    for params in ({"workflow": "krea-txt2img", "values": ["x"], "axis": "seed", "arms": [1, 2]},
                   {"workflow": "krea-txt2img", "axis": ["seed"], "arms": [1, 2]}):
        assert api("POST", "/jobs", json={"kind": "gen.ab", "params": params}).status_code == 400
    assert api("GET", "/jobs?limit=0").status_code == 422


# ---------- 재리뷰 지적 회귀 테스트 ----------

@pytest.mark.parametrize("params", [
    {"workflow": "krea-txt2img", "session_id": {"a": 1}},
    {"workflow": "krea-txt2img", "session_id": ["x"]},
    {"workflow": ["krea-txt2img"]},
])
def test_unhashable_params_rejected_at_submit(api, params):
    assert api("POST", "/jobs", json={"kind": "gen.image", "params": params}).status_code == 400
    r = api("POST", "/jobs", json={"kind": "session.stop", "params": {"session_id": {"a": 1}}})
    assert r.status_code == 400


def test_poison_job_cannot_stall_queue(api, colab):
    """접수 검증을 어떻게든 통과한 작업이 있어도 그 작업만 실패하고 큐는 계속 돈다."""
    s = api.add_session()
    poison = api.world.jobs.create("gen.image", {"workflow": "krea-txt2img", "session_id": {"a": 1}},
                                   "agent", None)
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    assert job(api, poison["id"])["state"] == "failed"
    assert job(api, stop["id"])["state"] == "succeeded" and colab.shutdown_called


def test_non_finite_numbers_rejected(api):
    for body in ('{"kind": "gen.image", "params": {"workflow": "krea-txt2img", "values": {"cfg": NaN}}}',
                 '{"kind": "gen.image", "params": {"workflow": "krea-txt2img", "values": {"seed": 1e400}}}',
                 '{"kind": "gen.image", "params": {"workflow": "krea-txt2img", "values": {"cfg": Infinity}}}'):
        r = api("POST", "/jobs", content=body, headers={"Content-Type": "application/json"})
        assert r.status_code == 400, body
    assert api("GET", "/jobs").status_code == 200


def test_manifest_and_outputs_are_separate(api, colab):
    api.add_session()
    colab.save_name = ("", "manifest.json")
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded"
    m = json.loads(api("GET", f"/jobs/{j['id']}/manifest").content)
    assert m["outputs"][0]["remote"] == "manifest.json" and m["outputs"][0]["name"] == f"{DAY}-001.bin"


def test_raw_graph_marks_inputs_unverified(api, colab):
    api.add_session()
    graph = {"1": {"class_type": "LoadImageFromPath", "inputs": {"image_path": "/content/x.png"}},
             "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "r"}}}
    j = submit(api, "gen.image", {"graph": graph}, role="user")
    api.run_all()
    j = job(api, j["id"])
    assert j["state"] == "succeeded" and j["result"]["inputs_verified"] is False
    assert json.loads(api("GET", f"/jobs/{j['id']}/manifest").content)["inputs_verified"] is False


def test_resumed_job_stays_on_its_session(config, colab):
    api = Api(make_world(config, colab))
    a = api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.world.jobs.update(j["id"], state="running", session_id=a["id"])
    api("POST", "/sessions", role="user", json={"gpu": "NVIDIA A100", "name": "newer", "comfy_url": "http://100.64.0.10:8188"})
    api.run_all()
    assert job(api, j["id"])["session_id"] == a["id"]


def test_private_files_and_odd_auth(api, config):
    s = api.add_session()
    paths = [config.home, config.sessions_dir / f"{s['id']}.json", config.token_path("user")]
    if os.name != "nt":
        assert [p.stat().st_mode & 0o777 for p in paths] == [0o700, 0o600, 0o600]
    else:  # Windows 는 POSIX 권한 비트 대신 ACL — SDDL 로 보면 언어와 상관없이 SID 가 나온다
        import subprocess

        from world_maker.config import _user_sid
        cmd = "; ".join(f"(Get-Acl -LiteralPath '{p}').Sddl" for p in paths)
        out = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                             capture_output=True, text=True, check=True).stdout.split()
        assert len(out) == 3 and out[0].split("D:")[1].startswith("P")  # home 은 상속을 끊었다
        for sddl in out:
            aces = re.findall(r"\(([^)]*)\)", sddl.split("D:")[1])
            assert {a.split(";")[-1] for a in aces} == {_user_sid(), "SY", "BA"}, sddl  # AU·BU·WD 없음
    r = api.client.get("/jobs", headers={"Authorization": b"Bearer \xc3\xa9\xff"})
    assert r.status_code == 401


# ---------- 3차 리뷰 지적 회귀 테스트 ----------

def _raw(api, path, body, role="agent"):
    return api("POST", path, role=role, content=body, headers={"Content-Type": "application/json"})


def test_lone_surrogate_rejected_and_queue_survives(api, colab):
    s = api.add_session()
    r = _raw(api, "/jobs", '{"kind":"gen.image","params":{"workflow":"krea-txt2img",'
                           '"values":{"prompt":"x"},"junk":"\\ud800"}}')
    assert r.status_code == 400
    r = _raw(api, "/sessions", '{"name":"x","comfy_url":"http://100.64.0.11:8188","gpu":"\\ud800"}', role="runtime")
    assert r.status_code == 400
    assert api("GET", "/jobs").status_code == 200 and api("GET", "/state").status_code == 200
    assert len(api.world.active_sessions()) == 1
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    assert job(api, stop["id"])["state"] == "succeeded"


def test_failed_write_does_not_change_memory(world):
    from world_maker.store import RecordError
    j = world.jobs.create("gen.image", {"workflow": "w"}, "agent", None)
    with pytest.raises(RecordError):
        world.jobs.update(j["id"], state="running", result={"bad": "\ud800"})
    assert world.jobs.get(j["id"])["state"] == "queued"


def test_unwritable_job_does_not_stall_queue(api, colab, monkeypatch):
    api.add_session()
    bad = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "bad"}})
    good = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "good"}})
    store = api.world.jobs
    orig = store.transition

    def broken(jid, allowed, **fields):
        if jid == bad["id"]:
            raise OSError("disk says no")
        return orig(jid, allowed, **fields)
    monkeypatch.setattr(store, "transition", broken)
    for _ in range(5):
        api.worker.run_once()
    assert job(api, good["id"])["state"] == "succeeded"


def test_agent_confirms_and_cancels_gated_job(api):
    # 게이트 규칙 자체를 본다 (게이트가 달린 kind 가 무엇이든): 에이전트도 확인·거절·취소한다.
    s = api.add_session()
    stop = api.world.jobs.create("session.stop", {"session_id": s["id"]}, "agent",
                                 {"reason": "테스트 게이트", "confirmed_by": None, "confirmed_at": None})
    assert stop["state"] == "awaiting_confirm"
    assert api("POST", f"/jobs/{stop['id']}/confirm", role="agent").status_code == 200
    assert job(api, stop["id"])["gate"]["confirmed_by"] == "agent"
    assert api("POST", f"/jobs/{stop['id']}/cancel", role="agent").json()["state"] == "cancelled"


def test_confirmed_stop_runs_before_queued_work(api, colab):
    s = api.add_session()
    gens = [submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": str(i)}})
            for i in range(3)]
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.workers["control"].run_once()
    assert job(api, stop["id"])["state"] == "succeeded" and colab.prompts == {}
    assert all(job(api, g["id"])["state"] == "queued" for g in gens)  # 다음 세션을 기다린다


@pytest.mark.parametrize("values", [{"steps": 10**9}, {"width": 100000}, {"batch_size": 0},
                                    {"seed": -1}, {"steps": True}])
def test_template_bounds(api, values):
    r = api("POST", "/jobs", json={"kind": "gen.image", "params": {"workflow": "krea-txt2img", "values": values}})
    assert r.status_code == 400, values


def test_resume_in_billing_phase_marks_session_stopped(config, colab):
    api = Api(make_world(config, colab))
    s = api.add_session()
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    colab.alive = False
    api.world.jobs.update(stop["id"], state="running", runtime={"phase": "billing", "shutdown_requested": True})
    api2 = Api(make_world(config, colab))  # 세션은 아직 active 로 남은 채 재시작
    api2.run_all()
    assert api2("GET", f"/sessions/{s['id']}").json()["state"] == "stopped"
    assert api2("GET", f"/jobs/{stop['id']}").json()["state"] == "succeeded"


def _with_second_runtime(api, colab):
    from fakes import FakeColab
    other = FakeColab()
    base = colab.transport_factory
    api.world.transport_factory = lambda url: other.transport_factory(url) if "100.64.0.10" in url else base(url)
    return other


def test_stop_with_other_live_session(api, colab):
    s = api.add_session()
    _with_second_runtime(api, colab)
    api("POST", "/sessions", role="user", json={"gpu": "NVIDIA A100", "name": "other", "comfy_url": "http://100.64.0.10:8188"})
    colab.cli_mode = "stuck"  # 계정에 다른 런타임 하나가 계속 과금 중 (활성 런타임 1)
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    done = job(api, stop["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["billing_verified"] is False and done["result"]["other_active_sessions"] == 1


def test_hostname_pinned_to_checked_ip(api):
    r = api("POST", "/sessions", role="runtime", json={"gpu": "NVIDIA A100", "name": "dns", "comfy_url": "http://wm-colab.tail1234.ts.net:8188"})
    assert r.json()["comfy_url"] == "http://100.64.0.9:8188"


# ---------- 4차 리뷰 지적 회귀 테스트 ----------

def test_unknown_params_rejected(api):
    s = api.add_session()
    for kind, params in (("session.stop", {"session_id": s["id"], "values": {"prompt": 1}}),
                         ("gen.image", {"workflow": "krea-txt2img", "junk": "x"}),
                         ("gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x" * 300_000}})):
        assert api("POST", "/jobs", json={"kind": kind, "params": params}).status_code == 400, params


def test_dead_trusted_session_does_not_count(api, colab):
    s = api.add_session()
    other = _with_second_runtime(api, colab)
    api("POST", "/sessions", role="user", json={"gpu": "NVIDIA A100", "name": "other", "comfy_url": "http://100.64.0.10:8188"})
    other.alive = False  # 등록만 돼 있고 응답 없는 세션
    colab.cli_mode = "stuck"
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    assert job(api, stop["id"])["state"] == "failed"


def test_one_open_stop_per_session(api):
    s = api.add_session()
    assert api("POST", f"/sessions/{s['id']}/stop", role="agent").status_code == 202
    assert api("POST", f"/sessions/{s['id']}/stop", role="agent").status_code == 400


def test_transient_write_failure_retries(api, colab, monkeypatch):
    s = api.add_session()
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    store, orig, fails = api.world.jobs, api.world.jobs.transition, [1]

    def flaky(jid, allowed, **fields):
        if fails:
            fails.pop()
            raise OSError(28, "No space left on device")
        return orig(jid, allowed, **fields)
    monkeypatch.setattr(store, "transition", flaky)
    api.worker.retry_after = 0.0
    api.run_all()
    assert job(api, stop["id"])["state"] == "succeeded" and colab.shutdown_called


def test_inputs_quota(api, monkeypatch):
    api.world.inputs_quota = 10
    assert api("POST", "/inputs", files={"file": ("a.png", b"12345", "image/png")}).status_code == 201
    assert api("POST", "/inputs", files={"file": ("b.png", b"678901", "image/png")}).status_code == 507


# ---------- 근본 원인 수정 회귀 테스트 ----------

def test_remote_stall_is_disconnected():
    """전체 시간 상한은 없다. 아무 바이트도 오지 않으면 그때만 끊긴 것(disconnected)이다."""
    import socket
    import threading
    import time

    from world_maker.remote import ComfyClient, RemoteError

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen()
    stop = threading.Event()

    def silent():
        conn, _ = srv.accept()
        conn.recv(65536)
        stop.wait(5)
        conn.close()
    threading.Thread(target=silent, daemon=True).start()
    t = time.monotonic()
    with pytest.raises(RemoteError, match="응답 없음") as e:
        ComfyClient(f"http://127.0.0.1:{srv.getsockname()[1]}", timeout=1.0).system_stats()
    assert time.monotonic() - t < 3
    assert e.value.code == "disconnected"  # 멈춘 원격도 작업 탓이 아니다
    stop.set()
    srv.close()


def test_api_does_no_remote_io(api, colab):
    """API 는 원격을 부르지 않는다 — 원격이 멈춰도 확인·취소는 응답한다."""
    s = api.add_session()
    calls = []
    api.world.transport_factory = lambda url: calls.append(url) or None
    for path in ("/sessions?probe=true", f"/sessions/{s['id']}", "/state", "/billing?refresh=true", "/jobs"):
        assert api("GET", path).status_code == 200
    assert calls == [] and colab.cli_calls == 0


def test_stop_not_blocked_by_hung_generation(api, colab):
    """생성 줄(lane)이 원격에 묶여 있어도 제어 줄의 종료는 돈다."""
    import threading
    s = api.add_session()
    colab.delay_polls = 10**9  # 끝나지 않는 생성
    g = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.world.poll_interval = 0.01
    gen = threading.Thread(target=api.workers["gen"].run_once, daemon=True)
    gen.start()
    for _ in range(200):
        if job(api, g["id"])["state"] == "running":
            break
        threading.Event().wait(0.01)
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    assert api.workers["control"].run_once() is True
    assert job(api, stop["id"])["state"] == "succeeded" and colab.shutdown_called
    gen.join(timeout=5)  # 런타임이 내려가 생성 작업은 연결 오류로 끝난다
    assert job(api, g["id"])["state"] == "failed"


def test_remote_text_is_cleaned(api, colab):
    api.add_session()
    colab.fail_with = "bad \ud800 text"
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "failed" and "bad ? text" in done["error"]
    assert api("GET", f"/jobs/{j['id']}/logs").status_code == 200


def test_concurrent_stop_submissions_admit_one(api):
    import threading
    s = api.add_session()
    codes = []

    def go():
        codes.append(api("POST", f"/sessions/{s['id']}/stop", role="user").status_code)
    ts = [threading.Thread(target=go) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(codes) == [202] + [400] * 7


# ---------- 6차 리뷰: 원칙을 모든 경로에 ----------

def test_remote_response_size_uncapped():
    import httpx as _httpx
    from world_maker.remote import ComfyClient
    big = _httpx.MockTransport(lambda req: _httpx.Response(200, json={"pad": "x" * (9 * 1024 * 1024)}))
    assert len(ComfyClient("http://100.64.0.9:8188", big).system_stats()["pad"]) == 9 * 1024 * 1024


def test_partial_input_write_leaves_nothing(world, monkeypatch):
    import world_maker.files as files
    real_fsync = files.os.fsync

    def boom(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(files.os, "fsync", boom)
    with pytest.raises(OSError):
        world.save_input(b"0123456789" * 10, "pose.png")
    assert list(world.config.inputs_dir.iterdir()) == []  # 반쯤 쓴 파일이 원래 이름으로 남지 않음
    monkeypatch.setattr(files.os, "fsync", real_fsync)
    ref = world.save_input(b"0123456789" * 10, "pose.png")["ref"]
    assert world.input_path(ref).read_bytes() == b"0123456789" * 10


def test_cancel_request_survives_restart(config, colab):
    api = Api(make_world(config, colab))
    session = api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.world.jobs.update(j["id"], state="running", session_id=session["id"], runtime={"prompts": {"main": "p-missing"}})
    assert api("POST", f"/jobs/{j['id']}/cancel").status_code == 200
    api2 = Api(make_world(config, colab))  # 취소 요청 후 앱 재시작
    api2.run_all()
    assert api2("GET", f"/jobs/{j['id']}").json()["state"] == "cancelled"
    assert colab.prompts == {}  # 다시 큐에 넣지 않았다


def test_monitor_kick_refreshes_billing(world, colab):
    import time as _time
    m = world.monitor
    m.probe_every, m.billing_every = 10.0, 3600.0
    m.start()
    try:
        for _ in range(100):
            if colab.cli_calls >= 1:
                break
            _time.sleep(0.02)
        first = colab.cli_calls
        m.kick()
        for _ in range(100):
            if colab.cli_calls > first:
                break
            _time.sleep(0.02)
        assert colab.cli_calls > first  # 주기(1시간)를 기다리지 않고 kick 으로 다시 읽음
    finally:
        m.stop()


def test_unknown_kind_job_fails_instead_of_waiting_forever(api):
    j = api.world.jobs.create("gen.removed_kind", {}, "agent", None)
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "failed" and "알 수 없는 kind" in done["error"]


def test_cancel_with_failing_remote_cleanup_is_cancelled(api, colab):
    api.add_session()
    colab.delay_polls = 10**6
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    world = api.world
    orig = world.jobs.append_log

    def cancel_on_queue(jid, line):
        orig(jid, line)
        if "큐 등록" in line:
            world.cancel(jid, "user")
            colab.alive = False  # 원격 정리 호출이 실패하도록
    world.jobs.append_log = cancel_on_queue
    api.run_all()
    world.jobs.append_log = orig
    assert job(api, j["id"])["state"] == "cancelled"


@pytest.mark.parametrize("params", [{"workflow": "krea-txt2img", "values": "x"},
                                    {"workflow": "krea-txt2img", "arms": {"a": 1}, "axis": "seed"},
                                    {"workflow": 3}])
def test_params_schema_types(api, params):
    kind = "gen.ab" if "arms" in params else "gen.image"
    assert api("POST", "/jobs", json={"kind": kind, "params": params}).status_code == 400


# ---------- 7차 리뷰: 원격 모양 정규화, 기록 기준 취소 정리 ----------

def test_cancel_cleanup_uses_recorded_prompts_even_after_restart(config, colab):
    """재시작 뒤 입력 준비 단계에서 취소를 알아채도, 기록된 prompt 는 원격 큐에서 지운다."""
    (config.loras_dir / "a.safetensors").write_bytes(b"A")
    api = Api(make_world(config, colab))
    session = api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x", "lokr": "a.safetensors"}})
    api.world.jobs.update(j["id"], state="running", session_id=session["id"], runtime={"prompts": {"main": "p77"}})
    api("POST", f"/jobs/{j['id']}/cancel")
    api2 = Api(make_world(config, colab))
    api2.run_all()
    assert api2("GET", f"/jobs/{j['id']}").json()["state"] == "cancelled"
    assert colab.deleted == ["p77"]


def test_malformed_queue_during_cancel_still_cancelled(api, colab):
    api.add_session()
    colab.delay_polls = 10**6
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    world, orig = api.world, api.world.jobs.append_log

    def cancel_on_queue(jid, line):
        orig(jid, line)
        if "큐 등록" in line:
            world.cancel(jid, "user")
            colab.garbage.add("/queue")
    world.jobs.append_log = cancel_on_queue
    api.run_all()
    world.jobs.append_log = orig
    assert job(api, j["id"])["state"] == "cancelled"


def test_malformed_history_is_a_remote_error_not_internal(api, colab):
    api.add_session()
    colab.garbage.add("/history")
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "failed" and "모양이 올바르지 않음" in done["error"]
    assert "내부 오류" not in done["error"]


def test_unknown_session_id_rejected_at_submit(api):
    api.add_session()
    r = api("POST", "/jobs", json={"kind": "gen.image", "params": {"workflow": "krea-txt2img",
                                                                   "session_id": "ses_nope"}})
    assert r.status_code == 400


def test_cancelled_job_with_vanished_session_ends_cancelled(api, colab):
    s = api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}, "session_id": s["id"]})
    api.world.jobs.update(j["id"], state="running", session_id=s["id"])
    api("POST", f"/jobs/{j['id']}/cancel")
    api.world.sessions.update(s["id"], state="stopped")
    api.run_all()
    assert job(api, j["id"])["state"] == "cancelled"


# ---------- 8차 리뷰: 결과·정리는 작업이 어떻게 끝났든 같은 규칙 ----------

def test_cancel_during_remote_failure_is_cancelled_and_cleaned(api, colab):
    """취소 요청 직후 원격 호출이 실패해도 결과는 취소, 기록된 prompt 는 원격 큐에서 지운다."""
    api.add_session()
    colab.delay_polls = 10**6
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    world, orig = api.world, api.world.jobs.append_log
    real = colab.comfy

    def flaky(req):  # 취소 후 첫 /history 는 연결 오류, 정리 호출은 통과
        if req.url.path.startswith("/history/") and world.jobs.cancel_requested(j["id"]):
            import httpx as _httpx
            raise _httpx.ConnectError("drop", request=req)
        return real(req)
    colab.comfy = flaky

    def cancel_on_queue(jid, line):
        orig(jid, line)
        if "큐 등록" in line:
            world.jobs.request_cancel(jid)
    world.jobs.append_log = cancel_on_queue
    api.run_all()
    world.jobs.append_log = orig
    assert job(api, j["id"])["state"] == "cancelled"
    assert colab.deleted == ["p1"]


def test_failed_job_cleans_remote_prompt(api, colab):
    api.add_session()
    colab.delay_polls = 10**6
    colab.garbage.add("/history")  # 폴링이 RemoteError 로 실패
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    api.run_all()
    assert job(api, j["id"])["state"] == "failed"
    assert colab.deleted == ["p1"]  # 실패로 끝나도 원격에 prompt 를 남기지 않는다


def test_lost_connection_ends_as_disconnected_not_job_failure(api, colab):
    """11/28: 업로드 중 런타임이 tailnet 에서 사라졌다 (ReadError). 작업 탓이 아니므로 error_code 로 가른다."""
    api.add_session()
    colab.delay_polls = 10**6
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    real = colab.comfy

    def drop(req):
        if req.url.path.startswith("/history/"):
            raise httpx.ReadError("gone", request=req)
        return real(req)
    colab.comfy = drop
    api.run_all()
    got = job(api, j["id"])
    assert got["state"] == "failed" and got["error_code"] == "disconnected"


def test_malformed_remote_response_is_plain_failure(api, colab):
    api.add_session()
    colab.delay_polls = 10**6
    colab.garbage.add("/history")
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    api.run_all()
    assert job(api, j["id"])["error_code"] is None


def test_cleanup_deletes_even_when_queue_listing_is_malformed(api, colab):
    api.add_session()
    colab.delay_polls = 10**6
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    world, orig = api.world, api.world.jobs.append_log

    def cancel_on_queue(jid, line):
        orig(jid, line)
        if "큐 등록" in line:
            world.cancel(jid, "user")
            colab.garbage.add("/queue")
    world.jobs.append_log = cancel_on_queue
    api.run_all()
    world.jobs.append_log = orig
    assert job(api, j["id"])["state"] == "cancelled" and colab.deleted == ["p1"]


# ---------- 목록 정리 (보관) ----------

def test_archive_only_finished_jobs_and_never_gates(api, colab):
    s = api.add_session()
    done = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    queued = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "later"}})
    gate = api("POST", f"/sessions/{s['id']}/stop", role="agent").json()
    for jid in (queued["id"], gate["id"]):  # 대기·확인 대기 작업은 숨길 수 없다
        assert api("POST", f"/jobs/{jid}/archive", role="user").status_code == 400
    assert api("POST", f"/jobs/{done['id']}/archive", role="user").json()["archived"] is True
    visible = {j["id"] for j in api("GET", "/jobs").json()}
    assert done["id"] not in visible and {queued["id"], gate["id"]} <= visible
    assert [j["id"] for j in api("GET", "/jobs?archived=true").json()] == [done["id"]]
    assert api("POST", f"/jobs/{done['id']}/archive?archived=false", role="user").json()["archived"] is False


def test_archive_finished_bulk(api, colab):
    api.add_session()
    for p in ("a", "b"):
        submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": p}})
    api.run_all()
    pending = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "c"}})
    assert api("POST", "/jobs/archive-finished", role="user").json() == {"archived": 2}
    assert [j["id"] for j in api("GET", "/jobs").json()] == [pending["id"]]


def test_archive_only_stopped_sessions(api, colab):
    s = api.add_session()
    assert api("POST", f"/sessions/{s['id']}/archive", role="user").status_code == 400  # 활성 세션은 숨길 수 없다
    stop = api("POST", f"/sessions/{s['id']}/stop", role="user").json()
    api("POST", f"/jobs/{stop['id']}/confirm", role="user")
    api.run_all()
    assert api("POST", f"/sessions/{s['id']}/archive", role="user").status_code == 200
    assert api("GET", "/sessions").json() == []
    assert [x["id"] for x in api("GET", "/sessions?archived=true").json()] == [s["id"]]


def test_agent_archives(api, colab):
    api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    api.run_all()
    assert api("POST", f"/jobs/{j['id']}/archive", role="agent").status_code == 200
    assert api("POST", "/jobs/archive-finished", role="agent").status_code == 200


# ---------- 고정 조건은 접수 시점에 기록 ----------

def test_conditions_recorded_at_admission(api, colab):
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x", "seed": 3}})
    c = j["conditions"]
    assert c["workflow"] == "krea-txt2img" and c["values"]["seed"] == 3 and c["values"]["steps"] == 16
    ab = submit(api, "gen.ab", {"workflow": "krea-txt2img", "values": {"prompt": "y"},
                                "axis": "steps", "arms": [10, "20"]})
    c = ab["conditions"]
    assert c["axis"] == "steps" and c["arms"] == [10, 20] and "steps" not in c["fixed"]
    assert c["fixed"]["cfg"] == 1.0
    raw = submit(api, "gen.image", {"graph": {"1": {"class_type": "SaveImage", "inputs": {}}}}, role="user")
    assert raw["conditions"] is None  # 그래프 직접 지정은 조건을 알 수 없다


# ---------- 접수 시점 계획대로 실행 ----------

def test_runs_the_admitted_plan_even_if_template_changes(api, colab, config):
    import shutil
    wf = config.home / "wf"
    wf.mkdir()
    shutil.copy(config.workflows_dir / "krea-txt2img.json", wf)
    config.workflows_dir = wf
    api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    assert "plan" not in j and j["conditions"]["values"]["steps"] == 16
    t = json.loads((wf / "krea-txt2img.json").read_text())
    t["params"]["steps"]["default"] = 10  # 큐에 있는 동안 템플릿이 바뀜
    (wf / "krea-txt2img.json").write_text(json.dumps(t))
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "succeeded"
    assert colab.prompts["p1"]["8"]["inputs"]["steps"] == 16  # 기록된 조건 그대로 돌았다
    assert done["result"]["values"]["steps"] == done["conditions"]["values"]["steps"] == 16
    j2 = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    assert j2["conditions"]["template_sha256"] != done["conditions"]["template_sha256"]


def test_lokr_changed_after_admission_fails_loudly(api, colab, config):
    f = config.loras_dir / "a.safetensors"
    f.write_bytes(b"version-1")
    api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x", "lokr": "a.safetensors"}})
    sha1 = j["conditions"]["files"]["a.safetensors"]
    import os as _os
    f.write_bytes(b"version-2-different")
    _os.utime(f, ns=(1, 1))  # mtime 도 바뀐 것으로 (캐시 키)
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "failed" and "접수 뒤 바뀌었습니다" in done["error"]
    assert colab.prompts == {} and colab.loras == {}
    j2 = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x", "lokr": "a.safetensors"}})
    assert j2["conditions"]["files"]["a.safetensors"] != sha1  # 같은 이름이라도 비교에서 다른 조건


def test_lokr_overwrite_with_same_size_and_mtime_is_detected(api, colab, config):
    import os as _os
    f = config.loras_dir / "a.safetensors"
    f.write_bytes(b"AAAA")
    st = f.stat()
    api.add_session()
    j1 = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x", "lokr": "a.safetensors"}})
    f.write_bytes(b"BBBB")  # 같은 크기
    _os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))  # 같은 mtime 으로 되돌림
    j2 = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x", "lokr": "a.safetensors"}})
    assert j1["conditions"]["files"]["a.safetensors"] != j2["conditions"]["files"]["a.safetensors"]


def test_job_without_plan_fails_cleanly_and_cleans_remote(api, colab):
    session = api.add_session()
    j = api.world.jobs.create("gen.image", {"workflow": "krea-txt2img"}, "agent", None)
    api.world.jobs.update(j["id"], state="running", session_id=session["id"], runtime={"prompts": {"main": "p9"}})
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "failed" and "실행 계획이 없는" in done["error"]
    assert colab.deleted == ["p9"]  # 실패해도 원격 정리는 돈다


def test_template_digest_ignores_description(api, config):
    import shutil
    wf = config.home / "wf"
    wf.mkdir()
    shutil.copy(config.workflows_dir / "krea-txt2img.json", wf)
    config.workflows_dir = wf
    a = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    t = json.loads((wf / "krea-txt2img.json").read_text())
    t["description"] = "설명만 바꿈"
    (wf / "krea-txt2img.json").write_text(json.dumps(t))
    b = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    assert a["conditions"]["template_sha256"] == b["conditions"]["template_sha256"]


def test_conditions_mark_file_params_by_type(api, config):
    (config.loras_dir / "a.safetensors").write_bytes(b"A")
    j = submit(api, "gen.image", {"workflow": "krea-txt2img",
                                  "values": {"prompt": "a.safetensors", "lokr": "a.safetensors"}})
    assert j["conditions"]["file_params"] == ["lokr"]  # prompt 가 파일 이름과 같아도 파일 파라미터가 아니다


# ---------- Muse 리허설 보완 ----------

def test_lora_sha_endpoints(api, config):
    (config.loras_dir / "a.safetensors").write_bytes(b"A" * 10)
    assert api("GET", "/loras").json() == [{"name": "a.safetensors", "bytes": 10, "sha256": None}]
    info = api("GET", "/loras/a.safetensors").json()
    assert info["sha256"] == hashlib.sha256(b"A" * 10).hexdigest()
    assert api("GET", "/loras").json()[0]["sha256"] == info["sha256"]  # 한 번 계산하면 목록에도
    assert api("GET", "/loras/missing.safetensors").status_code == 404


def test_manifest_is_self_contained_and_arm_numbering(api, colab, config):
    (config.loras_dir / "a.safetensors").write_bytes(b"A")
    api.add_session()
    j = submit(api, "gen.ab", {"workflow": "krea-txt2img", "values": {"prompt": "p", "lokr": "a.safetensors"},
                               "axis": "lokr_strength", "arms": [0.6, 0.8]})
    api.run_all()
    done = job(api, j["id"])
    assert [o["name"] for o in done["outputs"]] == [f"arm0-0.6/{DAY}-001.png", f"arm1-0.8/{DAY}-002.png"]
    m = json.loads(api("GET", f"/jobs/{j['id']}/manifest").content)
    assert m["conditions"] == done["conditions"] and m["conditions"]["files"]["a.safetensors"]
    assert m["session_id"] == done["session_id"] and m["created_by"] == "agent"
    for o in done["outputs"]:  # 이름의 '/' 는 그대로 경로로 받는다
        assert hashlib.sha256(api("GET", f"/jobs/{j['id']}/outputs/{o['name']}").content).hexdigest() == o["sha256"]


@pytest.mark.parametrize("role", ["agent", "user"])
def test_build_pack_kind_is_gone(api, role):
    submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "queued"}})
    before = api.world.jobs.all()
    response = api("POST", "/jobs", role=role,
                   json={"kind": "factory.build_pack", "params": {"pack": "haneul"}})
    assert response.status_code == 400, response.text
    assert "알 수 없는 kind" in response.json()["detail"]
    assert api.world.jobs.all() == before
    response = api("GET", "/kinds", role=role)
    assert response.status_code == 200, response.text
    kinds = response.json()
    assert "factory.build_pack" not in {k["kind"] for k in kinds}
    assert all(k["gate"] is None for k in kinds)


def test_kinds_describe_params(api):
    kinds = {k["kind"]: k for k in api("GET", "/kinds").json()}
    assert kinds["session.stop"]["params"] == {"session_id": "string"} and kinds["session.stop"]["gate"] is None
    assert kinds["session.start"]["gate"] is None
    assert kinds["gen.ab"]["params"]["arms"] == "array" and kinds["gen.ab"]["lane"] == "gen"


def test_job_shape_is_uniform_and_template_digest_is_checkable(api):
    s = api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}, "session_id": s["id"]})
    assert j["session_id"] == s["id"] and j["archived"] is False and j["cancel_requested"] is False
    unpinned = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "y"}})
    assert "session_id" in unpinned and unpinned["session_id"] is None
    wf = {w["name"]: w for w in api("GET", "/workflows").json()}
    assert wf["krea-txt2img"]["template_sha256"] == j["conditions"]["template_sha256"]


def test_output_names_unique_even_with_legacy_numbering(api, colab):
    from world_maker.kinds.gen import _collect
    from world_maker.worker import JobContext
    session = api.add_session()
    j = api.world.jobs.create("gen.ab", {"workflow": "krea-txt2img", "axis": "seed", "arms": [1, 2]}, "agent", None)
    # 이전 버전처럼 전역 번호로 이미 하나 회수된 상태
    api.world.jobs.update(j["id"], outputs=[{"name": "arm1-2/0001.png", "sha256": "x", "bytes": 1, "node": "11",
                                             "remote": "wm/a.png", "remote_sha256": None, "verified": False}])
    colab.outputs["wm/b.png"] = b"\x89PNGb"
    colab.outputs["wm/c.png"] = b"\x89PNGc"
    ctx = JobContext(api.world, j["id"], api.world.sessions.get(session["id"]))
    sidecar = None
    names = _collect(ctx, [{"node": "11", "filename": "b.png", "subfolder": "wm"},
                           {"node": "11", "filename": "c.png", "subfolder": "wm"}],
                     api.world.comfy(ctx.session), sidecar, prefix="arm1-2/")
    assert names == [f"arm1-2/{DAY}-001.png", f"arm1-2/{DAY}-002.png"]  # 옛 번호와도, 서로도 겹치지 않는다


def test_stop_unknown_session_404_and_ab_rejects_graph(api):
    assert api("POST", "/sessions/ses_nope/stop", role="agent").status_code == 404
    r = api("POST", "/jobs", role="user", json={"kind": "gen.ab", "params": {
        "graph": {"1": {"class_type": "SaveImage", "inputs": {}}}, "axis": "seed", "arms": [1, 2]}})
    assert r.status_code == 400 and "graph" in r.json()["detail"]


def test_session_named_by_date_and_generation_fetches_required_models(api, colab):
    s = api.add_session()
    assert s["name"] == f"{datetime.now():%Y-%m-%d} (1)" and s["host"] == "wm-colab"
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "p"}})
    api.run_all()
    assert job(api, j["id"])["state"] == "succeeded"
    assert colab.fetch_requests and all(m["dest"] in colab.models for m in colab.fetch_requests[0])
    count = colab.fetch_count
    again = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "p"}})
    api.run_all()
    assert job(api, again["id"])["state"] == "succeeded"
    assert colab.fetch_count == count and colab.fetch_requests[0] == colab.fetch_requests[1]
    assert "models_pending" not in s and "build" not in s
    assert api.add_session(sidecar=False)["name"] == f"{datetime.now():%Y-%m-%d} (2)"


def test_job_fails_when_runtime_could_not_fetch_its_model(api, colab, monkeypatch):
    api.add_session()
    original = colab.sidecar
    def fail(req):
        response = original(req)
        if req.url.path == "/models/fetch" and json.loads(req.content)["models"]:
            dest = json.loads(req.content)["models"][0]["dest"]
            colab.models.pop(dest, None)
            colab.fetch_errors[dest] = "aria2c exit 3"
        return response
    monkeypatch.setattr(colab, "sidecar", fail)
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "p"}})
    api.run_all()
    done = job(api, j["id"])
    assert done["state"] == "failed" and "aria2c exit 3" in done["error"]
    assert colab.fetch_requests[-1] == [] and colab.prompts == {}


@pytest.mark.parametrize("bundles,count", [(["smoke"], 1), (["smoke", "qwen-llm"], 2)])
def test_session_change_models_downloads_missing(api, colab, bundles, count):
    from world_maker import colabcli
    s = api.add_session()
    dest = "checkpoints/v1-5-pruned-emaonly-fp16.safetensors"
    params = {"session_id": s["id"], "bundles": bundles}
    for iteration in range(2):
        change = submit(api, "session.change_models", params)
        assert change["state"] == "queued" and change["gate"] is None
        api.run_all()
        done = job(api, change["id"])
        assert done["state"] == "succeeded", done["error"]
        assert done["result"]["bundles"] == params["bundles"]
        assert dest in colab.models
        if "qwen-llm" in bundles:
            assert colab.llms and colab.gpu_requests == ["llm"] * (iteration + 1)
        else:
            assert colab.llms == [] and colab.gpu_requests == []  # 파일 받기에는 GPU 넘기기 없음.
        assert colab.fetch_count == count
        assert colab.fetch_requests[-1] == colabcli.bundle_models(params["bundles"])


@pytest.mark.parametrize("params", [{"bundles": ["smoke"]}, {"bundles": ["nope"]}, {"bundles": [1]}, {}])
def test_session_change_models_rejects_invalid_bundle_or_session(api, params):
    s = api.add_session()
    if params.get("bundles") != ["smoke"]:
        params = {"session_id": s["id"], **params}
    r = api("POST", "/jobs", json={"kind": "session.change_models", "params": params})
    assert r.status_code == 400


@pytest.fixture
def idle_clock(api, monkeypatch):
    from world_maker.monitor import Monitor
    current = datetime(2026, 11, 14, tzinfo=timezone.utc)

    def advance(minutes):
        nonlocal current
        current += timedelta(minutes=minutes)

    monkeypatch.setattr("world_maker.store.now", lambda: current.isoformat())
    monkeypatch.setattr("world_maker.core.now", lambda: current.isoformat())
    api.world.monitor = Monitor(api.world, clock=lambda: current)
    return advance


def test_idle_stop_submits_once_and_runs(api, colab, idle_clock):
    assert api.world.idle_stop_after == 600.0
    s = api.add_session()
    m = api.world.monitor
    idle_clock(9)
    assert m.stop_idle() == []
    idle_clock(2)
    [stop] = m.stop_idle()
    assert stop["kind"] == "session.stop" and stop["created_by"] == "server"
    assert stop["session_id"] == s["id"] and stop["state"] == "queued"
    assert m.stop_idle() == []
    log = api("GET", f"/jobs/{stop['id']}/logs").text
    assert "유휴 자동 종료" in log and s["updated_at"] in log and "11.0분" in log
    api.run_all()
    done = job(api, stop["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["billing_verified"] and colab.shutdown_called
    assert api.world.sessions.get(s["id"])["state"] == "stopped"


@pytest.mark.parametrize("state", ["queued", "awaiting_confirm", "running"])
def test_idle_stop_protects_only_bound_generation_and_counts_completion(api, idle_clock, state):
    s = api.add_session()
    other = api("POST", "/sessions", role="runtime", json={"name": "other", "comfy_url": "http://100.64.0.10:8188",
        "sidecar_url": "http://100.64.0.10:8189", "sidecar_token": SIDECAR_TOKEN, "gpu": "A100"}).json()
    g = submit(api, "gen.image", {"workflow": "krea-txt2img", "session_id": s["id"]})
    api.world.jobs.update(g["id"], state=state)
    # 세션 미정 대기는 어느 세션도 묶지 않는다.
    submit(api, "gen.image", {"workflow": "krea-txt2img"})
    idle_clock(60)
    [stop] = api.world.monitor.stop_idle()
    assert stop["session_id"] == other["id"]
    api.world.jobs.update(g["id"], state="succeeded")
    idle_clock(9)
    assert api.world.monitor.stop_idle() == []
    idle_clock(2)
    [stop] = api.world.monitor.stop_idle()
    assert stop["session_id"] == s["id"]


@pytest.mark.parametrize("utilization", [90, 10, 9, None])
def test_idle_stop_counts_last_busy_gpu_probe(api, colab, idle_clock, utilization):
    s = api.add_session()
    m = api.world.monitor
    idle_clock(9)
    colab.gpu_utilization = utilization
    m.refresh_probes()
    assert m.probe_of(s["id"])["sidecar"]["gpu"].get("utilization") == utilization
    idle_clock(2)
    colab.gpu_utilization = 0
    m.refresh_probes()
    if utilization is not None and utilization >= 10:
        assert m.stop_idle() == []
        idle_clock(9)
    [stop] = m.stop_idle()
    assert stop["session_id"] == s["id"]
    api.world.sessions.update(s["id"], state="stopped")
    m.refresh_probes()
    assert s["id"] not in m._gpu_busy


def test_idle_stop_requires_sidecar(api, idle_clock):
    api.add_session(sidecar=False)
    idle_clock(60)
    assert api.world.monitor.stop_idle() == []


def test_idle_stop_counts_monitor_restart(api, idle_clock):
    from world_maker.monitor import Monitor
    api.add_session()
    idle_clock(60)
    api.world.monitor = Monitor(api.world, clock=api.world.monitor.clock)
    idle_clock(9)
    assert api.world.monitor.stop_idle() == []
    idle_clock(2)
    assert len(api.world.monitor.stop_idle()) == 1


def test_idle_stop_no_sessions_does_not_read_jobs(api, monkeypatch):
    def unexpected():
        pytest.fail("활성 세션이 없으면 작업을 읽지 않는다")
    monkeypatch.setattr(api.world.jobs, "all", unexpected)
    assert api.world.monitor.stop_idle() == []


@pytest.mark.parametrize("kind", ["session.change_models", "session.stop"])
def test_idle_stop_protects_session_bound_jobs_and_retries(api, idle_clock, kind):
    s = api.add_session()
    params = {"session_id": s["id"]}
    if kind == "session.change_models":
        params["bundles"] = ["smoke"]
    j = submit(api, kind, params)
    idle_clock(60)
    assert api.world.monitor.stop_idle() == []
    api.world.jobs.update(j["id"], state="failed")
    idle_clock(9)
    assert api.world.monitor.stop_idle() == []
    idle_clock(2)
    assert len(api.world.monitor.stop_idle()) == 1


@pytest.mark.parametrize("archived", [True, False])
def test_idle_stop_counts_finished_job_record_updates(api, idle_clock, archived):
    s = api.add_session()
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "session_id": s["id"]})
    api.run_all()
    idle_clock(9)
    api.world.archive_job(j["id"], "user", archived=archived)
    if not archived:
        # 복원도 실제 변경이어야 updated_at 이 바뀐다.
        api.world.archive_job(j["id"], "user", archived=True)
        api.world.archive_job(j["id"], "user", archived=False)
    idle_clock(9)
    assert api.world.monitor.stop_idle() == []
    idle_clock(2)
    assert len(api.world.monitor.stop_idle()) == 1


def test_idle_stop_is_called_by_monitor_loop(api, monkeypatch):
    import threading
    s = api.add_session()
    api.world.idle_stop_after = 0
    admitted = threading.Event()
    append_log = api.world.jobs.append_log

    def signal_admission(jid, line):
        append_log(jid, line)
        if line.startswith("유휴 자동 종료:"):
            admitted.set()  # 실제 접수와 사유 로그 저장 뒤에만 알린다.

    monkeypatch.setattr(api.world.jobs, "append_log", signal_admission)
    m = api.world.monitor
    m.start()
    try:
        assert admitted.wait(2), "감시 스레드의 자동 종료 접수가 완료되지 않았습니다"
        stops = [j for j in api.world.jobs.all() if j["kind"] == "session.stop"]
        assert len(stops) == 1
        assert stops[0]["created_by"] == "server" and stops[0]["session_id"] == s["id"]
    finally:
        m.stop()


# ---------- 직접 사용 표시와 세션별 유휴 기한 ----------

def test_direct_use_renews_long_idle_limit(api, idle_clock):
    s = api.add_session()
    assert s["direct_use_at"] is None and s["idle_stop_after"] == 600
    assert api.world.direct_use_stop_after == 3600.0
    path = f"/sessions/{s['id']}/direct-use"
    marked = api("POST", path, role="user")
    assert marked.status_code == 200, marked.text
    first = marked.json()
    assert first["direct_use_at"] == first["updated_at"]
    assert first["direct_use_at"] is not None and first["idle_stop_after"] == 3600
    assert api.world.sessions.get(s["id"])["direct_use_at"] == first["direct_use_at"]
    idle_clock(59)
    assert api.world.monitor.stop_idle() == []

    renewed = api("POST", path, role="user")
    assert renewed.status_code == 200, renewed.text
    second = renewed.json()
    assert second["direct_use_at"] != first["direct_use_at"]
    assert second["updated_at"] == second["direct_use_at"]
    idle_clock(59)
    assert api.world.monitor.stop_idle() == []
    idle_clock(2)
    [stop] = api.world.monitor.stop_idle()
    assert stop["kind"] == "session.stop" and stop["created_by"] == "server"
    assert stop["session_id"] == s["id"] and stop["state"] == "queued"
    assert api.world.monitor.stop_idle() == []
    assert [j["id"] for j in api.world.jobs.all()] == [stop["id"]]


def test_direct_use_clear_starts_short_idle_limit(api, idle_clock):
    s = api.add_session()
    path = f"/sessions/{s['id']}/direct-use"
    marked = api("POST", path, role="user")
    assert marked.status_code == 200 and marked.json()["direct_use_at"] is not None
    idle_clock(59)
    cleared = api("POST", path + "?on=false", role="user")
    assert cleared.status_code == 200, cleared.text
    after = cleared.json()
    assert after["direct_use_at"] is None and after["idle_stop_after"] == 600
    assert after["updated_at"] != marked.json()["updated_at"]
    idle_clock(9)
    assert api.world.monitor.stop_idle() == []
    idle_clock(2)
    [stop] = api.world.monitor.stop_idle()
    assert stop["created_by"] == "server" and stop["session_id"] == s["id"]


def test_direct_use_survives_reregistration_and_restart(api, config, colab, idle_clock):
    from world_maker.monitor import Monitor

    s = api.add_session()
    marked = api("POST", f"/sessions/{s['id']}/direct-use", role="user")
    assert marked.status_code == 200, marked.text
    direct_use_at = marked.json()["direct_use_at"]
    assert direct_use_at is not None
    idle_clock(1)
    again = api.add_session()
    assert again["id"] == s["id"] and again["direct_use_at"] == direct_use_at
    assert again["idle_stop_after"] == 3600
    idle_clock(120)
    restored = Api(make_world(config, colab))
    restored.world.monitor = Monitor(restored.world, clock=api.world.monitor.clock)
    detail = restored("GET", f"/sessions/{s['id']}").json()
    assert detail["direct_use_at"] == direct_use_at and detail["idle_stop_after"] == 3600
    for sessions in (restored("GET", "/sessions").json(),
                     restored("GET", "/state").json()["sessions"]):
        [session] = sessions
        assert session["id"] == s["id"]
        assert session["direct_use_at"] == direct_use_at and session["idle_stop_after"] == 3600
    idle_clock(59)
    assert restored.world.monitor.stop_idle() == []
    idle_clock(2)
    [stop] = restored.world.monitor.stop_idle()
    assert stop["created_by"] == "server" and stop["session_id"] == s["id"]


def test_direct_use_by_agent_not_runtime(api, idle_clock):
    s = api.add_session()
    path = f"/sessions/{s['id']}/direct-use"
    before = api.world.sessions.get(s["id"])
    assert api("POST", path, role="runtime").status_code == 403
    assert api.world.sessions.get(s["id"]) == before
    assert api("POST", path, role="agent").status_code == 200
    assert api.world.sessions.get(s["id"])["direct_use_at"]


@pytest.mark.parametrize("on", [True, False])
def test_direct_use_missing_session_is_404(api, on):
    response = api("POST", f"/sessions/ses_nope/direct-use?on={str(on).lower()}", role="user")
    assert response.status_code == 404, response.text
    assert api.world.sessions.all() == [] and api.world.jobs.all() == []


@pytest.mark.parametrize("state", ["queued", "awaiting_confirm", "running"])
def test_direct_use_cannot_mark_during_open_stop_but_can_clear(api, colab, idle_clock, state):
    s = api.add_session()
    path = f"/sessions/{s['id']}/direct-use"
    assert api("POST", path, role="user").status_code == 200
    stop = submit(api, "session.stop", {"session_id": s["id"]}, role="user")
    api.world.jobs.update(stop["id"], state=state)
    assert job(api, stop["id"])["state"] == state
    before = api.world.sessions.get(s["id"])
    assert before["direct_use_at"] is not None
    gpu_requests = list(colab.gpu_requests)
    idle_clock(1)
    response = api("POST", path, role="user")
    assert response.status_code == 400, response.text
    assert "종료" in response.json()["detail"]
    assert stop["id"] in response.json()["detail"] and state in response.json()["detail"]
    assert colab.gpu_requests == gpu_requests
    assert api.world.sessions.get(s["id"]) == before
    cleared = api("POST", path + "?on=false", role="user")
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["direct_use_at"] is None and cleared.json()["idle_stop_after"] == 600
    assert job(api, stop["id"])["state"] == state


@pytest.mark.parametrize("on", [True, False])
def test_direct_use_rejects_stopped_session(api, idle_clock, on):
    s = api.add_session()
    path = f"/sessions/{s['id']}/direct-use"
    assert api("POST", path, role="user").status_code == 200
    stop = submit(api, "session.stop", {"session_id": s["id"]}, role="user")
    api.run_all()
    assert job(api, stop["id"])["state"] == "succeeded"
    before = api.world.sessions.get(s["id"])
    assert before["state"] == "stopped" and before["direct_use_at"] is not None
    idle_clock(1)
    response = api("POST", path + f"?on={str(on).lower()}", role="user")
    assert response.status_code == 400, response.text
    assert api.world.sessions.get(s["id"]) == before


@pytest.mark.parametrize("endpoint", ["session", "jobs"])
def test_direct_use_blocks_agent_stop_until_cleared(api, idle_clock, endpoint):
    s = api.add_session()
    path = f"/sessions/{s['id']}/direct-use"
    marked = api("POST", path, role="user")
    assert marked.status_code == 200 and marked.json()["direct_use_at"] is not None
    route = f"/sessions/{s['id']}/stop" if endpoint == "session" else "/jobs"
    kwargs = {} if endpoint == "session" else {"json": {
        "kind": "session.stop", "params": {"session_id": s["id"]}}}
    before = api.world.jobs.all()
    response = api("POST", route, role="agent", **kwargs)
    assert response.status_code == 400, response.text
    assert "사용자에게 요청" in response.json()["detail"]
    assert api.world.jobs.all() == before
    assert api("POST", path + "?on=false", role="user").status_code == 200
    accepted = api("POST", route, role="agent", **kwargs)
    assert accepted.status_code == 202, accepted.text
    assert accepted.json()["created_by"] == "agent" and accepted.json()["session_id"] == s["id"]


@pytest.mark.parametrize("endpoint", ["session", "jobs"])
def test_direct_use_allows_user_stop(api, idle_clock, endpoint):
    s = api.add_session()
    marked = api("POST", f"/sessions/{s['id']}/direct-use", role="user")
    assert marked.status_code == 200 and marked.json()["direct_use_at"] is not None
    route = f"/sessions/{s['id']}/stop" if endpoint == "session" else "/jobs"
    kwargs = {} if endpoint == "session" else {"json": {
        "kind": "session.stop", "params": {"session_id": s["id"]}}}
    response = api("POST", route, role="user", **kwargs)
    assert response.status_code == 202, response.text
    assert response.json()["created_by"] == "user" and response.json()["session_id"] == s["id"]


@pytest.mark.parametrize("exclude", ["direct", "stopping", "no_sidecar", "wrong_gpu"])
def test_picker_uses_latest_eligible_gpu_session(api, exclude):
    one = api.add_session()
    other = api("POST", "/sessions", role="runtime", json={"name": "other", "gpu": "NVIDIA A100",
        "comfy_url": "http://100.64.0.10:8188", "sidecar_url": "http://100.64.0.10:8189", "sidecar_token": "other"}).json()
    work = submit(api, "gen.image", {"workflow": "krea-txt2img"})
    with api.world.admit:
        assert api.world.pick_session(api.world.jobs.get(work["id"]))["id"] == other["id"]
        if exclude == "direct":
            api.world.sessions.update(other["id"], direct_use_at="user-turn")
        elif exclude == "stopping":
            api.world.submit("session.stop", {"session_id": other["id"]}, "agent")
        elif exclude == "no_sidecar":
            api.world.sessions.update(other["id"], sidecar_url=None)
        else:
            api.world.sessions.update(other["id"], gpu="NVIDIA L4")
        assert api.world.pick_session(api.world.jobs.get(work["id"]))["id"] == one["id"]
        pinned = {**api.world.jobs.get(work["id"]), "params": {"session_id": other["id"]}}
        if exclude == "direct":
            assert api.world.pick_session(pinned) is None
        else:
            from world_maker.core import JobError
            with pytest.raises(JobError):
                api.world.pick_session(pinned)


def test_explicit_session_waits_for_direct_use_and_rejects_open_stop(api):
    s = api.add_session()
    api.world.mark_direct_use(s["id"], "user")
    work = submit(api, "gen.image", {"workflow": "krea-txt2img", "session_id": s["id"]})
    assert not api.workers["gen"].run_once()
    assert job(api, work["id"])["state"] == "queued"
    api.world.mark_direct_use(s["id"], "user", False)
    stop = submit(api, "session.stop", {"session_id": s["id"]})
    assert api("POST", "/jobs", json={"kind": "gen.image", "params": {
        "workflow": "krea-txt2img", "session_id": s["id"]}}).status_code == 400
    assert api.workers["gen"].run_once()
    assert job(api, work["id"])["state"] == "failed"
    assert job(api, stop["id"])["state"] == "queued"


@pytest.mark.parametrize("action", ["direct", "idle"])
def test_session_selection_and_running_are_one_admission(api, colab, monkeypatch, idle_clock, action):
    import threading

    from world_maker.core import JobError, Kind
    s = api.add_session()
    idle_clock(11)
    picked, attempted, handling, finish = (threading.Event() for _ in range(4))
    results = []
    lock = api.world.admit
    class Admission:
        def __enter__(self):
            if threading.current_thread().name == "competing":
                attempted.set()
            lock.acquire()
        def __exit__(self, *args):
            lock.release()
    monkeypatch.setattr(api.world, "admit", Admission())
    choose = api.world.pick_session
    def select(j):
        result = choose(j)
        picked.set()
        assert attempted.wait(2)
        return result
    monkeypatch.setattr(api.world, "pick_session", select)
    def handler(ctx):
        handling.set()
        assert finish.wait(2)
    api.world.kinds["test.atomic"] = Kind("test.atomic", handler, lambda *a: None)
    work = api.world.submit("test.atomic", {}, "user")
    def competing():
        assert picked.wait(2)
        try:
            results.append(api.world.mark_direct_use(s["id"], "user") if action == "direct" else api.world.monitor.stop_idle())
        except JobError as e:
            results.append(str(e))
    rival = threading.Thread(target=competing, name="competing")
    worker = threading.Thread(target=api.workers["gen"].run_once)
    rival.start()
    worker.start()
    try:
        assert handling.wait(2)
        rival.join(2)
        assert not rival.is_alive()
        assert job(api, work["id"])["state"] == "running"
        assert job(api, work["id"])["session_id"] == s["id"]
        assert results == (["이 세션에서 실행 중인 작업이 있습니다."] if action == "direct" else [[]])
        assert not api.world.sessions.get(s["id"]).get("direct_use_at")
        assert not api.world.stopping(s["id"])
        assert colab.gpu_requests == []  # 일반 running 거절도 넘기기 전에 끝난다.
    finally:
        finish.set()
        rival.join(2)
        worker.join(2)
    assert not worker.is_alive()


def test_direct_use_handoff_failure_is_retained_on_card(api, monkeypatch):
    from world_maker.remote import RemoteError, SidecarClient
    s = api.add_session()
    def fail(*a):
        raise RemoteError("GPU 종료 120초 기한")
    monkeypatch.setattr(SidecarClient, "gpu", fail)
    response = api("POST", f"/sessions/{s['id']}/direct-use", role="user")
    assert response.status_code == 400
    card = api("GET", f"/sessions/{s['id']}").json()
    assert card["direct_use_at"] and "120초" in card["direct_use_error"]



def test_create_app_workers_serialize_all_gpu_jobs_but_external_prompt_runs(api):
    import threading

    from world_maker.store import TERMINAL
    world = api.world
    first = api.add_session()
    second = api("POST", "/sessions", role="runtime", json={"name": "other", "gpu": "A100",
        "comfy_url": "http://100.64.0.10:8188", "sidecar_url": "http://100.64.0.10:8189", "sidecar_token": "other"}).json()
    entered, finish, external_done = (threading.Event() for _ in range(3))
    lock = threading.Lock()
    active, maximum, order = [0], [0], []
    def gpu_job(ctx):
        with lock:
            active[0] += 1
            maximum[0] = max(maximum[0], active[0])
            order.append(ctx.job["kind"])
        if ctx.job["kind"] == "gen.image":
            entered.set()
            assert finish.wait(3)
        with lock:
            active[0] -= 1
    def prompt_job(ctx):
        if world.uses_session(ctx.job):
            return gpu_job(ctx)
        external_done.set()
    world.kinds["gen.image"].handler = gpu_job
    world.kinds["kiln.bake"].handler = gpu_job
    world.kinds["session.change_models"].handler = gpu_job
    world.kinds["prompt.write"].handler = prompt_job
    jobs = [world.jobs.create("gen.image", {"session_id": first["id"]}, "user", None),
            world.jobs.create("prompt.write", {"session_id": second["id"]}, "user", None,
                              plan={"model": {"session": True}}),
            world.jobs.create("kiln.bake", {"session_id": second["id"]}, "user", None),
            world.jobs.create("session.change_models", {"session_id": first["id"]}, "user", None)]
    external = world.jobs.create("prompt.write", {}, "user", None, plan={"model": {"session": False}})
    assert all(world.lane_of(j) == "gen" for j in jobs)
    assert world.lane_of(external) == "prompt"
    gen, prompt = api.workers["gen"], api.workers["prompt"]
    gen.start()
    prompt.start()
    try:
        assert entered.wait(2) and external_done.wait(2)
        assert world.jobs.get(jobs[0]["id"])["state"] == "running"
        assert all(world.jobs.get(j["id"])["state"] == "queued" for j in jobs[1:])
        finish.set()
        import time
        deadline = time.monotonic() + 3
        while True:
            seq = world.events.seq
            if all(world.jobs.get(j["id"])["state"] in TERMINAL for j in jobs):
                break
            assert time.monotonic() < deadline
            world.events.wait(seq, deadline - time.monotonic())
        assert maximum == [1] and order == [j["kind"] for j in jobs]
        assert all(world.jobs.get(j["id"])["state"] == "succeeded" for j in jobs)
    finally:
        finish.set()
        gen.stop()
        prompt.stop()
    # 재개 running도 고정된 외부 모델이므로 prompt 워커가 맡는다.
    world.jobs.update(external["id"], state="running")
    assert api.workers["prompt"].run_once()
    assert world.jobs.get(external["id"])["state"] == "succeeded"


def test_work_waits_for_other_gpu_start_instead_of_opening_another(api, monkeypatch):
    monkeypatch.setenv("TS_AUTHKEY", "test-key")
    api.world.app_url = "http://100.64.0.1:8765"
    start = api.world.submit("session.start", {"gpu": "L4"}, "user")
    work = submit(api, "gen.image", {"workflow": "krea-txt2img"})
    assert not api.workers["gen"].run_once()
    assert api.world.jobs.get(work["id"])["runtime"] == {}
    assert [j["id"] for j in api.world.jobs.all() if j["kind"] == "session.start"] == [start["id"]]



@pytest.mark.parametrize("kind", ["gen.image", "gen.ab"])
def test_generation_manifest_failure_clears_model_request(api, colab, monkeypatch, kind):
    from world_maker.kinds import gen
    api.add_session()
    def fail(*args):
        raise OSError("manifest write failure")
    monkeypatch.setattr(gen, "_write_manifest", fail)
    params = {"workflow": "krea-txt2img"}
    if kind == "gen.ab":
        params.update(axis="seed", arms=[1, 2])
    queued = submit(api, kind, params)
    api.run_all()
    done = job(api, queued["id"])
    assert done["state"] == "failed" and "manifest write failure" in done["error"]
    assert done["outputs"]  # 실제 실행·회수 뒤 게시 실패까지 도달했다.
    assert colab.fetch_requests[0] and colab.fetch_requests[-1] == []



@pytest.mark.parametrize("later", ["unchanged", "clear", "retry", "stop_failed"])
def test_direct_handoff_wait_keeps_other_control_independent(api, colab, monkeypatch, later):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from world_maker.remote import SidecarClient
    world = api.world
    first = api.add_session()
    _with_second_runtime(api, colab)
    second = api("POST", "/sessions", role="runtime", json={"name": "other", "gpu": "NVIDIA A100",
        "comfy_url": "http://100.64.0.10:8188", "sidecar_url": "http://100.64.0.10:8189",
        "sidecar_token": SIDECAR_TOKEN}).json()
    world.billing_timeout = 0
    # 시각이 같아도 후속 요청은 별개의 명령이다.
    monkeypatch.setattr("world_maker.core.now", lambda: "2026-11-15T00:00:00+00:00")
    entered, release, independent_done = (threading.Event() for _ in range(3))
    lock, calls = threading.Lock(), []
    def gpu(sc, target):
        with lock:
            calls.append(target)
            first_call = len(calls) == 1
        if first_call:
            entered.set()
            assert release.wait(5)
            return {"for": target}
        return {"error": "새 요청 실패"}
    monkeypatch.setattr(SidecarClient, "gpu", gpu)
    def independent():
        response = api("POST", f"/sessions/{second['id']}/stop", role="user")
        assert response.status_code == 202, response.text
        stop = response.json()
        assert api.workers["control"].run_once()
        assert world.jobs.get(stop["id"])["state"] == "succeeded"
        response = api("POST", "/inputs", files={"file": ("while-gpu.bin", b"input during handoff")})
        assert response.status_code == 201, response.text
        if later == "clear":
            assert api("POST", f"/sessions/{first['id']}/direct-use?on=false", role="user").status_code == 200
        elif later == "retry":
            retry = api("POST", f"/sessions/{first['id']}/direct-use", role="user")
            assert retry.status_code == 400 and "새 요청 실패" in retry.text
        elif later == "stop_failed":
            response = api("POST", f"/sessions/{first['id']}/stop", role="user")
            assert response.status_code == 202, response.text
            world.jobs.update(response.json()["id"], state="failed", error="test stop failure")
        independent_done.set()
    with api.client, ThreadPoolExecutor(max_workers=2) as pool:
        slow = pool.submit(api, "POST", f"/sessions/{first['id']}/direct-use", role="user")
        other = None
        try:
            assert entered.wait(2)
            assert world.sessions.get(first["id"])["direct_use_at"]
            other = pool.submit(independent)
            assert independent_done.wait(2), "직접 사용의 GPU 응답 대기가 다른 제어를 막았습니다"
            other.result(timeout=2)
            assert not slow.done() and not release.is_set()
        finally:
            release.set()
        response = slow.result(timeout=2)
        if other:
            other.result(timeout=2)
    current = world.sessions.get(first["id"])
    if later == "unchanged":
        assert response.status_code == 200 and current["direct_use_at"]
    elif later == "clear":
        assert response.status_code == 400 and current["direct_use_at"] is None
        assert current.get("direct_use_error") is None
    elif later == "retry":
        assert response.status_code == 400 and current["direct_use_error"] == "새 요청 실패"
    else:
        assert response.status_code == 400 and current["direct_use_at"]
        assert current.get("direct_use_error") is None



def test_input_admission_wait_keeps_health_responsive(api, monkeypatch):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    entered, healthy = threading.Event(), threading.Event()
    original = api.world.save_input
    def save(*args):
        entered.set()
        return original(*args)
    monkeypatch.setattr(api.world, "save_input", save)
    def health():
        response = api("GET", "/health", role=None)
        assert response.status_code == 200
        healthy.set()
    with api.client, ThreadPoolExecutor(max_workers=2) as pool:
        with api.world.admit:
            upload = pool.submit(api, "POST", "/inputs", files={"file": ("blocked.bin", b"data")})
            assert entered.wait(2)
            following = pool.submit(health)
            assert healthy.wait(2), "입력의 접수 잠금 대기가 이벤트 루프를 막았습니다"
            assert not upload.done()
        assert upload.result(timeout=2).status_code == 201
        following.result(timeout=2)


@pytest.mark.parametrize("grace, state", [(60.0, "succeeded"), (0.0, "failed")])
def test_model_fetch_survives_sidecar_status_blips(api, colab, monkeypatch, grace, state):
    """11/23: 살아 있는 사이드카의 /status 연결 오류 한 번에 모델 받기가 통째로 실패했다."""
    import httpx
    from world_maker.kinds import gen
    monkeypatch.setattr(gen, "STATUS_GRACE", grace)
    monkeypatch.setattr(gen, "sleep_interval", lambda ctx, seconds: None)
    real, blips = colab.sidecar, [2]

    def flaky(req):
        if req.url.path == "/status" and blips[0]:
            blips[0] -= 1
            raise httpx.ConnectError("blip", request=req)
        return real(req)
    monkeypatch.setattr(colab, "sidecar", flaky)
    s = api.add_session()
    change = submit(api, "session.change_models", {"session_id": s["id"], "bundles": ["smoke"]})
    api.run_all()
    done = job(api, change["id"])
    assert done["state"] == state, done["error"]
    if state == "failed":
        assert "0초 동안 읽지 못했습니다" in done["error"]


def test_numbered_lora_slots_are_accepted_and_recorded(api, config):
    for n in "abc":
        (config.loras_dir / f"{n}.safetensors").write_bytes(n.encode())
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {
        "prompt": "x", "lokr": "a.safetensors", "lokr_2": "b.safetensors", "lokr_9": "c.safetensors", "lokr_9_strength": 0.3}})
    assert j["conditions"]["file_params"] == ["lokr", *(f"lokr_{i}" for i in range(2, 10))]
    assert j["conditions"]["values"]["lokr_9_strength"] == 0.3 and j["conditions"]["values"]["lokr_5"] is None
    assert set(j["conditions"]["files"]) == {"a.safetensors", "b.safetensors", "c.safetensors"}
