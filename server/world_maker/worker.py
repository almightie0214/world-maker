"""작업 실행기. 워커 하나가 큐를 순서대로 돈다 (배치 패턴: 한 세션에서 순차 실행).

앱이 재시작되면 running 상태였던 작업을 runtime 체크포인트에서 이어 간다.
"""

from __future__ import annotations

import threading
import time
import traceback

from .core import Cancelled, JobError, World
from .remote import RemoteError


class JobContext:
    def __init__(self, world: World, job_id: str, session: dict | None):
        self.world = world
        self.id = job_id
        self.session = session

    @property
    def job(self) -> dict:
        return self.world.jobs.get(self.id)

    @property
    def params(self) -> dict:
        return self.job["params"]

    @property
    def runtime(self) -> dict:
        return self.job["runtime"]

    def log(self, msg: str) -> None:
        self.world.jobs.append_log(self.id, msg)

    def checkpoint(self, **fields) -> None:
        rt = self.runtime
        rt.update(fields)
        self.world.jobs.update(self.id, runtime=rt)

    def cancelled(self) -> bool:
        return self.world.jobs.cancel_requested(self.id)

    def check_cancel(self) -> None:
        if self.cancelled():
            raise Cancelled()

    def add_input(self, entry: dict) -> None:
        inputs = [i for i in self.job["inputs"] if i.get("key") != entry.get("key")]
        self.world.jobs.update(self.id, inputs=inputs + [entry])

    def add_output(self, entry: dict) -> None:
        outs = [o for o in self.job["outputs"] if o["name"] != entry["name"]]
        self.world.jobs.update(self.id, outputs=outs + [entry])

    def wait_cancel(self, timeout: float | None = None, *, until: threading.Event | None = None) -> bool:
        end = None if timeout is None else time.monotonic() + timeout
        hub = self.world.events
        while True:
            seq = hub.seq  # 취소 조회 전에 잡아야 조회·대기 사이 알림을 놓치지 않는다.
            if self.cancelled():
                return True
            remaining = None if end is None else end - time.monotonic()
            if hub.closed or (until is not None and until.is_set()) or (remaining is not None and remaining <= 0):
                return False
            hub.wait(seq, remaining)

    def sleep(self, seconds: float) -> None:
        if self.wait_cancel(seconds):
            raise Cancelled()


def sleep_interval(ctx, seconds: float) -> None:
    """종료를 판정하지 않는 대기는 허브가 닫혀도 요청한 간격을 지킨다."""
    deadline = time.monotonic() + seconds
    ctx.sleep(seconds)
    if ctx.world.events.closed and not ctx.cancelled():
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
    ctx.check_cancel()


class Worker:
    def __init__(self, world: World, lane: str = "gen", retry_after: float = 5.0):
        self.world = world
        self.lane = lane
        self.retry_after = retry_after
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._retry_at: dict[str, float] = {}  # 상태 기록이 실패한 작업 → 다시 시도할 시각

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name=f"wm-worker-{self.lane}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.world.events.wake()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        while not self._stop.is_set() and not self.world.events.closed:
            seq = self.world.events.seq
            try:
                ran = self.run_once()
            except Exception:  # 워커가 죽으면 큐 전체가 멈추므로 여기서 잡는다
                traceback.print_exc()
                ran = False
            if not ran and not self._stop.is_set():
                timeout = max(0, min(self._retry_at.values()) - time.monotonic()) if self._retry_at else None
                self.world.events.wait(seq, timeout)

    def run_once(self) -> bool:
        """실행할 수 있는 작업 하나를 끝까지 돌린다. 돌렸으면 True.

        작업 하나의 어떤 실패도 그 작업만 끝내고 큐는 계속 돈다. 상태를 파일에 기록조차 못 한
        작업은 잠시(RETRY_AFTER) 건너뛰었다가 다시 시도한다 — 디스크가 잠깐 찼던 경우 등.
        """
        t = time.monotonic()
        self._retry_at = {j: at for j, at in self._retry_at.items() if at > t}
        skip: set[str] = set(self._retry_at)
        while True:
            job = None
            try:
                with self.world.admit:
                    job = self.world.jobs.next_runnable(skip, lambda j: self.world.lane_of(j) == self.lane)
                    if not job:
                        return False
                    claimed = self._prepare(job, skip)
                if claimed is True:
                    return True
                if claimed:
                    started, kind, session = claimed
                    self._run(started, kind, session)
                    return True
            except Exception as e:
                # 여기까지 오는 것은 상태 기록 실패뿐이다 (핸들러 오류는 _run 이 작업 실패로 처리).
                # 실패로 확정하지 않는다 — 기록이 안 된 작업은 실행되지도 않았으니 잠시 뒤 다시 시도.
                traceback.print_exc()
                if job is None:
                    return False
                self._retry_at[job["id"]] = time.monotonic() + self.retry_after
                try:
                    self.world.jobs.append_log(job["id"], f"상태 기록 실패, {self.retry_after:.0f}초 뒤 재시도: {e!r}")
                except Exception:
                    pass
                return True

    def _prepare(self, job: dict, skip: set[str]):
        kind = self.world.kinds.get(job["kind"])
        if not kind:
            self._finish(job["id"], "failed", error=f"알 수 없는 kind: {job['kind']}")
            return True
        session = None
        if self.world.uses_session(job):
            try:
                session = self.world.pick_session(job)
            except (JobError, TypeError, KeyError) as e:
                self._finish(job["id"], "cancelled" if self.world.jobs.cancel_requested(job["id"]) else "failed",
                             error=str(e) if isinstance(e, JobError) else f"세션을 고르지 못함: {e!r}")
                return True
            if session is None and job["state"] != "running":
                skip.add(job["id"])
                return False
        started = self.world.jobs.transition(
            job["id"], ("queued", "running"), state="running",
            session_id=session["id"] if session else job.get("session_id"))
        if started:
            self.world.evt("job.running", job_id=job["id"], kind=job["kind"],
                           session_id=started.get("session_id"))
        return (job, kind, session) if started else True

    def _run(self, job: dict, kind, session: dict | None) -> None:
        jid = job["id"]
        resumed = job["state"] == "running"
        ctx = JobContext(self.world, jid, session)
        ctx.log(("재개" if resumed else "시작") + (f" — 세션 {session['name']}" if session else ""))
        try:
            result = kind.handler(ctx)
        except Exception as e:
            self._end(ctx, e)
        else:
            self._finish(jid, "succeeded", result=result)
            ctx.log("완료")

    def _end(self, ctx: JobContext, e: Exception) -> None:
        """성공하지 못한 작업의 결과를 한 곳에서 정한다. 취소가 요청된 작업은 어떤 예외로 끝났든
        취소다 — 어디서 알아챘든, 그 순간 원격이 실패했든."""
        if isinstance(e, Cancelled) or self.world.jobs.cancel_requested(ctx.id):
            ctx.log("취소됨" if isinstance(e, Cancelled) else f"취소됨 (중단 중 오류: {e})")
            self._finish(ctx.id, "cancelled")
        elif isinstance(e, (JobError, RemoteError)):
            ctx.log(f"실패: {e}")
            self._finish(ctx.id, "failed", error=str(e), error_code=getattr(e, "code", None))
        else:  # 예상 못 한 버그도 작업 단위로 실패 처리
            ctx.log("실패(내부 오류):\n" + traceback.format_exc())
            self._finish(ctx.id, "failed", error=f"내부 오류: {e!r}")

    def _finish(self, jid: str, state: str, **fields) -> None:
        if isinstance(fields.get("error"), str):  # 오류 문구엔 원격 텍스트가 섞일 수 있다
            fields["error"] = fields["error"].encode("utf-8", "replace").decode("utf-8")
        self.world.jobs.transition(jid, ("running", "queued"), state=state, **fields)
        job = self.world.jobs.get(jid) or {}
        self.world.evt("job.finished", job_id=jid, kind=job.get("kind"), state=state,
                       session_id=job.get("session_id"),
                       error=(fields.get("error") or "")[:500] or None)
