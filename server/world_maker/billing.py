"""Colab CU 잔액·요금 — 공식 Colab CLI(`google-colab-cli`)의 `colab usage` 로 읽는다.

    Current balance: 289.81 compute units
    Usage rate: 1.54/hr
    Active assignments: 1

JSON 출력이 없어서 텍스트를 파싱한다. 실행은 제한 시간 30초 (subprocess timeout). 세 값이 모두 읽히지 않으면 '확인 못 함'으로 돌려주고,
절대 확인된 것으로 치지 않는다. CLI 가 없거나 인증이 안 됐어도 앱은 그대로 동작한다.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Callable

from .store import now

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
NUM = r"(-?\d[\d,]*(?:\.\d+)?)"
PATTERNS = {
    "balance": re.compile(r"current\s+balance\s*:\s*" + NUM, re.I),
    "rate_per_hr": re.compile(r"usage\s+rate\s*:\s*" + NUM + r"\s*/\s*h(?:ou)?r", re.I),
    "active_assignments": re.compile(r"active\s+assignments\s*:\s*(\d+)", re.I),
}

# (argv) -> (returncode, stdout, stderr). 테스트에서 바꿔 끼운다.
Runner = Callable[[list[str]], tuple[int, str, str]]


def _run(argv: list[str]) -> tuple[int, str, str]:
    p = subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout, p.stderr


def parse_usage(text: str) -> dict | None:
    text = ANSI.sub("", text)
    out = {}
    for key, pat in PATTERNS.items():
        m = pat.search(text)
        if not m:
            return None
        v = m.group(1).replace(",", "")
        out[key] = int(v) if key == "active_assignments" else float(v)
    return out


class ColabBilling:
    """`colab usage` 한 번 실행 = 한 번 읽기. 주기적 읽기와 캐시는 Monitor 가 맡는다."""

    def __init__(self, exe: str | None = None, runner: Runner = _run):
        self.exe = exe or os.environ.get("WORLD_MAKER_COLAB_CLI", "colab")
        self.runner = runner

    def usage(self) -> dict:
        """{ok, balance, rate_per_hr, active_assignments, checked_at} 또는 {ok: False, error}."""
        return self._read()

    def _read(self) -> dict:
        base = {"ok": False, "source": f"{self.exe} usage", "checked_at": now()}
        try:
            code, out, err = self.runner([self.exe, "usage"])
        except FileNotFoundError:
            return base | {"error": "Colab CLI 가 없습니다 (uv tool install google-colab-cli → 터미널에서 colab usage 를 한 번 실행해 로그인)."}
        except subprocess.TimeoutExpired:
            return base | {"error": "colab usage 가 30초 안에 끝나지 않았습니다 (로그인 대기일 수 있음: 터미널에서 colab usage 를 한 번 실행해 로그인)."}
        except OSError as e:
            return base | {"error": f"colab usage 실행 실패: {e}"}
        if code != 0:
            msg = (err or out).strip()[-500:]
            return base | {"error": f"colab usage 실패 (exit {code}): {msg} — 로그인이 필요하면 터미널에서 colab usage 를 한 번 실행해 로그인"}
        parsed = parse_usage(out)
        if not parsed:
            return base | {"error": "colab usage 출력 형식을 읽지 못했습니다 (CLI 버전 확인).",
                           "raw": ANSI.sub("", out).strip()[-500:]}
        return base | {"ok": True, **parsed}


def billing_stopped(snap: dict) -> bool:
    """요금 0/hr 확정 조건: 읽기에 성공했고, 사용률 0, 활성 런타임 0."""
    return bool(snap.get("ok")) and snap["rate_per_hr"] == 0 and snap["active_assignments"] == 0
