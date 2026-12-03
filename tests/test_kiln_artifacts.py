import hashlib
import asyncio
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from world_maker.core import Cancelled
from world_maker.kiln import artifacts, remote
from test_kiln_train import Backend, script, job, read, uploaded_adapter
from test_kiln_v2 import export_script


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    import os
    for key in os.environ:
        if key.startswith(("WORLD_MAKER_S3_", "WORLD_MAKER_DRIVE_", "WORLD_MAKER_HF_")) or key in ("HF_TOKEN", "WORLD_MAKER_RCLONE_REMOTE"):
            monkeypatch.delenv(key)


def digest(raw):
    return {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def configure(tmp_path, transport):
    if transport == "s3":
        data = {"endpoint": "https://objects.example", "bucket": "private", "access_key": "test-access",
                "secret_key": "test-secret", "prefix": "kiln"}
        filename = "s3.json"
    elif transport == "drive":
        root = tmp_path / "drive"
        root.mkdir(exist_ok=True)
        data, filename = {"drive_root": str(root), "drive_prefix": "kiln"}, "drive.json"
    elif transport == "hf":
        data, filename = {"repo_id": "owner/private", "prefix": "kiln"}, "hf_artifacts.json"
        (tmp_path / "hf.key").write_text("test-hf-token")
    else:
        return artifacts.resolve(tmp_path, transport)
    (tmp_path / filename).write_text(json.dumps(data))
    return artifacts.resolve(tmp_path, transport)


def test_presign_path_encoding_and_method_binding():
    options = dict(endpoint="https://objects.example:9443", bucket="bucket",
                   key="kiln/a space/weights+%.tar", access_key="key", secret_key="secret",
                   now_dt=datetime(2026, 1, 2, tzinfo=timezone.utc))
    put = artifacts.presign_s3("PUT", **options)
    get = artifacts.presign_s3("GET", **options)
    assert urlsplit(put).path == "/bucket/kiln/a%20space/weights%2B%25.tar"
    query = parse_qs(urlsplit(put).query)
    assert query["X-Amz-Credential"] == ["key/20260102/auto/s3/aws4_request"]
    assert query["X-Amz-Expires"] == ["3600"]
    assert query["X-Amz-Signature"] != parse_qs(urlsplit(get).query)["X-Amz-Signature"]
    assert "secret" not in put


def test_drive_collection_is_atomic_and_verified(tmp_path):
    raw = b"artifact"
    source = tmp_path / "drive/kiln/run/adapter.tar"
    source.parent.mkdir(parents=True)
    source.write_bytes(raw)
    info = {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
            "transport": "drive", "drive_path": "kiln/run/adapter.tar"}
    dest = tmp_path / "adapter.tar"
    dest.write_bytes(b"old")
    config = {"transport": "drive", "drive_root": str(tmp_path / "drive")}
    artifacts.collect(info, dest, config, lambda: None)
    assert dest.read_bytes() == raw
    source.write_bytes(b"corrupt!")
    with pytest.raises(RuntimeError, match="SHA-256"):
        artifacts.collect(info, dest, config, lambda: None)
    assert dest.read_bytes() == raw
    assert not dest.with_suffix(".tar.part").exists()


@pytest.mark.parametrize("transport", artifacts.TRANSPORTS)
def test_configuration_and_runtime_spec(tmp_path, transport):
    cfg = configure(tmp_path, transport)
    spec = artifacts.upload_spec(cfg, "job-1", "adapter.tar")
    assert spec["transport"] == transport
    assert "secret_key" not in spec and "access_key" not in spec and "hf_token" not in spec
    if transport == "s3":
        assert spec["object_key"] == "kiln/job-1/adapter.tar"
        assert "X-Amz-Signature" in spec["put_url"] and "test-secret" not in str(spec)
    elif transport == "hf":
        assert spec == {"transport": "hf", "repo_id": "owner/private", "repo_path": "kiln/job-1/adapter.tar"}
        assert cfg["hf_token"] == "test-hf-token"


@pytest.mark.parametrize("transport", ["s3", "drive", "hf", "unknown", "", None, [], True])
def test_missing_or_invalid_configuration(tmp_path, transport):
    with pytest.raises(ValueError):
        artifacts.resolve(tmp_path, transport)


@pytest.mark.parametrize("filename", ["s3.json", "drive.json", "hf_artifacts.json"])
@pytest.mark.parametrize("content", ["[1]", "{bad secret-key", "null"])
def test_config_parse_errors_do_not_disclose_contents(tmp_path, filename, content):
    (tmp_path / filename).write_text(content)
    with pytest.raises(ValueError) as error:
        artifacts.resolve(tmp_path, filename.split(".")[0].split("_")[0])
    assert "secret-key" not in str(error.value)


def test_environment_precedence_and_token_sources(tmp_path, monkeypatch):
    configure(tmp_path, "s3")
    monkeypatch.setenv("WORLD_MAKER_S3_BUCKET", "override")
    assert artifacts.resolve(tmp_path, "s3")["bucket"] == "override"
    configure(tmp_path, "hf")
    monkeypatch.setenv("HF_TOKEN", "ordinary")
    assert artifacts.resolve(tmp_path, "hf")["hf_token"] == "ordinary"
    monkeypatch.setenv("WORLD_MAKER_HF_TOKEN", "specific")
    assert artifacts.resolve(tmp_path, "hf")["hf_token"] == "specific"


def test_drive_rclone_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("WORLD_MAKER_RCLONE_REMOTE", "gdrive")
    monkeypatch.setattr(artifacts.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="PATH"):
        artifacts.resolve(tmp_path, "drive")
    monkeypatch.setattr(artifacts.shutil, "which", lambda name: "rclone.exe")
    cfg = artifacts.resolve(tmp_path, "drive")
    assert cfg["rclone_remote"] == "gdrive" and cfg["drive_prefix"] == "world-maker/kiln"


@pytest.mark.parametrize("bad", ["../escape", "/absolute", "C:/secret", "a\\b", "a//b", "a/./b", "a/%2e%2e/b", "a?secret=x"])
def test_reject_unsafe_paths_before_io(tmp_path, bad):
    with pytest.raises(ValueError):
        artifacts.collect({"transport": "drive", "drive_path": bad}, tmp_path / "file",
                          {"drive_root": str(tmp_path)}, lambda: None)


@pytest.mark.parametrize("endpoint", ["http://host", "https://user:secret@host", "https://host?signature=x", "https://host#fragment", "https://"])
def test_reject_unsafe_s3_endpoint(endpoint):
    with pytest.raises(ValueError) as error:
        artifacts.presign_s3("GET", endpoint=endpoint, bucket="bucket", key="key", access_key="a", secret_key="b")
    assert "user:secret" not in str(error.value)


@pytest.mark.parametrize("method,expires", [("PATCH", 3600), ("GET", 0), ("GET", 604801), ("GET", True)])
def test_presign_limits(method, expires):
    with pytest.raises(ValueError):
        artifacts.presign_s3(method, endpoint="https://host", bucket="bucket", key="key", access_key="a", secret_key="b", expires=expires)


def test_presign_independent_canonical_request():
    # Verify the path-style request independently using the published AWS example credentials.
    import hmac
    opts = dict(endpoint="https://s3.amazonaws.com", bucket="examplebucket", key="test.txt",
                access_key="AKIAIOSFODNN7EXAMPLE", secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
                region="us-east-1", expires=86400, now_dt=datetime(2013, 5, 24, tzinfo=timezone.utc))
    url = artifacts.presign_s3("GET", **opts)
    canonical = ("GET\n/examplebucket/test.txt\n"
                 "X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE%2F20130524%2Fus-east-1%2Fs3%2Faws4_request"
                 "&X-Amz-Date=20130524T000000Z&X-Amz-Expires=86400&X-Amz-SignedHeaders=host\n"
                 "host:s3.amazonaws.com\n\nhost\nUNSIGNED-PAYLOAD")
    key = b"AWS4wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    for value in (b"20130524", b"us-east-1", b"s3", b"aws4_request"):
        key = hmac.digest(key, value, "sha256")
    signed = "AWS4-HMAC-SHA256\n20130524T000000Z\n20130524/us-east-1/s3/aws4_request\n" + hashlib.sha256(canonical.encode()).hexdigest()
    assert parse_qs(urlsplit(url).query)["X-Amz-Signature"] == [hmac.new(key, signed.encode(), "sha256").hexdigest()]


def test_presign_normalizes_http_host():
    options = dict(bucket="bucket", key="key", access_key="a", secret_key="b",
                   now_dt=datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert artifacts.presign_s3("GET", endpoint="https://HOST:443", **options) == artifacts.presign_s3("GET", endpoint="https://host", **options)


@pytest.mark.parametrize("transport", ["drive", "s3", "hf"])
@pytest.mark.parametrize("tamper", [None, "transport", "path", "extra", "json"])
def test_manifest_binds_transport_and_location_before_download(tmp_path, transport, tamper):
    cfg = configure(tmp_path, transport)
    location = {"drive": {"drive_path": "kiln/job-1/adapter.tar"},
                "s3": {"object_key": "kiln/job-1/adapter.tar"},
                "hf": {"repo_id": "owner/private", "repo_path": "kiln/job-1/adapter.tar"}}[transport]
    info = {**digest(b"data"), "transport": transport, **location}
    files = {"adapter.tar": info, "results.json": digest(b"{}")}
    if tamper == "transport":
        info["transport"] = "sidecar"
    elif tamper == "path":
        info[next(k for k in location if k != "repo_id")] = "../other/adapter.tar"
    elif tamper == "extra":
        info["put_url"] = "https://secret?X-Amz-Signature=secret"
    elif tamper == "json":
        files["results.json"]["transport"] = transport
    if tamper:
        sidecar = SimpleNamespace(download_kiln=lambda *a, **kw: pytest.fail("download before validation"))
        with pytest.raises(RuntimeError):
            remote.collect(sidecar, "job-1", {"files": files}, tmp_path / "dest", lambda: None, artifact_config=cfg)
        assert not (tmp_path / "dest").exists()
    else:
        assert remote.validate_done("job-1", {"files": files}, remote.FILES, cfg) == files


def mock_http(monkeypatch, responder):
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(responder), **kw))


@pytest.mark.parametrize("transport", ["s3", "hf"])
@pytest.mark.parametrize("failure", [None, "hash", "short", "long", "http", "timeout"])
def test_http_collection_integrity_and_safe_errors(tmp_path, monkeypatch, caplog, transport, failure):
    cfg = configure(tmp_path, transport)
    raw = b"binary artifact"
    info = {**digest(raw), "transport": transport, "object_key": "kiln/job/adapter.tar",
            "repo_id": "owner/private", "repo_path": "kiln/job/adapter.tar"}
    seen = []

    async def respond(req):
        seen.append(req)
        if failure == "timeout":
            raise httpx.ReadTimeout("sensitive " + str(req.url))
        body = {"hash": b"x" * len(raw), "short": raw[:-1], "long": raw + b"x"}.get(failure, raw)
        return httpx.Response(403 if failure == "http" else 200, content=body)

    mock_http(monkeypatch, respond)
    caplog.set_level(logging.INFO, logger="httpx")
    dest = tmp_path / "adapter.tar"
    dest.write_bytes(b"previous")
    if failure:
        with pytest.raises(RuntimeError) as error:
            artifacts.collect(info, dest, cfg, lambda: None)
        assert "X-Amz-" not in str(error.value) and "test-hf-token" not in str(error.value)
        assert dest.read_bytes() == b"previous"
    else:
        artifacts.collect(info, dest, cfg, lambda: None)
        assert dest.read_bytes() == raw
    assert not list(tmp_path.glob("*.part"))
    assert "X-Amz-Signature" not in caplog.text and "test-secret" not in caplog.text and "test-hf-token" not in caplog.text
    if transport == "s3":
        assert "authorization" not in seen[0].headers and "X-Amz-Signature" in str(seen[0].url)
    else:
        assert seen[0].headers["authorization"] == "Bearer test-hf-token"


def test_hf_redirect_strips_token_and_rejects_http(tmp_path, monkeypatch):
    seen = []
    insecure = False

    def respond(req):
        seen.append(req)
        if req.url.host == "huggingface.co":
            return httpx.Response(302, headers={"Location": ("http" if insecure else "https") + "://cdn.example/weights"})
        assert "authorization" not in req.headers
        return httpx.Response(200, content=b"data")

    mock_http(monkeypatch, respond)
    cfg = configure(tmp_path, "hf")
    info = {**digest(b"data"), "transport": "hf", "repo_id": "owner/private", "repo_path": "kiln/job/adapter.tar"}
    artifacts.collect(info, tmp_path / "weights", cfg, lambda: None)
    assert len(seen) == 2 and (tmp_path / "weights").read_bytes() == b"data"
    insecure = True
    with pytest.raises(RuntimeError, match="HTTPS"):
        artifacts.collect(info, tmp_path / "weights", cfg, lambda: None)
    assert len(seen) == 3


@pytest.mark.parametrize("transport", ["s3", "hf"])
def test_stalled_http_cancellation_closes_stream(tmp_path, monkeypatch, transport):
    started, closed = [], []

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            started.append(True)
            yield b"x"
            await asyncio.Event().wait()

        async def aclose(self):
            closed.append(True)

    mock_http(monkeypatch, lambda req: httpx.Response(200, stream=Stream()))
    cfg = configure(tmp_path, transport)
    info = {**digest(b"xx"), "transport": transport, "object_key": "kiln/job/a",
            "repo_id": "owner/private", "repo_path": "kiln/job/a"}

    def check():
        if started:
            raise Cancelled()

    with pytest.raises(Cancelled):
        artifacts.collect(info, tmp_path / "weights", cfg, check)
    assert closed == [True] and not list(tmp_path.glob("*.part"))


@pytest.mark.parametrize("failure", [None, "exit", "cancel", "oversize"])
def test_rclone_copy_and_cancellation(tmp_path, monkeypatch, failure):
    calls = []

    class Process:
        returncode = None

        def __init__(self, args, **kw):
            calls.append(args)
            assert kw["stdout"] == subprocess.DEVNULL and kw["stderr"] == subprocess.DEVNULL
            assert args[4:] == ["--inplace", "--max-transfer", "5B", "--cutoff-mode", "HARD"]
            Path(args[3]).write_bytes(b"too much data" if failure == "oversize" else b"data")

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            if self.returncode is None:
                self.returncode = 1 if failure == "exit" else 0
            return self.returncode

        def kill(self):
            calls.append("killed")
            self.returncode = -9

    monkeypatch.setattr(subprocess, "Popen", Process)
    info = {**digest(b"data"), "transport": "drive", "drive_path": "kiln/job/adapter.tar"}

    def check():
        if failure == "cancel" and calls:
            raise Cancelled()

    if failure:
        with pytest.raises(Cancelled if failure == "cancel" else RuntimeError):
            artifacts.collect(info, tmp_path / "artifact", {"rclone_remote": "gdrive"}, check)
        assert not (tmp_path / "artifact").exists()
    else:
        artifacts.collect(info, tmp_path / "artifact", {"rclone_remote": "gdrive"}, check)
        assert (tmp_path / "artifact").read_bytes() == b"data"
    assert calls[0][:3] == ["rclone", "copyto", "gdrive:kiln/job/adapter.tar"]
    assert ("killed" in calls) is (failure in ("cancel", "oversize"))
    assert not list(tmp_path.glob("*.part"))


def test_stage_drive_requires_notebook_mount_and_copies_atomically(tmp_path):
    source = tmp_path / "adapter.tar"
    source.write_bytes(b"weights")
    root = tmp_path / "mount"
    spec = {"transport": "drive", "drive_prefix": "kiln"}
    with pytest.raises(RuntimeError, match="mount Drive in the Colab notebook"):
        artifacts.check_ready(spec, drive_root=root)
    with pytest.raises(RuntimeError, match="Artifact drive staging failed"):
        artifacts.stage(source, digest(b"weights"), spec, "job", drive_root=root)
    assert not root.exists()
    (root / "MyDrive").mkdir(parents=True)
    artifacts.check_ready(spec, drive_root=root)
    expected = {**digest(b"weights"), "transport": "drive", "drive_path": "kiln/job/adapter.tar"}
    for _ in range(2):
        assert artifacts.stage(source, digest(b"weights"), {"transport": "drive", "drive_prefix": "kiln"}, "job",
                               drive_root=root) == expected
    assert (root / "MyDrive/kiln/job/adapter.tar").read_bytes() == b"weights"
    assert not list(root.rglob("*.part"))


@pytest.mark.parametrize("failure", [False, True])
def test_stage_s3_streams_without_credentials_or_signed_metadata(tmp_path, monkeypatch, failure):
    import urllib.request
    source = tmp_path / "adapter.tar"
    source.write_bytes(b"weights")
    seen = []

    def urlopen(req, timeout):
        seen.append(req)
        assert req.method == "PUT" and req.headers["Content-length"] == "7"
        assert hasattr(req.data, "read") and req.data.read() == b"weights"
        if failure:
            raise RuntimeError("provider error https://host?X-Amz-Signature=private")
        from contextlib import nullcontext
        return nullcontext(SimpleNamespace(status=200))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    spec = {"transport": "s3", "put_url": "https://host/object?X-Amz-Signature=private", "object_key": "kiln/job/adapter.tar"}
    if failure:
        with pytest.raises(RuntimeError) as error:
            artifacts.stage(source, digest(b"weights"), spec, "job")
        assert "private" not in str(error.value)
    else:
        assert artifacts.stage(source, digest(b"weights"), spec, "job") == {
            **digest(b"weights"), "transport": "s3", "object_key": "kiln/job/adapter.tar"}
    assert len(seen) == 1


@pytest.mark.parametrize("private", [True, False])
def test_stage_hf_uses_environment_token_and_private_repo(tmp_path, monkeypatch, private):
    source = tmp_path / "adapter.tar"
    source.write_bytes(b"weights")
    calls = []

    class Api:
        def __init__(self, token):
            assert token == "runtime-token"

        def repo_info(self, repo, **kw):
            assert repo == "owner/private"
            return SimpleNamespace(private=private)

        def upload_file(self, **kw):
            calls.append(kw)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=Api))
    monkeypatch.setenv("HF_TOKEN", "runtime-token")
    spec = {"transport": "hf", "repo_id": "owner/private", "repo_path": "kiln/job/adapter.tar"}
    if not private:
        with pytest.raises(RuntimeError):
            artifacts.stage(source, digest(b"weights"), spec, "job")
        assert not calls
    else:
        assert artifacts.stage(source, digest(b"weights"), spec, "job") == {**digest(b"weights"), **spec}
        assert calls == [{"path_or_fileobj": str(source), "path_in_repo": spec["repo_path"], "repo_id": spec["repo_id"], "repo_type": "model"}]


@pytest.mark.parametrize("runtime", ["train", "export"])
@pytest.mark.parametrize("transport", ["drive", "s3", "hf"])
@pytest.mark.parametrize("failure", [False, True])
def test_runtime_stages_only_binary_and_marks_done_last(script, export_script, job, tmp_path, monkeypatch, runtime, transport, failure):
    monkeypatch.setitem(sys.modules, "kiln_artifacts", artifacts)
    if transport == "drive":
        (tmp_path / "mount/MyDrive").mkdir(parents=True)
        check_ready = artifacts.check_ready
        monkeypatch.setattr(artifacts, "check_ready", lambda spec: check_ready(spec, drive_root=tmp_path / "mount"))
    name = "adapter.tar" if runtime == "train" else "model-q4_k_m.gguf"
    cfg = configure(tmp_path, transport)
    job["artifact_upload"] = artifacts.upload_spec(cfg, "run", name)
    job["job_id"] = "run"
    calls = []

    def stage(path, info, spec, job_id, *, hf_token):
        assert path.name == name and job_id == "run" and spec == job["artifact_upload"]
        assert info == digest(path.read_bytes())
        assert not (path.parent / "done.json").exists()
        calls.append(path)
        if failure:
            raise RuntimeError("staging failed")
        return {**info, "transport": transport, "object_key": "location"}

    monkeypatch.setattr(artifacts, "stage", stage)
    if runtime == "train":
        script.run(job, Backend(job["out"]), job["out"])
    else:
        job.update(quant="q4_k_m", adapter=uploaded_adapter(tmp_path))

        def export_gguf(model, adapter, work, quant, dest):
            dest.write_bytes(b"GGUF")
            return dest

        backend = SimpleNamespace(gpu=lambda: "A100", install=lambda: None, export_gguf=export_gguf)
        export_script.run(job, backend, job["out"])
    assert len(calls) == 1
    if failure:
        assert not (Path(job["out"]) / "done.json").exists()
        assert read(job["out"], "error.json")["phase"] == "upload"
    else:
        files = read(job["out"], "done.json")["files"]
        small = "results.json" if runtime == "train" else "export.json"
        assert set(files[small]) == {"bytes", "sha256"}
        assert files[name]["transport"] == transport and "put_url" not in files[name]


def test_runtime_token_is_consumed_and_removed(tmp_path, monkeypatch):
    path = tmp_path / "hf.token"
    path.write_text("transient-token")
    monkeypatch.setenv("HF_TOKEN", "old")
    assert artifacts.load_runtime_token(tmp_path) == "transient-token"
    import os
    assert os.environ["HF_TOKEN"] == "old" and not path.exists()


@pytest.mark.parametrize("value", [1, 43200, 604800])
@pytest.mark.parametrize("source", ["json", "env"])
def test_upload_expiry_override_and_download_default(tmp_path, monkeypatch, value, source):
    cfg = configure(tmp_path, "s3")
    assert cfg["upload_expires"] == 43200
    default = artifacts.upload_spec(cfg, "job", "adapter.tar")
    assert parse_qs(urlsplit(default["put_url"]).query)["X-Amz-Expires"] == ["43200"]
    if source == "env":
        monkeypatch.setenv("WORLD_MAKER_S3_UPLOAD_EXPIRES", str(value))
    else:
        path = tmp_path / "s3.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "upload_expires": value}))
    cfg = artifacts.resolve(tmp_path, "s3")
    assert cfg["upload_expires"] == value
    spec = artifacts.upload_spec(cfg, "job", "adapter.tar")
    assert parse_qs(urlsplit(spec["put_url"]).query)["X-Amz-Expires"] == [str(value)]
    assert parse_qs(urlsplit(artifacts._s3_url("GET", spec["object_key"], cfg)).query)["X-Amz-Expires"] == ["3600"]


@pytest.mark.parametrize("value", [0, 604801, True, 1.5, None, "secret-invalid", "", "1.5"])
@pytest.mark.parametrize("source", ["json", "env"])
def test_invalid_upload_expiry_is_sanitized(tmp_path, monkeypatch, value, source):
    configure(tmp_path, "s3")
    if source == "env":
        monkeypatch.setenv("WORLD_MAKER_S3_UPLOAD_EXPIRES", str(value))
    else:
        path = tmp_path / "s3.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), "upload_expires": value}))
    with pytest.raises(ValueError, match="upload_expires") as error:
        artifacts.resolve(tmp_path, "s3")
    assert "secret-invalid" not in str(error.value)


@pytest.mark.parametrize("method,extra", [("POST", {"uploads": ""}),
    ("PUT", {"partNumber": "2", "uploadId": "a+/= &"}), ("DELETE", {"uploadId": "a+/= &"})])
def test_multipart_signature_canonical_query(method, extra):
    import hmac
    from urllib.parse import quote, urlencode
    url = artifacts.presign_s3(method, endpoint="https://objects.example", bucket="bucket", key="weights.gguf",
                              access_key="access", secret_key="secret", extra_query=extra,
                              now_dt=datetime(2026, 1, 2, tzinfo=timezone.utc))
    query = parse_qs(urlsplit(url).query, keep_blank_values=True)
    for key, value in extra.items():
        assert query[key] == [value]
    signature = query.pop("X-Amz-Signature")[0]
    canonical_query = urlencode(sorted((key, val[0]) for key, val in query.items()), quote_via=quote, safe="-_.~")
    assert urlsplit(url).query == canonical_query + "&X-Amz-Signature=" + signature
    canonical = f"{method}\n/bucket/weights.gguf\n{canonical_query}\nhost:objects.example\n\nhost\nUNSIGNED-PAYLOAD"
    signing = b"AWS4secret"
    for part in (b"20260102", b"auto", b"s3", b"aws4_request"):
        signing = hmac.digest(signing, part, "sha256")
    string = "AWS4-HMAC-SHA256\n20260102T000000Z\n20260102/auto/s3/aws4_request\n" + hashlib.sha256(canonical.encode()).hexdigest()
    assert signature == hmac.new(signing, string.encode(), "sha256").hexdigest()


@pytest.mark.parametrize("failure", [None, "http", "xml", "missing", "empty", "timeout"])
def test_create_multipart_and_spec(tmp_path, monkeypatch, caplog, failure):
    cfg = configure(tmp_path, "s3")
    cfg["upload_expires"] = 12345
    real = httpx.Client
    seen = []

    def respond(req):
        seen.append(req)
        assert req.method == "POST" and req.url.params["uploads"] == ""
        if failure == "timeout":
            raise httpx.ReadTimeout(str(req.url))
        body = {"xml": "invalid", "missing": "<Result/>", "empty": "<Result><UploadId/></Result>"}.get(
            failure, '<InitiateMultipartUploadResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><UploadId>a+/=&amp;</UploadId></InitiateMultipartUploadResult>')
        return httpx.Response(403 if failure == "http" else 200, text=body)

    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(respond), **kw))
    caplog.set_level(logging.DEBUG, logger="httpx")
    if failure:
        with pytest.raises(RuntimeError) as error:
            artifacts.upload_spec(cfg, "job", "weights.gguf", multipart=True)
        assert "X-Amz-" not in str(error.value)
    else:
        spec = artifacts.upload_spec(cfg, "job", "weights.gguf", multipart=True)
        assert set(spec) == {"transport", "object_key", "multipart"}
        mp = spec["multipart"]
        assert mp["upload_id"] == "a+/=&" and mp["part_size"] == 128 * 1024 * 1024
        assert len(mp["part_urls"]) == 600
        for n, url in enumerate(mp["part_urls"], 1):
            query = parse_qs(urlsplit(url).query)
            assert query["partNumber"] == [str(n)] and query["uploadId"] == ["a+/=&"]
            assert query["X-Amz-Expires"] == ["12345"]
        for key in ("complete_url", "abort_url"):
            query = parse_qs(urlsplit(mp[key]).query)
            assert query["uploadId"] == ["a+/=&"] and query["X-Amz-Expires"] == ["12345"]
        assert "test-secret" not in str(spec)
    assert len(seen) == 1 and "X-Amz-" not in caplog.text


@pytest.mark.parametrize("status", [200, 204, 404, 403, 500, "timeout"])
def test_abort_multipart_status_and_redaction(tmp_path, monkeypatch, caplog, status):
    cfg = configure(tmp_path, "s3")
    real = httpx.Client

    def respond(req):
        assert req.method == "DELETE" and req.url.params["uploadId"] == "private-id"
        if status == "timeout":
            raise httpx.ReadTimeout(str(req.url))
        return httpx.Response(status)

    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(respond), **kw))
    caplog.set_level(logging.DEBUG, logger="httpx")
    if status in (200, 204, 404):
        artifacts.abort_s3_multipart(cfg, "kiln/job/a", "private-id")
    else:
        with pytest.raises(RuntimeError) as error:
            artifacts.abort_s3_multipart(cfg, "kiln/job/a", "private-id")
        assert "X-Amz-" not in str(error.value) and "private-id" not in str(error.value)
    assert "X-Amz-" not in caplog.text


def multipart_spec():
    return {"transport": "s3", "object_key": "kiln/job/weights.gguf", "multipart": {
        "upload_id": "id", "part_size": 4,
        "part_urls": [f"https://host/part/{n}?X-Amz-Signature=private" for n in range(3)],
        "complete_url": "https://host/complete?X-Amz-Signature=private",
        "abort_url": "https://host/abort?X-Amz-Signature=private"}}


@pytest.mark.parametrize("raw", [b"", b"abcd", b"abcdefghi"])
def test_stage_multipart_streams_exact_slices_and_completion_xml(tmp_path, monkeypatch, raw):
    from contextlib import nullcontext
    from xml.etree import ElementTree as ET
    import urllib.request
    source = tmp_path / "weights.gguf"
    source.write_bytes(raw)
    parts, requests = [], []
    monkeypatch.setattr(artifacts, "CHUNK", 2)

    def urlopen(req, timeout):
        requests.append(req)
        if req.method == "PUT":
            assert not isinstance(req.data, bytes)
            chunks = list(iter(lambda: req.data.read(1024), b""))
            assert all(len(c) <= 2 for c in chunks)
            part = b"".join(chunks)
            assert len(part) == int(req.get_header("Content-length"))
            parts.append(part)
            return nullcontext(SimpleNamespace(status=200, headers={"ETag": f'"etag&{len(parts)}"'}))
        assert req.method == "POST"
        assert req.get_header("Content-type") == "application/xml"
        assert int(req.get_header("Content-length")) == len(req.data)
        tree = ET.fromstring(req.data)
        assert tree.tag == "CompleteMultipartUpload"
        assert [(p.findtext("PartNumber"), p.findtext("ETag")) for p in tree] == [
            (str(n), f'"etag&{n}"') for n in range(1, len(parts) + 1)]
        return nullcontext(SimpleNamespace(status=200, read=lambda: b'<CompleteMultipartUploadResult xmlns="urn:s3"/>'))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    spec = multipart_spec()
    assert artifacts.stage(source, digest(raw), spec, "job") == {
        **digest(raw), "transport": "s3", "object_key": spec["object_key"]}
    assert parts == ([raw[i:i + 4] for i in range(0, len(raw), 4)] or [b""])
    assert len(requests) == len(parts) + 1


@pytest.mark.parametrize("failure", ["part_http", "part_exception", "etag", "complete_http", "error_xml",
    "namespaced_error", "invalid_xml", "too_many", "part_http_url", "complete_http_url", "abort_http_url", "abort_failure"])
def test_stage_multipart_failures_abort_and_sanitize(tmp_path, monkeypatch, failure):
    from contextlib import nullcontext
    import urllib.request
    source = tmp_path / "weights.gguf"
    source.write_bytes(b"abcdefghi")
    spec = multipart_spec()
    mp = spec["multipart"]
    if failure == "too_many":
        mp["part_urls"] = mp["part_urls"][:1]
    elif failure == "part_http_url":
        mp["part_urls"][2] = "http://host/private"
    elif failure in ("complete_http_url", "abort_http_url"):
        mp[failure.replace("_http", "")] = "http://host/private"
    calls = []

    def urlopen(req, timeout):
        assert urlsplit(req.full_url).scheme == "https"
        calls.append(req.method)
        if req.method == "DELETE":
            if failure == "abort_failure":
                raise RuntimeError("private signed URL")
            return nullcontext(SimpleNamespace(status=204))
        if req.method == "PUT":
            if failure in ("part_exception", "abort_failure"):
                raise RuntimeError("private signed URL")
            return nullcontext(SimpleNamespace(status=403 if failure == "part_http" else 200,
                                              headers={} if failure == "etag" else {"ETag": '"tag"'}))
        body = {"error_xml": b"<Error><Message>private</Message></Error>",
                "namespaced_error": b'<Error xmlns="urn:s3"/>', "invalid_xml": b"private invalid"}.get(failure, b"<Result/>")
        return nullcontext(SimpleNamespace(status=500 if failure == "complete_http" else 200, read=lambda: body))

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(RuntimeError, match="^Artifact s3 staging failed$"):
        artifacts.stage(source, digest(source.read_bytes()), spec, "job")
    if failure == "abort_http_url":
        assert calls == []
    else:
        assert calls[-1] == "DELETE"
    if failure in ("too_many", "part_http_url", "complete_http_url"):
        assert calls == ["DELETE"]


def test_single_put_rejects_large_artifact_before_open(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: pytest.fail("oversized upload"))
    monkeypatch.setattr(Path, "open", lambda *a, **kw: pytest.fail("oversized file opened"))
    assert artifacts.S3_SINGLE_PUT_LIMIT == 5 * 1024**3
    with pytest.raises(RuntimeError, match="Artifact s3 staging failed"):
        artifacts.stage(tmp_path / "large.gguf", {"bytes": 5 * 1024**3 + 1},
                        {"transport": "s3", "put_url": "https://host/object", "object_key": "kiln/job/large.gguf"}, "job")


@pytest.mark.parametrize("prefix", ["../escape", "/absolute", "a/../../escape", "a\\..\\escape"])
def test_drive_readiness_rejects_escaping_prefix(tmp_path, prefix):
    (tmp_path / "MyDrive").mkdir()
    with pytest.raises(ValueError):
        artifacts.check_ready({"transport": "drive", "drive_prefix": prefix}, drive_root=tmp_path)


@pytest.mark.parametrize("mount_requested", [False, True])
@pytest.mark.parametrize("already_mounted", [False, True])
def test_notebook_mount_and_sidecar_status(tmp_path, monkeypatch, mount_requested, already_mounted):
    import importlib.util
    root = tmp_path / "custom-drive"
    monkeypatch.setenv("WM_DRIVE_ROOT", str(root))
    monkeypatch.setenv("WM_MOUNT_DRIVE", "1" if mount_requested else "0")
    spec = importlib.util.spec_from_file_location("notebook_runtime", Path(__file__).resolve().parents[1] / "colab/runtime.py")
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    if already_mounted:
        (root / "MyDrive").mkdir(parents=True)
    monkeypatch.setattr(runtime, "ROOT", tmp_path)
    monkeypatch.setattr(runtime, "COMFY", tmp_path / "ComfyUI")
    for name, value in (("llms", []), ("gpu", {}), ("comfy_alive", False), ("_ram", {})):
        monkeypatch.setattr(runtime, name, lambda value=value: value)
    assert runtime.status()["drive_mounted"] is already_mounted
    mounted, started = [], []

    def mount(where):
        assert not started
        mounted.append(where)
        (Path(where) / "MyDrive").mkdir(parents=True)

    monkeypatch.setitem(sys.modules, "google.colab", SimpleNamespace(drive=SimpleNamespace(mount=mount)))
    monkeypatch.setattr(runtime, "check_gpu", lambda gpu: {"name": "A100"})
    monkeypatch.setattr(runtime, "start_tailscale", lambda *a: "127.0.0.1")
    monkeypatch.setattr(runtime, "secret", lambda *a, **kw: None)
    monkeypatch.setattr(runtime, "install_comfyui", lambda: None)
    monkeypatch.setattr(runtime, "sidecar_token", lambda: "token")
    monkeypatch.setattr(runtime, "start_sidecar", lambda token: started.append(True))
    monkeypatch.setattr(runtime, "start_heartbeat", lambda: None)
    runtime.up()
    assert mounted == ([str(root)] if mount_requested and not already_mounted else [])
    assert runtime.status()["drive_mounted"] is (already_mounted or mount_requested)


def test_artifacts_imports_without_site_packages():
    result = subprocess.run([sys.executable, "-I", "-S", artifacts.__file__], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_artifact_token_preserves_gated_model_token(script, job, tmp_path, monkeypatch):
    import os
    monkeypatch.setenv("HF_TOKEN", "gated-model-token")
    monkeypatch.setitem(sys.modules, "kiln_artifacts", artifacts)
    out = Path(job["out"])
    out.mkdir()
    (out / "hf.token").write_text("artifact-only-token")
    job["artifact_upload"] = {"transport": "hf", "repo_id": "owner/private", "repo_path": "kiln/run/adapter.tar"}
    calls = []

    class HfApi:
        def __init__(self, token):
            assert token == "artifact-only-token"
            assert os.environ["HF_TOKEN"] == "gated-model-token"

        def repo_info(self, *args, **kw):
            return SimpleNamespace(private=True)

        def upload_file(self, **kw):
            calls.append(kw)

    class GatedBackend(Backend):
        def load(self, model, settings):
            assert os.environ["HF_TOKEN"] == "gated-model-token"
            assert not (out / "hf.token").exists()
            return super().load(model, settings)

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=HfApi))
    script.run(job, GatedBackend(out), out)
    assert (out / "done.json").exists() and len(calls) == 1
