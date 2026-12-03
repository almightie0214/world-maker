"""실패 진단용 구조화 이벤트 로그 (JSONL).

2026-11-22 VIDEO 2 생성 중 Colab 런타임이 통째로 사라졌는데, 서버에는 그 순간의
기록이 아무것도 남지 않아 원인을 가릴 수 없었다 (런타임 회수인지, 메모리 폭발인지,
ComfyUI 만 죽은 것인지). 이 로그는 다음 발생 때 그 셋을 가를 재료 — 세션·작업의
상태 전이, 폴링 실패 원문, Monitor probe 의 RAM/VRAM 추이 — 를 디스크에 남긴다.

규칙: 이 모듈의 어떤 실패도 호출부를 깨지 않는다. log() 는 절대 예외를 내지 않는다.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path


class EventLog:
    """home/logs/events-YYYYMMDD.jsonl 에 이벤트를 한 줄씩 덧붙인다."""

    def __init__(self, home: Path):
        self._dir = Path(home) / "logs"
        self._lock = threading.Lock()

    def log(self, event: str, **fields) -> None:
        try:
            ts = datetime.now().astimezone()
            record = {"ts": ts.isoformat(), "event": event, **fields}
            line = json.dumps(record, ensure_ascii=False, default=str)
            with self._lock:
                self._dir.mkdir(parents=True, exist_ok=True)
                path = self._dir / f"events-{ts.strftime('%Y%m%d')}.jsonl"
                with path.open("a", encoding="utf-8", errors="replace") as f:
                    f.write(line + "\n")
        except Exception:
            pass
