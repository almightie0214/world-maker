"""세션 사이드카를 통한 작업별 학습·내보내기 자료 전송과 결과 검증."""
from __future__ import annotations

import hashlib
import inspect
import json
import re
import tempfile
import time
from pathlib import Path

from ..config import REPO_ROOT
from ..core import Cancelled, JobError, sha256_file
from . import artifacts

FILES = {"results.json", "adapter.tar"}


def work_dir(job_id):
    return f"/content/kiln/{job_id}"


def _artifact_inputs(tmp, job_bytes, hf_token):
    spec = json.loads(job_bytes).get("artifact_upload", {})
    if spec.get("transport", "sidecar") == "sidecar":
        return []
    inputs = [(Path(artifacts.__file__), "kiln_artifacts.py")]
    if spec.get("transport") == "hf" and hf_token:
        token_path = Path(tmp) / "hf.token"
        token_path.write_text(hf_token, encoding="utf-8")
        token_path.chmod(0o600)
        inputs.append((token_path, "hf.token"))
    return inputs


def cached_adapter(sidecar, source_run_id, expected, check=lambda: None):
    """A cache probe is optional; only an exact digest and size authorize reuse."""
    probe = getattr(sidecar, "file_sha256", None)
    if not callable(probe):
        return None
    check()
    try:
        params = inspect.signature(probe).parameters
        options = {"check": check} if "check" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()) else {}
        found = probe("kiln", f"{source_run_id}/adapter.tar", **options)
    except (Cancelled, JobError):
        raise
    except Exception:
        return None
    check()
    if (isinstance(found, dict) and type(found.get("bytes")) is int
            and found.get("bytes") == expected["bytes"] and found.get("sha256") == expected["sha256"]):
        return f"{work_dir(source_run_id)}/adapter.tar"
    return None


def clear_hf_token(sidecar, job_id):
    """Best-effort scrubbing after a failed start/stop, bounded to five seconds."""
    deadline = time.monotonic() + 5

    def check():
        if time.monotonic() >= deadline:
            raise RuntimeError("Token cleanup timed out")

    try:
        with tempfile.TemporaryDirectory(prefix="wm-kiln-token-") as tmp:
            path = Path(tmp) / "hf.token"
            path.write_bytes(b"")
            digest = hashlib.sha256(b"").hexdigest()
            return sidecar.upload_kiln(path, job_id, "hf.token", digest, check=check) == digest
    except Exception:
        return False


def start(sidecar, job_id, job_bytes, check, adapter=None, *, hf_token=None):
    """학습 코드를 기본 Python에서 실행하도록 작업 폴더에 올린다."""
    with tempfile.TemporaryDirectory(prefix="wm-kiln-input-") as tmp:
        job_path = Path(tmp) / "job.json"
        job_path.write_bytes(job_bytes)
        inputs = [(REPO_ROOT / "colab/kiln_train.py", "kiln_train.py"),
                  (REPO_ROOT / "server/world_maker/kiln/scoring.py", "kiln_scoring.py"),
                  (job_path, "job.json")]
        if adapter is not None:
            inputs.append((adapter, "resume.tar"))
        inputs.extend(_artifact_inputs(tmp, job_bytes, hf_token))
        for local, name in inputs:
            check()
            digest = sha256_file(local)
            if sidecar.upload_kiln(local, job_id, name, digest, check=check) != digest:
                raise RuntimeError(f"학습 자료 SHA-256 불일치: {name}")
    check()
    sidecar.kiln_start(job_id)


def start_export(sidecar, job_id, job_bytes, check, adapter=None, *, hf_token=None):
    """GGUF 병합·양자화 내보내기 스크립트와 어댑터를 작업 폴더에 올리고 실행한다."""
    with tempfile.TemporaryDirectory(prefix="wm-kiln-export-") as tmp:
        job_path = Path(tmp) / "job.json"
        job_path.write_bytes(job_bytes)
        inputs = [(REPO_ROOT / "colab/kiln_export.py", "kiln_export.py"),
                  (job_path, "job.json")]
        if adapter is not None:
            inputs.append((adapter, "adapter.tar"))
        inputs.extend(_artifact_inputs(tmp, job_bytes, hf_token))
        for local, name in inputs:
            check()
            digest = sha256_file(local)
            if sidecar.upload_kiln(local, job_id, name, digest, check=check) != digest:
                raise RuntimeError(f"내보내기 자료 SHA-256 불일치: {name}")
    check()
    sidecar.kiln_start(job_id, script="kiln_export.py")


def state(sidecar, job_id):
    """다른 작업의 결과를 이 작업의 완료로 해석하지 않는다."""
    state = sidecar.status().get("kiln")
    if not isinstance(state, dict) or state.get("job_id") != job_id:
        raise RuntimeError("이 작업의 학습 상태가 없습니다")
    if type(state.get("running")) is not bool:
        raise RuntimeError("학습 상태의 running 형식 오류")
    result = state.get("result")
    if result is not None and (not isinstance(result, dict) or len(result) != 1
                               or not set(result) <= {"done", "error"}
                               or not all(isinstance(value, dict) for value in result.values())):
        raise RuntimeError("학습 결과 형식 오류")
    return state


def validate_done(job_id, done, expected_files, artifact_config=None):
    """완료 목록을 검증하고 회수한 바이트 수·SHA-256을 대조한다."""
    files = done.get("files") if isinstance(done, dict) else None
    if not isinstance(files, dict) or set(files) != set(expected_files):
        names = ", ".join(sorted(expected_files))
        raise RuntimeError(f"done.files에는 {names}가 있어야 합니다")
    for name, info in files.items():
        if (not isinstance(info, dict) or not isinstance(info.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", info["sha256"])
                or type(info.get("bytes")) is not int or info["bytes"] < 0):
            raise RuntimeError(f"done.files의 크기·SHA-256 형식 오류: {name}")
        artifacts.validate_info(info, artifact_config or {"transport": "sidecar"}, job_id, name)
    return files


def collect_files(sidecar, job_id, done, dest_dir, check, expected_files, *, artifact_config=None):
    files = validate_done(job_id, done, expected_files, artifact_config)
    root = Path(dest_dir)
    root.mkdir(parents=True, exist_ok=True)
    paths = {}
    params = inspect.signature(sidecar.download_kiln).parameters
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    for name, info in files.items():
        check()
        path = root / name
        if info.get("transport", "sidecar") != "sidecar":
            artifacts.collect(info, path, artifact_config, check)
            paths[name] = path
            continue
        if name.endswith((".gguf", ".tar")) and ("destination" in params or accepts_kwargs):
            partial = path.with_suffix(path.suffix + ".part")
            try:
                options = {"destination": partial}
                if "size" in params or accepts_kwargs:
                    options["size"] = info["bytes"]
                sidecar.download_kiln(job_id, name, check=check, **options)
                check()
                if partial.stat().st_size != info["bytes"] or sha256_file(partial) != info["sha256"]:
                    raise RuntimeError(f"회수 파일 크기·SHA-256 불일치: {name}")
                partial.replace(path)
            finally:
                partial.unlink(missing_ok=True)
            paths[name] = path
            continue
        raw = sidecar.download_kiln(job_id, name, check=check)
        check()
        if len(raw) != info["bytes"] or hashlib.sha256(raw).hexdigest() != info["sha256"]:
            raise RuntimeError(f"회수 파일 크기·SHA-256 불일치: {name}")
        path.write_bytes(raw)
        paths[name] = path
    return paths


def collect(sidecar, job_id, done, dest_dir, check, *, artifact_config=None):
    """완료 목록을 검증하고 회수한 바이트 수·SHA-256을 대조한다."""
    files = done.get("files") if isinstance(done, dict) else None
    if not isinstance(files, dict) or set(files) != FILES:
        raise RuntimeError("done.files에는 results.json과 adapter.tar가 있어야 합니다")
    return collect_files(sidecar, job_id, done, dest_dir, check, FILES, artifact_config=artifact_config)
