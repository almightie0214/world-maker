"""앱 경로와 토큰.

상태의 원본은 데이터 디렉터리(기본 `<repo>/.world-maker`)에 파일로 산다.
"""

from __future__ import annotations

import csv
import functools
import json
import math
import os
import re
import secrets
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .files import atomic_write

REPO_ROOT = Path(os.environ.get("WORLD_MAKER_ROOT", Path(__file__).resolve().parents[2]))

# 토큰 역할. 게이트 확인(confirm)은 user 만 할 수 있다.
ROLES = ("user", "agent", "runtime", "muse")  # muse: MCP 도구(/mcp)와 읽기만


@dataclass
class Config:
    home: Path
    workflows_dir: Path
    web_dir: Path
    loras_dir: Path
    packs_dir: Path  # 캐릭터 팩 루트 (spec/factory.md 1절). 버전 관리 방식이 미결이라 설정값으로 둔다.
    prompts_dir: Path = REPO_ROOT / "prompts" / "factory"
    gen_cmd: list[str] | None = None
    gen_model: str | None = None
    gen_timeout: float = 1800.0

    @classmethod
    def load(cls, home: str | Path | None = None) -> "Config":
        home = Path(home or os.environ.get("WORLD_MAKER_HOME") or REPO_ROOT / ".world-maker")
        loras = os.environ.get("WORLD_MAKER_LORAS")
        packs = os.environ.get("WORLD_MAKER_PACKS")
        command = os.environ.get("WORLD_MAKER_GEN_CMD")
        argv = None
        if command:
            try:
                argv = json.loads(command)
            except json.JSONDecodeError as e:
                raise ValueError("WORLD_MAKER_GEN_CMD는 argv JSON 배열이어야 합니다") from e
            if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv) or not argv[0]:
                raise ValueError("WORLD_MAKER_GEN_CMD는 명령이 있는 문자열 argv 배열이어야 합니다")
        try:
            timeout = float(os.environ.get("WORLD_MAKER_GEN_TIMEOUT", "1800"))
        except ValueError as e:
            raise ValueError("WORLD_MAKER_GEN_TIMEOUT은 양수 초여야 합니다") from e
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("WORLD_MAKER_GEN_TIMEOUT은 유한한 양수 초여야 합니다")
        cfg = cls(
            home=home,
            workflows_dir=REPO_ROOT / "workflows",
            web_dir=REPO_ROOT / "web",
            loras_dir=Path(loras) if loras else home / "loras",
            packs_dir=Path(packs) if packs else home / "packs",
            gen_cmd=argv,
            gen_model=os.environ.get("WORLD_MAKER_GEN_MODEL") or None,
            gen_timeout=timeout,
        )
        cfg.ensure_dirs()
        return cfg

    @property
    def jobs_dir(self) -> Path:
        return self.home / "jobs"

    @property
    def sessions_dir(self) -> Path:
        return self.home / "sessions"

    @property
    def inputs_dir(self) -> Path:
        return self.home / "inputs"

    @property
    def outputs_dir(self) -> Path:
        return self.home / "outputs"

    def ensure_dirs(self) -> None:
        for d in (self.home, self.jobs_dir, self.sessions_dir, self.inputs_dir,
                  self.outputs_dir, self.loras_dir, self.packs_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.home.chmod(0o700)  # 토큰·세션 기록이 있다 — 다른 사용자가 못 읽게
        for p in self.home.glob("*.token"):  # 예전 버전이 만든 토큰 파일 권한도 바로잡는다
            p.chmod(0o600)
        if os.name == "nt":  # Windows 의 chmod 는 읽기 전용 표시만 바꾼다 — ACL 로 막는다
            _restrict_windows(self.home)

    def token_path(self, role: str) -> Path:
        return self.home / f"{role}.token"

    def token(self, role: str, *, rotate: bool = False) -> str:
        """역할별 토큰. 없으면 만들고 로컬 파일(0600)에만 보관한다."""
        if role not in ROLES:
            raise ValueError(role)
        path = self.token_path(role)
        if path.exists() and not rotate:
            return path.read_text().strip()
        tok = f"wm_{role}_{secrets.token_urlsafe(24)}"
        atomic_write(path, (tok + "\n").encode())
        return tok

    def tokens(self) -> dict[str, str]:
        """token → role"""
        return {self.token(r): r for r in ROLES}


@functools.cache
def _user_sid() -> str:
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"],
                         capture_output=True, text=True, errors="replace", check=True).stdout
    return next(csv.reader([out.strip()]))[1]


def _dacl_sddl(path: Path) -> str:
    """경로의 DACL 을 SDDL 문자열로 ("D:PAI(A;OICI;FA;;;SY)..."). 못 읽으면 ""."""
    from ctypes import WinDLL, byref, c_void_p, c_wchar_p
    adv, k32 = WinDLL("advapi32"), WinDLL("kernel32")
    sd, s = c_void_p(), c_wchar_p()
    dacl_info, se_file_object, sddl_revision = 4, 1, 1
    if adv.GetNamedSecurityInfoW(str(path), se_file_object, dacl_info,
                                 None, None, None, None, byref(sd)):
        return ""
    try:
        if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(
                sd, sddl_revision, dacl_info, byref(s), None):
            return ""
        try:
            return s.value or ""
        finally:
            k32.LocalFree(s)
    finally:
        k32.LocalFree(sd)


def _restrict_windows(path: Path) -> None:
    """상속을 끊고 현재 사용자·SYSTEM·Administrators 만 남긴다 (~/.ssh 와 같은 기준).

    (OI)(CI) 라 안에 있거나 새로 생기는 파일·폴더는 이 ACL 을 물려받는다.
    이름은 언어마다 달라서 SID(*S-...)로 준다.
    이미 그렇게 돼 있으면 손대지 않는다: icacls 는 하위 파일 ACL 을 모두 다시 써서 ChangeTime 이
    바뀌고, 그러면 LoKr 해시 캐시가 매번 무효가 된다.
    """
    want = {f"(A;OICI;FA;;;{_user_sid()})", "(A;OICI;FA;;;SY)", "(A;OICI;FA;;;BA)"}
    dacl = _dacl_sddl(path)
    if dacl.startswith("D:P") and set(re.findall(r"\([^)]*\)", dacl)) == want:
        return
    r = subprocess.run(
        ["icacls", str(path), "/inheritance:r", "/grant:r",
         f"*{_user_sid()}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F"],
        capture_output=True, text=True, errors="replace")
    if r.returncode:  # 못 막았으면 토큰을 만들기 전에 멈춘다
        raise RuntimeError(f"{path} 의 권한을 제한하지 못했습니다: {(r.stdout + r.stderr).strip()}")
