"""웹 노트북 없이 공식 Colab CLI 로 런타임을 띄운다 — `world-maker colab up|stop` 과 `session.start` 작업.

    colab new --gpu <GPU>  →  runtime.py·비밀값 업로드  →  colab exec (wm.run: 준비 → 대기)

지켜야 하는 것 (google-colab-cli 0.7.5 기준, docs/colab.md "CLI 로 띄우기"):
  - 런타임은 커널이 실행 중이어야 유지된다. 그래서 대기(serve_forever)를 분리 프로세스가 아니라
    커널 안에서 돈다 — 노트북의 대기 셀과 같다.
  - `colab exec` 의 생존·종료는 커널 코드의 실행 여부를 뜻하지 않는다. 앱은 표식 파일로 전달을 확인하고,
    닿기 전에는 같은 런타임에 다시 보낸다. 닿은 뒤에는 등록·런타임의 실패 줄·기한으로 판단한다.
  - 비밀값은 `--env` 로 넘기지 않는다: 프로세스 인자에 보이고 CLI 의 로컬 실행 기록에 남는다.
    파일로 올리고 런타임이 읽은 뒤 지운다.
  - `--gpu` 에 모르는 값을 주면 CLI 가 조용히 A100 을 잡는다 → 먼저 걸러 낸다.
"""

from __future__ import annotations

import json
import os
import secrets
import re
import time

import httpx
import subprocess
import tempfile
from pathlib import Path
from collections.abc import Collection
from typing import Callable

from .config import REPO_ROOT, Config

COLAB = REPO_ROOT / "colab"
GPUS = {"T4", "L4", "G4", "H100", "A100"}  # colab new --gpu 가 받는 값
EXEC_TIMEOUT = 48 * 3600  # 0.7.5 의 --timeout 은 실행 전체의 한도 (기본 30초). Colab 최대 수명(24h)보다 길게.
# PYTHONUTF8: Windows 에서 CLI 가 스크립트를 cp949 로 읽거나 한글 로그 출력에서 죽지 않게.
ENV = {"PYTHONUTF8": "1", "REQUEST_TIMEOUT": "30"}

# (argv) -> returncode. 테스트에서 바꿔 끼운다.
Runner = Callable[[list[str]], int]


def _run(argv: list[str]) -> int:
    """출력을 터미널로 그대로 흘린다 (`world-maker colab up`)."""
    return subprocess.run(argv, env={**os.environ, **ENV}, stdin=subprocess.DEVNULL).returncode


def run_captured(argv: list[str], timeout: float = 600) -> tuple[int, str]:
    """(returncode, 출력 전체). 로그에 남길 때만 호출자가 자른다.
    CLI 를 못 띄웠거나 멈춘 것도 실패 코드로 돌려준다 — 호출자는 0 이 아닌 코드 하나만 보면 된다."""
    try:
        p = subprocess.run(argv, env={**os.environ, **ENV}, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return -1, f"{timeout:g}초 안에 끝나지 않아 중단했습니다"
    except OSError as e:
        return -1, f"실행하지 못했습니다: {e}"
    return p.returncode, p.stdout + p.stderr


# exec 에만 얹는 CLI 패치 (colab/cli_patch/sitecustomize.py). 다른 명령은 짧게 끝나 필요 없다.
CLI_PATCH = COLAB / "cli_patch"


def spawn(argv: list[str], log_path: Path):
    """`colab exec` 를 띄워 두고 출력은 파일로. 돌려준 것의 .poll() 이 None 이면 아직 붙어 있다."""
    path = os.pathsep.join(p for p in (str(CLI_PATCH), os.environ.get("PYTHONPATH")) if p)
    with open(log_path, "ab") as log:
        return subprocess.Popen(argv, env={**os.environ, **ENV, "PYTHONPATH": path},
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)


# 런타임이 안 보일 때 받아 올 파일 (colab/runtime.py 가 /content 에 쓰는 것)
LOST_LOGS = ("wm-heartbeat.log", "comfy.log", "tailscaled.log")


def capture_logs(cfg: Config, name: str, run: Callable, dest: Path) -> dict[str, str]:
    """tailnet 과 별개 통로(Colab 의 Jupyter contents API)로 런타임 로그를 dest 에 받는다.
    커널이 대기 셀로 묶여 있어도 된다. 파일별 "ok" 또는 실패 문구 — 하나라도 받으면 VM 은 살아 있다."""
    dest.mkdir(parents=True, exist_ok=True)
    got = {}
    for f in LOST_LOGS:
        code, out = run(colab_argv(cfg, "download", "-s", name, f"/content/{f}", str(dest / f)), timeout=120)
        got[f] = "ok" if code == 0 else (out.strip()[-300:] or f"exit {code}")
    return got


def session_name(job_id: str) -> str:
    return "wm-" + re.sub(r"[^a-z0-9-]", "-", job_id.lower())


def colab_argv(cfg: Config, *args: str) -> list[str]:
    # 세션 상태를 앱 데이터 디렉터리에 둔다 — 다른 colab CLI 사용과 섞이지 않게.
    exe = os.environ.get("WORLD_MAKER_COLAB_CLI", "colab")
    # 런타임마다 상태 파일 하나: GPU 경주로 colab new 여럿이 동시에 돌 때 한 파일을 덮어써
    # 런타임 기록을 잃으면(→ stop -s 가 못 찾음) 과금 런타임이 남는다.
    name = args[args.index("-s") + 1] if "-s" in args else None
    state = cfg.home / "colab-cli" / (f"{name}.state.json" if name else "sessions.json")
    # 폴더가 없으면 CLI(0.7.5)가 런타임을 만든 뒤 상태 저장에서 죽어, 이름 없는 과금 런타임이 남는다.
    state.parent.mkdir(parents=True, exist_ok=True)
    return [exe, "--config", str(state), *args]


def local_secret(cfg: Config, name: str) -> str:
    """환경 변수 → <데이터 디렉터리>/<이름 소문자>.secret (역할 토큰 파일과 같은 자리). 매번 넣지 않게."""
    f = cfg.home / f"{name.lower()}.secret"
    return os.environ.get(name) or (f.read_text(encoding="utf-8-sig").strip() if f.exists() else "")  # -sig: 메모장·PowerShell 의 BOM


def delivery_mark() -> str:
    return secrets.token_hex(16)


def failure_line(mark: str) -> str:
    return f"[wm-failed {mark}]"


def delivered(cfg: Config, name: str, marks: Collection[str], run: Callable,
              timeout: float) -> bool:
    code, output = run(colab_argv(cfg, "ls", "-s", name,
                                "/content/wm_delivered"), timeout=timeout)
    return code == 0 and bool(set(output.splitlines()) & set(marks))


def exec_script(gpu: str, name: str, mark: str) -> str:
    """커널에서 돌 코드. ASCII 만 쓴다 (CLI 가 로컬 기본 인코딩으로 읽는다). 비밀값은 넣지 않는다."""
    return (
        "import os\n"
        "from pathlib import Path\n"
        "root = Path(os.environ.get('WM_ROOT', '/content'))\n"
        "(root / 'wm_delivered').mkdir(parents=True, exist_ok=True)\n"
        f"(root / 'wm_delivered' / {json.dumps(mark)}).touch()\n"
        "import json, sys\n"
        "sys.path.insert(0, str(root))\n"
        "if (root / 'wm_env.json').exists():\n"
        "    os.environ.update(json.loads((root / 'wm_env.json').read_text()))\n"
        "    (root / 'wm_env.json').unlink()\n"
        "import wm_runtime as wm\n"
        f"wm.run(gpu={json.dumps(gpu)}, name={json.dumps(name)}, mark={json.dumps(mark)})\n"
    )


def load_models() -> dict:
    """유일한 묶음 목록."""
    path = COLAB / "models.json"
    return json.loads(path.read_text(encoding="utf-8"))


def bundle_models(bundles: list[str]) -> list[dict]:
    catalog = load_models()
    items = {}
    for name in bundles:
        if name not in catalog:
            raise ValueError(f"모르는 묶음: {name!r}")
        bundle = catalog[name]
        for item in bundle.get("files", []):
            items[item["dest"]] = item
        if bundle.get("llm"):
            items["llm/" + bundle["llm"]] = {"llm": bundle["llm"]}
    return list(items.values())


# GPU 경주 우선순위(사용자 결정 2026-11-26): 대형 GPU 요청은 셋을 동시에 요청하고 잡힌 것 중 앞의 것을 남긴다.
RACE = ("H100", "G4", "A100")


def check(cfg: Config, gpu: str) -> str:
    if gpu not in GPUS:
        raise ValueError(f"GPU는 {', '.join(sorted(GPUS))} 중 하나여야 합니다: {gpu!r}")
    if not local_secret(cfg, "TS_AUTHKEY"):
        raise ValueError(f"Tailscale 인증 키가 필요합니다: {cfg.home / 'ts_authkey.secret'} 파일에 한 번 저장하거나 "
                         "환경 변수 TS_AUTHKEY 로 주세요 (docs/colab.md).")
    return gpu


# 런타임의 주인: create 를 부른 쪽이다. create 를 부르기 시작한 뒤로 런타임을 넘겨주기(세션 등록, 또는 터미널의
# exec 시작) 전에 어떤 이유로든 끝나면 그쪽이 release 를 부른다 — 해제는 호출자마다 한 군데, 여기 함수들은 해제하지 않는다.

def create(cfg: Config, gpu: str, name: str, run: Runner) -> None:
    """런타임 생성. 실패는 RuntimeError — 만든 뒤에 실패했을 수도 있으므로 이때도 호출자가 release 한다."""
    check(cfg, gpu)
    if run(colab_argv(cfg, "new", "-s", name, "--gpu", gpu)) != 0:
        raise RuntimeError(f"런타임을 만들지 못했습니다 ({gpu}). 400 이면 이 계정에 그 GPU 할당량이 "
                           "없는 것입니다.")


def upload(cfg: Config, name: str, app_url: str, run: Runner) -> None:
    """만든 런타임에 runtime.py·비밀값을 올린다. 실패는 RuntimeError."""
    env = {"TS_AUTHKEY": local_secret(cfg, "TS_AUTHKEY"), "WM_APP_URL": app_url,
           "WM_APP_RUNTIME_TOKEN": cfg.token("runtime")}
    if local_secret(cfg, "HF_TOKEN"):
        env["HF_TOKEN"] = local_secret(cfg, "HF_TOKEN")
    fd, env_path = tempfile.mkstemp(dir=cfg.home, suffix=".env.json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(env, f)
        for local, remote in ((str(COLAB / "runtime.py"), "/content/wm_runtime.py"),
                              (env_path, "/content/wm_env.json")):
            if run(colab_argv(cfg, "upload", "-s", name, local, remote)) != 0:
                raise RuntimeError(f"업로드 실패: {remote}")
    finally:
        os.unlink(env_path)  # 올렸든 실패했든 로컬 사본은 바로 지운다


def exec_argv(cfg: Config, gpu: str, name: str, mark: str) -> list[str]:
    """커널 스크립트와 exec 인자. 마지막 인자의 파일은 호출자가 지운다."""
    fd, script_path = tempfile.mkstemp(dir=cfg.home, suffix=".py")
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(exec_script(gpu, name, mark))
        return colab_argv(cfg, "exec", "-s", name, "--timeout", str(EXEC_TIMEOUT), "-f", script_path)
    except BaseException:
        os.unlink(script_path)
        raise


def release(cfg: Config, name: str, run: Runner) -> str:
    """런타임 해제를 시도하고, 일어난 일을 그대로 적은 한 줄을 돌려준다 (해제됐다고 단정하지 않는다)."""
    code = run(colab_argv(cfg, "stop", "-s", name))
    if code != 0:
        return f"colab stop 실패 (exit {code}) — 런타임이 과금 중일 수 있습니다. colab usage 로 확인하고 Colab 에서 직접 해제하세요."
    return "colab stop 을 실행했습니다 — colab usage 의 활성 런타임 수로 해제를 확인하세요."


def up(cfg: Config, gpu: str, app_url: str) -> int:
    """서버에 사용자 명령을 접수한다. 여기서는 Colab 런타임을 만들지 않는다."""
    if gpu not in GPUS:
        raise ValueError(f"모르는 GPU: {gpu!r}")
    headers = {"Authorization": f"Bearer {cfg.token('user')}"}
    try:
        with httpx.Client(base_url=app_url, headers=headers, timeout=30) as client:
            response = client.post("/jobs", json={"kind": "session.start", "params": {"gpu": gpu}})
            response.raise_for_status()
            job = response.json()
            offset = 0
            while True:
                logs = client.get(f"/jobs/{job['id']}/logs", params={"offset": offset})
                logs.raise_for_status()
                print(logs.text, end="", flush=True)
                offset = int(logs.headers.get("X-Log-Offset", offset))
                response = client.get(f"/jobs/{job['id']}")
                response.raise_for_status()
                job = response.json()
                if job["state"] in ("succeeded", "failed", "cancelled"):
                    if job.get("error"):
                        print(job["error"], flush=True)
                    return 0 if job["state"] == "succeeded" else 1
                time.sleep(1)
    except (httpx.HTTPError, ValueError) as e:
        raise RuntimeError(f"서버에 세션 시작을 접수하거나 상태를 읽지 못했습니다 ({app_url}): {e}") from e


def stop(cfg: Config, name: str, run: Runner = _run) -> int:
    """비상용 직접 해제. 평소 종료는 앱의 session.stop."""
    return run(colab_argv(cfg, "stop", "-s", name))
