from __future__ import annotations

import json
import queue
import signal
import socket
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from world_maker.app import AppServer, create_app
from world_maker.core import Kind
from world_maker.worker import JobContext, Worker, sleep_interval


def add_kind(world, handler=lambda ctx: {"ok": True}, needs_session=False):
    world.kinds["test.events"] = Kind("test.events", handler, lambda *args: None,
                                     needs_session=needs_session)


def wait_job(world, jid, state, timeout=2):
    end = time.monotonic() + timeout
    while True:
        seq = world.events.seq
        job = world.jobs.get(jid)
        if job["state"] == state:
            return job
        remaining = end - time.monotonic()
        assert remaining > 0, job
        world.events.wait(seq, remaining)


def test_worker_wakes_on_submit(world, monkeypatch):
    world.poll_interval = 3600
    add_kind(world)
    idle = threading.Event()
    wait = world.events.wait

    def waiting(seq, timeout=None):
        idle.set()
        return wait(seq, timeout)

    monkeypatch.setattr(world.events, "wait", waiting)
    worker = Worker(world)
    worker.start()
    try:
        assert idle.wait(2)
        job = world.submit("test.events", {}, "agent")
        assert wait_job(world, job["id"], "succeeded")["result"] == {"ok": True}
    finally:
        worker.stop()
    assert not worker._thread.is_alive()


@pytest.mark.parametrize("at_boundary", [False, True])
def test_cancel_wakes_sleep(world, monkeypatch, at_boundary):
    sleeping = threading.Event()

    def handler(ctx):
        sleeping.set()
        ctx.sleep(3600)
        pytest.fail("sleep가 취소를 알려야 합니다")

    add_kind(world, handler)
    worker = Worker(world)
    # 취소 조회 직후·실제 wait 직전 취소도 놓치지 않아야 한다.
    if at_boundary:
        original = JobContext.cancelled

        def cancelled(ctx):
            result = original(ctx)
            if not result:
                world.jobs.request_cancel(ctx.id)
            return result

        monkeypatch.setattr(JobContext, "cancelled", cancelled)
    worker.start()
    try:
        job = world.submit("test.events", {}, "agent")
        assert sleeping.wait(2)
        if not at_boundary:
            world.cancel(job["id"], "agent")
        wait_job(world, job["id"], "cancelled")
    finally:
        worker.stop()


@pytest.mark.parametrize("state,elapsed,expected", [
    ("closed", 0, [30]),
    ("closing", 12.5, [17.5]),
    ("closing", 30, []),
    ("closing", 35, []),
    ("open", 30, []),
    ("cancelled", 0, []),
    ("cancelling", 12.5, []),
    ("cancel_after_close", 0, [30]),
])
def test_sleep_interval(world, monkeypatch, state, elapsed, expected):
    import world_maker.worker as worker

    add_kind(world)
    job = world.submit("test.events", {}, "agent")
    world.jobs.update(job["id"], state="running")
    ctx = JobContext(world, job["id"], None)
    clock_sleeps, ctx_sleeps, hub_waits = [], [], []
    def shutdown_sleep(seconds):
        clock_sleeps.append(seconds)
        if state == "cancel_after_close":
            assert world.jobs.request_cancel(ctx.id)
    clock = SimpleNamespace(now=100.0, sleep=shutdown_sleep)
    clock.monotonic = lambda: clock.now
    # 모듈의 바인딩만 바꾸어 다른 스레드가 쓰는 실제 time은 건드리지 않는다.
    monkeypatch.setattr(worker, "time", clock)
    original_sleep = ctx.sleep

    def sleep(seconds):
        ctx_sleeps.append(seconds)
        original_sleep(seconds)

    def wait(seq, timeout):
        hub_waits.append(timeout)
        clock.now += elapsed
        if state != "open":
            world.events.close()
        if state == "cancelling":
            assert world.jobs.request_cancel(ctx.id)
        return world.events.seq

    monkeypatch.setattr(ctx, "sleep", sleep)
    monkeypatch.setattr(world.events, "wait", wait)
    if state in ("closed", "cancelled", "cancel_after_close"):
        world.events.close()
    if state == "cancelled":
        assert world.jobs.request_cancel(ctx.id)

    if state in ("cancelled", "cancelling", "cancel_after_close"):
        from world_maker.core import Cancelled
        with pytest.raises(Cancelled):
            sleep_interval(ctx, 30)
    else:
        sleep_interval(ctx, 30)

    assert ctx_sleeps == [30]
    assert hub_waits == ([] if state in ("closed", "cancelled", "cancel_after_close") else [30])
    assert world.events.closed == (state != "open")
    assert ctx.cancelled() == (state in ("cancelled", "cancelling", "cancel_after_close"))
    assert clock_sleeps == pytest.approx(expected)


def test_session_wakes_waiting_job(api, monkeypatch):
    world = api.world
    world.poll_interval = 3600
    add_kind(world, needs_session=True)
    world.app_url = "http://100.64.0.1:8765"
    monkeypatch.setenv("TS_AUTHKEY", "test-key")
    waiting = threading.Event()
    original = world.jobs.append_log

    def log(jid, text):
        original(jid, text)
        if "세션 대기" in text:
            waiting.set()

    monkeypatch.setattr(world.jobs, "append_log", log)
    worker = Worker(world)
    worker.start()
    try:
        job = world.submit("test.events", {}, "agent")
        assert waiting.wait(2)
        assert world.jobs.get(job["id"])["state"] == "queued"
        session = api.add_session()
        start_id = world.jobs.get(job["id"])["runtime"]["start"]
        world.jobs.update(start_id, state="succeeded", session_id=session["id"])
        wait_job(world, job["id"], "succeeded")
    finally:
        worker.stop()


def test_worker_retry_deadline(world, monkeypatch):
    add_kind(world)
    original = world.jobs.transition
    failed_once = threading.Event()

    def flaky(*args, **kwargs):
        if not failed_once.is_set():
            failed_once.set()
            raise OSError("일시 쓰기 실패")
        return original(*args, **kwargs)

    monkeypatch.setattr(world.jobs, "transition", flaky)
    worker = Worker(world, retry_after=0.05)
    worker.start()
    try:
        job = world.submit("test.events", {}, "agent")
        wait_job(world, job["id"], "succeeded")
        assert failed_once.is_set()
    finally:
        worker.stop()


@contextmanager
def live_server(world, start_worker=False):
    app = create_app(world, start_worker=start_worker)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = AppServer(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        assert server.started
        with httpx.Client(base_url=url, timeout=3, trust_env=False) as client:
            yield server, thread, client, app
    finally:
        server.handle_exit(signal.SIGINT, None)
        thread.join(5)
        sock.close()
        assert not thread.is_alive()


def next_event(lines):
    for line in lines:
        if line.startswith("data: "):
            return json.loads(line[6:])
    raise AssertionError("이벤트 없이 스트림 종료")


def test_events_stream(world):
    add_kind(world)
    headers = {"Authorization": f"Bearer {world.config.token('agent')}"}
    with live_server(world) as (_, _, client, _):
        assert client.get("/events", headers={
            "Authorization": f"Bearer {world.config.token('runtime')}"}).status_code == 403
        with client.stream("GET", "/events", headers=headers) as stream:
            assert stream.status_code == 200
            assert stream.headers["content-type"].startswith("text/event-stream")
            lines = stream.iter_lines()
            hello = next_event(lines)
            assert hello["type"] == "hello"
            response = client.post("/jobs", headers=headers, json={"kind": "test.events"})
            assert response.status_code == 202
            jid = response.json()["id"]
            event = next_event(lines)
            assert event["type"] == "job" and event["id"] == jid
            assert event["state"] == "queued" and event["seq"] > hello["seq"]
            log = next_event(lines)
            assert log["type"] == "job.log" and log["id"] == jid
            assert log["offset"] == world.jobs.read_log(jid)[1]
        deadline = time.monotonic() + 2
        while world.events.subscriber_count and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        assert world.events.subscriber_count == 0


def test_monitor_publishes_only_changes(api, monkeypatch):
    world = api.world
    session = api.add_session()
    sub = world.events.subscribe()
    try:
        for stamp, comfy, balance in [("a", True, 10), ("b", True, 10), ("c", False, 9)]:
            probe = {"comfy": comfy, "checked_at": stamp}
            billing = {"ok": True, "balance": balance, "checked_at": stamp}
            monkeypatch.setattr(world, "probe", lambda s, probe=probe: probe)
            monkeypatch.setattr(world.billing, "usage", lambda billing=billing: billing)
            world.monitor.refresh_probes()
            world.monitor.refresh_billing()
            if stamp == "b":
                with pytest.raises(queue.Empty):
                    sub.get(timeout=0)
            else:
                event = sub.get(timeout=0)
                assert event["type"] == "session.probe" and event["id"] == session["id"]
                assert event["probe"] == probe
                event = sub.get(timeout=0)
                assert event["type"] == "billing" and event["billing"] == billing
            assert world.monitor.probe_of(session["id"]) == probe
            assert world.monitor.billing() == billing
    finally:
        sub.close()


def test_slow_subscriber(world):
    world.events.queue_size = 2
    sub = world.events.subscribe()
    count = world.events.queue_size + 1
    finished = threading.Event()

    def write():
        for n in range(count):
            world.sessions.put({"id": "ses", "state": "active", "name": str(n)})
        finished.set()

    thread = threading.Thread(target=write, daemon=True)
    thread.start()
    try:
        assert finished.wait(2), "느린 구독자가 쓰기를 막음"
        assert sub.get(timeout=0)["type"] == "resync"
    finally:
        sub.close()
        thread.join(2)


def test_store_publishes_only_committed_changes(world, monkeypatch):
    import world_maker.store as store

    sub = world.events.subscribe()
    try:
        rec = world.sessions.put({"id": "s", "state": "active"})
        assert sub.get(timeout=0)["id"] == "s"
        world.sessions.put({**rec, "updated_at": "다른 시각"})
        with pytest.raises(queue.Empty):
            sub.get(timeout=0)
        world.sessions.update("s", result={"value": 1})
        assert sub.get(timeout=0)["type"] == "session"
        world.sessions.update("s", result={"value": True})
        assert sub.get(timeout=0)["type"] == "session"
        assert world.sessions.get("s")["result"]["value"] is True

        def fail(*args):
            raise OSError("쓰기 실패")

        monkeypatch.setattr(store, "atomic_write", fail)
        with pytest.raises(OSError):
            world.sessions.update("s", state="stopped")
        with pytest.raises(queue.Empty):
            sub.get(timeout=0)
        assert world.sessions.get("s")["state"] == "active"
    finally:
        sub.close()


def test_shutdown_with_open_stream(world, monkeypatch):
    monitor_stopped = threading.Event()
    original = world.monitor.stop

    def stop():
        original()
        monitor_stopped.set()

    monkeypatch.setattr(world.monitor, "stop", stop)
    with live_server(world, start_worker=True) as (server, thread, client, app):
        with client.stream("GET", "/events", headers={
                "Authorization": f"Bearer {world.config.token('user')}"}) as stream:
            assert next_event(stream.iter_lines())["type"] == "hello"
            server.handle_exit(signal.SIGINT, None)
            thread.join(5)
            assert not thread.is_alive()
            assert monitor_stopped.is_set()
            assert all(not worker._thread.is_alive() for worker in app.state.workers.values())
            assert world.events.subscriber_count == 0
