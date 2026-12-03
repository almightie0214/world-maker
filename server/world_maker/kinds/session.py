"""GPU 세션 시작·모델 목록 교체·런타임 종료 작업."""

from __future__ import annotations

import os
import threading
import time

from .. import colabcli
from ..billing import billing_stopped
from ..core import JobError, World, gpu_matches
from ..store import now
from ..remote import RemoteError
from ..worker import sleep_interval


def validate_stop(world: World, params: dict, role: str) -> None:
    sid = params.get("session_id")
    if not sid:
        raise JobError("session_id 필요")
    session = world.resolve_session(sid)
    if role == "agent" and session.get("direct_use_at"):
        raise JobError("직접 사용 중인 세션의 종료는 사용자에게 요청하세요.")
    # 세션당 열린 종료 작업은 하나 — 같은 세션의 종료 작업을 중복으로 쌓지 않게
    for j in world.jobs.all():
        if j["kind"] == "session.stop" and j["params"].get("session_id") == sid and \
                j["state"] in ("awaiting_confirm", "queued", "running"):
            raise JobError(f"이 세션의 종료 작업이 이미 있습니다: {j['id']} ({j['state']})")


def validate_start(world: World, params: dict, role: str) -> None:
    if not world.app_url:
        raise JobError("서버가 tailnet 에 열려 있지 않아 런타임이 세션을 등록할 수 없습니다 "
                       "(world-maker serve --bind tailnet).")
    try:
        colabcli.check(world.config, params.get("gpu") or "A100")
    except ValueError as e:
        raise JobError(str(e)) from None
    # 게이트가 없는 대신 런타임을 겹쳐 띄우지 못하게: 열린 시작 작업은 하나.
    for j in world.jobs.all():
        if j["kind"] == "session.start" and j["state"] in ("queued", "running"):
            raise JobError(f"세션 시작 작업이 이미 있습니다: {j['id']} ({j['state']})")


def _start_stage(ctx, step: str | None = None, **fields) -> None:
    """표시용 단계만 갱신한다. 같은 단계의 재시도·대기는 진입 시각을 유지한다."""
    stage = ctx.job.get("start_stage")
    if stage is None:
        if step is None:
            return
        stage = {"step": None, "since": None, "gpu_retries": 0, "resends": 0}
    if step is not None and stage["step"] != step:
        stage = {**stage, "step": step, "since": now()}
    ctx.world.jobs.update(ctx.id, start_stage={**stage, **fields})


def run_start(ctx) -> dict:
    """Colab CLI 로 런타임을 만들고 세션이 등록될 때까지 기다린다 (colabcli.py 맨 위 참고).
    등록 전에 끝나면(실패·취소·시간 초과·서버 종료) 만든 런타임의 해제를 시도하고 그 결과를 로그에 남긴다."""
    world, cfg = ctx.world, ctx.world.config
    base = colabcli.session_name(ctx.id)
    asked = ctx.params.get("gpu") or "A100"
    if ctx.params.get("fit") is True:
        # 작업이 연 시작: 순위 중 그 작업(모델 크기)을 돌릴 수 있는 GPU만 경주한다. 맞는 게 없으면 asked 하나.
        race = [g for g in world.gpu_race if gpu_matches(asked, g)]
    else:
        race = list(world.gpu_race) if asked in world.gpu_race else []
    won = ctx.runtime.get("won")  # 경주에서 남긴 GPU — 재개도 같은 런타임 이름을 쓴다
    gpu = won or asked
    name = ctx.runtime.get("won_name") or (race_name(base, won) if won else base)
    raced = race_names(base, ctx.runtime.get("race") or [], ctx.runtime.get("race_sets") or 1)
    log_path = cfg.home / "colab-cli" / f"{name}.log"

    def run(argv: list[str]) -> int:
        code, out = world.colab_run(argv)
        ctx.log(f"colab {argv[3]}: exit {code}" + (f"\n{out[-2000:]}" if out else ""))
        return code

    proc = script = None
    marks = set()

    def cleanup_exec():
        nonlocal proc, script
        try:
            if proc is not None and proc.poll() is None:
                proc.kill()
        finally:
            proc = None
            if script and os.path.exists(script):
                os.unlink(script)
            script = None

    def send():
        nonlocal proc, script
        cleanup_exec()
        mark = colabcli.delivery_mark()
        marks.add(mark)
        argv = colabcli.exec_argv(cfg, gpu, name, mark)
        script = argv[-1]
        proc = world.colab_spawn(argv, log_path)
        return time.monotonic() + world.deliver_timeout

    # 기존 소유도 복원한다. 복구 해제나 재시도 해제 뒤에는 두 표시를 내려 중복 해제를 막는다.
    phase = ctx.runtime.get("phase")
    owns = phase == "waiting" or bool(ctx.runtime.get("colab_runtime"))
    try:
        if phase == "creating":
            # 복구 정리는 취소·종료 확인보다 먼저다. 새 시도의 확인이 남은 런타임을 누락하면 안 된다.
            try:
                for n in raced or [name]:
                    ctx.log(colabcli.release(cfg, n, run))
            finally:
                owns = False
                ctx.checkpoint(colab_runtime=False, won=None, won_name=None, race_sets=None)
                gpu, name = asked, base
                log_path = cfg.home / "colab-cli" / f"{name}.log"
        elif phase == "waiting" and won:
            # 이긴 뒤 진 쪽 해제가 끝나기 전에 서버가 죽었을 수 있다. 해제는 다시 해도 해가 없다.
            for n in raced:
                if n != name:
                    ctx.log(colabcli.release(cfg, n, run))
        if phase == "waiting":  # 앱이 죽었다 다시 뜬 경우: 런타임은 이미 준비 중이다
            _start_stage(ctx, "register")
            ctx.log("세션 등록 대기부터 재개")
        else:
            # gpus: 화면 표시용 — 경주면 순위 전체, 이기면 이긴 하나로 줄인다.
            _start_stage(ctx, "gpu", gpus=[won] if won else race or [asked])
            retries = 0
            while True:
                ctx.check_cancel()
                if world.events.closed:
                    raise JobError("서버 종료로 세션 시작을 중단했습니다")
                if "cu_start" not in ctx.runtime:
                    snap = world.billing.usage()  # 런타임을 만들기 전 잔액 — 재요청·재개에도 첫 값을 지킨다
                    ctx.checkpoint(cu_start=snap.get("balance") if snap.get("ok") else None)
                failed = False
                with world.admit:
                    ctx.check_cancel()
                    ctx.checkpoint(phase="creating", colab_runtime=True, race=race or None)
                    owns = True
                # 생성 의도와 소유를 기록한 뒤 원격 응답은 공유 접수 잠금 밖에서 기다린다.
                if race:
                    def miss(k: int) -> None:
                        nonlocal retries
                        retries += 1
                        world.evt("session.gpu_retry", job_id=ctx.id, gpu=",".join(race), retries=retries)
                        _start_stage(ctx, gpu_retries=ctx.job["start_stage"]["gpu_retries"] + 1)
                    try:
                        # 세트를 gpu_retry_wait마다 겹쳐 보내며 잡을 때까지 돈다. 진 쪽·못 잡은 쪽은 _race가 해제한다.
                        won, name = _race(ctx, base, race, run, on_miss=miss)
                    except BaseException:
                        owns = False  # 해제는 _race가 맡았다. 아래에서 없는 기본 이름을 해제하지 않게.
                        ctx.checkpoint(colab_runtime=False)
                        raise
                    gpu = won
                    log_path = cfg.home / "colab-cli" / f"{name}.log"
                    ctx.checkpoint(won=won, won_name=name)
                    _start_stage(ctx, gpus=[won])
                    ctx.log(f"GPU 경주: {won} 확보 — 런타임 {name}")
                else:
                    try:
                        colabcli.create(cfg, gpu, name, run)
                    except ValueError as e:
                        raise JobError(str(e)) from None
                    except RuntimeError:
                        failed = True  # create의 할당 실패만 재요청한다. 취소 검사는 이 범위 밖이다.
                    if failed:
                        try:
                            ctx.log(colabcli.release(cfg, name, run))
                        finally:
                            owns = False
                            ctx.checkpoint(colab_runtime=False)
                if failed:
                    retries += 1
                    world.evt("session.gpu_retry", job_id=ctx.id, gpu=",".join(race) or gpu, retries=retries)
                    _start_stage(ctx, gpu_retries=ctx.job["start_stage"]["gpu_retries"] + 1)
                    wait = world.gpu_retry_wait
                    ctx.log(f"GPU를 받지 못했습니다 — {wait / 60:g}분 뒤 다시 요청합니다({retries}번째)")
                    ctx.sleep(wait)
                    continue
                break
            _start_stage(ctx, "deliver")
            try:
                colabcli.upload(cfg, name, world.app_url, run)
            except (ValueError, RuntimeError) as e:
                raise JobError(str(e)) from None
            deliver_deadline = send()
            ctx.checkpoint(phase="waiting")
            ctx.log(f"런타임 {name} 준비 시작 — 런타임 로그: {log_path}")
        # 재개는 이전과 같이 등록만 기다린다. 전달 이름은 복원하지 않고 표시용 횟수는 판정에 쓰지 않는다.
        reached = not marks
        deadline = time.monotonic() + world.start_timeout if reached else None
        registered = None
        while registered is None:
            if not reached and colabcli.delivered(cfg, name, marks, world.colab_run,
                                                  world.deliver_query_timeout):
                reached = True
                deadline = time.monotonic() + world.start_timeout
                _start_stage(ctx, "register")
            # 조회 중 들어온 취소·등록이 실패 줄이나 기한보다 먼저다.
            ctx.check_cancel()
            new = [s for s in world.active_sessions() if s.get("host") == name]
            if new:
                registered = new[-1]
                # 등록 뒤에도 exec 는 죽이지 않는다: 커널 stdout 이 tailnet 과 별개 통로(Colab 프록시)로
                # 런타임 로그에 계속 들어와, 런타임이 사라질 때 어느 쪽이 먼저 끊겼는지 남는다.
                proc = None
                owns = False
                ctx.checkpoint(colab_runtime=False)
                break
            if world.events.closed:
                raise JobError("서버 종료로 세션 시작을 중단했습니다")
            lines = set(log_path.read_text(encoding="utf-8", errors="replace").splitlines()) if log_path.exists() else set()
            if any(colabcli.failure_line(mark) in lines for mark in marks):
                raise JobError(f"런타임 준비 실패. 런타임 로그: {log_path}")
            if reached:
                if time.monotonic() >= deadline:
                    raise JobError(f"{int(world.start_timeout)}초 안에 세션이 등록되지 않았습니다. 런타임 로그: {log_path}")
            elif proc.poll() is not None or time.monotonic() >= deliver_deadline:
                if len(marks) >= 1 + world.start_resends:
                    raise JobError("준비 스크립트가 런타임에서 돌기 시작한 것을 확인하지 못했습니다 "
                                   f"({len(marks)}번 보냄). 런타임 로그: {log_path}")
                ctx.log(f"준비 스크립트 다시 보냄 {len(marks)}/{world.start_resends} — 같은 런타임 {name}")
                _start_stage(ctx, resends=len(marks))
                deliver_deadline = send()
                continue
            ctx.sleep(world.deliver_poll if not reached else max(world.poll_interval, 0.05))
    except BaseException:
        if owns:
            try:
                cleanup_exec()
            finally:
                try:
                    ctx.log("세션 등록 전에 끝났습니다. " + colabcli.release(cfg, name, run))
                finally:
                    owns = False
                    ctx.checkpoint(colab_runtime=False)
        raise
    finally:
        cleanup_exec()
    if ctx.runtime.get("cu_start") is not None:
        world.sessions.update(registered["id"], cu_start=ctx.runtime["cu_start"])
    world.jobs.update(ctx.id, session_id=registered["id"])  # 이 작업이 연 세션 — 세션별 작업 목록이 이 필드 하나로 묶는다
    ctx.log(f"세션 등록됨: {registered['id']}")
    world.evt("session.started", job_id=ctx.id, session_id=registered["id"], gpu=gpu,
              gpu_name=registered.get("gpu"), colab_session=name)
    return {"session_id": registered["id"], "gpu": gpu, "colab_session": name}


def race_name(base: str, gpu: str) -> str:
    return f"{base}-{gpu.lower()}"


RACE_SETS = 3  # ponytail: 동시에 도는 세트 상한. Colab 동시 할당 한도(412)는 재 보지 않았다 — 412가 보이면 줄인다.


def race_names(base: str, race: list[str], sets: int) -> list[str]:
    """세트 k의 런타임 이름. 첫 세트는 예전 이름(wm-<작업>-<gpu>) 그대로라 옛 기록의 복구 해제도 맞는다."""
    return [race_name(base if k == 0 else f"{base}-{k}", g) for k in range(sets) for g in race]


def _race(ctx, base: str, race: list[str], run, sets: int | None = None, on_miss=None) -> tuple[str, str] | None:
    """race의 GPU를 한 세트로 동시에 요청하고, 앞 세트가 끝나기 전이라도 gpu_retry_wait마다 새 세트를 겹쳐 보낸다
    (동시 RACE_SETS개까지). 잡힌 것 중 race 앞쪽 하나를 (GPU, 런타임 이름)으로 남긴다.
    앞 순위가 모두 못 잡음으로 끝난 GPU가 잡히면 바로 정한다(1순위가 잡히면 즉시).
    아래 순위가 먼저 잡히면 위 순위를 race_grace초까지 더 기다린다. 잡힌 뒤에는 새 세트를 보내지 않는다.
    sets개 세트가 모두 못 잡으면 None이다(None이면 한도 없이 보낸다). 세트가 모두 못 잡을 때마다 on_miss(세트 번호).

    colab new는 중간에 죽이지 않는다(죽이면 할당만 되고 이름 기록이 없는 런타임이 남을 수 있다).
    그래서 '나머지 취소'는 그 요청이 끝나는 대로 해제하는 것이다 — 결정 뒤 늦게 끝난 요청은 그 스레드가 해제한다.
    """
    world, cfg = ctx.world, ctx.world.config
    lock, changed = threading.Lock(), threading.Event()
    results: dict[str, bool] = {}  # 런타임 이름 → 잡음 여부
    gpu_of: dict[str, str] = {}
    released: set[str] = set()
    decision: dict[str, str | None] = {}  # "keep"이 생기면 결정됨

    def drop(n: str) -> None:
        with lock:
            if n in released:
                return
            released.add(n)
        ctx.log(f"GPU 경주: {n} 해제 — " + colabcli.release(cfg, n, run))

    def attempt(n: str) -> None:
        ok = False
        try:
            colabcli.create(cfg, gpu_of[n], n, run)
            ok = True
        except BaseException:
            pass  # 할당 실패든 예상 밖 실패든 '못 잡음'. 만든 뒤 실패했을 수도 있어 해제는 늘 한다.
        with lock:
            results[n] = ok
            late = "keep" in decision and decision["keep"] != n
        if late:
            drop(n)
        changed.set()

    def rank(n: str) -> int:
        return race.index(gpu_of[n])

    groups: list[list[str]] = []
    missed: set[int] = set()
    last = first = keep = None
    try:
        while True:
            ctx.check_cancel()
            if world.events.closed:
                raise JobError("서버 종료로 세션 시작을 중단했습니다")
            with lock:
                done = dict(results)
            caught = sorted((n for n, ok in done.items() if ok), key=rank)
            for k, names in enumerate(groups):
                if k not in missed and all(done.get(n) is False for n in names):
                    missed.add(k)
                    ctx.log(f"GPU 경주: {k + 1}번째 세트 {', '.join(race)} 모두 받지 못했습니다")
                    if on_miss:
                        on_miss(k)
            if caught:
                first = first or time.monotonic()
                pending = [n for names in groups for n in names if n not in done]
                if not any(rank(n) < rank(caught[0]) for n in pending) or \
                        time.monotonic() - first >= world.race_grace:
                    keep = caught[0]
                    break
            elif sets is not None and len(groups) == sets and len(missed) == sets:
                break
            elif (sets is None or len(groups) < sets) and len(groups) - len(missed) < RACE_SETS and (
                    last is None or time.monotonic() - last >= world.gpu_retry_wait):
                with world.admit:
                    ctx.check_cancel()
                    ctx.checkpoint(race_sets=len(groups) + 1)  # 복구 해제가 이 세트의 이름까지 알게 먼저 남긴다
                names = race_names(base, race, len(groups) + 1)[-len(race):]
                groups.append(names)
                last = time.monotonic()
                for g, n in zip(race, names):
                    gpu_of[n] = g
                    threading.Thread(target=attempt, args=(n,), daemon=True, name=f"race-{n}").start()
                ctx.log(f"GPU 경주: {len(groups)}번째 세트 요청 — {', '.join(race)}")
                continue
            due = world.gpu_retry_wait - (time.monotonic() - last) if last is not None else 0.5
            changed.wait(min(0.5, max(due, 0.01)))
            changed.clear()
    finally:
        with lock:
            decision["keep"] = keep
            ended = [n for n in results if n != keep]
        for n in ended:  # 끝난 쪽은 지금 해제, 아직 도는 쪽은 끝나는 대로 attempt가 해제한다
            drop(n)
    return (gpu_of[keep], keep) if keep else None


GONE_AFTER = 3  # 연속 실패 횟수. 한 번의 네트워크 흔들림으로 '내려갔다'고 판정하지 않는다.


def run_stop(ctx) -> dict:
    world = ctx.world
    s = world.sessions.get(ctx.params["session_id"])
    if not s:
        raise JobError(f"세션 없음: {ctx.params['session_id']}")
    if ctx.runtime.get("phase") == "billing":  # 재시작 후 이어 감: 런타임은 이미 내려갔다
        ctx.log("요금 확인 단계부터 재개")
        if s["state"] == "active":  # phase 기록 직후·세션 갱신 전에 죽었던 경우
            world.sessions.update(s["id"], state="stopped", stopped_at=now())
        return _record_cu(world, s["id"], _verify_billing(ctx, ctx.runtime.get("shutdown_requested", False)))
    if s["state"] != "active":
        raise JobError(f"세션이 활성 상태가 아님: {s['id']} ({s['state']})")
    ctx.log(f"세션 {s['name']} 종료 시작")
    sidecar = world.sidecar(s)
    requested = False
    if sidecar:
        try:
            sidecar.shutdown()
            requested = True
            ctx.log("사이드카에 종료 요청 → Colab 런타임 해제(unassign) 진행")
        except RemoteError as e:
            ctx.log(f"사이드카 종료 요청 실패: {e} — Colab 에서 직접 런타임을 해제·삭제하세요")
        finally:
            sidecar.close()
    else:
        ctx.log("사이드카 없음 — Colab 에서 [런타임 연결 해제 및 삭제]를 직접 실행하세요. "
                "ComfyUI 가 응답을 멈출 때까지 기다립니다.")
    timeout = world.stop_timeout if not requested else min(world.stop_timeout, 180)
    deadline = time.monotonic() + timeout
    probe = world.sidecar(s, timeout=5)
    has_sidecar = probe is not None
    probe = probe or world.comfy(s, timeout=5)
    misses = 0
    try:
        while time.monotonic() < deadline:
            ctx.check_cancel()
            try:
                probe.status() if has_sidecar else probe.system_stats()
                misses = 0
            except RemoteError:
                misses += 1
                if misses >= GONE_AFTER:
                    break
            sleep_interval(ctx, max(world.poll_interval, 0.05))
    finally:
        probe.close()
    if misses < GONE_AFTER:
        raise JobError(f"{int(timeout)}초 안에 런타임이 내려가지 않았습니다. 세션은 활성으로 남깁니다.")
    ctx.checkpoint(phase="billing", shutdown_requested=requested)  # 먼저 남겨야 재시작 후 이어 간다
    world.sessions.update(s["id"], state="stopped", stopped_at=now())
    ctx.log(f"런타임 {GONE_AFTER}회 연속 무응답 → 세션 stopped")
    world.evt("session.runtime_gone", job_id=ctx.id, session_id=s["id"],
              shutdown_requested=requested, misses=GONE_AFTER)
    return _record_cu(world, s["id"], _verify_billing(ctx, requested))


def validate_change_models(world: World, params: dict, role: str) -> None:
    if not params.get("session_id"):
        raise JobError("session_id 필요")
    world.resolve_session(params["session_id"])
    bundles = params.get("bundles")
    if not isinstance(bundles, list) or any(not isinstance(b, str) for b in bundles):
        raise JobError("bundles는 묶음 이름 목록이어야 합니다.")
    try:
        colabcli.bundle_models(bundles)
    except ValueError as e:
        raise JobError(str(e)) from None


def run_change_models(ctx) -> dict:
    from .gen import ensure_models, handoff, stop_fetch
    try:
        items = colabcli.bundle_models(ctx.params["bundles"])
        if any("llm" in m for m in items):
            handoff(ctx, "llm")
        ensure_models(ctx, items)
        ctx.world.evt("session.models_changed", job_id=ctx.id, session_id=ctx.session["id"],
                      bundles=ctx.params["bundles"])
        return {"session_id": ctx.session["id"], "bundles": ctx.params["bundles"]}
    except BaseException:
        # 재개 직후 취소·GPU 넘기기 실패도 이전 실행이 남긴 받기를 끝낸다.
        stop_fetch(ctx)
        raise


def _record_cu(world, sid: str, result: dict) -> dict:
    """종료 때 읽은 잔액을 세션에 남긴다 (읽지 못했으면 비워 둔다)."""
    if result["billing"].get("ok"):
        world.sessions.update(sid, cu_end=result["billing"]["balance"])
    snap = result.get("billing") or {}
    world.evt("session.stopped", session_id=sid,
              billing_verified=result.get("billing_verified"),
              shutdown_requested=result.get("shutdown_requested"),
              rate_per_hr=snap.get("rate_per_hr"), active_assignments=snap.get("active_assignments"),
              balance=snap.get("balance"), billing_error=snap.get("error"))
    return result


def _verify_billing(ctx, requested: bool) -> dict:
    """공통 요금 판정에 세션 종료 결과와 기존 실패 정책을 더한다."""
    result = verify_billing(ctx)
    if result.get("charging"):
        snap = result["billing"]
        raise JobError(
            f"{int(ctx.world.billing_timeout)}초가 지나도 요금이 0/hr 이 아닙니다 "
            f"(사용률 {snap['rate_per_hr']}/hr, 활성 런타임 {snap['active_assignments']}). "
            "런타임 해제가 안 됐거나 다른 런타임이 떠 있습니다 — Colab 에서 확인하세요.")
    return result | {"shutdown_requested": requested, "comfy_unreachable": True}


def verify_billing(ctx) -> dict:
    """계정 단위 요금 판정. 과금 지속도 마지막 스냅샷과 함께 값으로 돌려준다."""
    world = ctx.world
    deadline = time.monotonic() + world.billing_timeout
    while True:
        snap = world.billing.usage()
        if not snap["ok"]:
            ctx.log(f"요금 확인 불가: {snap['error']}")
            return {"billing_verified": False, "billing": snap,
                    "note": "요금 0/hr 을 확인하지 못했습니다. Colab 리소스 화면에서 직접 확인하세요."}
        ctx.log(f"colab usage: {snap['rate_per_hr']}/hr, 활성 런타임 {snap['active_assignments']}, "
                f"잔액 {snap['balance']} CU")
        if billing_stopped(snap):
            ctx.log("요금 0/hr 확인 — 종료 완료")
            return {"billing_verified": True, "billing": snap}
        if time.monotonic() >= deadline:
            # 등록만 남은 죽은 세션은 빼고, 아직 세션에 넘기지 않은 작업 런타임도 센다.
            sessions = sum(1 for other in world.active_sessions()
                           if ("sidecar" in world.probe(other) if other.get("sidecar_url") and other.get("sidecar_token")
                               else world.probe(other).get("comfy")))
            jobs = world.held_runtimes(exclude=ctx.id)
            others = sessions + jobs
            if others > 0 and snap["active_assignments"] <= others:
                note = (f"다른 활성 세션 {sessions}개와 런타임을 쥔 작업 {jobs}개가 과금 중이라 "
                        "0/hr 은 확인할 수 없습니다. "
                        "활성 런타임 수로는 이 런타임이 해제된 것으로 보입니다.")
                ctx.log(note)
                return {"billing_verified": False, "billing": snap, "note": note,
                        "other_active_sessions": sessions, "other_runtime_jobs": jobs}
            return {"billing_verified": False, "billing": snap, "charging": True}
        sleep_interval(ctx, world.billing_poll)
        ctx.check_cancel()

