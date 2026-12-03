"""prompt.write — 메모와 레퍼런스를 생성용 프롬프트로 옮긴다.

모델은 prompts/models.json 에서 고른다. 다음 경로를 쓴다:
  - argv: 공장(factory.generate)과 같은 로컬 명령 (예: agy). 프롬프트는 stdin, 답은 stdout.
  - url:  OpenAI 호환 chat/completions HTTP 호출 (예: DeepSeek). 키는 환경변수
          WORLD_MAKER_KEY_<이름> 또는 <home>/<이름>.key 파일에서 읽는다 — 저장소와 작업 기록에는 남기지 않는다.
  - session: Colab 세션에서 필요할 때 받는 묶음의 LLM. 키가 없다.
HTTP 모델의 "reasoning" 은 생각 깊이(reasoning_effort)로 보낸다: 모델이 받는 값 (Qwen3.8: low / medium / xhigh, 끄려면 none).
"""

from __future__ import annotations

import base64
import json
import os
import re
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

from .. import colabcli
from .gen import ensure_models, handoff, stop_fetch
from ..core import JobError, SHA_RE, World, sha256_file
from ..genbackend import CommandBackend, which

MAX_NOTE = 8000
ASPECTS = {
    "content": "subject matter, clothing, props, setting, lighting, color palette and mood",
    "composition": "framing, camera angle and distance, pose and placement of the subjects",
    "style": "rendering style, medium, texture, line work and coloring technique",
    "identity": "the person's visible appearance: face shape, hair, skin tone, build and apparent age",
}


def image_type(path: Path) -> tuple[str, str]:
    """저장 확장자와 무관하게 그림의 MIME과 첨부 확장자를 정한다."""
    with path.open("rb") as stream:
        head = stream.read(12)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if len(head) == 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", ".webp"
    raise JobError("레퍼런스는 PNG·JPEG·GIF·WebP 그림이어야 합니다")


def check_references(world: World, refs) -> list[dict]:
    """레퍼런스 계약을 검증하고 항목을 고정 표 순서로 정규화한다."""
    if not isinstance(refs, list) or not 1 <= len(refs) <= 4:
        raise JobError("references는 1~4개의 목록이어야 합니다")
    checked, seen = [], set()
    for item in refs:
        if not isinstance(item, dict) or set(item) != {"ref", "aspects"}:
            raise JobError("레퍼런스는 ref와 aspects 객체여야 합니다")
        ref, aspects = item["ref"], item["aspects"]
        if not isinstance(ref, str) or not ref.startswith("input:") or not SHA_RE.fullmatch(ref[6:]):
            raise JobError("레퍼런스 ref는 input:<sha256>이어야 합니다")
        if ref in seen:
            raise JobError("같은 레퍼런스를 두 번 넣을 수 없습니다")
        if (not isinstance(aspects, list) or not aspects
                or any(not isinstance(a, str) or a not in ASPECTS for a in aspects)
                or len(set(aspects)) != len(aspects)):
            raise JobError("aspects는 content·composition·style·identity 중 중복 없는 1개 이상의 목록이어야 합니다")
        image_type(world.input_path(ref))
        checked.append({"ref": ref, "aspects": [a for a in ASPECTS if a in aspects]})
        seen.add(ref)
    return checked


def models(world: World) -> list[dict]:
    path = world.config.prompts_dir.parent / "models.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def _key(world: World, m: dict) -> str | None:
    name = m.get("key") or m["name"]
    env = os.environ.get("WORLD_MAKER_KEY_" + name.upper().replace("-", "_").replace(".", "_"))
    path = world.config.home / f"{name}.key"
    return env or (path.read_text(encoding="utf-8").strip() if path.exists() else None) or None


def unavailable(world: World, m: dict) -> str | None:
    """세션 LLM은 세션이 없어도 선택할 수 있다. 자기 차례에 갖춘다."""
    if m.get("session"):
        return None
    if m.get("argv"):
        return None if which(m["argv"][0]) else f"명령을 찾을 수 없습니다: {m['argv'][0]}"
    if not _key(world, m):
        name = m.get("key") or m["name"]
        return f"API 키가 없습니다 — {world.config.home / (name + '.key')} 파일에 넣으세요"
    return None


def validate(world: World, params: dict, role: str) -> dict:
    m = next((x for x in models(world) if x["name"] == params.get("model")), None)
    if not m:
        raise JobError(f"모델 없음: {params.get('model')!r} (가능: {[x['name'] for x in models(world)]})")
    mode = params.get("mode", "write")
    if mode not in ("write", "apply"):
        raise JobError("mode는 write 또는 apply여야 합니다")
    refs = check_references(world, params["references"]) if "references" in params else []
    if refs and m.get("vision") is not True:
        raise JobError("이 모델은 그림을 받지 않습니다")
    text = params.get("text", "")
    if not isinstance(text, str) or len(text) > MAX_NOTE:
        raise JobError(f"text 는 {MAX_NOTE}자 이내의 글")
    if mode == "apply" and (not text.strip() or not refs):
        raise JobError("apply에는 기존 text와 references가 모두 필요합니다")
    if not text.strip() and not refs:
        raise JobError(f"text 는 1~{MAX_NOTE}자의 글 (또는 references가 필요합니다)")
    why = unavailable(world, m)
    if why:
        raise JobError(why)
    guide = ""
    if params.get("workflow"):
        t = world.templates().get(params["workflow"])
        if not t:
            raise JobError(f"워크플로 없음: {params['workflow']}")
        guide = t.get("description", "")
    system = (world.config.prompts_dir.parent / "prompt-writer.md").read_text(encoding="utf-8")
    if guide:
        system += "\n\nWorkflow notes:\n" + guide
    attachments, lines = [], []
    for i, ref in enumerate(refs, 1):
        mime, ext = image_type(world.input_path(ref["ref"]))
        name = f"ref{i}{ext}"
        attachments.append({**ref, "mime": mime, "name": name})
        line = f"Reference {i}: " + "; ".join(ASPECTS[a] for a in ref["aspects"])
        if m.get("argv"):
            line += f" (image file {name} in the current directory)"
        lines.append(line)
    if lines:
        system += "\n\nReferences:\n" + "\n".join(lines)
    # 접수 시점의 지시문과 모델을 계획에 고정한다 (키는 담지 않는다).
    return {"conditions": {"mode": mode, "references": refs},
            "plan": {"model": m, "system": system, "references": attachments}}


def uses_session(job: dict) -> bool:
    return bool(job["plan"]["model"].get("session"))


def run(ctx) -> dict:
    try:
        return _run(ctx)
    except BaseException:
        if uses_session(ctx.job):
            stop_fetch(ctx)
        raise


def _run(ctx) -> dict:
    plan = ctx.job["plan"]
    m, system = plan["model"], plan["system"]
    note = ctx.params.get("text", "").strip() or "(none)"
    heading = "Existing prompt:" if ctx.job["conditions"]["mode"] == "apply" else "User note:"
    user = heading + "\n" + note
    paths = {}
    for ref in plan["references"]:
        ctx.check_cancel()
        path = ctx.world.input_path(ref["ref"])
        want, got = ref["ref"][6:], sha256_file(path)
        if got != want:
            raise JobError(f"입력 SHA-256 불일치 ({ref['name']}): 참조 {want[:12]} ≠ 파일 {got[:12]}")
        if image_type(path)[0] != ref["mime"]:
            raise JobError(f"레퍼런스 그림 종류가 접수 뒤 바뀌었습니다: {ref['name']}")
        paths[ref["name"]] = path
    text = call_model(ctx, m, system, user, paths, plan["references"])
    ctx.log(f"{m['name']}: {len(text)}자")
    return {"text": text, "model": m["name"]}


def call_model(ctx, m: dict, system: str, user: str, paths: dict | None = None, references=()) -> str:
    """모델 하나를 부르고 생각 과정을 뺀 답을 돌려준다 — 로컬 명령·HTTP·세션 LLM 세 길 모두.
    prompt.write와 video.storyboard가 같이 쓴다."""
    paths = paths or {}
    if m.get("argv"):
        out = CommandBackend(m["argv"], m["name"], ctx.world.config.gen_timeout).run(
            ctx, system + "\n\n" + user, attach=paths or None)
    else:
        content = user
        if paths:
            content = [{"type": "text", "text": user}]
            for ref in references:
                data = base64.b64encode(paths[ref["name"]].read_bytes()).decode("ascii")
                content.append({"type": "image_url", "image_url": {"url": f"data:{ref['mime']};base64,{data}"}})
        url, model, headers, timeout = m.get("url"), m.get("model"), {}, 120
        if m.get("session"):
            s = ctx.session
            if not s:
                raise JobError("세션이 없습니다")
            handoff(ctx, "llm")
            items = colabcli.bundle_models([m["bundle"]])
            ensure_models(ctx, items)
            parts = urlsplit(s["sidecar_url"])
            url = urlunsplit((parts.scheme, f"[{parts.hostname}]:11434" if ":" in parts.hostname
                              else f"{parts.hostname}:11434", "/v1/chat/completions", "", ""))
            model = next(item["llm"] for item in items if "llm" in item)
            headers = {"Host": "localhost"}
            timeout = ctx.world.config.gen_timeout
        else:
            headers = {"Authorization": f"Bearer {_key(ctx.world, m)}"}
        effort = {"reasoning_effort": m["reasoning"]} if m.get("reasoning") else {}
        try:
            r = httpx.post(url, timeout=timeout, headers=headers,
                           json={"model": model, "stream": False, **effort,
                                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}]})
        except httpx.HTTPError as e:
            raise JobError(f"{m['name']} 호출 실패: {e!r}") from None
        if r.status_code != 200:
            raise JobError(f"{m['name']} 응답 {r.status_code}: {r.text[:300]}")
        try:
            out = r.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise JobError(f"{m['name']} 응답 모양이 올바르지 않습니다: {r.text[:300]}") from None
    text = re.sub(r"<think>.*?</think>", "", out or "", flags=re.S).strip()  # 생각 과정은 버린다
    if not text:
        raise JobError(f"{m['name']} 이 빈 답을 냈습니다")
    return text
