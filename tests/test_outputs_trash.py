from __future__ import annotations

import json
from datetime import datetime

import pytest

from conftest import Api, make_world
from world_maker import core, store
from world_maker.kinds import gen


def generate(api, kind="gen.image", count=2):
    api.add_session()
    if kind == "gen.image":
        params = {"graph": {str(i): {"class_type": "SaveImage", "inputs": {
            "filename_prefix": f"wm/result{i}"}} for i in range(count)}}
    else:
        params = {"workflow": "krea-txt2img", "axis": "seed", "arms": [1, 2]}
    response = api("POST", "/jobs", role="user", json={"kind": kind, "params": params})
    assert response.status_code == 202, response.text
    api.run_all()
    job = api("GET", f"/jobs/{response.json()['id']}").json()
    assert job["state"] == "succeeded", job["error"]
    assert len(job["outputs"]) == count
    return job


def pair(job, index=0):
    return {"job": job["id"], "name": job["outputs"][index]["name"]}


def change(api, action, items, role="agent"):
    return api("POST", f"/outputs/{action}", role=role, json={"items": items})


def output_path(config, item):
    return config.outputs_dir / item["job"] / "files" / item["name"]


def records(api):
    return ({p.name: p.read_bytes() for p in api.world.config.jobs_dir.glob("*.json")},
            api.world.jobs.all())


@pytest.mark.parametrize("archived", [False, True])
@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled"])
@pytest.mark.parametrize("kind", ["gen.image", "gen.ab"])
def test_trash_hides_and_restores(api, config, archived, state, kind):
    job = generate(api, kind)
    api.world.jobs.update(job["id"], state=state)
    if archived:
        assert api("POST", f"/jobs/{job['id']}/archive", role="user").status_code == 200
    item = pair(job)
    url = f"/jobs/{job['id']}/outputs/{item['name']}"
    data = api("GET", url).content
    assert api("GET", f"/jobs/{job['id']}/trash/{item['name']}").status_code == 404
    assert change(api, "trash", [item]).json() == {"trashed": 1}
    visible = api("GET", f"/jobs/{job['id']}").json()
    assert visible["outputs"] == job["outputs"][1:]
    assert api("GET", url).status_code == 404
    assert api("GET", f"/jobs/{job['id']}/trash/{item['name']}").content == data
    assert output_path(config, item).read_bytes() == data
    [entry] = api("GET", "/trash").json()
    assert entry["job"]["id"] == job["id"]
    assert entry["job"]["outputs"] == job["outputs"][1:]
    assert "runtime" not in entry["job"] and "plan" not in entry["job"]
    assert datetime.fromisoformat(entry["output"]["trashed_at"])
    listed = api("GET", f"/jobs?archived={str(archived).lower()}").json()
    assert listed[0]["outputs"] == job["outputs"][1:]
    assert change(api, "restore", [item]).json() == {"restored": 1}
    assert api("GET", f"/jobs/{job['id']}").json()["outputs"] == job["outputs"]
    assert api("GET", "/trash").json() == []
    assert api("GET", url).status_code == 200
    assert api("GET", url).content == data


def test_trash_batch_is_all_or_nothing(api):
    one, two = generate(api), generate(api, count=1)
    items = [pair(one), pair(one, 1), pair(two)]
    assert change(api, "trash", items).json() == {"trashed": 3}
    assert len(api("GET", "/trash").json()) == 3
    assert change(api, "restore", items).json() == {"restored": 3}
    running = api.world.jobs.create("gen.image", {}, "agent", None)
    api.world.jobs.update(running["id"], state="running", outputs=one["outputs"])
    factory = api.world.jobs.create("factory.generate", {}, "agent", None)
    api.world.jobs.update(factory["id"], state="succeeded", outputs=one["outputs"])
    assert change(api, "trash", [pair(two)]).status_code == 200
    invalid = [
        [items[0], {"job": "job_missing", "name": items[0]["name"]}],
        [items[0], {"job": running["id"], "name": items[0]["name"]}],
        [items[0], {"job": factory["id"], "name": items[0]["name"]}],
        [items[0], {"job": one["id"], "name": "missing.png"}],
        [items[0], pair(two)], [items[0], items[0]], [], [items[0]] * 1001,
        None, {}, [items[0], {}], [items[0], {"job": [], "name": "x"}],
        [items[0], {"job": one["id"], "name": 1}], [items[0], None],
    ]
    for batch in invalid:
        before = records(api)
        response = change(api, "trash", batch)
        assert response.status_code == 400, (batch, response.text)
        assert records(api) == before
    before = records(api)
    assert change(api, "restore", [pair(two), items[0]]).status_code == 400
    assert records(api) == before
    # 읽는 순서는 trashed_at 최신순이다.
    api.world.jobs.update(two["id"], outputs=[{**two["outputs"][0], "trashed_at": "2000-01-01T00:00:00+00:00"}])
    assert change(api, "trash", [items[0]]).status_code == 200
    assert [e["job"]["id"] for e in api("GET", "/trash").json()] == [one["id"], two["id"]]


@pytest.mark.parametrize("role", ["user", "agent", "runtime"])
def test_trash_roles(api, role):
    job = generate(api)
    item = pair(job)
    before = records(api)
    response = change(api, "trash", [item], role)
    assert response.status_code == (403 if role == "runtime" else 200)
    if role == "runtime":
        assert records(api) == before
        assert change(api, "trash", [item], "user").status_code == 200
    before = records(api)
    response = change(api, "restore", [item], role)
    assert response.status_code == (403 if role == "runtime" else 200)
    if role == "runtime":
        assert records(api) == before
    else:
        assert change(api, "trash", [item], role).status_code == 200
    assert api("GET", "/trash", role=role).status_code == 200
    before = records(api)
    response = api("POST", "/trash/empty", role=role)
    assert response.status_code == (403 if role == "runtime" else 200)
    if role == "runtime":
        assert records(api) == before
    else:
        assert response.json() == {"deleted": 1}
    # HTTP를 우회한 호출에도 World의 같은 역할 규칙이 적용된다.
    for operation, args in [(api.world.trash_outputs, ([item],)),
                            (api.world.restore_outputs, ([item],)),
                            (api.world.empty_trash, ())]:
        with pytest.raises(PermissionError):
            operation(*args, "runtime")


def test_empty_purges_file_and_records(api, config):
    jobs = [generate(api), generate(api, "gen.ab")]
    items = [pair(job) for job in jobs]
    logs = {job["id"]: api.world.jobs.log_path(job["id"]).read_bytes() for job in jobs}
    other_files = {job["id"]: output_path(config, pair(job, 1)).read_bytes() for job in jobs}
    assert change(api, "trash", items).json() == {"trashed": 2}
    assert api("POST", "/trash/empty").json() == {"deleted": 2}
    for job, item in zip(jobs, items):
        assert not output_path(config, item).exists()
        saved = api.world.jobs.get(job["id"])
        expected = [job["outputs"][1]]
        assert saved["outputs"] == expected
        if job["kind"] == "gen.image":
            assert saved["result"]["outputs"] == [job["outputs"][1]["name"]]
        else:
            assert saved["result"]["arms"][0]["outputs"] == []
            assert saved["result"]["arms"][1] == job["result"]["arms"][1]
        manifest = json.loads((config.outputs_dir / job["id"] / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["outputs"] == expected
        assert api.world.jobs.log_path(job["id"]).read_bytes() == logs[job["id"]]
        assert output_path(config, pair(job, 1)).read_bytes() == other_files[job["id"]]
    assert api("GET", "/trash").json() == []
    before = records(api)
    assert change(api, "restore", items).status_code == 400
    assert records(api) == before
    assert api("POST", "/trash/empty").json() == {"deleted": 0}


@pytest.mark.parametrize("stage", ["mark", "ledger", "file", "manifest", "record"])
def test_interrupted_empty_cannot_restore(api, config, colab, monkeypatch, stage):
    job = generate(api)
    item = pair(job)
    assert change(api, "trash", [item]).status_code == 200
    before = records(api)
    real_store_write, real_write, real_ledger_write = store.atomic_write, core.atomic_write, gen.atomic_write
    real_unlink = type(output_path(config, item)).unlink
    reached = []

    def fail_store(path, data):
        rec = json.loads(data)
        should_fail = (stage == "mark" and any(o.get("purging") for o in rec["outputs"]) or
                       stage == "record" and item["name"] not in {o["name"] for o in rec["outputs"]})
        if should_fail:
            reached.append(stage)
            raise store.RecordError("injected record failure")
        return real_store_write(path, data)

    def fail_manifest(path, data):
        if stage == "manifest" and path.name == "manifest.json":
            assert not output_path(config, item).exists()  # 반드시 삭제 뒤 실패해야 한다.
            reached.append(stage)
            raise OSError("injected manifest failure")
        return real_write(path, data)

    def fail_ledger(path, data):
        if stage == "ledger" and path.name == "serial.json":
            reached.append(stage)
            raise OSError("injected ledger failure")
        return real_ledger_write(path, data)

    def fail_unlink(path, *args, **kwargs):
        if stage == "file" and path == output_path(config, item):
            reached.append(stage)
            raise PermissionError("injected unlink failure")
        return real_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(store, "atomic_write", fail_store)
        patch.setattr(core, "atomic_write", fail_manifest)
        patch.setattr(gen, "atomic_write", fail_ledger)
        patch.setattr(type(output_path(config, item)), "unlink", fail_unlink)
        # 대장 단계에서도 실제 쓰기가 일어나도록 기존 대장을 없앤다.
        if stage == "ledger":
            (config.outputs_dir / "serial.json").unlink()
        response = api("POST", "/trash/empty")
        assert response.status_code == 500, response.text
        assert reached == [stage]
    restarted = Api(make_world(config, colab))
    [entry] = restarted("GET", "/trash").json()
    assert entry["output"]["name"] == item["name"]
    if stage == "mark":
        assert records(api) == before
        assert "purging" not in entry["output"]
        assert output_path(config, item).is_file()
        assert change(restarted, "restore", [item]).status_code == 200
    else:
        assert entry["output"]["purging"] is True
        assert output_path(config, item).exists() == (stage in ("ledger", "file"))
        before_restore = records(restarted)
        assert change(restarted, "restore", [item]).status_code == 400
        assert records(restarted) == before_restore
        assert restarted("GET", f"/jobs/{job['id']}").json()["outputs"] == job["outputs"][1:]
        assert restarted("POST", "/trash/empty").json() == {"deleted": 1}
        assert restarted("GET", "/trash").json() == []
        assert not output_path(config, item).exists()
        assert restarted.world.jobs.get(job["id"])["result"]["outputs"] == [job["outputs"][1]["name"]]
        manifest = json.loads((config.outputs_dir / job["id"] / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["outputs"] == job["outputs"][1:]


def test_restore_rejects_missing_file(api, config):
    job = generate(api)
    items = [pair(job), pair(job, 1)]
    assert change(api, "trash", items).status_code == 200
    output_path(config, items[1]).unlink()
    before = records(api)
    assert change(api, "restore", items).status_code == 400
    assert records(api) == before
    assert api("GET", f"/jobs/{job['id']}").json()["outputs"] == []


def test_serial_not_reused_after_empty(api, config, colab):
    day = datetime.now().strftime("%m%d")
    job = generate(api)
    assert [o["name"] for o in job["outputs"]] == [f"{day}-001.png", f"{day}-002.png"]
    assert change(api, "trash", [pair(job, 1)]).status_code == 200
    assert api("POST", "/trash/empty").json() == {"deleted": 1}
    assert generate(api, count=1)["outputs"][0]["name"] == f"{day}-003.png"
    restarted = Api(make_world(config, colab))
    assert generate(restarted, count=1)["outputs"][0]["name"] == f"{day}-004.png"


def test_first_empty_without_ledger_keeps_serial(api, config):
    day = datetime.now().strftime("%m%d")
    job = generate(api)
    ledger = config.outputs_dir / "serial.json"
    ledger.unlink()
    assert change(api, "trash", [pair(job, 1)]).status_code == 200
    assert api("POST", "/trash/empty").json() == {"deleted": 1}
    assert json.loads(ledger.read_text(encoding="utf-8"))[day] == 2
    assert generate(api, count=1)["outputs"][0]["name"] == f"{day}-003.png"


@pytest.mark.parametrize("action", ["trash", "restore"])
@pytest.mark.parametrize("error", [OSError, PermissionError, store.RecordError])
def test_trash_record_failure_preserves_job(api, monkeypatch, action, error):
    job = generate(api)
    item = pair(job)
    if action == "restore":
        assert change(api, "trash", [item]).status_code == 200
    before = records(api)

    def fail(path, data):
        raise error("injected write failure")

    monkeypatch.setattr(store, "atomic_write", fail)
    assert change(api, action, [item]).status_code == 500
    assert records(api) == before


def test_empty_keeps_completed_items_when_later_item_fails(api, config, colab, monkeypatch):
    job = generate(api, count=3)
    items = [pair(job, i) for i in range(3)]
    assert change(api, "trash", items).json() == {"trashed": 3}
    real_write = core.atomic_write
    calls = []

    def fail_second(path, data):
        if path.name == "manifest.json":
            calls.append(path)
            if len(calls) == 2:
                raise OSError("second item interrupted")
        return real_write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(core, "atomic_write", fail_second)
        assert api("POST", "/trash/empty").status_code == 500
    assert len(calls) == 2
    saved = api.world.jobs.get(job["id"])
    assert [o["name"] for o in saved["outputs"]] == [i["name"] for i in items[1:]]
    assert saved["outputs"][0]["purging"] is True
    assert "purging" not in saved["outputs"][1]
    assert [output_path(config, i).exists() for i in items] == [False, False, True]
    restarted = Api(make_world(config, colab))
    assert restarted("POST", "/trash/empty").json() == {"deleted": 2}
    assert restarted.world.jobs.get(job["id"])["outputs"] == []
    assert restarted.world.jobs.get(job["id"])["result"]["outputs"] == []
    assert restarted("GET", "/trash").json() == []


def test_serial_ledger_is_monotonic_and_shared(config):
    from concurrent.futures import ThreadPoolExecutor

    # 디스크 근거는 gen.ab처럼 하위 폴더에 있어도 포함된다.
    path = config.outputs_dir / "job_example" / "files" / "arm0" / "0102-009.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"image")
    assert gen.next_serial(config.outputs_dir, "0102") == 10
    gen.remember_serial(config.outputs_dir, "arm1/0102-030.mp4")
    gen.remember_serial(config.outputs_dir, "0102-002.png")
    gen.remember_serial(config.outputs_dir, "0000.mp4")
    with ThreadPoolExecutor(max_workers=8) as pool:
        numbers = list(pool.map(lambda _: gen.next_serial(config.outputs_dir, "0102"), range(16)))
    assert sorted(numbers) == list(range(31, 47))
    assert gen.next_serial(config.outputs_dir, "0103") == 1
    assert json.loads((config.outputs_dir / "serial.json").read_text(encoding="utf-8")) == {
        "0102": 46, "0103": 1}


def test_serial_reserved_before_file_write(api, config, colab, monkeypatch):
    api.add_session()
    real_write = gen.atomic_write
    day = datetime.now().strftime("%m%d")
    reached = []

    def fail_output(path, data):
        if path.suffix == ".png":
            reached.append(path)
            assert json.loads((config.outputs_dir / "serial.json").read_text(encoding="utf-8"))[day] == 1
            raise OSError("output write interrupted")
        return real_write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(gen, "atomic_write", fail_output)
        response = api("POST", "/jobs", json={"kind": "gen.image", "params": {"workflow": "krea-txt2img"}})
        assert response.status_code == 202
        api.run_all()
        assert api.world.jobs.get(response.json()["id"])["state"] == "failed"
    assert len(reached) == 1 and not reached[0].exists()
    restarted = Api(make_world(config, colab))
    assert generate(restarted, count=1)["outputs"][0]["name"] == f"{day}-002.png"
