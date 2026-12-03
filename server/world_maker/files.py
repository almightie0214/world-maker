"""디스크에 남는 모든 파일은 여기로 쓴다: 임시 파일(0600) → 이름 바꾸기.

중간에 실패해도(디스크 부족 등) 반쯤 쓴 파일이 원래 이름으로 남지 않는다. 그래서 '파일이 있다'는
것은 언제나 '다 쓰였다'는 뜻이다 (입력·결과의 SHA-256 대조, 작업 기록이 이 전제에 기댄다).
"""

from __future__ import annotations

import os
from pathlib import Path


def atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
