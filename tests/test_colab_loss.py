"""런타임 소실 진단: exec 스트림 CLI 패치와 소실 순간 로그 받기 (11/30 원인 불명 소실)."""

import runpy
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

from world_maker import colabcli
from world_maker.monitor import Monitor

PATCH = Path(colabcli.CLI_PATCH) / "sitecustomize.py"


def test_cli_patch_reconnects_and_wakes_waiter_on_close(monkeypatch):
    class Client:  # jupyter_kernel_client 0.9.0 KernelWebSocketClient 의 해당 부분
        def __init__(self, endpoint, reconnect_interval=0):
            self.reconnect_interval = reconnect_interval
            self._message_received = threading.Event()
            self.connection_ready = threading.Event()
            self.connection_ready.set()

        def _on_close(self, ws, code, msg):
            self.connection_ready.clear()

    pkg = types.ModuleType("jupyter_kernel_client")
    pkg.wsclient = types.SimpleNamespace(KernelWebSocketClient=Client)
    monkeypatch.setitem(sys.modules, "jupyter_kernel_client", pkg)
    monkeypatch.setitem(sys.modules, "jupyter_kernel_client.wsclient", pkg.wsclient)
    runpy.run_path(str(PATCH))
    c = Client("ws://x")
    assert c.reconnect_interval == 5
    assert Client("ws://x", reconnect_interval=9).reconnect_interval == 9  # 상위가 값을 주면 그대로
    c._on_close(None, None, None)
    assert c._message_received.is_set() and not c.connection_ready.is_set()


def test_spawn_puts_cli_patch_on_pythonpath(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(colabcli.subprocess, "Popen", lambda argv, env, **kw: seen.update(env))
    monkeypatch.setenv("PYTHONPATH", "keep")
    colabcli.spawn(["colab", "exec"], tmp_path / "x.log")
    assert seen["PYTHONPATH"].split(colabcli.os.pathsep) == [str(colabcli.CLI_PATCH), "keep"]


def _world(tmp_path, ok: set[str]):
    calls, events = [], []

    def colab_run(argv, timeout=600):
        calls.append(argv)
        return (0, "") if Path(argv[-2]).name in ok else (1, "[colab] Error: not found")
    world = SimpleNamespace(config=SimpleNamespace(home=tmp_path), colab_run=colab_run,
                            evt=lambda e, **f: events.append((e, f)))
    return world, calls, events


def _lose(monitor, session):
    up, down = {"comfy": True}, {"comfy": False, "comfy_error": "5초 안에 끝나지 않음"}
    if monitor._log_probe(session["id"], up, down):
        monitor._capture_lost(session)
    for t in threading.enumerate():
        if t.name.startswith("wm-lost-"):
            t.join(5)


def test_lost_session_downloads_runtime_logs_outside_tailnet(tmp_path):
    name = "wm-job-20261129141557-64771f-a100"
    (tmp_path / "colab-cli").mkdir()
    (tmp_path / "colab-cli" / f"{name}.state.json").write_text("{}")
    world, calls, events = _world(tmp_path, ok={"wm-heartbeat.log"})
    m = Monitor(world)
    _lose(m, {"id": "ses_1", "host": name})
    assert [c[3:6] for c in calls] == [["download", "-s", name]] * 3
    assert [c[6] for c in calls] == [f"/content/{f}" for f in colabcli.LOST_LOGS]
    logs = [f for e, f in events if e == "session.lost_logs"]
    assert len(logs) == 1 and logs[0]["vm_reachable"] is True
    assert logs[0]["files"]["comfy.log"].endswith("not found")
    _lose(m, {"id": "ses_1", "host": name})  # 곧바로 또 끊겨도 한 번만 받는다
    assert len(calls) == 3


def test_lost_capture_skips_unknown_or_unsafe_runtime_names(tmp_path):
    world, calls, _ = _world(tmp_path, ok=set())
    (tmp_path / "colab-cli").mkdir()
    m = Monitor(world)
    _lose(m, {"id": "ses_a", "host": "wm-manual"})  # 노트북으로 띄운 런타임: CLI 상태 없음
    _lose(m, {"id": "ses_b", "host": "../../evil"})
    assert calls == []
