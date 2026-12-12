from __future__ import annotations

import hashlib
import importlib.util
import json
import socket
import sys
import threading
import types
from pathlib import Path

import pytest
from test_generate import BackendContext, command_script
from world_maker import notebook
from world_maker.billing import billing_stopped, parse_usage
from world_maker.cli import resolve_bind
from world_maker.config import REPO_ROOT
from world_maker.core import Cancelled, JobError
from world_maker.genbackend import CommandBackend
from world_maker.remote import RemoteError, SidecarClient
from world_maker.workflows import load_templates, render, resolve_values


def test_shipped_templates_render():
    templates = load_templates(REPO_ROOT / "workflows")
    t = templates["krea-txt2img"]
    with_lokr = render(t, resolve_values(t, {"lokr": "x.safetensors"}), {"lokr": "x.safetensors"})
    assert with_lokr["8"]["inputs"]["model"] == ["4", 0]
    without = render(t, resolve_values(t, {}))
    assert "4" not in without and without["8"]["inputs"]["model"] == ["1", 0]


def test_repeat_slots_grow_to_what_the_request_uses():
    from world_maker import colabcli
    from world_maker.workflows import for_values, public_view

    base = load_templates(REPO_ROOT / "workflows")["krea-txt2img"]
    assert base["params"]["lokr"]["repeat"] is True and "lokr_2" not in base["params"]
    assert for_values(base, ["prompt", "lokr", "lokr_strength"]) is base  # 한 칸이면 그대로
    # 상한 없이 쓰는 번호까지 늘린다. 1·3·7번만 쓰면 나머지 노드는 빠지고 UNET → 1 → 3 → 7 → KSampler.
    values = {"lokr": "a.safetensors", "lokr_3": "c.safetensors", "lokr_3_strength": 0.4, "lokr_7": "g.safetensors"}
    t = for_values(base, values)
    assert [k for k in t["params"] if k.startswith("lokr") and not k.endswith("_strength")] == [
        "lokr", *(f"lokr_{i}" for i in range(2, 8))]
    assert t["params"]["lokr_3_strength"]["repeat_of"] == "lokr"
    g = render(t, resolve_values(t, values))
    third, seventh = t["params"]["lokr_3"]["node"], t["params"]["lokr_7"]["node"]
    assert t["params"]["lokr_2"]["node"] not in g and t["params"]["lokr_5"]["node"] not in g
    assert g[third]["inputs"]["model"] == ["4", 0] and g[third]["inputs"]["strength_model"] == 0.4
    assert g[seventh]["inputs"]["model"] == [third, 0] and g["8"]["inputs"]["model"] == [seventh, 0]
    view = public_view(base, colabcli.load_models())
    assert view["ui"]["menu"] == "image" and view["params"]["lokr"]["repeat"] is True
    assert {"file": "krea2_raw_int8_convrot.safetensors", "label": "Krea 2 Raw · int8"} in view["models"]


def test_render_notebook(monkeypatch):
    nb = json.loads(notebook.render_notebook())
    src = "".join(nb["cells"][1]["source"])
    assert src.startswith("%%writefile /content/wm_runtime.py\n")
    assert src.endswith((REPO_ROOT / "colab" / "runtime.py").read_text(encoding="utf-8").rstrip("\n"))
    assert nb["metadata"]["colab"]["gpuType"] == "A100"
    assert "wm.up(gpu=GPU, name=HOSTNAME)" in "".join(nb["cells"][3]["source"])
    # 같은 커널에서 설정 셀을 다시 돌려도 GPU 프로세스의 소유 모듈을
    # 재로딩해 기존 사이드카·프로세스 기록을 잃지 않는다.
    owner = types.ModuleType("wm_runtime")
    processes = {"comfy": object()}
    owner.processes = processes
    monkeypatch.setitem(sys.modules, "wm_runtime", owner)
    monkeypatch.setattr(sys, "path", list(sys.path))
    settings = "".join(nb["cells"][2]["source"])
    namespace = {}
    for _ in range(2):
        exec(compile(settings, "notebook-settings", "exec"), namespace)
        assert namespace["wm"] is owner and namespace["wm"].processes is processes


def test_notebook_single_name():
    assert notebook.notebook_path().name == "world_maker_runtime.ipynb"


@pytest.mark.parametrize("bind,ok", [
    ("local", "127.0.0.1"), ("127.0.0.1", "127.0.0.1"), ("100.101.102.103", "100.101.102.103"),
    ("0.0.0.0", None), ("::", None), ("192.168.0.5", None), ("nonsense", None),
])
def test_resolve_bind(bind, ok):
    if ok:
        assert resolve_bind(bind) == ok
    else:
        with pytest.raises(SystemExit):
            resolve_bind(bind)


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    """실제 colab/runtime.py 의 사이드카를 임시 루트에서 띄운다."""
    monkeypatch.setenv("WM_ROOT", str(tmp_path))
    spec = importlib.util.spec_from_file_location("wm_runtime_test", REPO_ROOT / "colab" / "runtime.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wm_runtime_test"] = mod
    spec.loader.exec_module(mod)
    mod.SIDECAR_PORT = 0
    monkeypatch.setattr(mod, "gpu", lambda: {"name": "NVIDIA A100", "memory_total_mib": 40000})
    monkeypatch.setattr(mod, "comfy_alive", lambda timeout=3: False)
    def offline(*args, **kwargs):
        raise OSError("테스트는 외부 Ollama에 연결하지 않습니다")
    monkeypatch.setattr(mod.urllib.request, "urlopen", offline)
    mod.start_sidecar("tok")
    yield mod
    mod.shutdown_event.set()
    mod._fetch_wake.set()
    if mod._active:
        mod._active[1].set()
    if mod._fetch_thread:
        mod._fetch_thread.join(3)
        assert not mod._fetch_thread.is_alive()
    mod._state["sidecar"].shutdown()
    mod._state["sidecar"].server_close()
    sys.modules.pop("wm_runtime_test")


def test_runtime_heartbeat_prints_only_when_stdout_is_idle(runtime, capsys):
    runtime.log("일하는 중")
    capsys.readouterr()
    runtime._heartbeat_tick()
    assert "heartbeat" not in capsys.readouterr().out  # 방금 출력이 있었다
    runtime._last_out -= runtime.STDOUT_IDLE
    runtime._heartbeat_tick()
    assert "heartbeat up=" in capsys.readouterr().out
    runtime._heartbeat_tick()
    assert "heartbeat" not in capsys.readouterr().out  # 찍은 heartbeat 도 출력이라 다시 조용해질 때까지 기다린다
    assert len(runtime.HEARTBEAT_PATH.read_text(encoding="utf-8").splitlines()) >= 3  # 파일 기록은 그대로 매번


@pytest.mark.parametrize("mark", [None, "delivery-0123"])
def test_runtime_run_failure_signals_before_unassign(runtime, monkeypatch, capsys, mark):
    import builtins

    from world_maker import colabcli

    wanted_gpu = "L4"
    error = RuntimeError("preparation failed")
    events = []

    def fail_up(got_gpu, name):
        assert got_gpu == wanted_gpu and name == "wm-test"
        raise error

    def record_print(*args, **kwargs):
        events.append(("print", args, kwargs))
        builtins.print(*args, **kwargs)

    def unassign():
        captured = capsys.readouterr()
        assert "RuntimeError: preparation failed" in captured.err
        if mark is not None:
            line = colabcli.failure_line(mark)
            assert line in captured.out.splitlines()
            assert ("print", (line,), {"flush": True}) in events
        else:
            assert "[wm-failed " not in captured.out
        events.append(("unassign",))

    google = types.ModuleType("google")
    colab = types.ModuleType("google.colab")
    colab_runtime = types.ModuleType("google.colab.runtime")
    colab_runtime.unassign = unassign
    colab.runtime = colab_runtime
    google.colab = colab
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.colab", colab)
    monkeypatch.setitem(sys.modules, "google.colab.runtime", colab_runtime)
    monkeypatch.setattr(runtime, "up", fail_up)
    monkeypatch.setattr(runtime, "print", record_print, raising=False)
    monkeypatch.setattr(runtime, "serve_forever", lambda: pytest.fail("준비 실패 뒤 대기하면 안 됨"))

    with pytest.raises(RuntimeError) as raised:
        if mark is None:
            runtime.run(wanted_gpu, "wm-test")
        else:
            runtime.run(wanted_gpu, "wm-test", mark=mark)
    assert raised.value is error
    assert events[-1] == ("unassign",)
    failures = [event for event in events if event[0] == "print"
                and str(event[1][0]).startswith("[wm-failed ")]
    assert len(failures) == (0 if mark is None else 1)


def test_sidecar_contract(runtime, tmp_path):
    port = runtime._state["sidecar"].server_address[1]
    url = f"http://127.0.0.1:{port}"
    (tmp_path / "ComfyUI" / "output" / "wm").mkdir(parents=True)
    (tmp_path / "ComfyUI" / "output" / "wm" / "a.png").write_bytes(b"img")

    with pytest.raises(RemoteError):
        SidecarClient(url, "wrong").status()
    c = SidecarClient(url, "tok")
    assert c.status()["shutdown_requested"] is False
    assert c.sha256("output", "wm/a.png") == {"sha256": hashlib.sha256(b"img").hexdigest(), "bytes": 3}
    assert c.sha256("output", "missing.png") is None
    with pytest.raises(RemoteError):
        c.sha256("output", "../../etc/passwd")

    lokr = tmp_path / "local.safetensors"
    lokr.write_bytes(b"w" * (3 << 20))
    sha = hashlib.sha256(lokr.read_bytes()).hexdigest()
    assert c.upload_lora(lokr, "hero.safetensors", sha) == sha
    assert (tmp_path / "ComfyUI" / "models" / "loras" / "hero.safetensors").read_bytes() == lokr.read_bytes()
    with pytest.raises(RemoteError):
        c.upload_lora(lokr, "bad.safetensors", "0" * 64)
    assert not (tmp_path / "ComfyUI" / "models" / "loras" / "bad.safetensors").exists()

    assert c.shutdown() == {"accepted": True}
    assert runtime.shutdown_event.wait(2)  # 응답을 보낸 뒤 설정된다


def test_parse_usage():
    assert parse_usage("Current balance: 1,289.81 compute units\nUsage rate: 0/hr\nActive assignments: 0") == {
        "balance": 1289.81, "rate_per_hr": 0.0, "active_assignments": 0}
    assert parse_usage("Current balance: 5 compute units\nUsage rate: 1.5/hr") is None  # 하나라도 빠지면 무효
    assert not billing_stopped({"ok": False})
    assert not billing_stopped({"ok": True, "rate_per_hr": 0.0, "active_assignments": 1})
    assert billing_stopped({"ok": True, "rate_per_hr": 0.0, "active_assignments": 0})


@pytest.mark.parametrize("exit_code", [0, 7])
@pytest.mark.parametrize("relative_executable", [False, True])
def test_command_attachments_cwd_and_cleanup(config, tmp_path, monkeypatch, exit_code, relative_executable):
    sources = {"ref1.png": tmp_path / "first.png", "ref2.jpg": tmp_path / "second.jpg"}
    for i, path in enumerate(sources.values()):
        path.write_bytes(b"reference" + bytes([i]))
    ctx = BackendContext(config)
    directory = config.outputs_dir / ctx.id / "files"
    argv = command_script(tmp_path, f"""
import hashlib, json, sys
from pathlib import Path
print(json.dumps({{'cwd': str(Path.cwd()), 'stdin': sys.stdin.read(),
                  'hashes': {{name: hashlib.sha256(Path(name).read_bytes()).hexdigest()
                             for name in ['ref1.png', 'ref2.jpg']}}}}))
sys.stderr.write('model error')
sys.exit({exit_code})
""")
    if relative_executable:
        executable = Path(sys.executable)
        monkeypatch.chdir(executable.parent)
        monkeypatch.setattr("world_maker.genbackend.which", lambda command: executable.name)
    if exit_code:
        with pytest.raises(JobError, match="종료 코드 7"):
            CommandBackend(argv).run(ctx, "hello", attach=sources)
        assert ctx.logs == ["model error"]
        result = (directory / "response.txt").read_text(encoding="utf-8")
    else:
        result = CommandBackend(argv).run(ctx, "hello", attach=sources)
    data = json.loads(result)
    assert Path(data["cwd"]) == directory
    assert data["stdin"] == "hello"
    assert data["hashes"] == {name: hashlib.sha256(path.read_bytes()).hexdigest()
                              for name, path in sources.items()}
    assert all(not (directory / name).exists() for name in sources)
    assert (directory / "prompt.md").read_text(encoding="utf-8") == "hello"


@pytest.mark.parametrize("stop", ["cancel", "shutdown", "timeout"])
def test_command_attachments_interrupted_cleanup(config, tmp_path, stop):
    source = tmp_path / "reference.png"
    source.write_bytes(b"reference")
    ctx = BackendContext(config)
    directory = config.outputs_dir / ctx.id / "files"
    errors = []
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        argv = command_script(tmp_path, f"""
import socket, time
from pathlib import Path
assert Path('ref1.png').read_bytes() == b'reference'
with socket.create_connection(('127.0.0.1', {listener.getsockname()[1]})) as connection:
    connection.sendall(b'ready')
time.sleep(60)
""")

        def run():
            try:
                CommandBackend(argv, timeout=2 if stop == "timeout" else 10).run(
                    ctx, "hello", attach={"ref1.png": source})
            except Exception as error:
                errors.append(error)

        thread = threading.Thread(target=run)
        thread.start()
        try:
            with listener.accept()[0] as connection:
                connection.settimeout(5)
                assert connection.recv(5) == b"ready"
            assert (directory / "ref1.png").read_bytes() == b"reference"
            if stop == "cancel":
                ctx.cancel.set()
                ctx.world.events.wake()
            elif stop == "shutdown":
                ctx.world.events.close()
            thread.join(5)
            assert not thread.is_alive()
            assert len(errors) == 1
            if stop == "cancel":
                assert isinstance(errors[0], Cancelled)
            else:
                assert isinstance(errors[0], JobError)
                assert ("서버 종료" if stop == "shutdown" else "기한 초과") in str(errors[0])
            assert not (directory / "ref1.png").exists()
            assert source.read_bytes() == b"reference"
        finally:
            ctx.cancel.set()
            ctx.world.events.wake()
            thread.join(5)


def test_command_attachments_start_failure_cleanup(config, tmp_path, monkeypatch):
    source = tmp_path / "reference.png"
    source.write_bytes(b"reference")
    ctx = BackendContext(config)
    directory = config.outputs_dir / ctx.id / "files"
    attempted = []

    def fail_start(*args, **kwargs):
        attempted.append(kwargs["cwd"])
        assert (directory / "ref1.png").read_bytes() == b"reference"
        raise OSError("injected start failure")

    monkeypatch.setattr("world_maker.genbackend.subprocess.Popen", fail_start)
    with pytest.raises(JobError, match="injected start failure"):
        CommandBackend([sys.executable]).run(ctx, "hello", attach={"ref1.png": source})
    assert attempted == [directory]
    assert not (directory / "ref1.png").exists()
    assert source.read_bytes() == b"reference"


def test_command_attachments_copy_failure_cleanup(config, tmp_path):
    source = tmp_path / "reference.png"
    source.write_bytes(b"reference")
    ctx = BackendContext(config)
    directory = config.outputs_dir / ctx.id / "files"
    with pytest.raises(FileNotFoundError):
        CommandBackend([sys.executable]).run(ctx, "hello", attach={
            "ref1.png": source, "ref2.jpg": tmp_path / "missing.jpg"})
    assert not (directory / "ref1.png").exists()
    assert not (directory / "ref2.jpg").exists()
    assert source.read_bytes() == b"reference"


def test_command_without_attachments_preserves_cwd(config, tmp_path):
    argv = command_script(tmp_path, "from pathlib import Path; print(Path.cwd())")
    result = CommandBackend(argv).run(BackendContext(config), "hello")
    assert Path(result.strip()) == Path.cwd()


def test_prompt_write_runs_chosen_command_model(api, tmp_path, monkeypatch):
    # 폼의 "프롬프트 써 줘": 고른 모델(로컬 명령)이 메모를 받아 프롬프트를 돌려준다. 키 없는 HTTP 모델은 접수에서 거절.
    import sys
    script = tmp_path / "echo.py"
    script.write_text("import sys; t = sys.stdin.read(); print('PROMPT<' + t.split('User note:')[-1].strip() + '>' + str('Workflow notes' in t))")
    (tmp_path / "factory").mkdir()
    (tmp_path / "prompt-writer.md").write_text("rules")
    (tmp_path / "models.json").write_text(json.dumps([
        {"name": "local", "argv": [sys.executable, str(script)]},
        {"name": "remote", "url": "https://example.invalid/v1/chat/completions", "model": "m"}]))
    monkeypatch.setattr(api.world.config, "prompts_dir", tmp_path / "factory")
    monkeypatch.delenv("WORLD_MAKER_KEY_REMOTE", raising=False)
    listed = {m["name"]: m["note"] for m in api("GET", "/prompt-models").json()}
    assert listed["local"] is None and "API 키" in listed["remote"]
    r = api("POST", "/jobs", json={"kind": "prompt.write", "params": {"model": "remote", "text": "x"}})
    assert r.status_code == 400 and "API 키" in r.text
    j = api("POST", "/jobs", json={"kind": "prompt.write", "params": {"model": "local", "text": " 벤치에 앉은 사람 ", "workflow": "krea-txt2img"}}).json()
    api.run_all()
    done = api("GET", f"/jobs/{j['id']}").json()
    assert done["state"] == "succeeded", done["error"]
    assert done["result"] == {"text": "PROMPT<벤치에 앉은 사람>True", "model": "local"}


def test_which_falls_back_to_registry_path(monkeypatch):
    """서버가 옛 PATH 로 떠 있어도 지금 PATH(레지스트리)에 있는 명령은 찾는다."""
    import os
    import sys

    import pytest
    from world_maker.genbackend import which
    if os.name != "nt":
        pytest.skip("Windows 전용")
    monkeypatch.setenv("PATH", "")
    assert which("cmd")  # System32 는 기계 PATH 에 늘 있다
    assert which("no-such-command-xyz") is None


def test_prompt_write_uses_session_llm(api, tmp_path, monkeypatch, colab):
    # 세션이 없어도 고를 수 있고, 자기 차례에 묶음 LLM을 갖춘 뒤 호출한다.
    from datetime import datetime, timedelta, timezone

    from world_maker.kinds import prompt
    current = datetime(2026, 11, 14, tzinfo=timezone.utc)
    m = api.world.monitor
    m.clock = lambda: current
    m.since = current
    monkeypatch.setattr("world_maker.store.now", lambda: current.isoformat())
    monkeypatch.setattr("world_maker.core.now", lambda: current.isoformat())
    (tmp_path / "factory").mkdir()
    (tmp_path / "prompt-writer.md").write_text("rules")
    (tmp_path / "models.json").write_text(json.dumps([{"name": "colab", "session": True, "bundle": "qwen-llm", "reasoning": "low"}]))
    monkeypatch.setattr(api.world.config, "prompts_dir", tmp_path / "factory")
    assert api("GET", "/prompt-models").json()[0]["note"] is None
    s = api.add_session()
    assert api("GET", "/prompt-models").json()[0]["note"] is None
    calls = []

    class R:
        status_code = 200
        text = ""
        def json(self):
            return {"choices": [{"message": {"content": "<think>hmm</think> a prompt "}}]}

    def post(url, **kw):
        assert api.world.jobs.get(j["id"])["session_id"] == s["id"]  # 첫 원격 호출 전 기록
        assert m.stop_idle() == []  # running 도 세션 사용 작업이다
        calls.append((url, kw.get("json", {}).get("model")))
        assert kw["json"]["reasoning_effort"] == "low"  # 생각 깊이는 모델 설정대로
        assert colab.gpu_requests[-1] == "llm"
        assert colab.llms
        return R()
    monkeypatch.setattr(prompt.httpx, "post", post)
    response = api("POST", "/jobs", json={"kind": "prompt.write", "params": {"model": "colab", "text": "x"}})
    assert response.status_code == 202, response.text
    j = response.json()
    assert j["state"] == "queued" and j["session_id"] is None
    # 이후 설정은 판정이나 실행을 바꾸지 않는다: 접수한 plan 의 모델을 쓴다.
    (tmp_path / "models.json").write_text(json.dumps([{"name": "colab", "url": "https://example.invalid"}]))
    api.run_all()
    done = api("GET", f"/jobs/{j['id']}").json()
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["text"] == "a prompt"
    bundles = json.loads((REPO_ROOT / "colab" / "models.json").read_text())
    assert calls == [("http://100.64.0.9:11434/v1/chat/completions", bundles["qwen-llm"]["llm"])]
    assert done["session_id"] == s["id"]
    assert [j["id"] for j in api("GET", f"/jobs?session_id={s['id']}").json()] == [done["id"]]
    current += timedelta(minutes=9)
    assert m.stop_idle() == []
    current += timedelta(minutes=2)
    [stop] = m.stop_idle()
    assert stop["session_id"] == s["id"]


@pytest.mark.parametrize("session_model", [True, False])
def test_idle_stop_prompt_uses_admitted_model(api, tmp_path, monkeypatch, session_model):
    from datetime import datetime, timedelta, timezone

    from world_maker.kinds import prompt
    current = datetime(2026, 11, 14, tzinfo=timezone.utc)
    m = api.world.monitor
    m.clock = lambda: current
    m.since = current
    monkeypatch.setattr("world_maker.store.now", lambda: current.isoformat())
    monkeypatch.setattr("world_maker.core.now", lambda: current.isoformat())
    api.add_session()
    models = [{"name": "choice", "session": True, "bundle": "qwen-llm"} if session_model else
              {"name": "choice", "argv": [sys.executable, "-c", "print('prompt')"]}]
    monkeypatch.setattr(prompt, "models", lambda world: models)
    (tmp_path / "prompt-writer.md").write_text("rules")
    monkeypatch.setattr(api.world.config, "prompts_dir", tmp_path / "factory")
    response = api("POST", "/jobs", json={"kind": "prompt.write", "params": {"model": "choice", "text": "x"}})
    assert response.status_code == 202, response.text
    queued = response.json()
    assert queued["state"] == "queued" and queued["session_id"] is None
    models[0] = {"name": "choice", "session": not session_model}
    current += timedelta(minutes=60)
    stops = m.stop_idle()
    # 아직 세션에 묶이지 않은 대기 작업은 한가한 세션을 보호하지 않는다.
    assert len(stops) == 1


class RuntimeProcess:
    """수명 신호가 있는 subprocess 대역. 종료는 Event로만 진행한다."""
    def __init__(self, *, done=False, pid=999999):
        self.pid = pid
        self.done = threading.Event()
        self.terminated = threading.Event()
        if done:
            self.done.set()

    @property
    def returncode(self):
        return 0 if self.done.is_set() else None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        import subprocess
        if not self.done.wait(timeout):
            raise subprocess.TimeoutExpired("fake-process", timeout)
        return self.returncode

    def terminate(self):
        self.terminated.set()
        self.done.set()

    def kill(self):
        self.terminate()


@pytest.fixture
def runtime_download(runtime, monkeypatch):
    """aria2만 대체하고 교체·취소·원자 게시를 실제 사이드카에서 실행한다."""
    calls, published, lock = [], {}, threading.RLock()
    blocked = {}
    monkeypatch.setattr(runtime.shutil, "which", lambda name: name)
    monkeypatch.setattr(runtime, "_url_size", lambda item, token: None)
    real_replace = runtime.os.replace

    def replace(src, dst):
        real_replace(src, dst)
        with lock:
            published.setdefault(Path(dst).name, threading.Event()).set()

    def popen(args, **kwargs):
        assert args[0] == "aria2c"
        directory = Path(args[args.index("--dir") + 1])
        name = args[args.index("--out") + 1]
        proc = RuntimeProcess(done=name not in blocked)
        (directory / name).write_bytes(b"model")
        with lock:
            calls.append((args[-1], proc))
            if name in blocked:
                blocked[name].set()
        return proc

    def wait_published(name):
        with lock:
            event = published.setdefault(name, threading.Event())
        assert event.wait(3), f"게시 안 됨: {name}"

    monkeypatch.setattr(runtime.os, "replace", replace)
    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    return types.SimpleNamespace(calls=calls, blocked=blocked, lock=lock, wait=wait_published)


def runtime_client(runtime):
    port = runtime._state["sidecar"].server_address[1]
    return SidecarClient(f"http://127.0.0.1:{port}", "tok")


def test_runtime_model_catalog():
    bundles = json.loads((REPO_ROOT / "colab" / "models.json").read_text())
    assert set(bundles) == {"krea", "h3-image", "h3-video", "wan-video", "moss", "smoke", "qwen-llm"}
    assert len(bundles["krea"]["files"]) == 3
    entries = {}
    for bundle in bundles.values():
        for item in bundle["files"]:
            assert item == entries.setdefault(item["dest"], item)
    assert "loras/krea2_GPT2_lokr.safetensors" not in entries
    assert not list((REPO_ROOT / "colab" / "builds").glob("*.json"))


def test_runtime_models_repeat_and_partial_visibility(runtime, runtime_download, monkeypatch):
    c = runtime_client(runtime)
    present = runtime.COMFY / "models" / "vae" / "present.safetensors"
    present.parent.mkdir(parents=True)
    present.write_bytes(b"existing")
    items = [{"dest": "vae/present.safetensors", "url": "https://example/present"},
             {"dest": "vae/new.safetensors", "url": "https://example/new"}]
    runtime_download.blocked["new.safetensors.part"] = threading.Event()
    assert c.fetch_models(items)["count"] == 2
    assert runtime_download.blocked["new.safetensors.part"].wait(3)
    state = c.status()
    assert state["models"] == ["vae/present.safetensors"]
    assert state["fetching"] == ["vae/new.safetensors"]
    assert c.fetch_models(items)["count"] == 2  # 진행 중인 같은 목록도 409가 아니다.
    with runtime_download.lock:
        assert len(runtime_download.calls) == 1
        proc = runtime_download.calls[0][1]
    assert not proc.terminated.is_set()
    proc.done.set()
    runtime_download.wait("new.safetensors")
    assert c.status()["models"] == ["vae/new.safetensors", "vae/present.safetensors"]
    # 두 번째 배치도 전체 목록을 보내지만 최종 파일이 있으므로 새 전송은 없다.
    checked = threading.Event()
    original_present = runtime._present

    def observed(item, llms):
        result = original_present(item, llms)
        if item == items[-1] and result:
            checked.set()
        return result

    monkeypatch.setattr(runtime, "_present", observed)
    c.fetch_models(items)
    assert checked.wait(3)
    with runtime_download.lock:
        assert len(runtime_download.calls) == 1
    assert c.status()["fetch_errors"] == {}


@pytest.mark.parametrize("replacement", [[], [{"dest": "vae/next.safetensors", "url": "https://example/next"}]])
def test_runtime_models_replacement_cancels_old(runtime, runtime_download, monkeypatch, replacement):
    c = runtime_client(runtime)
    entered = runtime_download.blocked["old.safetensors.part"] = threading.Event()
    finished = threading.Event()
    original_wait = runtime._wait_fetch

    def wait(proc, cancel):
        try:
            return original_wait(proc, cancel)
        finally:
            finished.set()

    monkeypatch.setattr(runtime, "_wait_fetch", wait)
    c.fetch_models([{"dest": "vae/old.safetensors", "url": "https://example/old"}])
    assert entered.wait(3)
    c.fetch_models(replacement)
    assert finished.wait(3)
    with runtime_download.lock:
        assert runtime_download.calls[0][1].terminated.is_set()
    if replacement:
        runtime_download.wait("next.safetensors")
    state = c.status()
    assert "vae/old.safetensors" not in state["models"]
    assert not state["fetch_errors"]
    assert (runtime.COMFY / "models" / "vae" / "old.safetensors.part").is_file()


@pytest.mark.parametrize("valid_drive", [True, False])
def test_runtime_drive_copy_atomic_and_fallback(runtime, runtime_download, monkeypatch, tmp_path, valid_drive):
    c = runtime_client(runtime)
    source = tmp_path / "drive.safetensors"
    source.write_bytes(b"model" if valid_drive else b"bad")
    item = {"dest": "vae/model.safetensors", "url": "https://example/model", "drive": "drive.safetensors",
            "sha256": hashlib.sha256(b"model").hexdigest()}
    monkeypatch.setattr(runtime, "_drive_source", lambda model: source)
    # 1 MiB보다 작아도 복사 중 공개 이름은 절대 나타나면 안 된다.
    original_sha = runtime._sha256

    def sha(path):
        assert path.name.endswith(".part")
        assert c.status()["models"] == []
        return original_sha(path)

    monkeypatch.setattr(runtime, "_sha256", sha)
    c.fetch_models([item])
    runtime_download.wait("model.safetensors")
    assert c.status()["models"] == [item["dest"]]
    assert (runtime.COMFY / "models" / item["dest"]).read_bytes() == b"model"
    with runtime_download.lock:
        assert len(runtime_download.calls) == (0 if valid_drive else 1)


def test_runtime_fetch_errors_are_per_item(runtime, runtime_download, monkeypatch):
    c = runtime_client(runtime)
    failed = threading.Event()
    monkeypatch.setattr(runtime, "log", lambda text: failed.set() if "받기 실패" in text else None)
    c.fetch_models([{"dest": "vae/bad.safetensors", "url": "https://example/bad", "sha256": "0" * 64},
                    {"dest": "vae/good.safetensors", "url": "https://example/good"}])
    assert failed.wait(3)
    runtime_download.wait("good.safetensors")
    state = c.status()
    assert state["models"] == ["vae/good.safetensors"]
    assert list(state["fetch_errors"]) == ["vae/bad.safetensors"]
    assert "SHA-256" in state["fetch_errors"]["vae/bad.safetensors"]
    assert not (runtime.COMFY / "models" / "vae" / "bad.safetensors.part").exists()


@pytest.mark.parametrize("dest", ["../escape", "/escape", "vae/../../escape", "vae/model.part"])
def test_runtime_fetch_rejects_outside_models(runtime, dest):
    c = runtime_client(runtime)
    with pytest.raises(RemoteError, match="400"):
        c.fetch_models([{"dest": dest, "url": "https://example/model"}])
    assert runtime._desired == {}


@pytest.mark.parametrize("space", ["enough", "evict", "insufficient"])
def test_runtime_models_lru_only_when_needed(runtime, runtime_download, monkeypatch, space):
    c = runtime_client(runtime)
    root = runtime.COMFY / "models"
    # 다운로드를 거친 파일만 지울 수 있다. 사용자가 올린 LoKr는 원장에 없다.
    paths = ["vae/old.safetensors", "vae/reused.safetensors", "vae/requested.safetensors", "loras/user.safetensors"]
    for name in paths:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"12345")
    runtime._managed.update({paths[0]: 1, paths[1]: 0, paths[2]: 2})
    current = [dict(dest=name, url="https://example/" + name) for name in paths[:3]]
    # 받기 없이 재요청한 파일의 최근 사용 시각도 갱신한다.
    c.fetch_models([current[1]])
    deleted = []
    original_unlink = Path.unlink

    def unlink(path, *args, **kwargs):
        if str(path).endswith(".safetensors"):
            deleted.append(path.relative_to(root).as_posix())
        return original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    # evict: old 하나만 지우면 충분. insufficient: 후보를 다 지워도 요청·LoKr는 보존.
    def usage(_):
        free = 100 if space == "enough" else (len(deleted) * 10 if space == "evict" else 0)
        return types.SimpleNamespace(free=free)

    monkeypatch.setattr(runtime.shutil, "disk_usage", usage)
    monkeypatch.setattr(runtime, "_url_size", lambda item, token: 10)
    failed = threading.Event()
    monkeypatch.setattr(runtime, "log", lambda text: failed.set() if "받기 실패" in text else None)
    wanted = [current[2], {"dest": "vae/new.safetensors", "url": "https://example/new"}]
    c.fetch_models(wanted)
    if space == "insufficient":
        assert failed.wait(3)
        state = c.status()
        error = state["fetch_errors"]["vae/new.safetensors"]
        assert "디스크 부족: 필요" in error and "남은" in error
        assert deleted == [paths[0], paths[1]]
        assert "vae/new.safetensors" not in state["models"]
    else:
        runtime_download.wait("new.safetensors")
        assert deleted == ([] if space == "enough" else [paths[0]])
    assert (root / paths[2]).is_file()
    assert (root / paths[3]).read_bytes() == b"12345"


def test_runtime_run_registers_gpu_without_fetch_or_server(runtime, monkeypatch):
    events = []
    monkeypatch.setenv("TS_AUTHKEY", "key")
    monkeypatch.setenv("WM_APP_URL", "http://100.64.0.1")
    monkeypatch.setenv("WM_APP_RUNTIME_TOKEN", "runtime-key")
    monkeypatch.setattr(runtime, "start_tailscale", lambda key, name: events.append(("tailnet", name)) or "100.64.0.9")
    monkeypatch.setattr(runtime, "install_comfyui", lambda: events.append(("install",)))
    monkeypatch.setattr(runtime, "register", lambda app, token, info: events.append(("register", info)) or {"id": "s"})
    monkeypatch.setattr(runtime, "serve_forever", lambda: events.append(("wait",)))
    monkeypatch.setattr(runtime, "replace_models", lambda *args: pytest.fail("시작 시 모델 받기 금지"))
    monkeypatch.setattr(runtime, "_spawn_server", lambda *args: pytest.fail("시작 시 GPU 서버 금지"))
    runtime.run(gpu="A100", name="wm-start-123")
    assert events[0] == ("tailnet", "wm-start-123")
    info = next(event[1] for event in events if event[0] == "register")
    assert set(info) == {"name", "comfy_url", "sidecar_url", "sidecar_token", "gpu"}
    assert info["gpu"] == "NVIDIA A100" and info["name"] == "wm-start-123"
    assert events[-1] == ("wait",)


@pytest.mark.parametrize("old,target", [("comfy", "llm"), ("llm", "comfy"), ("kiln", "comfy"), ("kiln", "kiln")])
@pytest.mark.parametrize("exits", [True, False])
def test_runtime_gpu_handoff_waits_for_process_exit(runtime, monkeypatch, old, target, exits):
    import subprocess
    c = runtime_client(runtime)
    waiting, release, done = threading.Event(), threading.Event(), threading.Event()
    old_proc = RuntimeProcess()
    runtime._processes[old] = old_proc
    runtime._gpu_proc["for"] = old
    starts, result = [], []
    monkeypatch.setattr(runtime, "comfy_alive", lambda timeout=3: True)  # /free 200·빈 큐와 무관하게 프로세스만 본다.
    monkeypatch.setattr(runtime, "_llm_alive", lambda timeout=3: True)  # 빈 /api/ps가 로딩 종료를 증명하지 못한다.
    monkeypatch.setattr(runtime, "_terminate", lambda proc: proc.terminated.set())
    # Fake RuntimeProcess has no real POSIX process group; simulate group exit once proc exits.
    if hasattr(runtime.os, "killpg"):
        def fake_killpg(pid, sig):
            if old_proc.poll() is not None:
                raise ProcessLookupError(pid)
        monkeypatch.setattr(runtime.os, "killpg", fake_killpg)

    def wait(timeout=None):
        assert timeout <= 120
        waiting.set()
        assert release.wait(3)
        if not exits:
            raise subprocess.TimeoutExpired("old", timeout)
        old_proc.done.set()
        return 0

    old_proc.wait = wait

    def spawn(kind, deadline):
        assert old_proc.poll() is not None
        starts.append(kind)
        proc = RuntimeProcess()
        runtime._processes[kind] = proc
        return proc

    monkeypatch.setattr(runtime, "_spawn_server", spawn)

    def handoff():
        try:
            result.append(c.gpu(target))
        except RemoteError as error:
            result.append(error)
        finally:
            done.set()

    thread = threading.Thread(target=handoff)
    thread.start()
    try:
        assert waiting.wait(3)
        assert old_proc.poll() is None and starts == [] and not done.is_set()
        assert c.status()["gpu_proc"]["switching"] == target
        release.set()
        assert done.wait(3)
        if exits:
            assert starts == ([] if target == "kiln" else [target])
            assert result[0]["for"] == target
        else:
            assert starts == [] and isinstance(result[0], RemoteError)
            assert "120" in str(result[0])
            assert runtime._gpu_proc["error"]
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()


def test_runtime_gpu_server_must_respond(runtime, monkeypatch):
    c = runtime_client(runtime)
    proc = RuntimeProcess()
    monkeypatch.setattr(runtime, "_spawn_server", lambda kind, deadline: proc)
    monkeypatch.setattr(runtime, "comfy_alive", lambda timeout=3: False)
    ticks = iter([0, 121])
    monkeypatch.setattr(runtime, "time", types.SimpleNamespace(monotonic=lambda: next(ticks)))
    with pytest.raises(RemoteError, match="120"):
        c.gpu("comfy")
    assert runtime._gpu_proc["error"]


def test_runtime_kiln_files_and_per_job_result(runtime, monkeypatch, tmp_path):
    c = runtime_client(runtime)
    source = tmp_path / "local"
    source.write_bytes(b"code")
    sha = hashlib.sha256(b"code").hexdigest()
    for job_id in ("job-first", "job-second"):
        for name in ("job.json", "kiln_train.py", "kiln_scoring.py"):
            assert c.upload_kiln(source, job_id, name, sha) == sha
        assert c.sha256("kiln", job_id + "/job.json") == {"sha256": sha, "bytes": 4}
    assert c.download_kiln("job-first", "job.json") == b"code"
    with pytest.raises(RemoteError):
        c.upload_kiln(source, "job-first", "bad.json", "0" * 64)
    assert not runtime._job_path("job-first", "bad.json").exists()
    processes, calls = [], []

    def popen(argv, **kwargs):
        proc = RuntimeProcess()
        calls.append((argv, kwargs))
        processes.append(proc)
        return proc

    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    monkeypatch.setattr(runtime, "_terminate", lambda proc: proc.terminate())
    c.gpu("kiln")
    c.kiln_start("job-first")
    assert c.status()["kiln"] == {"job_id": "job-first", "running": True, "exit_code": None, "result": None}
    runtime._job_path("job-first", "done.json").write_text('{"files": {}}')
    # 종료 전의 결과는 게시하지 않는다.
    assert c.status()["kiln"]["result"] is None
    with pytest.raises(RemoteError, match="409"):
        c.kiln_start("job-second")
    processes[0].done.set()
    assert c.status()["kiln"]["result"] == {"done": {"files": {}}}
    c.kiln_start("job-second")
    assert c.status()["kiln"]["job_id"] == "job-second"
    c.kiln_stop("job-first")  # 옛 작업의 정리는 새 작업을 죽이지 않는다.
    assert not processes[1].terminated.is_set()
    processes[1].done.set()
    assert c.status()["kiln"]["result"] is None  # 앞 작업의 done을 읽지 않는다.
    assert calls[1][0] == [sys.executable, str(runtime._job_path("job-second", "kiln_train.py")),
                            str(runtime._job_path("job-second"))]


def test_runtime_gpu_new_server_waits_for_response(runtime, monkeypatch):
    c = runtime_client(runtime)
    starting, ready, done = threading.Event(), threading.Event(), threading.Event()
    proc = RuntimeProcess()
    result = []
    clock = runtime.time

    def pause(seconds):
        starting.set()
        assert ready.wait(3)

    def spawn(kind, deadline):
        assert kind == "comfy"
        runtime._processes[kind] = proc
        return proc

    monkeypatch.setattr(runtime, "_spawn_server", spawn)
    monkeypatch.setattr(runtime, "comfy_alive", lambda timeout=3: ready.is_set())
    monkeypatch.setattr(runtime, "time", types.SimpleNamespace(monotonic=clock.monotonic, time=clock.time, sleep=pause))

    def request():
        try:
            result.append(c.gpu("comfy"))
        finally:
            done.set()

    thread = threading.Thread(target=request)
    thread.start()
    try:
        assert starting.wait(3)
        assert proc.poll() is None and not done.is_set()
        assert c.status()["gpu_proc"]["switching"] == "comfy"
        ready.set()
        assert done.wait(3)
        assert result[0]["for"] == "comfy"
    finally:
        ready.set()
        thread.join(3)
    assert not thread.is_alive()


def test_runtime_llm_models_are_pulled_once(runtime, monkeypatch):
    c = runtime_client(runtime)
    installed, pulls = [], []
    lock = threading.RLock()
    checked = threading.Event()

    def llms():
        with lock:
            if installed:
                checked.set()
            return list(installed)

    def popen(argv, **kwargs):
        assert argv == ["ollama", "pull", "qwen:4b"]
        assert runtime._gpu_proc["for"] == "llm"
        with lock:
            pulls.append(argv[-1])
            installed.append(argv[-1])
        return RuntimeProcess(done=True)

    monkeypatch.setattr(runtime, "llms", llms)
    monkeypatch.setattr(runtime, "_spawn_server", lambda kind, deadline: RuntimeProcess())
    monkeypatch.setattr(runtime, "_llm_alive", lambda timeout=3: True)
    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    c.gpu("llm")
    c.fetch_models([{"llm": "qwen:4b"}])
    assert checked.wait(3)
    assert c.status()["llms"] == ["qwen:4b"]
    checked.clear()
    c.fetch_models([{"llm": "qwen:4b"}])
    assert checked.wait(3)
    with lock:
        assert pulls == ["qwen:4b"]


def test_runtime_drive_replaces_partial_without_unnecessary_eviction(runtime, runtime_download, monkeypatch, tmp_path):
    c = runtime_client(runtime)
    source = tmp_path / "drive-model"
    source.write_bytes(b"model")
    old = runtime.COMFY / "models" / "vae" / "old.safetensors"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    runtime._managed["vae/old.safetensors"] = 0
    part = old.with_name("new.safetensors.part")
    part.write_bytes(b"part!")
    monkeypatch.setattr(runtime, "_drive_source", lambda item: source)
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda root: types.SimpleNamespace(
        free=5 - (part.stat().st_size if part.exists() else 0)))
    c.fetch_models([{"dest": "vae/new.safetensors", "url": "https://example/new", "drive": "new"}])
    runtime_download.wait("new.safetensors")
    assert old.read_bytes() == b"old"
    assert not runtime_download.calls


def test_runtime_tailnet_uses_requested_name_when_already_running(runtime, monkeypatch):
    calls = []
    monkeypatch.setattr(runtime.shutil, "which", lambda name: name)

    def ts(*args, **kwargs):
        calls.append(args)
        stdout = '{"BackendState":"Running"}' if args[0] == "status" else "100.64.0.9\n"
        return types.SimpleNamespace(returncode=0, stdout=stdout)

    monkeypatch.setattr(runtime, "ts", ts)
    assert runtime.start_tailscale("auth", "wm-start-123") == "100.64.0.9"
    assert ("set", "--hostname=wm-start-123") in calls



def test_runtime_llm_inventory_survives_gpu_server_exit(runtime, monkeypatch):
    import io
    original_open = runtime.urllib.request.urlopen
    monkeypatch.setattr(runtime.urllib.request, "urlopen", lambda *a, **k:
                        io.BytesIO(b'{"models":[{"name":"qwen:4b"}]}'))
    assert runtime.llms() == ["qwen:4b"]
    monkeypatch.setattr(runtime.urllib.request, "urlopen", original_open)
    # 서버 종료·일시 무응답은 설치된 LLM 삭제가 아니다.
    assert runtime.status()["llms"] == ["qwen:4b"]
    assert runtime._present({"llm": "qwen:4b"}, runtime.llms())


@pytest.mark.parametrize("exits", [True, False])
@pytest.mark.parametrize("target", ["kiln", "llm"])
def test_runtime_gpu_waits_for_runner_group_after_server_exit(runtime, monkeypatch, exits, target):
    import subprocess
    proc = RuntimeProcess(done=True)  # 부모 서버는 이미 끝났지만 runner는 살아 있다.
    proc.pid = 1234
    runtime._processes["llm"] = proc
    observed = []
    alive = [True]
    clock = [0]
    def killpg(pid, sig):
        assert pid == proc.pid
        observed.append(sig)
        if not alive[0]:
            raise ProcessLookupError()
    monkeypatch.setattr(runtime, "os", types.SimpleNamespace(name="posix", killpg=killpg))
    def pause(seconds):
        assert runtime._gpu_proc["switching"] == target
        assert runtime._gpu_proc["for"] != target
        clock[0] += 1 if exits else 121
        if exits:
            alive[0] = False
    monkeypatch.setattr(runtime, "time", types.SimpleNamespace(monotonic=lambda: clock[0], sleep=pause))
    def spawn(kind, deadline):
        assert not alive[0]
        fresh = RuntimeProcess()
        runtime._processes[kind] = fresh
        return fresh
    monkeypatch.setattr(runtime, "_spawn_server", spawn)
    monkeypatch.setattr(runtime, "_llm_alive", lambda timeout: True)
    if exits:
        assert runtime.handoff(target)["for"] == target
    else:
        with pytest.raises(RuntimeError, match="120"):
            runtime.handoff(target)
    assert 0 in observed and runtime.signal.SIGTERM in observed



def test_runtime_cancelled_size_lookup_cannot_evict(runtime, runtime_download, monkeypatch):
    c = runtime_client(runtime)
    old = runtime.COMFY / "models" / "vae" / "old.safetensors"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"preserve")
    runtime._managed["vae/old.safetensors"] = 0
    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    def size(item, token):
        entered.set()
        assert release.wait(3)
        return 100
    original_fetch = runtime._fetch_file
    def fetch(item, cancel):
        try:
            return original_fetch(item, cancel)
        finally:
            finished.set()
    monkeypatch.setattr(runtime, "_url_size", size)
    monkeypatch.setattr(runtime, "_fetch_file", fetch)
    monkeypatch.setattr(runtime.shutil, "disk_usage", lambda root: types.SimpleNamespace(free=0))
    c.fetch_models([{"dest": "vae/new.safetensors", "url": "https://example/new"}])
    try:
        assert entered.wait(3)
        c.fetch_models([])
        release.set()
        assert finished.wait(3)
        assert old.read_bytes() == b"preserve"
        assert runtime_download.calls == []
        assert c.status()["fetch_errors"] == {}
    finally:
        release.set()



@pytest.mark.parametrize("end", ["cancel", "handoff_error"])
def test_change_models_resumed_before_ensure_stops_existing_fetch(api, runtime, runtime_download, monkeypatch, end):
    from conftest import Api, make_world
    from world_maker import colabcli
    from world_maker.remote import RemoteError, SidecarClient
    c = runtime_client(runtime)
    item = colabcli.bundle_models(["smoke"])[0]
    entered = runtime_download.blocked[Path(item["dest"]).name + ".part"] = threading.Event()
    c.fetch_models([item])
    assert entered.wait(2)
    with runtime_download.lock:
        proc = runtime_download.calls[0][1]
    assert proc.poll() is None and item["dest"] in c.status()["fetching"]
    session = api("POST", "/sessions", role="user", json={"name": "real-sidecar", "gpu": "NVIDIA A100",
        "comfy_url": "http://127.0.0.1:8188", "sidecar_url": c.http.base_url, "sidecar_token": "tok"}).json()
    queued = api.world.submit("session.change_models", {"session_id": session["id"],
        "bundles": ["smoke", "qwen-llm"]}, "user")
    api.world.jobs.update(queued["id"], state="running", session_id=session["id"])
    if end == "cancel":
        api.world.cancel(queued["id"], "user")
    else:
        def fail_gpu(*args):
            raise RemoteError("handoff failed before ensure")
        monkeypatch.setattr(SidecarClient, "gpu", fail_gpu)
    restored = make_world(api.world.config, types.SimpleNamespace(transport_factory=lambda url: None, cli=lambda argv: None))
    restored_api = Api(restored)
    assert restored_api.workers["gen"].run_once()
    done = restored.jobs.get(queued["id"])
    assert done["state"] == ("cancelled" if end == "cancel" else "failed")
    assert proc.terminated.wait(2), "갖추기 진입 전 종료가 이전 받기를 남겼습니다"
    assert runtime._desired == {} and c.status()["fetching"] == []
    assert item["dest"] not in c.status()["models"]
