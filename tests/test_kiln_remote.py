import asyncio
import hashlib
import json
import socket
import threading
from pathlib import Path

import httpx
import pytest

from world_maker.config import REPO_ROOT
from world_maker.kiln import remote
from world_maker.core import Cancelled, JobError
from world_maker.remote import DISCONNECTED, RemoteError, SidecarClient
from test_misc import runtime


@pytest.mark.parametrize("mounted", [True, False, "true", 1, 0, None, "missing"])
def test_real_sidecar_status_preserves_only_boolean_drive_mounted(mounted):
    def respond(request):
        assert request.method == "GET" and request.url.path == "/status"
        assert request.headers["Authorization"] == "Bearer token"
        return httpx.Response(200, json={"uptime_s": 42, "unknown": "discard",
            **({"drive_mounted": mounted} if mounted != "missing" else {})})

    client = SidecarClient("http://runtime", "token", httpx.MockTransport(respond))
    assert client.status() == {"uptime_s": 42,
        **({"drive_mounted": mounted} if type(mounted) is bool else {})}


class FakeSidecar:
    def __init__(self):
        self.files = {}
        self.calls = []
        self.fail = None
        self.snapshot = {}

    def upload_kiln(self, path, job_id, name, sha256, *, check):
        self.calls.append(("upload", job_id, name))
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sha256
        if self.fail == "upload":
            raise RuntimeError("업로드 실패")
        self.files[(job_id, name)] = path.read_bytes()
        return "0" * 64 if self.fail == "hash" else sha256

    def kiln_start(self, job_id, script=None):
        self.calls.append(("start", job_id) if script is None else ("start", job_id, script))

    def status(self):
        return self.snapshot

    def download_kiln(self, job_id, name, *, check):
        self.calls.append(("download", job_id, name))
        if self.fail == "download":
            raise RuntimeError("다운로드 실패")
        return self.files[(job_id, name)]


def test_start_uploads_job_scoped_files(tmp_path):
    sc = FakeSidecar()
    adapter = tmp_path / "adapter.tar"
    adapter.write_bytes(b"previous weights")
    job = json.dumps({"canon": "정본", "out": remote.work_dir("job-a")}, ensure_ascii=False).encode()
    remote.start(sc, "job-a", job, lambda: None, adapter)
    assert sc.calls == [("upload", "job-a", name) for name in
                        ("kiln_train.py", "kiln_scoring.py", "job.json", "resume.tar")] + [("start", "job-a")]
    assert sc.files[("job-a", "job.json")] == job
    assert sc.files[("job-a", "kiln_train.py")] == (REPO_ROOT / "colab/kiln_train.py").read_bytes()
    assert sc.files[("job-a", "kiln_scoring.py")] == (REPO_ROOT / "server/world_maker/kiln/scoring.py").read_bytes()
    assert sc.files[("job-a", "resume.tar")] == adapter.read_bytes()
    assert remote.work_dir("job-b") != remote.work_dir("job-a")


@pytest.mark.parametrize("found", [None, {}, {"bytes": 4, "sha256": "0" * 64},
                                    {"bytes": 3, "sha256": "a" * 64},
                                    {"bytes": True, "sha256": "a" * 64},
                                    {"bytes": 4, "sha256": "a" * 64}, "error", "missing"])
def test_cached_adapter_requires_exact_hash_and_size(found):
    from types import SimpleNamespace
    calls = []

    def probe(root, name):
        calls.append((root, name))
        if found == "error":
            raise RuntimeError("offline")
        return found

    sidecar = SimpleNamespace() if found == "missing" else SimpleNamespace(file_sha256=probe)
    result = remote.cached_adapter(sidecar, "source", {"bytes": 4, "sha256": "a" * 64})
    assert result == ("/content/kiln/source/adapter.tar" if found == {"bytes": 4, "sha256": "a" * 64} else None)
    assert calls == ([] if found == "missing" else [("kiln", "source/adapter.tar")])


def test_file_sha256_existing_and_missing(runtime, tmp_path):
    target = tmp_path / "kiln/source/adapter.tar"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"cached")
    host, port = runtime._state["sidecar"].server_address
    client = SidecarClient(f"http://{host}:{port}", "tok")
    assert client.file_sha256("kiln", "source/adapter.tar") == {"bytes": 6, "sha256": hashlib.sha256(b"cached").hexdigest()}
    assert client.file_sha256("kiln", "missing/adapter.tar") is None


def test_cache_probe_interrupts_stalled_http():
    entered = []

    async def respond(req):
        entered.append(True)
        await asyncio.Event().wait()

    client = SidecarClient("http://runtime", "tok", httpx.MockTransport(respond))

    def check():
        if entered:
            raise Cancelled()

    with pytest.raises(Cancelled):
        remote.cached_adapter(client, "source", {"bytes": 4, "sha256": "a" * 64}, check)


def test_failed_runtime_hf_token_scrub():
    sc = FakeSidecar()
    sc.files[("job", "hf.token")] = b"secret"
    assert remote.clear_hf_token(sc, "job") is True
    assert sc.files[("job", "hf.token")] == b""


def test_start_export_cache_hit_uploads_no_adapter():
    sc = FakeSidecar()
    remote.start_export(sc, "job", b"{}", lambda: None, adapter=None)
    assert [c[2] for c in sc.calls if c[0] == "upload"] == ["kiln_export.py", "job.json"]


@pytest.mark.parametrize("exporting", [False, True])
def test_runtime_helper_and_hf_token_upload_are_transient(tmp_path, exporting):
    from world_maker.kiln import artifacts
    sc = FakeSidecar()
    raw = json.dumps({"artifact_upload": {"transport": "hf", "repo_id": "owner/private", "repo_path": "kiln/job/adapter.tar"}}).encode()
    start = remote.start_export if exporting else remote.start
    start(sc, "job", raw, lambda: None, hf_token="transient-hf-token")
    assert sc.files[("job", "job.json")] == raw and b"transient-hf-token" not in raw
    assert sc.files[("job", "hf.token")] == b"transient-hf-token"
    assert sc.files[("job", "kiln_artifacts.py")] == Path(artifacts.__file__).read_bytes()


@pytest.mark.parametrize("failure", ["upload", "hash"])
def test_start_rejects_upload_before_execution(failure):
    sc = FakeSidecar()
    sc.fail = failure
    with pytest.raises(RuntimeError):
        remote.start(sc, "job-a", b"{}", lambda: None)
    assert not any(c[0] == "start" for c in sc.calls)


@pytest.mark.parametrize("failure", [None, "upload", "hash", "cancel"])
def test_start_export_uploads_and_checks_before_launch(tmp_path, failure):
    sc = FakeSidecar()
    sc.fail = failure
    adapter = tmp_path / "adapter.tar"
    adapter.write_bytes(b"adapter")

    def check():
        if failure == "cancel" and len(sc.calls) == 3:
            raise Cancelled()

    if failure:
        with pytest.raises((RuntimeError, Cancelled)):
            remote.start_export(sc, "job-a", b"{}", check, adapter)
        assert not any(c[0] == "start" for c in sc.calls)
    else:
        remote.start_export(sc, "job-a", b"{}", check, adapter)
        assert sc.calls == [("upload", "job-a", name) for name in
                            ("kiln_export.py", "job.json", "adapter.tar")] + [("start", "job-a", "kiln_export.py")]


@pytest.mark.parametrize("name", ["model-q4_k_m.gguf", "adapter.tar"])
@pytest.mark.parametrize("problem", [None, "hash", "http", "cancel"])
def test_gguf_streamed_collection_and_partial_cleanup(tmp_path, problem, name):
    raw = b"GGUF" * 1024
    closed = []

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for offset in range(0, len(raw), 100):
                yield raw[offset:offset + 100]
                if problem == "cancel":
                    await asyncio.Event().wait()

        async def aclose(self):
            closed.append(True)

    transport = httpx.MockTransport(lambda req: httpx.Response(
        404 if problem == "http" else 200, stream=Stream()))
    client = SidecarClient("http://runtime:8189", "token", transport)
    done = {"files": {name: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}}
    if problem == "hash":
        done["files"][name]["sha256"] = "0" * 64
    dest = tmp_path / "collected"

    def check():
        if problem == "cancel" and (dest / (name + ".part")).exists():
            raise Cancelled()

    try:
        if problem:
            with pytest.raises((RuntimeError, Cancelled)):
                remote.collect_files(client, "job-a", done, dest, check, {name})
            assert not (dest / name).exists()
        else:
            paths = remote.collect_files(client, "job-a", done, dest, check, {name})
            assert paths[name].read_bytes() == raw
        assert not list(dest.glob("*.part"))
        assert closed
    finally:
        client.close()


@pytest.mark.parametrize("snapshot,valid", [
    ({"kiln": {"job_id": "job-a", "running": True}}, True),
    ({"kiln": {"job_id": "job-a", "running": False, "result": {"done": {}}}}, True),
    ({"kiln": {"job_id": "job-b", "running": False, "result": {"done": {}}}}, False),
    ({"kiln": None}, False), ({}, False),
    ({"kiln": {"job_id": "job-a", "running": "yes"}}, False),
    ({"kiln": {"job_id": "job-a", "running": False, "result": []}}, False),
    ({"kiln": {"job_id": "job-a", "running": False, "result": {"done": []}}}, False),
])
def test_state_requires_this_job(snapshot, valid):
    sc = FakeSidecar()
    sc.snapshot = snapshot
    if valid:
        assert remote.state(sc, "job-a") == snapshot["kiln"]
    else:
        with pytest.raises(RuntimeError):
            remote.state(sc, "job-a")


def outputs(sc):
    files = {"results.json": b'{"items":[]}', "adapter.tar": b"adapter\x00binary"}
    sc.files.update({("job-a", name): data for name, data in files.items()})
    sc.files.update({("previous-job", name): b"old" for name in files})
    return {"files": {name: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
                      for name, data in files.items()}}


@pytest.mark.parametrize("problem", [None, "sha256", "bytes", "download"])
def test_collect_verifies_sha256(tmp_path, problem):
    sc = FakeSidecar()
    done = outputs(sc)
    if problem == "sha256":
        sc.files[("job-a", "adapter.tar")] = b"Adapter\x00binary"
    elif problem == "bytes":
        done["files"]["adapter.tar"]["bytes"] += 1
    elif problem == "download":
        sc.fail = "download"
    dest = tmp_path / "collected"
    if problem:
        with pytest.raises(RuntimeError):
            remote.collect(sc, "job-a", done, dest, lambda: None)
    else:
        paths = remote.collect(sc, "job-a", done, dest, lambda: None)
        assert set(paths) == {"results.json", "adapter.tar"}
        for name, path in paths.items():
            assert path == dest / name
            assert path.read_bytes() == sc.files[("job-a", name)]
        assert all(call[1] == "job-a" for call in sc.calls)


@pytest.mark.parametrize("problem", ["missing", "extra", "path", "null", "size", "hash"])
def test_collect_rejects_invalid_manifest_before_download(tmp_path, problem):
    sc = FakeSidecar()
    done = outputs(sc)
    if problem == "missing":
        del done["files"]["adapter.tar"]
    elif problem == "extra":
        done["files"]["other"] = done["files"]["adapter.tar"]
    elif problem == "path":
        done["files"]["../adapter.tar"] = done["files"].pop("adapter.tar")
    elif problem == "null":
        done = None
    elif problem == "size":
        done["files"]["adapter.tar"]["bytes"] = True
    else:
        done["files"]["adapter.tar"]["sha256"] = "bad"
    dest = tmp_path / "collected"
    with pytest.raises(RuntimeError):
        remote.collect(sc, "job-a", done, dest, lambda: None)
    assert not sc.calls and not dest.exists()


@pytest.mark.parametrize("end", ["cancel", "shutdown"])
def test_upload_body_wait_is_interruptible(tmp_path, end):
    entered, stop, cancelled, closed, finished = (threading.Event() for _ in range(5))
    waiters, errors, sizes = [], [], []
    failure = Cancelled() if end == "cancel" else JobError("서버 종료로 학습을 중단했습니다")
    source = tmp_path / "resume.tar"
    source.write_bytes(b"weights" * (1 << 20))

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            async for block in request.stream:
                sizes.append(len(block))
                gate = asyncio.Event()
                waiters.append((asyncio.get_running_loop(), gate))
                entered.set()
                try:
                    await gate.wait()  # 요청 본문의 첫 블록을 보낸 뒤 네트워크가 막힘.
                except asyncio.CancelledError:
                    cancelled.set()
                    raise
            return httpx.Response(200, json={"sha256": "0" * 64})

        async def aclose(self):
            closed.set()

    def check():
        if stop.is_set():
            raise failure

    def upload():
        try:
            SidecarClient("http://runtime:8189", "token", Transport()).upload_kiln(
                source, "job-a", "resume.tar", hashlib.sha256(source.read_bytes()).hexdigest(), check=check)
        except BaseException as exc:
            errors.append(exc)
        finally:
            finished.set()

    worker = threading.Thread(target=upload, daemon=True)
    worker.start()
    try:
        assert entered.wait(3)
        assert not finished.is_set() and 0 < sum(sizes) < source.stat().st_size
        stop.set()
        assert finished.wait(3), "요청 본문 전송 중에도 즉시 HTTP 작업을 취소해야 합니다"
        worker.join(3)
        assert not worker.is_alive() and errors == [failure]
        assert cancelled.is_set() and closed.is_set()
        source.unlink()  # Windows에서도 업로드 스트림의 파일 핸들이 닫혀야 한다.
    finally:
        for loop, gate in waiters:
            if not loop.is_closed():
                loop.call_soon_threadsafe(gate.set)
        worker.join(3)


def test_disconnected_upload_removes_runtime_partial(runtime, tmp_path, monkeypatch):
    opened, finished = threading.Event(), threading.Event()
    original_open, original_put = Path.open, runtime.SidecarHandler.do_PUT
    destination = tmp_path / "kiln/job-a/resume.tar"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"previous complete file")

    def observed_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path.suffix == ".part":
            opened.set()
        return stream

    def observed_put(handler):
        try:
            return original_put(handler)
        finally:
            finished.set()

    monkeypatch.setattr(Path, "open", observed_open)
    monkeypatch.setattr(runtime.SidecarHandler, "do_PUT", observed_put)
    address = runtime._state["sidecar"].server_address
    with socket.create_connection(address, timeout=3) as connection:
        connection.sendall(("PUT /files/kiln/job-a/resume.tar HTTP/1.1\r\n"
                            "Host: localhost\r\nAuthorization: Bearer tok\r\n"
                            "Content-Length: 100\r\nX-Sha256: " + "0" * 64 + "\r\n\r\npartial").encode())
        assert opened.wait(3), "서버가 .part 쓰기에 진입하지 않았습니다"
        assert list(destination.parent.glob("*.part"))
        assert destination.read_bytes() == b"previous complete file"
        connection.shutdown(socket.SHUT_WR)  # HTTP 작업 취소가 연결을 닫는 것과 같은 EOF.
        assert connection.recv(4096).startswith(b"HTTP/1.0 422")
        assert finished.wait(3)
    assert not list(destination.parent.glob("*.part"))
    assert destination.read_bytes() == b"previous complete file"


@pytest.mark.parametrize("size,header,status,body,content_range", [
    (10, None, 200, b"0123456789", None),
    (0, None, 200, b"", None),
    (10, "bytes=0-9", 206, b"0123456789", "bytes 0-9/10"),
    (10, "bytes=2-5", 206, b"2345", "bytes 2-5/10"),
    (10, "bytes=9-", 206, b"9", "bytes 9-9/10"),
    (10, "bytes=0-", 206, b"0123456789", "bytes 0-9/10"),
    (10, "bytes=10-", 416, b"", "bytes */10"),
    (10, "bytes=0-10", 416, b"", "bytes */10"),
    (10, "bytes=5-4", 416, b"", "bytes */10"),
    (10, "bytes=-2", 416, b"", "bytes */10"),
    (10, "bytes=0-1,4-5", 416, b"", "bytes */10"),
    (10, "items=0-1", 416, b"", "bytes */10"),
    (10, "bytes=foo-", 416, b"", "bytes */10"),
    (10, "", 416, b"", "bytes */10"),
    (0, "bytes=0-", 416, b"", "bytes */0"),
])
def test_runtime_kiln_single_range(runtime, tmp_path, size, header, status, body, content_range):
    path = tmp_path / "kiln/job-a/adapter.tar"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"0123456789"[:size])
    host, port = runtime._state["sidecar"].server_address
    headers = {"Authorization": "Bearer tok"}
    if header is not None:
        headers["Range"] = header
    response = httpx.get(f"http://{host}:{port}/files/kiln/job-a/adapter.tar", headers=headers)
    assert response.status_code == status
    assert response.content == body
    assert response.headers["content-length"] == str(len(body))
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers.get("content-range") == content_range


def test_parallel_download_from_runtime_verifies_sha256(runtime, tmp_path, monkeypatch):
    raw = bytes(range(256)) * (32768 + 1)
    source = tmp_path / "kiln/job-a/adapter.tar"
    source.parent.mkdir(parents=True)
    source.write_bytes(raw)
    ranges = []
    original_get = runtime.SidecarHandler.do_GET

    def observed_get(handler):
        ranges.append(handler.headers.get("Range"))
        return original_get(handler)

    monkeypatch.setattr(runtime.SidecarHandler, "do_GET", observed_get)
    host, port = runtime._state["sidecar"].server_address
    client = SidecarClient(f"http://{host}:{port}", "tok")
    done = {"files": {"adapter.tar": {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}}
    paths = remote.collect_files(client, "job-a", done, tmp_path / "collected", lambda: None, {"adapter.tar"})
    assert hashlib.sha256(paths["adapter.tar"].read_bytes()).hexdigest() == done["files"]["adapter.tar"]["sha256"]
    assert sorted(ranges) == ["bytes=0-4194303", "bytes=4194304-8388607", f"bytes=8388608-{len(raw) - 1}"]
    assert not list((tmp_path / "collected").glob("*.part"))


@pytest.mark.parametrize("parallel", [1, 3, 8])
def test_parallel_download_bounds_concurrency_and_writes_offsets(tmp_path, parallel):
    raw = bytes(range(251)) * 140000  # More than eight chunks, with an uneven last chunk.
    active, peak = 0, 0
    seen = []

    class Stream(httpx.AsyncByteStream):
        def __init__(self, start, end):
            self.start, self.end = start, end

        async def __aiter__(self):
            # Keep requests overlapping and let later offsets finish first.
            await asyncio.sleep(0.02 if self.start == 0 else 0.001)
            for offset in range(self.start, self.end + 1, 1 << 18):
                yield raw[offset:min(offset + (1 << 18), self.end + 1)]
                await asyncio.sleep(0)

        async def aclose(self):
            nonlocal active
            active -= 1

    def respond(req):
        nonlocal active, peak
        assert req.headers["authorization"] == "Bearer token"
        assert req.headers["accept-encoding"] == "identity"
        start, end = map(int, req.headers["range"].removeprefix("bytes=").split("-"))
        active += 1
        peak = max(peak, active)
        seen.append((start, end))
        return httpx.Response(206, headers={"Content-Range": f"bytes {start}-{end}/{len(raw)}",
                                            "Content-Length": str(end - start + 1)}, stream=Stream(start, end))

    client = SidecarClient("http://runtime", "token", httpx.MockTransport(respond))
    destination = tmp_path / "adapter.tar.part"
    assert client.download_kiln("job-a", "adapter.tar", destination=destination,
                                size=len(raw), parallel=parallel) == b""
    assert hashlib.sha256(destination.read_bytes()).digest() == hashlib.sha256(raw).digest()
    assert peak == parallel and active == 0
    assert sorted(seen) == [(start, min(start + (4 << 20), len(raw)) - 1)
                            for start in range(0, len(raw), 4 << 20)]


@pytest.mark.parametrize("problem", ["cancel", "http", "range", "short", "long", "length", "timeout"])
def test_parallel_download_failure_cancels_peers_and_removes_partial(tmp_path, problem):
    destination = tmp_path / "adapter.tar.part"
    started, closed, cancelled = [], [], []
    size = 12 << 20

    class Stream(httpx.AsyncByteStream):
        def __init__(self, start):
            self.start = start

        async def __aiter__(self):
            started.append(self.start)
            if self.start == 0 and problem != "cancel":
                await asyncio.sleep(0.02)
                if problem == "timeout":
                    raise httpx.ReadTimeout("stalled")
                yield b"x" * ((4 << 20) + 1 if problem == "long" else 1)
                return
            yield b"x"
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(self.start)
                raise

        async def aclose(self):
            closed.append(self.start)

    async def respond(req):
        start, end = map(int, req.headers["range"][6:].split("-"))
        if start == 0:
            await asyncio.sleep(0.02)  # Peers must be in flight when this fails.
        status = 503 if problem == "http" and start == 0 else 206
        headers = {"Content-Range": f"bytes {start}-{end}/{size}"}
        if start == 0 and problem == "range":
            headers["Content-Range"] = f"bytes 1-{end}/{size}"
        if start == 0 and problem == "length":
            headers["Content-Length"] = "123"
        return httpx.Response(status, headers=headers, stream=Stream(start))

    def check():
        if problem == "cancel" and len(started) >= 3:
            raise Cancelled()

    client = SidecarClient("http://runtime", "token", httpx.MockTransport(respond))
    with pytest.raises(Cancelled if problem == "cancel" else RemoteError) as error:
        client.download_kiln("job-a", "adapter.tar", destination=destination, size=size, check=check)
    assert not destination.exists()
    assert sorted(closed) == [0, 4 << 20, 8 << 20]
    assert cancelled  # No blocked peer may outlive the failed/cancelled download.
    if problem == "timeout":
        assert error.value.code == DISCONNECTED


def test_parallel_download_falls_back_when_range_is_ignored(tmp_path):
    raw = b"abcdefgh" * (1 << 20)
    seen, closed = [], []

    class Stream(httpx.AsyncByteStream):
        def __init__(self, ranged):
            self.ranged = ranged

        async def __aiter__(self):
            assert not self.ranged, "Do not buffer a full 200 response per Range request"
            for offset in range(0, len(raw), 65536):
                yield raw[offset:offset + 65536]

        async def aclose(self):
            closed.append(self.ranged)

    def respond(req):
        ranged = "range" in req.headers
        seen.append(ranged)
        return httpx.Response(200, stream=Stream(ranged))

    destination = tmp_path / "adapter.tar.part"
    client = SidecarClient("http://runtime", "token", httpx.MockTransport(respond))
    assert client.download_kiln("job-a", "adapter.tar", destination=destination, size=len(raw)) == b""
    assert seen[0] is True and seen.count(False) == 1 and len(closed) == len(seen)
    assert hashlib.sha256(destination.read_bytes()).digest() == hashlib.sha256(raw).digest()


@pytest.mark.parametrize("size,dest", [(None, True), ((8 << 20) - 1, True), (8 << 20, False)])
def test_download_kiln_legacy_single_stream(tmp_path, size, dest):
    def respond(req):
        assert "range" not in req.headers
        return httpx.Response(200, content=b"legacy")

    client = SidecarClient("http://runtime", "token", httpx.MockTransport(respond))
    destination = tmp_path / "file" if dest else None
    result = client.download_kiln("job-a", "adapter.tar", size=size, destination=destination)
    assert (destination.read_bytes() if dest else result) == b"legacy"


@pytest.mark.parametrize("name", ["adapter.tar", "model-q4_k_m.gguf"])
@pytest.mark.parametrize("signature", ["bytes", "destination", "size", "kwargs"])
def test_collect_adapts_to_download_signature(tmp_path, name, signature):
    raw = b"artifact"
    called = []

    def legacy(job_id, filename, *, check):
        called.append((job_id, filename))
        return raw

    def streamed(job_id, filename, *, check, destination):
        called.append((job_id, filename))
        assert destination.name == name + ".part"
        destination.write_bytes(raw)

    def sized(job_id, filename, *, check, destination, size):
        assert size == len(raw)
        streamed(job_id, filename, check=check, destination=destination)

    def kwargs(job_id, filename, **kw):
        return sized(job_id, filename, **kw)

    from types import SimpleNamespace
    sidecar = SimpleNamespace(download_kiln={"bytes": legacy, "destination": streamed,
                                            "size": sized, "kwargs": kwargs}[signature])
    done = {"files": {name: {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}}}
    paths = remote.collect_files(sidecar, "job-a", done, tmp_path, lambda: None, {name})
    assert paths[name].read_bytes() == raw and called == [("job-a", name)]
    assert not list(tmp_path.glob("*.part"))
