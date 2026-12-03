"""Colab 커널의 세션 사이드카. GPU 런타임만 열고 모델과 GPU 프로세스는 요청 때 준비한다."""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import re
import secrets as _secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(os.environ.get("WM_ROOT", "/content"))
DRIVE_ROOT = Path(os.environ.get("WM_DRIVE_ROOT", "/content/drive"))
COMFY = ROOT / "ComfyUI"
COMFY_PORT = 8188
SIDECAR_PORT = 8189
LLM_PORT = 11434
TS_SOCK = "/tmp/wm-tailscaled.sock"
TS_PROXY = "127.0.0.1:1055"
STARTED = time.time()
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,200}$")
GPU_TIMEOUT = 120
shutdown_event = threading.Event()
_state: dict = {"ip": None, "sidecar": None}
_fetch_lock = threading.RLock()
_fetch_wake = threading.Event()
_desired: dict[str, dict] = {}
_fetch_errors: dict[str, str] = {}
_managed: dict[str, float] = {}
_known_llms: list[str] = []
_active: tuple[str, threading.Event] | None = None
_fetch_thread: threading.Thread | None = None
_gpu_lock = threading.RLock()
_process_lock = threading.RLock()  # 짧은 상태 snapshot; 종료·서버 응답 대기는 이 잠금 밖이다.
_processes: dict[str, subprocess.Popen] = {}
_gpu_proc: dict = {"for": None, "switching": None, "error": None}
_kiln: dict = {}


_last_out = time.monotonic()  # 마지막 stdout 시각 — 조용할 때만 heartbeat 를 찍는다


def log(msg: str) -> None:
    global _last_out
    print(f"[wm {time.strftime('%H:%M:%S')}] {msg}", flush=True)
    _last_out = time.monotonic()


def sh(args: list, check: bool = True, **kw) -> subprocess.CompletedProcess:
    log("$ " + " ".join(str(a) for a in args))
    return subprocess.run([str(a) for a in args], check=check, **kw)


def secret(name: str, required: bool = False) -> str | None:
    value = os.environ.get(name)
    if not value:
        try:
            from google.colab import userdata
            value = userdata.get(name)
        except Exception:
            value = None
    if required and not value:
        raise RuntimeError(f"Colab 보안 비밀 {name} 이(가) 필요합니다 (왼쪽 🔑 패널, 노트북 액세스 허용).")
    return value


def gpu() -> dict | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    name, used, total, util = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
    return {"name": name, "memory_used_mib": int(used), "memory_total_mib": int(total),
            "utilization": int(util) if util.isdigit() else None}


GPU_NAME_HINTS = {
    "G4": ("RTX PRO 6000",),
    "A100": ("A100",),
    "H100": ("H100",),
    "L4": ("L4",),
    "T4": ("T4",),
    "V100": ("V100",),
    "P100": ("P100",),
}


def check_gpu(want: str) -> dict:
    g = gpu()
    if not g:
        raise RuntimeError("GPU 가 없습니다. [런타임 → 런타임 유형 변경]에서 GPU 를 고르세요.")
    hints = GPU_NAME_HINTS.get(want.upper(), (want,))
    if not any(h.lower() in g["name"].lower() for h in hints):
        raise RuntimeError(f"{want} 가 필요한데 {g['name']} 이(가) 할당됐습니다. 런타임을 해제하고 다시 연결하세요.")
    log(f"GPU: {g['name']} ({g['memory_total_mib']} MiB)")
    return g


def _ram() -> dict | None:
    """시스템 RAM (MiB). /proc/meminfo 만으로 읽는다 — 추가 패키지 없음."""
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                info[key] = int(rest.split()[0]) // 1024
        if "MemTotal" not in info:
            return None
        total = info["MemTotal"]
        return {"used_mib": total - info.get("MemAvailable", 0), "total_mib": total}
    except Exception:
        return None


def _driver_version() -> str | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip().splitlines()[0].strip()
    except Exception:
        pass
    return None


def ts(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["tailscale", f"--socket={TS_SOCK}", *args],
                          capture_output=True, text=True, check=check)


def start_tailscale(authkey: str, hostname: str) -> str:
    if not shutil.which("tailscale"):
        log("Tailscale 설치")
        subprocess.run("curl -fsSL https://tailscale.com/install.sh | sh", shell=True,
                       stdout=subprocess.DEVNULL, check=False)
        if not shutil.which("tailscale"):
            raise RuntimeError("Tailscale 설치 실패")
    st = ts("status", "--json", check=False)
    if st.returncode != 0 or json.loads(st.stdout or "{}").get("BackendState") != "Running":
        daemon = subprocess.run(["pgrep", "-x", "tailscaled"], capture_output=True).returncode == 0
        if not daemon:
            Path(TS_SOCK).unlink(missing_ok=True)
            with open(ROOT / "tailscaled.log", "ab") as logf:
                subprocess.Popen(["tailscaled", "--tun=userspace-networking", "--state=mem:",
                                  f"--socket={TS_SOCK}", f"--outbound-http-proxy-listen={TS_PROXY}"],
                                 stdout=logf, stderr=subprocess.STDOUT)
            for _ in range(40):
                if Path(TS_SOCK).exists():
                    break
                time.sleep(0.5)
        r = ts("up", f"--authkey={authkey}", f"--hostname={hostname}", "--accept-dns=false", check=False)
        if r.returncode != 0:
            raise RuntimeError(f"tailscale up 실패: {r.stderr.strip()}")
    else:
        ts("set", f"--hostname={hostname}")
    ip = ts("ip", "-4").stdout.strip().splitlines()[0]
    log(f"tailnet: {hostname} ({ip})")
    _state["ip"] = ip
    return ip


def install_comfyui() -> None:
    if not (COMFY / ".git").exists():
        sh(["git", "clone", "-q", "--filter=blob:none", "https://github.com/comfyanonymous/ComfyUI", COMFY])
    sh([sys.executable, "-m", "pip", "install", "-q", "-r", COMFY / "requirements.txt"])
    node = COMFY / "custom_nodes" / "ComfyUI-VideoHelperSuite"
    if not node.exists():
        sh(["git", "clone", "-q", "--filter=blob:none", "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite", node])
    if (node / "requirements.txt").exists():
        sh([sys.executable, "-m", "pip", "install", "-q", "-r", node / "requirements.txt"])


def _roots() -> dict[str, Path]:
    return {"output": COMFY / "output", "input": COMFY / "input", "loras": COMFY / "models" / "loras",
            "models": COMFY / "models", "kiln": ROOT / "kiln"}


def _safe_path(root: str, name: str) -> Path:
    base = _roots()[root].resolve()
    p = (base / name).resolve()
    if base not in p.parents:
        raise ValueError(name)
    return p


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _key(item: dict) -> str:
    return "llm/" + item["llm"] if "llm" in item else item["dest"]


def llms() -> list[str]:
    # 모델은 삭제하지 않으므로, 서버가 꺼져도 마지막으로 확인한 설치 목록은
    # 그대로 있다. GPU 넘기기가 모델 존재까지 지우거나 재받기를 일으키지 않는다.
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{LLM_PORT}/api/tags", timeout=3) as response:
            installed = [m["name"] for m in json.load(response).get("models", [])]
        with _fetch_lock:
            _known_llms[:] = installed
    except Exception:
        pass
    with _fetch_lock:
        return list(_known_llms)


def _present(item: dict, installed_llms: list[str]) -> bool:
    if "llm" in item:
        return item["llm"] in installed_llms
    return _safe_path("models", item["dest"]).is_file()


def replace_models(models: list[dict]) -> None:
    """한 요청은 전체 받을 목록이다. 같은 항목의 진행 중 전송은 그대로 둔다."""
    global _active, _fetch_thread
    desired = {}
    for m in models:
        if not isinstance(m, dict):
            raise ValueError("models")
        if "llm" in m:
            if not isinstance(m["llm"], str) or not m["llm"].strip() or "dest" in m:
                raise ValueError("llm")
        else:
            if not isinstance(m.get("dest"), str) or not isinstance(m.get("url"), str):
                raise ValueError("dest/url")
            _safe_path("models", m["dest"])
            if Path(m["dest"]).name.endswith((".part", ".aria2")):
                raise ValueError("dest")
            if m.get("sha256") and not re.fullmatch(r"[0-9a-f]{64}", m["sha256"]):
                raise ValueError("sha256")
        desired[_key(m)] = dict(m)
    with _fetch_lock:
        if _active and (_active[0] not in desired or _desired.get(_active[0]) != desired[_active[0]]):
            _active[1].set()
        _desired.clear()
        _desired.update(desired)
        # 새 요청은 실패한 항목도 다시 시도한다.
        _fetch_errors.clear()
        stamp = time.time()
        for key in desired:
            if key in _managed:
                _managed[key] = stamp
        if _fetch_thread is None or not _fetch_thread.is_alive():
            _fetch_thread = threading.Thread(target=_fetch_loop, name="wm-fetch", daemon=True)
            _fetch_thread.start()
        _fetch_wake.set()


class _FetchCancelled(Exception):
    pass


def _check_fetch(cancel: threading.Event) -> None:
    if cancel.is_set() or shutdown_event.is_set():
        raise _FetchCancelled()


def _space(size: int | None, cancel: threading.Event) -> None:
    if size is None:
        return
    # 목록 교체와 같은 잠금 아래 현재 요청을 보존하고, 런타임이 받은 파일만 지운다.
    with _fetch_lock:
        _check_fetch(cancel)
        free = shutil.disk_usage(ROOT).free
        for key in sorted(_managed, key=_managed.get):
            if free >= size:
                break
            if key in _desired:
                continue
            path = _safe_path("models", key)
            if path.is_file():
                path.unlink()
                log(f"자리 확보: {key}")
            _managed.pop(key, None)
            free = shutil.disk_usage(ROOT).free
        if free < size:
            raise RuntimeError(f"디스크 부족: 필요 {size / 1e9:.2f} GB, 남은 {free / 1e9:.2f} GB")


def _drive_source(item: dict) -> Path | None:
    if not item.get("drive"):
        return None
    try:
        from google.colab import drive
        drive.mount("/content/drive")
        path = Path("/content/drive/MyDrive") / item["drive"]
        return path if path.is_file() else None
    except Exception as error:
        log(f"Drive 복사 건너뜀: {error}")
        return None


def _url_size(item: dict, token: str | None) -> int | None:
    headers = {"Authorization": f"Bearer {token}"} if item.get("auth") == "hf" and token else {}
    try:
        req = urllib.request.Request(item["url"], headers=headers, method="HEAD")
        with urllib.request.urlopen(req, timeout=15) as response:
            length = response.headers.get("Content-Length")
            return int(length) if length is not None else None
    except Exception:
        return None


def _wait_fetch(proc: subprocess.Popen, cancel: threading.Event) -> None:
    try:
        while proc.poll() is None:
            _check_fetch(cancel)
            cancel.wait(0.2)
        _check_fetch(cancel)
        if proc.returncode:
            raise RuntimeError(f"받기 프로세스 종료 코드 {proc.returncode}")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def _fetch_file(item: dict, cancel: threading.Event) -> None:
    dest = _safe_path("models", item["dest"])
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = _drive_source(item)
    copied = False
    if src:
        _check_fetch(cancel)
        # Drive 복사는 새로 쓰므로 이전 부분 파일의 자리를 먼저 돌려준다.
        part.unlink(missing_ok=True)
        _space(src.stat().st_size, cancel)
        try:
            with src.open("rb") as reader, part.open("wb") as writer:
                while block := reader.read(1 << 20):
                    _check_fetch(cancel)
                    writer.write(block)
            copied = not item.get("sha256") or _sha256(part) == item["sha256"]
            if not copied:
                part.unlink(missing_ok=True)
                log(f"Drive SHA-256 불일치: {item['dest']} — URL로 받습니다")
        except _FetchCancelled:
            raise
        except OSError as error:
            part.unlink(missing_ok=True)
            log(f"Drive 복사 실패: {error} — URL로 받습니다")
    if not copied:
        _check_fetch(cancel)
        token = secret("HF_TOKEN")
        if item.get("auth") == "hf" and not token:
            raise RuntimeError(f"{item['dest']} 는 HF_TOKEN 보안 비밀이 필요합니다.")
        size = _url_size(item, token)
        # 이미 받은 .part 바이트는 다시 자리를 차지하지 않는다.
        _space(max(0, size - (part.stat().st_size if part.exists() else 0)) if size is not None else None, cancel)
        if not shutil.which("aria2c"):
            sh(["apt-get", "-qq", "update"])
            sh(["apt-get", "-qq", "install", "-y", "aria2"])
        args = ["aria2c", "-c", "-x", "16", "-s", "16", "--file-allocation=none",
                "--auto-file-renaming=false", "--allow-overwrite=true", "--console-log-level=warn",
                "--summary-interval=60", "--download-result=hide", "--dir", str(dest.parent),
                "--out", part.name]
        if item.get("auth") == "hf":
            args += ["--header", f"Authorization: Bearer {token}"]
        args += [item["url"]]
        _check_fetch(cancel)
        _wait_fetch(subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT), cancel)
        if item.get("sha256") and _sha256(part) != item["sha256"]:
            part.unlink(missing_ok=True)
            part.with_name(part.name + ".aria2").unlink(missing_ok=True)
            raise RuntimeError(f"SHA-256 불일치: {item['dest']}")
    # 취소된 목록의 늦은 전송이 최종 이름을 게시하지 못한다.
    with _fetch_lock:
        _check_fetch(cancel)
        if _desired.get(item["dest"]) != item:
            raise _FetchCancelled()
        os.replace(part, dest)
        _managed[item["dest"]] = time.time()


def _fetch_loop() -> None:
    global _active
    while not shutdown_event.is_set():
        _fetch_wake.wait()
        _fetch_wake.clear()
        while not shutdown_event.is_set():
            installed = llms()
            with _fetch_lock:
                todo = [(key, item) for key, item in _desired.items()
                        if key not in _fetch_errors and not _present(item, installed)]
                if not todo:
                    break
                key, item = todo[0]
                cancel = threading.Event()
                _active = (key, cancel)
            try:
                _check_fetch(cancel)
                if "llm" in item:
                    _wait_fetch(subprocess.Popen(["ollama", "pull", item["llm"]],
                                                env={**os.environ, "OLLAMA_HOST": f"127.0.0.1:{LLM_PORT}"},
                                                stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT), cancel)
                else:
                    _fetch_file(item, cancel)
            except _FetchCancelled:
                pass
            except Exception as error:
                with _fetch_lock:
                    if not cancel.is_set() and _desired.get(key) == item:
                        _fetch_errors[key] = f"{type(error).__name__}: {error}"
                        log(f"받기 실패 ({key}): {error}")
            finally:
                with _fetch_lock:
                    _active = None


def _alive(url: str, timeout: float = 3) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout):
            return True
    except Exception:
        return False


def comfy_alive(timeout: float = 3) -> bool:
    return _alive(f"http://127.0.0.1:{COMFY_PORT}/system_stats", timeout)


def _llm_alive(timeout: float = 3) -> bool:
    return _alive(f"http://127.0.0.1:{LLM_PORT}/api/version", timeout)


# ---------- 진단 heartbeat ----------
# 2026-11-22 생성 중 런타임이 사라졌을 때 서버 쪽에 남은 기록이 없어 원인을
# 가릴 수 없었다. 30초마다 한 줄씩 남긴다: RAM/VRAM 이 천장으로 치솟았는지,
# ComfyUI 만 죽고 런타임은 살았는지, 통째로 사라졌는지를 가르는 재료다.
# 파일은 런타임과 함께 사라지지만, 마지막 한 줄은 status() 로 서버가 계속
# 긁어 가고 서버는 그것을 디스크 이벤트 로그에 남긴다.
HEARTBEAT_PATH = ROOT / "wm-heartbeat.log"
HEARTBEAT_EVERY = 30
# stdout(= 앱의 colab exec 로그, tailnet 과 별개 통로)이 이만큼 조용하면 heartbeat 를 한 줄 찍는다.
# 다른 출력이 있으면 찍지 않는다. 점검이 HEARTBEAT_EVERY 마다라 실제 공백은 최대 60~90초.
STDOUT_IDLE = 60
_heartbeat_last: dict = {}
_heartbeat_started = False


def _proc_alive(kind: str) -> bool | None:
    try:
        with _process_lock:
            proc = _processes.get(kind)
        return None if proc is None else proc.poll() is None
    except Exception:
        return None


def _sidecar_alive() -> bool:
    try:
        import socket as _socket
        with _socket.create_connection(("127.0.0.1", SIDECAR_PORT), timeout=2):
            return True
    except Exception:
        return False


def _heartbeat_line(boot: bool = False) -> dict:
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "uptime_s": int(time.time() - STARTED),
           "gpu": gpu(), "ram": _ram(), "comfy_alive": comfy_alive(),
           "comfy_proc_alive": _proc_alive("comfy"), "sidecar_alive": _sidecar_alive()}
    if boot:
        g = rec.get("gpu") or {}
        rec = {"event": "boot", **rec, "gpu_name": g.get("name"),
               "vram_total_mib": g.get("memory_total_mib"),
               "ram_total_mib": (rec.get("ram") or {}).get("total_mib"),
               "driver_version": _driver_version()}
    return rec


def _heartbeat_text(rec: dict) -> str:
    g, r = rec.get("gpu") or {}, rec.get("ram") or {}
    return (f"heartbeat up={rec.get('uptime_s')}s ram={r.get('used_mib')}/{r.get('total_mib')}MiB "
            f"vram={g.get('memory_used_mib')}/{g.get('memory_total_mib')}MiB "
            f"comfy={rec.get('comfy_alive')} sidecar={rec.get('sidecar_alive')}")


def _heartbeat_append(rec: dict) -> None:
    _heartbeat_last.clear()
    _heartbeat_last.update(rec)
    with HEARTBEAT_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _heartbeat_tick() -> None:
    rec = _heartbeat_line()
    _heartbeat_append(rec)
    if time.monotonic() - _last_out >= STDOUT_IDLE:
        log(_heartbeat_text(rec))


def _heartbeat_loop() -> None:
    while not shutdown_event.is_set():
        try:
            _heartbeat_tick()
        except Exception:
            pass
        shutdown_event.wait(HEARTBEAT_EVERY)


def start_heartbeat() -> None:
    global _heartbeat_started
    try:
        if _heartbeat_started:
            return
        _heartbeat_started = True
        _heartbeat_append(_heartbeat_line(boot=True))
        threading.Thread(target=_heartbeat_loop, name="wm-heartbeat", daemon=True).start()
    except Exception:
        pass


def _terminate(proc: subprocess.Popen) -> None:
    # Ollama의 runner도 같은 프로세스 그룹이므로 함께 종료한다.
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except ProcessLookupError:
        pass


def _stop_process(kind: str, deadline: float) -> None:
    proc = _processes.get(kind)
    if proc is None:
        return
    # Ollama 서버의 종료만으로 runner의 종료를 추정하지 않는다. 새 세션으로
    # 띄운 GPU 프로세스 그룹 전체가 사라져야 다음 GPU 사용자를 시작한다.
    def group_alive():
        if os.name != "posix":
            return False
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return False
        return True

    if proc.poll() is None or group_alive():
        _terminate(proc)
    try:
        proc.wait(timeout=max(0, deadline - time.monotonic()))
        while group_alive():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(kind, GPU_TIMEOUT)
            time.sleep(min(0.2, remaining))
    except subprocess.TimeoutExpired as error:
        raise RuntimeError(f"GPU 넘기기: {kind} 프로세스가 {GPU_TIMEOUT}초 안에 종료되지 않았습니다") from error


def _spawn_server(kind: str, deadline: float) -> subprocess.Popen:
    if kind == "comfy":
        args = [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", str(COMFY_PORT)]
        cwd, env = COMFY, os.environ.copy()
    else:
        if not shutil.which("ollama"):
            sh(["apt-get", "-qq", "install", "-y", "zstd"], check=False,
               timeout=max(0, deadline - time.monotonic()))
            sh(["sh", "-c", "curl -fsSL https://ollama.com/install.sh | sh"],
               timeout=max(0, deadline - time.monotonic()))
        args, cwd = ["ollama", "serve"], ROOT
        env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{LLM_PORT}"}
    with open(ROOT / f"{kind}.log", "ab") as logf:
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=logf, stderr=subprocess.STDOUT,
                                start_new_session=True)
    with _process_lock:
        _processes[kind] = proc
    return proc


def handoff(target: str) -> dict:
    if target not in {"comfy", "llm", "kiln"}:
        raise ValueError("for")
    with _gpu_lock:
        with _process_lock:
            _gpu_proc.update(switching=target, error=None)
        deadline = time.monotonic() + GPU_TIMEOUT
        try:
            for kind in ("comfy", "llm", "kiln"):
                if (kind != target or target == "kiln"
                        or (kind in _processes and _processes[kind].poll() is not None)):
                    _stop_process(kind, deadline)
            with _process_lock:
                _gpu_proc["for"] = None
            if target != "kiln":
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"GPU 넘기기: {target} 가 {GPU_TIMEOUT}초 안에 응답하지 않았습니다")
                proc = _processes.get(target)
                if proc is None or proc.poll() is not None:
                    proc = _spawn_server(target, deadline)
                with _process_lock:
                    _gpu_proc["for"] = target
                alive = comfy_alive if target == "comfy" else _llm_alive
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError(f"GPU 넘기기: {target} 가 {GPU_TIMEOUT}초 안에 응답하지 않았습니다")
                    if proc.poll() is not None:
                        raise RuntimeError(f"{target} 프로세스 종료 코드 {proc.returncode}")
                    if alive(timeout=min(3, remaining)):
                        break
                    time.sleep(min(0.2, remaining))
            with _process_lock:
                _gpu_proc["for"] = target
                return dict(_gpu_proc, switching=None)
        except Exception as error:
            with _process_lock:
                _gpu_proc["error"] = str(error)
            raise
        finally:
            with _process_lock:
                _gpu_proc["switching"] = None


def _job_path(job_id: str, name: str = "job.json") -> Path:
    if not isinstance(job_id, str) or not SAFE_NAME.fullmatch(job_id) or job_id in {".", ".."}:
        raise ValueError("job_id")
    if not SAFE_NAME.fullmatch(name) or name in {".", ".."}:
        raise ValueError("name")
    return _safe_path("kiln", f"{job_id}/{name}")


def kiln_start(job_id: str, script: str = "kiln_train.py") -> dict:
    """작업 폴더의 스크립트 하나를 기본 Python으로 돌린다 (학습 kiln_train.py, 시각 visual_*.py)."""
    job = _job_path(job_id)
    with _gpu_lock:
        if any(proc.poll() is None for proc in _processes.values()):
            raise FileExistsError("GPU 프로세스가 아직 실행 중입니다")
        if _gpu_proc["for"] != "kiln":
            raise RuntimeError("학습 전에 GPU 넘기기가 필요합니다")
        if not job.is_file() or not _job_path(job_id, script).is_file():
            raise ValueError("학습 자료가 없습니다")
        for marker in ("done.json", "error.json", "status.json"):
            _job_path(job_id, marker).unlink(missing_ok=True)
        with open(_job_path(job_id, "train.log"), "ab") as logf:
            proc = subprocess.Popen([sys.executable, str(_job_path(job_id, script)), str(job)],
                                    cwd=job.parent, stdout=logf, stderr=subprocess.STDOUT,
                                    start_new_session=True)
        with _process_lock:
            _processes["kiln"] = proc
            _kiln.clear()
            _kiln.update(job_id=job_id)
        return {"accepted": True, "job_id": job_id}


def kiln_stop(job_id: str) -> dict:
    _job_path(job_id)
    with _gpu_lock:
        if _kiln.get("job_id") == job_id:
            _stop_process("kiln", time.monotonic() + GPU_TIMEOUT)
    return {"accepted": True}


def _kiln_status() -> dict:
    with _process_lock:
        if not _kiln:
            return {}
        proc = _processes["kiln"]
        code = proc.poll()
        result = None
        if code is not None:
            for key in ("done", "error"):
                path = _job_path(_kiln["job_id"], key + ".json")
                if path.is_file():
                    try:
                        result = {key: json.loads(path.read_text(encoding="utf-8"))}
                    except (OSError, ValueError) as error:
                        result = {"error": {"error": f"결과 읽기 실패: {error}"}}
                    break
        return {**_kiln, "running": code is None, "exit_code": code, "result": result}


def status() -> dict:
    usage = shutil.disk_usage(ROOT)
    installed = llms()
    with _fetch_lock:
        files = sorted(str(p.relative_to(COMFY / "models")).replace("\\", "/")
                       for p in (COMFY / "models").rglob("*")
                       if p.is_file() and not p.name.endswith((".part", ".aria2")))
        fetching = [key for key, item in _desired.items()
                    if key not in _fetch_errors and not _present(item, installed)]
        errors = dict(_fetch_errors)
    with _process_lock:
        process, kiln = dict(_gpu_proc), _kiln_status()
    return {"uptime_s": int(time.time() - STARTED), "gpu": gpu(), "comfy_alive": comfy_alive(),
            "ram": _ram(), "heartbeat": dict(_heartbeat_last) or None,
            "tailnet_ip": _state["ip"], "models": files, "fetching": fetching, "fetch_errors": errors,
            "llms": installed, "gpu_proc": process, "kiln": kiln,
            "drive_mounted": (DRIVE_ROOT / "MyDrive").is_dir(),
            "disk_free_gb": round(usage.free / 1e9, 1), "shutdown_requested": shutdown_event.is_set()}


class SidecarHandler(http.server.BaseHTTPRequestHandler):
    token = ""

    def log_message(self, *args):
        pass

    def _send(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> bool:
        got = self.headers.get("Authorization", "").encode("utf-8", "surrogateescape")
        if _secrets.compare_digest(got, f"Bearer {self.token}".encode()):
            return True
        self._send(401, {"error": "unauthorized"})
        return False

    def _file(self) -> tuple[str, str] | None:
        path = unquote(urlparse(self.path).path)
        for root in ("loras", "kiln"):
            prefix = f"/files/{root}/"
            if path.startswith(prefix):
                name = path[len(prefix):]
                parts = name.split("/")
                if root == "kiln" and len(parts) == 2:
                    _job_path(*parts)
                elif root == "loras" and len(parts) == 1 and SAFE_NAME.fullmatch(name) and name not in {".", ".."}:
                    _safe_path(root, name)
                else:
                    raise ValueError("path")
                return root, name
        return None

    def do_GET(self):
        if not self._auth():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/status":
            return self._send(200, status())
        if u.path == "/files/sha256":
            root, name = q.get("root", ""), q.get("name", "")
            if root not in _roots() or not name:
                return self._send(400, {"error": "root/name"})
            try:
                p = _safe_path(root, name)
            except ValueError:
                return self._send(400, {"error": "path"})
            if not p.is_file():
                return self._send(404, {"error": "not found"})
            return self._send(200, {"sha256": _sha256(p), "bytes": p.stat().st_size})
        try:
            file = self._file()
        except ValueError:
            return self._send(400, {"error": "path"})
        if file and file[0] == "kiln":
            path = _safe_path(*file)
            if not path.is_file():
                return self._send(404, {"error": "not found"})
            with path.open("rb") as reader:
                total = os.fstat(reader.fileno()).st_size
                start, end = 0, total - 1
                requested = self.headers.get("Range")
                if requested is not None:
                    match = re.fullmatch(r"bytes=([0-9]+)-([0-9]*)", requested)
                    try:
                        if not match or len(self.headers.get_all("Range")) != 1:
                            raise ValueError("range")
                        start = int(match[1])
                        end = int(match[2]) if match[2] else total - 1
                        if not 0 <= start <= end < total:
                            raise ValueError("bounds")
                    except ValueError:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{total}")
                        self.send_header("Content-Length", "0")
                        self.send_header("Accept-Ranges", "bytes")
                        self.end_headers()
                        return
                self.send_response(206 if requested is not None else 200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                if requested is not None:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.end_headers()
                reader.seek(start)
                remaining = end - start + 1
                while remaining:
                    block = reader.read(min(remaining, 1 << 20))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
            return
        self._send(404, {"error": "not found"})

    def do_PUT(self):
        if not self._auth():
            return
        try:
            file = self._file()
        except ValueError:
            return self._send(400, {"error": "path"})
        if file is None:
            return self._send(404, {"error": "not found"})
        expect = self.headers.get("X-Sha256", "")
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or not re.fullmatch(r"[0-9a-f]{64}", expect):
            return self._send(400, {"error": "Content-Length / X-Sha256"})
        dest = _safe_path(*file)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # 요청마다 다른 임시 이름: 동시 업로드가 서로의 검증된 바이트를 바꾸지 못한다.
        tmp = dest.with_name(dest.name + "." + _secrets.token_hex(8) + ".part")
        h, left = hashlib.sha256(), length
        try:
            with tmp.open("wb") as writer:
                while left > 0:
                    block = self.rfile.read(min(left, 1 << 20))
                    if not block:
                        break
                    h.update(block)
                    writer.write(block)
                    left -= len(block)
            if left or h.hexdigest() != expect:
                return self._send(422, {"error": "sha256 mismatch or short body", "sha256": h.hexdigest()})
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        self._send(200, {"sha256": expect, "bytes": length})

    def do_POST(self):
        if not self._auth():
            return
        route = urlparse(self.path).path
        if route == "/shutdown":
            self._send(202, {"accepted": True})
            shutdown_event.set()
            _fetch_wake.set()
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if length <= 0:
                raise ValueError("body")
            body = json.loads(self.rfile.read(length))
            if route == "/models/fetch":
                models = body["models"]
                if not isinstance(models, list):
                    raise ValueError("models")
                replace_models(models)
                return self._send(202, {"accepted": True, "count": len(models)})
            if route == "/gpu":
                return self._send(200, handoff(body["for"]))
            if route == "/kiln/start":
                return self._send(202, kiln_start(body["job_id"], body.get("script", "kiln_train.py")))
            if route == "/kiln/stop":
                return self._send(200, kiln_stop(body["job_id"]))
        except (ValueError, KeyError, TypeError) as error:
            return self._send(400, {"error": str(error)})
        except FileExistsError as error:
            return self._send(409, {"error": str(error)})
        except Exception as error:
            return self._send(500, {"error": str(error)})
        self._send(404, {"error": "not found"})


def start_sidecar(token: str) -> None:
    SidecarHandler.token = token
    if _state["sidecar"]:
        return
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", SIDECAR_PORT), SidecarHandler)
    threading.Thread(target=srv.serve_forever, name="wm-sidecar", daemon=True).start()
    _state["sidecar"] = srv


def sidecar_token() -> str:
    path = ROOT / ".wm_sidecar_token"
    tok = secret("WM_SIDECAR_TOKEN") or (path.read_text().strip() if path.exists() else "")
    tok = tok or _secrets.token_urlsafe(24)
    path.touch(mode=0o600)
    path.write_text(tok)
    return tok


def register(app_url: str, runtime_token: str, info: dict) -> dict:
    req = urllib.request.Request(
        app_url.rstrip("/") + "/sessions", data=json.dumps(info).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {runtime_token}"})
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": f"http://{TS_PROXY}", "https": f"http://{TS_PROXY}"}))
    with opener.open(req, timeout=15) as resp:
        return json.loads(resp.read())


def up(gpu: str = "A100", name: str = "wm-colab") -> dict:
    log(f"런타임: {name}")
    actual = check_gpu(gpu)
    if os.environ.get("WM_MOUNT_DRIVE") == "1" and not (DRIVE_ROOT / "MyDrive").is_dir():
        from google.colab import drive
        log(f"노트북 커널에서 Google Drive 마운트: {DRIVE_ROOT}")
        drive.mount(str(DRIVE_ROOT))
    ip = start_tailscale(secret("TS_AUTHKEY", required=True), name)
    install_comfyui()
    token = sidecar_token()
    start_sidecar(token)
    start_heartbeat()
    info = {"name": name, "comfy_url": f"http://{ip}:{COMFY_PORT}",
            "sidecar_url": f"http://{ip}:{SIDECAR_PORT}", "sidecar_token": token, "gpu": actual["name"]}
    app_url, rt = secret("WM_APP_URL"), secret("WM_APP_RUNTIME_TOKEN")
    if app_url and rt:
        try:
            session = register(app_url, rt, info)
            log(f"앱에 세션 등록됨: {session['id']}")
            return info
        except Exception as error:
            log(f"자동 등록 실패 ({error}) — 아래 값을 앱의 세션 등록에 붙여 넣으세요")
    print(json.dumps(info, ensure_ascii=False, indent=2))
    log("위 JSON에는 사이드카 토큰이 있습니다. 노트북을 저장하기 전에 출력을 지우세요.")
    return info


def serve_forever(status_every: int = 600) -> None:
    log("대기 중 — 앱에서 세션을 종료하면 이 런타임을 해제합니다. 이 셀을 멈추면 Colab에서 직접 해제하세요.")
    while not shutdown_event.wait(status_every):
        log(f"상태: 경과 {(time.time() - STARTED) / 60:.0f}분, GPU {gpu()}")
    from google.colab import runtime
    runtime.unassign()


def run(gpu: str = "A100", name: str = "wm-colab", mark: str | None = None) -> None:
    try:
        up(gpu, name)
    except BaseException:
        traceback.print_exc()
        log("준비 실패 — 런타임을 해제합니다")
        if mark is not None:
            print(f"[wm-failed {mark}]", flush=True)
        from google.colab import runtime
        runtime.unassign()
        raise
    serve_forever()
