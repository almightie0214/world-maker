"""캐릭터 테스트 채팅 — 내보낸 GGUF를 Ollama에 올리고 대화한다.

kiln.export가 런의 exports/ 아래에 GGUF·Modelfile·export.<quant>.json을 남긴다. 이 모듈은 그 GGUF를
서버가 닿는 Ollama(기본 http://127.0.0.1:11434, WORLD_MAKER_OLLAMA_URL로 바꾼다)에 한 번 등록하고
(/api/blobs → /api/create), 이후 /api/chat으로 답을 받는다. 학습 GPU(Colab)를 쓰지 않으므로 작업 큐를
거치지 않고 요청 하나로 끝난다. 템플릿·정지 토큰은 Modelfile과 같은 것을 쓴다.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx

from ..packs import PackError
from . import export

DEFAULT_URL = "http://127.0.0.1:11434"
MAX_MESSAGES = 60
MAX_CHARS = 8000
CHUNK = 1 << 20
ROLES = ("user", "assistant")


def _client(timeout) -> httpx.Client:
    return httpx.Client(timeout=timeout)


def base_url() -> str:
    return (os.environ.get("WORLD_MAKER_OLLAMA_URL") or DEFAULT_URL).rstrip("/")


def model_name(pack: str, run: str, quant: str) -> str:
    """Ollama 모델 이름: 소문자·숫자·._- 만. 같은 런·양자화는 같은 이름이라 다시 올리지 않는다."""
    return re.sub(r"[^a-z0-9._-]", "-", f"wm-{pack}-{run}-{quant}".lower())


def status(client: httpx.Client | None = None) -> dict:
    url = base_url()
    own = client is None
    client = client or _client(5)
    try:
        r = client.get(f"{url}/api/version")
        r.raise_for_status()
        return {"url": url, "ok": True, "version": r.json().get("version")}
    except (httpx.HTTPError, ValueError) as exc:
        return {"url": url, "ok": False, "error": f"Ollama에 닿지 않습니다: {exc}"}
    finally:
        if own:
            client.close()


def validate(body: object) -> tuple[str, list[dict], str | None, dict]:
    if not isinstance(body, dict):
        raise PackError("요청 본문은 객체여야 합니다.")
    try:
        quant = export.validate_quant(body.get("quant"))
    except ValueError as exc:
        raise PackError(str(exc)) from None
    messages = body.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
        raise PackError(f"messages는 1~{MAX_MESSAGES}개의 목록이어야 합니다.")
    clean = []
    for item in messages:
        if (not isinstance(item, dict) or item.get("role") not in ROLES
                or not isinstance(item.get("content"), str) or not item["content"].strip()
                or len(item["content"]) > MAX_CHARS):
            raise PackError(f"메시지는 role(user/assistant)과 1~{MAX_CHARS}자 content가 있어야 합니다.")
        clean.append({"role": item["role"], "content": item["content"]})
    if clean[-1]["role"] != "user":
        raise PackError("마지막 메시지는 user여야 합니다.")
    system = body.get("system")
    if system is not None and (not isinstance(system, str) or len(system) > MAX_CHARS):
        raise PackError(f"system은 {MAX_CHARS}자 이하 문자열이어야 합니다.")
    options = {}
    temperature = body.get("temperature")
    if temperature is not None:
        if type(temperature) not in (int, float) or not 0 <= temperature <= 2:
            raise PackError("temperature는 0~2 사이 숫자여야 합니다.")
        options["temperature"] = float(temperature)
    return quant, clean, (system or "").strip() or None, options


def _chunks(path: Path):
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            yield chunk


def _fail(what: str, exc_or_response) -> PackError:
    if isinstance(exc_or_response, httpx.Response):
        detail = f"응답 {exc_or_response.status_code}: {exc_or_response.text[:300]}"
    else:
        detail = repr(exc_or_response)
    return PackError(f"Ollama {what} 실패 ({base_url()}): {detail}", 502)


def ensure_model(client: httpx.Client, name: str, gguf: Path, sha256: str, model_id: str | None) -> bool:
    """모델이 없으면 GGUF blob을 올리고 만든다. 새로 만들었으면 True."""
    url = base_url()
    try:
        tags = client.get(f"{url}/api/tags")
        if tags.status_code != 200:
            raise _fail("모델 목록", tags)
        names = {m.get("name") for m in tags.json().get("models", [])} | {
            m.get("model") for m in tags.json().get("models", [])}
        if name in names or f"{name}:latest" in names:
            return False
        digest = f"sha256:{sha256}"
        head = client.head(f"{url}/api/blobs/{digest}")
        if head.status_code == 404:
            up = client.post(f"{url}/api/blobs/{digest}", content=_chunks(gguf), timeout=None)
            if up.status_code not in (200, 201):
                raise _fail("GGUF 올리기", up)
        elif head.status_code != 200:
            raise _fail("GGUF 확인", head)
        created = client.post(f"{url}/api/create", timeout=600, json={
            "model": name, "files": {gguf.name: digest}, "stream": False,
            "template": export.chat_template(model_id),
            "parameters": {"stop": list(export.STOP_TOKENS), "temperature": 0.7, "num_ctx": 4096},
        })
        if created.status_code != 200:
            raise _fail("모델 만들기", created)
        return True
    except httpx.HTTPError as exc:
        raise _fail("연결", exc) from None
    except ValueError as exc:
        raise _fail("응답 해석", exc) from None


def chat(world, pack: str, run: str, body: object, client: httpx.Client | None = None) -> dict:
    quant, messages, system, options = validate(body)
    meta = world.packs.run_meta(pack, run)
    gguf_name = f"model-{quant}.gguf"
    if gguf_name not in (meta.get("exports") or []):
        raise PackError(f"{quant} GGUF를 아직 내보내지 않았습니다. 학습 런에서 'GGUF 내보내기'를 먼저 하세요.", 409)
    gguf = world.packs.run_export_file(pack, run, gguf_name)
    export_meta = json.loads(world.packs.run_export_file(pack, run, f"export.{quant}.json").read_bytes())
    sha = export_meta.get("gguf_sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise PackError("내보내기 메타에 GGUF SHA-256이 없습니다.", 409)
    name = model_name(pack, run, quant)
    own = client is None
    client = client or _client(world.config.gen_timeout)
    try:
        created = ensure_model(client, name, gguf, sha, meta.get("model"))
        payload = {"model": name, "stream": False,
                   "messages": ([{"role": "system", "content": system}] if system else []) + messages}
        if options:
            payload["options"] = options
        try:
            r = client.post(f"{base_url()}/api/chat", json=payload)
        except httpx.HTTPError as exc:
            raise _fail("대화", exc) from None
        if r.status_code != 200:
            raise _fail("대화", r)
        try:
            data = r.json()
            content = data["message"]["content"]
        except (ValueError, KeyError, TypeError):
            raise _fail("대화 응답 해석", r) from None
    finally:
        if own:
            client.close()
    reply = re.sub(r"<think>.*?</think>", "", content or "", flags=re.S).strip()
    return {"model": name, "quant": quant, "created": created, "reply": reply,
            "eval_count": data.get("eval_count"), "total_duration": data.get("total_duration")}
