from __future__ import annotations

import json

import httpx
import pytest


PROMPT = "A lighthouse by the sea.\nSoft light."


def submit(api, kind, params, role="agent"):
    response = api("POST", "/jobs", role=role, json={"kind": kind, "params": params})
    assert response.status_code == 202, response.text
    return response.json()


def read_job(api, jid):
    response = api("GET", f"/jobs/{jid}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def prompt_source(api, tmp_path, monkeypatch):
    directory = tmp_path / "prompts"
    directory.mkdir()
    factory = directory / "factory"
    factory.mkdir()
    (directory / "models.json").write_text(json.dumps([
        {"name": "fake", "url": "https://example.invalid/chat/completions",
         "model": "fake-vision", "vision": True},
    ]), encoding="utf-8")
    (directory / "prompt-writer.md").write_text("Write a prompt.", encoding="utf-8")
    monkeypatch.setattr(api.world.config, "prompts_dir", factory)
    monkeypatch.setenv("WORLD_MAKER_KEY_FAKE", "fake-key")
    monkeypatch.setattr("world_maker.kinds.prompt.httpx.post", lambda *args, **kwargs:
                        httpx.Response(200, json={"choices": [{"message": {"content": PROMPT}}]}))
    refs = []
    for data, aspects in [(b"\x89PNG\r\n\x1a\none", ["style", "content"]),
                          (b"\xff\xd8\xfftwo", ["identity"])]:
        uploaded = api("POST", "/inputs", files={"file": ("ref.png", data)})
        assert uploaded.status_code == 201, uploaded.text
        refs.append({"ref": uploaded.json()["ref"], "aspects": aspects})
    source = submit(api, "prompt.write", {"model": "fake", "references": refs})
    api.run_all()
    done = read_job(api, source["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["text"] == PROMPT
    assert done["conditions"]["references"][0]["aspects"] == ["content", "style"]
    return done


@pytest.mark.parametrize("archived", [False, True])
def test_gen_image_records_references(api, prompt_source, colab, archived):
    source = prompt_source
    if archived:
        response = api("POST", f"/jobs/{source['id']}/archive", role="user")
        assert response.status_code == 200, response.text
    params = {"workflow": "krea-txt2img", "values": {"prompt": PROMPT}}
    plain = submit(api, "gen.image", params)
    linked = submit(api, "gen.image", {**params, "prompt_job": source["id"]})
    expected = {"prompt_job": source["id"], "references": source["conditions"]["references"],
                "prompt_edited": False}
    assert linked["conditions"] == {**plain["conditions"], **expected}
    for record in [read_job(api, linked["id"]), json.loads(
            (api.world.config.jobs_dir / f"{linked['id']}.json").read_text(encoding="utf-8"))]:
        assert record["conditions"] == linked["conditions"]
        assert record["conditions"]["values"]["prompt"] == PROMPT
    assert not (expected.keys() & plain["conditions"].keys())
    assert api.world.jobs.get(plain["id"])["plan"] == api.world.jobs.get(linked["id"])["plan"]

    # 원천 기록의 나중 변경이 이미 접수한 조건에 스며들지 않는다.
    api.world.jobs.update(source["id"], conditions={"mode": "write", "references": []})
    assert read_job(api, linked["id"])["conditions"] == linked["conditions"]
    api.add_session()
    api.run_all()
    for jid in [plain["id"], linked["id"]]:
        done = read_job(api, jid)
        assert done["state"] == "succeeded", done["error"]
        assert done["inputs"] == []
    assert colab.prompts["p1"] == colab.prompts["p2"]
    assert colab.inputs == {}
    manifest = api("GET", f"/jobs/{linked['id']}/manifest").json()
    assert manifest["conditions"] == linked["conditions"]


@pytest.mark.parametrize("text, edited", [
    ("An entirely different scene.", True),
    (" \r\nA lighthouse by the sea.\r\nSoft light.\r\n ", False),
    ("\tA lighthouse by the sea.\rSoft light.\t", False),
    (PROMPT, False),
    ("A lighthouse by the sea.\nSoft  light.", True),
    ("a lighthouse by the sea.\nSoft light.", True),
    ("", True),
    (None, False),  # 실제 실행할 기본값과 비교해야 한다.
])
def test_prompt_edited(api, prompt_source, monkeypatch, text, edited):
    templates = api.world.templates()
    templates["krea-txt2img"]["params"]["prompt"]["default"] = PROMPT
    monkeypatch.setattr(api.world, "templates", lambda: templates)
    values = {} if text is None else {"prompt": text}
    job = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": values,
                                     "prompt_job": prompt_source["id"]})
    assert job["conditions"]["prompt_edited"] is edited
    assert job["conditions"]["values"]["prompt"] == (PROMPT if text is None else text)


@pytest.mark.parametrize("axis, values, arms, edited", [
    ("seed", {"prompt": PROMPT}, [1, 2], False),
    ("seed", {"prompt": "changed"}, [1, 2], True),
    ("prompt", {}, [PROMPT, "changed"], False),
    ("prompt", {}, ["changed", " \r\n" + PROMPT.replace("\n", "\r\n") + "\t"], False),
    ("prompt", {}, ["changed", "another"], True),
])
def test_gen_ab_records_references(api, prompt_source, axis, values, arms, edited):
    params = {"workflow": "krea-txt2img", "values": values, "axis": axis, "arms": arms}
    plain = submit(api, "gen.ab", params)
    job = submit(api, "gen.ab", {**params, "prompt_job": prompt_source["id"]})
    expected = {**plain["conditions"], "prompt_job": prompt_source["id"],
                "references": prompt_source["conditions"]["references"], "prompt_edited": edited}
    assert read_job(api, job["id"])["conditions"] == expected
    assert api.world.jobs.get(plain["id"])["plan"] == api.world.jobs.get(job["id"])["plan"]
    assert not ({"prompt_job", "references", "prompt_edited"} & plain["conditions"].keys())


@pytest.mark.parametrize("kind", ["gen.image", "gen.ab"])
@pytest.mark.parametrize("case", [
    "missing", "wrong_kind", "queued", "running", "failed", "cancelled", "no_references",
    "graph", "no_prompt", "empty", "null", "wrong_type",
])
def test_prompt_job_rejections(api, prompt_source, config, kind, case):
    jid = prompt_source["id"]
    params = {"workflow": "krea-txt2img", "values": {"prompt": PROMPT}, "prompt_job": jid}
    if kind == "gen.ab":
        params.update(axis="seed", arms=[1, 2])
    role = "agent"
    if case == "missing":
        params["prompt_job"] = "job_missing"
    elif case == "wrong_kind":
        api.add_session()
        other = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": PROMPT}})
        api.run_all()
        assert read_job(api, other["id"])["state"] == "succeeded"
        params["prompt_job"] = other["id"]
    elif case in ("queued", "running", "failed", "cancelled"):
        api.world.jobs.update(jid, state=case)
    elif case == "no_references":
        other = submit(api, "prompt.write", {"model": "fake", "text": "only a note"})
        api.run_all()
        done = read_job(api, other["id"])
        assert done["state"] == "succeeded", done["error"]
        assert done["conditions"]["references"] == []
        params["prompt_job"] = other["id"]
    elif case == "graph":
        params.pop("workflow")
        params.pop("values")
        params["graph"] = {"1": {"class_type": "SaveImage", "inputs": {}}}
        role = "user"  # graph 자체의 역할 거부가 아닌 prompt_job 병용 거부를 검사한다.
    elif case == "no_prompt":
        config.workflows_dir = config.home / "test-workflows"
        config.workflows_dir.mkdir()
        template = {"name": "no-prompt", "params": {
            "seed": {"type": "int", "node": "1", "input": "seed", "default": 0}},
            "graph": {"1": {"class_type": "Test", "inputs": {"seed": 0}}}}
        (config.workflows_dir / "test.json").write_text(json.dumps(template), encoding="utf-8")
        params.update(workflow="no-prompt", values={})
    elif case in ("empty", "null", "wrong_type"):
        params["prompt_job"] = {"empty": "", "null": None, "wrong_type": [jid]}[case]
    before = api.world.jobs.all()
    response = api("POST", "/jobs", role=role, json={"kind": kind, "params": params})
    assert response.status_code == 400, response.text
    assert "prompt_job" in response.json()["detail"] or (kind == "gen.ab" and case == "graph")
    assert api.world.jobs.all() == before
