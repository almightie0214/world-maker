"""시작 시 화면을 빌드하고 current 파일 교체 한 번으로 게시한다."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .files import atomic_write


@dataclass(frozen=True)
class WebBuild:
    ok: bool
    built: bool
    error: str | None
    log: Path | None
    dist: Path | None


def _fingerprint(web_dir: Path) -> str:
    paths = [web_dir / name for name in (
        "package.json", "package-lock.json", "vite.config.ts", "tsconfig.json", "index.html",
    )]
    paths.extend(p for p in (web_dir / "src").rglob("*") if p.is_file())
    digest = hashlib.sha256()
    for path in sorted(paths):
        for value in (path.relative_to(web_dir).as_posix().encode(), path.read_bytes()):
            digest.update(len(value).to_bytes(8, "big"))
            digest.update(value)
    return digest.hexdigest()


def ensure_web_build(web_dir: Path, run=subprocess.run) -> WebBuild:
    web_dir = Path(web_dir)
    builds = web_dir / "builds"
    current = builds / "current"
    log = web_dir / "build.log"
    messages: list[str] = []
    dist = None
    next_dir = None
    stage = "준비"

    def remove(path: Path) -> None:
        try:
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        except OSError as exc:
            messages.append(f"정리 실패: {path}: {exc}\n")

    def write_log() -> None:
        log.write_text("".join(messages), encoding="utf-8")

    def command(argv: list[str]) -> None:
        messages.append(f"{stage}: {' '.join(argv)}\n")
        result = run(argv, cwd=web_dir, capture_output=True, text=True,
                     encoding="utf-8", errors="replace")
        messages.extend((result.stdout or "", result.stderr or ""))
        if result.returncode:
            raise RuntimeError(f"exit {result.returncode}")

    try:
        builds.mkdir(parents=True, exist_ok=True)
        try:
            previous = current.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            previous = None
        # current만 읽는다. 완성된 다른 폴더를 찾아서 대신 게시하지 않는다.
        if previous and re.fullmatch(r"[0-9a-f]{64}", previous):
            candidate = builds / previous
            if (candidate / "index.html").is_file():
                dist = candidate
        else:
            previous = None

        stage = "정리"
        for path in builds.iterdir():
            if path.name not in ("current", previous):
                remove(path)

        stage = "지문"
        fingerprint = _fingerprint(web_dir)
        if previous == fingerprint and dist is not None:
            messages.append("소스가 같아 빌드를 건너뜁니다.\n")
            write_log()
            return WebBuild(True, False, None, log, dist)

        stage = "npm 찾기"
        npm = shutil.which("npm")
        if npm is None:
            raise RuntimeError("npm 없음")

        stage = "npm ci"
        lock_sha = hashlib.sha256((web_dir / "package-lock.json").read_bytes()).hexdigest()
        marker = web_dir / "node_modules" / ".wm-lock-sha256"
        try:
            installed_sha = marker.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            installed_sha = None
        if installed_sha != lock_sha:
            command([npm, "ci"])
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(lock_sha + "\n", encoding="utf-8")

        stage = "build"
        next_dir = builds / f".next-{fingerprint}"
        command([npm, "run", "build", "--", "--outDir",
                 f"builds/{next_dir.name}", "--emptyOutDir"])
        if not (next_dir / "index.html").is_file():
            raise RuntimeError("빌드 결과에 index.html이 없습니다")

        stage = "게시 이름 바꾸기"
        target = builds / fingerprint
        if target.exists():
            # current인 폴더는 절대 지우거나 덮어쓰지 않는다.
            if fingerprint == previous:
                raise RuntimeError("current 빌드 폴더를 덮어쓸 수 없습니다")
            remove(target)
        next_dir.rename(target)

        stage = "current 교체"
        messages.append("빌드 성공, current 교체\n")
        # 기록 쓰기도 성공한 뒤에만 내보낼 화면을 바꾼다.
        write_log()
        atomic_write(current, (fingerprint + "\n").encode())
    except (Exception, KeyboardInterrupt) as exc:
        error = f"{stage} 실패: {exc or type(exc).__name__}"
        messages.append(error + "\n")
        if next_dir is not None:
            remove(next_dir)
        try:
            write_log()
        except OSError as log_exc:
            error += f"; 기록 쓰기 실패: {log_exc}"
        return WebBuild(False, False, error, log, dist)

    # 교체가 성공한 뒤 정리 실패는 게시 실패가 아니다. 다음 시작에서도 정리한다.
    if dist is not None:
        remove(dist)
    try:
        write_log()
    except OSError:
        pass
    return WebBuild(True, True, None, log, target)
