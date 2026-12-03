"""colab/runtime.py → GPU 세션용 Colab 노트북 하나."""

from __future__ import annotations

import json
from pathlib import Path

from .config import REPO_ROOT
from .files import atomic_write

COLAB = REPO_ROOT / "colab"

INTRO = """# world-maker · Colab 런타임

이 노트북은 생성물입니다 (`world-maker notebook`). 고칠 때는 저장소의 `colab/runtime.py` 를 고치세요.

**준비 (한 번만)** — 왼쪽 🔑 보안 비밀에 추가하고 노트북 액세스를 켭니다.

| 이름 | 필수 | 내용 |
|---|---|---|
| `TS_AUTHKEY` | ✅ | Tailscale 인증 키 (ephemeral + pre-approved 권장) |
| `HF_TOKEN` | 필요 시 | Hugging Face 토큰 — 게이트 모델을 받을 때 |
| `WM_APP_URL` | | 로컬 앱 주소, 예: `http://100.x.y.z:8765` (`--bind tailnet` 으로 띄운 경우) |
| `WM_APP_RUNTIME_TOKEN` | | `world-maker token runtime` 출력값 — 있으면 세션을 앱에 자동 등록 |
| `WM_SIDECAR_TOKEN` | | 사이드카 토큰을 고정하고 싶을 때 (없으면 생성) |

**실행** — 런타임 유형을 GPU로 고르고 [모두 실행]."""

WAIT = """## 대기
아래 셀은 세션이 살아 있는 동안 계속 실행됩니다. 앱에서 **세션 종료**를 누르면
이 셀이 런타임을 해제합니다. 해제 후 Colab 리소스 화면에서 요금 0/hr 을 확인하세요."""


def _lines(text: str) -> list[str]:
    lines = text.splitlines(keepends=True)
    if lines and lines[-1].endswith("\n"):
        lines[-1] = lines[-1][:-1]
    return lines


def _md(text: str) -> dict:
    return {"cell_type": "markdown", "metadata": {}, "source": _lines(text)}


def _code(text: str, title: str | None = None) -> dict:
    meta = {"cellView": "form"} if title else {}
    src = (f"# @title {title}\n" if title else "") + text
    return {"cell_type": "code", "execution_count": None, "metadata": meta, "outputs": [],
            "source": _lines(src)}


def build_notebook() -> dict:
    runtime_src = (COLAB / "runtime.py").read_text(encoding="utf-8")
    settings = (
        "import sys\n"
        "sys.path.insert(0, '/content')\n"
        "import wm_runtime as wm\n"
        "\n"
        "GPU = 'A100'\n"
        "HOSTNAME = 'wm-colab'  # tailnet 에 보일 이름\n"
    )
    cells = [
        _md(INTRO),
        _code("%%writefile /content/wm_runtime.py\n" + runtime_src, None),
        _code(settings, "설정 (GPU)"),
        _code("info = wm.up(gpu=GPU, name=HOSTNAME)\n", "세션 준비: GPU 확인 → tailnet → 사이드카"),
        _md(WAIT),
        _code("wm.serve_forever()\n", "대기 / 원격 종료"),
    ]
    return {
        "nbformat": 4, "nbformat_minor": 0,
        "metadata": {"accelerator": "GPU",
                     "colab": {"provenance": [], "gpuType": "A100"},
                     "kernelspec": {"display_name": "Python 3", "name": "python3"},
                     "language_info": {"name": "python"}},
        "cells": cells,
    }


def notebook_path() -> Path:
    return COLAB / "world_maker_runtime.ipynb"


def render_notebook() -> str:
    return json.dumps(build_notebook(), ensure_ascii=False, indent=1) + "\n"


def write_notebook() -> Path:
    path = notebook_path()
    atomic_write(path, render_notebook().encode("utf-8"))
    return path
