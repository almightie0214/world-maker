"""원격 상태(세션 probe, Colab 요금)를 백그라운드에서 읽어 두는 감시자.

API 요청은 원격 I/O 를 하지 않고 여기 남은 마지막 값만 읽는다. 그래서 원격 쪽이 느리거나
멈춰도 API(확인·취소 포함)는 늘 응답한다.
"""

from __future__ import annotations

import re
import threading
import time
import traceback
from collections.abc import Callable
from datetime import datetime

from . import colabcli
from .store import TERMINAL

BUSY_UTILIZATION = 10
PROBE_LOG_EVERY = 60.0  # probe 스냅샷을 디스크에 남기는 최소 간격 (초). 변화·소실은 즉시 남긴다.
# 소실 때 런타임 로그를 받는 최소 간격 (초). 11/30 엔 업로드 중 잠깐씩 끊기다 8분 뒤 진짜로 사라졌다 —
# 길게 잡으면 마지막 진짜 소실을 놓친다.
LOST_CAPTURE_EVERY = 120.0


def _content(snapshot: dict | None):
    return None if snapshot is None else {k: v for k, v in snapshot.items() if k != "checked_at"}


def _probe_snapshot(res: dict) -> dict:
    """probe 결과에서 진단에 필요한 값만 추린 것.

    comfy_error 와 sidecar_error 가 함께 있으면 런타임 전체가 사라진 것이고,
    sidecar 가 살아 있는데 comfy 만 죽었으면 ComfyUI 만의 문제다 — 둘을 가르는 재료다.
    """
    sidecar = res.get("sidecar") or {}
    gpu = sidecar.get("gpu") or {}
    ram = sidecar.get("ram") or {}
    snap = {
        "comfy": bool(res.get("comfy")),
        "comfy_error": res.get("comfy_error"),
        "sidecar_error": res.get("sidecar_error"),
        "gpu": res.get("gpu") or gpu.get("name"),
        "vram_free": res.get("vram_free"),
        "vram_total": res.get("vram_total"),
        "vram_used_mib": gpu.get("memory_used_mib"),
        "gpu_util": gpu.get("utilization"),
        "ram_used_mib": ram.get("used_mib"),
        "ram_total_mib": ram.get("total_mib"),
        "comfy_alive": sidecar.get("comfy_alive"),
        "uptime_s": sidecar.get("uptime_s"),
    }
    return {k: v for k, v in snap.items() if v is not None}


class Monitor:
    def __init__(self, world, probe_every: float = 15.0, billing_every: float = 60.0,
                 clock: Callable[[], datetime] = lambda: datetime.now().astimezone()):
        self.world = world
        self.clock = clock
        self.since = clock()
        self._gpu_busy: dict[str, datetime] = {}
        self.probe_every = probe_every
        self.billing_every = billing_every
        self._lock = threading.Lock()
        self._probes: dict[str, dict] = {}
        self._probe_logged: dict[str, tuple[float, dict]] = {}
        self._captured: dict[str, float] = {}
        self._billing: dict | None = None
        self._kick = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- 읽기 (API) ----------
    def probe_of(self, sid: str) -> dict:
        with self._lock:
            return dict(self._probes.get(sid) or {"comfy": None, "checked_at": None,
                                                 "note": "아직 확인 전"})

    def billing(self) -> dict:
        with self._lock:
            if self._billing:
                return dict(self._billing)
        return {"ok": False, "error": "아직 확인 전", "checked_at": None}

    def kick(self) -> None:
        """다음 갱신을 당긴다 (UI 의 새로고침)."""
        self._kick.set()

    # ---------- 갱신 ----------
    def refresh_probes(self) -> None:
        active = self.world.active_sessions()
        for s in active:
            res = self.world.probe(s)  # 호출마다 제한 시간이 걸려 있다
            with self._lock:
                previous = self._probes.get(s["id"])
                self._probes[s["id"]] = res
                gpu = (res.get("sidecar") or {}).get("gpu") or {}
                utilization = gpu.get("utilization")
                if isinstance(utilization, (int, float)) and utilization >= BUSY_UTILIZATION:
                    self._gpu_busy[s["id"]] = self.clock()
                if _content(previous) != _content(res):
                    self.world.events.publish("session.probe", s["id"], probe=res)
            if self._log_probe(s["id"], previous, res):
                self._capture_lost(s)
        keep = {s["id"] for s in active}
        with self._lock:
            for sid in list(self._probes):
                if sid not in keep:
                    del self._probes[sid]
            self._probe_logged = {sid: v for sid, v in self._probe_logged.items() if sid in keep}
            self._gpu_busy = {sid: at for sid, at in self._gpu_busy.items() if sid in keep}

    def _log_probe(self, sid: str, previous: dict | None, res: dict) -> bool:
        """probe 를 디스크 이벤트 로그에 남긴다: 소실·변화는 즉시, 그 외에는 분당 최대 한 번.

        메모리에는 마지막 probe 만 남아 있어, 런타임이 사라지면 그 직전의 RAM/VRAM
        추이까지 함께 사라진다 — 디스크에 남겨야 사후에 가릴 수 있다.
        """
        lost = bool(previous and previous.get("comfy") and not res.get("comfy"))
        try:
            snap = _probe_snapshot(res)
            now_m = time.monotonic()
            with self._lock:
                last_at, last_snap = self._probe_logged.get(sid, (0.0, None))
                if not (lost or snap != last_snap or now_m - last_at >= PROBE_LOG_EVERY):
                    return lost
                self._probe_logged[sid] = (now_m, snap)
            self.world.evt("session.lost" if lost else "session.probe", session_id=sid, **snap)
        except Exception:
            pass
        return lost

    def _capture_lost(self, s: dict) -> None:
        """연결을 잃은 순간 tailnet 과 별개 통로(colab download)로 런타임 로그를 받아 둔다.
        하나라도 받으면 VM 은 살아 있고 tailnet 만 끊긴 것, 하나도 못 받으면 VM 이 사라진 것이다.
        11/30 런타임 소실은 이 기록이 없어 원인을 가리지 못했다. 앱이 CLI 로 띄운 런타임만 대상이다."""
        name, sid, home = s.get("host") or "", s["id"], self.world.config.home
        # host 는 런타임이 보낸 값이다 — 우리가 지은 런타임 이름 꼴이고 CLI 상태 파일이 있을 때만 경로로 쓴다.
        if not (re.fullmatch(r"wm-[a-z0-9-]{1,80}", name) and (home / "colab-cli" / f"{name}.state.json").exists()):
            return
        now_m = time.monotonic()
        with self._lock:
            if now_m - self._captured.get(sid, -LOST_CAPTURE_EVERY) < LOST_CAPTURE_EVERY:
                return
            self._captured[sid] = now_m

        def capture():
            dest = home / "colab-cli" / f"{name}.lost-{datetime.now():%Y%m%d-%H%M%S}"
            try:
                got = colabcli.capture_logs(self.world.config, name, self.world.colab_run, dest)
            except Exception as e:  # noqa: BLE001 — 진단이 감시를 깨면 안 된다
                got = {"error": repr(e)}
            self.world.evt("session.lost_logs", session_id=sid, vm_reachable=any(v == "ok" for v in got.values()),
                           files=got, dest=str(dest))
        threading.Thread(target=capture, name=f"wm-lost-{sid}", daemon=True).start()

    def stop_idle(self) -> list[dict]:
        """기록과 이미 읽은 GPU 활동으로 판정하고, 수동 종료와 같은 작업을 접수한다."""
        world = self.world
        stops = []
        with world.admit:
            active = world.active_sessions()
            if not active:
                return stops
            jobs = world.jobs.all()
            bound = world.bound_sessions(jobs)
            with self._lock:
                gpu_busy = dict(self._gpu_busy)
            current = self.clock()
            for s in active:
                sid = s["id"]
                if not (s.get("sidecar_url") and s.get("sidecar_token")):
                    continue
                if sid in bound:
                    continue
                last = max([self.since, datetime.fromisoformat(s["updated_at"]),
                            gpu_busy.get(sid, self.since)]
                           + [datetime.fromisoformat(j["updated_at"]) for j in jobs
                              if j["state"] in TERMINAL and j.get("session_id") == sid])
                elapsed = (current - last).total_seconds()
                if elapsed < world.idle_limit(s):
                    continue
                stop = world.submit("session.stop", {"session_id": sid}, "server")
                world.jobs.append_log(stop["id"],
                                      f"유휴 자동 종료: 마지막 활동 {last.isoformat()}, {elapsed / 60:.1f}분 경과")
                stops.append(stop)
        return stops

    def refresh_billing(self) -> dict:
        snap = self.world.billing.usage()
        with self._lock:
            previous = self._billing
            self._billing = snap
            if _content(previous) != _content(snap):
                self.world.events.publish("billing", billing=snap)
        return snap

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="wm-monitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _loop(self) -> None:
        import time
        next_billing = 0.0
        kicked = False
        while not self._stop.is_set():
            try:
                self.refresh_probes()
                self.stop_idle()
                if kicked or time.monotonic() >= next_billing:
                    self.refresh_billing()
                    next_billing = time.monotonic() + self.billing_every
            except Exception:  # 감시가 죽으면 상태가 멈춰 보이므로 잡고 계속
                traceback.print_exc()
            kicked = self._kick.wait(self.probe_every)  # kick 이면 바로 깨어 요금까지 다시 읽는다
            self._kick.clear()
