from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path

import httpx
import pytest

from world_maker.core import JobError
from world_maker.kinds.prompt import check_references, image_type


PNG = b"\x89PNG\r\n\x1a\nreference one"
JPEG = b"\xff\xd8\xffreference two"


@pytest.mark.parametrize("data, expected", [
    (PNG, ("image/png", ".png")),
    (JPEG, ("image/jpeg", ".jpg")),
    (b"GIF87aimage", ("image/gif", ".gif")),
    (b"GIF89aimage", ("image/gif", ".gif")),
    (b"RIFF\x04\x00\x00\x00WEBP", ("image/webp", ".webp")),
])
def test_image_type_signatures(tmp_path, data, expected):
    path = tmp_path / "wrong.bin"
    path.write_bytes(data)
    assert image_type(path) == expected


@pytest.mark.parametrize("data", [b"", b"RIFF", b"RIFF1234WAVE", b"GIF88a", b"\x89PNG"])
def test_image_type_rejects_other_content(tmp_path, data):
    path = tmp_path / "pretend.png"
    path.write_bytes(data)
    with pytest.raises(JobError, match="PNG·JPEG·GIF·WebP"):
        image_type(path)


def test_check_references_normalizes(world):
    one = world.save_input(PNG, "x.jpg")["ref"]
    two = world.save_input(JPEG, "y.png")["ref"]
    refs = [{"ref": one, "aspects": ["identity", "content", "style", "composition"]},
            {"ref": two, "aspects": ["style"]}]
    assert check_references(world, refs) == [
        {"ref": one, "aspects": ["content", "composition", "style", "identity"]},
        {"ref": two, "aspects": ["style"]},
    ]
    assert refs[0]["aspects"][0] == "identity"


@pytest.mark.parametrize("bad", [None, {}, [], [None], [{"ref": 12, "aspects": ["content"]}],
                                      [{"ref": "input:" + "a" * 64 + "\n", "aspects": ["content"]}]])
def test_check_references_invalid_shape(world, bad):
    with pytest.raises(JobError):
        check_references(world, bad)


@pytest.fixture
def reference_models(api, tmp_path, monkeypatch):
    script = tmp_path / "reference_model.py"
    script.write_text("""
import hashlib, json, sys
from pathlib import Path
print(json.dumps({
    'cwd': str(Path.cwd()), 'stdin': sys.stdin.read(),
    'hashes': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
               for p in Path.cwd().glob('ref*.*') if p.is_file()}
}))
""", encoding="utf-8")
    factory = tmp_path / "factory"
    factory.mkdir()
    (tmp_path / "prompt-writer.md").write_text("Write a prompt.", encoding="utf-8")
    definitions = [
        {"name": "local", "argv": [sys.executable, str(script)], "vision": True},
        {"name": "remote", "url": "https://example.invalid/v1/chat/completions",
         "model": "fake-vision", "vision": True},
        {"name": "colab", "session": True, "bundle": "qwen-llm", "vision": True},
        {"name": "blind", "argv": [sys.executable, str(script)]},
    ]
    (tmp_path / "models.json").write_text(json.dumps(definitions), encoding="utf-8")
    monkeypatch.setattr(api.world.config, "prompts_dir", factory)
    monkeypatch.setenv("WORLD_MAKER_KEY_REMOTE", "test-key")
    return definitions


def upload(api, data=PNG, filename="reference.png"):
    response = api("POST", "/inputs", files={"file": (filename, data)})
    assert response.status_code == 201, response.text
    assert response.json()["ref"] == "input:" + hashlib.sha256(data).hexdigest()
    return response.json()["ref"]


def submit(api, **params):
    response = api("POST", "/jobs", json={"kind": "prompt.write", "params": params})
    assert response.status_code == 202, response.text
    return response.json()


def finish(api, job):
    api.run_all()
    response = api("GET", f"/jobs/{job['id']}")
    assert response.status_code == 200, response.text
    done = response.json()
    assert done["state"] == "succeeded", done.get("error")
    return done


def test_command_model_sees_reference_files(api, reference_models):
    one, two = upload(api), upload(api, JPEG, "second.jpg")
    job = submit(api, model="local", references=[
        {"ref": one, "aspects": ["composition", "content"]},
        {"ref": two, "aspects": ["style"]},
    ])
    done = finish(api, job)
    result = json.loads(done["result"]["text"])
    directory = api.world.config.outputs_dir / job["id"] / "files"
    assert Path(result["cwd"]) == directory
    assert result["hashes"] == {"ref1.png": one[6:], "ref2.jpg": two[6:]}
    lines = result["stdin"].splitlines()
    assert [line for line in lines if line.startswith("Reference ")] == [
        "Reference 1: subject matter, clothing, props, setting, lighting, color palette and mood; "
        "framing, camera angle and distance, pose and placement of the subjects "
        "(image file ref1.png in the current directory)",
        "Reference 2: rendering style, medium, texture, line work and coloring technique "
        "(image file ref2.jpg in the current directory)",
    ]
    assert "the person's visible appearance" not in result["stdin"]
    assert "References:" in lines
    assert result["stdin"].endswith("User note:\n(none)")
    assert done["result"]["model"] == "local"
    assert not (directory / "ref1.png").exists()
    assert not (directory / "ref2.jpg").exists()
    assert api.world.input_path(one).read_bytes() == PNG
    assert api.world.input_path(two).read_bytes() == JPEG


@pytest.mark.parametrize("model", ["remote", "colab"])
def test_http_model_gets_image_parts(api, reference_models, colab, monkeypatch, model):
    if model == "colab":
        session = api.add_session()
        assert session["gpu"]
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(200, json={"choices": [{"message": {"content": "written prompt"}}]})

    monkeypatch.setattr("world_maker.kinds.prompt.httpx.post", post)
    one, two = upload(api), upload(api, JPEG, "second.jpg")
    done = finish(api, submit(api, model=model, text="my note", references=[
        {"ref": one, "aspects": ["identity"]}, {"ref": two, "aspects": ["content"]},
    ]))
    assert done["result"] == {"text": "written prompt", "model": model}
    if model == "colab":
        assert colab.gpu_requests == ["llm"]
        assert len(colab.llms) == 1
        assert colab.fetch_count == 1
        assert api.world.jobs.get(done["id"])["session_id"] == session["id"]
    messages = calls[-1][1]["json"]["messages"]
    parts = messages[1]["content"]
    assert len(parts) == 3
    assert parts[0] == {"type": "text", "text": "User note:\nmy note"}
    for part, mime, data in zip(parts[1:], ["image/png", "image/jpeg"], [PNG, JPEG]):
        assert part["type"] == "image_url"
        prefix, payload = part["image_url"]["url"].split(",", 1)
        assert prefix == f"data:{mime};base64"
        assert base64.b64decode(payload, validate=True) == data
    assert [line for line in messages[0]["content"].splitlines() if line.startswith("Reference ")] == [
        "Reference 1: the person's visible appearance: face shape, hair, skin tone, build and apparent age",
        "Reference 2: subject matter, clothing, props, setting, lighting, color palette and mood",
    ]
    finish(api, submit(api, model=model, text="text only"))
    content = calls[-1][1]["json"]["messages"][1]["content"]
    assert isinstance(content, str)
    assert "text only" in content
    if model == "colab":
        assert colab.gpu_requests == ["llm", "llm"]
        assert colab.fetch_count == 1  # 두 번째도 전체 요청하지만 실제 받기는 없다.
        assert len(colab.fetch_requests) == 2
    assert calls[-1][0] == ("http://100.64.0.9:11434/v1/chat/completions" if model == "colab"
                           else "https://example.invalid/v1/chat/completions")


@pytest.mark.parametrize("duplicate_extension", [False, True])
def test_reference_type_from_content(api, reference_models, monkeypatch, duplicate_extension):
    ref = upload(api, PNG, "x.jpg")
    if duplicate_extension:
        assert upload(api, PNG, "x.png") == ref
        assert {p.suffix for p in api.world.config.inputs_dir.glob(ref[6:] + ".*")} == {".jpg", ".png"}
    calls = []

    def post(url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "prompt"}}]})

    monkeypatch.setattr("world_maker.kinds.prompt.httpx.post", post)
    refs = [{"ref": ref, "aspects": ["content"]}]
    finish(api, submit(api, model="remote", references=refs))
    part = calls[0]["messages"][1]["content"][1]
    prefix, payload = part["image_url"]["url"].split(",", 1)
    assert prefix == "data:image/png;base64"
    assert base64.b64decode(payload) == PNG
    done = finish(api, submit(api, model="local", references=refs))
    result = json.loads(done["result"]["text"])
    assert result["hashes"] == {"ref1.png": ref[6:]}
    assert "image file ref1.png in the current directory" in result["stdin"]


def test_apply_mode(api, reference_models):
    refs = [{"ref": upload(api), "aspects": ["style"]}]
    done = finish(api, submit(api, model="local", mode="apply", text="Keep this sentence.", references=refs))
    received = json.loads(done["result"]["text"])["stdin"]
    assert received.endswith("Existing prompt:\nKeep this sentence.")
    assert "User note:" not in received
    assert done["conditions"] == {"mode": "apply", "references": refs}
    for params in [{"references": refs}, {"text": "Keep this sentence."},
                   {"text": " ", "references": refs}]:
        before = api.world.jobs.all()
        response = api("POST", "/jobs", json={"kind": "prompt.write", "params": {
            "model": "local", "mode": "apply", **params,
        }})
        assert response.status_code == 400, response.text
        assert "apply" in response.text or "text" in response.text or "references" in response.text
        assert api.world.jobs.all() == before


@pytest.mark.parametrize("case, expected", [
    ("five", "1~4"), ("unknown_aspect", "aspects"), ("empty_aspects", "aspects"),
    ("duplicate_aspect", "aspects"), ("duplicate_ref", "같은"), ("missing", "입력 파일 없음"),
    ("not_image", "PNG·JPEG·GIF·WebP"), ("blind", "이 모델은 그림을 받지 않습니다"),
    ("vision_not_true", "이 모델은 그림을 받지 않습니다"), ("mode", "mode"),
    ("empty_references", "1~4"), ("shape", "ref"), ("bad_ref", "input:"),
    ("bad_aspect_type", "aspects"), ("long_text", "8000"), ("empty_write", "text"),
])
def test_reference_rejections(api, reference_models, tmp_path, case, expected):
    ref = upload(api)
    refs = [{"ref": ref, "aspects": ["content"]}]
    params = {"model": "local", "text": "note", "references": refs}
    if case == "five":
        params["references"] = [{"ref": upload(api, PNG + bytes([i]), f"{i}.png"), "aspects": ["content"]}
                                for i in range(5)]
    elif case == "unknown_aspect":
        refs[0]["aspects"] = ["unknown"]
    elif case == "empty_aspects":
        refs[0]["aspects"] = []
    elif case == "duplicate_aspect":
        refs[0]["aspects"] = ["style", "style"]
    elif case == "duplicate_ref":
        refs.append({"ref": ref, "aspects": ["style"]})
    elif case == "missing":
        refs[0]["ref"] = "input:" + "f" * 64
    elif case == "not_image":
        refs[0]["ref"] = upload(api, b"not an image", "pretend.png")
    elif case == "blind":
        params["model"] = "blind"
    elif case == "vision_not_true":
        reference_models[0]["vision"] = "true"
        (tmp_path / "models.json").write_text(json.dumps(reference_models), encoding="utf-8")
    elif case == "mode":
        params["mode"] = "invented"
    elif case == "empty_references":
        params["references"] = []
    elif case == "shape":
        refs[0]["extra"] = True
    elif case == "bad_ref":
        refs[0]["ref"] = ref + "\n"
    elif case == "bad_aspect_type":
        refs[0]["aspects"] = [{}]
    elif case == "long_text":
        params["text"] = "a" * 8001
    elif case == "empty_write":
        params = {"model": "local", "text": " "}
    before = api.world.jobs.all()
    response = api("POST", "/jobs", json={"kind": "prompt.write", "params": params})
    assert response.status_code == 400, response.text
    assert expected in response.json()["detail"]
    assert api.world.jobs.all() == before


@pytest.mark.parametrize("model", ["local", "remote"])
def test_reference_file_changed_fails(api, reference_models, monkeypatch, model):
    calls = []

    def unexpected_call(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("변경된 레퍼런스로 모델을 호출했습니다")

    monkeypatch.setattr("world_maker.kinds.prompt.httpx.post", unexpected_call)
    monkeypatch.setattr("world_maker.kinds.prompt.CommandBackend.run", unexpected_call)
    ref = upload(api)
    job = submit(api, model=model, references=[{"ref": ref, "aspects": ["content"]}])
    assert job["state"] == "queued"
    api.world.input_path(ref).write_bytes(PNG + b"changed after admission")
    api.run_all()
    done = api("GET", f"/jobs/{job['id']}").json()
    assert done["state"] == "failed"
    assert done["error"]
    assert "변경" in done["error"] or "SHA" in done["error"]
    assert calls == []


def test_conditions_record_references(api, reference_models):
    one, two = upload(api), upload(api, JPEG, "second.jpg")
    refs = [{"ref": one, "aspects": ["identity", "content", "style", "composition"]},
            {"ref": two, "aspects": ["style", "content"]}]
    job = submit(api, model="local", references=refs)
    expected = {"mode": "write", "references": [
        {"ref": one, "aspects": ["content", "composition", "style", "identity"]},
        {"ref": two, "aspects": ["content", "style"]},
    ]}
    read = api("GET", f"/jobs/{job['id']}").json()
    assert read["conditions"] == expected
    assert "plan" not in read
    assert finish(api, job)["conditions"] == expected
    assert api.world.jobs.get(job["id"])["conditions"] == expected
    without = submit(api, model="local", text="only words")
    assert api("GET", f"/jobs/{without['id']}").json()["conditions"] == {"mode": "write", "references": []}


@pytest.mark.parametrize("failure, expected", [
    ("status", "413"), ("shape", "응답 모양"), ("empty", "빈 답"), ("transport", "호출 실패"),
])
@pytest.mark.parametrize("model", ["remote", "colab"])
def test_http_reference_errors_fail(api, reference_models, colab, monkeypatch, failure, expected, model):
    if model == "colab":
        api.add_session()
    calls = []

    def post(url, **kwargs):
        calls.append(url)
        if failure == "transport":
            raise httpx.ConnectError("fake connection failure")
        if failure == "status":
            return httpx.Response(413, text="image too large")
        if failure == "shape":
            return httpx.Response(200, json={"choices": []})
        return httpx.Response(200, json={"choices": [{"message": {"content": " "}}]})

    monkeypatch.setattr("world_maker.kinds.prompt.httpx.post", post)
    job = submit(api, model=model, references=[{"ref": upload(api), "aspects": ["content"]}])
    api.run_all()
    done = api("GET", f"/jobs/{job['id']}").json()
    assert done["state"] == "failed"
    assert expected in done["error"]
    assert calls == ["http://100.64.0.9:11434/v1/chat/completions" if model == "colab"
                     else "https://example.invalid/v1/chat/completions"]
    if model == "colab":
        assert colab.fetch_requests[0] and colab.fetch_requests[-1] == []



def test_session_model_can_be_selected_without_session(api, reference_models):
    assert api.world.active_sessions() == []
    available = api("GET", "/prompt-models").json()
    assert next(m for m in available if m["name"] == "colab")["note"] is None
    job = submit(api, model="colab", text="hello")
    assert job["state"] == "queued"
    assert api.world.lane_of(api.world.jobs.get(job["id"])) == "gen"


def test_graph_models_uses_rendered_values_of_all_arms(monkeypatch):
    from world_maker.kinds import gen
    files = [{"dest": "checkpoints/a.safetensors", "url": "https://example/a"},
             {"dest": "checkpoints/b.safetensors", "url": "https://example/b"},
             {"dest": "checkpoints/c.safetensors", "url": "https://example/c"}]
    monkeypatch.setattr(gen.colabcli, "load_models", lambda: {"test": {"files": files}})
    template = {"params": {"model": {"node": "1", "input": "ckpt_name", "type": "text"}},
                "graph": {"1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "c.safetensors"}}}}
    plan = {"template": template, "runs": [{"values": {"model": "a.safetensors"}},
                                             {"values": {"model": "b.safetensors"}}]}
    assert gen.graph_models(plan) == files[:2]  # 렌더 전 기본값 c는 쓰이지 않는다.


@pytest.mark.parametrize("failure", ["error", "timeout", "cancelled"])
def test_ensure_models_full_list_and_failure_cleanup(api, colab, monkeypatch, failure):
    from world_maker.kinds import gen
    from world_maker.core import Cancelled, Kind
    from world_maker.worker import JobContext
    session = api.add_session()
    api.world.kinds["test.fetch"] = Kind("test.fetch", lambda ctx: None, lambda *args: None, needs_session=False)
    job = api.world.submit("test.fetch", {}, "agent")
    api.world.jobs.update(job["id"], state="running")
    ctx = JobContext(api.world, job["id"], api.world.sessions.get(session["id"]))
    present = {"dest": "vae/present.safetensors", "url": "https://example/present"}
    missing = {"dest": "vae/missing.safetensors", "url": "https://example/missing"}
    sidecar = api.world.sidecar(ctx.session)
    requests = []
    def fetch(items):
        requests.append(items)
    sidecar.fetch_models = fetch
    status = {"models": [present["dest"]], "llms": [], "fetch_errors": {}}
    if failure == "error":
        status["fetch_errors"][missing["dest"]] = "broken download"
    sidecar.status = lambda: status
    monkeypatch.setattr(api.world, "sidecar", lambda s: sidecar)
    if failure == "timeout":
        clock = iter([0, gen.MODEL_TIMEOUT + 1])
        monkeypatch.setattr(gen, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(clock))}))
    if failure == "cancelled":
        def sleep(seconds):
            api.world.jobs.request_cancel(ctx.id)
            ctx.check_cancel()
        monkeypatch.setattr(ctx, "sleep", sleep)
    expected = Cancelled if failure == "cancelled" else JobError
    with pytest.raises(expected) as caught:
        gen.ensure_models(ctx, [present, missing])
    assert requests == [[present, missing], []]
    if failure == "error":
        assert "broken download" in str(caught.value) and missing["dest"] in str(caught.value)
    if failure == "timeout":
        assert missing["dest"] in str(caught.value) and present["dest"] not in str(caught.value)


def test_models_endpoint_and_lora_catalog_collision(api, monkeypatch):
    from world_maker import colabcli
    item = {"dest": "loras/upload.safetensors", "url": "https://example/lora"}
    catalog = {"test": {"files": [item]}}
    monkeypatch.setattr(colabcli, "load_models", lambda: catalog)
    response = api("GET", "/models")
    assert response.status_code == 200
    assert response.json() == {"gpus": sorted(colabcli.GPUS), "bundles": catalog}
    assert api("GET", "/builds").status_code == 404
    template = {"name": "test", "params": {"lora": {"type": "lora", "node": "1", "input": "lora_name"}},
                "graph": {"1": {"class_type": "LoraLoader", "inputs": {}}}}
    monkeypatch.setattr(api.world, "templates", lambda: {"test": template})
    before = api.world.jobs.all()
    response = api("POST", "/jobs", json={"kind": "gen.image", "params": {
        "workflow": "test", "values": {"lora": "upload.safetensors"}}})
    assert response.status_code == 400
    assert "목록" in response.text and "LoKr" in response.text
    assert api.world.jobs.all() == before



def test_session_prompt_explicit_session_is_validated(api, reference_models):
    s = api.add_session()
    api.world.submit("session.stop", {"session_id": s["id"]}, "user")
    response = api("POST", "/jobs", json={"kind": "prompt.write", "params": {
        "model": "colab", "text": "x", "session_id": s["id"]}})
    assert response.status_code == 400 and "종료" in response.text
    api.world.sessions.update(s["id"], state="stopped")
    response = api("POST", "/jobs", json={"kind": "prompt.write", "params": {
        "model": "colab", "text": "x", "session_id": s["id"]}})
    assert response.status_code == 400 and "활성" in response.text
