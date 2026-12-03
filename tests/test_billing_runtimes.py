from __future__ import annotations

import pytest

from world_maker import colabcli
from world_maker.billing import ColabBilling
from world_maker.worker import JobContext


def _holder(world, *, state="running", marked=True, kind="test.runtime"):
    job = world.jobs.create(kind, {}, "agent", None)
    return world.jobs.update(job["id"], state=state, runtime={"colab_runtime": marked})


def _billing(world, active):
    calls = []

    def runner(argv):
        assert argv[1:] == ["usage"]
        calls.append(argv)
        return 0, ("Current balance: 289.81 compute units\n"
                   "Usage rate: 1.54/hr\n"
                   f"Active assignments: {active}\n"), ""

    world.billing = ColabBilling(runner=runner)
    world.billing_timeout = 0
    return calls


def _stop(api):
    session = api.add_session()
    response = api("POST", f"/sessions/{session['id']}/stop", role="agent")
    assert response.status_code == 202, response.text
    # 다른 줄의 가짜 holder 작업을 실행하지 않고 실제 종료 줄만 돌린다.
    assert api.workers["control"].run_once()
    done = api("GET", f"/jobs/{response.json()['id']}").json()
    assert api.world.sessions.get(session["id"])["state"] == "stopped"
    return done


@pytest.mark.parametrize("kind", ["test.runtime", "session.start"])
@pytest.mark.parametrize("state, marked, expected", [
    ("running", True, 1),
    ("running", False, 0),
    ("queued", True, 0),
    ("succeeded", True, 0),
    ("failed", True, 0),
    ("cancelled", True, 0),
])
def test_stop_ends_unverified_while_a_job_holds_a_runtime(api, kind, state, marked, expected):
    world = api.world
    holder = _holder(world, state=state, marked=marked, kind=kind)
    calls = _billing(world, active=1)
    assert world.held_runtimes() == expected
    assert world.held_runtimes(exclude=holder["id"]) == 0

    done = _stop(api)
    assert calls
    if expected:
        assert done["state"] == "succeeded", done["error"]
        result = done["result"]
        assert result["billing_verified"] is False
        assert result["other_runtime_jobs"] == 1
        assert result["other_active_sessions"] == 0
        assert result["note"]
        assert result["billing"]["rate_per_hr"] > 0
        assert result["billing"]["active_assignments"] == 1
        assert result["shutdown_requested"] is True
        assert result["comfy_unreachable"] is True
    else:
        assert done["state"] == "failed"
        assert "0/hr 이 아닙니다" in done["error"]
    # 종료 작업이 다른 작업의 표시나 상태를 건드리지 않는다.
    after = world.jobs.get(holder["id"])
    assert after["state"] == state
    assert after["runtime"]["colab_runtime"] is marked


def test_stop_fails_when_runtimes_exceed_known_holders(api):
    world = api.world
    _holder(world)
    calls = _billing(world, active=2)
    assert world.held_runtimes() == 1
    done = _stop(api)
    assert calls
    assert done["state"] == "failed"
    assert "0/hr 이 아닙니다" in done["error"]
    assert "활성 런타임 2" in done["error"]


@pytest.mark.parametrize("registered", [True, False])
def test_start_marks_runtime_until_registered(api, monkeypatch, registered):
    monkeypatch.setenv("TS_AUTHKEY", "tskey-auth-test")
    world = api.world
    world.app_url = "http://100.64.0.1:8765"
    calls, observations = [], []

    class Proc:
        code = None
        killed = False

        def poll(self):
            return self.code

        def kill(self):
            self.killed = True

    proc = Proc()
    response = api("POST", "/jobs", json={"kind": "session.start", "params": {"gpu": "L4"}})
    assert response.status_code == 202, response.text
    jid = response.json()["id"]

    def run(argv, timeout=600):
        calls.append(argv[3])
        if argv[3] == "ls":
            assert timeout == world.deliver_query_timeout
            return 0, ""
        if argv[3] == "new":
            job = world.jobs.get(jid)
            assert job["state"] == "running"
            assert job["runtime"]["phase"] == "creating"
            assert job["runtime"]["colab_runtime"] is True
            assert world.held_runtimes() == 1
            observations.append("creating")
        return 0, ""

    def spawn(argv, log_path):
        calls.append(argv[3])
        return proc

    def waiting(ctx, seconds):
        assert ctx.id == jid
        assert ctx.runtime["phase"] == "waiting"
        assert ctx.runtime["colab_runtime"] is True
        assert world.jobs.get(jid)["state"] == "running"
        assert world.held_runtimes() == 1
        assert world.held_runtimes(exclude=jid) == 0
        assert world.active_sessions() == []
        observations.append("waiting")
        if registered:
            session = api("POST", "/sessions", role="runtime", json={
                "name": colabcli.session_name(jid), "gpu": "L4", "comfy_url": "http://100.64.0.9:8188"})
            assert session.status_code == 201, session.text
        else:
            proc.code = 1

    world.colab_run, world.colab_spawn = run, spawn
    monkeypatch.setattr(JobContext, "sleep", waiting)
    assert api.workers["provision"].run_once()
    done = world.jobs.get(jid)
    assert observations == ["creating", "waiting"]
    assert done["runtime"]["colab_runtime"] is False
    assert world.held_runtimes() == 0
    if registered:
        assert done["state"] == "succeeded", done["error"]
        assert len(world.active_sessions()) == 1
        assert done["session_id"] == world.active_sessions()[0]["id"]
        assert "stop" not in calls
    else:
        assert done["state"] == "failed"
        assert "준비 스크립트가 런타임에서 돌기 시작한 것을 확인하지 못했습니다" in done["error"]
        assert "4번 보냄" in done["error"]
        assert calls.count("exec") == 4
        assert calls.count("new") == 1
        assert calls.count("upload") == 2
        assert calls[-1] == "stop"
        assert world.active_sessions() == []


@pytest.mark.parametrize("mode", ["charging", "zero", "unreadable", "sessions_and_jobs"])
def test_verify_billing_reports_charging_without_raising(world, monkeypatch, mode):
    from world_maker.kinds.session import verify_billing

    # 자기 자신의 표시는 다른 런타임으로 셀 수 없다.
    holder = _holder(world)
    ctx = JobContext(world, holder["id"], None)
    world.billing_timeout = 0
    snap = {"ok": True, "balance": 278.25, "rate_per_hr": 1.54, "active_assignments": 1}
    if mode == "zero":
        snap |= {"rate_per_hr": 0, "active_assignments": 0}
    elif mode == "unreadable":
        snap = {"ok": False, "error": "test CLI unavailable"}
    elif mode == "sessions_and_jobs":
        _holder(world)
        session = world.register_session(
            name="other", comfy_url="http://127.0.0.1:8188", sidecar_url=None,
            sidecar_token=None, gpu=None, created_by="runtime")
        monkeypatch.setattr(world, "probe", lambda other: {"comfy": other["id"] == session["id"]})
        snap["active_assignments"] = 2
        assert world.held_runtimes(exclude=ctx.id) == 1
    monkeypatch.setattr(world.billing, "usage", lambda: dict(snap))
    result = verify_billing(ctx)
    assert result["billing"] == snap
    assert result["billing_verified"] is (mode == "zero")
    assert "shutdown_requested" not in result
    assert "comfy_unreachable" not in result
    if mode == "charging":
        assert result["charging"] is True
        assert not result.get("other_runtime_jobs")
    elif mode == "unreadable":
        assert result["note"]
        assert not result.get("charging")
    elif mode == "sessions_and_jobs":
        assert result["other_active_sessions"] == 1
        assert result["other_runtime_jobs"] == 1
        assert "세션 1개" in result["note"] and "작업 1개" in result["note"]
        assert not result.get("charging")
    else:
        assert not result.get("charging")



def test_billing_counts_sidecar_live_session_without_comfy(api, monkeypatch):
    from world_maker.kinds.session import verify_billing
    other = api.add_session()
    holder = _holder(api.world, marked=False)
    _billing(api.world, active=1)
    monkeypatch.setattr(api.world, "probe", lambda s: {"comfy": False, "sidecar": {}})
    result = verify_billing(JobContext(api.world, holder["id"], None))
    assert result["other_active_sessions"] == 1
    assert result["billing_verified"] is False and not result.get("charging")


def test_stop_does_not_mark_dead_when_only_comfy_is_down(api, monkeypatch):
    from types import SimpleNamespace
    from world_maker.remote import RemoteError, SidecarClient
    from world_maker.kinds import session
    s = api.add_session()
    monkeypatch.setattr(SidecarClient, "shutdown", lambda sc: None)
    def no_comfy():
        raise RemoteError("ComfyUI는 내려감")
    monkeypatch.setattr(api.world, "comfy", lambda *a, **kw: SimpleNamespace(system_stats=no_comfy, close=lambda: None))
    clock = iter(range(100))
    monkeypatch.setattr(session, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(session, "sleep_interval", lambda ctx, seconds: ctx.check_cancel())
    api.world.stop_timeout = 6
    stop = api.world.submit("session.stop", {"session_id": s["id"]}, "user")
    assert api.workers["control"].run_once()
    done = api.world.jobs.get(stop["id"])
    assert done["state"] == "failed" and "런타임이 내려가지 않았습니다" in done["error"]
    assert api.world.sessions.get(s["id"])["state"] == "active"
