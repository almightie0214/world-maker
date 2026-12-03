"""팩의 지금 상태에서 다음 단위를 접수하는 무인 실행. 판정과 쓰기는 자식 kind가 맡는다."""
from __future__ import annotations

import json

from ..core import JobError
from ..packs import CANON, DATASET
from ..kiln import profile
from ..store import TERMINAL
from . import generate, visual

STOPS = ("character", "bake")
VISUAL_STEPS = ("screen", "identity")


def _start(job):
    """팩 없이 시작한 실행의 출발점: 자유 slots 또는 고른 세계."""
    return job["params"].get("slots"), job["params"].get("world")


def status(world) -> list[dict]:
    """팩·작업의 현재 기록을 읽기만 하며 화면과 API가 공유할 진행 줄을 만든다."""
    def run_view(job):
        if job is None:
            return None
        rt, conditions = job["runtime"], job["conditions"]
        stop = rt.get("stop")
        return {"job": job["id"], "state": job["state"], "through": conditions["through"],
                "slots": job["params"].get("slots"), "world": job["params"].get("world"),
                "model": conditions["model"],
                **({"style": conditions["style"]} if conditions.get("style") else {}),
                "gpu": conditions["gpu"], "step": rt.get("step"),
                "stop": {k: stop[k] for k in ("at", "reason", "job")} if stop is not None else None,
                "created_at": job["created_at"]}

    # 팩 쓰기도 이 순서로 작업 저장소를 읽는다. 같은 조회 안에서 버전·판정·실행을 맞춘다.
    with world.packs.lock, world.jobs.lock:
        jobs = world.jobs.all()
        pipelines = [j for j in jobs if j["kind"] == "pipeline.run"]
        latest = {}
        unbound = []
        for index, job in enumerate(pipelines):
            if job["archived"]:
                continue
            pack = job["runtime"].get("pack")
            if pack is None and job["state"] == "queued":
                pack = job["params"].get("pack")
            if pack is not None:
                latest[pack] = job
            elif job["state"] in ("queued", "running"):
                unbound.append(job)
            elif job["state"] == "failed" and "pack" not in job["params"]:
                start = _start(job)
                # 보관은 표시 후보만 제외한다. 뒤 실행의 접수 사실은 보관해도 남는다.
                if not any("pack" not in later["params"] and _start(later) == start
                           for later in pipelines[index + 1:]):
                    unbound.append(job)
        open_bakes = {j["params"]["pack"]: j["id"] for j in jobs
                      if not j["archived"] and j["kind"] == "kiln.bake"
                      and j["state"] in ("queued", "running")}
        result = []
        for pack in world.packs.ids():
            view = world.packs.get(pack)
            last = view["last_run"]
            bake = None
            if last is not None and last["pack_version"] == view["version"]:
                bake = {k: last[k] for k in ("run", "job", "at", "round", "model", "gpu", "verified", "pass")}
            result.append({"pack": view["id"], "name": view["name"], "token": view["token"],
                           "version": view["version"],
                           "character": "ready" if view["stages"]["S5"] == "확정" and not view["stale"] else "partial",
                           "stale": view["stale"], "bake": bake, "open_bake": open_bakes.get(view["id"]),
                           "run": run_view(latest.get(view["id"]))})
        result.extend({"pack": None, "name": None, "token": None, "version": None,
                       "character": "none", "stale": [], "bake": None, "open_bake": None,
                       "run": run_view(job)} for job in unbound)
        return result


def validate(world, params: dict, role: str) -> dict:
    if params.get("through") not in STOPS:
        raise JobError(f"through는 {list(STOPS)} 중 하나여야 합니다.")
    if sum(k in params for k in ("pack", "slots", "world")) != 1:
        raise JobError("pack·slots·world 가운데 정확히 하나를 지정하세요.")
    model, gpu = None, None
    if params["through"] == "character":
        if "model" in params or "gpu" in params:
            raise JobError("character에는 model·gpu를 지정하지 않습니다.")
    else:
        try:
            model, gpu, _ = profile.resolve(params.get("model"), params.get("gpu"))
        except ValueError as exc:
            raise JobError(str(exc)) from None
    if "slots" in params:
        slots = params["slots"]
        if not isinstance(slots, dict) or any(
                k not in generate.SLOTS or not isinstance(v, str) for k, v in slots.items()):
            raise JobError("slots는 genre·world·lore 문자열 객체여야 합니다.")
        if not world.config.gen_cmd:
            raise JobError("WORLD_MAKER_GEN_CMD가 설정되지 않았습니다.")
    elif "world" in params:
        world.packs.find_world(params["world"])
        if not world.config.gen_cmd:
            raise JobError("WORLD_MAKER_GEN_CMD가 설정되지 않았습니다.")
    else:
        pack = params["pack"]
        world.packs.get(pack)
        if any(j["kind"] == "pipeline.run" and j["state"] in ("queued", "running")
               and (j["runtime"].get("pack") or j["params"].get("pack")) == pack
               for j in world.jobs.all()):
            raise JobError("같은 팩의 열린 pipeline.run이 있습니다.")
    style = {"style": visual._style(params["style"])[0]} if "style" in params else {}
    return {"conditions": {"through": params["through"], "model": model, "gpu": gpu, **style,
                           "tries": world.pipeline_tries, "bake_rounds": 1 + world.bake_more}}


def _stop(ctx, at, reason, job=None):
    ctx.checkpoint(step=at, stop={"at": at, "reason": reason, "job": job})
    raise JobError(reason)


def _check_running(ctx):
    ctx.check_cancel()
    if ctx.world.events.closed:
        raise JobError("서버 종료")


def _wait_child(ctx):
    hub = ctx.world.events
    while True:
        seq = hub.seq  # 조회와 대기 사이의 완료·취소 알림을 놓치지 않는다.
        _check_running(ctx)
        child = ctx.world.jobs.get(ctx.runtime["child"])
        if child is None:
            raise JobError("기록된 자식 작업이 없습니다.")
        if child["state"] in TERMINAL:
            return child
        hub.wait(seq)


def _submit(ctx, step, kind, params):
    _check_running(ctx)
    ctx.checkpoint(step=step)
    child = ctx.world.submit(kind, params, ctx.job["created_by"])
    fields = {"step": step, "child": child["id"]}
    if step == "repair":
        fields["repairs"] = ctx.runtime.get("repairs", 0) + 1
    ctx.checkpoint(**fields)


def _consume(ctx, child):
    """자식 결과와 소비 표식을 한 체크포인트로 고정해 재진입 때 중복 집계하지 않는다."""
    rt = ctx.runtime
    step = rt["step"]
    if child["state"] != "succeeded":
        _stop(ctx, step, child.get("error") or f"자식 작업 {child['state']}", child["id"])
    result = child["result"]
    fields = {"child": None,
              "steps": rt.get("steps", []) + [{"step": step, "job": child["id"],
                                              "outcome": result}]}
    if step == "audit":
        fields["audit"] = child["id"]
    elif step not in ("bake", *VISUAL_STEPS):
        if step == "repair":
            fields["audit"] = None  # 통과한 교체가 없어 버전이 같아도 매번 재감사한다.
        previous = rt.get("previous", {})
        previous[step] = child["id"]
        fields["previous"] = previous
        if step == "concept" and result["written"]:
            fields["pack"] = result["written"][0]
        if step != "repair":
            misses = rt.get("misses", {})
            misses[step] = 0 if result["written"] else misses.get(step, 0) + 1
            fields["misses"] = misses
    # 자식 완료를 미처 관측하지 못해도 runtime.child가 보호한다. 소비할 때
    # 같은 쓰기에서 세션 소유를 부모로 옮겨 다음 회차 접수 사이도 보호한다.
    with ctx.world.admit:
        ctx.world.jobs.update(ctx.id, runtime={**rt, **fields},
                              session_id=child.get("session_id") if step in ("bake", *VISUAL_STEPS)
                              else ctx.job.get("session_id"))


def _generate(ctx, step):
    params = {"target": step, "mode": "auto"}
    if step == "concept":
        key = "world" if "world" in ctx.params else "slots"
        params[key] = ctx.params[key]
    else:
        params["pack"] = ctx.runtime["pack"]
    previous = ctx.runtime.get("previous", {}).get(step)
    if previous and ctx.world.jobs.get(previous)["result"].get("rejected"):
        params["fix"] = previous
    _submit(ctx, step, "factory.generate", params)


def _check_misses(ctx):
    for step, misses in ctx.runtime.get("misses", {}).items():
        if misses >= ctx.job["conditions"]["tries"]:
            jid = ctx.runtime["previous"][step]
            rejected = ctx.world.jobs.get(jid)["result"].get("rejected", [])
            reasons = [reason for item in rejected for reason in item["reasons"]]
            _stop(ctx, step, f"{step}: {misses}번 저장하지 못했습니다. " + "; ".join(reasons), jid)


def _character(ctx):
    """이력은 이 실행의 횟수와 근거만 보관하고, 남은 일은 매번 현재 팩에서 정한다."""
    while True:
        _check_running(ctx)
        if ctx.runtime.get("child"):
            _consume(ctx, _wait_child(ctx))
            continue
        _check_misses(ctx)
        pack = ctx.runtime.get("pack")
        if not pack:
            _generate(ctx, "concept")
            continue
        # 현재 원본 확인과 자식의 입력·대상 고정을 묶는다. 접수 뒤 변경은 write_auto가 거부한다.
        with ctx.world.admit, ctx.world.packs.lock:
            if _next_character(ctx, pack):
                return


def _next_character(ctx, pack):
    view = ctx.world.packs.get(pack)
    if view["stale"]:
        _stop(ctx, "character", "재실행 필요 원본: " + ", ".join(view["stale"]))
    files = view["files"]
    missing = [p for p in CANON if p not in files]
    if len(missing) == len(CANON):
        _generate(ctx, "canon")
        return False
    if missing:
        _stop(ctx, "canon", "설정 문서 짝이 없습니다: " + ", ".join(missing))
    if DATASET[0] not in files:
        _generate(ctx, "coverage")
        return False
    ctx.checkpoint(step="items")
    if generate.empty_cells(ctx.world, pack):
        _generate(ctx, "items")
        return False
    missing = [p for p in DATASET[2:] if p not in files]
    if len(missing) == len(DATASET[2:]):
        _generate(ctx, "eval")
        return False
    if missing:
        _stop(ctx, "eval", "시험 문항 짝이 없습니다: " + ", ".join(missing))
    if view["stages"]["S5"] == "확정":
        return True
    audit_id = ctx.runtime.get("audit")
    audit = ctx.world.jobs.get(audit_id) if audit_id else None
    if not audit or audit["result"]["pack_version"] != view["version"]:
        _submit(ctx, "audit", "factory.audit", {"pack": pack})
    elif audit["result"]["ok"]:
        _stop(ctx, "audit", "감사는 ok이지만 현재 팩의 S5가 확정이 아닙니다 (레지스트리 변경 등).", audit_id)
    elif ctx.runtime.get("repairs", 0) >= ctx.job["conditions"]["tries"]:
        _stop(ctx, "repair", f"{ctx.runtime['repairs']}번 수정 뒤에도 감사 오류 "
              f"{audit['result']['errors']}개가 남았습니다.", audit_id)
    else:
        _submit(ctx, "repair", "factory.generate",
                {"target": "items", "mode": "auto", "pack": pack, "fix": audit_id})
    return False


def _session_param(ctx) -> dict:
    sid = ctx.job.get("session_id")
    session = ctx.world.sessions.get(sid) if sid else None
    return {"session_id": sid} if session and session["state"] == "active" else {}


def _visual(ctx):
    """S3(레퍼런스)·S4(정체성 LoRA)를 작풍 하나로 채운다. 선정이 표류·부족으로 거절되면 새 시드로 다시 샘플한다."""
    world, style = ctx.world, ctx.job["conditions"]["style"]
    while True:
        _check_running(ctx)
        if ctx.runtime.get("child"):
            child = _wait_child(ctx)
            rt = ctx.runtime
            if (rt["step"] == "screen" and child["state"] == "failed"
                    and child.get("error_code") == "screen_rejected"
                    and rt.get("screens", 0) + 1 < ctx.job["conditions"]["tries"]):
                ctx.checkpoint(child=None, screens=rt.get("screens", 0) + 1,
                               steps=rt.get("steps", []) + [{"step": "screen", "job": child["id"],
                                                             "outcome": {"error": child["error"]}}])
                continue
            _consume(ctx, child)
            continue
        with world.admit, world.packs.lock:
            pack = ctx.runtime["pack"]
            view = world.packs.get(pack)
            refs = json.loads(world.packs.read(pack, visual.REFS)[0]) if visual.REFS in view["files"] else {}
            params = {"pack": pack, "style": style, **_session_param(ctx)}
            if view["stages"]["S3"] != "확정" or refs.get("style") != style:
                _submit(ctx, "screen", "factory.screen", params)
                continue
            sel = visual.selection_path(style)
            if sel in view["files"] and sel not in view["stale"]:
                return
            _submit(ctx, "identity", "factory.train_identity", params)


def _bake(ctx):
    world, hub = ctx.world, ctx.world.events
    conditions = ctx.job["conditions"]
    while True:
        seq = hub.seq
        _check_running(ctx)
        if ctx.runtime.get("child"):
            _consume(ctx, _wait_child(ctx))
            continue
        # 판정·열린 굽기 확인·접수를 한 덩어리로 해 다른 접수와의 경쟁을 막는다.
        with world.admit, world.packs.lock:
            view = world.packs.get(ctx.runtime["pack"])
            last = view["last_run"]
            params = {"pack": view["id"], "model": conditions["model"], "gpu": conditions["gpu"]}
            sid = ctx.job.get("session_id")
            session = world.sessions.get(sid) if sid else None
            if session and session["state"] == "active":
                params["session_id"] = sid
            if last and last["pack_version"] == view["version"]:
                if last["pass"]:
                    return last["run"]
                if not last["verified"]:
                    _stop(ctx, "bake", "판정 없음", last["job"])
                if last["model"] == conditions["model"]:
                    if last["round"] >= conditions["bake_rounds"]:
                        _stop(ctx, "bake", f"불합격 ({last['round']}회차)", last["job"])
                    params["resume"] = last["run"]
            if any(j["kind"] in ("kiln.bake", "kiln.export") and j["state"] in ("queued", "running")
                   for j in world.jobs.all()):
                ctx.checkpoint(step="bake-wait")
            else:
                _submit(ctx, "bake", "kiln.bake", params)
                continue
        hub.wait(seq)


def run(ctx) -> dict:
    try:
        if not ctx.runtime.get("pack") and ctx.params.get("pack"):
            ctx.checkpoint(pack=ctx.params["pack"])
        _character(ctx)
        if ctx.job["conditions"].get("style"):
            _visual(ctx)
            _character(ctx)  # 레퍼런스·선택이 팩 버전을 바꿨으니 S5를 다시 감사한다
        through = ctx.job["conditions"]["through"]
        run_id = _bake(ctx) if through == "bake" else None
        _check_running(ctx)
        return {"pack": ctx.runtime["pack"], "through": through,
                "reached": through, "steps": ctx.runtime.get("steps", []), "run": run_id}
    except JobError as e:
        if not ctx.runtime.get("stop"):
            rt = ctx.runtime
            _stop(ctx, rt.get("step", "character"), str(e), rt.get("child") or rt.get("audit"))
        raise
    finally:
        child_id = ctx.runtime.get("child")
        if ctx.cancelled() and child_id:
            # 다른 오류와 취소가 겹쳐도 자식 취소를 빠뜨리지 않는다.
            with ctx.world.jobs.lock:
                child = ctx.world.jobs.get(child_id)
                if child and child["state"] not in TERMINAL:
                    ctx.world.cancel(child_id, ctx.job["created_by"])
