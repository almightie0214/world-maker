"""캐릭터 테스트 채팅: 내보낸 GGUF를 Ollama에 올리고 대화하는 경로."""
import json

import httpx
import pytest

from test_kiln_bake import baked, execute  # noqa: F401 — fixture
from test_kiln_v2 import completed_run, digest, export_sidecar, submit_job  # noqa: F401 — fixtures
from world_maker.kiln import chat, export


class FakeOllama:
    def __init__(self):
        self.models, self.blobs, self.calls, self.fail = set(), {}, [], {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append((request.method, path))
        if path in self.fail:
            return httpx.Response(self.fail[path], text="boom")
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.33.3"})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": f"{m}:latest", "model": f"{m}:latest"} for m in self.models]})
        if path.startswith("/api/blobs/"):
            key = path.rsplit("/", 1)[1]
            if request.method == "HEAD":
                return httpx.Response(200 if key in self.blobs else 404)
            self.blobs[key] = request.read()
            return httpx.Response(201)
        if path == "/api/create":
            body = json.loads(request.content)
            assert all(d.removeprefix("sha256:") in {k.removeprefix("sha256:") for k in self.blobs}
                       for d in body["files"].values())
            self.created = body
            self.models.add(body["model"])
            return httpx.Response(200, json={"status": "success"})
        if path == "/api/chat":
            body = json.loads(request.content)
            self.chat = body
            assert body["model"] in self.models
            last = body["messages"][-1]["content"]
            return httpx.Response(200, json={"message": {"role": "assistant", "content": f"<think>x</think> 응답: {last}"},
                                             "eval_count": 7, "total_duration": 100})
        return httpx.Response(404)


@pytest.fixture
def ollama(monkeypatch):
    fake = FakeOllama()
    monkeypatch.setenv("WORLD_MAKER_OLLAMA_URL", "http://ollama.test:11434/")
    monkeypatch.setattr(chat, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(fake), timeout=timeout))
    return fake


@pytest.fixture
def exported(api, export_sidecar):  # noqa: F811
    _, prior = export_sidecar
    final = execute(api, submit_job(api, "kiln.export", prior["id"]))
    assert final["state"] == "succeeded", final["error"]
    return prior


def test_status_reports_reachability(api, ollama):
    got = api("GET", "/character-chat").json()
    assert got == {"url": "http://ollama.test:11434", "ok": True, "version": "0.33.3"}
    ollama.fail["/api/version"] = 500
    got = api("GET", "/character-chat").json()
    assert got["ok"] is False and "Ollama" in got["error"]


def test_chat_registers_gguf_once_and_replies(api, exported, ollama):
    base = f"/packs/haneul/runs/{exported['id']}/chat"
    body = {"quant": "q4_k_m", "system": "  ", "temperature": 0.3,
            "messages": [{"role": "user", "content": "안녕"}]}
    first = api("POST", base, json=body)
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["reply"] == "응답: 안녕" and data["created"] is True and data["quant"] == "q4_k_m"
    assert data["model"] == chat.model_name("haneul", exported["id"], "q4_k_m")
    sha = digest(b"GGUF\x00test-model")["sha256"]
    assert ollama.blobs == {f"sha256:{sha}": b"GGUF\x00test-model"}
    assert ollama.created["files"] == {"model-q4_k_m.gguf": f"sha256:{sha}"}
    assert ollama.created["template"] == export.chat_template(exported.get("model") or api.world.packs.run_meta("haneul", exported["id"])["model"])
    assert ollama.created["parameters"]["stop"] == list(export.STOP_TOKENS)
    assert ollama.chat["options"] == {"temperature": 0.3}
    assert [m["role"] for m in ollama.chat["messages"]] == ["user"]  # 빈 system은 보내지 않는다

    ollama.calls.clear()
    body["system"] = "너는 하늘이다"
    body["messages"] += [{"role": "assistant", "content": "응답: 안녕"}, {"role": "user", "content": "뭐해?"}]
    second = api("POST", base, json=body).json()
    assert second["created"] is False and second["reply"] == "응답: 뭐해?"
    assert ("POST", "/api/create") not in ollama.calls and not any("/blobs/" in p for _, p in ollama.calls)
    assert ollama.chat["messages"][0] == {"role": "system", "content": "너는 하늘이다"}


def test_chat_requires_exported_quant(api, completed_run, ollama):  # noqa: F811
    _, prior = completed_run
    r = api("POST", f"/packs/haneul/runs/{prior['id']}/chat",
            json={"quant": "q4_k_m", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 409 and "GGUF 내보내기" in r.json()["detail"]
    assert ollama.calls == []


@pytest.mark.parametrize("body", [
    None, [], {"messages": []}, {"quant": "q3", "messages": [{"role": "user", "content": "x"}]},
    {"messages": [{"role": "system", "content": "x"}]}, {"messages": [{"role": "user", "content": " "}]},
    {"messages": [{"role": "user", "content": "x"}, {"role": "assistant", "content": "y"}]},
    {"messages": [{"role": "user", "content": "x" * 8001}]},
    {"messages": [{"role": "user", "content": "x"}], "temperature": 3},
    {"messages": [{"role": "user", "content": "x"}], "temperature": True},
    {"messages": [{"role": "user", "content": "x"}], "system": 1},
])
def test_chat_rejects_bad_bodies(api, exported, ollama, body):
    r = api("POST", f"/packs/haneul/runs/{exported['id']}/chat", json=body)
    assert r.status_code == 400, r.text
    assert ollama.calls == []


@pytest.mark.parametrize("path", ["/api/tags", "/api/blobs/", "/api/create", "/api/chat"])
def test_ollama_failures_are_502(api, exported, ollama, path):
    if path == "/api/blobs/":
        path = f"/api/blobs/sha256:{digest(b'GGUF' + bytes([0]) + b'test-model')['sha256']}"
    ollama.fail[path] = 500
    r = api("POST", f"/packs/haneul/runs/{exported['id']}/chat",
            json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 502 and "Ollama" in r.json()["detail"]


def test_ollama_unreachable_is_502(api, exported, monkeypatch):
    def down(request):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(chat, "_client", lambda timeout: httpx.Client(transport=httpx.MockTransport(down)))
    r = api("POST", f"/packs/haneul/runs/{exported['id']}/chat", json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 502 and "연결" in r.json()["detail"]


@pytest.mark.parametrize("role,status", [(None, 401), ("runtime", 403), ("user", 200)])
def test_chat_authorization(api, exported, ollama, role, status):
    r = api("POST", f"/packs/haneul/runs/{exported['id']}/chat", role=role,
            json={"messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == status


def test_model_name_is_ollama_safe():
    assert chat.model_name("Ha_neul", "job_20260101000000_abcdef", "q8_0") == "wm-ha_neul-job_20260101000000_abcdef-q8_0"
    assert chat.model_name("a b", "r", "q") == "wm-a-b-r-q"
