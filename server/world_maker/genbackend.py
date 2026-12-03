"""로컬 생성 명령. 출력 파이프와 주기 확인 없이 종료·취소·기한을 기다린다."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading

from .core import Cancelled, JobError


def which(command: str) -> str | None:
    """PATH 에서 명령을 찾는다. Windows 에서는 못 찾으면 레지스트리의 지금 PATH 로 한 번 더 본다 —
    서버는 띄운 순간의 PATH 를 물려받아서, 그 뒤에 설치한 명령(agy 등)을 모르기 때문이다."""
    found = shutil.which(command)
    if found or os.name != "nt":
        return found
    import winreg
    dirs = []
    for root, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(root, key) as k:
                dirs.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    return shutil.which(command, path=os.pathsep.join(dirs))


class CommandBackend:
    def __init__(self, argv: list[str], model: str | None = None, timeout: float = 1800):
        self.argv = list(argv)
        self.model = model
        self.timeout = timeout

    @staticmethod
    def _kill_tree(proc: subprocess.Popen) -> None:
        if os.name == "nt":
            if proc.poll() is None:
                result = subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                )
                if result.returncode and proc.poll() is None:
                    raise JobError("생성 명령의 프로세스 트리를 끝내지 못했습니다")
        else:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def run(self, ctx, prompt: str, attach=None) -> str:
        ctx.check_cancel()
        executable = which(self.argv[0])
        if executable is None:
            raise JobError(f"생성 명령을 찾을 수 없습니다: {self.argv[0]}")
        if attach:
            executable = os.path.abspath(executable)  # 작업 폴더를 바꿔도 상대 명령 경로는 같은 파일이다.
        directory = ctx.world.config.outputs_dir / ctx.id / "files"
        directory.mkdir(parents=True, exist_ok=True)
        prompt_path = directory / "prompt.md"
        response_path = directory / "response.txt"
        stderr_path = directory / "stderr.txt"
        copies = []
        try:
            for name, source in (attach or {}).items():
                target = directory / name
                copies.append(target)
                shutil.copyfile(source, target)
            prompt_path.write_bytes(prompt.encode("utf-8"))
            argv = [executable, *self.argv[1:]]
            # Windows의 npm 등은 .cmd 진입점을 설치한다. 셸은 그 경우에만 쓴다.
            batch = os.name == "nt" and executable.lower().endswith((".cmd", ".bat"))
            with prompt_path.open("rb") as stdin, response_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
                try:
                    proc = subprocess.Popen(
                        argv, stdin=stdin, stdout=stdout, stderr=stderr,
                        start_new_session=os.name != "nt", shell=batch,
                        cwd=directory if attach else None,
                    )
                except OSError as e:
                    raise JobError(f"생성 명령을 시작하지 못했습니다: {e}") from e
                done = threading.Event()

                def wait_exit():
                    proc.wait()
                    done.set()
                    ctx.world.events.wake()

                waiter = threading.Thread(target=wait_exit, name=f"wm-gen-exit-{ctx.id}")
                waiter.start()
                try:
                    cancelled = ctx.wait_cancel(self.timeout, until=done)
                    if cancelled:
                        raise Cancelled()
                    if done.is_set():
                        ctx.check_cancel()
                    elif ctx.world.events.closed:
                        raise JobError("서버 종료로 생성 명령을 중단했습니다")
                    else:
                        raise JobError(f"생성 명령 기한 초과 ({self.timeout:g}초)")
                finally:
                    try:
                        # POSIX는 부모가 정상 종료해도 남은 같은 그룹 자손을 회수한다.
                        self._kill_tree(proc)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                        waiter.join()
            code = proc.returncode
            if code:
                tail = stderr_path.read_bytes()[-4096:].decode("utf-8", "replace")
                if tail:
                    ctx.log(tail)
                raise JobError(f"생성 명령 종료 코드 {code}")
            return response_path.read_bytes().decode("utf-8")
        finally:
            for target in copies:
                target.unlink(missing_ok=True)
