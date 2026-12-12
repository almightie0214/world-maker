from __future__ import annotations

import copy
import json
import sys
import threading
import time
from contextlib import contextmanager

import pytest

from conftest import Api, make_world
from world_maker.core import JobError
from world_maker.genbackend import CommandBackend
from world_maker.kinds.generate import rows
from world_maker.kinds import pipeline
from world_maker.kiln import profile
from test_kiln_bake import install_sidecar, execute, failed_round, submit_bake
from test_factory import CANON, COVERAGE, EVALS, ITEMS, run_audit
from test_packs import CONCEPT, complete_sources, create, detail, payload, sha, write


class Generator:
    """실제 생성 kind를 쓰되 명령 실행 경계만 바꾼 동기화된 대역."""

    def __init__(self):
        self.lock = threading.Lock()
        self.calls = []
        self.respond = lambda ctx, data, number: self.answer(data["target"])

    @staticmethod
    def answer(target):
        return copy.deepcopy({
            "concept": {"concepts": [{"concept": CONCEPT, "token": "ch_haneul"}]},
            "canon": {"canon.md": "# 하늘\n바닷가 등대지기", "canon.json": CANON},
            "coverage": {"coverage": COVERAGE},
            "items": {"items": ITEMS},
            "eval": {"eval": EVALS, "scoring-groups": {"등대": ["등대"]}},
        }[target])

    def run(self, ctx, prompt):
        data = json.loads(prompt.rsplit("\n\n", 1)[1])
        with self.lock:
            self.calls.append((ctx.id, data))
            number = sum(p["target"] == data["target"] for _, p in self.calls)
        answer = self.respond(ctx, data, number)
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

    def history(self, target=None):
        with self.lock:
            return copy.deepcopy([(jid, data) for jid, data in self.calls
                                  if target is None or data["target"] == target])


@pytest.fixture
def generator(api, monkeypatch):
    api.world.config.gen_cmd = [sys.executable, "unused-pipeline-backend"]
    fake = Generator()
    monkeypatch.setattr(CommandBackend, "run", lambda backend, ctx, prompt: fake.run(ctx, prompt))
    write(api, "_tags.json", payload({"axes": {"상대": ["손님", "아이"]}}), registry=True)
    write(api, "_boundary.json", payload({"skeletons": [{"id": "sk-01"}]}), registry=True)
    return fake


@contextmanager
def workers(api, lanes=("pipeline", "factory-gen", "factory")):
    selected = [api.workers[lane] for lane in lanes]
    for worker in selected:
        worker.start()
    try:
        yield
    finally:
        api.world.events.close()
        for worker in selected:
            worker.stop()
            assert not worker._thread.is_alive(), worker.lane


def wait_for(api, predicate, timeout=10):
    end = time.monotonic() + timeout
    while True:
        seq = api.world.events.seq
        value = predicate()
        if value:
            return value
        remaining = end - time.monotonic()
        assert remaining > 0, api.world.jobs.all()
        api.world.events.wait(seq, remaining)


def done(api, job, state="succeeded"):
    result = wait_for(api, lambda: (current if current["state"] in
                                  ("succeeded", "failed", "cancelled") else None)
                      if (current := api.world.jobs.get(job["id"])) else None)
    assert result["state"] == state, result
    return result


def submit(api, *, role="agent", **params):
    params.setdefault("through", "character")
    if not {"pack", "slots", "world"} & set(params):
        params["slots"] = {"genre": "일상", "world": "어촌 마을"}
    response = api("POST", "/jobs", role=role, json={"kind": "pipeline.run", "params": params})
    assert response.status_code == 202, response.text
    return response.json()


def generation_jobs(api, target):
    return [j for j in api.world.jobs.all()
            if j["kind"] == "factory.generate" and j["params"].get("target") == target]


def test_new_character_reaches_ready(api, generator):
    canon_started = threading.Event()
    release = threading.Event()

    def respond(ctx, data, number):
        if data["target"] == "canon":
            canon_started.set()
            assert release.wait(5)
        return generator.answer(data["target"])

    generator.respond = respond
    job = submit(api)
    assert job["state"] == "queued" and not job["gate"]
    assert job["conditions"] == {"through": "character", "model": None, "gpu": None,
                                 "tries": 3, "bake_rounds": 3}
    kinds = {k["kind"]: k for k in api("GET", "/kinds").json()}
    assert kinds["pipeline.run"]["lane"] == "pipeline"
    assert set(kinds["pipeline.run"]["params"]) == {"pack", "slots", "world", "through", "model", "gpu", "style"}
    with workers(api):
        try:
            assert canon_started.wait(5)
            assert api.world.jobs.get(job["id"])["runtime"]["pack"] == "haneul"
        finally:
            release.set()
        final = done(api, job)
    assert final["result"]["pack"] == "haneul"
    assert final["result"]["through"] == final["result"]["reached"] == "character"
    assert final["result"]["run"] is None
    steps = final["result"]["steps"]
    assert [s["step"] for s in steps] == ["concept", "canon", "coverage", "items", "eval", "audit"]
    assert all(set(s) == {"step", "job", "outcome"} for s in steps)
    child_jobs = [api.world.jobs.get(s["job"]) for s in steps]
    assert all(j["created_by"] == "agent" and j["state"] == "succeeded" for j in child_jobs)
    assert all(j["params"]["mode"] == "auto" for j in child_jobs[:-1])
    meta = detail(api)
    assert meta["stages"]["S5"] == "확정" and meta["stale"] == []
    assert all(record["mode"] == "auto" for record in meta["files"].values())


@pytest.mark.parametrize("unreadable", [False, True])
def test_rejected_step_is_fixed_then_continues(api, generator, unreadable):
    def respond(ctx, data, number):
        if data["target"] == "canon" and number == 1:
            return "설명 {JSON 아닌 답}" if unreadable else {
                "canon.md": "# 잘못된 토큰", "canon.json": dict(CANON, token="ch_wrong")}
        return generator.answer(data["target"])

    generator.respond = respond
    with workers(api):
        final = done(api, submit(api))
    jobs = generation_jobs(api, "canon")
    assert len(jobs) == 2
    assert jobs[0]["result"]["written"] == [] and jobs[0]["result"]["rejected"]
    assert jobs[1]["params"]["fix"] == jobs[0]["id"]
    assert generator.history("canon")[1][1]["fix"]["rejected"]
    assert detail(api)["stages"]["S5"] == "확정"
    assert final["result"]["pack"] == "haneul"


@pytest.mark.parametrize("unreadable", [False, True])
def test_stops_after_three_misses(api, generator, unreadable):
    def respond(ctx, data, number):
        if data["target"] == "coverage":
            return "읽을 수 없는 답" if unreadable and number == 2 else {
                "coverage": dict(COVERAGE, cells={"unknown": {"시연": 1}})}
        return generator.answer(data["target"])

    generator.respond = respond
    with workers(api):
        final = done(api, submit(api), "failed")
    jobs = generation_jobs(api, "coverage")
    assert len(jobs) == 3
    assert [j["params"].get("fix") for j in jobs] == [None, jobs[0]["id"], jobs[1]["id"]]
    stop = final["runtime"]["stop"]
    assert stop == {"at": "coverage", "reason": final["error"], "job": jobs[-1]["id"]}
    assert final["error"]
    assert set(detail(api)["files"]) == {"concept.json", "canon.md", "canon.json"}


@pytest.mark.parametrize("stalled", [False, True])
def test_items_progress_resets_misses(api, generator, stalled):
    # 여섯 셀을 한 항목씩 채운다. 무진전 두 번 뒤 진전이 나면 계수를 초기화해야 한다.
    coverage = {"format_totals": {"1인칭 진술": 6, "시연": 0, "서술 문서": 0, "경계": 0},
                "cells": {"A1": {"1인칭 진술": 6}}, "pairs": {}, "voices": {}, "shared_boundary": 0}
    items = [dict(ITEMS[0], id=f"single-{n}", prompt=f"하늘, 등대에서 {n}번째 일은?",
                  response=f"저는 등대에서 {n}번째 배를 안내해요.") for n in range(6)]

    def respond(ctx, data, number):
        if data["target"] == "coverage":
            return {"coverage": coverage}
        if data["target"] == "items":
            rejected = dict(ITEMS[0], id="rejected", character="ch_wrong")
            if stalled:
                return {"items": [items[0], rejected]} if number == 1 else {"items": [rejected]}
            return {"items": [items[number // 3 - 1], rejected]} if number % 3 == 0 else {"items": [rejected]}
        return generator.answer(data["target"])

    generator.respond = respond
    with workers(api):
        final = done(api, submit(api), "failed" if stalled else "succeeded")
    jobs = generation_jobs(api, "items")
    assert len(jobs) == (4 if stalled else 18)
    assert all(current["params"].get("fix") == previous["id"]
               for previous, current in zip(jobs, jobs[1:]))
    if stalled:
        assert final["runtime"]["stop"]["at"] == "items"
        assert final["runtime"]["stop"]["job"] == jobs[-1]["id"]
        assert len(rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)) == 1
    else:
        assert detail(api)["stages"]["S5"] == "확정"
        assert len(rows(api("GET", "/packs/haneul/files/dataset/items.jsonl").content)) == 6


@pytest.mark.parametrize("repair_result", ["ready", "still-bad", "empty", "unreadable"])
def test_audit_errors_repaired_then_ready(api, generator, repair_result):
    still_bad = repair_result != "ready"

    def respond(ctx, data, number):
        if data["target"] == "items":
            if "audit_errors" in data.get("fix", {}):
                if repair_result == "empty":
                    return {"items": []}
                if repair_result == "unreadable":
                    return "읽을 수 없는 교체 응답"
                item = dict(ITEMS[2], prompt=f"하늘은 손님에게 무엇을 할까? {number}",
                            response="하늘은 손님에게 바닷길을 차분히 안내한다." if still_bad
                            else "하늘은 손님에게 등대를 차분히 안내한다.")
                return {"items": [item]}
            items = copy.deepcopy(ITEMS)
            items[2].update(prompt="하늘은 손님을 어떻게 안내할까?",
                            response="하늘은 손님에게 바닷길을 차분히 안내한다.")
            return {"items": items}
        return generator.answer(data["target"])

    generator.respond = respond
    with workers(api):
        final = done(api, submit(api), "failed" if still_bad else "succeeded")
    repairs = [j for j in generation_jobs(api, "items") if "fix" in j["params"]]
    audits = [api.world.jobs.get(s["job"]) for s in final["runtime"]["steps"] if s["step"] == "audit"]
    assert len(repairs) == (3 if still_bad else 1)
    assert len(audits) == len(repairs) + 1
    for repair, audit in zip(repairs, audits):
        assert repair["params"]["fix"] == audit["id"]
    if still_bad:
        assert final["runtime"]["stop"]["at"] == "repair"
        assert final["runtime"]["stop"]["job"] == audits[-1]["id"]
        assert not audits[-1]["result"]["ok"]
    else:
        assert audits[-1]["result"]["ok"]
        assert detail(api)["stages"]["S5"] == "확정"


@pytest.mark.parametrize("already_ready", [False, True])
def test_existing_pack_continues_without_overwriting(api, generator, already_ready):
    if already_ready:
        complete_sources(api)
        run_audit(api)
    else:
        create(api)
        write(api, "canon.md", b"# Human canon")
        write(api, "canon.json", payload(CANON))
    before = detail(api)
    originals = {name: api("GET", f"/packs/haneul/files/{name}").content for name in before["files"]}
    with workers(api):
        final = done(api, submit(api, pack="haneul", role="user"))
    assert final["runtime"]["pack"] == "haneul"
    assert generation_jobs(api, "canon") == []
    for name, raw in originals.items():
        assert api("GET", f"/packs/haneul/files/{name}").content == raw
        assert detail(api)["files"][name] == before["files"][name]
    assert detail(api)["stages"]["S5"] == "확정"
    if already_ready:
        assert final["result"]["steps"] == [] and generator.history() == []
    else:
        assert [s["step"] for s in final["result"]["steps"]] == ["coverage", "items", "eval", "audit"]
        assert all(api.world.jobs.get(s["job"])["created_by"] == "user" for s in final["result"]["steps"])


@pytest.mark.parametrize("case", ["stale", "half-canon", "half-eval"])
def test_stale_or_half_written_pack_stops(api, generator, case):
    if case == "stale":
        sources = complete_sources(api)
        write(api, "canon.md", sources["canon.md"] + b"\nchanged")
        expected = "dataset/coverage.json"
    else:
        create(api)
        write(api, "canon.md", b"# Human canon")
        expected = "canon"
        if case == "half-eval":
            write(api, "canon.json", payload(CANON))
            write(api, "dataset/coverage.json", payload(COVERAGE))
            write(api, "dataset/items.jsonl", b"\n".join(payload(it) for it in ITEMS))
            write(api, "dataset/eval.jsonl", b"\n".join(payload(ev) for ev in EVALS))
            expected = "scoring-groups.json"
    before = detail(api)
    with workers(api):
        final = done(api, submit(api, pack="haneul"), "failed")
    assert expected in final["error"]
    assert final["runtime"]["stop"]["reason"] == final["error"]
    assert generator.history() == [] and final["runtime"].get("steps", []) == []
    assert detail(api) == before


def test_admission(api, generator):
    create(api)
    cases = [
        {"slots": {}, "through": "unknown"},
        {"pack": "haneul", "slots": {}, "through": "character"}, {"through": "character"},
        {"pack": "missing", "through": "character"},
        {"pack": "haneul", "through": "character", "model": "some-model"},
        {"pack": "haneul", "through": "character", "gpu": "A100"},
        {"slots": {"genre": 12}, "through": "character"},
        {"slots": {"unexpected": "x"}, "through": "character"},
        {"slots": None, "through": "character"},
        {"world": "missing", "through": "character"},
        {"slots": {}, "world": "missing", "through": "character"},
    ]
    for params in cases:
        before = api.world.jobs.all()
        response = api("POST", "/jobs", json={"kind": "pipeline.run", "params": params})
        assert response.status_code == 400, (params, response.text)
        assert api.world.jobs.all() == before
    job = submit(api, pack="haneul")
    response = api("POST", "/jobs", json={"kind": "pipeline.run", "params": job["params"]})
    assert response.status_code == 400
    api.world.config.gen_cmd = None
    response = api("POST", "/jobs", json={"kind": "pipeline.run", "params": {"slots": {}, "through": "character"}})
    assert response.status_code == 400 and "WORLD_MAKER_GEN_CMD" in response.text
    assert generator.history() == []


def test_cancel_cancels_open_child(api, generator):
    started = threading.Event()

    def respond(ctx, data, number):
        started.set()
        ctx.wait_cancel(10)
        ctx.check_cancel()
        raise AssertionError("취소된 자식은 계속 생성하면 안 된다")

    generator.respond = respond
    with workers(api):
        job = submit(api)
        assert started.wait(5)
        parent = wait_for(api, lambda: (j if j["runtime"].get("child") else None)
                          if (j := api.world.jobs.get(job["id"])) else None)
        child_id = parent["runtime"]["child"]
        response = api("POST", f"/jobs/{job['id']}/cancel", role="agent")
        assert response.status_code == 200, response.text
        done(api, job, "cancelled")
        child = done(api, {"id": child_id}, "cancelled")
        assert child["cancel_requested"]
    assert len(generator.history()) == 1


@pytest.mark.parametrize("shutdown", [False, True])
def test_child_failure_and_shutdown_stop(api, generator, shutdown):
    started = threading.Event()

    def respond(ctx, data, number):
        started.set()
        if shutdown:
            ctx.wait_cancel(10)
            raise JobError("서버 종료: 생성 중단")
        raise JobError("생성 명령 종료 코드 7")

    generator.respond = respond
    with workers(api):
        job = submit(api)
        assert started.wait(5)
        if shutdown:
            api.world.events.close()
        final = done(api, job, "failed")
    assert ("서버 종료" if shutdown else "종료 코드 7") in final["error"]
    assert len(generator.history()) == 1
    assert final["runtime"]["stop"]["at"] == "concept"
    assert final["runtime"]["stop"]["reason"] == final["error"]
    if not shutdown:
        child = generation_jobs(api, "concept")[0]
        assert child["state"] == "failed"
        assert final["runtime"]["stop"]["job"] == child["id"]


@pytest.mark.parametrize("completed", [False, True])
def test_reentry_consumes_open_child(api, generator, completed):
    create(api)
    parent = submit(api, pack="haneul")
    child = api.world.submit("factory.generate", {"pack": "haneul", "target": "canon", "mode": "auto"}, "agent")
    api.world.jobs.update(parent["id"], state="running", runtime={"pack": "haneul", "step": "canon", "child": child["id"]})
    if completed:
        assert api.workers["factory-gen"].run_once()
        assert api.world.jobs.get(child["id"])["state"] == "succeeded"
    with workers(api):
        final = done(api, parent)
    assert len(generation_jobs(api, "canon")) == 1
    canon_steps = [s for s in final["result"]["steps"] if s["step"] == "canon"]
    assert len(canon_steps) == 1 and canon_steps[0]["job"] == child["id"]
    assert detail(api)["stages"]["S5"] == "확정"


@pytest.fixture
def kiln_cli(api, monkeypatch):
    cli = install_sidecar(api, monkeypatch)
    sid = api.world.active_sessions()[0]["id"]
    api.world.sessions.update(sid, gpu="NVIDIA A100 L4")
    return cli


@pytest.fixture
def ready_pack(api):
    complete_sources(api)
    audit, report = run_audit(api)
    assert audit["result"]["ok"] and report["errors"] == []
    assert detail(api)["stages"]["S5"] == "확정"
    return detail(api)


BAKE_LANES = ("pipeline", "factory-gen", "factory", "gen")


def bake_jobs(api):
    return [j for j in api.world.jobs.all() if j["kind"] == "kiln.bake"]


def test_through_bake_passes_first_round(api, generator, kiln_cli):
    job = submit(api, through="bake")
    defaults = profile.load()
    assert job["conditions"] == {"through": "bake", "model": defaults["default_model"],
                                 "gpu": defaults["default_gpu"], "tries": 3, "bake_rounds": 3}
    with workers(api, BAKE_LANES):
        final = done(api, job)
    children = bake_jobs(api)
    assert len(children) == 1 and children[0]["created_by"] == job["created_by"]
    assert final["result"]["through"] == final["result"]["reached"] == "bake"
    assert final["result"]["run"] == children[0]["result"]["run"] == detail(api)["last_run"]["run"]
    assert [s["step"] for s in final["result"]["steps"]] == [
        "concept", "canon", "coverage", "items", "eval", "audit", "bake"]
    assert detail(api)["last_run"]["pass"] is True and kiln_cli.exec_count == 1


@pytest.mark.parametrize(("pass_on", "more"), [(2, 2), (None, 2), (None, 0), (None, 1)])
def test_failed_verdict_resumes_up_to_limit(api, ready_pack, kiln_cli, monkeypatch, pass_on, more):
    api.world.bake_more = more
    original = kiln_cli.result

    def result(job):
        # kiln 줄의 단일 워커 안에서만 이 값을 바꾼다.
        kiln_cli.fail_name_test = kiln_cli.exec_count != pass_on
        return original(job)

    monkeypatch.setattr(kiln_cli, "result", result)
    parent = submit(api, pack="haneul", through="bake")
    assert parent["conditions"]["bake_rounds"] == 1 + more
    api.world.bake_more = 99  # 이미 접수한 실행의 한도를 바꾸지 않는다.
    with workers(api, BAKE_LANES):
        final = done(api, parent, "succeeded" if pass_on else "failed")
        children = bake_jobs(api)
        assert len(children) == (pass_on or 1 + more)
        assert "resume" not in children[0]["params"]
        assert len({child["session_id"] for child in children}) == 1
        for child in children[1:]:
            assert child["params"]["session_id"] == children[0]["session_id"]
        for previous, child in zip(children, children[1:]):
            assert previous["result"]["verified"] and previous["result"]["pass"] is False
            assert child["params"]["resume"] == previous["result"]["run"]
            assert child["conditions"]["round"] == previous["conditions"]["round"] + 1
        if pass_on:
            assert final["result"]["run"] == children[-1]["result"]["run"]
            assert detail(api)["last_run"]["pass"] is True
        else:
            reason = f"불합격 ({1 + more}회차)"
            assert final["runtime"]["stop"] == {"at": "bake", "reason": reason,
                                                  "job": children[-1]["id"]}
            assert reason in final["error"]
            api.world.bake_more = more
            again = done(api, submit(api, pack="haneul", through="bake"), "failed")
            assert again["error"] == reason and again["runtime"].get("steps", []) == []
            assert bake_jobs(api) == children
    assert detail(api)["files"] == ready_pack["files"]


def test_gpu_failure_stops_then_next_run_resumes(api, ready_pack, kiln_cli, monkeypatch):
    kiln_cli.fail_name_test = True
    publish = kiln_cli.publish

    def fail_next_gpu(job):
        published = publish(job)
        if kiln_cli.exec_count == 2:
            kiln_cli.errors = [{"phase": "gpu", "error": "GPU unavailable"}]
        return published

    monkeypatch.setattr(kiln_cli, "publish", fail_next_gpu)
    originals = {name: api("GET", f"/packs/haneul/files/{name}").content for name in ready_pack["files"]}
    with workers(api, BAKE_LANES):
        final = done(api, submit(api, pack="haneul", through="bake"), "failed")
        children = bake_jobs(api)
        assert len(children) == 2
        first, failed = children
        assert first["result"]["pass"] is False and failed["state"] == "failed"
        assert failed["params"]["resume"] == first["result"]["run"]
        assert "GPU unavailable" in failed["error"]
        assert final["runtime"]["stop"] == {"at": "bake", "reason": failed["error"], "job": failed["id"]}
        assert detail(api)["last_run"]["run"] == first["result"]["run"]
        assert detail(api)["files"] == ready_pack["files"]
        for name, raw in originals.items():
            assert api("GET", f"/packs/haneul/files/{name}").content == raw
        monkeypatch.setattr(kiln_cli, "publish", publish)
        kiln_cli.fail_name_test = False
        again = done(api, submit(api, pack="haneul", through="bake"))
    children = bake_jobs(api)
    assert len(children) == 3 and children[-1]["params"]["resume"] == first["result"]["run"]
    assert [s["step"] for s in again["result"]["steps"]] == ["bake"]
    assert generation_jobs(api, "canon") == []
    assert detail(api)["last_run"]["round"] == 2 and detail(api)["last_run"]["pass"] is True


def test_waits_for_open_bake(api, ready_pack, kiln_cli):
    # 다른 팩의 실제 queued 굽기를 준비한다. pipeline은 kiln 워커를 켜기 전 대기에 들어가야 한다.
    create(api, token="ch_other")
    for name in ready_pack["files"]:
        if name == "concept.json":
            continue
        raw, _ = api.world.packs.read("haneul", name)
        raw = raw.replace(b"ch_haneul", b"ch_other")
        response = api("PUT", f"/packs/other/files/{name}", content=raw,
                       headers={"X-Sha256": sha(raw), "X-Base-Sha256": ""})
        assert response.status_code == 200, response.text
    audit = api.world.submit("factory.audit", {"pack": "other"}, "agent")
    assert api.workers["factory"].run_once()
    assert api.world.jobs.get(audit["id"])["result"]["ok"]
    other = api.world.submit("kiln.bake", {"pack": "other"}, "agent")
    with workers(api, ("pipeline",)):
        parent = submit(api, pack="haneul", through="bake")
        waiting = wait_for(api, lambda: (j if j["runtime"].get("step") == "bake-wait" else None)
                           if (j := api.world.jobs.get(parent["id"])) else None)
        assert waiting["state"] == "running" and not waiting["runtime"].get("child")
        assert bake_jobs(api) == [other] and kiln_cli.exec_count == 0
        assert api.workers["gen"].run_once()
        assert api.world.jobs.get(other["id"])["state"] == "succeeded"
        child = wait_for(api, lambda: next((j for j in bake_jobs(api) if j["params"]["pack"] == "haneul"), None))
        assert child["state"] == "queued"
        assert api.workers["gen"].run_once()
        final = done(api, parent)
    assert final["result"]["run"] == child["id"] and len(bake_jobs(api)) == 2


def test_waits_for_open_export(api, ready_pack, kiln_cli):
    prior = failed_round(api, kiln_cli)
    exporting = api.world.submit("kiln.export", {"pack": "haneul", "run": prior["id"]}, "agent")
    with workers(api, ("pipeline",)):
        parent = submit(api, pack="haneul", through="bake")
        waiting = wait_for(api, lambda: (j if j["runtime"].get("step") == "bake-wait" else None)
                           if (j := api.world.jobs.get(parent["id"])) else None)
        assert waiting["state"] == "running" and not waiting["runtime"].get("child")
        assert bake_jobs(api) == [api.world.jobs.get(prior["id"])]
        assert api("POST", f"/jobs/{exporting['id']}/cancel").status_code == 200
        child = wait_for(api, lambda: next((j for j in bake_jobs(api) if j["id"] != prior["id"]), None))
        assert child["params"]["resume"] == prior["id"]
        assert api.workers["gen"].run_once()
        final = done(api, parent)
    assert final["result"]["run"] == child["id"]


def test_no_verdict_stops(api, ready_pack, kiln_cli):
    kiln_cli.tamper = True
    prior = execute(api, submit_bake(api))
    assert prior["result"]["verified"] is False and prior["result"]["pass"] is None
    with workers(api, BAKE_LANES):
        final = done(api, submit(api, pack="haneul", through="bake"), "failed")
    assert final["runtime"]["stop"] == {"at": "bake", "reason": "판정 없음", "job": prior["id"]}
    assert "판정 없음" in final["error"] and bake_jobs(api) == [prior]
    assert final["runtime"].get("steps", []) == []


def test_model_change_starts_fresh(api, ready_pack, kiln_cli):
    first = failed_round(api, kiln_cli)
    kiln_cli.fail_name_test = True
    for _ in range(2):
        first = execute(api, submit_bake(api, resume=first["result"]["run"]))
        assert first["state"] == "succeeded" and first["result"]["pass"] is False
    assert detail(api)["last_run"]["round"] == 3
    kiln_cli.fail_name_test = False
    model = next(m for m in profile.load()["models"] if m != first["conditions"]["model"])
    api.world.sessions.update(first["session_id"], gpu="NVIDIA L4")
    with workers(api, BAKE_LANES):
        parent = submit(api, pack="haneul", through="bake", model=model, gpu="L4")
        assert parent["conditions"]["model"] == model and parent["conditions"]["gpu"] == "L4"
        final = done(api, parent)
    child = bake_jobs(api)[-1]
    assert "resume" not in child["params"] and child["conditions"]["round"] == 1
    assert child["params"]["model"] == model and child["params"]["gpu"] == "L4"
    assert final["result"]["run"] == child["id"] and len(bake_jobs(api)) == 4


@pytest.mark.parametrize("passed", [False, True])
def test_old_version_run_starts_fresh(api, ready_pack, kiln_cli, passed):
    kiln_cli.fail_name_test = not passed
    first = execute(api, submit_bake(api))
    assert first["result"]["pass"] is passed
    raw, _ = api.world.packs.read("haneul", "dataset/scoring-groups.json")
    write(api, "dataset/scoring-groups.json", raw + b"\n")
    audit, report = run_audit(api)
    assert audit["result"]["ok"] and report["errors"] == []
    assert detail(api)["last_run"]["pack_version"] != detail(api)["version"]
    assert detail(api)["stages"]["S5"] == "확정" and detail(api)["stale"] == []
    kiln_cli.fail_name_test = False
    with workers(api, BAKE_LANES):
        final = done(api, submit(api, pack="haneul", through="bake"))
    child = bake_jobs(api)[-1]
    assert "resume" not in child["params"] and child["conditions"]["round"] == 1
    assert final["result"]["run"] == child["id"] and len(bake_jobs(api)) == 2
    assert [s["step"] for s in final["result"]["steps"]] == ["bake"]


@pytest.mark.parametrize("key", ["model", "gpu"])
def test_bake_admission(api, generator, kiln_cli, key):
    before = api.world.jobs.all()
    response = api("POST", "/jobs", json={"kind": "pipeline.run", "params": {
        "slots": {}, "through": "bake", key: "unknown-value"}})
    assert response.status_code == 400 and ("모델" if key == "model" else "GPU") in response.text
    assert api.world.jobs.all() == before and generator.history() == [] and kiln_cli.calls == []


def test_already_passed_pack_succeeds_without_children(api, ready_pack, kiln_cli):
    prior = execute(api, submit_bake(api))
    assert prior["result"]["pass"] is True
    with workers(api, BAKE_LANES):
        final = done(api, submit(api, pack="haneul", through="bake"))
    assert final["result"]["reached"] == "bake" and final["result"]["run"] == prior["result"]["run"]
    assert final["result"]["steps"] == [] and bake_jobs(api) == [prior]


@pytest.mark.parametrize("completed", [False, True])
def test_bake_reentry_consumes_recorded_child(api, ready_pack, kiln_cli, config, colab, monkeypatch, completed):
    parent = submit(api, pack="haneul", through="bake")
    child = api.world.submit("kiln.bake", {"pack": "haneul"}, parent["created_by"])
    api.world.jobs.update(parent["id"], state="running", runtime={
        "pack": "haneul", "step": "bake", "child": child["id"]})
    if completed:
        assert execute(api, child)["state"] == "succeeded"
    # 이전 실행 객체·메모리를 재사용하지 않고 디스크의 자식 표식으로 복원한다.
    world = make_world(config, colab)
    monkeypatch.setattr(world, "sidecar", lambda session, **kw: kiln_cli)
    world.kiln_poll = 0
    monkeypatch.setattr(world.billing, "usage", lambda: {
        "ok": True, "balance": 100.0, "rate_per_hr": 0, "active_assignments": 0})
    restored = Api(world)
    with workers(restored, ("pipeline", "gen")):
        final = done(restored, parent)
    assert final["result"]["steps"] == [{"step": "bake", "job": child["id"],
                                        "outcome": world.jobs.get(child["id"])["result"]}]
    assert final["result"]["run"] == child["id"] and len(bake_jobs(restored)) == 1
    assert kiln_cli.exec_count == 1


@pytest.mark.parametrize("shutdown", [False, True])
def test_bake_wait_cancel_and_shutdown(api, ready_pack, kiln_cli, shutdown):
    independent = api.world.jobs.get(submit_bake(api)["id"])
    with workers(api, ("pipeline",)):
        parent = submit(api, pack="haneul", through="bake")
        wait_for(api, lambda: api.world.jobs.get(parent["id"])["runtime"].get("step") == "bake-wait")
        assert api.world.jobs.get(independent["id"])["state"] == "queued"
        if shutdown:
            api.world.events.close()
        else:
            response = api("POST", f"/jobs/{parent['id']}/cancel", role="agent")
            assert response.status_code == 200, response.text
        final = done(api, parent, "failed" if shutdown else "cancelled")
    if shutdown:
        assert "서버 종료" in final["error"] and final["runtime"]["stop"]["at"] == "bake-wait"
    assert bake_jobs(api) == [independent] and kiln_cli.calls == []


STATUS_FIELDS = {"pack", "name", "token", "version", "character", "stale", "bake", "open_bake", "run"}
RUN_FIELDS = {"job", "state", "through", "slots", "world", "model", "gpu", "step", "stop", "created_at"}


def status_rows(api):
    response = api("GET", "/pipeline")
    assert response.status_code == 200, response.text
    data = response.json()
    assert isinstance(data, list)
    for row in data:
        assert set(row) == STATUS_FIELDS
        if row["run"] is not None:
            assert set(row["run"]) == RUN_FIELDS
    return data


def expected_status_run(job):
    return {"job": job["id"], "state": job["state"], "through": job["conditions"]["through"],
            "slots": job["params"].get("slots"), "world": job["params"].get("world"),
            "model": job["conditions"]["model"],
            "gpu": job["conditions"]["gpu"], "step": job["runtime"].get("step"),
            "stop": job["runtime"].get("stop"), "created_at": job["created_at"]}


def test_status_rows_follow_pack_and_run(api, generator):
    assert status_rows(api) == []
    concept_started, canon_started = threading.Event(), threading.Event()
    concept_release, canon_release = threading.Event(), threading.Event()

    def respond(ctx, data, number):
        if data["target"] == "concept":
            concept_started.set()
            assert concept_release.wait(5)
        elif data["target"] == "canon":
            canon_started.set()
            assert canon_release.wait(5)
        return generator.answer(data["target"])

    generator.respond = respond
    job = submit(api)
    queued = status_rows(api)
    assert len(queued) == 1 and queued[0]["pack"] is None
    assert queued[0]["run"] == expected_status_run(api.world.jobs.get(job["id"]))
    with workers(api):
        try:
            assert concept_started.wait(5)
            parent = wait_for(api, lambda: (j if j["runtime"].get("child") else None)
                              if (j := api.world.jobs.get(job["id"])) else None)
            assert parent["runtime"]["step"] == "concept" and not parent["runtime"].get("pack")
            assert status_rows(api) == [{"pack": None, "name": None, "token": None, "version": None,
                                        "character": "none", "stale": [], "bake": None,
                                        "open_bake": None, "run": expected_status_run(parent)}]
            concept_release.set()
            assert canon_started.wait(5)
            parent = wait_for(api, lambda: (j if j["runtime"].get("pack") == "haneul" else None)
                              if (j := api.world.jobs.get(job["id"])) else None)
            current = status_rows(api)
            assert len(current) == 1 and current[0]["pack"] == "haneul"
            assert current[0]["character"] == "partial" and current[0]["run"]["job"] == job["id"]
            assert current[0]["run"]["slots"] == job["params"]["slots"]
        finally:
            concept_release.set()
            canon_release.set()
        final = done(api, job)
    # runtime의 내부 계수·자식·임의 자료는 공개 투영에 섞이지 않는다.
    final = api.world.jobs.update(job["id"], runtime={**final["runtime"], "private": "not-public"})
    current = status_rows(api)
    pack = detail(api)
    assert current == [{"pack": "haneul", "name": pack["name"], "token": pack["token"],
                        "version": pack["version"], "character": "ready", "stale": [],
                        "bake": None, "open_bake": None, "run": expected_status_run(final)}]
    assert pipeline.status(api.world) == current


@pytest.mark.parametrize("unverified", [False, True])
def test_status_shows_stop_and_verdict(api, ready_pack, kiln_cli, unverified):
    kiln_cli.fail_name_test = not unverified
    kiln_cli.tamper = unverified
    baked = execute(api, submit_bake(api))
    assert baked["result"]["verified"] is (not unverified)
    assert baked["result"]["pass"] is (None if unverified else False)
    api.world.bake_more = 0
    with workers(api, ("pipeline",)):
        final = done(api, submit(api, pack="haneul", through="bake"), "failed")
    current = status_rows(api)[0]
    assert current["run"] == expected_status_run(final)
    assert current["run"]["state"] == "failed" and current["run"]["stop"] == final["runtime"]["stop"]
    assert current["run"]["model"] == baked["conditions"]["model"]
    assert current["run"]["gpu"] == baked["conditions"]["gpu"]
    assert current["bake"] == {key: detail(api)["last_run"][key] for key in (
        "run", "job", "at", "round", "model", "gpu", "verified", "pass")}
    assert current["bake"]["round"] == 1 and current["bake"]["run"] == baked["result"]["run"]
    assert current["bake"]["job"] == baked["id"]
    calls = copy.deepcopy(kiln_cli.calls)
    raw, _ = api.world.packs.read("haneul", "dataset/scoring-groups.json")
    write(api, "dataset/scoring-groups.json", raw + b"\n")
    assert detail(api)["version"] != ready_pack["version"]
    changed = status_rows(api)[0]
    assert changed["bake"] is None and changed["character"] == "partial"
    assert changed["run"]["stop"] == final["runtime"]["stop"]
    assert kiln_cli.calls == calls


@pytest.mark.parametrize("slots", [{}, {"genre": "일상", "world": "어촌", "lore": "비가 그치지 않는다."}])
def test_status_hides_superseded_and_archived_runs(api, generator, slots):
    def failed(slots):
        job = submit(api, slots=slots)
        return api.world.jobs.update(job["id"], state="failed", error="컨셉 탈락", runtime={
            "step": "concept", "stop": {"at": "concept", "reason": "컨셉 탈락", "job": None}})

    first = failed(slots)
    assert status_rows(api)[0]["run"] == expected_status_run(first)
    assert api("POST", f"/jobs/{first['id']}/archive", role="user").status_code == 200
    assert status_rows(api) == []
    assert api("POST", f"/jobs/{first['id']}/archive?archived=false", role="user").status_code == 200
    other = submit(api, slots={"genre": "다른 장르"})
    assert {r["run"]["job"] for r in status_rows(api)} == {first["id"], other["id"]}
    newer = failed(dict(reversed(list(slots.items()))))
    assert {r["run"]["job"] for r in status_rows(api)} == {other["id"], newer["id"]}
    # 뒤 실패를 보관해도 같은 slots로 이어 간 사실은 남아 앞 실패가 되살아나지 않는다.
    assert api("POST", f"/jobs/{newer['id']}/archive", role="user").status_code == 200
    assert {r["run"]["job"] for r in status_rows(api)} == {other["id"]}
    twin = submit(api, slots=slots)
    another = submit(api, slots=slots)
    assert {r["run"]["job"] for r in status_rows(api)} == {other["id"], twin["id"], another["id"]}
    for job in (twin, another):
        assert api("POST", f"/jobs/{job['id']}/cancel").status_code == 200
        assert api("POST", f"/jobs/{job['id']}/archive", role="user").status_code == 200
    assert {r["run"]["job"] for r in status_rows(api)} == {other["id"]}
    assert api("POST", f"/jobs/{first['id']}/archive", role="user").status_code == 200
    assert api("POST", f"/jobs/{other['id']}/cancel").status_code == 200
    assert status_rows(api) == []
    # 팩이 생기지 않은 성공·취소 작업도 별도 줄을 만들지 않는다.
    api.world.jobs.update(newer["id"], state="succeeded", archived=False)
    assert status_rows(api) == []

    create(api)
    assert status_rows(api)[0]["run"] is None
    previous = submit(api, pack="haneul")
    api.world.jobs.update(previous["id"], state="failed", runtime={"pack": "haneul", "step": "canon"})
    latest = submit(api, pack="haneul")
    # 아직 실행하지 않은 queued 작업은 params.pack으로 귀속한다.
    assert api.world.jobs.get(latest["id"])["runtime"] == {}
    current = status_rows(api)
    assert len(current) == 1 and current[0]["run"] == expected_status_run(api.world.jobs.get(latest["id"]))
    assert current[0]["run"]["slots"] is None
    assert api("POST", f"/jobs/{latest['id']}/cancel").status_code == 200
    assert api("POST", f"/jobs/{latest['id']}/archive", role="user").status_code == 200
    assert status_rows(api)[0]["run"]["job"] == previous["id"]
    assert api("POST", f"/jobs/{previous['id']}/archive", role="user").status_code == 200
    assert status_rows(api)[0]["run"] is None


@pytest.mark.parametrize("state", ["queued", "running", "succeeded", "failed", "cancelled"])
def test_status_shows_open_bake(api, ready_pack, kiln_cli, state):
    create(api, token="ch_other")
    bake = submit_bake(api)
    api.world.jobs.update(bake["id"], state=state)
    calls = copy.deepcopy(kiln_cli.calls)
    current = {row["pack"]: row for row in status_rows(api)}
    assert current["haneul"]["open_bake"] == (bake["id"] if state in ("queued", "running") else None)
    assert current["other"]["open_bake"] is None
    assert current["haneul"]["run"] is None and current["haneul"]["bake"] is None
    assert kiln_cli.calls == calls == []


def test_status_character_requires_no_stale(api, ready_pack):
    write(api, "identity/ink/selection.json", b"{}")
    write(api, "refs/refs.json", b'{"refs": []}')
    audit, report = run_audit(api)
    assert audit["result"]["ok"] and report["errors"] == []
    pack = detail(api)
    assert pack["stages"]["S5"] == "확정" and pack["stale"] == ["identity/ink/selection.json"]
    current = status_rows(api)[0]
    assert current["character"] == "partial" and current["stale"] == pack["stale"]


@pytest.mark.parametrize("role", ["user", "agent", "runtime"])
def test_status_roles(api, ready_pack, generator, kiln_cli, monkeypatch, role):
    pending = submit(api, pack="haneul")
    api.world.jobs.update(pending["id"], runtime={"child": "private-child", "misses": {"items": 2}})

    def unexpected(*args, **kwargs):
        pytest.fail("진행 상황 조회는 원격 호출·생성을 하지 않아야 합니다")

    monkeypatch.setattr(api.world, "colab_run", unexpected)
    monkeypatch.setattr(api.world, "colab_spawn", unexpected)
    monkeypatch.setattr(api.world.billing, "usage", unexpected)
    monkeypatch.setattr(CommandBackend, "run", unexpected)
    home = api.world.config.home

    def files():
        return {str(p.relative_to(home)): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in home.rglob("*") if p.is_file()}

    before_files, before_jobs, before_seq = files(), api.world.jobs.all(), api.world.events.seq
    response = api("GET", "/pipeline", role=role)
    assert response.status_code == (403 if role == "runtime" else 200), response.text
    if role != "runtime":
        current = response.json()
        assert len(current) == 1 and current[0]["run"] == expected_status_run(api.world.jobs.get(pending["id"]))
        assert current == pipeline.status(api.world)
    assert files() == before_files
    assert api.world.jobs.all() == before_jobs and api.world.events.seq == before_seq
    assert kiln_cli.calls == [] and generator.history() == []


@pytest.mark.parametrize("packs", [[], ["haneul"], ["zebra", "alpha", "haneul"]])
def test_status_reads_each_pack_once(api, monkeypatch, packs):
    created = {pack: create(api, token=f"ch_{pack}") for pack in packs}
    ordered = [created[pack] for pack in sorted(packs)]
    # id 목록 API 도입 뒤에도 기존 팩 목록의 필드와 순서는 유지한다.
    assert api("GET", "/packs").json() == [
        {**{k: view[k] for k in ("id", "name", "token", "version", "stages", "stale")}, "identity_styles": []}
        for view in ordered]
    expected = [{"pack": view["id"], "name": view["name"], "token": view["token"],
                 "version": view["version"], "character": "partial", "stale": [],
                 "bake": None, "open_bake": None, "run": None} for view in ordered]
    calls = []
    original = api.world.packs._view

    def counted_view(meta):
        calls.append(meta["id"])
        return original(meta)

    monkeypatch.setattr(api.world.packs, "_view", counted_view)
    assert status_rows(api) == expected
    assert calls == sorted(packs)


def test_bake_session_binding_survives_completion_and_consume(api, ready_pack, kiln_cli, monkeypatch):
    from world_maker.worker import JobContext
    kiln_cli.fail_name_test = True
    parent = submit(api, pack="haneul", through="bake")
    child = api.world.submit("kiln.bake", {"pack": "haneul"}, "agent")
    api.world.jobs.update(parent["id"], state="running", runtime={
        "pack": "haneul", "step": "bake", "child": child["id"]})
    child = execute(api, child)
    assert child["state"] == "succeeded" and child["result"]["pass"] is False
    sid = child["session_id"]
    ctx = JobContext(api.world, parent["id"], None)
    api.world.idle_stop_after = 0
    def protected():
        assert sid in api.world.bound_sessions()
        assert api.world.monitor.stop_idle() == []
        assert not any(j["kind"] == "session.stop" for j in api.world.jobs.all())
        assert api.world.sessions.get(sid)["state"] == "active"
    # The parent has not observed any running state of its child.
    assert ctx.job.get("session_id") is None
    protected()
    pipeline._consume(ctx, child)
    assert ctx.runtime["child"] is None and ctx.job["session_id"] == sid
    protected()
    original = pipeline._submit
    class Submitted(Exception):
        pass
    def stop_after_submit(ctx, step, kind, params):
        original(ctx, step, kind, params)
        raise Submitted()
    monkeypatch.setattr(pipeline, "_submit", stop_after_submit)
    with pytest.raises(Submitted):
        pipeline._bake(ctx)
    next_child = api.world.jobs.get(ctx.runtime["child"])
    assert next_child["params"]["session_id"] == sid
    assert next_child["params"]["resume"] == child["id"]
    protected()


def test_world_start_makes_home_character(api, generator):
    world = {"id": "w_port", "name": "항구", "genre": "판타지", "lore": "비가 그치지 않는다.", "cast": {}}
    write(api, "_worlds.json", payload({"worlds": [world]}), registry=True)
    job = submit(api, world="w_port")
    assert status_rows(api)[0]["run"]["world"] == "w_port" and status_rows(api)[0]["run"]["slots"] is None
    with workers(api):
        final = done(api, job)
    (_, concept), = generator.history("concept")
    assert concept["slots"] == {"genre": "판타지", "world": "항구", "lore": "비가 그치지 않는다."}
    assert api.world.packs.find_world("w_port")["cast"] == {final["result"]["pack"]: "home"}
