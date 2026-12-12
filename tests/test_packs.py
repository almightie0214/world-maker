from __future__ import annotations

import hashlib
import json
from queue import Empty

import pytest

from test_factory import CANON, COVERAGE, EVALS, ITEMS
from world_maker.kinds.factory import pack_version
from world_maker.packs import PackError


CONCEPT = {"name": "하늘", "identity": "배를 안내하는 등대지기", "place": "바닷가 등대",
           "seeds": ["꼼꼼함", "침착함"], "slots": {"genre": "일상", "world": "어촌 마을"}}


PORT = {"id": "w_port", "name": "항구", "genre": "판타지", "lore": "비가 그치지 않는다.", "cast": {}}


def payload(value):
    return json.dumps(value, ensure_ascii=False).encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def create(api, **fields):
    response = api("POST", "/packs", json={"concept": CONCEPT, "token": "ch_haneul", **fields})
    assert response.status_code == 201, response.text
    return response.json()


def detail(api, pack="haneul"):
    response = api("GET", f"/packs/{pack}")
    assert response.status_code == 200, response.text
    return response.json()


def write(api, path, data, *, registry=False, **params):
    url = f"/pack-registry/{path}" if registry else f"/packs/haneul/files/{path}"
    current = api("GET", url)
    assert current.status_code in (200, 404), current.text
    response = api("PUT", url, content=data, params=params,
                   headers={"X-Sha256": sha(data), "X-Base-Sha256": current.headers.get("X-Sha256", "")})
    assert response.status_code == 200, response.text
    return response.json()


def generate_job(api, drafts, inputs=None, *, target="canon", pack="haneul", state="succeeded"):
    job = api.world.jobs.create("factory.generate", {"pack": pack, "target": target, "mode": "semi"},
                                "agent", None, conditions={"inputs": inputs or {}, "target": target,
                                                            "mode": "semi"})
    outputs = []
    for name, data in drafts.items():
        path = api.world.config.outputs_dir / job["id"] / "files" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        outputs.append({"name": name, "sha256": sha(data), "bytes": len(data)})
    return api.world.jobs.update(job["id"], state=state, outputs=outputs, result={"drafts": list(drafts)})


def complete_sources(api):
    create(api)
    sources = {"canon.md": "# 하늘\n바닷가 등대지기".encode("utf-8"), "canon.json": payload(CANON),
               "dataset/coverage.json": payload(COVERAGE),
               "dataset/items.jsonl": b"\n".join(payload(i) for i in ITEMS),
               "dataset/eval.jsonl": b"\n".join(payload(e) for e in EVALS),
               "dataset/scoring-groups.json": payload({"등대": ["등대"]})}
    for path, data in sources.items():
        write(api, path, data)
    write(api, "_tags.json", payload({"axes": {"상대": ["손님", "아이"]}}), registry=True)
    write(api, "_boundary.json", payload({"skeletons": [{"id": "sk-01"}]}), registry=True)
    return sources


def test_create_pack(api):
    created = create(api)
    assert created["id"] == "haneul" and created["token"] == "ch_haneul" and created["name"] == "하늘"
    meta = detail(api)
    assert meta["stages"] == {"S1": "확정", "S2": "미시작", "S3": "미시작", "S4": "미시작",
                              "S5": "미시작"}
    assert meta["stale"] == []
    assert "builds" not in meta and "last_build" not in meta
    assert meta["version"] == pack_version(meta["files"])
    record = meta["files"]["concept.json"]
    raw = api("GET", "/packs/haneul/files/concept.json")
    assert raw.json() == CONCEPT and raw.headers["X-Sha256"] == record["sha256"] == sha(raw.content)
    assert record["bytes"] == len(raw.content) and record["mode"] == "manual"
    assert record["from_job"] is None and record["edited"] is False and record["based_on"] == {}
    assert record["by"] == "agent" and record["at"]
    assert api("GET", "/packs").json() == [{**{k: meta[k] for k in ("id", "name", "token", "version", "stages", "stale")},
                                           "identity_styles": []}]
    assert api("POST", "/packs", json={"concept": CONCEPT, "token": "ch_haneul"}).status_code == 409
    for bad_concept in ({"name": "하늘"}, {**CONCEPT, "seeds": ["하나"]}, {**CONCEPT, "place": 3}):
        assert api("POST", "/packs", json={"concept": bad_concept, "token": "ch_new"}).status_code == 400
    for token in ("haneul", "ch_IA", "ch_ab", "ch_abcdefg"):
        assert api("POST", "/packs", json={"concept": CONCEPT, "token": token}).status_code == 400
    assert api("GET", "/packs", role="runtime").status_code == 403
    assert api("POST", "/packs", json={"concept": CONCEPT, "token": "ch_new", "mode": "auto"}).status_code == 400


@pytest.mark.parametrize("populated", [False, True])
def test_pack_has_no_confirmation_record(api, populated):
    sources = complete_sources(api) if populated else None
    if not populated:
        create(api)
    root = api.world.config.packs_dir / "haneul"

    def check_view():
        meta = detail(api)
        assert "builds" not in meta and "last_build" not in meta
        assert set(meta["stages"]) == {"S1", "S2", "S3", "S4", "S5"}
        listing = api("GET", "/packs")
        assert listing.status_code == 200, listing.text
        assert listing.json()[0]["stages"] == meta["stages"]
        assert "builds" not in json.loads((root / "pack.json").read_bytes())
        return meta

    if not populated:
        assert check_view()["stages"]["S5"] == "미시작"
        return
    assert check_view()["stages"]["S5"] == "진행 중"
    submitted = api("POST", "/jobs", json={"kind": "factory.audit", "params": {"pack": "haneul"}})
    assert submitted.status_code == 202, submitted.text
    api.run_all()
    audit = api.world.jobs.get(submitted.json()["id"])
    assert audit["state"] == "succeeded" and audit["result"]["ok"] is True, audit
    assert check_view()["stages"]["S5"] == "확정"
    write(api, "canon.md", sources["canon.md"] + b"\nchanged")
    assert check_view()["stages"]["S5"] == "재실행 필요"


def test_put_checks(api):
    create(api)
    original = b"# original"
    write(api, "canon.md", original)
    assert detail(api)["stages"]["S2"] == "진행 중"
    root = api.world.config.packs_dir / "haneul"
    before = (root / "pack.json").read_bytes()
    cases = [
        ("canon.md", {"X-Sha256": "0" * 64, "X-Base-Sha256": sha(original)}, {}, 422),
        ("canon.md", {"X-Sha256": sha(b"new"), "X-Base-Sha256": "0" * 64}, {}, 409),
        ("canon.md", {"X-Sha256": sha(b"new")}, {}, 400),
        ("canon.md", {"X-Base-Sha256": sha(original)}, {}, 400),
        ("canon.md", {"X-Sha256": sha(b"new"), "X-Base-Sha256": sha(original)}, {"mode": "auto"}, 400),
        ("notes.txt", {"X-Sha256": sha(b"new"), "X-Base-Sha256": ""}, {}, 400),
    ]
    for path, headers, params, status in cases:
        response = api("PUT", f"/packs/haneul/files/{path}", content=b"new", headers=headers, params=params)
        assert response.status_code == status, response.text
        assert (root / "canon.md").read_bytes() == original
        assert (root / "pack.json").read_bytes() == before
    assert not (root / "notes.txt").exists()
    write(api, "identity/ink-1/selection.json", payload({"checkpoint": "chosen"}))
    assert "identity/ink-1/selection.json" in detail(api)["files"]


def test_semi_from_job(api):
    create(api)
    inputs = {"concept.json": detail(api)["files"]["concept.json"]["sha256"]}
    draft = b"# generated canon"
    job = generate_job(api, {"canon.md": draft}, inputs)
    meta = write(api, "canon.md", draft, mode="semi", from_job=job["id"])
    record = meta["files"]["canon.md"]
    assert record["mode"] == "semi" and record["from_job"] == job["id"]
    assert record["edited"] is False and record["based_on"] == inputs
    record = write(api, "canon.md", draft + b" edited", mode="semi", from_job=job["id"])["files"]["canon.md"]
    assert record["edited"] is True and record["based_on"] == inputs
    # 같은 작업이 함께 만든 윗단계 초안을 근거로 삼는다.
    together = generate_job(api, {"dataset/eval.jsonl": b"eval", "dataset/scoring-groups.json": b"{}"},
                            {"canon.md": sha(draft)}, target="eval")
    rec = write(api, "dataset/scoring-groups.json", b"{}", mode="semi", from_job=together["id"])["files"]["dataset/scoring-groups.json"]
    assert rec["based_on"] == {"dataset/eval.jsonl": sha(b"eval")}
    for bad_job in (generate_job(api, {"canon.md": draft}, inputs, pack="other"),
                    generate_job(api, {"canon.md": draft}, inputs, state="failed"),
                    generate_job(api, {"canon.json": b"{}"}, inputs)):
        response = api("PUT", "/packs/haneul/files/canon.md", params={"mode": "semi", "from_job": bad_job["id"]},
                       content=draft, headers={"X-Sha256": sha(draft), "X-Base-Sha256": sha(draft + b" edited")})
        assert response.status_code == 400, response.text
    candidates = [{"concept": CONCEPT, "token": "ch_new"}]
    concept_job = generate_job(api, {"concepts.json": payload(candidates)}, target="concept", pack=None)
    exact = create(api, token="ch_new", mode="semi", from_job=concept_job["id"])
    assert exact["files"]["concept.json"]["edited"] is False
    edited = create(api, token="ch_next", concept={**CONCEPT, "identity": "고친 정체성"}, mode="semi",
                    from_job=concept_job["id"])
    assert edited["files"]["concept.json"]["edited"] is True


def test_semi_target_changed_since_job(api):
    create(api)
    original, edited, draft = b"original\n", b"human edit\n", b"original\ngenerated\n"
    write(api, "dataset/items.jsonl", original)
    job = generate_job(api, {"dataset/items.jsonl": draft}, {"dataset/items.jsonl": sha(original)}, target="items")
    write(api, "dataset/items.jsonl", edited)
    before = detail(api)
    response = api("PUT", "/packs/haneul/files/dataset/items.jsonl", params={"mode": "semi", "from_job": job["id"]},
                   content=draft, headers={"X-Sha256": sha(draft), "X-Base-Sha256": sha(edited)})
    assert response.status_code == 409, response.text
    assert api("GET", "/packs/haneul/files/dataset/items.jsonl").content == edited
    assert detail(api) == before


def test_stale_chain(api):
    sources = complete_sources(api)
    before = detail(api)
    assert before["stale"] == []
    write(api, "canon.md", sources["canon.md"] + b"\nnew")
    expected = {"dataset/coverage.json", "dataset/items.jsonl", "dataset/eval.jsonl", "dataset/scoring-groups.json"}
    after = detail(api)
    assert set(after["stale"]) == expected
    assert after["stages"]["S1"] == after["stages"]["S2"] == "확정"
    assert after["stages"]["S5"] == "재실행 필요"
    disk = json.loads((api.world.config.packs_dir / "haneul/pack.json").read_bytes())
    assert "stages" not in disk and "stale" not in disk
    for path in expected:
        assert disk["files"][path] == before["files"][path]
    assert api("GET", "/packs").json()[0]["stale"] == after["stale"]


def test_stale_old_draft(api):
    create(api)
    write(api, "canon.md", b"old")
    write(api, "canon.json", payload(CANON))
    old_inputs = {p: f["sha256"] for p, f in detail(api)["files"].items() if p.startswith("canon.")}
    draft = payload(COVERAGE)
    job = generate_job(api, {"dataset/coverage.json": draft}, old_inputs, target="coverage")
    write(api, "canon.md", b"new")
    adopted = write(api, "dataset/coverage.json", draft, mode="semi", from_job=job["id"])
    assert adopted["files"]["dataset/coverage.json"]["based_on"] == old_inputs
    assert "dataset/coverage.json" in adopted["stale"]
    # 윗단계가 나중에 생긴 원본도 다시 만들어야 한다.
    write(api, "identity/ink/selection.json", b"{}")
    assert "identity/ink/selection.json" not in detail(api)["stale"]
    write(api, "refs/refs.json", b'{"refs": []}')
    assert "identity/ink/selection.json" in detail(api)["stale"]


@pytest.mark.parametrize("changed", ["canon.md", "_tags.json", "_boundary.json"])
def test_s5_needs_current_audit(api, changed):
    sources = complete_sources(api)
    assert detail(api)["stages"]["S5"] == "진행 중"
    submitted = api("POST", "/jobs", json={"kind": "factory.audit", "params": {"pack": "haneul"}})
    assert submitted.status_code == 202, submitted.text
    api.run_all()
    job = api.world.jobs.get(submitted.json()["id"])
    assert job["state"] == "succeeded" and job["result"]["ok"] is True, job
    audited = detail(api)
    assert audited["stages"]["S5"] == "확정"
    assert audited["last_audit"] == {"job": job["id"], **job["result"]}
    if changed == "canon.md":
        write(api, changed, sources[changed] + b"\nchanged")
    elif changed == "_tags.json":
        write(api, changed, payload({"axes": {"상대": ["손님", "아이", "친구"]}}), registry=True)
    else:
        write(api, changed, payload({"skeletons": [{"id": "sk-01"}, {"id": "sk-02"}]}), registry=True)
    assert detail(api)["stages"]["S5"] != "확정"


@pytest.mark.parametrize("role", ["agent", "user"])
def test_registry_roles(api, role):
    for name, value, invalid in (("_tags.json", {"axes": {"상대": ["손님"]}}, {"axes": {"상대": "손님"}}),
                                 ("_boundary.json", {"skeletons": [{"id": "sk-01", "text": "거절"}]},
                                  {"skeletons": [{"text": "이름 없음"}]}),
                                 ("_worlds.json", {"worlds": [PORT]}, {"worlds": [PORT, dict(PORT, id="w_two")]})):
        url, data = f"/pack-registry/{name}", payload(value)
        sub = api.world.events.subscribe()
        try:
            response = api("PUT", url, role=role, content=data,
                           headers={"X-Sha256": sha(data), "X-Base-Sha256": ""})
            assert response.status_code == 200, response.text
            event = sub.get(timeout=1)
            assert event["type"] == "registry" and event["name"] == name
        finally:
            sub.close()
        fetched = api("GET", url, role=role)
        assert fetched.content == data and fetched.headers["X-Sha256"] == sha(data)
        for body, headers, status in (
            (payload(invalid), {"X-Sha256": sha(payload(invalid)), "X-Base-Sha256": sha(data)}, 400),
            (data + b" ", {"X-Sha256": sha(data + b" "), "X-Base-Sha256": ""}, 409),
            (data, {"X-Sha256": "0" * 64, "X-Base-Sha256": sha(data)}, 422),
        ):
            rejected = api("PUT", url, role=role, content=body, headers=headers)
            assert rejected.status_code == status, rejected.text
            assert api("GET", url, role=role).content == data
        assert api("GET", url, role="runtime").status_code == 403
        assert api("PUT", url, role="runtime", content=data,
                   headers={"X-Sha256": sha(data), "X-Base-Sha256": sha(data)}).status_code == 403


def test_pack_event(api):
    sub = api.world.events.subscribe()
    try:
        create(api)
        event = sub.get(timeout=1)
        assert event["type"] == "pack" and event["id"] == "haneul"
        write(api, "canon.md", b"canon")
        event = sub.get(timeout=1)
        assert event["type"] == "pack" and event["id"] == "haneul"
        disk = json.loads((api.world.config.packs_dir / "haneul/pack.json").read_bytes())
        assert disk["files"]["canon.md"]["sha256"] == sha(b"canon")
    finally:
        sub.close()


def run_files(pack_version, run="job_20260102030405_a1b2c3", at="2026-01-02T03:04:05+00:00",
              *, verified=True, passed=True):
    meta = {"run": run, "job": run, "at": at, "pack": "haneul", "pack_version": pack_version,
            "dataset_version": "012345abcdef", "model": "Qwen/Qwen3-8B",
            "gpu": "A100", "verified": verified, "pass": passed, "train": {"epochs": 8},
            "round": 1, "resumed_from": None}
    results = {"kiln_run": {"dataset_version": meta["dataset_version"]}, "items": []}
    # meta가 먼저 들어 있어도 저장 순서는 마지막이어야 한다.
    return {"meta.json": payload(meta), "results.json": payload(results),
            "scoring-groups.json": payload({"등대": ["등대"]}),
            "integrity.json": payload({"problems": [], "warnings": []}), "report.md": b"# report\n"}


@pytest.mark.parametrize(("verified", "passed"), [(True, True), (True, False), (False, None)])
def test_record_run_shows_in_pack_detail(api, tmp_path, monkeypatch, verified, passed):
    complete_sources(api)
    before = detail(api)
    assert before["runs"] == [] and before["last_run"] is None
    root = api.world.config.packs_dir / "haneul"
    original = (root / "pack.json").read_bytes()
    listing = api("GET", "/packs").json()
    files = run_files(before["version"], verified=verified, passed=passed)
    meta = json.loads(files["meta.json"])
    run = meta["run"]
    adapter = tmp_path / "adapter.tar"
    adapter.write_bytes(b"adapter bytes")
    stored = root / "runs" / run
    from world_maker import packs
    real_write = packs.atomic_write
    writes = []

    def observe(path, data):
        assert path.parent == stored
        if path.name == "meta.json":
            assert api.world.packs.get("haneul")["runs"] == []
            assert api.world.packs.previous_runs("haneul") == []
            assert (stored / "adapter.tar").read_bytes() == b"adapter bytes"
            for name, expected in files.items():
                if name != "meta.json":
                    assert (stored / name).read_bytes() == expected
        real_write(path, data)
        writes.append(path.name)

    sub = api.world.events.subscribe()
    try:
        with monkeypatch.context() as patch:
            patch.setattr(packs, "atomic_write", observe)
            api.world.packs.record_run("haneul", run, files, adapter)
        assert writes[-1] == "meta.json"
        event = sub.get(timeout=1)
        assert event["type"] == "pack" and event["id"] == "haneul"
        assert not adapter.exists()
        for name, data in files.items():
            assert (stored / name).read_bytes() == data
        summary = {k: meta[k] for k in ("run", "job", "at", "pack_version", "dataset_version",
                                       "model", "gpu", "verified", "pass", "round", "resumed_from")}
        after = detail(api)
        assert after["runs"] == [summary] and after["last_run"] == summary
        assert {k: after[k] for k in before if k not in ("runs", "last_run")} == {
            k: before[k] for k in before if k not in ("runs", "last_run")}
        assert (root / "pack.json").read_bytes() == original
        assert api("GET", "/packs").json() == listing
        assert api.world.packs.previous_runs("haneul") == [
            {"run": run, "dataset_version": meta["dataset_version"], "results": json.loads(files["results.json"])}]
        # 어댑터 원본이 이미 이동돼 없어도 완료한 런의 재호출은 멱등이다.
        api.world.packs.record_run("haneul", run, files, adapter)
        assert detail(api) == after
        with pytest.raises(Empty):
            sub.get(timeout=0)
    finally:
        sub.close()
    # 등록 순서나 디렉터리 이름 대신 at 순서로 반환한다.
    earlier = run_files(before["version"], "job_20260103030405_abcdef", "2026-01-02T04:04:05+02:00")
    earlier_meta = json.loads(earlier["meta.json"])
    adapter.write_bytes(b"earlier adapter")
    api.world.packs.record_run("haneul", earlier_meta["run"], earlier, adapter)
    assert [r["run"] for r in detail(api)["runs"]] == [earlier_meta["run"], run]
    assert detail(api)["last_run"] == summary
    assert [r["run"] for r in api.world.packs.previous_runs("haneul")] == [earlier_meta["run"], run]


def test_run_without_meta_is_not_listed(api, tmp_path, monkeypatch):
    before = create(api)
    files = run_files(before["version"])
    run = json.loads(files["meta.json"])["run"]
    root = api.world.config.packs_dir / "haneul"
    stored = root / "runs" / run
    adapter = tmp_path / "adapter.tar"
    adapter.write_bytes(b"adapter")
    from world_maker import packs
    real_write = packs.atomic_write
    sub = api.world.events.subscribe()

    def fail_meta(path, data):
        if path.name == "meta.json":
            raise OSError("meta publication failed")
        real_write(path, data)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(packs, "atomic_write", fail_meta)
            with pytest.raises(OSError, match="meta publication failed"):
                api.world.packs.record_run("haneul", run, files, adapter)
        assert (stored / "results.json").is_file() and (stored / "adapter.tar").read_bytes() == b"adapter"
        assert not (stored / "meta.json").exists() and not adapter.exists()
        assert detail(api)["runs"] == [] and detail(api)["last_run"] is None
        assert api.world.packs.previous_runs("haneul") == []
        with pytest.raises(Empty):
            sub.get(timeout=0)
        # 메타 게시가 실패한 뒤에는 이미 옮긴 어댑터를 재사용해 완성한다.
        api.world.packs.record_run("haneul", run, files, adapter)
        assert detail(api)["last_run"]["run"] == run
        assert sub.get(timeout=1)["type"] == "pack"
    finally:
        sub.close()


def test_run_adapter_path(api, tmp_path):
    before = create(api)
    files = run_files(before["version"])
    meta = json.loads(files["meta.json"])
    run = meta["run"]
    root = api.world.config.packs_dir / "haneul"
    adapter = tmp_path / "adapter.tar"
    adapter.write_bytes(b"adapter bytes")
    api.world.packs.record_run("haneul", run, files, adapter)
    expected = root / "runs" / run / "adapter.tar"
    snapshot = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert api.world.packs.run_meta("haneul", run) == meta
    assert api.world.packs.run_adapter("haneul", run) == expected
    assert expected.read_bytes() == b"adapter bytes"

    missing = "job_20260102030406_abcdef"
    partial = root / "runs" / missing
    partial.mkdir()
    (partial / "adapter.tar").write_bytes(b"unfinished adapter")
    for pack, candidate, status in (("haneul", missing, 404), ("other", run, 404)):
        for read in (api.world.packs.run_meta, api.world.packs.run_adapter):
            with pytest.raises(PackError) as rejected:
                read(pack, candidate)
            assert rejected.value.status == status
    for bad in (None, 1, "", "../escape", "a/b", "a\\b", "C:escape", "/escape",
                "job_20260102030405_ABCDEF", "job_20260102030405_abcdef\n",
                "job_２０２６０１０２０３０４０５_abcdef"):
        for read in (api.world.packs.run_meta, api.world.packs.run_adapter):
            with pytest.raises(PackError) as rejected:
                read("haneul", bad)
            assert rejected.value.status == 400
    assert {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()} == {
        **snapshot, str((partial / "adapter.tar").relative_to(root)): b"unfinished adapter"}


def test_dataset_build_rejects_changed_pack(api):
    before = create(api)
    write(api, "canon.md", b"changed")
    current = detail(api)
    assert current["version"] != before["version"]
    root = api.world.config.packs_dir / "haneul"
    original = (root / "pack.json").read_bytes()
    files = {"train.jsonl": b'{"messages": []}\n', "manifest.json": b"{}"}
    with pytest.raises(PackError) as rejected:
        api.world.packs.write_dataset_build("haneul", before["version"], "012345abcdef", files)
    assert rejected.value.status == 409
    assert not (root / "dataset-build").exists()
    api.world.packs.write_dataset_build("haneul", current["version"], "012345abcdef", files)
    for name, data in files.items():
        assert (root / "dataset-build" / "012345abcdef" / name).read_bytes() == data
    assert (root / "pack.json").read_bytes() == original
    assert detail(api) == current


def test_preference_build_checks_pack_version_and_preserves_versions(api):
    before = create(api)
    write(api, "canon.md", b"changed")
    current = detail(api)
    root = api.world.packs.path("haneul")
    original = (root / "pack.json").read_bytes()
    files = {"dpo.jsonl": b'{"prompt":"Q","chosen":"A","rejected":"B"}\n', "manifest.json": b'{"run":1}'}
    with pytest.raises(PackError) as rejected:
        api.world.packs.write_preference_build("haneul", before["version"], "012345abcdef", "123456abcdef", files)
    assert rejected.value.status == 409 and not (root / "dataset-build").exists()
    second = {"dpo.jsonl": b'{"prompt":"Q","chosen":"C","rejected":"D"}\n', "manifest.json": b'{"run":2}'}
    for version, contents in (("123456abcdef", files), ("234567abcdef", second)):
        api.world.packs.write_preference_build("haneul", current["version"], "012345abcdef", version, contents)
    for version, contents in (("123456abcdef", files), ("234567abcdef", second)):
        for name, data in contents.items():
            assert (root / "dataset-build/012345abcdef/preferences" / version / name).read_bytes() == data
    assert (root / "pack.json").read_bytes() == original and detail(api) == current


@pytest.mark.parametrize("field", ["dataset", "preference"])
@pytest.mark.parametrize("bad", [None, 1, "", "../escape", "ABCDEF012345", "012345abcdef\n", "012345abcde"])
def test_preference_build_versions_are_confined(api, field, bad):
    before = create(api)
    with pytest.raises(PackError) as rejected:
        api.world.packs.write_preference_build("haneul", before["version"],
            bad if field == "dataset" else "012345abcdef", bad if field == "preference" else "123456abcdef",
            {"dpo.jsonl": b"data", "manifest.json": b"{}"})
    assert rejected.value.status == 400
    assert not (api.world.packs.path("haneul") / "dataset-build").exists()


@pytest.mark.parametrize("name", ["train.jsonl", "../dpo.jsonl", "nested/manifest.json", "pack.json"])
def test_preference_build_rejects_other_files_before_writing(api, name):
    before = create(api)
    with pytest.raises(PackError) as rejected:
        api.world.packs.write_preference_build("haneul", before["version"], "012345abcdef", "123456abcdef",
            {"dpo.jsonl": b"data", name: b"bad"})
    assert rejected.value.status == 400
    assert not (api.world.packs.path("haneul") / "dataset-build").exists()


@pytest.mark.parametrize("bad", ["../escape", "a/b", "a\\b", "C:escape", "/escape", "",
                                  "job_20260102030405_ABCDEF", "job_20260102030405_abcdef\n",
                                  "job_２０２６０１０２０３０４０５_abcdef", "notes.txt"])
def test_run_and_build_names_are_confined(api, tmp_path, bad):
    before = create(api)
    root = api.world.config.packs_dir / "haneul"
    adapter = tmp_path / "adapter.tar"
    adapter.write_bytes(b"adapter")
    files = run_files(before["version"])
    run = json.loads(files["meta.json"])["run"]
    snapshot = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    operations = [
        lambda: api.world.packs.record_run("haneul", bad, files, adapter),
        lambda: api.world.packs.record_run("haneul", run, {**files, bad: b"bad"}, adapter),
        lambda: api.world.packs.write_dataset_build("haneul", before["version"], bad, {"train.jsonl": b"x"}),
        lambda: api.world.packs.write_dataset_build("haneul", before["version"], "012345abcdef",
                                                    {"train.jsonl": b"x", bad: b"bad"}),
    ]
    for operation in operations:
        with pytest.raises(PackError) as rejected:
            operation()
        assert rejected.value.status == 400
        assert {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()} == snapshot
        assert not (root / "runs").exists() and not (root / "dataset-build").exists()
        assert adapter.read_bytes() == b"adapter"


def test_world_cast_home_once_cameo_many(api):
    create(api)
    url = "/pack-registry/_worlds.json"

    def put(*worlds):
        data, current = payload({"worlds": list(worlds)}), api("GET", url)
        return api("PUT", url, content=data, headers={
            "X-Sha256": sha(data), "X-Base-Sha256": current.headers.get("X-Sha256", "")}).status_code

    home = dict(PORT, cast={"haneul": "home"})
    other = dict(PORT, id="w_hill", name="언덕")
    assert put(home, dict(other, cast={"haneul": "cameo"})) == 200
    for bad in (dict(other, cast={"haneul": "home"}),   # 소속은 한 세계뿐
                dict(other, cast={"nopack": "cameo"}),  # 없는 팩
                dict(other, cast={"haneul": "guest"}),  # 모르는 역할
                dict(other, id="W bad")):
        assert put(home, bad) == 400
    assert api.world.packs.find_world("w_port")["cast"] == {"haneul": "home"}
