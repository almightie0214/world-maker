"""Colab 쪽 두 서비스의 클라이언트 — 원격과 만나는 유일한 경계.

- ComfyClient: ComfyUI HTTP API (`:8188`)
- SidecarClient: Colab 런타임 사이드카 (`:8189`, colab/runtime.py) —
  원격 파일 SHA-256, LoKr 업로드, 런타임 종료를 맡는다.

경계 규칙 (여기서 한 번에 지킨다):
1. **전체 시간·응답 크기 상한은 두지 않는다.** 느려도 오가는 전송은 끝까지 기다린다(11/30: 390MB
   체크포인트가 600초 상한에 걸려 학습 결과를 잃었다). 대신 `stall`초 동안 한 바이트도 오가지 않으면
   (httpx timeout = 바이트 사이 간격) 끊긴 것으로 보고 RemoteError(disconnected)가 된다.
2. **원격 응답은 신뢰 경계 밖 값이다.** JSON 의 모든 문자열은 UTF-8 로 기록 가능한 문자로 정리하고,
   응답은 여기서 정해진 모양으로 바꿔 넘긴다 (PromptState, 큐 id 목록, 업로드 이름 …). 모양이 틀리면
   RemoteError — 호출부는 원격 JSON 을 직접 들여다보지 않는다. 원격 값은 로컬 경로가 되지 않는다.

- ComfyWatch: ComfyUI `/ws` 알림 구독 — 끝났을 수 있다는 신호로만 쓴다. 끝났는지는 언제나 /history 가 정한다.

테스트에서는 transport(httpx.MockTransport)를 주입한다.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import socket
import ssl
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

TransportFactory = Callable[[str], httpx.BaseTransport | None]

DEFAULT_STALL = 30.0  # 이만큼 아무 바이트도 오가지 않으면 끊긴 것으로 본다


class RemoteError(RuntimeError):
    def __init__(self, message: str = "", code: str | None = None):
        super().__init__(message)
        self.code = code  # 작업의 error_code 로 그대로 남는다 (worker._end)


DISCONNECTED = "disconnected"  # 런타임에 닿지 못함 — 작업 탓이 아니라 Colab 연결이 끊긴 것


@dataclass
class PromptState:
    """ComfyUI /history 한 항목을 정규화한 것."""
    done: bool
    error: str | None
    outputs: list[dict]  # [{node, filename, subfolder}] — type == "output" 인 결과 파일(이미지·비디오·오디오)


def _shape(ok: bool, what: str) -> None:
    if not ok:
        raise RemoteError(f"ComfyUI {what} 응답 모양이 올바르지 않음")


def clean(value: Any) -> Any:
    """원격 JSON 값을 기록 가능한 값으로: 문자열의 인코딩 불가 문자(lone surrogate 등)는 "?" 로 바꾼다."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {clean(k): clean(v) for k, v in value.items()}
    return value


class RemoteHttp:
    """원격 HTTP 의 출입구. 요청마다 짧게 클라이언트를 열고, 멈춘 연결만 끊는다."""

    def __init__(self, base_url: str, transport=None, headers: dict | None = None,
                 stall: float = DEFAULT_STALL, what: str = "remote"):
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.headers = headers or {}
        self.stall = stall
        self.what = what

    def request(self, method: str, path: str, *, stall: float | None = None,
                check: Callable[[], None] | None = None, destination: Path | None = None,
                download_size: int | None = None, parallel: int = 8,
                **kw) -> httpx.Response:
        limit = stall or self.stall

        async def download_ranges(client) -> bool:
            class RangeIgnored(Exception):
                pass

            chunk_size = 4 << 20
            offsets = iter(range(0, download_size, chunk_size))
            with destination.open("w+b") as output:
                output.truncate(download_size)

                async def worker():
                    for start in offsets:
                        if check is not None:
                            check()
                        end = min(start + chunk_size, download_size) - 1
                        headers = {**kw.get("headers", {}), "Range": f"bytes={start}-{end}",
                                   "Accept-Encoding": "identity"}
                        async with client.stream(method, path, **{**kw, "headers": headers}) as resp:
                            if resp.status_code == 200:
                                raise RangeIgnored()
                            expected = f"bytes {start}-{end}/{download_size}"
                            length = resp.headers.get("content-length")
                            if (resp.status_code != 206 or resp.headers.get("content-range") != expected
                                    or (length is not None and length != str(end - start + 1))
                                    or resp.headers.get("content-encoding", "identity") != "identity"):
                                raise RemoteError(f"{self.what} {path}: invalid Range response ({resp.status_code})")
                            offset = start
                            async for block in resp.aiter_bytes():
                                if check is not None:
                                    check()
                                if offset + len(block) > end + 1:
                                    raise RemoteError(f"{self.what} {path}: oversized Range body")
                                # No await between seek and write: workers share this file on one event loop.
                                output.seek(offset)
                                output.write(block)
                                offset += len(block)
                            if offset != end + 1:
                                raise RemoteError(f"{self.what} {path}: short Range body")

                workers = [asyncio.create_task(worker()) for _ in
                           range(min(parallel, (download_size + chunk_size - 1) // chunk_size))]
                try:
                    await asyncio.gather(*workers)
                except RangeIgnored:
                    return False
                finally:
                    for task in workers:
                        task.cancel()
                    await asyncio.gather(*workers, return_exceptions=True)
            return True

        async def go() -> httpx.Response:
            async with httpx.AsyncClient(base_url=self.base_url, transport=self.transport,
                                         headers=self.headers, timeout=limit) as client:
                if destination is not None and download_size is not None:
                    if await download_ranges(client):
                        return httpx.Response(200, content=b"", request=client.build_request(method, path))
                    # A legacy runtime ignored Range. All workers have closed before truncating.
                async with client.stream(method, path, **kw) as resp:
                    body = bytearray()
                    if destination is not None and resp.status_code == 200:
                        with destination.open("wb") as output:
                            async for chunk in resp.aiter_bytes():
                                output.write(chunk)
                    else:
                        async for chunk in resp.aiter_bytes():
                            body += chunk
                    headers = {k: v for k, v in resp.headers.items()
                               if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")}
                    return httpx.Response(resp.status_code, headers=headers, content=bytes(body),
                                          request=resp.request)
        async def interruptible() -> httpx.Response:
            if check is None:
                return await go()
            check()
            request = asyncio.create_task(go())
            try:
                while not request.done():
                    await asyncio.wait({request}, timeout=0.05)
                    check()
                return await request
            finally:
                # 요청/응답이 멈춰 있어도 취소하고 합류해 연결과 열린 스트림을 닫는다.
                request.cancel()
                await asyncio.gather(request, return_exceptions=True)

        try:
            return asyncio.run(interruptible())
        except httpx.TimeoutException:
            # 11/30: 결과를 받던 중 런타임이 통째로 사라졌는데, 연결은 오류 없이 멈춰 시간 초과로만 끝났다.
            # 원격이 기한 안에 답하지 않은 것도 작업 탓이 아니다.
            raise RemoteError(f"{self.what} {method} {path}: {limit:.0f}초 동안 응답 없음",
                              code=DISCONNECTED) from None
        except httpx.HTTPError as e:
            raise RemoteError(f"{self.what} {method} {path}: 연결 오류 {type(e).__name__}: "
                              f"{clean(str(e))[:300]}",
                              code=DISCONNECTED if isinstance(e, httpx.TransportError) else None) from None

    def json(self, resp: httpx.Response) -> Any:
        if resp.status_code >= 400:
            raise RemoteError(f"{self.what} {resp.request.method} {resp.request.url.path} "
                              f"→ {resp.status_code}: {resp.text[:1000]}")
        try:
            return clean(resp.json())
        except ValueError:
            raise RemoteError(f"{self.what} {resp.request.url.path}: JSON 이 아닌 응답") from None


class ComfyClient:
    def __init__(self, base_url: str, transport=None, timeout: float = DEFAULT_STALL):
        self.http = RemoteHttp(base_url, transport, stall=timeout, what="ComfyUI")

    def close(self) -> None:  # 요청마다 클라이언트를 닫으므로 할 일 없음 (호출부 호환)
        pass

    def _get(self, path: str, **kw) -> Any:
        return self.http.json(self.http.request("GET", path, **kw))

    def system_stats(self) -> dict:
        return self._get("/system_stats")

    def upload_image(self, path: Path, name: str) -> str:
        """업로드하고 ComfyUI 가 보는 이름(subfolder/name)을 돌려준다."""
        resp = self.http.request("POST", "/upload/image", files={"image": (name, path.read_bytes())},
                                 data={"overwrite": "true", "type": "input"}, stall=120)
        data = self.http.json(resp)
        _shape(isinstance(data, dict) and isinstance(data.get("name"), str) and data["name"]
               and isinstance(data.get("subfolder") or "", str), "/upload/image")
        return f"{data['subfolder']}/{data['name']}" if data.get("subfolder") else data["name"]

    def queue_prompt(self, graph: dict, client_id: str) -> str:
        data = self.http.json(self.http.request("POST", "/prompt",
                                                json={"prompt": graph, "client_id": client_id}))
        if data.get("node_errors"):
            raise RemoteError(f"ComfyUI node_errors: {str(data['node_errors'])[:2000]}")
        pid = data.get("prompt_id")
        if not (isinstance(pid, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", pid)):
            raise RemoteError("ComfyUI /prompt 응답의 prompt_id 형식이 올바르지 않음")
        return data["prompt_id"]

    def prompt_state(self, prompt_id: str) -> PromptState | None:
        """기록에 없으면 None (아직 실행 중이거나 사라짐)."""
        data = self._get(f"/history/{prompt_id}")
        _shape(isinstance(data, dict), "/history")
        item = data.get(prompt_id)
        if item is None:
            return None
        _shape(isinstance(item, dict), "/history")
        status = item.get("status") or {}
        outputs = item.get("outputs") or {}
        _shape(isinstance(status, dict) and isinstance(outputs, dict), "/history")
        if status.get("status_str") == "error":
            msgs = status.get("messages") or []
            detail = next((m[1].get("exception_message", "") for m in msgs
                           if isinstance(m, list) and len(m) > 1 and m[0] == "execution_error"
                           and isinstance(m[1], dict)), "")
            return PromptState(done=True, error=str(detail) or "실행 오류", outputs=[])
        files = []
        for node in sorted(outputs, key=str):
            node_out = outputs[node]
            if not isinstance(node_out, dict):
                continue
            # 결과 파일은 images 외에도 gifs(VHS·코어 SaveVideo), videos, audio 키로 온다 — 전부 수집한다.
            for key in ("images", "gifs", "videos", "audio"):
                entries = node_out.get(key, [])
                _shape(isinstance(entries, list), "/history outputs")
                for img in entries:
                    _shape(isinstance(img, dict), "/history outputs")
                    if img.get("type") != "output":
                        continue  # 미리보기(temp)는 결과가 아니다
                    fname, sub = img.get("filename"), img.get("subfolder") or ""
                    _shape(isinstance(fname, str) and fname and isinstance(sub, str), "/history outputs")
                    files.append({"node": str(node), "filename": fname, "subfolder": sub})
        return PromptState(done=bool(status.get("completed", True)), error=None, outputs=files)

    def queue_ids(self) -> tuple[list[str], list[str]]:
        """(실행 중, 대기) prompt id 목록."""
        data = self._get("/queue")
        _shape(isinstance(data, dict), "/queue")

        def ids(key):
            items = data.get(key) or []
            _shape(isinstance(items, list), "/queue")
            return [str(i[1]) for i in items if isinstance(i, list) and len(i) > 1]
        return ids("queue_running"), ids("queue_pending")

    def interrupt(self) -> None:
        self.http.request("POST", "/interrupt")

    def delete_from_queue(self, prompt_id: str) -> None:
        self.http.request("POST", "/queue", json={"delete": [prompt_id]})

    def view(self, filename: str, subfolder: str, kind: str) -> bytes:
        resp = self.http.request("GET", "/view", params={"filename": filename, "subfolder": subfolder,
                                                         "type": kind}, stall=300)
        if resp.status_code >= 400:
            raise RemoteError(f"ComfyUI /view → {resp.status_code}")
        return resp.content


WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WebSocket:
    """읽기 전용 웹소켓 클라이언트(RFC 6455) — 글 메시지를 차례로 내준다. ping엔 pong, 바이너리는 버린다.
    ponytail: 표준 라이브러리만. 압축 확장·보내기는 없다(ComfyUI 알림 듣기에 필요 없음)."""

    def __init__(self, url: str, timeout: float = DEFAULT_STALL):
        u = urlsplit(url)
        secure = u.scheme in ("https", "wss")
        sock = socket.create_connection((u.hostname, u.port or (443 if secure else 80)), timeout)
        if secure:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=u.hostname)
        self.sock, self._send_lock = sock, threading.Lock()
        try:
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            path = (u.path or "/") + (f"?{u.query}" if u.query else "")
            sock.sendall((f"GET {path} HTTP/1.1\r\nHost: {u.netloc.rsplit('@', 1)[-1]}\r\n"
                          "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                          f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii"))
            self.f = sock.makefile("rb")
            status = self.f.readline(1024)
            if status.split(b" ")[1:2] != [b"101"]:
                raise RemoteError(f"ComfyUI /ws 연결 거절: {clean(status.decode('latin-1').strip())[:200]}")
            headers = {}
            while (line := self.f.readline(8192).strip()):
                name, _, value = line.decode("latin-1").partition(":")
                headers[name.strip().lower()] = value.strip()
            want = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
            if headers.get("sec-websocket-accept") != want:
                raise RemoteError("ComfyUI /ws 핸드셰이크 응답이 올바르지 않음")
            sock.settimeout(None)  # 알림은 언제 올지 모른다. 멈춘 연결은 호출부의 안전 확인과 close()가 정리한다.
        except BaseException:
            sock.close()
            raise

    def _read(self, n: int) -> bytes:
        data = self.f.read(n)
        if len(data) < n:
            raise EOFError("웹소켓 닫힘")
        return data

    def _send(self, opcode: int, payload: bytes = b"") -> None:
        mask = os.urandom(4)  # 클라이언트 프레임은 가려야 한다. 제어 프레임은 125바이트 이하.
        body = bytes(b ^ mask[i % 4] for i, b in enumerate(payload[:125]))
        with self._send_lock:
            self.sock.sendall(bytes([0x80 | opcode, 0x80 | len(body)]) + mask + body)

    def __iter__(self) -> Iterator[str]:
        parts, kind = [], 0
        while True:
            b0, b1 = self._read(2)
            opcode, n = b0 & 0x0F, b1 & 0x7F
            if n >= 126:
                n = int.from_bytes(self._read(2 if n == 126 else 8), "big")
            mask = self._read(4) if b1 & 0x80 else None
            data = self._read(n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                return
            if opcode == 0x9:
                self._send(0xA, data)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                parts, kind = [], opcode
            parts.append(data)
            if b0 & 0x80:
                if kind == 0x1:
                    yield b"".join(parts).decode("utf-8", "replace")
                parts = []

    def close(self) -> None:
        try:
            self._send(0x8)
        except OSError:
            pass
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # 다른 스레드의 읽기를 깨운다
        except OSError:
            pass
        self.sock.close()


COMFY_WAKE = ("execution_success", "execution_error", "execution_interrupted", "status")


class ComfyWatch:
    """ComfyUI /ws?clientId= 를 따로 듣는다. 끝남·오류·큐 변화 알림이 오면 changed 를 세우고 wake()를 부른다.
    연결이 끊기거나 처음부터 안 되면 alive=False — 호출부는 예전처럼 시간 간격으로 확인한다."""

    def __init__(self, base_url: str, client_id: str, wake: Callable[[], None],
                 connect: Callable[[str], Any] = WebSocket):
        u = urlsplit(base_url.rstrip("/"))
        self.url = u._replace(scheme="wss" if u.scheme == "https" else "ws",
                              path=u.path + "/ws", query=f"clientId={client_id}").geturl()
        self.changed, self.alive, self.closed = threading.Event(), True, False
        self._wake, self._connect, self._ws = wake, connect, None
        threading.Thread(target=self._run, daemon=True, name=f"comfy-ws-{client_id}").start()

    def _run(self) -> None:
        try:
            self._ws = self._connect(self.url)
            if self.closed:
                return
            for text in self._ws:
                try:
                    msg = json.loads(text)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                data = msg.get("data") if isinstance(msg.get("data"), dict) else {}
                if msg.get("type") in COMFY_WAKE or (msg.get("type") == "executing" and data.get("node") is None):
                    self.changed.set()
                    self._wake()
        except Exception:  # noqa: BLE001 — 듣기는 덤이다. 실패하면 시간 간격 확인으로 돌아간다.
            pass
        finally:
            self.alive = False
            self.changed.set()
            self._wake()
            if self._ws is not None:
                self._ws.close()

    def close(self) -> None:
        self.closed = True
        if self._ws is not None:
            self._ws.close()


class SidecarClient:
    def __init__(self, base_url: str, token: str, transport=None, timeout: float = DEFAULT_STALL):
        self.http = RemoteHttp(base_url, transport, headers={"Authorization": f"Bearer {token}"},
                               stall=timeout, what="sidecar")

    def close(self) -> None:
        pass

    STATUS_FIELDS = {"uptime_s": int, "comfy_alive": bool, "tailnet_ip": str,
                     "disk_free_gb": (int, float), "shutdown_requested": bool, "drive_mounted": bool}

    def status(self) -> dict:
        """알려진 필드만, 타입이 맞는 것만 넘긴다 (원격 JSON 을 그대로 API 로 내보내지 않게)."""
        data = self.http.json(self.http.request("GET", "/status"))
        if not isinstance(data, dict):
            raise RemoteError("sidecar /status 응답 모양이 올바르지 않음")
        out = {k: data[k] for k, t in self.STATUS_FIELDS.items() if isinstance(data.get(k), t)}
        for key in ("models", "fetching", "llms"):
            if isinstance(data.get(key), list) and all(isinstance(x, str) for x in data[key]):
                out[key] = data[key]
        if isinstance(data.get("fetch_errors"), dict):
            out["fetch_errors"] = {k: v for k, v in data["fetch_errors"].items()
                                   if isinstance(k, str) and isinstance(v, str)}
        if isinstance(data.get("gpu_proc"), dict):
            out["gpu_proc"] = {k: data["gpu_proc"][k] for k in ("for", "running", "switching", "error")
                               if k in data["gpu_proc"]}
        if isinstance(data.get("kiln"), dict):
            out["kiln"] = {k: data["kiln"][k] for k in ("job_id", "running", "exit_code", "result")
                           if k in data["kiln"]}
        gpu = data.get("gpu")
        if isinstance(gpu, dict):
            out["gpu"] = {k: gpu[k] for k in ("name", "memory_used_mib", "memory_total_mib", "utilization")
                          if isinstance(gpu.get(k), (str, int))}
        ram = data.get("ram")
        if isinstance(ram, dict):
            out["ram"] = {k: ram[k] for k in ("used_mib", "total_mib") if isinstance(ram.get(k), int)}
        hb = data.get("heartbeat")
        if isinstance(hb, dict):
            # 런타임 heartbeat 의 마지막 한 줄 — 죽기 직전까지의 RAM/VRAM·생존 신호.
            kept = {k: hb[k] for k in ("ts", "uptime_s", "comfy_alive", "comfy_proc_alive", "sidecar_alive")
                    if isinstance(hb.get(k), (str, int, bool))}
            for sub in ("gpu", "ram"):
                inner = hb.get(sub)
                if isinstance(inner, dict):
                    kept[sub] = {k: v for k, v in inner.items() if isinstance(v, (str, int))}
            out["heartbeat"] = kept
        return out

    def sha256(self, root: str, name: str, *, check: Callable[[], None] | None = None) -> dict | None:
        """원격 파일의 {sha256, bytes}. 없으면 None."""
        resp = self.http.request("GET", "/files/sha256", params={"root": root, "name": name},
                                 stall=300, check=check)  # 큰 파일 해시 계산 시간
        if resp.status_code == 404:
            return None
        data = self.http.json(resp)
        if not (isinstance(data, dict) and isinstance(data.get("sha256"), str)
                and isinstance(data.get("bytes"), int)):
            raise RemoteError("sidecar sha256 응답 형식이 올바르지 않음")
        return data

    def file_sha256(self, root: str, name: str, *, check: Callable[[], None] | None = None) -> dict | None:
        return self.sha256(root, name, check=check)

    def upload_lora(self, path: Path, name: str, sha256: str) -> str:
        """올리고 사이드카가 계산한 SHA-256 을 돌려준다."""
        size = path.stat().st_size

        async def chunks():
            with path.open("rb") as f:
                while block := f.read(1 << 20):
                    yield block
        # Content-Length 를 주면 httpx 가 chunked 로 보내지 않는다 (사이드카는 길이만큼 읽음).
        resp = self.http.request("PUT", f"/files/loras/{name}", content=chunks(),
                                 headers={"X-Sha256": sha256, "Content-Length": str(size)},
                                 stall=120)
        data = self.http.json(resp)
        if not (isinstance(data, dict) and isinstance(data.get("sha256"), str)):
            raise RemoteError("sidecar 업로드 응답 모양이 올바르지 않음")
        return data["sha256"]

    def fetch_models(self, models: list[dict]) -> dict:
        """런타임의 전체 받을 목록을 교체한다. 진행·항목별 오류는 status()로 읽는다."""
        resp = self.http.request("POST", "/models/fetch", json={"models": models}, stall=120)
        data = self.http.json(resp)
        if not (isinstance(data, dict) and data.get("accepted")):
            raise RemoteError("sidecar fetch 응답 모양이 올바르지 않음")
        return data

    def gpu(self, for_: str) -> dict:
        return self.http.json(self.http.request("POST", "/gpu", json={"for": for_}, stall=130))

    def upload_kiln(self, path: Path, job_id: str, name: str, sha256: str, *,
                    check: Callable[[], None] | None = None) -> str:
        size = path.stat().st_size

        async def chunks():
            with path.open("rb") as stream:
                while block := stream.read(1 << 20):
                    yield block

        data = self.http.json(self.http.request(
            "PUT", f"/files/kiln/{job_id}/{name}", content=chunks(),
            headers={"X-Sha256": sha256, "Content-Length": str(size)},
            stall=120, check=check))
        if not isinstance(data, dict) or not isinstance(data.get("sha256"), str):
            raise RemoteError("sidecar 학습 업로드 응답 모양이 올바르지 않음")
        return data["sha256"]

    def download_kiln(self, job_id: str, name: str, *,
                      check: Callable[[], None] | None = None,
                      destination: Path | None = None, size: int | None = None,
                      parallel: int = 8) -> bytes:
        try:
            response = self.http.request(
                "GET", f"/files/kiln/{job_id}/{name}", stall=600, check=check, destination=destination,
                download_size=size if destination is not None and size is not None and size >= 8 << 20 else None,
                parallel=max(1, parallel))
            if response.status_code != 200:
                raise RemoteError(f"sidecar 학습 결과 {name}: {response.status_code}")
            return response.content
        except BaseException:
            if destination is not None:
                destination.unlink(missing_ok=True)
            raise

    def kiln_start(self, job_id: str, script: str | None = None) -> dict:
        body = {"job_id": job_id} if script is None else {"job_id": job_id, "script": script}
        return self.http.json(self.http.request("POST", "/kiln/start", json=body))

    def kiln_stop(self, job_id: str) -> dict:
        return self.http.json(self.http.request("POST", "/kiln/stop", json={"job_id": job_id}, stall=130))

    def shutdown(self) -> dict:
        return self.http.json(self.http.request("POST", "/shutdown"))
