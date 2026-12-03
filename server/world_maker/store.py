"""작업(job)·세션 저장소. 레코드 하나 = JSON 파일 하나.

앱이 재시작돼도 파일에서 그대로 복원되므로, 상태가 어느 한쪽 세션이나 대화에
묶이지 않는다.
"""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path

from .files import atomic_write
from .events import Hub
from typing import Any

JOB_STATES = ("queued", "awaiting_confirm", "running", "succeeded", "failed", "cancelled")
TERMINAL = ("succeeded", "failed", "cancelled")


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{prefix}_{stamp}_{secrets.token_hex(3)}"


class RecordError(ValueError):
    """레코드를 파일로 쓸 수 없음 (NaN, UTF-8 로 못 쓰는 문자 등). 메모리 상태는 바뀌지 않는다."""


def encode_record(data: dict) -> bytes:
    try:
        return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode("utf-8")
    except (TypeError, ValueError) as e:  # UnicodeEncodeError 는 ValueError
        raise RecordError(f"기록으로 쓸 수 없는 값: {e}") from None


class Store:
    """파일 기반 레코드 저장소. 모든 변경은 lock 안에서 파일을 먼저 쓰고, 성공해야 메모리에 반영한다.
    (쓰기에 실패한 변경이 메모리에만 남아 파일과 어긋나는 일이 없게)"""

    def __init__(self, directory: Path, events: Hub, event_type: str):
        self.events = events
        self.event_type = event_type
        self.dir = directory
        self.lock = threading.RLock()
        self._items: dict[str, dict] = {}
        for p in sorted(directory.glob("*.json")):
            rec = json.loads(p.read_text())
            self._items[rec["id"]] = rec

    def _path(self, rid: str) -> Path:
        return self.dir / f"{rid}.json"

    def put(self, rec: dict) -> dict:
        with self.lock:
            old = self._items.get(rec["id"])
            rec = {**rec, "updated_at": now()}
            payload = encode_record(rec)  # 여기서 실패하면 아무것도 바뀌지 않는다
            # JSON 값으로 비교한다 (Python의 True == 1로 실제 변경을 놓치지 않게).
            saved = json.loads(payload)
            content = {k: v for k, v in saved.items() if k != "updated_at"}
            previous = {k: v for k, v in (old or {}).items() if k != "updated_at"}
            if old is not None and json.dumps(content, sort_keys=True) == json.dumps(previous, sort_keys=True):
                return json.loads(json.dumps(old))
            atomic_write(self._path(rec["id"]), payload)
            self._items[rec["id"]] = saved
            extra = {"state": rec["state"]} if self.event_type == "job" else {}
            self.events.publish(self.event_type, rec["id"], **extra)
            return json.loads(payload)

    def get(self, rid: str) -> dict | None:
        with self.lock:
            rec = self._items.get(rid)
            return json.loads(json.dumps(rec)) if rec else None

    def update(self, rid: str, **fields: Any) -> dict:
        with self.lock:
            return self.put({**self._items[rid], **fields})

    def transition(self, rid: str, allowed: tuple[str, ...], **fields: Any) -> dict | None:
        """현재 state 가 allowed 일 때만 바꾼다 (확인·취소·워커가 서로 덮어쓰지 않게). 아니면 None."""
        with self.lock:
            rec = self._items.get(rid)
            if not rec or rec["state"] not in allowed:
                return None
            return self.put({**rec, **fields})

    def all(self) -> list[dict]:
        with self.lock:
            items = json.loads(json.dumps(list(self._items.values())))
        return sorted(items, key=lambda r: r["created_at"])


class JobStore(Store):
    def __init__(self, directory: Path, events: Hub):
        super().__init__(directory, events, "job")

    def create(self, kind: str, params: dict, created_by: str, gate: dict | None,
               conditions: dict | None = None, plan: dict | None = None) -> dict:
        ts = now()
        job = {
            "id": new_id("job"),
            "kind": kind,
            "state": "awaiting_confirm" if gate else "queued",
            "params": params,
            # 모든 작업이 처음부터 같은 필드를 가진다 (정해지지 않은 값은 null) — 상태마다 모양이 달라지지 않게
            "session_id": params.get("session_id") if isinstance(params.get("session_id"), str) else None,
            "archived": False,
            "cancel_requested": False,
            "conditions": conditions,
            "plan": plan,  # 접수 시점 실행 계획 (내부)
            "created_by": created_by,
            "gate": gate,
            "inputs": [],
            "outputs": [],
            "result": None,
            "error": None,
            "error_code": None,
            "runtime": {},
            "created_at": ts,
            "updated_at": ts,
        }
        return self.put(job)

    def log_path(self, jid: str) -> Path:
        return self.dir / f"{jid}.log"

    def append_log(self, jid: str, line: str) -> None:
        line = line.encode("utf-8", "replace").decode("utf-8")  # 로그는 어떤 문자열이 와도 기록된다
        stamp = datetime.now().strftime("%H:%M:%S")
        with self.lock:
            with self.log_path(jid).open("a", encoding="utf-8") as f:
                f.write(f"[{stamp}] {line}\n")
            self.events.publish("job.log", jid, offset=self.log_path(jid).stat().st_size)

    def read_log(self, jid: str, offset: int = 0) -> tuple[str, int]:
        p = self.log_path(jid)
        if not p.exists():
            return "", 0
        data = p.read_bytes()
        return data[offset:].decode("utf-8", errors="replace"), len(data)

    # 취소 요청은 작업 기록에 남기고 변경 허브로 실행 중인 핸들러를 깨운다.
    def request_cancel(self, jid: str) -> bool:
        return self.transition(jid, ("running",), cancel_requested=True) is not None

    def cancel_requested(self, jid: str) -> bool:
        with self.lock:
            rec = self._items.get(jid)
            return bool(rec and rec.get("cancel_requested"))

    def next_runnable(self, skip: set[str], accept=lambda job: True) -> dict | None:
        """재개할 running 작업이 먼저, 그다음 가장 오래된 queued 작업. accept(job) 로 줄(lane)을 고른다."""
        jobs = [j for j in self.all() if j["id"] not in skip and accept(j)]
        for state in ("running", "queued"):
            for j in jobs:
                if j["state"] == state:
                    return j
        return None
