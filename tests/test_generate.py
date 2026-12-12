from __future__ import annotations

import copy
import ctypes
import json
import os
import socket
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from queue import Empty
from types import SimpleNamespace

import pytest
from test_factory import CANON, COVERAGE, EVALS, ITEMS
from test_packs import CONCEPT, PORT, complete_sources, create, detail, payload, sha, write
from world_maker.config import Config
from world_maker.core import Cancelled, JobError
from world_maker.events import Hub
from world_maker.genbackend import CommandBackend
from world_maker.kinds.generate import rows
from world_maker.worker import JobContext


class BackendContext(JobContext):
    def __init__(self, config):
        self.id = "backend-test"
        self.world = SimpleNamespace(config=config, events=Hub())
        self.cancel = threading.Event()
        self.logs = []

    def check_cancel(self):
        if self.cancel.is_set():
            raise Cancelled()

    def cancelled(self):
        return self.cancel.is_set()

    def log(self, text):
        self.logs.append(text)


def command_script(tmp_path, text):
    script = tmp_path / "command.py"
    script.write_text(text, encoding="utf-8")
    return [sys.executable, str(script)]


def test_command_backend_child_holds_output(config, tmp_path):
    argv = command_script(tmp_path, """
import subprocess, sys
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(2)'])
sys.stdout.reconfigure(encoding='utf-8')
print('완료', flush=True)
""")
    ctx = BackendContext(config)
    start = time.monotonic()
    result = CommandBackend(argv, timeout=10).run(ctx, "프롬프트")
    assert result.strip() == "완료"
    assert time.monotonic() - start < 1.5
    assert not any(t.name.startswith("wm-gen-") for t in threading.enumerate())


def process_alive(pid):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # Linux 컨테이너 init이 회수하지 않은 좀비는 이미 종료한 프로세스다.
    stat = Path(f"/proc/{pid}/stat")
    try:
        if stat.exists() and stat.read_text().split(") ", 1)[1].startswith("Z"):
            return False
    except (FileNotFoundError, ProcessLookupError):  # 읽는 사이에 회수되면 read가 ESRCH를 낸다
        return False
    return True


def run_tree_case(config, tmp_path, cancel):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        port = listener.getsockname()[1]
        child = (
            "import socket,os,json,time; "
            f"s=socket.create_connection(('127.0.0.1',{port})); "
            "s.sendall(json.dumps([os.getppid(),os.getpid()]).encode()); s.close(); time.sleep(60)"
        )
        argv = command_script(tmp_path, f"""
import subprocess, sys, time
subprocess.Popen([sys.executable, '-c', {child!r}])
time.sleep(60)
""")
        ctx = BackendContext(config)
        errors = []

        def run():
            try:
                CommandBackend(argv, timeout=10 if cancel else 2).run(ctx, "hello")
            except Exception as e:
                errors.append(e)

        thread = threading.Thread(target=run)
        thread.start()
        with listener.accept()[0] as connection:
            connection.settimeout(5)
            pids = json.loads(connection.recv(1024))
        assert all(process_alive(pid) for pid in pids)
        if cancel:
            ctx.cancel.set()
            ctx.world.events.wake()
        thread.join(timeout=5)
        assert not thread.is_alive()
        assert len(errors) == 1
        assert isinstance(errors[0], Cancelled if cancel else JobError)
        if not cancel:
            assert "기한 초과" in str(errors[0])
        deadline = time.monotonic() + 2
        while any(process_alive(pid) for pid in pids) and time.monotonic() < deadline:
            time.sleep(0.01)
        assert not any(process_alive(pid) for pid in pids)
        assert not any(t.name.startswith("wm-gen-") for t in threading.enumerate())


def test_command_timeout_kills_tree(config, tmp_path):
    run_tree_case(config, tmp_path, cancel=False)


def test_command_cancel_kills_tree(config, tmp_path):
    run_tree_case(config, tmp_path, cancel=True)


def test_command_nonzero_reports_stderr(config, tmp_path):
    argv = command_script(tmp_path, "import sys; sys.stderr.reconfigure(encoding='utf-8'); print('원인', file=sys.stderr); sys.exit(7)")
    ctx = BackendContext(config)
    with pytest.raises(JobError, match="종료 코드 7"):
        CommandBackend(argv).run(ctx, "hello")
    assert "원인" in "".join(ctx.logs)


def test_command_timeout_when_stdin_not_read(config, tmp_path):
    argv = command_script(tmp_path, "import time; time.sleep(60)")
    with pytest.raises(JobError, match="기한 초과"):
        CommandBackend(argv, timeout=0.2).run(BackendContext(config), "a" * 200000)


@pytest.mark.skipif(os.name != "nt", reason="Windows .cmd 진입점")
def test_command_windows_cmd(config, tmp_path, monkeypatch):
    directory = tmp_path / "command space"
    directory.mkdir()
    script = directory / "generator.cmd"
    script.write_text('@echo off\r\necho {"ok":true}\r\n', encoding="ascii")
    monkeypatch.setenv("PATH", str(directory) + os.pathsep + os.environ["PATH"])
    result = CommandBackend(["generator"]).run(BackendContext(config), "hello")
    assert json.loads(result) == {"ok": True}


def test_command_config(tmp_path, monkeypatch):
    monkeypatch.setenv("WORLD_MAKER_GEN_CMD", json.dumps([sys.executable, "-c", "print(1)"]))
    monkeypatch.setenv("WORLD_MAKER_GEN_MODEL", "test-model")
    monkeypatch.setenv("WORLD_MAKER_GEN_TIMEOUT", "12.5")
    monkeypatch.delenv("WORLD_MAKER_PACKS", raising=False)
    monkeypatch.delenv("WORLD_MAKER_LORAS", raising=False)
    cfg = Config.load(tmp_path / "home")
    assert cfg.gen_cmd == [sys.executable, "-c", "print(1)"]
    assert cfg.gen_model == "test-model"
    assert cfg.gen_timeout == 12.5
    monkeypatch.setenv("WORLD_MAKER_GEN_CMD", '"not-an-array"')
    with pytest.raises(ValueError, match="WORLD_MAKER_GEN_CMD"):
        Config.load(tmp_path / "home")
    monkeypatch.setenv("WORLD_MAKER_GEN_CMD", '["python"]')
    monkeypatch.setenv("WORLD_MAKER_GEN_TIMEOUT", "nan")
    with pytest.raises(ValueError, match="WORLD_MAKER_GEN_TIMEOUT"):
        Config.load(tmp_path / "home")


@pytest.fixture
def backend(api, monkeypatch):
    api.world.config.gen_cmd = [sys.executable, "unused-fake-backend"]
    state = SimpleNamespace(answer={}, calls=[], callback=None, response=None)

    def run(self, ctx, prompt):
        state.calls.append((list(self.argv), self.model, prompt))
        if state.callback:
            state.callback(ctx)
        if state.response is not None:
            return state.response
        return "```json\n" + json.dumps(state.answer, ensure_ascii=False) + "\n```"

    monkeypatch.setattr(CommandBackend, "run", run)
    return state


def submit_generate(api, target, **params):
    if target not in ("concept", "world"):
        params.setdefault("pack", "haneul")
    response = api("POST", "/jobs", json={"kind": "factory.generate", "params": {"target": target, **params}})
    assert response.status_code == 202, response.text
    return response.json()


def finish(api, job, state="succeeded"):
    api.run_all()
    result = api.world.jobs.get(job["id"])
    assert result["state"] == state, result
    return result


def output(api, job, name):
    response = api("GET", f"/jobs/{job['id']}/outputs/{name}")
    assert response.status_code == 200, response.text
    return response.content


def source_snapshot(api):
    root = api.world.config.packs_dir / "haneul"
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("target", ["concept", "canon", "coverage", "items", "eval"])
def test_semi_keeps_sources(api, backend, target):
    complete_sources(api)
    backend.answer = {
        "concepts": [{"concept": CONCEPT, "token": "ch_new"}],
        "canon.md": "# 새 정본", "canon.json": CANON, "coverage": COVERAGE,
        "items": [dict(ITEMS[0], id="new")], "eval": EVALS, "scoring-groups": {"등대": ["등대"]},
        "questions": [{"element": "A1", "kind": "공백", "note": "확인", "items": []}],
    }
    before = source_snapshot(api)
    job = finish(api, submit_generate(api, target))
    assert source_snapshot(api) == before
    assert len(backend.calls) == 1
    assert json.loads(output(api, job, "questions.json")) == backend.answer["questions"]
    assert output(api, job, "prompt.md").decode("utf-8") == backend.calls[0][2]
    for name in job["result"]["drafts"]:
        raw = output(api, job, name)
        entry = next(o for o in job["outputs"] if o["name"] == name)
        assert sha(raw) == entry["sha256"]
    if target == "items":
        draft = rows(output(api, job, "dataset/items.jsonl"))
        assert draft[:-1] == ITEMS
        assert draft[-1]["origin"] == {"mode": "semi", "from_job": job["id"], "edited": False}
    manifest = api("GET", f"/jobs/{job['id']}/manifest").json()
    assert manifest["inputs"] == job["inputs"] and manifest["outputs"] == job["outputs"]


def prepare_items(api):
    create(api)
    write(api, "canon.md", b"# canon")
    write(api, "canon.json", payload(CANON))
    write(api, "dataset/coverage.json", payload(COVERAGE))
    write(api, "_tags.json", payload({"axes": {"상대": ["아이", "손님"]}}), registry=True)
    write(api, "_boundary.json", payload({"skeletons": [{"id": "sk-01"}]}), registry=True)


def test_auto_writes_passing(api, backend):
    prepare_items(api)
    backend.answer = {"items": [ITEMS[0], dict(ITEMS[1], character="ch_wrong"),
                                 dict(ITEMS[0], id="bad-shape", source_fields=None)]}
    job = finish(api, submit_generate(api, "items", mode="auto"))
    assert job["result"]["written"] == ["dataset/items.jsonl"]
    assert [r["id"] for r in job["result"]["rejected"]] == ["i2", "bad-shape"]
    rejected = json.loads(output(api, job, "rejected.json"))
    assert [{"id": r["id"], "reasons": r["reasons"]} for r in rejected] == job["result"]["rejected"]
    assert [r["item"]["id"] for r in rejected] == ["i2", "bad-shape"]
    accepted = rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)
    assert len(accepted) == 1 and accepted[0]["id"] == "i1"
    assert accepted[0]["origin"]["mode"] == "auto"
    record = detail(api)["files"]["dataset/items.jsonl"]
    assert record["mode"] == "auto" and record["from_job"] == job["id"]
    assert set(record["based_on"]) == {"canon.md", "canon.json", "dataset/coverage.json"}
    # 전부 탈락해도 성공이며, 원본과 pack.json·팩 이벤트는 바뀌지 않는다.
    before = source_snapshot(api)
    backend.answer = {"items": [dict(ITEMS[0], character="ch_wrong")]}
    sub = api.world.events.subscribe()
    try:
        rejected = finish(api, submit_generate(api, "items", mode="auto"))
        assert rejected["result"]["written"] == []
        assert source_snapshot(api) == before
        events = []
        while True:
            try:
                events.append(sub.get(timeout=0.001))
            except Empty:
                break
        assert not any(e["type"] == "pack" for e in events)
    finally:
        sub.close()


def test_auto_concept_creates_pack(api, backend):
    create(api)
    backend.answer = {"concepts": [
        {"concept": {"name": "불완전"}, "token": "ch_bad"},
        {"concept": CONCEPT, "token": "invalid"},
        {"concept": CONCEPT, "token": "ch_haneul"},
        {"concept": dict(CONCEPT, name="다음"), "token": "ch_next"},
        {"concept": CONCEPT, "token": "ch_later"},
    ]}
    job = finish(api, submit_generate(api, "concept", mode="auto", count=5,
                                      slots={"genre": "다른 장르", "world": "", "lore": "비가 그치지 않는다."}))
    assert job["result"]["written"] == ["next"]
    # 준 슬롯은 응답 값이 아니라 접수 값으로 남고, 빈 슬롯은 응답 값을 덮지 않는다.
    assert json.loads(api("GET", "/packs/next/files/concept.json").content)["slots"] == dict(
        CONCEPT.get("slots", {}), genre="다른 장르", lore="비가 그치지 않는다.")
    assert len(job["result"]["rejected"]) == 3
    assert "토큰 중복" in job["result"]["rejected"][2]["reasons"][0]
    new = detail(api, "next")
    assert new["files"]["concept.json"]["mode"] == "auto"
    assert new["files"]["concept.json"]["from_job"] == job["id"]
    assert api("GET", "/packs/later").status_code == 404


@pytest.mark.parametrize("target", ["canon", "coverage", "items", "eval"])
def test_input_changed_fails(api, backend, target):
    complete_sources(api)
    job = submit_generate(api, target)
    changed = "concept.json" if target == "canon" else "canon.md"
    write(api, changed, payload(dict(CONCEPT, identity="고친 정체성")) if changed == "concept.json" else b"changed")
    job = finish(api, job, "failed")
    assert "바뀌었습니다" in job["error"] and backend.calls == []


@pytest.mark.parametrize("changed", ["canon.md", "canon.json", "_tags.json", "dataset/items.jsonl"])
def test_human_edit_during_generate(api, backend, changed):
    complete_sources(api)
    backend.answer = {"items": [dict(ITEMS[0], id="new")]}
    snapshots = []

    def edit(ctx):
        write(api, changed, payload({"axes": {"상대": ["친구"]}}) if changed == "_tags.json" else b"human edit",
              registry=changed.startswith("_"))
        snapshots.append(source_snapshot(api))

    backend.callback = edit
    job = finish(api, submit_generate(api, "items", mode="auto"), "failed")
    assert "바뀌었습니다" in job["error"]
    assert source_snapshot(api) == snapshots[0]


@pytest.mark.parametrize("valid", [True, False])
def test_auto_eval_groups_not_stale(api, backend, valid):
    complete_sources(api)
    backend.answer = {"eval": EVALS, "scoring-groups": {"등대": ["새 동의 표현"]} if valid else {}}
    before = source_snapshot(api)
    job = finish(api, submit_generate(api, "eval", mode="auto"))
    if not valid:
        assert job["result"]["written"] == [] and job["result"]["rejected"]
        assert source_snapshot(api) == before
    else:
        assert job["result"]["written"] == ["dataset/eval.jsonl", "dataset/scoring-groups.json"]
        meta = detail(api)
        assert "dataset/scoring-groups.json" not in meta["stale"]
        assert meta["files"]["dataset/scoring-groups.json"]["based_on"] == {
            "dataset/eval.jsonl": meta["files"]["dataset/eval.jsonl"]["sha256"]}


@pytest.mark.parametrize("reserve_pair", [True, False])
def test_auto_items_cell_quota(api, backend, reserve_pair):
    prepare_items(api)
    single = dict(ITEMS[2], id="single-1")
    overflow = dict(ITEMS[2], id="single-2", prompt="하늘에게 다시 묻는다", response="하늘은 다른 배를 안내한다")
    if not reserve_pair:
        write(api, "dataset/coverage.json", payload(dict(COVERAGE, pairs={})))
    backend.answer = {"items": [single, overflow, ITEMS[1]] if reserve_pair else [ITEMS[1], single, overflow]}
    job = submit_generate(api, "items", mode="auto")
    cells = {(c["element"], c["format"]): c["count"] for c in job["conditions"]["cells"]}
    if reserve_pair:
        assert cells["A1", "시연"] == cells["A1+A2", "시연"] == 1
    else:
        assert cells["A1", "시연"] == 2 and cells["A2", "시연"] == 1
    job = finish(api, job)
    assert [r["id"] for r in job["result"]["rejected"]] == ["single-2"]
    assert [it["id"] for it in rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)] == (
        ["single-1", "i2"] if reserve_pair else ["i2", "single-1"])


def test_resume_does_not_recall(api, backend):
    create(api)
    job = submit_generate(api, "canon")
    api.world.jobs.update(job["id"], state="running", runtime={"backend_started": True})
    job = finish(api, job, "failed")
    assert "다시 호출하지 않습니다" in job["error"] and backend.calls == []


def test_no_backend_400(api):
    api.world.config.gen_cmd = None
    response = api("POST", "/jobs", json={"kind": "factory.generate", "params": {"target": "concept"}})
    assert response.status_code == 400 and "WORLD_MAKER_GEN_CMD" in response.text


@pytest.mark.parametrize("target", ["canon", "coverage"])
@pytest.mark.parametrize("valid", [True, False])
def test_auto_structure_checks(api, backend, target, valid):
    complete_sources(api)
    backend.answer = {"canon.md": "# 정본", "canon.json": CANON if valid else dict(CANON, token="ch_other"),
                      "coverage": COVERAGE if valid else {"cells": {"no-such-element": {"시연": 1}}}}
    before = source_snapshot(api)
    job = finish(api, submit_generate(api, target, mode="auto"))
    if valid:
        assert job["result"]["written"] and job["result"]["rejected"] == []
    else:
        assert job["result"]["written"] == [] and job["result"]["rejected"]
        assert source_snapshot(api) == before


def test_generate_admission_snapshot(api, backend):
    complete_sources(api)
    api.world.config.gen_model = "frozen-model"
    # 빈 셀만 지정할 수 있으며 bool은 정수 count가 아니다.
    for params in ({"count": True}, {"count": 0}, {"cells": [{"element": "A1", "format": "경계"}]}):
        response = api("POST", "/jobs", json={"kind": "factory.generate", "params": {"target": "items", "pack": "haneul", **params}})
        assert response.status_code == 400, response.text
    job = submit_generate(api, "canon")
    condition = job["conditions"]
    assert condition["backend"]["model"] == "frozen-model"
    assert condition["template_sha256"] == sha(api.world.jobs.get(job["id"])["plan"]["template"].encode("utf-8"))
    assert condition["inputs"] == {"concept.json": detail(api)["files"]["concept.json"]["sha256"]}
    api.world.config.gen_cmd = ["changed-backend"]
    api.world.config.gen_model = "changed-model"
    backend.answer = {"canon.md": "# 정본", "canon.json": CANON}
    finish(api, job)
    assert backend.calls[0][:2] == ([sys.executable, "unused-fake-backend"], "frozen-model")
    kinds = {k["kind"]: k for k in api("GET", "/kinds").json()}
    assert kinds["factory.generate"]["params"]["count"] == "integer"
    assert kinds["factory.generate"]["lane"] == "factory-gen"


def test_generation_lane_does_not_block_audit(api, backend):
    complete_sources(api)
    started = threading.Event()

    def wait(ctx):
        started.set()
        ctx.wait_cancel(10)
        ctx.check_cancel()

    backend.callback = wait
    job = submit_generate(api, "canon")
    worker = api.workers["factory-gen"]
    worker.start()
    try:
        assert started.wait(2)
        audit = api.world.submit("factory.audit", {"pack": "haneul"}, "agent")
        assert api.workers["factory"].run_once()
        done = api.world.jobs.get(audit["id"])
        assert done["state"] == "succeeded" and done["result"]["ok"]
        assert api.world.jobs.get(job["id"])["state"] == "running"
    finally:
        api.world.cancel(job["id"], "agent")
        worker.stop()
    assert api.world.jobs.get(job["id"])["state"] == "cancelled"


def test_command_shutdown_records_failure(api, tmp_path):
    create(api)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        port = listener.getsockname()[1]
        api.world.config.gen_cmd = command_script(tmp_path, f"""
import os, socket, time
with socket.create_connection(('127.0.0.1', {port})) as connection:
    connection.sendall(str(os.getpid()).encode())
time.sleep(60)
""")
        job = submit_generate(api, "canon")
        thread = threading.Thread(target=api.workers["factory-gen"].run_once)
        thread.start()
        try:
            with listener.accept()[0] as connection:
                connection.settimeout(5)
                pid = int(connection.recv(1024))
            assert process_alive(pid)
        finally:
            api.world.events.close()
            thread.join(timeout=5)
        assert not thread.is_alive() and not process_alive(pid)
    done = api("GET", f"/jobs/{job['id']}").json()
    assert done["state"] == "failed" and not done["cancel_requested"]
    assert "서버 종료" in done["error"]
    log = api("GET", f"/jobs/{job['id']}/logs").text
    assert "서버 종료" in log and "취소됨" not in log
    assert not any(t.name.startswith("wm-gen-") for t in threading.enumerate())


@pytest.mark.parametrize("exit_code", [0, 7])
def test_command_completed_before_shutdown(api, tmp_path, monkeypatch, exit_code):
    create(api)
    response = payload({"canon.md": "# 완성된 정본", "canon.json": CANON})
    api.world.config.gen_cmd = command_script(tmp_path,
        f"import sys; sys.stdout.buffer.write({response!r}); sys.exit({exit_code})")
    wait_cancel = JobContext.wait_cancel

    def close_after_exit(ctx, timeout=None, *, until=None):
        # 실제 명령 종료가 먼저 관측되고, 판별 직전에 종료 신호가 겹친 순서를 고정한다.
        assert until.wait(5)
        ctx.world.events.close()
        return wait_cancel(ctx, timeout, until=until)

    monkeypatch.setattr(JobContext, "wait_cancel", close_after_exit)
    job = finish(api, submit_generate(api, "canon"), "succeeded" if exit_code == 0 else "failed")
    if exit_code == 0:
        assert output(api, job, "response.txt") == response
        assert output(api, job, "canon.md").decode("utf-8") == "# 완성된 정본"
    else:
        assert "종료 코드 7" in job["error"]
    assert not job["cancel_requested"]
    assert not any(t.name.startswith("wm-gen-") for t in threading.enumerate())


@pytest.mark.parametrize("unedited_candidate", [True, False])
def test_semi_concept_mixed_candidates(api, backend, unedited_candidate):
    candidates = ["잘못된 후보", None, {}, {"token": "ch_bad"}]
    if unedited_candidate:
        candidates.append({"concept": CONCEPT, "token": "ch_haneul"})
    backend.answer = {"concepts": candidates}
    job = finish(api, submit_generate(api, "concept"))
    response = api("POST", "/packs", json={"concept": CONCEPT, "token": "ch_haneul",
                                            "mode": "semi", "from_job": job["id"]})
    assert response.status_code == 201, response.text
    entry = response.json()["files"]["concept.json"]
    assert entry["edited"] is not unedited_candidate
    assert entry["mode"] == "semi" and entry["from_job"] == job["id"]


def prompt_data(api, job):
    return json.loads(output(api, job, "prompt.md").decode("utf-8").rsplit("\n\n", 1)[1])


def test_fix_prompt_carries_rejected_and_drafts(api, backend):
    create(api)
    before = source_snapshot(api)
    backend.answer = {"canon.md": "# 잘못된 토큰", "canon.json": dict(CANON, token="ch_wrong")}
    first = finish(api, submit_generate(api, "canon", mode="auto"))
    assert first["result"]["written"] == []
    assert "token" in " ".join(first["result"]["rejected"][0]["reasons"])
    assert source_snapshot(api) == before
    assert "fix" not in prompt_data(api, first)
    rejected = output(api, first, "rejected.json")
    backend.answer = {"canon.md": "# 고친 정본", "canon.json": CANON}
    second = submit_generate(api, "canon", mode="auto", fix=first["id"])
    assert second["conditions"]["fix"] == {"job": first["id"], "kind": "rejected", "sha256": sha(rejected)}
    second = finish(api, second)
    fix = prompt_data(api, second)["fix"]
    assert fix == {"rejected": json.loads(rejected), "drafts": {
        name: output(api, first, name).decode("utf-8") for name in ("canon.md", "canon.json")}}
    assert second["result"]["written"] == ["canon.md", "canon.json"]
    for name in second["result"]["written"]:
        assert api("GET", f"/packs/haneul/files/{name}").content == output(api, second, name)
        assert detail(api)["files"][name]["from_job"] == second["id"]


def test_fix_items_carries_rejected_items(api, backend):
    prepare_items(api)
    bad = dict(ITEMS[1], response="하늘 형이 등대를 보여 줄게. ㅋㅋ")
    backend.answer = {"items": [ITEMS[0], bad]}
    first = finish(api, submit_generate(api, "items", mode="auto"))
    assert first["result"]["written"] == ["dataset/items.jsonl"]
    rejected = json.loads(output(api, first, "rejected.json"))
    assert len(rejected) == 1 and rejected[0]["id"] == bad["id"]
    assert "금기 표현" in " ".join(rejected[0]["reasons"])
    assert {k: v for k, v in rejected[0]["item"].items() if k != "origin"} == bad
    assert set(first["result"]["rejected"][0]) == {"id", "reasons"}
    old = api("GET", "/packs/haneul/files/dataset/items.jsonl").content
    backend.answer = {"items": [ITEMS[1]]}
    second = submit_generate(api, "items", mode="auto", fix=first["id"])
    assert second["conditions"]["cells"] == [
        {"element": "A1", "format": "시연", "count": 1},
        {"element": "A1+A2", "format": "시연", "count": 1}]
    second = finish(api, second)
    assert prompt_data(api, second)["fix"] == {"rejected": rejected}
    assert second["result"]["rejected"] == []
    saved = api("GET", "/packs/haneul/files/dataset/items.jsonl").content
    assert saved.startswith(old)
    assert rows(saved)[0] == rows(old)[0]
    assert rows(saved)[1]["id"] == ITEMS[1]["id"]


def test_fix_concept_retries_with_reasons(api, backend):
    create(api)
    backend.answer = {"concepts": [{"concept": CONCEPT, "token": "ch_haneul"}]}
    before = source_snapshot(api)
    first = finish(api, submit_generate(api, "concept", mode="auto"))
    assert first["result"]["written"] == []
    assert "토큰 중복" in " ".join(first["result"]["rejected"][0]["reasons"])
    assert source_snapshot(api) == before
    backend.answer = {"concepts": [{"concept": CONCEPT, "token": "ch_next"}]}
    second = finish(api, submit_generate(api, "concept", mode="auto", fix=first["id"]))
    assert prompt_data(api, second)["fix"] == {
        "rejected": json.loads(output(api, first, "rejected.json")),
        "drafts": {"concepts.json": output(api, first, "concepts.json").decode("utf-8")}}
    assert second["result"]["written"] == ["next"]
    assert {p["id"] for p in api("GET", "/packs").json()} == {"haneul", "next"}
    assert detail(api, "next")["files"]["concept.json"]["from_job"] == second["id"]


@pytest.mark.parametrize("mode", ["auto", "semi"])
@pytest.mark.parametrize("target,response,exit_code", [
    ("canon", '설명 {"canon.md": "본문"}', 0),
    ("canon", "[]", 0),
    ("concept", '{"concepts": {}}', 0),
    ("eval", '{"eval": {}}', 0),
    ("items", '{"items": {}}', 0),
    ("items", '{"items": [null]}', 0),
    ("canon", "명령 실패", 7),
])
def test_auto_unreadable_response_is_rejected(api, tmp_path, mode, target, response, exit_code):
    complete_sources(api)
    before = source_snapshot(api)
    api.world.config.gen_cmd = command_script(tmp_path,
        f"import sys; sys.stdout.buffer.write({response.encode('utf-8')!r}); sys.exit({exit_code})")
    job = finish(api, submit_generate(api, target, mode=mode),
                 "succeeded" if mode == "auto" and exit_code == 0 else "failed")
    assert source_snapshot(api) == before
    assert {p["id"] for p in api("GET", "/packs").json()} == {"haneul"}
    drafts = {"concepts.json", "canon.md", "canon.json", "dataset/coverage.json",
              "dataset/items.jsonl", "dataset/eval.jsonl", "dataset/scoring-groups.json"}
    assert not drafts.intersection(o["name"] for o in job["outputs"])
    if mode == "auto" and exit_code == 0:
        assert job["result"]["written"] == []
        assert len(job["result"]["rejected"]) == 1
        rejection = job["result"]["rejected"][0]
        assert rejection["id"] == target and len(rejection["reasons"]) == 1
        assert json.loads(output(api, job, "rejected.json")) == [rejection]
        assert output(api, job, "response.txt").decode("utf-8") == response
        manifest = api("GET", f"/jobs/{job['id']}/manifest").json()
        assert manifest["outputs"] == job["outputs"]
    elif exit_code:
        assert "종료 코드 7" in job["error"]
    else:
        assert job["error"]


def test_fix_carries_response_when_no_drafts(api, backend):
    create(api)
    backend.response = "JSON이 아닌 원래 답\n수정해 주세요"
    first = finish(api, submit_generate(api, "canon", mode="auto"))
    assert first["result"]["written"] == [] and first["result"]["rejected"]
    assert "canon.json" not in {o["name"] for o in first["outputs"]}
    backend.response = None
    backend.answer = {"canon.md": "# 정본", "canon.json": CANON}
    second = finish(api, submit_generate(api, "canon", mode="auto", fix=first["id"]))
    assert prompt_data(api, second)["fix"] == {
        "rejected": json.loads(output(api, first, "rejected.json")),
        "response": output(api, first, "response.txt").decode("utf-8")}
    assert second["result"]["written"] == ["canon.md", "canon.json"]


@pytest.mark.parametrize("case", ["missing", "kind", "failed", "semi", "target", "pack", "empty", "mode", "audit"])
def test_fix_admission(api, backend, case):
    create(api)
    backend.answer = {"canon.md": "# 초안", "canon.json": dict(CANON, token="ch_wrong")}
    first = finish(api, submit_generate(api, "canon", mode="auto"))
    assert first["result"]["rejected"] and first["state"] == "succeeded"
    params = {"target": "canon", "pack": "haneul", "mode": "auto", "fix": first["id"]}
    changes = {}
    if case == "missing":
        params["fix"] = "job_20000101000000_abcdef"
    elif case in ("kind", "audit"):
        changes["kind"] = "session.stop" if case == "kind" else "factory.audit"
    elif case == "failed":
        changes["state"] = "failed"
    elif case in ("semi", "target", "pack"):
        key, value = {"semi": ("mode", "semi"), "target": ("target", "coverage"),
                      "pack": ("pack", "other")}[case]
        changes["params"] = dict(first["params"], **{key: value})
        if case != "pack":
            changes["conditions"] = dict(first["conditions"], **{key: value})
    elif case == "empty":
        changes["result"] = {"written": [], "rejected": []}
    else:
        params["mode"] = "semi"
    if changes:
        api.world.jobs.update(first["id"], **changes)
    before = source_snapshot(api)
    jobs = api.world.jobs.all()
    backend.calls.clear()
    response = api("POST", "/jobs", json={"kind": "factory.generate", "params": params})
    assert response.status_code == 400, response.text
    assert "fix" in response.json()["detail"]
    api.run_all()
    assert backend.calls == []
    assert api.world.jobs.all() == jobs
    assert source_snapshot(api) == before


def test_fix_source_changed_after_admission(api, backend):
    create(api)
    backend.answer = {"canon.md": "# 초안", "canon.json": dict(CANON, token="ch_wrong")}
    first = finish(api, submit_generate(api, "canon", mode="auto"))
    assert first["result"]["rejected"]
    second = submit_generate(api, "canon", mode="auto", fix=first["id"])
    path = api.world.config.outputs_dir / first["id"] / "files" / "rejected.json"
    path.write_bytes(path.read_bytes() + b"\n")
    before = source_snapshot(api)
    backend.calls.clear()
    second = finish(api, second, "failed")
    assert "rejected.json" in second["error"] and "바뀌" in second["error"]
    assert backend.calls == []
    assert source_snapshot(api) == before


def test_empty_cells_matches_admission_plan(api, backend):
    from world_maker.kinds.generate import empty_cells

    prepare_items(api)
    planned = empty_cells(api.world, "haneul")
    assert planned == [
        {"element": "A1", "format": "1인칭 진술", "count": 1},
        {"element": "A1", "format": "시연", "count": 1},
        {"element": "A1+A2", "format": "시연", "count": 1}]
    backend.answer = {"items": ITEMS}
    job = submit_generate(api, "items", mode="auto")
    assert job["conditions"]["cells"] == planned
    finish(api, job)
    assert empty_cells(api.world, "haneul") == []
    write(api, "dataset/coverage.json", b"not-json")
    with pytest.raises(JobError):
        empty_cells(api.world, "haneul")
    write(api, "dataset/coverage.json", payload(COVERAGE))
    write(api, "canon.json", b"not-json")
    with pytest.raises(JobError):
        empty_cells(api.world, "haneul")
    assert len(backend.calls) == 1


def audited_auto_items(api, backend, *, with_skeleton=False):
    """단일 항목 판정은 통과하지만 사실 키워드가 두 항목에만 있는 팩."""
    from test_factory import run_audit

    prepare_items(api)
    items = copy.deepcopy(ITEMS)
    if with_skeleton:
        items[1]["skeleton"] = "sk-01"
        write(api, "dataset/coverage.json", payload(dict(COVERAGE, shared_boundary=1)))
    items[2].update(prompt="하늘은 손님을 어떻게 안내할까?",
                    response="하늘은 손님에게 바닷길을 차분히 안내한다.")
    backend.answer = {"items": items}
    generated = finish(api, submit_generate(api, "items", mode="auto"))
    assert generated["result"]["written"] == ["dataset/items.jsonl"]
    assert generated["result"]["rejected"] == []
    write(api, "dataset/eval.jsonl", b"\n".join(payload(ev) for ev in EVALS))
    write(api, "dataset/scoring-groups.json", payload({"등대": ["등대"]}))
    audit, report = run_audit(api)
    assert not audit["result"]["ok"]
    assert report["errors"] == ["사실 A1 '등대': 2개 항목 < 3"]
    stored = rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)
    return generated, audit, report, stored


def repaired_item(item):
    return dict(item, prompt="하늘이 등대 손님에게 보여 주는 것은?",
                response="하늘은 등대에서 손님에게 멀리 보이는 배를 가리킨다.")


@pytest.mark.parametrize("case", [
    "original", "json_format", "edited", "semi", "manual", "no_origin",
    "failed", "other_pack", "no_draft", "missing_job", "other_kind", "other_target",
])
def test_untouched_auto_follows_content(api, backend, case):
    from world_maker.kinds.generate import untouched_auto

    generated, _, _, stored = audited_auto_items(api, backend)
    item = copy.deepcopy(stored[0])
    assert untouched_auto(api.world, "haneul", item) is True
    if case == "edited":
        item["response"] += "요"
    elif case in ("semi", "manual"):
        item["origin"]["mode"] = case
    elif case == "no_origin":
        del item["origin"]
    elif case == "failed":
        api.world.jobs.update(generated["id"], state="failed")
    elif case == "other_pack":
        api.world.jobs.update(generated["id"], params=dict(generated["params"], pack="other"))
    elif case == "no_draft":
        path = api.world.config.outputs_dir / generated["id"] / "files/dataset/items.jsonl"
        path.unlink()
    elif case == "missing_job":
        item["origin"]["from_job"] = "job_20000101000000_abcdef"
    elif case == "other_kind":
        api.world.jobs.update(generated["id"], kind="factory.audit")
    elif case == "other_target":
        api.world.jobs.update(generated["id"], conditions=dict(generated["conditions"], target="canon"))
    stored[0] = item
    # 파일 편집은 항목 origin을 고치지 않는다. 공백/CRLF 차이는 JSON 값 변화가 아니다.
    raw = b"\r\n".join(json.dumps(it, ensure_ascii=False, separators=(", ", ": ")).encode("utf-8")
                         for it in stored)
    if case != "original":
        write(api, "dataset/items.jsonl", raw)
    before = source_snapshot(api)
    assert untouched_auto(api.world, "haneul", rows(raw)[0]) is (case in ("original", "json_format"))
    assert source_snapshot(api) == before


def test_audit_fix_replaces_auto_items_keeping_counts(api, backend):
    from test_factory import run_audit
    from world_maker.kinds.factory import _voice, cell_counts, pair_counts
    from world_maker.kinds.generate import untouched_auto

    _, _, _, stored = audited_auto_items(api, backend, with_skeleton=True)
    # 쓰기에서 건드리지 않은 줄의 공백/CRLF/끝 줄바꿈 없음까지 보존해야 한다.
    before_lines = [payload(stored[0]) + b"  \r\n", payload(stored[1]) + b"\n", payload(stored[2])]
    before = b"".join(before_lines)
    write(api, "dataset/items.jsonl", before)
    audit, report = run_audit(api)
    assert report["errors"] == ["사실 A1 '등대': 2개 항목 < 3"]
    good = repaired_item(stored[2])
    bad = dict(stored[0], response="저는 등대에서 일해요. ㅋㅋ")
    reordered = dict(stored[1], source_fields=["A2", "A1"], voice="char",
                     prompt="하늘이 아이에게 등대 불빛을 가리킨다.",
                     response="하늘 형이 등대 불빛을 보여 줄게.")
    backend.answer = {"items": [good, bad, reordered]}
    job = submit_generate(api, "items", mode="auto", fix=audit["id"])
    assert job["conditions"]["fix"] == {
        "job": audit["id"], "kind": "audit", "sha256": sha(output(api, audit, "audit.json"))}
    assert job["conditions"]["cells"] == []
    job = finish(api, job)
    assert prompt_data(api, job)["fix"] == {"audit_errors": report["errors"]}
    assert rows(prompt_data(api, job)["inputs"]["dataset/items.jsonl"].encode("utf-8")) == stored
    assert job["result"]["written"] == ["dataset/items.jsonl"]
    assert len(job["result"]["rejected"]) == 1
    assert job["result"]["rejected"][0]["id"] == "i1"
    assert "금기 표현" in " ".join(job["result"]["rejected"][0]["reasons"])
    saved_raw = api("GET", "/packs/haneul/files/dataset/items.jsonl").content
    saved = rows(saved_raw)
    assert saved_raw.startswith(before_lines[0])
    assert [it["id"] for it in saved] == [it["id"] for it in stored]
    assert saved[0] == stored[0]
    assert saved[1] == dict(reordered, origin={"mode": "auto", "from_job": job["id"], "edited": False})
    assert saved[2] == dict(good, origin={"mode": "auto", "from_job": job["id"], "edited": False})
    assert len(saved) == len(stored)
    assert Counter(it["format"] for it in saved) == Counter(it["format"] for it in stored)
    assert cell_counts(saved) == cell_counts(stored)
    assert pair_counts(saved, COVERAGE["pairs"]) == pair_counts(stored, COVERAGE["pairs"])
    assert Counter((it["format"], _voice(it)) for it in saved) == Counter(
        (it["format"], _voice(it)) for it in stored)
    assert sum("skeleton" in it for it in saved) == sum("skeleton" in it for it in stored)
    draft = rows(output(api, job, "dataset/items.jsonl"))
    assert draft == [dict(bad, origin={"mode": "auto", "from_job": job["id"], "edited": False}),
                     saved[1], saved[2]]
    assert untouched_auto(api.world, "haneul", saved[1]) is True
    assert untouched_auto(api.world, "haneul", saved[2]) is True


@pytest.mark.parametrize("case", [
    "unknown", "no_origin", "semi", "manual", "edited", "format", "voice", "source_fields",
    "skeleton", "banned", "duplicate_id", "duplicate_prompt", "duplicate_response",
    "duplicate_replacements_prompt", "duplicate_replacements_response", "duplicate_restored",
])
def test_audit_fix_rejects_shape_changes_and_human_items(api, backend, case):
    from test_factory import run_audit
    from world_maker.kinds.generate import untouched_auto

    _, audit, _, stored = audited_auto_items(api, backend)
    index = 0 if case in ("no_origin", "semi", "manual", "edited") else 2
    if case in ("no_origin", "semi", "manual", "edited"):
        if case == "no_origin":
            del stored[index]["origin"]
        elif case == "edited":
            stored[index]["response"] += "요"
        else:
            stored[index]["origin"]["mode"] = case
        write(api, "dataset/items.jsonl", b"\n".join(payload(it) for it in stored))
        assert untouched_auto(api.world, "haneul", stored[index]) is False
        audit, _ = run_audit(api)
    replacement = dict(stored[index], prompt="하늘에게 새로 물어볼 것은?",
                       response="저는 등대 불빛으로 배를 안내해요.")
    if case == "unknown":
        replacement["id"] = "no-such-item"
    elif case == "format":
        replacement["format"] = "서술 문서"
    elif case == "voice":
        replacement["voice"] = "char"
    elif case == "source_fields":
        replacement["source_fields"] = ["A1", "A2"]
    elif case == "skeleton":
        replacement["skeleton"] = "sk-01"
    elif case == "banned":
        # 금기는 narr가 아닌 char 항목에서만 검사한다.
        replacement = dict(stored[0], response="저는 등대에서 일해요. ㅋㅋ")
    elif case == "duplicate_prompt":
        replacement["prompt"] = " \t" + stored[0]["prompt"] + "  "
    elif case == "duplicate_response":
        replacement["response"] = " \t" + stored[0]["response"] + "  "
    response = [replacement]
    if case == "duplicate_id":
        response.append(dict(replacement, prompt="하늘에게 다시 물어볼 것은?",
                             response="하늘은 등대에 올라 바다를 바라본다."))
    elif case.startswith("duplicate_replacements_"):
        key = case.removeprefix("duplicate_replacements_")
        shared = "하늘의 등대 불빛은 어떤 모습일까?" if key == "prompt" else "하늘 형이 등대 불빛을 보여 줄게."
        replacement[key] = shared
        response.append(dict(stored[1], **{key: shared}))
    elif case == "duplicate_restored":
        # 둘째 교체가 먼저 탈락하면 그 원래 prompt가 첫 교체와 다시 충돌한다.
        replacement["prompt"] = stored[1]["prompt"]
        response.append(dict(stored[1], prompt=stored[0]["prompt"]))
    backend.answer = {"items": response}
    before = source_snapshot(api)
    job = finish(api, submit_generate(api, "items", mode="auto", fix=audit["id"]))
    assert job["result"]["written"] == []
    rejected = job["result"]["rejected"]
    assert len(rejected) == len(response)
    assert [r["id"] for r in rejected] == [it["id"] for it in response]
    assert all(r["reasons"] for r in rejected)
    if case == "banned":
        assert "금기 표현" in " ".join(rejected[0]["reasons"])
    if case.startswith("duplicate_"):
        assert all("중복" in " ".join(r["reasons"]) for r in rejected)
    assert source_snapshot(api) == before


@pytest.mark.parametrize("case", [
    "ok", "old_version", "other_pack", "target", "cells", "no_auto", "semi",
    "invalid_json", "invalid_utf8", "non_object_array", "non_object_null", "non_object_scalar",
    "missing_id", "non_string_id",
])
def test_audit_fix_admission(api, backend, case):
    from test_factory import run_audit
    from world_maker.kinds.generate import untouched_auto

    _, audit, _, stored = audited_auto_items(api, backend)
    params = {"target": "items", "pack": "haneul", "mode": "auto", "fix": audit["id"]}
    if case == "ok":
        stored[2] = repaired_item(stored[2])
        write(api, "dataset/items.jsonl", b"\n".join(payload(it) for it in stored))
        audit, report = run_audit(api)
        assert report["ok"]
        params["fix"] = audit["id"]
    elif case == "old_version":
        write(api, "canon.md", b"# changed canon")
        assert detail(api)["version"] != audit["result"]["pack_version"]
    elif case == "other_pack":
        create(api, token="ch_other")
        audit = finish(api, api.world.submit("factory.audit", {"pack": "other"}, "agent"))
        params["fix"] = audit["id"]
    elif case == "target":
        params["target"] = "canon"
    elif case == "cells":
        params["cells"] = []
    elif case == "no_auto":
        for item in stored:
            item["response"] += "요"
        write(api, "dataset/items.jsonl", b"\n".join(payload(it) for it in stored))
        audit, _ = run_audit(api)
        params["fix"] = audit["id"]
    elif case in ("invalid_json", "invalid_utf8", "non_object_array", "non_object_null",
                  "non_object_scalar", "missing_id", "non_string_id"):
        bad_line = {
            "invalid_json": b"{not-json}", "invalid_utf8": b"\xff",
            "non_object_array": b"[1]", "non_object_null": b"null", "non_object_scalar": b"42",
            "missing_id": payload({"prompt": "manual item"}),
            "non_string_id": payload({"id": ["manual"]}),
        }[case]
        raw = api("GET", "/packs/haneul/files/dataset/items.jsonl").content
        write(api, "dataset/items.jsonl", raw + bad_line + b"\n", mode="manual")
        audit, report = run_audit(api)
        assert audit["result"]["pack_version"] == detail(api)["version"]
        assert audit["result"]["ok"] is False and report["errors"]
        assert all(untouched_auto(api.world, "haneul", item) for item in stored)
        params["fix"] = audit["id"]
    else:
        params["mode"] = "semi"
    before = source_snapshot(api)
    before_jobs = api.world.jobs.all()
    backend.calls.clear()
    response = api("POST", "/jobs", json={"kind": "factory.generate", "params": params})
    assert response.status_code == 400, response.text
    reason = response.json()["detail"]
    assert "fix" in reason
    if case in ("invalid_json", "invalid_utf8", "non_object_array", "non_object_null",
                "non_object_scalar", "missing_id", "non_string_id"):
        assert "dataset/items.jsonl" in reason
        assert "4" in reason and "행" in reason
    api.run_all()
    assert backend.calls == []
    assert api.world.jobs.all() == before_jobs
    assert source_snapshot(api) == before


@pytest.mark.parametrize("draft_change", ["removed", "changed"])
def test_audit_fix_reads_each_draft_once(api, backend, monkeypatch, draft_change):
    from test_factory import run_audit
    from world_maker.kinds.generate import untouched_auto

    generated, _, _, stored = audited_auto_items(api, backend)
    # 앞 항목들은 origin auto를 유지한 사람 수정이다. 접수의 any가 마지막까지 대조한다.
    for item in stored[:2]:
        item["response"] += "요"
    write(api, "dataset/items.jsonl", b"\n".join(payload(it) for it in stored))
    audit, report = run_audit(api)
    assert not report["ok"] and audit["result"]["pack_version"] == detail(api)["version"]
    assert [untouched_auto(api.world, "haneul", it) for it in stored] == [False, False, True]

    draft_reads = []
    read_draft = api.world.packs._draft

    def counted_draft(job, name):
        if name == "dataset/items.jsonl":
            draft_reads.append(job["id"])
        return read_draft(job, name)

    monkeypatch.setattr(api.world.packs, "_draft", counted_draft)
    backend.answer = {"items": [stored[0], stored[1], repaired_item(stored[2])]}
    job = submit_generate(api, "items", mode="auto", fix=audit["id"])
    assert draft_reads == [generated["id"]]
    draft_reads.clear()
    job = finish(api, job)
    assert draft_reads == [generated["id"]]
    assert job["result"]["written"] == ["dataset/items.jsonl"]
    assert [r["id"] for r in job["result"]["rejected"]] == ["i1", "i2"]
    saved = rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)
    assert saved[:2] == stored[:2]
    assert untouched_auto(api.world, "haneul", saved[2]) is True

    # 캐시는 호출 안에서만 산다. 뒤 호출은 바뀌거나 사라진 근거를 다시 확인한다.
    path = api.world.config.outputs_dir / job["id"] / "files/dataset/items.jsonl"
    if draft_change == "removed":
        path.unlink()
    else:
        path.write_bytes(b"{}\n")
    assert untouched_auto(api.world, "haneul", saved[2]) is False


@pytest.mark.parametrize("case", ["normal", "source_changed", "human_edit"])
def test_audit_fix_then_audit_ok(api, backend, case):
    from test_factory import run_audit
    from world_maker.kinds.generate import untouched_auto

    _, audit, _, stored = audited_auto_items(api, backend)
    backend.answer = {"items": [repaired_item(stored[2])]}
    job = submit_generate(api, "items", mode="auto", fix=audit["id"])
    if case == "source_changed":
        path = api.world.config.outputs_dir / audit["id"] / "files/audit.json"
        path.write_bytes(path.read_bytes() + b"\n")
        before = source_snapshot(api)
        backend.calls.clear()
        job = finish(api, job, "failed")
        assert "audit.json" in job["error"] and "바뀌" in job["error"]
        assert backend.calls == []
        assert source_snapshot(api) == before
        return
    if case == "human_edit":
        snapshots = []

        def edit(ctx):
            stored[2]["response"] += " 새로 고친 문장."
            write(api, "dataset/items.jsonl", b"\n".join(payload(it) for it in stored))
            snapshots.append(source_snapshot(api))

        backend.callback = edit
        job = finish(api, job, "failed")
        assert "바뀌" in job["error"]
        assert source_snapshot(api) == snapshots[0]
        return
    job = finish(api, job)
    assert job["result"]["written"] == ["dataset/items.jsonl"] and job["result"]["rejected"] == []
    audit, report = run_audit(api)
    assert report["errors"] == [] and audit["result"]["ok"] is True
    assert detail(api)["stages"]["S5"] == "확정"
    saved = rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)
    assert untouched_auto(api.world, "haneul", saved[2]) is True



def test_world_semi_drafts_only(api, backend):
    backend.answer = {"world": {"name": "항구", "genre": "판타지", "lore": "넓힌 세계관"}}
    job = finish(api, submit_generate(api, "world", slots={"genre": "판타지", "lore": "메모"}))
    assert job["result"] == {"drafts": ["world.json"]}
    assert json.loads(output(api, job, "world.json")) == backend.answer["world"]
    assert prompt_data(api, job)["slots"] == {"genre": "판타지", "lore": "메모"}
    assert api.world.packs.worlds() == []


def test_world_auto_creates_then_updates_keeping_name_and_cast(api, backend):
    create(api)
    backend.answer = {"world": {"name": "항구", "genre": "판타지", "lore": "첫 세계관"}}
    job = finish(api, submit_generate(api, "world", mode="auto"))
    (wid,) = job["result"]["written"]
    assert api.world.packs.worlds() == [dict(PORT, id=wid, lore="첫 세계관")]
    api.world.packs.set_home(wid, "haneul")
    backend.answer = {"world": {"name": "LLM이 바꾼 이름", "genre": "괴담", "lore": "고친 세계관"}}
    job = finish(api, submit_generate(api, "world", mode="auto", world=wid, slots={"lore": "씨앗", "genre": ""}))
    assert job["result"]["written"] == [wid] and job["conditions"]["world"] == wid
    assert prompt_data(api, job)["slots"] == {"genre": "판타지", "world": "항구", "lore": "씨앗"}
    assert api.world.packs.worlds() == [
        dict(PORT, id=wid, genre="괴담", lore="고친 세계관", cast={"haneul": "home"})]
    backend.answer = {"world": {"name": "항구", "genre": "판타지"}}
    job = finish(api, submit_generate(api, "world", mode="auto"))
    assert job["result"]["written"] == [] and "lore" in job["result"]["rejected"][0]["reasons"][0]
    assert len(api.world.packs.worlds()) == 1


@pytest.mark.parametrize("params", [
    {"target": "world", "pack": "haneul"}, {"target": "world", "fix": "job_x"},
    {"target": "world", "world": "missing"}, {"target": "canon", "pack": "haneul", "world": "w_port"},
])
def test_world_params_rejected(api, backend, params):
    create(api)
    write(api, "_worlds.json", payload({"worlds": [PORT]}), registry=True)
    assert api("POST", "/jobs", json={"kind": "factory.generate", "params": params}).status_code == 400


@pytest.mark.parametrize("mode", ["auto", "semi"])
def test_concept_in_world_joins_as_home(api, backend, mode):
    write(api, "_worlds.json", payload({"worlds": [PORT]}), registry=True)
    backend.answer = {"concepts": [{"concept": CONCEPT, "token": "ch_haneul"}]}
    job = finish(api, submit_generate(api, "concept", mode=mode, world="w_port"))
    slots = {"genre": "판타지", "world": "항구", "lore": "비가 그치지 않는다."}
    assert job["conditions"]["slots"] == slots
    if mode == "semi":
        assert api.world.packs.find_world("w_port")["cast"] == {}
        candidate = json.loads(output(api, job, "concepts.json"))[0]["concept"]
        create(api, concept=candidate, mode="semi", from_job=job["id"])
    assert api.world.packs.find_world("w_port")["cast"] == {"haneul": "home"}
    assert json.loads(api("GET", "/packs/haneul/files/concept.json").content)["slots"] == slots


def form_preset(api, name="기본", workflow="krea-txt2img", values=None, role="agent"):
    response = api("POST", "/form-presets", role=role, json={
        "name": name, "workflow": workflow,
        "values": {"steps": 16, "sampler": "euler", "lokr": None} if values is None else values,
    })
    assert response.status_code == 201, response.text
    return response.json()


def form_presets_path(api):
    return api.world.config.home / "form-presets.json"


def test_form_presets_create_sorted_and_restart(api, colab):
    from datetime import datetime

    from conftest import Api, make_world

    path = form_presets_path(api)
    assert not path.exists()
    assert api("GET", "/form-presets").json() == []
    last = form_preset(api, name="  Z preset \t", values={"steps": "18", "cfg": "1.5"}, role="user")
    first = form_preset(api, name="A preset")
    assert last["name"] == "Z preset"
    assert last["workflow"] == "krea-txt2img"
    assert last["values"] == {"steps": 18, "cfg": 1.5}
    assert last["revision"] == first["revision"] == 1
    assert last["id"] != first["id"]
    assert last["updated_by"] == "user" and first["updated_by"] == "agent"
    assert datetime.fromisoformat(last["updated_at"])
    expected = [first, last]
    assert api("GET", "/form-presets").json() == expected
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert set(stored) == {"presets"}
    assert sorted(stored["presets"], key=lambda p: p["name"]) == expected
    restarted = Api(make_world(api.world.config, colab))
    assert restarted("GET", "/form-presets").json() == expected


def test_form_presets_revision_and_missing_id(api):
    original = form_preset(api)
    path = form_presets_path(api)
    target = f"/form-presets/{original['id']}"
    before = path.read_bytes()
    stale = api("PUT", target, json={"name": "다른 이름", "base_revision": 9})
    assert stale.status_code == 409, stale.text
    assert path.read_bytes() == before
    assert api("DELETE", target + "?base_revision=9").status_code == 409
    assert path.read_bytes() == before
    changed = api("PUT", target, role="user", json={"values": {"steps": "22"}, "base_revision": 1})
    assert changed.status_code == 200, changed.text
    changed = changed.json()
    assert changed["revision"] == 2 and changed["values"] == {"steps": 22}
    assert changed["name"] == original["name"] and changed["workflow"] == original["workflow"]
    assert changed["updated_by"] == "user"
    assert changed["id"] == original["id"]
    renamed = api("PUT", target, json={"name": "  새 이름  ", "base_revision": 2})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["revision"] == 3 and renamed.json()["name"] == "새 이름"
    assert renamed.json()["values"] == changed["values"]
    before = path.read_bytes()
    assert api("PUT", target, json={"name": "덮어쓰기", "base_revision": 2}).status_code == 409
    assert api("DELETE", target + "?base_revision=2").status_code == 409
    assert path.read_bytes() == before
    deleted = api("DELETE", target + "?base_revision=3")
    assert deleted.status_code == 204, deleted.text
    assert api("GET", "/form-presets").json() == []
    assert json.loads(path.read_text(encoding="utf-8")) == {"presets": []}
    for missing in (target, "/form-presets/missing"):
        assert api("PUT", missing, json={"name": "없음", "base_revision": 1}).status_code == 404
        assert api("DELETE", missing + "?base_revision=1").status_code == 404


def test_form_presets_name_conflict_is_workflow_local(api):
    first = form_preset(api, name="공통")
    second = form_preset(api, name="다름")
    other = form_preset(api, name="  공통 ", workflow="smoke-txt2img", values={"steps": 20})
    assert other["name"] == first["name"]
    path = form_presets_path(api)
    before = path.read_bytes()
    response = api("POST", "/form-presets", json={"name": " \t공통 ", "workflow": "krea-txt2img", "values": {}})
    assert response.status_code == 409, response.text
    response = api("PUT", f"/form-presets/{second['id']}", json={"name": "공통  ", "base_revision": 1})
    assert response.status_code == 409, response.text
    assert path.read_bytes() == before
    # 자기 이름을 유지하는 값 수정은 이름 충돌이 아니다.
    assert api("PUT", f"/form-presets/{first['id']}", json={"values": {"steps": 20}, "base_revision": 1}).status_code == 200


@pytest.mark.parametrize("change", [
    {"workflow": "missing"}, {"workflow": ["krea-txt2img"]},
    {"values": {"unknown": 1}}, {"workflow": "h3-image-edit", "values": {"image": "input:any"}},
    {"values": {"prompt": "저장하지 않을 문장"}},
    {"values": {"steps": "not-a-number"}}, {"values": {"steps": 0}},
    {"values": {"steps": True}}, {"values": {"cfg": "nan"}},
    {"values": {"sampler": "not-a-choice"}}, {"values": {"lokr": 42}},
    {"name": " \t "}, {"name": "가" * 81}, {"name": None},
    {"values": None}, {"values": []},
])
def test_form_presets_invalid_create_does_not_save(api, change):
    form_preset(api)
    path = form_presets_path(api)
    before = path.read_bytes()
    sub = api.world.events.subscribe()
    try:
        body = {"name": "새 프리셋", "workflow": "krea-txt2img", "values": {"steps": 16}, **change}
        response = api("POST", "/form-presets", json=body)
        assert response.status_code == 400, response.text
        assert response.json()["detail"]
        assert path.read_bytes() == before
        with pytest.raises(Empty):
            sub.get(timeout=0.001)
    finally:
        sub.close()


@pytest.mark.parametrize("change", [
    {"values": {"prompt": "no"}}, {"values": {"unknown": 1}},
    {"values": {"steps": None}}, {"values": {"steps": ""}},
    {"values": {"lokr": 42}}, {"values": {"sampler": "missing"}},
    {"values": None}, {"values": []}, {"name": " "}, {"name": "가" * 81},
])
def test_form_presets_invalid_update_keeps_file(api, change):
    preset = form_preset(api)
    path = form_presets_path(api)
    before = path.read_bytes()
    response = api("PUT", f"/form-presets/{preset['id']}", json={**change, "base_revision": 1})
    assert response.status_code == 400, response.text
    assert response.json()["detail"]
    assert path.read_bytes() == before
    assert api("GET", "/form-presets").json() == [preset]


@pytest.mark.parametrize("empty", [None, ""])
def test_form_presets_optional_values_match_generation(api, empty):
    preset = form_preset(api, values={"lokr": empty, "lokr_strength": "1.25"})
    assert preset["values"] == {"lokr": None, "lokr_strength": 1.25}
    response = api("PUT", f"/form-presets/{preset['id']}", json={"values": {"lokr": empty}, "base_revision": 1})
    assert response.status_code == 200, response.text
    assert response.json()["values"] == {"lokr": None}


@pytest.mark.parametrize("body", [None, [], "text", 42, {}, {"name": "이름"}])
def test_form_presets_bad_request_shape(api, body):
    path = form_presets_path(api)
    response = api("POST", "/form-presets", content=json.dumps(body), headers={"Content-Type": "application/json"})
    assert response.status_code == 400, response.text
    assert response.json()["detail"]
    assert not path.exists()


@pytest.mark.parametrize("base", [None, True, "1", 0, -1, 1.5])
def test_form_presets_invalid_revision(api, base):
    preset = form_preset(api)
    path = form_presets_path(api)
    before = path.read_bytes()
    response = api("PUT", f"/form-presets/{preset['id']}", json={"name": "수정", "base_revision": base})
    assert response.status_code == 400, response.text
    assert path.read_bytes() == before


def test_form_presets_permissions_and_events(api):
    sub = api.world.events.subscribe()
    try:
        preset = form_preset(api)
        target = f"/form-presets/{preset['id']}"
        event = sub.get(timeout=1)
        assert event["type"] == "preset" and event["id"] == preset["id"]
        before = form_presets_path(api).read_bytes()
        for method, url, kwargs in (
            ("GET", "/form-presets", {}),
            ("POST", "/form-presets", {"json": {"name": "금지", "workflow": "krea-txt2img", "values": {}}}),
            ("PUT", target, {"json": {"name": "금지", "base_revision": 1}}),
            ("DELETE", target + "?base_revision=1", {}),
        ):
            response = api(method, url, role="runtime", **kwargs)
            assert response.status_code == 403, response.text
        assert form_presets_path(api).read_bytes() == before
        with pytest.raises(Empty):
            sub.get(timeout=0.001)
        response = api("PUT", target, json={"name": "고침", "base_revision": 1})
        assert response.status_code == 200, response.text
        event = sub.get(timeout=1)
        assert event["type"] == "preset" and event["id"] == preset["id"]
        assert api("DELETE", target + "?base_revision=2", role="user").status_code == 204
        event = sub.get(timeout=1)
        assert event["type"] == "preset" and event["id"] == preset["id"]
        with pytest.raises(Empty):
            sub.get(timeout=0.001)
    finally:
        sub.close()


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_form_presets_atomic_failure_keeps_list(api, monkeypatch, method):
    import world_maker.presets as presets

    original = form_preset(api)
    path = form_presets_path(api)
    before = path.read_bytes()
    sub = api.world.events.subscribe()

    def fail_write(*args, **kwargs):
        raise OSError("injected storage failure")

    monkeypatch.setattr(presets, "atomic_write", fail_write)
    try:
        target = f"/form-presets/{original['id']}"
        if method == "POST":
            response = api(method, "/form-presets", json={"name": "새 이름", "workflow": "krea-txt2img", "values": {}})
        elif method == "PUT":
            response = api(method, target, json={"name": "수정", "base_revision": 1})
        else:
            response = api(method, target + "?base_revision=1")
        assert response.status_code == 503, response.text
        assert response.json()["detail"]
        assert path.read_bytes() == before
        assert api("GET", "/form-presets").json() == [original]
        with pytest.raises(Empty):
            sub.get(timeout=0.001)
    finally:
        sub.close()


def test_form_presets_changed_templates_do_not_remove_saved(api, monkeypatch):
    saved = form_preset(api)
    monkeypatch.setattr(api.world, "templates", lambda: {})
    assert api("GET", "/form-presets").json() == [saved]


@pytest.mark.parametrize("raw", [
    b"{not-json}", b"\xff", b"null", b"[]", b"42", b"{}", b'{"presets": null}',
    b'{"presets": [null]}', b'{"presets": ["text"]}', b'{"presets": [{}]}',
    b'{"presets": [{"id": []}]}',
])
def test_form_presets_unreadable_store_does_not_block_start(config, colab, raw):
    from conftest import Api, make_world

    path = config.home / "form-presets.json"
    path.write_bytes(raw)
    restarted = Api(make_world(config, colab))
    for method, url, kwargs in (
        ("GET", "/form-presets", {}),
        ("POST", "/form-presets", {"json": {"name": "이름", "workflow": "krea-txt2img", "values": {}}}),
        ("PUT", "/form-presets/missing", {"json": {"name": "수정", "base_revision": 1}}),
        ("DELETE", "/form-presets/missing?base_revision=1", {}),
    ):
        response = restarted(method, url, **kwargs)
        assert response.status_code == 503, response.text
        assert response.json()["detail"]
        assert path.read_bytes() == raw
