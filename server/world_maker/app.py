"""제어 API + UI. 사용자(UI)와 에이전트(API)가 같은 작업 객체를 다룬다."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from contextlib import asynccontextmanager
from html import escape
from queue import Empty

import uvicorn

from fastapi import Body, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import __version__
from .core import JobError, QuotaError, World
from .packs import PackError
from .presets import PresetError
from .datasets import DatasetError
from .webbuild import WebBuild
from .worker import Worker

MAX_INPUT_BYTES = 64 * 1024 * 1024


class SessionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    comfy_url: str
    sidecar_url: str | None = None
    sidecar_token: str | None = None
    gpu: str



class JobIn(BaseModel):
    kind: str
    params: dict = Field(default_factory=dict)


def _public_job(job: dict) -> dict:
    public = {k: v for k, v in job.items() if k not in ("runtime", "plan")}
    public["outputs"] = [o for o in job["outputs"] if "trashed_at" not in o]
    return public


class AppServer(uvicorn.Server):
    def handle_exit(self, sig, frame) -> None:
        # uvicorn은 연결 종료를 기다린 뒤 lifespan을 끝낸다. 열린 SSE부터 깨운다.
        self.config.app.state.world.events.close()
        super().handle_exit(sig, frame)


def create_app(world: World, *, start_worker: bool = True, web_build: WebBuild | None = None) -> FastAPI:
    if web_build is None:
        web_build = WebBuild(ok=False, built=False, error="화면 빌드를 실행하지 않았습니다.",
                             log=world.config.web_dir / "build.log", dist=None)
    tokens = world.config.tokens()
    # 줄(lane)마다 워커 하나: 생성 작업이 원격에 묶여도 제어 작업(세션 종료)은 따로 돈다.
    workers = {lane: Worker(world, lane) for lane in sorted({k.lane for k in world.kinds.values()})}

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            for w in workers.values():
                w.start()
            world.monitor.start()
        try:
            yield
        finally:
            world.events.close()
            world.monitor.stop()
            for w in workers.values():
                w.stop()

    app = FastAPI(title="world-maker", version=__version__, lifespan=lifespan)
    app.state.world, app.state.workers = world, workers

    def role(authorization: str = Header(default="")) -> str:
        tok = authorization.removeprefix("Bearer ").strip()
        raw = tok.encode("utf-8", "surrogateescape")  # 비 ASCII 헤더도 500 없이 거절
        r = next((role for known, role in tokens.items() if hmac.compare_digest(known.encode(), raw)), None)
        if not r:
            raise HTTPException(401, "토큰이 없거나 올바르지 않습니다.")
        return r

    def actor(request: Request, r: str = Depends(role)) -> str:
        if r == "runtime":
            raise HTTPException(403, "runtime 토큰은 세션 등록만 할 수 있습니다.")
        if r == "muse":
            # Muse는 정해진 도구로만 움직인다: 쓰기는 /mcp, 예외는 레퍼런스 올리기 하나.
            if request.method != "GET" and request.url.path != "/inputs":
                raise HTTPException(403, "muse 토큰은 읽기와 MCP 도구(/mcp)만 쓸 수 있습니다.")
            return "agent"
        return r

    def bad(e: Exception):
        raise HTTPException(400, str(e))

    def get_job(jid: str) -> dict:
        job = world.jobs.get(jid)
        if not job:
            raise HTTPException(404, "작업 없음")
        return job

    # ---------- 상태 ----------
    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/ui-build")
    def ui_build(_: str = Depends(role)):
        return {"ok": web_build.ok, "built": web_build.built, "error": web_build.error,
                "log": str(web_build.log) if web_build.log is not None else None}

    @app.get("/me")
    def me(r: str = Depends(role), _: str = Depends(actor)):
        return {"role": r}

    @app.get("/state")
    def state(_: str = Depends(actor)):
        return world.state()

    @app.get("/settings")
    def settings(_: str = Depends(actor)):
        return world.settings()

    @app.put("/settings")
    def save_settings(body: object = Body(default=None), r: str = Depends(actor)):
        try:
            return world.save_settings(body, r)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.get("/billing")
    def billing(refresh: bool = False, _: str = Depends(actor)):
        if refresh:
            world.monitor.kick()  # 다음 감시 주기를 당긴다. 응답은 늘 마지막으로 읽은 값.
        return world.monitor.billing()

    @app.get("/events")
    async def events(_: str = Depends(actor)):
        async def stream():
            subscription = world.events.subscribe()
            try:
                yield "data: " + json.dumps({"type": "hello", "seq": subscription.seq}) + "\n\n"
                while True:
                    try:
                        event = await asyncio.to_thread(subscription.get, 15.0)
                    except Empty:
                        yield ": ping\n\n"
                        continue
                    if event is None:
                        return
                    yield "data: " + json.dumps(event, ensure_ascii=False) + "\n\n"
            finally:
                # 취소된 to_thread의 blocking get도 close로 깨워 스레드를 남기지 않는다.
                subscription.close()

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # ---------- Muse 도구 (MCP) ----------
    @app.post("/mcp")
    async def mcp_post(request: Request, r: str = Depends(role)):
        from . import mcp
        if r == "runtime":
            raise HTTPException(403, "runtime 토큰은 세션 등록만 할 수 있습니다.")
        try:
            msg = await request.json()
        except ValueError:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "JSON 아님"}},
                                status_code=400)
        reply = await asyncio.to_thread(mcp.handle, world, msg)  # wait 도구가 잠들어도 이벤트 루프를 막지 않게
        return Response(status_code=202) if reply is None else JSONResponse(reply)

    @app.get("/mcp")
    def mcp_get():
        return Response(status_code=405, headers={"Allow": "POST"})  # 서버 쪽 SSE 스트림은 없다

    # ---------- 세션 ----------
    @app.get("/sessions")
    def sessions(probe: bool = False, archived: bool = False, _: str = Depends(actor)):
        return [world.public_session(s, probe=probe) for s in reversed(world.sessions.all())
                if bool(s.get("archived")) == archived]

    @app.post("/sessions/{sid}/archive")
    def archive_session(sid: str, archived: bool = True, r: str = Depends(actor)):
        if not world.sessions.get(sid):
            raise HTTPException(404, "세션 없음")
        try:
            return world.public_session(world.archive_session(sid, r, archived))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.post("/sessions/{sid}/direct-use")
    def mark_direct_use(sid: str, on: bool = True, r: str = Depends(actor)):
        if not world.sessions.get(sid):
            raise HTTPException(404, "세션 없음")
        try:
            return world.public_session(world.mark_direct_use(sid, r, on))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.post("/sessions", status_code=201)
    def add_session(body: SessionIn, r: str = Depends(role)):
        try:
            s = world.register_session(**body.model_dump(), created_by=r)
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)
        world.monitor.kick()
        return world.public_session(s)

    @app.get("/sessions/{sid}")
    def get_session(sid: str, _: str = Depends(actor)):
        s = world.sessions.get(sid)
        if not s:
            raise HTTPException(404, "세션 없음")
        return world.public_session(s, probe=True)

    @app.post("/sessions/{sid}/stop", status_code=202)
    def stop_session(sid: str, r: str = Depends(actor)):
        if not world.sessions.get(sid):
            raise HTTPException(404, "세션 없음")
        try:
            return _public_job(world.submit("session.stop", {"session_id": sid}, r))
        except JobError as e:
            bad(e)

    @app.get("/models")
    def models(_: str = Depends(actor)):
        from .colabcli import GPUS, load_models
        return {"gpus": sorted(GPUS), "bundles": load_models()}

    @app.get("/kiln/profile")
    def kiln_profile(_: str = Depends(actor)):
        from .colabcli import GPUS
        from .kiln import artifacts, profile
        data = profile.load()
        return {"default_model": data["default_model"], "default_gpu": data["default_gpu"],
                "models": list(data["models"]), "gpus": sorted(GPUS),
                "methods": list(profile.METHODS), "quant_formats": list(profile.QUANT_FORMATS),
                "transports": list(artifacts.TRANSPORTS)}

    @app.get("/visual/profile")
    def visual_profile(_: str = Depends(actor)):
        from . import visual
        data = visual.load()

        def blocked(s):  # 학습을 못 하는 이유 (화면이 버튼 옆에 그대로 보인다)
            if not s.get("lora_param"):
                return "이 작풍의 워크플로에 LoKr 자리가 없습니다"
            if not s.get("profile"):
                return "colab/visual.json에 이 작풍의 학습 프로필이 없습니다"
            return None
        return {"default_style": data["default_style"],
                "styles": {name: {"workflow": s["workflow"], "trainer": s["trainer"], "train_blocked": blocked(s),
                                  "lora_param": s.get("lora_param"), "steps": s["steps"]}
                           for name, s in data["styles"].items()}}

    @app.post("/video/review")
    def video_review(body: object = Body(default=None), _: str = Depends(actor)):
        """프롬프트 검수만 한다(접수 없음). 화면은 규칙을 따로 갖지 않고 이것을 부른다 — 규칙은 video.review_prompts 한 곳."""
        from .kinds import video
        b = body if isinstance(body, dict) else {}
        return {"problems": video.review_prompts(b.get("constants"), b.get("keyframes"), b.get("segments"),
                                                 world.templates().get(video.DEFAULT_RENDER))}

    # ---------- 작업 ----------
    @app.get("/kinds")
    def kinds(_: str = Depends(actor)):
        names = {str: "string", dict: "object", list: "array", int: "integer"}
        return [{"kind": k.name, "gate": k.gate, "needs_session": k.needs_session, "lane": k.lane,
                 "params": {p: names.get(t, t.__name__) for p, t in k.params.items()}}
                for k in world.kinds.values()]

    @app.post("/jobs", status_code=202)
    def submit(body: JobIn, r: str = Depends(actor)):
        try:
            return _public_job(world.submit(body.kind, body.params, r))
        except PermissionError as e:  # 역할로 금지된 것(에이전트의 graph 직접 지정 등)
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.get("/jobs")
    def jobs(state: list[str] | None = Query(default=None), limit: int = Query(100, ge=1, le=1000),
             archived: bool = False, session_id: str | None = None,
             kind: list[str] | None = Query(default=None), _: str = Depends(actor)):
        items = [j for j in world.jobs.all()
                 if (not state or j["state"] in state) and bool(j.get("archived")) == archived
                 and (not kind or j["kind"] in kind)
                 and (not session_id or j.get("session_id") == session_id)]
        return [_public_job(j) for j in reversed(items[-limit:])]

    @app.post("/jobs/{jid}/archive")
    def archive_job(jid: str, archived: bool = True, r: str = Depends(actor)):
        get_job(jid)
        try:
            return _public_job(world.archive_job(jid, r, archived))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.post("/jobs/archive-finished")
    def archive_finished(r: str = Depends(actor)):
        try:
            return {"archived": world.archive_finished_jobs(r)}
        except PermissionError as e:
            raise HTTPException(403, str(e))

    @app.get("/jobs/{jid}")
    def job(jid: str, _: str = Depends(actor)):
        return _public_job(get_job(jid))

    @app.post("/jobs/{jid}/cancel")
    def cancel(jid: str, r: str = Depends(actor)):
        get_job(jid)
        try:
            return _public_job(world.cancel(jid, r))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.post("/jobs/{jid}/confirm")
    def confirm(jid: str, r: str = Depends(actor)):
        get_job(jid)
        try:
            return _public_job(world.confirm(jid, r))
        except PermissionError as e:
            raise HTTPException(403, str(e))
        except JobError as e:
            bad(e)

    @app.get("/jobs/{jid}/logs", response_class=PlainTextResponse)
    def logs(jid: str, offset: int = 0, _: str = Depends(actor)):
        get_job(jid)
        text, end = world.jobs.read_log(jid, max(0, offset))
        return PlainTextResponse(text, headers={"X-Log-Offset": str(end)})

    # 휴지통 판정·변경은 World가 소유한다. 이 경계에서만 HTTP 응답으로 바꾼다.
    def outputs_write(operation, r: str):
        try:
            return operation(r)
        except JobError as e:
            bad(e)
        except (OSError, ValueError) as e:
            raise HTTPException(500, str(e))

    @app.post("/outputs/trash")
    def trash_outputs(body: object = Body(default=None), r: str = Depends(actor)):
        items = body.get("items") if isinstance(body, dict) else None
        return {"trashed": outputs_write(lambda r: world.trash_outputs(items, r), r)}

    @app.post("/outputs/restore")
    def restore_outputs(body: object = Body(default=None), r: str = Depends(actor)):
        items = body.get("items") if isinstance(body, dict) else None
        return {"restored": outputs_write(lambda r: world.restore_outputs(items, r), r)}

    @app.get("/trash")
    def trash(_: str = Depends(role)):
        return [{"job": _public_job(item["job"]), "output": item["output"]} for item in world.trash()]

    @app.post("/trash/empty")
    def empty_trash(r: str = Depends(actor)):
        return {"deleted": outputs_write(world.empty_trash, r)}

    @app.get("/jobs/{jid}/trash/{name:path}")
    def trash_output(jid: str, name: str, _: str = Depends(role)):
        if not any(item["job"]["id"] == jid and item["output"]["name"] == name for item in world.trash()):
            raise HTTPException(404, "휴지통 결과 없음")
        return output_file(jid, name)

    @app.get("/jobs/{jid}/outputs/{name:path}")
    def output(jid: str, name: str, _: str = Depends(actor)):
        job = _public_job(get_job(jid))
        if name not in {o["name"] for o in job["outputs"]}:
            raise HTTPException(404, "결과 없음")
        return output_file(jid, name)

    def output_file(jid: str, name: str):
        base = (world.config.outputs_dir / jid / "files").resolve()
        path = (base / name).resolve()
        if base not in path.parents or not path.is_file():
            raise HTTPException(404, "결과 없음")
        return FileResponse(path)

    @app.get("/jobs/{jid}/manifest")
    def manifest(jid: str, _: str = Depends(actor)):
        get_job(jid)
        path = world.config.outputs_dir / jid / "manifest.json"
        if not path.is_file():
            raise HTTPException(404, "매니페스트 없음 (작업이 끝나면 생김)")
        return FileResponse(path, media_type="application/json")

    @app.get("/pipeline")
    def pipeline_status(_: str = Depends(actor)):
        from .kinds import pipeline
        return pipeline.status(world)

    # ---------- 캐릭터 팩 ----------
    @app.exception_handler(PackError)
    async def pack_error(request: Request, exc: PackError):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @app.post("/packs", status_code=201)
    def create_pack(body: dict = Body(...), r: str = Depends(actor)):
        if body.get("mode", "manual") == "auto":
            raise PackError("auto는 factory.generate만 쓸 수 있습니다.")
        return world.packs.create(body.get("concept"), body.get("token"),
                                  body.get("mode", "manual"), body.get("from_job"), r)

    @app.get("/packs")
    def packs(_: str = Depends(actor)):
        return world.packs.all()

    @app.get("/packs/{pack}")
    def pack(pack: str, _: str = Depends(actor)):
        return world.packs.get(pack)

    @app.get("/packs/{pack}/benchmark")
    def pack_benchmark(pack: str, _: str = Depends(actor)):
        return world.packs.benchmark(pack)

    @app.get("/packs/{pack}/runs/{run}/report")
    def pack_run_report(pack: str, run: str, _: str = Depends(actor)):
        data = world.packs.run_file(pack, run, "report.md")
        return PlainTextResponse(data.decode("utf-8"), media_type="text/markdown; charset=utf-8")

    @app.get("/packs/{pack}/runs/{run}/adapter")
    def pack_run_adapter(pack: str, run: str, _: str = Depends(actor)):
        meta = world.packs.run_meta(pack, run)
        path = world.packs.run_adapter(pack, run)
        if not path.is_file():
            raise HTTPException(404, "어댑터 없음")
        headers = {"X-Sha256": meta["adapter"]["sha256"]} if meta.get("adapter") else {}
        return FileResponse(path, media_type="application/x-tar",
                            filename=f"{pack}-{run}-adapter.tar", headers=headers)

    @app.get("/packs/{pack}/runs/{run}/exports")
    def pack_run_exports(pack: str, run: str, _: str = Depends(actor)):
        return world.packs.run_exports(pack, run)

    @app.get("/packs/{pack}/runs/{run}/exports/{name}")
    def pack_run_export_file(pack: str, run: str, name: str, _: str = Depends(actor)):
        path = world.packs.run_export_file(pack, run, name)
        return FileResponse(path, media_type="application/octet-stream", filename=path.name)

    @app.get("/character-chat")
    def character_chat_status(_: str = Depends(actor)):
        from .kiln import chat
        return chat.status()

    @app.post("/packs/{pack}/runs/{run}/chat")
    def pack_run_chat(pack: str, run: str, body: object = Body(default=None), _: str = Depends(actor)):
        from .kiln import chat
        return chat.chat(world, pack, run, body)

    @app.get("/packs/{pack}/files/{path:path}")
    def pack_file(pack: str, path: str, _: str = Depends(actor)):
        data, sha = world.packs.read(pack, path)
        return Response(data, media_type="application/octet-stream", headers={"X-Sha256": sha})

    @app.put("/packs/{pack}/files/{path:path}")
    async def put_pack_file(pack: str, path: str, request: Request, mode: str = "manual",
                            from_job: str | None = None, x_sha256: str | None = Header(default=None),
                            x_base_sha256: str | None = Header(default=None), r: str = Depends(actor)):
        data = await request.body()
        return await asyncio.to_thread(world.packs.write, pack, path, data, sha256=x_sha256,
                                       base_sha256=x_base_sha256, mode=mode, from_job=from_job, by=r)

    @app.get("/pack-registry/{name}")
    def registry(name: str, _: str = Depends(actor)):
        data, sha = world.packs.registry_read(name)
        return Response(data, media_type="application/json", headers={"X-Sha256": sha})

    @app.put("/pack-registry/{name}")
    async def put_registry(name: str, request: Request, x_sha256: str | None = Header(default=None),
                           x_base_sha256: str | None = Header(default=None), _: str = Depends(actor)):
        data = await request.body()
        return await asyncio.to_thread(world.packs.registry_write, name, data,
                                       sha256=x_sha256, base_sha256=x_base_sha256)

    # ---------- 폼 프리셋 ----------
    @app.exception_handler(PresetError)
    async def preset_error(request: Request, exc: PresetError):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @app.get("/form-presets")
    def form_presets(_: str = Depends(actor)):
        return world.form_presets.all()

    @app.post("/form-presets", status_code=201)
    def create_form_preset(body: object = Body(default=None), r: str = Depends(actor)):
        return world.form_presets.create(body, r)

    @app.put("/form-presets/{pid}")
    def update_form_preset(pid: str, body: object = Body(default=None), r: str = Depends(actor)):
        return world.form_presets.update(pid, body, r)

    @app.delete("/form-presets/{pid}", status_code=204)
    def delete_form_preset(pid: str, base_revision: str | None = None, _: str = Depends(actor)):
        try:
            revision = int(base_revision) if base_revision is not None else None
        except ValueError:
            raise PresetError("base_revision은 1 이상의 정수여야 합니다.") from None
        world.form_presets.delete(pid, revision)
        return Response(status_code=204)

    # ---------- 입력·자원 ----------
    @app.post("/inputs", status_code=201)
    async def upload_input(file: UploadFile = File(...), _: str = Depends(actor)):
        data = await file.read(MAX_INPUT_BYTES + 1)
        if len(data) > MAX_INPUT_BYTES:
            raise HTTPException(413, "입력 파일이 너무 큽니다 (64MiB 한도).")
        try:
            return await asyncio.to_thread(world.save_input, data, file.filename or "input.bin")
        except QuotaError as e:
            raise HTTPException(507, str(e))

    @app.post("/inputs/from-output", status_code=201)
    def input_from_output(body: object = Body(default=None), _: str = Depends(actor)):
        """작업 결과 그림을 입력 저장소로 복사한다 — 데이터셋·레퍼런스에 결과를 쓰는 길. SHA-256을 대조한다."""
        if not isinstance(body, dict) or set(body) != {"job", "name"} or not all(isinstance(v, str) for v in body.values()):
            raise HTTPException(400, "본문은 {job, name} 이어야 합니다.")
        job = _public_job(get_job(body["job"]))
        out = next((o for o in job["outputs"] if o["name"] == body["name"]), None)
        if not out:
            raise HTTPException(404, "결과 없음")
        base = (world.config.outputs_dir / body["job"] / "files").resolve()
        path = (base / body["name"]).resolve()
        if base not in path.parents or not path.is_file():
            raise HTTPException(404, "결과 없음")
        data = path.read_bytes()
        if out.get("sha256") and hashlib.sha256(data).hexdigest() != out["sha256"]:
            raise HTTPException(409, "결과 파일의 SHA-256이 기록과 다릅니다.")
        try:
            return world.save_input(data, body["name"])
        except QuotaError as e:
            raise HTTPException(507, str(e))

    # ---------- 데이터셋 ----------
    @app.exception_handler(DatasetError)
    async def dataset_error(request: Request, exc: DatasetError):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @app.get("/datasets")
    def datasets(_: str = Depends(actor)):
        return world.datasets.all()

    @app.post("/datasets", status_code=201)
    def create_dataset(body: object = Body(default=None), r: str = Depends(actor)):
        return world.datasets.create(body, r)

    @app.get("/datasets/{did}")
    def get_dataset(did: str, _: str = Depends(actor)):
        return world.datasets.get(did)

    @app.put("/datasets/{did}")
    def update_dataset(did: str, body: object = Body(default=None), r: str = Depends(actor)):
        return world.datasets.update(did, body, r)

    @app.delete("/datasets/{did}", status_code=204)
    def delete_dataset(did: str, base_revision: str | None = None, _: str = Depends(actor)):
        try:
            revision = int(base_revision) if base_revision is not None else None
        except ValueError:
            raise DatasetError("base_revision은 1 이상의 정수여야 합니다.") from None
        world.datasets.delete(did, revision)
        return Response(status_code=204)

    @app.get("/inputs/{sha}")
    def get_input(sha: str, _: str = Depends(actor)):
        try:
            return FileResponse(world.input_path(f"input:{sha}"))
        except JobError as e:
            raise HTTPException(404, str(e))

    @app.get("/prompt-models")
    def prompt_models(_: str = Depends(actor)):
        """prompt.write 가 받는 모델 (prompts/models.json). note: 지금 쓸 수 없는 이유.
        judge: 스틸 내용 판정에 쓸 수 있는가(그림을 받는가)."""
        from .kinds import prompt
        return [{"name": m["name"], "note": prompt.unavailable(world, m),
                 "judge": m.get("vision") is True} for m in prompt.models(world)]

    @app.get("/workflows")
    def workflows(_: str = Depends(actor)):
        from .colabcli import load_models
        from .workflows import public_view
        catalog = load_models()
        return [public_view(t, catalog) for t in world.templates().values()]

    @app.get("/loras")
    def loras(_: str = Depends(actor)):
        return world.list_loras()

    @app.get("/loras/{name}")
    def lora(name: str, _: str = Depends(actor)):
        try:
            return world.lora_info(name)  # 접수 기록(conditions.files)과 대조할 수 있게 SHA-256 을 계산해 준다
        except JobError as e:
            raise HTTPException(404, str(e))

    # ---------- UI ----------
    fresh = {"Cache-Control": "no-cache"}
    if web_build.dist is not None:
        # index와 자산 모두 매번 재검증(ETag)한다.

        class UiFiles(StaticFiles):
            def file_response(self, *args, **kwargs):
                response = super().file_response(*args, **kwargs)
                response.headers.update(fresh)
                return response

        app.mount("/ui", UiFiles(directory=web_build.dist), name="ui")

        @app.get("/", include_in_schema=False)
        def index(request: Request):
            return FileResponse(web_build.dist / "index.html", headers=fresh)
    else:
        @app.get("/", include_in_schema=False)
        def notice():
            error = escape(web_build.error or "성공한 화면 빌드가 없습니다.")
            log = escape(str(web_build.log)) if web_build.log is not None else "없음"
            return HTMLResponse(
                '<!doctype html><html lang="ko"><meta charset="utf-8">'
                '<title>화면 빌드 실패</title><h1>화면 빌드 실패</h1>'
                f'<p>{error}</p><p>기록: {log}</p>'
                '<p>API 서버는 정상 실행 중입니다. 다음 명령으로 빌드를 확인한 뒤 서버를 다시 켜세요.</p>'
                '<pre>cd web &amp;&amp; npm ci &amp;&amp; npm run build</pre></html>',
                headers=fresh,
            )

    return app
