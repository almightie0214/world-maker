"""Muse용 MCP 도구 — POST /mcp (Streamable HTTP, JSON 응답만).

도구 하나가 흐름 하나다. 세션 열기·모델 받기·GPU 넘기기·종료는 서버가 작업 차례에 알아서 하므로
여기에 그런 도구는 없다. Muse 토큰은 이 도구와 읽기만 할 수 있다 (app.py actor).
ponytail: 손으로 짠 최소 JSON-RPC — initialize·ping·tools/list·tools/call만. 서버 쪽 SSE·재개·배치 요청은
쓰는 클라이언트가 생기면 공식 mcp SDK로 바꾼다.
"""

from __future__ import annotations

import json
import time

from . import __version__, visual
from .core import JobError
from .store import TERMINAL

PROTOCOL = "2025-06-18"
WAIT_MAX = 300  # 한 번의 wait 호출 상한(초). 클라이언트의 도구 호출 기한보다 짧게.
AS = "agent"  # 작업 기록의 created_by — Muse는 agent 규칙(직접 사용 세션 종료 불가 등)을 그대로 따른다.

TOOLS = [
    {"name": "status",
     "description": "지금 상태 한 번에: 활성 세션(GPU·직접 사용), 돌고 있는 작업, 대기 수, 요금, 최근 실패 5건. "
                    "일을 시작하기 전과 막혔을 때 먼저 부른다.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "catalog",
     "description": "넣을 수 있는 것: 워크플로(파라미터·기본값·범위), 프롬프트 모델, LoKr 목록, 캐릭터 팩. "
                    "generate·write_prompt·make_character 인자는 여기 이름만 쓴다.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "generate",
     "description": "그림·영상 생성을 접수하고 작업 id를 돌려준다. 세션이 없으면 서버가 연다(H100→G4→A100). "
                    "seeds를 주면 seed마다 한 작업. axis+arms를 주면 그 파라미터 하나만 바꾼 비교 한 작업. "
                    "character(팩 id)를 주면 그 캐릭터의 정체성 LoKr·트리거가 들어간다(workflow 생략 가능). "
                    "한 장면에 여럿이면 characters(팩 id 목록, 같은 작풍)를, 어느 세계의 장면인지는 world(세계 id)를 준다. "
                    "끝은 wait로 기다린다.",
     "inputSchema": {"type": "object", "properties": {
         "workflow": {"type": "string", "description": "catalog의 워크플로 이름 (character면 생략 가능)"},
         "character": {"type": "string", "description": "정체성 LoRA를 학습한 캐릭터 팩 id"},
         "characters": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 4,
                        "description": "한 장면에 함께 나올 캐릭터 팩 id들 (character 대신)"},
         "world": {"type": "string", "description": "장면이 속한 세계 id (조건에 기록만, 그래프는 그대로)"},
         "style": {"type": "string", "description": "character의 작풍 (생략하면 기본)"},
         "values": {"type": "object", "description": "파라미터 값. 빠진 것은 기본값"},
         "seeds": {"type": "array", "items": {"type": "integer"}, "maxItems": 32},
         "axis": {"type": "string", "description": "비교할 파라미터 하나 (values에 넣지 않는다)"},
         "arms": {"type": "array", "description": "axis 값 2~16개"},
         "prompt_job": {"type": "string", "description": "프롬프트를 쓴 write_prompt 작업 id"}}}},
    {"name": "write_prompt",
     "description": "메모나 레퍼런스(input:<sha256>, POST /inputs로 올린 것)로 생성 프롬프트를 쓴다. 작업 id를 돌려준다.",
     "inputSchema": {"type": "object", "required": ["model"], "properties": {
         "model": {"type": "string"}, "text": {"type": "string"}, "workflow": {"type": "string"},
         "mode": {"type": "string", "enum": ["write", "apply"]},
         "references": {"type": "array", "items": {"type": "object", "properties": {
             "ref": {"type": "string"},
             "aspects": {"type": "array", "items": {"type": "string",
                                                     "enum": ["content", "composition", "style", "identity"]}}}}}}}},
    {"name": "make_character",
     "description": "캐릭터를 through까지 무인 진행한다(생성·감사·학습). 출발은 slots·world·pack 중 정확히 하나. "
                    "작업 id를 돌려준다.",
     "inputSchema": {"type": "object", "required": ["through"], "properties": {
         "through": {"type": "string", "enum": ["character", "bake"]},
         "slots": {"type": "object", "description": "새로: {genre, world, lore} 문자열"},
         "world": {"type": "string"}, "pack": {"type": "string", "description": "기존 팩에서 이어서"},
         "style": {"type": "string", "description": "그림 작풍(catalog의 styles). 주면 레퍼런스 선정·정체성 LoRA까지"},
         "model": {"type": "string"}, "gpu": {"type": "string"}}}},
    {"name": "video_storyboard",
     "description": "키프레임 영상 0단계: 아이디어로 장면 목록(유지할 것·키프레임·구간)을 LLM이 쓴다. 결과는 프롬프트 검수를 "
                    "통과한 것만 나온다(걸리면 이유를 붙여 한 번 다시 쓴다). 성공한 작업 id를 video_stills의 storyboard로 준다.",
     "inputSchema": {"type": "object", "required": ["model", "idea"], "properties": {
         "model": {"type": "string", "description": "catalog의 prompt_models 이름"},
         "idea": {"type": "string"}, "character": {"type": "string"},
         "keyframes": {"type": "integer", "minimum": 2, "maximum": 16}, "seconds": {"type": "integer"}}}},
    {"name": "video_stills",
     "description": "키프레임 영상 1단계: 키프레임(3~5초 간격의 장면) 스틸샷 후보를 만들고 자동 검수한다. 접수 전에 프롬프트 검수 — "
                    "constants(옷·장소·빛)가 모든 키프레임에 있어야 한다. character면 대표 얼굴과 비교해 키프레임마다 고른다. "
                    "judge(그림 보는 모델)를 주면 후보마다 constants가 실제로 보이는지도 판정한다. "
                    "segments를 같이 주면 자동 검수가 다 통과했을 때 영상화까지 접수한다. "
                    "wait 결과의 result.review가 needs_review면 video_render에 picks로 고른다.",
     "inputSchema": {"type": "object", "properties": {
         "storyboard": {"type": "string", "description": "video_storyboard 작업 id (주면 keyframes·constants·segments를 주지 않는다)"},
         "keyframes": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 16,
                       "description": "키프레임마다의 장면 프롬프트 (차례대로)"},
         "constants": {"type": "array", "items": {"type": "string"},
                       "description": "모든 키프레임에 그대로 있어야 하는 옷·장소·빛. 일부러 없으면 []"},
         "character": {"type": "string"}, "style": {"type": "string"},
         "workflow": {"type": "string", "description": "character가 없을 때의 그림 워크플로"},
         "values": {"type": "object"}, "candidates": {"type": "integer", "minimum": 1, "maximum": 4},
         "judge": {"type": "string", "description": "catalog의 prompt_models 중 judge: true인 것(그림을 받는 모델, 세션 LLM이면 같은 세션 GPU를 넘겨 쓴다)"},
         "segments": {"type": "array", "description": "키프레임 사이마다 {prompt: 움직임, seconds: 3~5}"}}}},
    {"name": "video_render",
     "description": "키프레임 영상 2단계: 고른 스틸 쌍 사이를 영상으로 만들고 한 편으로 잇는다. picks({키프레임 번호: 후보 이름})로 "
                    "자동 선택을 덮거나 검수 못 한 키프레임을 채운다.",
     "inputSchema": {"type": "object", "required": ["stills", "segments"], "properties": {
         "stills": {"type": "string", "description": "video_stills 작업 id"},
         "segments": {"type": "array", "description": "키프레임 사이마다 {prompt, seconds 3~5}"},
         "picks": {"type": "object"}, "values": {"type": "object"}}}},
    {"name": "wait",
     "description": f"작업들이 끝날 때까지 기다린다(최대 timeout초, 상한 {WAIT_MAX}). 끝나지 않았으면 그대로 다시 부른다. "
                    "각 작업의 상태·오류·마지막 로그 줄·결과 파일(이름·sha256·받을 경로)을 돌려준다.",
     "inputSchema": {"type": "object", "required": ["jobs"], "properties": {
         "jobs": {"type": "array", "items": {"type": "string"}, "minItems": 1},
         "timeout": {"type": "integer", "minimum": 0, "maximum": WAIT_MAX}}}},
    {"name": "cancel",
     "description": "작업 하나를 취소한다.",
     "inputSchema": {"type": "object", "required": ["job"], "properties": {"job": {"type": "string"}}}},
]


def _last_line(world, jid: str) -> str:
    text, _ = world.jobs.read_log(jid)
    lines = text.strip().splitlines()
    return lines[-1] if lines else ""


def job_view(world, jid: str) -> dict:
    job = world.jobs.get(jid)
    if not job:
        raise JobError(f"작업 없음: {jid}")
    view = {"id": jid, "kind": job["kind"], "state": job["state"], "error": job["error"],
            "error_code": job.get("error_code"),
            "session_id": job.get("session_id"), "last_log": _last_line(world, jid),
            "outputs": [{"name": o["name"], "sha256": o["sha256"], "verified": o.get("verified"),
                         "url": f"/jobs/{jid}/outputs/{o['name']}"}
                        for o in job["outputs"] if "trashed_at" not in o]}
    start = world.jobs.get(job["runtime"].get("start") or "")
    if start and job["state"] == "queued":  # 세션을 기다리는 중이면 그 시작의 진행을 같이 보여 준다
        view["waiting_for"] = {"id": start["id"], "state": start["state"],
                               "stage": start.get("start_stage"), "last_log": _last_line(world, start["id"])}
    if job["result"] is not None and job["kind"] != "gen.image":
        view["result"] = job["result"]
    return view


def _submit_all(world, specs: list[tuple[str, dict]]) -> list[str]:
    """여러 작업을 접수한다. 하나라도 거절되면 앞서 넣은 것을 취소해 반쯤 들어간 묶음을 남기지 않는다."""
    done = []
    try:
        for kind, params in specs:
            done.append(world.submit(kind, params, AS)["id"])
    except BaseException:
        for jid in done:
            try:
                world.cancel(jid, AS)
            except (JobError, PermissionError):
                pass
        raise
    return done


def _pick(args: dict, keys: tuple[str, ...]) -> dict:
    return {k: args[k] for k in keys if args.get(k) is not None}


def call(world, name: str, args: dict) -> object:
    if name == "status":
        state = world.state()
        failed = [j for j in world.jobs.all() if j["state"] == "failed"][-5:]
        return {"sessions": [{k: s.get(k) for k in ("id", "gpu", "age_minutes", "direct_use_at", "report_due")}
                             for s in state["sessions"]],
                "jobs": state["jobs"], "running": state["running"], "billing": state["billing"],
                "recent_failed": [{"id": j["id"], "kind": j["kind"], "error": j["error"],
                                   "at": j["updated_at"]} for j in reversed(failed)]}
    if name == "catalog":
        from .kinds import prompt
        from .workflows import public_view
        return {"workflows": [public_view(t) for t in world.templates().values()],
                "prompt_models": [{"name": m["name"], "note": prompt.unavailable(world, m),
                                   "judge": m.get("vision") is True}
                                  for m in prompt.models(world)],
                "loras": [lo["name"] for lo in world.list_loras()],
                "styles": {name: {"workflow": s["workflow"], "trainable": bool(s.get("profile") and s.get("lora_param"))}
                           for name, s in visual.load()["styles"].items()},
                "packs": [{k: p[k] for k in ("id", "name", "stages", "stale", "identity_styles")} for p in world.packs.all()],
                "worlds": [{"id": w["id"], "name": w["name"], "cast": w["cast"]} for w in world.packs.worlds()]}
    if name == "generate":
        base = _pick(args, ("workflow", "prompt_job", "character", "characters", "style", "world"))
        values = dict(args.get("values") or {})
        if args.get("axis") is not None or args.get("arms") is not None:
            if args.get("seeds"):
                raise JobError("seeds와 axis·arms는 함께 쓰지 않습니다. 비교는 seed를 values에 고정합니다.")
            specs = [("gen.ab", {**base, **_pick(args, ("axis", "arms")), "values": values})]
        else:
            seeds = args.get("seeds") or [None]
            specs = [("gen.image", {**base, "values": values if s is None else {**values, "seed": s}})
                     for s in seeds]
        return {"jobs": _submit_all(world, specs)}
    if name == "write_prompt":
        params = _pick(args, ("model", "text", "workflow", "mode", "references"))
        return {"jobs": _submit_all(world, [("prompt.write", params)])}
    if name == "make_character":
        params = _pick(args, ("through", "slots", "world", "pack", "style", "model", "gpu"))
        return {"jobs": _submit_all(world, [("pipeline.run", params)])}
    if name == "video_stills":
        params = _pick(args, ("storyboard", "keyframes", "constants", "character", "style", "workflow", "values",
                              "candidates", "segments", "judge"))
        return {"jobs": _submit_all(world, [("video.stills", params)])}
    if name == "video_storyboard":
        params = _pick(args, ("model", "idea", "character", "keyframes", "seconds"))
        return {"jobs": _submit_all(world, [("video.storyboard", params)])}
    if name == "video_render":
        params = _pick(args, ("stills", "segments", "picks", "values"))
        return {"jobs": _submit_all(world, [("video.render", params)])}
    if name == "wait":
        jobs = args.get("jobs")
        if not isinstance(jobs, list) or not jobs or not all(isinstance(j, str) for j in jobs):
            raise JobError("jobs는 작업 id 목록이어야 합니다.")
        deadline = time.monotonic() + min(max(int(args.get("timeout", 60)), 0), WAIT_MAX)
        while True:
            seq = world.events.seq  # 조회와 대기 사이의 변경을 놓치지 않는다
            views = [job_view(world, j) for j in jobs]
            done = all(v["state"] in TERMINAL for v in views)
            left = deadline - time.monotonic()
            if done or left <= 0 or world.events.closed:
                return {"done": done, "jobs": views}
            world.events.wait(seq, left)  # 폴링 대신 변경 알림에 깬다
    if name == "cancel":
        world.cancel(args.get("job", ""), AS)
        return job_view(world, args["job"])
    raise KeyError(name)


def handle(world, msg: dict) -> dict | None:
    """JSON-RPC 메시지 하나. 알림(id 없음)은 None."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "잘못된 요청"}}
    if "id" not in msg:
        return None
    mid, method, params = msg["id"], msg["method"], msg.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    if method == "initialize":
        return ok({"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "world-maker", "version": __version__},
                   "instructions": "status로 시작한다. 생성·캐릭터는 도구 하나로 접수하고 wait로 기다린다. "
                                   "세션·모델·종료는 서버가 한다. 실패는 wait/status의 error와 last_log를 그대로 보고한다."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"모르는 도구: {name}"}}
        try:
            text = json.dumps(call(world, name, args), ensure_ascii=False)
            return ok({"content": [{"type": "text", "text": text}], "isError": False})
        except (JobError, PermissionError, KeyError, ValueError, TypeError) as e:
            # 거절 사유는 도구 결과로 돌려준다 — Muse가 읽고 인자를 고치거나 사용자에게 보고한다.
            return ok({"content": [{"type": "text", "text": f"거절: {e}"}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"모르는 메서드: {method}"}}
