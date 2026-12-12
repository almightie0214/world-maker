"""앱의 중심 객체: 저장소, 템플릿, 원격 클라이언트, 작업 kind 레지스트리."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import __version__, colabcli
from .billing import ColabBilling
from .config import Config
from .eventlog import EventLog
from .files import atomic_write
from .remote import ComfyClient, ComfyWatch, RemoteError, SidecarClient, WebSocket
from .store import TERMINAL, JobStore, RecordError, Store, encode_record, new_id, now
from .workflows import load_templates

SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
REPORT_AFTER_MIN = 45  # 운영 규칙: 세션 나이 ~45분부터 상태 보고를 먼저 한다.
TAILNET_V4 = ipaddress.ip_network("100.64.0.0/10")
TAILNET_V6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")


GPU_NAME_HINTS = {
    "G4": ("RTX PRO 6000",),
    "A100": ("A100",),
    "H100": ("H100",),
    "L4": ("L4",),
    "T4": ("T4",),
    "V100": ("V100",),
    "P100": ("P100",),
}
# 세션 재사용에서 서로 대체 가능한 대형 GPU 티어 (전부 80GB 이상급).
# 작은 티어(L4/T4 등)는 요구와 정확히 같아야 한다.
GPU_EQUIV_TIERS = {"A100", "H100", "G4"}


def _gpu_tier(value: str | None) -> str:
    """티어 코드나 장치명을 티어 코드로 정규화한다. 모르면 대문자 원문."""
    if not value:
        return ""
    text = value.strip().upper()
    if text in GPU_NAME_HINTS:
        return text
    lowered = value.lower()
    for tier, hints in GPU_NAME_HINTS.items():
        if any(h.lower() in lowered for h in hints):
            return tier
    return text


def gpu_matches(required: str, session_gpu: str | None) -> bool:
    """요구 GPU와 세션 GPU가 이 작업을 돌릴 수 있는 조합인지.

    세션의 gpu 필드는 시작 직후에는 티어 코드("G4")지만 원격 상태 확인이
    돌면 런타임이 보고한 장치명("NVIDIA RTX PRO 6000 Blackwell Server
    Edition")으로 덮인다. 티어 코드를 장치명에 부분 문자열로 대조하던
    기존 검사는 G4 세션을 영원히 거부했다 — 런타임 check_gpu와 같은
    매핑으로 양쪽을 티어로 정규화해 비교한다.
    """
    req = _gpu_tier(required)
    have = _gpu_tier(session_gpu)
    if not req or not have:
        return False
    if req == have:
        return True
    return req in GPU_EQUIV_TIERS and have in GPU_EQUIV_TIERS


class JobError(RuntimeError):
    """작업 실패(사용자에게 그대로 보여 줄 메시지). 기계가 갈래를 나눌 실패엔 code를 붙인다 —
    문구는 사람용이라 바뀔 수 있고, 판단은 job["error_code"]로만 한다."""

    def __init__(self, message: str = "", code: str | None = None):
        super().__init__(message)
        self.code = code


class Cancelled(RuntimeError):
    pass


class QuotaError(RuntimeError):
    """저장 한도 초과."""


def resolve_host(host: str) -> list[str]:
    """호스트 이름 → IP 목록 (MagicDNS 이름 검사용)."""
    try:
        return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None)})
    except OSError:
        return []


def check_remote_url(url: str, what: str, *, resolver: Callable[[str], list[str]] = resolve_host) -> str:
    """세션 URL 은 http + tailnet(또는 루프백) 주소만 받는다. 이름이면 풀어서 모든 주소가 그래야
    한다 (Tailscale Funnel 의 공개 *.ts.net 이름은 공인 IP 로 풀리므로 거부된다)."""
    if not isinstance(url, str):
        raise JobError(f"{what} 는 문자열이어야 함")
    try:
        u = urlsplit(url)
        host, _ = u.hostname, u.port
    except ValueError:
        raise JobError(f"{what} 형식이 올바르지 않음: {url!r}") from None
    if u.scheme != "http" or not host or u.path not in ("", "/") or u.query or u.username:
        raise JobError(f"{what} 는 http://<tailnet 주소>:<포트> 형식이어야 함: {url!r}")
    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        ips = [ipaddress.ip_address(a) for a in resolver(host)]
        if not ips:
            raise JobError(f"{what} 의 호스트 이름을 풀 수 없음: {host}") from None

    def ok(ip):
        return ip in TAILNET_V4 or ip in TAILNET_V6 or ip.is_loopback
    if not all(ok(ip) for ip in ips):
        raise JobError(f"{what} 는 tailnet(100.64.0.0/10, fd7a:115c:a1e0::/48) 주소만 허용"
                       + f": {host}")
    # 검사한 IP 로 고정한다 — 나중에 이름이 다른 주소로 풀려도(DNS rebinding) 영향이 없게.
    ip = ips[0]
    netloc = (f"[{ip}]" if ip.version == 6 else str(ip)) + (f":{u.port}" if u.port else "")
    return f"http://{netloc}"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def change_time_ns(path: Path, st: os.stat_result) -> int | None:
    """내용을 쓰면 바뀌고 보통의 도구로는 되돌릴 수 없는 시각. 모르면 None (그때는 캐시하지 않는다).

    POSIX 는 st_ctime 이다. Windows 의 st_ctime 은 생성 시각이라 덮어써도 그대로이므로
    NTFS 의 ChangeTime 을 직접 읽는다. FAT·exFAT 처럼 ChangeTime 이 없는 볼륨은 0 을 준다.
    (SetFileInformationByHandle 로 일부러 되돌리는 것까지는 막지 못한다. 드라이버가 0 대신
    LastWriteTime 을 주는 볼륨이면 mtime 을 되돌렸을 때 다시 못 알아챈다.)
    """
    if os.name != "nt":
        return st.st_ctime_ns
    return _nt_change_time(path)


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _FileBasicInfo(ctypes.Structure):
        _fields_ = [("CreationTime", ctypes.c_int64), ("LastAccessTime", ctypes.c_int64),
                    ("LastWriteTime", ctypes.c_int64), ("ChangeTime", ctypes.c_int64),
                    ("FileAttributes", wintypes.DWORD)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.GetFileInformationByHandleEx.restype = wintypes.BOOL
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _INVALID_HANDLE = wintypes.HANDLE(-1).value
    _FILE_READ_ATTRIBUTES, _SHARE_ALL, _OPEN_EXISTING, _FILE_BASIC_INFO = 0x80, 0x7, 3, 0

    def _nt_change_time(path: Path) -> int | None:
        # 속성만 읽고 모든 공유를 허용한다 — 다른 프로세스가 쥐고 있거나 바꿔치기하는 중이어도 서로 막지 않는다
        h = _k32.CreateFileW(str(path), _FILE_READ_ATTRIBUTES, _SHARE_ALL, None, _OPEN_EXISTING, 0, None)
        if h is None or h == _INVALID_HANDLE:
            return None
        try:
            info = _FileBasicInfo()
            if not _k32.GetFileInformationByHandleEx(h, _FILE_BASIC_INFO, ctypes.byref(info), ctypes.sizeof(info)):
                return None
        finally:
            _k32.CloseHandle(h)
        return info.ChangeTime or None


MAX_PARAMS_BYTES = 256 * 1024
# 세션 등록은 신뢰 결정이다: 세션은 입력을 보내는 곳이자 결과 검증·요금 판정의 근거다.
# 그래서 user(사용자)와 runtime(사용자의 Colab 노트북)만 등록한다. agent 는 등록된 세션을 쓸 뿐이다.


JSON_TYPES = {str: "문자열", dict: "객체", list: "목록", int: "정수"}


def check_params(params, schema: dict) -> None:
    """작업 params 는 kind 가 선언한 스키마(키 → 타입)대로만, 엄격한 JSON 으로, 크기 한도 안에서 받는다.
    (모르는 키·엉뚱한 타입이 저장되면 목록 API·UI·워커를 깨뜨리거나 디스크를 채울 수 있다)
    값의 의미(워크플로 존재, 범위 등)는 kind 의 validate 가 본다."""
    if not isinstance(params, dict):
        raise JobError("params 는 객체여야 합니다.")
    unknown = set(params) - set(schema)
    if unknown:
        raise JobError(f"알 수 없는 params 키: {sorted(unknown)} (가능: {sorted(schema)})")
    for key, typ in schema.items():
        if params.get(key) is not None and (
                not isinstance(params[key], typ) or (typ is int and isinstance(params[key], bool))):
            raise JobError(f"params.{key} 는 {JSON_TYPES.get(typ, typ.__name__)}여야 합니다.")
    try:
        if len(encode_record(params)) > MAX_PARAMS_BYTES:
            raise JobError(f"params 가 너무 큽니다 ({MAX_PARAMS_BYTES // 1024} KiB 한도).")
    except RecordError:
        raise JobError("params 에 기록할 수 없는 값(NaN·Infinity, UTF-8 로 못 쓰는 문자 등)이 있습니다.") from None


SETTINGS = ("gpu_retry_wait", "gpu_race", "race_grace", "idle_stop_after")


def _number(values: dict, key: str, lo: float, hi: float) -> None:
    v = values.get(key)
    if key in values and (isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi):
        raise JobError(f"{key}는 {lo:g}~{hi:g} 사이의 수여야 합니다 (불리언 제외).")


def check_settings(values) -> dict:
    if not isinstance(values, dict) or set(values) - set(SETTINGS):
        raise JobError(f"설정은 {'·'.join(SETTINGS)} 키의 객체여야 합니다.")
    _number(values, "gpu_retry_wait", 60, 3600)
    _number(values, "race_grace", 0, 600)
    _number(values, "idle_stop_after", 60, 86400)
    out = dict(values)
    if "gpu_race" in values:
        race = values["gpu_race"]
        if not isinstance(race, (list, tuple)) or any(g not in colabcli.GPUS for g in race) or len(set(race)) != len(race):
            raise JobError(f"gpu_race는 {', '.join(sorted(colabcli.GPUS))} 중 겹치지 않는 GPU의 순위 목록이어야 합니다.")
        out["gpu_race"] = tuple(race)
    return out


@dataclass
class Kind:
    name: str
    handler: Callable  # (JobContext) -> dict | None
    validate: Callable  # (World, params, role) -> 작업 기록에 더할 필드 {conditions, plan} | None. 접수 시점 검증
    needs_session: bool = True
    gate: str | None = None  # 게이트 사유. 있으면 사용자 확인 전 진행 불가.
    params: dict = field(default_factory=dict)  # params 스키마: 키 → 타입. 그 밖의 키는 접수 거부.
    prepare: Callable | None = None  # (World, params) — 접수 잠금 밖에서 미리 할 무거운 일 (해시 등)
    # 실행 줄. 줄마다 워커가 따로 돈다 — 생성 작업이 원격에서 아무리 오래 걸려도
    # 제어 작업(세션 종료)은 그 뒤에 줄 서지 않는다.
    lane: str = "gen"
    uses_session: Callable | None = None  # (job) -> bool. needs_session 이 아니어도 이 작업이 세션을 쓰는가.


@dataclass
class World:
    config: Config
    transport_factory: Callable[[str], httpx.BaseTransport | None] = lambda url: None
    poll_interval: float = 1.0
    # ComfyUI /ws 연결 함수. None 이면 듣지 않고 poll_interval 마다 확인한다(시험 기본).
    comfy_ws: Callable[[str], Any] | None = WebSocket
    comfy_safety: float = 30.0  # 알림을 듣는 동안에도 이 간격으로 /history 를 직접 확인한다(놓친 알림 대비)
    stop_timeout: float = 600.0
    idle_stop_after: float = 600.0
    direct_use_stop_after: float = 3600.0
    billing_timeout: float = 300.0  # 종료 후 요금 0/hr 을 기다리는 시간
    billing_poll: float = 10.0
    billing: ColabBilling = field(default_factory=ColabBilling)
    # session.start: 런타임이 등록하러 올 이 서버의 tailnet 주소 (serve 가 채운다. 루프백만 열었으면 None)
    app_url: str | None = None
    start_timeout: float = 1800.0  # 스크립트가 닿은 뒤부터 세션 등록까지 (처음 준비 ≈ 15분)
    deliver_timeout: float = 45.0
    start_resends: int = 3
    deliver_poll: float = 5.0
    deliver_query_timeout: float = 15.0
    colab_run: Callable[..., tuple[int, str]] = colabcli.run_captured
    colab_spawn: Callable = colabcli.spawn
    gpu_retry_wait: float = 300.0
    gpu_race: tuple = colabcli.RACE  # 이 중 하나를 요청하면 전부 동시에 요청한다. 빈 튜플이면 요청한 GPU 하나만.
    race_grace: float = 15.0  # 처음 잡힌 뒤 '동시에 잡힘'으로 보는 시간(초). 측정 없이 고른 시작값.
    kiln_poll: float = 60.0
    pipeline_tries: int = 3
    bake_more: int = 2
    resolver: Callable[[str], list[str]] = resolve_host
    inputs_quota: int = int(os.environ.get("WORLD_MAKER_INPUTS_QUOTA", 4 * 1024 ** 3))
    kinds: dict[str, Kind] = field(default_factory=dict)

    def __post_init__(self):
        self.admit = threading.RLock()  # 접수(검증+생성)·세션 등록·입력 저장·설정을 직렬화
        self._direct_use_requests: dict[str, object] = {}
        settings_path = self.config.home / "settings.json"
        try:
            saved = settings_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            pass
        except UnicodeError as e:
            raise ValueError(f"{settings_path}: {e}") from e
        else:
            try:
                loaded = json.loads(saved)
                if isinstance(loaded, dict):
                    loaded.pop("session_limit", None)  # 없앤 설정 — 예전 파일도 그대로 뜨고, 다음 저장에서 빠진다
                for key, value in check_settings(loaded).items():
                    setattr(self, key, value)
            except (ValueError, JobError) as e:
                raise ValueError(f"{settings_path}: {e}") from e
        from .events import Hub
        from .monitor import Monitor
        self.event_log = EventLog(self.config.home)  # 진단용 JSONL — 절대 호출부를 깨지 않는다
        self.events = Hub()
        self.monitor = Monitor(self)
        self.jobs = JobStore(self.config.jobs_dir, self.events)
        self.sessions = Store(self.config.sessions_dir, self.events, "session")
        from .packs import Packs
        self.packs = Packs(self)
        from .presets import FormPresets
        self.form_presets = FormPresets(self)
        from .datasets import Datasets
        self.datasets = Datasets(self)
        self._lora_sha: dict[tuple, str] = {}
        from .kinds import register_all
        register_all(self)

    def evt(self, event: str, **fields) -> None:
        """진단 이벤트 기록. 로깅 실패가 본 작업을 깨지 않게 여기서 전부 삼킨다."""
        try:
            self.event_log.log(event, **fields)
        except Exception:
            pass

    # ---------- 설정 ----------
    def settings(self) -> dict:
        with self.admit:
            return self._settings()

    def _settings(self) -> dict:
        return {k: list(v) if isinstance(v, tuple) else v for k in SETTINGS for v in [getattr(self, k)]}

    def save_settings(self, values, role: str) -> dict:
        checked = check_settings(values)
        with self.admit:
            merged = {**self._settings(), **checked}
            atomic_write(self.config.home / "settings.json",
                         encode_record({k: list(v) if isinstance(v, tuple) else v for k, v in merged.items()}))
            for key, value in check_settings(merged).items():
                setattr(self, key, value)
            return self._settings()

    # ---------- 템플릿 / 입력 ----------
    def templates(self) -> dict[str, dict]:
        return load_templates(self.config.workflows_dir)

    def save_input(self, data: bytes, filename: str) -> dict:
        sha = hashlib.sha256(data).hexdigest()
        ext = Path(filename).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext or "."):
            ext = ".bin"
        path = self.config.inputs_dir / f"{sha}{ext}"
        with self.admit:  # 한도 확인과 쓰기를 한 덩어리로
            if not path.exists():
                used = sum(p.stat().st_size for p in self.config.inputs_dir.iterdir() if p.is_file())
                if used + len(data) > self.inputs_quota:
                    raise QuotaError("입력 폴더 한도를 넘습니다 (WORLD_MAKER_INPUTS_QUOTA).")
                atomic_write(path, data)
        return {"ref": f"input:{sha}", "sha256": sha, "bytes": len(data), "filename": filename}

    def input_path(self, ref: str) -> Path:
        if not ref.startswith("input:") or not SHA_RE.match(ref[6:]):
            raise JobError(f"입력 참조 형식은 input:<sha256>: {ref!r}")
        matches = list(self.config.inputs_dir.glob(f"{ref[6:]}.*"))
        if not matches:
            raise JobError(f"입력 파일 없음: {ref} (먼저 POST /inputs 로 올리세요)")
        return matches[0]

    def lora_path(self, name: str) -> Path:
        if not SAFE_NAME.match(name):
            raise JobError(f"LoKr 파일명이 올바르지 않음: {name!r}")
        path = self.config.loras_dir / name
        if not path.is_file():
            raise JobError(f"LoKr 파일 없음: {path}")
        return path

    @staticmethod
    def _lora_key(path: Path) -> tuple | None:
        st = path.stat()
        # 바뀐 시각(ctime)은 사용자가 되돌릴 수 없다 — 크기·mtime 이 같게 덮어써도 다시 해시한다
        changed = change_time_ns(path, st)
        return None if changed is None else (str(path), st.st_ino, st.st_size, st.st_mtime_ns, changed)

    def lora_sha(self, path: Path) -> str:
        key = self._lora_key(path)
        if key is None:
            return sha256_file(path)
        if key not in self._lora_sha:
            self._lora_sha[key] = sha256_file(path)
        return self._lora_sha[key]

    def cached_lora_sha(self, path: Path) -> str | None:
        key = self._lora_key(path)
        return None if key is None else self._lora_sha.get(key)

    def list_loras(self) -> list[dict]:
        """목록은 빠르게: SHA-256 은 이미 계산된 것만 (없으면 null — GET /loras/:name 이 계산한다).
        우리가 학습한 파일은 이름에서 출처(about)와 쓸 수 있는 워크플로(workflows)를 붙인다 — 모르는 파일엔 없다."""
        origin = self._lora_origins()
        return [{"name": p.name, "bytes": p.stat().st_size, "sha256": self.cached_lora_sha(p), **origin(p.name)}
                for p in sorted(self.config.loras_dir.iterdir())
                if p.is_file() and SAFE_NAME.match(p.name)]

    def _lora_origins(self) -> Callable[[str], dict]:
        """학습이 설치하는 이름 — 데이터셋: {trigger}-{dataset id 8:20}-s{step}, 정체성: {token}-{style}-s{step}."""
        from . import visual
        styles = visual.load()["styles"]
        templates = self.templates()
        unets = {n: {v["inputs"].get("unet_name") for v in t["graph"].values() if v.get("class_type") == "UNETLoader"}
                 for n, t in templates.items()}
        all_datasets = self.datasets.all()
        datasets = {d["id"][8:20]: d for d in all_datasets}
        trained = {r["lora"]: r.get("style") for d in all_datasets for r in d.get("runs", []) if r.get("lora")}
        purpose = {"identity": "인물", "style": "화풍", "concept": "개념"}

        def fits(style: str | None) -> list[str]:
            # 작풍의 워크플로와 같은 체크포인트를 읽는 워크플로 중 LoRA 칸이 있는 것 (예: moss → 그리기·편집)
            base = unets.get((styles.get(style) or {}).get("workflow"), set()) - {None}
            return sorted(n for n, t in templates.items() if base & unets[n]
                          and any(p.get("type") == "lora" for p in t["params"].values()))

        def origin(name: str) -> dict:
            m = re.fullmatch(r"(.+)-([A-Za-z0-9_]+)-s(\d+)\.safetensors", name)
            if not m:
                return {}
            who, mid, step = m.groups()
            if mid in styles:
                return {"style": mid, "workflows": fits(mid), "about": f"캐릭터 {who} 정체성 · {step}스텝"}
            d = datasets.get(mid)
            if d is None:
                return {}
            kind = purpose.get(d.get("purpose"), d.get("purpose") or "")
            style = trained.get(name) or d.get("style")  # 학습 뒤 데이터셋 작풍을 바꿔도 학습 당시 작풍
            return {"style": style, "workflows": fits(style),
                    "about": " · ".join(filter(None, [f"{d['name']} 데이터셋", kind, f"트리거 {who}", f"{step}스텝"]))}
        return origin

    def lora_info(self, name: str) -> dict:
        path = self.lora_path(name)
        return {"name": name, "bytes": path.stat().st_size, "sha256": self.lora_sha(path)}

    # ---------- 세션 ----------
    def register_session(self, *, name: str, comfy_url: str, sidecar_url: str | None,
                         sidecar_token: str | None, gpu: str | None, created_by: str) -> dict:
        try:
            encode_record({"name": name, "gpu": gpu, "sidecar_token": sidecar_token})
        except RecordError:
            raise JobError("세션 필드에 기록할 수 없는 문자가 있습니다.") from None
        comfy_url = check_remote_url(comfy_url, "comfy_url", resolver=self.resolver)
        sidecar_url = (check_remote_url(sidecar_url, "sidecar_url", resolver=self.resolver)
                       if sidecar_url else None)
        with self.admit:
            return self._put_session(name, comfy_url, sidecar_url, sidecar_token, gpu, created_by)

    def _put_session(self, host, comfy_url, sidecar_url, sidecar_token, gpu, created_by) -> dict:
        ts = now()
        # 등록은 다른 세션의 상태를 바꾸지 않는다 (게이트 없이 과금 중인 세션을 숨길 수 없게).
        # 같은 런타임의 재등록(노트북 재실행: 같은 주소 + 같은 사이드카 토큰)만 기존 기록을 갱신한다.
        if sidecar_token:
            for old in self.active_sessions():
                if old["comfy_url"] == comfy_url and old.get("sidecar_token") and \
                        hmac.compare_digest(old["sidecar_token"].encode(), sidecar_token.encode()):
                    done = self.sessions.update(old["id"], gpu=gpu, host=host)
                    self.evt("session.registered", session_id=old["id"], host=host,
                                       gpu=gpu, created_by=created_by, reregistered=True)
                    return done
        # 세션 이름은 서버가 붙인다: 날짜 (그날의 순번). 런타임이 알려 준 이름(호스트 이름)은 host 로 남긴다.
        day = datetime.now().astimezone().strftime("%Y-%m-%d")
        name = f"{day} ({1 + sum(1 for s in self.sessions.all() if s['name'].startswith(day + ' ('))})"
        billing = self.monitor.billing()
        rec = {
            "id": new_id("ses"), "name": name, "host": host, "state": "active",
            "comfy_url": comfy_url,
            "sidecar_url": sidecar_url,
            "sidecar_token": sidecar_token, "gpu": gpu,
            "direct_use_at": None,
            "created_by": created_by, "created_at": ts, "updated_at": ts, "stopped_at": None,
            # 세션이 쓴 CU = cu_start - cu_end (계정 잔액 기준이라 겹쳐 돈 다른 런타임의 사용분도 섞인다).
            # 여기서는 Monitor 가 마지막으로 읽은 잔액(원격 I/O 없음). session.start 는 런타임을 만들기 전 잔액으로 덮어쓴다.
            "cu_start": billing["balance"] if billing.get("ok") else None, "cu_end": None,
        }
        done = self.sessions.put(rec)
        self.evt("session.registered", session_id=done["id"], host=host,
                           gpu=gpu, created_by=created_by, reregistered=False)
        return done

    def active_sessions(self) -> list[dict]:
        return [s for s in self.sessions.all() if s["state"] == "active"]

    def idle_limit(self, session: dict) -> float:
        return self.direct_use_stop_after if session.get("direct_use_at") else self.idle_stop_after

    def mark_direct_use(self, session_id: str, role: str, on: bool = True) -> dict:
        with self.admit:
            if not self.sessions.get(session_id):
                raise KeyError(session_id)
            if on:
                jobs = self.jobs.all()
                # 실행 중인 종료도 일반 running에 포함되므로 구체적인 종료 사유를 먼저 보존한다.
                for job in jobs:
                    if job["kind"] == "session.stop" and job["params"].get("session_id") == session_id and \
                            job["state"] in ("awaiting_confirm", "queued", "running"):
                        raise JobError(f"이 세션의 종료 작업이 이미 있습니다: {job['id']} ({job['state']})")
                if any(j["state"] == "running" and j.get("session_id") == session_id for j in jobs):
                    raise JobError("이 세션에서 실행 중인 작업이 있습니다.")
            done = self.sessions.transition(session_id, ("active",), direct_use_at=now() if on else None)
            if not done:
                raise JobError("활성 세션만 직접 사용 표시를 바꿀 수 있습니다.")
            if not on:
                self._direct_use_requests.pop(session_id, None)
                return done
            request = object()
            self._direct_use_requests[session_id] = request
        # 표시가 세션을 예약한다. 네트워크 대기는 다른 세션의 접수·제어를 막지 않는다.
        sidecar = None
        try:
            error = None
            try:
                sidecar = self.sidecar(done, timeout=125)
                if not sidecar:
                    raise JobError("사이드카 없음")
                result = sidecar.gpu("comfy")
                if result.get("error"):
                    raise JobError(result["error"])
            except (RemoteError, JobError) as e:
                error = e
            with self.admit:
                current = self.sessions.get(session_id)
                if (self._direct_use_requests.get(session_id) is not request
                        or current["state"] != "active" or not current.get("direct_use_at")
                        or self.stopping(session_id)):
                    raise JobError("직접 사용 요청 뒤 세션 상태가 바뀌었습니다. 현재 상태를 확인하세요.")
                done = self.sessions.update(session_id, direct_use_error=str(error) if error else None)
            if error:
                raise JobError(f"ComfyUI 넘기기 실패: {error}") from error
            return done
        finally:
            try:
                if sidecar:
                    sidecar.close()
            finally:
                with self.admit:
                    if self._direct_use_requests.get(session_id) is request:
                        self._direct_use_requests.pop(session_id)

    def resolve_session(self, session_id: str) -> dict:
        s = self.sessions.get(session_id)
        if not s:
            raise JobError(f"세션 없음: {session_id}")
        if s["state"] != "active":
            raise JobError(f"세션이 활성 상태가 아님: {session_id} ({s['state']})")
        return s

    def held_runtimes(self, exclude: str | None = None) -> int:
        """세션으로 넘기지 않은 Colab 런타임을 쥔 실행 중 작업 수."""
        return sum(1 for job in self.jobs.all()
                   if job["id"] != exclude and job["state"] == "running"
                   and job["runtime"].get("colab_runtime"))

    def uses_session(self, job: dict) -> bool:
        k = self.kinds.get(job["kind"])
        return bool(k and (k.needs_session or (k.uses_session and k.uses_session(job))))

    def lane_of(self, job: dict) -> str:
        """고정된 작업 계획으로 세션 LLM만 생성 줄에 세운다."""
        k = self.kinds.get(job["kind"])
        if job["kind"] in ("prompt.write", "video.storyboard", "dataset.caption", "kiln.judge") and self.uses_session(job):
            return "gen"
        return k.lane if k else "gen"

    def stopping(self, sid: str) -> bool:
        return any(j["kind"] == "session.stop" and j["state"] not in TERMINAL
                   and j["params"].get("session_id") == sid for j in self.jobs.all())

    def bound_sessions(self, jobs: list[dict] | None = None) -> set[str]:
        jobs = self.jobs.all() if jobs is None else jobs
        by_id = {j["id"]: j for j in jobs}
        bound = set()
        for job in jobs:
            if job["state"] in TERMINAL:
                continue
            for sid in (job.get("session_id"), job["params"].get("session_id")):
                if sid:
                    bound.add(sid)
            child = by_id.get(job["runtime"].get("child"))
            if child and child.get("session_id"):
                bound.add(child["session_id"])
        return bound

    def required_gpu(self, job: dict) -> str:
        if job["kind"] in ("kiln.bake", "kiln.export", "factory.train_identity", "dataset.train"):
            return (job.get("conditions") or {}).get("gpu") or job["params"].get("gpu") or "A100"
        return ((job.get("plan") or {}).get("template") or {}).get("gpu", "A100")

    def pick_session(self, job: dict) -> dict | None:
        """admit 안에서 호출하며, None은 직접 사용/다른 GPU 시작을 기다림이다."""
        if job["state"] == "running":
            return self.sessions.get(job.get("session_id")) if job.get("session_id") else None
        sid = job["params"].get("session_id")
        if sid:
            session = self.resolve_session(sid)
            if self.stopping(sid):
                raise JobError(f"세션 종료 작업이 열려 있습니다: {sid}")
            if session.get("direct_use_at"):
                return None
            if job["kind"] != "session.change_models" and not gpu_matches(self.required_gpu(job), session.get("gpu")):
                raise JobError(f"필요한 GPU({self.required_gpu(job)})와 지정한 세션 GPU({session.get('gpu')})가 맞지 않습니다.")
            if not session.get("sidecar_url") or not session.get("sidecar_token"):
                raise JobError("지정한 세션에 사이드카가 없습니다.")
            return session
        rt = job["runtime"]
        start_id = rt.get("start")
        if start_id:
            start = self.jobs.get(start_id)
            if start["state"] in ("failed", "cancelled"):
                raise JobError(f"세션 시작 {start_id} {start['state']}: {start.get('error') or '취소됨'}")
            if start["state"] not in TERMINAL:
                return None  # 시작이 런타임 소유를 세션에 넘긴 뒤에만 사용한다.
        gpu = self.required_gpu(job)
        candidates = [s for s in self.active_sessions()
                      if s.get("sidecar_url") and s.get("sidecar_token")
                      and not s.get("direct_use_at") and not self.stopping(s["id"])
                      and gpu_matches(gpu, s.get("gpu"))]
        if candidates:
            return candidates[-1]
        starts = [j for j in self.jobs.all() if j["kind"] == "session.start" and j["state"] not in TERMINAL]
        start = starts[0] if starts else self.submit("session.start", {"gpu": gpu, "fit": True}, job["created_by"])
        if gpu_matches(gpu, start["params"].get("gpu") or "A100") and start_id != start["id"]:
            self.jobs.update(job["id"], runtime={**rt, "start": start["id"]})
            text = f"이 작업에 맞는 GPU({gpu})의 세션을 엽니다 — {start['id']} (세션 대기)"
            self.jobs.append_log(job["id"], text)
            self.jobs.append_log(start["id"], f"작업 {job['id']}이 이 시작을 기다립니다: GPU({gpu})")
        return None

    def comfy(self, s: dict, timeout: float = 30.0) -> ComfyClient:
        if not s:
            raise JobError("기록된 세션이 없습니다.")
        return ComfyClient(s["comfy_url"], self.transport_factory(s["comfy_url"]), timeout)

    def comfy_watch(self, comfy: ComfyClient, client_id: str) -> ComfyWatch | None:
        return None if self.comfy_ws is None else ComfyWatch(comfy.http.base_url, client_id,
                                                             self.events.wake, self.comfy_ws)

    def sidecar(self, s: dict, timeout: float = 30.0) -> SidecarClient | None:
        if not s or not s.get("sidecar_url") or not s.get("sidecar_token"):
            return None
        return SidecarClient(s["sidecar_url"], s["sidecar_token"],
                             self.transport_factory(s["sidecar_url"]), timeout)

    def public_session(self, s: dict, probe: bool = False) -> dict:
        """API 용 세션 보기. 원격 I/O 를 하지 않는다 — probe 는 Monitor 가 남긴 마지막 값."""
        out = {k: v for k, v in s.items() if k != "sidecar_token"}
        out["has_sidecar"] = bool(s.get("sidecar_url") and s.get("sidecar_token"))
        out["idle_stop_after"] = self.idle_limit(s)
        age = (datetime.now().astimezone() - datetime.fromisoformat(s["created_at"])).total_seconds() / 60
        out["age_minutes"] = round(age, 1)
        out["report_due"] = s["state"] == "active" and age >= REPORT_AFTER_MIN
        if probe and s["state"] == "active":
            out["probe"] = self.monitor.probe_of(s["id"])
        return out

    def probe(self, s: dict) -> dict:
        """원격 상태 확인 (제한 시간 5초씩). API 요청 스레드에서는 부르지 않는다 — Monitor 와 작업만."""
        res: dict = {"comfy": False, "checked_at": now()}
        try:
            stats = self.comfy(s, timeout=5).system_stats()
            res["comfy"] = True
            devs = stats.get("devices") if isinstance(stats, dict) else None
            dev = devs[0] if isinstance(devs, list) and devs and isinstance(devs[0], dict) else {}
            res["gpu"] = dev.get("name")
            res["vram_total"] = dev.get("vram_total")
            res["vram_free"] = dev.get("vram_free")
            system = stats.get("system") if isinstance(stats, dict) else None
            res["comfyui_version"] = system.get("comfyui_version") if isinstance(system, dict) else None
        except RemoteError as e:
            res["comfy_error"] = str(e)[:300]
        sc = self.sidecar(s, timeout=5)
        if sc:
            try:
                res["sidecar"] = sc.status()
            except RemoteError as e:
                res["sidecar_error"] = str(e)[:300]
        return res

    # ---------- 작업 ----------
    def submit(self, kind: str, params: dict, created_by: str) -> dict:
        k = self.kinds.get(kind)
        if not k:
            raise JobError(f"알 수 없는 kind: {kind} (가능: {sorted(self.kinds)})")
        check_params(params, k.params)
        gate = {"reason": k.gate, "confirmed_by": None, "confirmed_at": None} if k.gate else None
        if k.prepare:  # 큰 파일 해시 같은 일은 잠금 밖에서 — 다른 접수·등록·업로드를 막지 않게
            k.prepare(self, params)
        # 검증과 생성을 한 덩어리로: 동시 요청이 '확인 후 쓰기' 사이에 끼어들어 한도를 넘지 못하게
        with self.admit:
            # 고정 조건은 접수할 때 정해져 작업 기록에 남는다.
            admitted = k.validate(self, params, created_by) or {}
            if params.get("session_id") and self.uses_session({"kind": kind, "params": params, **admitted}):
                self.resolve_session(params["session_id"])
                if self.stopping(params["session_id"]):
                    raise JobError("세션 종료 작업이 열려 있습니다.")
            job = self.jobs.create(kind, params, created_by, gate, **admitted)
            if kind == "session.stop":
                self._direct_use_requests.pop(params["session_id"], None)
        self.jobs.append_log(job["id"], f"접수: {kind} (by {created_by})"
                             + (f" — 게이트: {k.gate}, 사용자 확인 대기" if gate else ""))
        fields = {"job_id": job["id"], "kind": kind, "created_by": created_by}
        for key in ("session_id", "gpu", "workflow"):
            if params.get(key) is not None:
                fields[key] = params[key]
        values = params.get("values")
        if isinstance(values, dict):
            for key in ("duration", "steps", "megapixels", "seed", "width", "height"):
                if values.get(key) is not None:
                    fields[key] = values[key]
        self.evt("job.submitted", **fields)
        return job

    def confirm(self, jid: str, role: str) -> dict:
        job = self.jobs.get(jid)
        if not job:
            raise KeyError(jid)
        gate = dict(job["gate"] or {}, confirmed_by=role, confirmed_at=now())
        done = self.jobs.transition(jid, ("awaiting_confirm",), state="queued", gate=gate)
        if not done:
            raise JobError(f"확인 대기 상태가 아님: {self.jobs.get(jid)['state']}")
        self.jobs.append_log(jid, "사용자 확인 → 큐에 들어감")
        return done

    def cancel(self, jid: str, role: str) -> dict:
        job = self.jobs.get(jid)
        if not job:
            raise KeyError(jid)
        done = self.jobs.transition(jid, ("queued", "awaiting_confirm"), state="cancelled")
        if done:
            self.jobs.append_log(jid, f"취소 (by {role})")
            return done
        job = self.jobs.get(jid)
        if job["state"] == "running" and self.jobs.request_cancel(jid):
            self.jobs.append_log(jid, f"취소 요청 (by {role}) — 실행 중단 대기")
            return job
        raise JobError(f"이미 끝난 작업: {self.jobs.get(jid)['state']}")

    # ---------- 결과 휴지통 ----------
    @staticmethod
    def _outputs_role(role: str) -> None:
        if role not in ("user", "agent"):
            raise PermissionError("결과 휴지통 변경은 user 또는 agent 토큰만 가능합니다.")

    @staticmethod
    def _trashable(job: dict) -> bool:
        return job["kind"] in ("gen.image", "gen.ab") and job["state"] in TERMINAL

    def _output_path(self, jid: str, name: str) -> Path:
        base = (self.config.outputs_dir / jid / "files").resolve()
        path = (base / name).resolve()
        if base not in path.parents:
            raise JobError("결과 경로가 올바르지 않습니다.")
        return path

    def _change_outputs(self, items, role: str, *, restore: bool) -> int:
        self._outputs_role(role)
        with self.jobs.lock:
            if not isinstance(items, list) or not 1 <= len(items) <= 1000:
                raise JobError("items 는 1~1000개 결과의 목록이어야 합니다.")
            jobs, selected = {}, set()
            # 모든 대상을 먼저 검증한다. 잘못된 짝 하나라도 있으면 어떤 기록도 쓰지 않는다.
            for item in items:
                if (not isinstance(item, dict) or set(item) != {"job", "name"}
                        or not all(isinstance(item[k], str) and item[k] for k in ("job", "name"))):
                    raise JobError("각 결과는 job·name 문자열의 객체여야 합니다.")
                jid, name = item["job"], item["name"]
                if (jid, name) in selected:
                    raise JobError("같은 결과를 중복 지정할 수 없습니다.")
                selected.add((jid, name))
                if jid not in jobs:
                    jobs[jid] = self.jobs.get(jid)
                job = jobs[jid]
                if not job or not self._trashable(job):
                    raise JobError("끝난 gen.image·gen.ab 작업의 결과만 바꿀 수 있습니다.")
                output = next((o for o in job["outputs"] if o["name"] == name), None)
                if output is None or ("trashed_at" in output) != restore or output.get("purging"):
                    raise JobError("복원할 휴지통 결과가 없습니다." if restore else "살아 있는 결과가 없습니다.")
                if restore and not self._output_path(jid, name).is_file():
                    raise JobError("파일이 없는 결과는 복원할 수 없습니다.")
            stamp = now()
            for jid, job in jobs.items():
                for output in job["outputs"]:
                    if (jid, output["name"]) in selected:
                        if restore:
                            del output["trashed_at"]
                        else:
                            output["trashed_at"] = stamp
                self.jobs.put(job)
            return len(selected)

    def trash_outputs(self, items, role: str) -> int:
        return self._change_outputs(items, role, restore=False)

    def restore_outputs(self, items, role: str) -> int:
        return self._change_outputs(items, role, restore=True)

    def trash(self) -> list[dict]:
        with self.jobs.lock:
            items = [{"job": job, "output": output}
                     for job in self.jobs.all() if self._trashable(job)
                     for output in job["outputs"] if "trashed_at" in output]
            return sorted(items, key=lambda item: item["output"]["trashed_at"], reverse=True)

    def empty_trash(self, role: str) -> int:
        from .kinds.gen import remember_serial

        self._outputs_role(role)
        deleted = 0
        with self.jobs.lock:
            for item in self.trash():
                jid, name = item["job"]["id"], item["output"]["name"]
                job = self.jobs.get(jid)  # 같은 작업의 앞선 항목을 비운 변경을 보존한다.
                output = next(o for o in job["outputs"] if o["name"] == name)
                if not output.get("purging"):
                    output["purging"] = True
                    job = self.jobs.put(job)  # 실패하면 파일·메모리 모두 휴지통 상태 그대로다.
                remember_serial(self.config.outputs_dir, name)
                self._output_path(jid, name).unlink(missing_ok=True)
                manifest_path = self.config.outputs_dir / jid / "manifest.json"
                if manifest_path.is_file():
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    manifest["outputs"] = [o for o in manifest["outputs"] if o["name"] != name]
                    atomic_write(manifest_path, encode_record(manifest))
                job["outputs"] = [o for o in job["outputs"] if o["name"] != name]
                result = job.get("result")
                if result:
                    for entry in [result, *result.get("arms", [])]:
                        if "outputs" in entry:
                            entry["outputs"] = [n for n in entry["outputs"] if n != name]
                self.jobs.put(job)
                deleted += 1
        return deleted

    # ---------- 목록 정리 (보관) ----------
    # 보관은 기록의 표시일 뿐 상태를 바꾸지 않는다. 끝난 작업과 끝난 세션만 보관할 수 있어서,
    # 확인을 기다리는 게이트나 돌고 있는 작업·세션은 목록에서 숨길 수 없다.
    # 보관은 사용자가 자기 목록을 정리하는 결정이다 — 실패한 종료처럼 사용자가 봐야 할 것을
    # 다른 역할이 치울 수 없게 user 만 한다.
    def archive_job(self, jid: str, role: str, archived: bool = True) -> dict:
        if not self.jobs.get(jid):
            raise KeyError(jid)
        done = self.jobs.transition(jid, TERMINAL, archived=archived)
        if not done:
            raise JobError("끝난 작업(완료·실패·취소)만 보관할 수 있습니다.")
        return done

    def archive_finished_jobs(self, role: str) -> int:
        n = 0
        for j in self.jobs.all():
            if j["state"] in TERMINAL and not j.get("archived") and \
                    self.jobs.transition(j["id"], TERMINAL, archived=True):
                n += 1
        return n

    def archive_session(self, sid: str, role: str, archived: bool = True) -> dict:
        if not self.sessions.get(sid):
            raise KeyError(sid)
        done = self.sessions.transition(sid, ("stopped",), archived=archived)
        if not done:
            raise JobError("종료된 세션만 보관할 수 있습니다.")
        return done

    def state(self) -> dict:
        jobs = self.jobs.all()
        counts = {st: 0 for st in ("queued", "awaiting_confirm", "running")}
        for j in jobs:
            if j["state"] in counts:
                counts[j["state"]] += 1
        return {
            "version": __version__,
            "sessions": [self.public_session(s) for s in self.active_sessions()],
            "jobs": counts,
            "running": [{"id": j["id"], "kind": j["kind"]} for j in jobs if j["state"] == "running"],
            "awaiting_confirm": [{"id": j["id"], "kind": j["kind"], "reason": j["gate"]["reason"]}
                                 for j in jobs if j["state"] == "awaiting_confirm"],
            "billing": self.monitor.billing(),
        }
