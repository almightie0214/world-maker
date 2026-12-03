"""프로세스 안의 변경 알림. 느린 구독자가 저장·작업 실행을 붙잡지 않는다."""

from __future__ import annotations

import queue
import threading


class Subscription:
    def __init__(self, hub: Hub):
        self.hub = hub
        self.seq = hub._seq
        self._queue = queue.Queue(maxsize=hub.queue_size)
        self._closed = False

    def get(self, timeout: float | None = None) -> dict | None:
        if self._closed:
            return None
        return self._queue.get(timeout=timeout)

    def close(self) -> None:
        with self.hub._changed:
            self.hub._subscribers.discard(self)
            self._closed = True
            self._clear()
            self._queue.put_nowait(None)

    def _clear(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return


class Hub:
    def __init__(self, queue_size: int = 256):
        self.queue_size = queue_size
        self._changed = threading.Condition()
        self._seq = 0
        self._closed = False
        self._subscribers: set[Subscription] = set()

    @property
    def seq(self) -> int:
        with self._changed:
            return self._seq

    @property
    def closed(self) -> bool:
        with self._changed:
            return self._closed

    @property
    def subscriber_count(self) -> int:
        with self._changed:
            return len(self._subscribers)

    def publish(self, type: str, id: str | None = None, **extra) -> None:
        with self._changed:
            if self._closed:
                return
            self._seq += 1
            event = {"type": type, "seq": self._seq, **extra}
            if id is not None:
                event["id"] = id
            for sub in self._subscribers:
                try:
                    sub._queue.put_nowait(event)
                except queue.Full:
                    sub._clear()
                    sub._queue.put_nowait({"type": "resync", "seq": self._seq})
            self._changed.notify_all()

    def wake(self) -> None:
        """내부 대기만 깨운다. 자원 변경이 아니므로 구독에는 보내지 않는다."""
        with self._changed:
            self._seq += 1
            self._changed.notify_all()

    def wait(self, after_seq: int, timeout: float | None = None) -> int:
        with self._changed:
            self._changed.wait_for(lambda: self._seq > after_seq or self._closed, timeout)
            return self._seq

    def subscribe(self) -> Subscription:
        with self._changed:
            sub = Subscription(self)
            if self._closed:
                sub.close()
            else:
                self._subscribers.add(sub)
            return sub

    def close(self) -> None:
        with self._changed:
            self._closed = True
            for sub in list(self._subscribers):
                sub.close()
            self._changed.notify_all()
