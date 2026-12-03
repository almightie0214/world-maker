from __future__ import annotations

import asyncio
import hashlib
import json
import threading

import httpx
import pytest

from conftest import Api, make_world
from test_factory import run_audit
from test_packs import complete_sources, detail, payload, write
from world_maker.kiln import package, profile, remote, scoring
from world_maker.worker import JobContext
from world_maker.kinds import kiln
from world_maker.remote import SidecarClient

MODEL = "Qwen/Qwen3-8B"


class KilnSidecar:
    """사이드카 API만 대체한다. 작업별 파일과 실행 결과를 구분한다."""
    def __init__(self):
        self.lock = threading.RLock()
        self.calls, self.files = [], {}
        self.fail_name_test = self.tamper = self.corrupt_adapter = False
        self.status_reads = self.exec_count = self.download_failures = 0
        self.empty_state = self.running = self.no_result = False
        self.errors = []
        self.job_id = None
        self.done = None

    def close(self):
        pass

    def gpu(self, for_):
        with self.lock:
            self.calls.append(("gpu", for_))
        return {"for": for_}

    def upload_kiln(self, path, job_id, name, sha256, *, check):
        with self.lock:
            raw = path.read_bytes()
            assert hashlib.sha256(raw).hexdigest() == sha256
            self.calls.append(("upload", job_id, name))
            self.files[(job_id, name)] = raw
            return hashlib.sha256(raw).hexdigest()

    def result(self, job):
        items = []
        for source in job["eval"]:
            item = dict(source)
            for side, answer in (("base", "등대"),
                                 ("adpt", "모르겠어요" if self.fail_name_test else "등대")):
                item.update({side + "_ans": answer,
                             side + "_v1": scoring.fact_score_v1(answer, source["checklist"]),
                             side + "_v2": scoring.fact_score_v2(answer, source["checklist"], job["groups"]),
                             side + "_cjk": scoring.has_cjk(answer)})
            items.append(item)
        if self.tamper:
            items[0]["adpt_v2"] = 0.125
        result = {"kiln_run": {"dataset_version": job["dataset_version"], "model_id": job["model"],
                             "method": job.get("method", "sft"),
                             "gpu": "NVIDIA A100-SXM4-40GB", **job["train"],
                             "resume_sha256": job.get("resume", {}).get("sha256"),
                             "scoring_groups_sha256": scoring.groups_sha256(job["groups"]),
                             "train_seconds": 12.5, "loss_first": 1.2, "loss_last": 0.1,
                             "versions": {"backend": "fake"}}, "items": items}
        if job.get("forgetting"):
            result["kiln_run"]["forgetting_sha256"] = job["forgetting_sha256"]
            result["forgetting"] = [
                {**probe, "base_ans": "unanswered", "adpt_ans": "unanswered",
                 "base_score": scoring.grade_probe("unanswered", probe["check"]),
                 "adpt_score": scoring.grade_probe("unanswered", probe["check"])}
                for probe in job["forgetting"]]
        return result

    def publish(self, job):
        files = {"results.json": payload(self.result(job)), "adapter.tar": b"fake adapter\x00\xff"}
        done = {"files": {name: {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
                          for name, raw in files.items()}}
        self.files.update({(self.job_id, name): raw for name, raw in files.items()})
        if self.corrupt_adapter:
            self.files[(self.job_id, "adapter.tar")] = b"Fake adapter\x00\xff"
        return done

    def kiln_start(self, job_id):
        with self.lock:
            self.calls.append(("start", job_id))
            self.exec_count += 1
            self.job_id = job_id
            self.done = self.publish(json.loads(self.files[(job_id, "job.json")]))

    def kiln_stop(self, job_id):
        with self.lock:
            self.calls.append(("stop", job_id))
            self.running = False

    def status(self):
        with self.lock:
            self.calls.append(("status", self.job_id))
            if self.empty_state:
                raise RuntimeError("offline")
            if self.status_reads:
                self.status_reads -= 1
                return {"kiln": {"job_id": self.job_id, "running": True}}
            result = {"error": self.errors.pop(0)} if self.errors else {"done": self.done}
            return {"kiln": {"job_id": self.job_id, "running": self.running, "exit_code": 17,
                             "result": None if self.no_result else result}}

    def download_kiln(self, job_id, name, *, check, destination=None):
        with self.lock:
            self.calls.append(("download", job_id, name))
            if self.download_failures:
                self.download_failures -= 1
                raise RuntimeError("download failed")
            data = self.files[(job_id, name)]
            if destination is not None:
                destination.write_bytes(data)
                return b""
            return data


def install_sidecar(api, monkeypatch):
    cli = KilnSidecar()
    api.add_session()
    monkeypatch.setattr(api.world, "sidecar", lambda session, **kw: cli)
    api.world.kiln_poll = 0
    def forbidden(*args):
        pytest.fail("학습은 colab CLI를 호출하지 않습니다")
    monkeypatch.setattr(api.world, "colab_run", forbidden)
    monkeypatch.setattr(api.world, "colab_spawn", forbidden)
    monkeypatch.setattr(api.world.billing, "usage", lambda: {
        "ok": True, "balance": 100.0, "rate_per_hr": 1.5, "active_assignments": 1})
    return cli


@pytest.fixture
def baked(api, monkeypatch):
    complete_sources(api)
    audit, report = run_audit(api)
    assert audit["result"]["ok"] is True and report["errors"] == []
    before = detail(api)
    assert before["stages"]["S5"] == "확정"
    return install_sidecar(api, monkeypatch), before


def submit_bake(api, **params):
    response = api("POST", "/jobs", role="agent", json={
        "kind": "kiln.bake", "params": {"pack": "haneul", **params}})
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["state"] == "queued" and job["gate"] is None
    return job


def execute(api, job):
    assert api.workers["gen"].run_once()
    return api.world.jobs.get(job["id"])


def run_dir(api, job):
    return api.world.config.packs_dir / "haneul" / "runs" / job["id"]


@pytest.mark.parametrize("mounted", [False, None, "true", 1])
def test_drive_bake_fails_before_gpu_handoff(api, baked, monkeypatch, mounted):
    cli, _ = baked
    monkeypatch.setattr(kiln.artifacts, "resolve", lambda *a: {"transport": "drive", "drive_prefix": "kiln"})
    original = cli.status
    monkeypatch.setattr(cli, "status", lambda: {**original(), **({"drive_mounted": mounted} if mounted is not None else {})})
    final = execute(api, submit_bake(api, transport="drive"))
    assert final["state"] == "failed"
    assert "drive.mount('/content/drive')" in final["error"]
    assert not any(call[0] in ("gpu", "start", "upload", "stop") for call in cli.calls)


def failed_round(api, cli):
    cli.fail_name_test = True
    job = execute(api, submit_bake(api))
    assert job["state"] == "succeeded", job["error"]
    assert job["result"]["verified"] is True and job["result"]["pass"] is False
    cli.fail_name_test = False
    cli.calls.clear()
    return job


@pytest.mark.parametrize("reason", ["missing", "not_last", "passed", "unverified", "version", "model", "empty"])
def test_resume_admission(api, baked, reason):
    cli, _ = baked
    if reason in ("passed", "unverified"):
        cli.tamper = reason == "unverified"
        first = execute(api, submit_bake(api))
        assert first["state"] == "succeeded", first["error"]
        assert first["result"]["verified"] is (reason == "passed")
        assert first["result"]["pass"] is (True if reason == "passed" else None)
    else:
        first = failed_round(api, cli)
    params = {"pack": "haneul", "resume": first["id"]}
    if reason == "missing":
        params["resume"] = "job_20000101000000_000000"
    elif reason == "empty":
        params["resume"] = ""
    elif reason == "not_last":
        failed_round(api, cli)
        assert detail(api)["last_run"]["run"] != first["id"]
    elif reason == "version":
        data, _ = api.world.packs.read("haneul", "dataset/scoring-groups.json")
        write(api, "dataset/scoring-groups.json", data + b"\n")
        audit, report = run_audit(api)
        assert audit["result"]["ok"] is True and report["errors"] == []
        assert detail(api)["stages"]["S5"] == "확정"
        assert detail(api)["version"] != first["conditions"]["pack_version"]
    elif reason == "model":
        params["model"] = next(m for m in profile.load()["models"] if m != MODEL)
    cli.calls.clear()
    jobs_before = api.world.jobs.all()
    response = api("POST", "/jobs", json={"kind": "kiln.bake", "params": params})
    assert response.status_code == 400, response.text
    assert "마지막 불합격 런" in response.text
    assert cli.calls == [] and api.world.jobs.all() == jobs_before

@pytest.mark.parametrize("change", ["hash", "size", "missing"])
def test_resume_adapter_changed_on_disk(api, baked, change):
    cli, _ = baked
    first = failed_round(api, cli)
    pending = submit_bake(api, resume=first["id"])
    adapter = api.world.packs.run_adapter("haneul", first["id"])
    if change == "missing":
        adapter.unlink()
    else:
        data = adapter.read_bytes()
        adapter.write_bytes(b"F" + data[1:] if change == "hash" else data + b"extra")
    job = execute(api, pending)
    assert job["state"] == "failed" and "어댑터" in job["error"]
    expected_error = "읽기 실패" if change == "missing" else "불일치"
    assert expected_error in job["error"]
    assert cli.calls == [] and len(detail(api)["runs"]) == 1

@pytest.mark.parametrize("reason", ["s5", "model", "gpu", "queued", "running", "groups"])
def test_admission(api, baked, reason):
    cli, _ = baked
    params = {"pack": "haneul"}
    if reason == "s5":
        write(api, "canon.md", b"changed")
    elif reason in ("model", "gpu"):
        params[reason] = "unknown-value"
    elif reason in ("queued", "running"):
        pending = submit_bake(api)
        api.world.jobs.update(pending["id"], state=reason)
    else:
        write(api, "dataset/scoring-groups.json", payload({}))
        audit, report = run_audit(api)
        assert audit["result"]["ok"] and report["warnings"]
        assert detail(api)["stages"]["S5"] == "확정"
    response = api("POST", "/jobs", json={"kind": "kiln.bake", "params": params})
    assert response.status_code == 400, response.text
    if reason == "groups":
        assert "r0" in response.text and "등대" in response.text
    assert cli.calls == []

def test_name_test_fail_is_job_success(api, baked):
    cli, _ = baked
    cli.fail_name_test = True
    job = execute(api, submit_bake(api))
    assert job["state"] == "succeeded", job["error"]
    assert job["result"]["pass"] is False and job["result"]["verified"] is True
    assert detail(api)["last_run"]["pass"] is False

def test_integrity_problem_keeps_run_without_verdict(api, baked):
    cli, _ = baked
    cli.tamper = True
    job = execute(api, submit_bake(api))
    assert job["state"] == "succeeded", job["error"]
    assert job["result"]["verified"] is False and job["result"]["pass"] is None
    assert detail(api)["last_run"]["pass"] is None
    assert "무결성: 실패" in (run_dir(api, job) / "report.md").read_text("utf-8")

def test_pack_changed_after_admission(api, baked):
    cli, _ = baked
    pending = submit_bake(api)
    write(api, "canon.md", b"changed after admission")
    job = execute(api, pending)
    assert job["state"] == "failed" and cli.calls == []
    assert not (run_dir(api, job) / "meta.json").exists()


def test_bake_end_to_end(api, baked):
    cli, before = baked
    pack_bytes = (api.world.packs.path("haneul") / "pack.json").read_bytes()
    job = execute(api, submit_bake(api))
    assert job["state"] == "succeeded", job["error"]
    assert job["result"]["verified"] and job["result"]["pass"]
    assert job["result"]["model"] == MODEL and job["result"]["gpu"] == "A100"
    assert api.world.sessions.get(job["session_id"])["state"] == "active"
    assert [c[0] for c in cli.calls] == ["gpu", "upload", "upload", "upload", "start", "status", "download", "download"]
    assert cli.calls[0] == ("gpu", "kiln")
    assert all(c[1] == job["id"] for c in cli.calls[1:])
    root = run_dir(api, job)
    assert {p.name for p in root.iterdir()} == {
        "meta.json", "results.json", "integrity.json", "scoring-groups.json", "report.md", "adapter.tar"}
    meta = json.loads((root / "meta.json").read_bytes())
    assert meta["round"] == 1 and meta["resumed_from"] is None
    assert not {"attempts", "billing_verified", "billing"} & meta.keys()
    assert not {"attempts", "billing_verified", "billing"} & job["result"].keys()
    assert meta["cu_start"] == meta["cu_end"] == 100.0
    assert meta["adapter"]["sha256"] == hashlib.sha256((root / "adapter.tar").read_bytes()).hexdigest()
    assert meta["adapter"]["bytes"] == (root / "adapter.tar").stat().st_size
    assert meta["created_by"] == "agent" and meta["job"] == job["id"]
    assert meta["pack_version"] == before["version"] and cli.exec_count == 1
    after = detail(api)
    assert after["last_run"]["pass"] is True
    assert after["version"] == before["version"] and after["files"] == before["files"]
    assert (api.world.packs.path("haneul") / "pack.json").read_bytes() == pack_bytes
    dataset = root.parent.parent / "dataset-build" / job["result"]["dataset_version"]
    assert (dataset / "train.jsonl").is_file() and (dataset / "manifest.json").is_file()
    for name in ("report.md", "results.json", "integrity.json", "run.json"):
        assert api("GET", f"/jobs/{job['id']}/outputs/{name}").status_code == 200
    assert api("GET", f"/jobs/{job['id']}/manifest").json()["outputs"] == job["outputs"]


def test_resume_bake_end_to_end(api, baked):
    cli, before = baked
    first = failed_round(api, cli)
    original = {p.name: p.read_bytes() for p in run_dir(api, first).iterdir()}
    pending = submit_bake(api, resume=first["id"])
    assert pending["conditions"]["round"] == 2
    assert pending["conditions"]["train"]["epochs"] == profile.load()["models"][MODEL]["resume_epochs"]
    first_meta = json.loads(original["meta.json"])
    assert "resume_epochs" not in pending["conditions"]["train"]
    assert pending["conditions"]["resume"] == {"run": first["id"], "adapter": {
        key: first_meta["adapter"][key] for key in ("sha256", "bytes")}}
    job = execute(api, pending)
    assert job["state"] == "succeeded", job["error"]
    uploaded = json.loads(cli.files[(job["id"], "job.json")])
    assert uploaded["resume"] == {"path": f"/content/kiln/{job['id']}/resume.tar", **pending["conditions"]["resume"]["adapter"]}
    assert cli.files[(job["id"], "resume.tar")] == original["adapter.tar"]
    assert {p.name: p.read_bytes() for p in run_dir(api, first).iterdir()} == original
    assert len(detail(api)["runs"]) == 2 and detail(api)["version"] == before["version"]
    assert detail(api)["last_run"]["resumed_from"] == first["id"]
    assert detail(api)["last_run"]["round"] == 2 and detail(api)["last_run"]["pass"] is True
    next_meta = json.loads((run_dir(api, job) / "meta.json").read_bytes())
    assert next_meta["round"] == 2 and next_meta["resumed_from"] == first["id"]
    assert next_meta["kiln_run"]["resume_sha256"] == first_meta["adapter"]["sha256"]


@pytest.mark.parametrize("problem", ["no_result", "offline", "error", "resume_error", "sha256", "download_once"])
def test_training_failures_and_download_retry(api, baked, problem):
    cli, _ = baked
    previous = failed_round(api, cli) if problem == "resume_error" else None
    executed = cli.exec_count
    cli.no_result = problem == "no_result"
    cli.empty_state = problem == "offline"
    cli.corrupt_adapter = problem == "sha256"
    cli.download_failures = int(problem == "download_once")
    if problem == "error":
        cli.errors = [{"phase": "train", "error": "training failed"}]
    if problem == "resume_error":
        cli.errors = [{"phase": "resume", "error": "bad adapter archive"}]
    job = execute(api, submit_bake(api, **({"resume": previous["id"]} if previous else {})))
    if problem == "download_once":
        assert job["state"] == "succeeded", job["error"]
        assert sum(c[0] == "download" for c in cli.calls) == 3
        assert not any(c[0] == "stop" for c in cli.calls)
    else:
        assert job["state"] == "failed"
        assert cli.calls[-1] == ("stop", job["id"])
        assert not (run_dir(api, job) / "meta.json").exists()
        expected = {"no_result": "결과 없음 (종료 코드 17)", "offline": "3회 연속", "sha256": "불일치", "error": "training failed", "resume_error": "bad adapter archive"}[problem]
        assert expected in job["error"]
    assert cli.exec_count == executed + 1
    assert len(detail(api)["runs"]) == int(problem == "download_once" or previous is not None)
    conditions = job["conditions"]
    assert conditions["model"] == MODEL and conditions["gpu"] == "A100"
    assert set(conditions["inputs"]) == set(kiln.INPUTS)
    current = detail(api)
    assert all(conditions["inputs"][name] == current["files"][name]["sha256"] for name in kiln.INPUTS)
    assert (api.world.packs.path("haneul") / "dataset-build" / conditions["dataset_version"] / "train.jsonl").is_file()
    assert api.world.sessions.get(job["session_id"])["state"] == "active"


@pytest.mark.parametrize("end", ["agent", "user", "shutdown"])
def test_cancel_and_shutdown_stops_training(api, baked, monkeypatch, end):
    cli, _ = baked
    cli.running = True
    pending = submit_bake(api)
    def waiting(ctx, seconds):
        assert any(c[0] == "start" for c in cli.calls)
        assert not any(c[0] == "download" for c in cli.calls)
        if end == "shutdown":
            api.world.events.close()
        else:
            assert api("POST", f"/jobs/{pending['id']}/cancel", role=end).status_code == 200
    monkeypatch.setattr(JobContext, "sleep", waiting)
    job = execute(api, pending)
    assert job["state"] == ("failed" if end == "shutdown" else "cancelled")
    assert cli.calls[-1] == ("stop", job["id"])


@pytest.mark.parametrize("phase", ["train", "collect", "collected"])
@pytest.mark.parametrize("closing", [False, True])
def test_resume_rules(api, baked, config, colab, monkeypatch, phase, closing):
    cli, _ = baked
    pending = submit_bake(api)
    sid = api.world.active_sessions()[0]["id"]
    runtime = {"phase": phase}
    if phase == "collected":
        pkg, errors = package.load(api.world.config.packs_dir / "haneul")
        assert errors == []
        conditions = pending["conditions"]
        cli.job_id = pending["id"]
        done = cli.publish({"dataset_version": conditions["dataset_version"], "model": conditions["model"],
                            "train": conditions["train"], "eval": pkg["eval"], "groups": pkg["groups"]})
        root = config.outputs_dir / pending["id"] / "collected"
        root.mkdir(parents=True)
        for name in done["files"]:
            (root / name).write_bytes(cli.files[(pending["id"], name)])
        runtime.update(package={k: pkg[k] for k in ("eval", "groups")}, done=done, cu_start=100.0, cu_end=98.0)
        write(api, "dataset/eval.jsonl", b"not the collected evaluation source")
    api.world.jobs.update(pending["id"], state="running", runtime=runtime, session_id=sid)
    if closing:
        stop = api.world.submit("session.stop", {"session_id": sid}, "user")
        assert stop["state"] == "queued"
    else:
        api.world.sessions.update(sid, state="stopped")
    world = make_world(config, colab)
    monkeypatch.setattr(world, "sidecar", lambda session, **kw: cli)
    restored = Api(world)
    job = execute(restored, pending)
    if phase == "collected":
        assert job["state"] == "succeeded", job["error"]
        assert job["result"]["cu_used"] == 2.0 and cli.calls == []
    else:
        assert job["state"] == "failed" and "다시 접수" in job["error"]
        assert cli.calls == [("stop", job["id"])]


@pytest.mark.parametrize("when", ["start", "end"])
def test_unreadable_balance_does_not_block_training(api, baked, monkeypatch, when):
    cli, _ = baked
    calls = []
    def usage():
        calls.append(True)
        return {"ok": False, "error": "offline"} if len(calls) == (1 if when == "start" else 2) else {"ok": True, "balance": 97.0}
    monkeypatch.setattr(api.world.billing, "usage", usage)
    job = execute(api, submit_bake(api))
    assert job["state"] == "succeeded", job["error"]
    meta = json.loads((run_dir(api, job) / "meta.json").read_bytes())
    assert meta["cu_start" if when == "start" else "cu_end"] is None and meta["cu_used"] is None


@pytest.mark.parametrize("legacy_meta", [False, True])
def test_resume_after_registration_reuses_record(api, baked, config, colab, monkeypatch, legacy_meta):
    cli, _ = baked
    pending = submit_bake(api)
    record = api.world.packs.record_run
    class Crash(BaseException):
        pass
    def crash_after_record(*args):
        record(*args)
        raise Crash()
    monkeypatch.setattr(api.world.packs, "record_run", crash_after_record)
    with pytest.raises(Crash):
        execute(api, pending)
    root = run_dir(api, pending)
    if legacy_meta:
        interrupted = api.world.jobs.get(pending["id"])
        runtime = interrupted["runtime"]
        assert runtime["phase"] == "collected"
        runtime["meta"].pop("method")
        api.world.jobs.update(pending["id"], runtime=runtime)
        (root / "meta.json").write_bytes(kiln.encode_record(runtime["meta"]))
    original = (root / "meta.json").read_bytes()
    assert api.world.jobs.get(pending["id"])["state"] == "running"
    assert not (config.outputs_dir / pending["id"] / "collected/adapter.tar").exists()
    assert (root / "adapter.tar").is_file()
    cli.calls.clear()
    world = make_world(config, colab)
    def unexpected(*args):
        pytest.fail("등록 중 재개는 원격이나 요금을 다시 읽지 않습니다")
    monkeypatch.setattr(world, "sidecar", unexpected)
    monkeypatch.setattr(world.billing, "usage", unexpected)
    restored = Api(world)
    job = execute(restored, pending)
    assert job["state"] == "succeeded", job["error"]
    assert job["result"]["method"] == "sft"
    assert (root / "meta.json").read_bytes() == original
    assert len(detail(restored)["runs"]) == 1 and cli.calls == []
    assert restored("GET", f"/jobs/{job['id']}/outputs/run.json").content == original


@pytest.mark.parametrize("failure", ["upload", "start", "stop"])
@pytest.mark.parametrize("resume", [False, True])
def test_sidecar_failure_cleanup(api, baked, monkeypatch, failure, resume):
    cli, _ = baked
    previous = failed_round(api, cli) if resume else None
    method = {"upload": "upload_kiln", "start": "kiln_start", "stop": "kiln_stop"}[failure]
    original = getattr(cli, method)
    def failing(*args, **kwargs):
        if failure == "upload" and resume and args[2] != "resume.tar":
            return original(*args, **kwargs)
        raise RuntimeError(f"injected {failure} failure")
    monkeypatch.setattr(cli, method, failing)
    if failure == "stop":
        cli.no_result = True
    job = execute(api, submit_bake(api, **({"resume": previous["id"]} if previous else {})))
    assert job["state"] == "failed"
    if failure == "stop":
        assert "결과 없음" in job["error"]
        assert "injected stop failure" in api.world.jobs.read_log(job["id"])[0]
    else:
        assert f"injected {failure} failure" in job["error"]
        assert cli.calls[-1] == ("stop", job["id"])
    assert not (run_dir(api, job) / "meta.json").exists()
    assert api.world.sessions.get(job["session_id"])["state"] == "active"

    assert len(detail(api)["runs"]) == int(resume)


def test_training_waits_for_process_exit_even_with_done(api, baked, monkeypatch):
    cli, _ = baked
    cli.running = True
    sleeps = []
    def waiting(ctx, seconds):
        assert cli.done is not None and cli.running
        assert not any(c[0] == "download" for c in cli.calls)
        sleeps.append(seconds)
        cli.running = False
    monkeypatch.setattr(JobContext, "sleep", waiting)
    job = execute(api, submit_bake(api))
    assert job["state"] == "succeeded", job["error"]
    assert sleeps == [0]
    assert sum(c[0] == "status" for c in cli.calls) == 2


@pytest.mark.parametrize("end", ["cancel", "shutdown"])
@pytest.mark.parametrize("resume", [False, True])
def test_upload_interruption_never_starts_training(api, baked, monkeypatch, end, resume):
    cli, _ = baked
    previous = failed_round(api, cli) if resume else None
    cli.calls.clear()
    pending = submit_bake(api, **({"resume": previous["id"]} if previous else {}))
    upload = cli.upload_kiln
    def interrupted(path, job_id, name, sha256, *, check):
        digest = upload(path, job_id, name, sha256, check=check)
        if name == ("resume.tar" if resume else "job.json"):
            if end == "cancel":
                assert api("POST", f"/jobs/{pending['id']}/cancel").status_code == 200
            else:
                api.world.events.close()
        return digest
    monkeypatch.setattr(cli, "upload_kiln", interrupted)
    job = execute(api, pending)
    assert job["state"] == ("cancelled" if end == "cancel" else "failed")
    assert not any(c[0] == "start" for c in cli.calls)
    assert cli.calls[-1] == ("stop", job["id"])
    assert sum(c[0] == "upload" for c in cli.calls) == (4 if resume else 3)
    assert len(detail(api)["runs"]) == int(resume)



def test_fresh_bake_records_round_one(api, baked):
    cli, _ = baked
    pending = submit_bake(api)
    assert pending["conditions"]["round"] == 1 and pending["conditions"]["resume"] is None
    assert pending["conditions"]["train"]["epochs"] == profile.load()["models"][MODEL]["epochs"]
    job = execute(api, pending)
    assert job["state"] == "succeeded", job["error"]
    meta = json.loads((run_dir(api, job) / "meta.json").read_bytes())
    last = detail(api)["last_run"]
    assert meta["round"] == last["round"] == 1
    assert meta["resumed_from"] is last["resumed_from"] is None
    assert meta["kiln_run"]["resume_sha256"] is None
    assert "resume" not in json.loads(cli.files[(job["id"], "job.json")])
    assert not any(call[0] == "upload" and call[2] == "resume.tar" for call in cli.calls)


@pytest.mark.parametrize("end", ["cancel", "shutdown"])
@pytest.mark.parametrize("direction", ["upload", "download"])
def test_http_transfer_interruption_releases_gen_lane(api, baked, monkeypatch, end, direction):
    cli, _ = baked
    previous = failed_round(api, cli) if direction == "upload" else None
    cli.calls.clear()
    pending = submit_bake(api, **({"resume": previous["id"]} if previous else {}))
    entered, cancelled, closed, finished = (threading.Event() for _ in range(4))
    waiters, errors = [], []

    async def blocked():
        gate = asyncio.Event()
        waiters.append((asyncio.get_running_loop(), gate))
        entered.set()
        try:
            await gate.wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    class Download(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"partial result"
            await blocked()

        async def aclose(self):
            closed.set()

    async def handle(request):
        path = request.url.path
        if path == "/gpu":
            return httpx.Response(200, json=cli.gpu(json.loads(request.content)["for"]))
        if request.method == "PUT":
            name = path.rsplit("/", 1)[-1]
            raw = await request.aread()
            with cli.lock:
                cli.calls.append(("upload", pending["id"], name))
                cli.files[(pending["id"], name)] = raw
            if direction == "upload" and name == "resume.tar":
                assert raw == api.world.packs.run_adapter("haneul", previous["id"]).read_bytes()
                try:
                    await blocked()  # 이어 학습 어댑터 전송이 도착했지만 HTTP 응답은 아직 없다.
                finally:
                    closed.set()
            return httpx.Response(200, json={"sha256": hashlib.sha256(raw).hexdigest()})
        if path == "/kiln/start":
            cli.kiln_start(pending["id"])
            return httpx.Response(200, json={"accepted": True})
        if path == "/status":
            return httpx.Response(200, json=cli.status())
        if request.method == "GET":
            assert direction == "download"
            return httpx.Response(200, stream=Download())
        assert path == "/kiln/stop"
        cli.kiln_stop(pending["id"])
        return httpx.Response(200, json={"accepted": True})

    transport = httpx.MockTransport(handle)
    monkeypatch.setattr(api.world, "sidecar", lambda session, **kw:
                        SidecarClient("http://runtime:8189", "token", transport))

    def run():
        try:
            assert api.workers["gen"].run_once()
        except BaseException as exc:
            errors.append(exc)
        finally:
            finished.set()

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        assert entered.wait(3), "학습 전송 HTTP 대기에 진입하지 않았습니다"
        assert not finished.is_set() and not closed.is_set()
        assert api.world.jobs.get(pending["id"])["state"] == "running"
        if end == "cancel":
            assert api("POST", f"/jobs/{pending['id']}/cancel").status_code == 200
        else:
            api.world.events.close()
        assert finished.wait(3), "HTTP 제한 시간을 기다리지 않고 gen 줄을 놓아야 합니다"
        worker.join(3)
        assert not worker.is_alive() and not errors
        assert cancelled.is_set() and closed.is_set()
        job = api.world.jobs.get(pending["id"])
        assert job["state"] == ("cancelled" if end == "cancel" else "failed")
        if end == "shutdown":
            assert job["error"] == "서버 종료로 학습을 중단했습니다"
        assert cli.calls[-1] == ("stop", pending["id"])
        if direction == "upload":
            assert not any(c[0] == "start" for c in cli.calls)
        else:
            assert cli.exec_count == 1
        assert not run_dir(api, pending).exists()
        assert not (api.world.config.outputs_dir / pending["id"] / "collected/results.json").exists()
        assert api.world.sessions.get(job["session_id"])["state"] == "active"
        log = api.world.jobs.read_log(job["id"])[0]
        assert "학습 결과 회수 다시 시도" not in log
        if end == "cancel":
            monkeypatch.setattr(api.world, "sidecar", lambda session, **kw: cli)
            following = execute(api, submit_bake(api))
            assert following["state"] == "succeeded", following["error"]
            assert following["session_id"] == job["session_id"]
    finally:
        for loop, gate in waiters:
            if not loop.is_closed():
                loop.call_soon_threadsafe(gate.set)
        worker.join(3)
