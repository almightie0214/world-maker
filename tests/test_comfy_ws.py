"""ComfyUI /ws 알림 구독: 표준 라이브러리 웹소켓 클라이언트와, 알림에 깨어 /history 를 다시 보는 생성 대기."""

from __future__ import annotations

import base64
import hashlib
import json
import queue
import socket
import threading
import time

from world_maker.remote import WS_GUID, ComfyWatch, WebSocket

from test_jobs import job, submit


def frame(opcode: int, payload: bytes, fin: bool = True) -> bytes:
    n = len(payload)
    head = bytes([(0x80 if fin else 0) | opcode])
    head += bytes([n]) if n < 126 else bytes([126]) + n.to_bytes(2, "big")
    return head + payload


def serve(script):
    """한 연결만 받는 웹소켓 서버. script(conn)이 프레임을 보낸다. (주소, 받은 요청줄, 받은 프레임 큐)"""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    got: queue.Queue = queue.Queue()

    def run():
        conn, _ = srv.accept()
        f = conn.makefile("rb")
        lines = []
        while (line := f.readline().strip()):
            lines.append(line.decode())
        got.put(lines[0])
        key = next(v.split(":", 1)[1].strip() for v in lines if v.lower().startswith("sec-websocket-key"))
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        script(conn, f, got)
        conn.close()
        srv.close()
    threading.Thread(target=run, daemon=True).start()
    return f"http://127.0.0.1:{srv.getsockname()[1]}", got


def read_client_frame(f) -> tuple[int, bytes]:
    b0, b1 = f.read(2)
    mask = f.read(4)
    data = f.read(b1 & 0x7F)
    return b0 & 0x0F, bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def test_websocket_reads_text_answers_ping_skips_binary_and_stops_on_close():
    def script(conn, f, got):
        conn.sendall(frame(0x9, b"hi"))  # ping → 클라이언트가 pong
        got.put(read_client_frame(f))
        conn.sendall(frame(0x2, b"\x00" * 300))  # 미리보기 그림은 버린다
        conn.sendall(frame(0x1, b'{"type": "sta', fin=False) + frame(0x0, b'tus"}'))  # 조각난 글
        conn.sendall(frame(0x1, "한글".encode()))
        conn.sendall(frame(0x8, b""))
    url, got = serve(script)
    ws = WebSocket(url.replace("http", "ws") + "/ws?clientId=job_1")
    assert list(ws) == ['{"type": "status"}', "한글"]
    assert got.get(timeout=5) == "GET /ws?clientId=job_1 HTTP/1.1"
    assert got.get(timeout=5) == (0xA, b"hi")
    ws.close()


def test_watch_wakes_on_finish_and_falls_back_when_connection_ends():
    sent = threading.Event()

    def script(conn, f, got):
        conn.sendall(frame(0x1, json.dumps({"type": "progress", "data": {"value": 1}}).encode()))
        conn.sendall(frame(0x1, json.dumps({"type": "executing", "data": {"node": None, "prompt_id": "p1"}}).encode()))
        sent.wait(5)
    url, _ = serve(script)
    wakes = []
    watch = ComfyWatch(url, "job_1", lambda: wakes.append(1))
    assert watch.url.endswith("/ws?clientId=job_1") and watch.url.startswith("ws://")
    assert watch.changed.wait(5) and watch.alive
    assert wakes == [1]  # progress 는 깨우지 않는다
    sent.set()  # 서버가 끊으면 듣기를 접고 시간 간격 확인으로 돌아간다
    deadline = time.monotonic() + 5
    while watch.alive and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not watch.alive
    watch.close()


def test_watch_marks_dead_when_connect_fails():
    def refuse(url):
        raise OSError("refused")
    watch = ComfyWatch("http://comfy.test:8188", "job_1", lambda: None, refuse)
    assert watch.changed.wait(5) and not watch.alive


class FakeSocket:
    """연결이 열리면 신호를 기다렸다가 끝남 알림을 하나 보내고, close 될 때까지 막혀 있다."""

    def __init__(self, url, go):
        self.url, self.go, self.closed = url, go, threading.Event()

    def __iter__(self):
        self.go.wait(5)
        yield json.dumps({"type": "execution_success", "data": {"prompt_id": "p1"}})
        self.closed.wait(10)

    def close(self):
        self.closed.set()


def test_generation_rechecks_history_on_notification_not_on_a_timer(api, colab):
    api.add_session()
    colab.delay_polls = 1  # 첫 확인에선 아직, 두 번째 확인에서 끝남
    go, sockets = threading.Event(), []

    def connect(url):
        sockets.append(FakeSocket(url, go))
        return sockets[-1]
    world = api.world
    world.comfy_ws, world.comfy_safety = connect, 60.0  # 시간 간격 확인이라면 60초를 기다린다
    j = submit(api, "gen.image", {"workflow": "krea-txt2img", "values": {"prompt": "x"}})
    threading.Timer(0.3, go.set).start()
    t0 = time.monotonic()
    api.run_all()
    took = time.monotonic() - t0
    # 알림 전엔 끝나지 않고(시간 간격 확인으로 빠졌다면 0.3초 전에 끝났다), 알림 뒤엔 60초를 기다리지 않는다.
    assert job(api, j["id"])["state"] == "succeeded" and 0.3 <= took < 10
    assert sockets[0].url.endswith(f"/ws?clientId={j['id']}") and sockets[0].closed.is_set()
