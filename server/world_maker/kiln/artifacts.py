"""Artifact staging and verified collection. Also uploaded to Colab as kiln_artifacts.

Only stdlib imports at module load; server-only HTTP imports are lazy.
Configuration and signed URLs are runtime values, never job conditions.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from xml.etree import ElementTree as ET

TRANSPORTS = ("sidecar", "drive", "s3", "hf")
CHUNK = 1024 * 1024
S3_SINGLE_PUT_LIMIT = 5 * 1024 * 1024 * 1024
S3_MULTIPART_PART_SIZE = 128 * 1024 * 1024
S3_MULTIPART_MAX_PARTS = 600
S3_UPLOAD_EXPIRES = 43200
S3_DOWNLOAD_EXPIRES = 3600


def _relative(value):
    if (not isinstance(value, str) or not value
            or any(c in value for c in "\\:%?#")
            or any(ord(c) < 32 for c in value)
            or any(part in ("", ".", "..") for part in value.split("/"))):
        raise ValueError("Artifact path must be a safe relative path")
    return value


def _https(endpoint):
    try:
        parsed = urlsplit(endpoint)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or any(c.isspace() for c in endpoint)):
            raise ValueError
        _ = parsed.port  # urllib raises ValueError for a malformed or out-of-range port
        return parsed
    except (ValueError, TypeError):
        raise ValueError("Artifact endpoint must be an HTTPS URL without credentials or query") from None


def presign_s3(method, *, endpoint, bucket, key, access_key, secret_key,
               region="auto", expires=S3_DOWNLOAD_EXPIRES, now_dt=None,
               extra_query: dict[str, str] | None = None):
    """Path-style S3 SigV4 URL; the payload is streamed as UNSIGNED-PAYLOAD."""
    parsed = _https(endpoint)
    if method not in ("PUT", "GET", "POST", "DELETE") or type(expires) is not int or not 1 <= expires <= 604800:
        raise ValueError("S3 presigning requires PUT/GET/POST/DELETE and expires in 1..604800")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", bucket or ""):
        raise ValueError("Invalid S3 bucket")
    if not all(isinstance(v, str) and v for v in (key, access_key, secret_key, region)):
        raise ValueError("Missing S3 signing configuration")
    host = parsed.hostname.lower()
    if ":" in host:
        host = "[" + host + "]"
    if parsed.port not in (None, 443):
        host += ":" + str(parsed.port)
    moment = now_dt or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    moment = moment.astimezone(timezone.utc)
    date, stamp = moment.strftime("%Y%m%d"), moment.strftime("%Y%m%dT%H%M%SZ")
    scope = f"{date}/{region}/s3/aws4_request"
    path = quote(unquote(parsed.path).rstrip("/") + "/" + bucket + "/" + key, safe="/-_.~")
    query = urlencode(sorted({
        **(extra_query or {}),
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": access_key + "/" + scope,
        "X-Amz-Date": stamp, "X-Amz-Expires": str(expires), "X-Amz-SignedHeaders": "host",
    }.items()), quote_via=quote, safe="-_.~")
    canonical = "\n".join((method, path, query, f"host:{host}\n", "host", "UNSIGNED-PAYLOAD"))
    to_sign = "\n".join(("AWS4-HMAC-SHA256", stamp, scope,
                          hashlib.sha256(canonical.encode()).hexdigest()))
    signing_key = ("AWS4" + secret_key).encode()
    for part in (date, region, "s3", "aws4_request"):
        signing_key = hmac.new(signing_key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(signing_key, to_sign.encode(), hashlib.sha256).hexdigest()
    return urlunsplit((parsed.scheme, host, path, query + "&X-Amz-Signature=" + signature, ""))


def resolve(home, transport="sidecar"):
    """Read local secrets. Call before admission and again before GPU work."""
    if not isinstance(transport, str) or transport not in TRANSPORTS:
        raise ValueError("transport must be sidecar, drive, s3 or hf")
    if transport == "sidecar":
        return {"transport": transport}
    home = Path(home)
    filename = {"drive": "drive.json", "s3": "s3.json", "hf": "hf_artifacts.json"}[transport]
    try:
        path = home / filename
        data = json.loads(path.read_text("utf-8-sig")) if path.exists() else {}
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        raise ValueError(f"Cannot read artifact configuration: {filename}") from None

    def value(key, env, default=""):
        result = os.environ.get(env) or data.get(key, default)
        if not isinstance(result, str):
            raise ValueError(f"Artifact configuration {key} must be a string")
        return result.strip()

    cfg = {"transport": transport}
    if transport == "s3":
        for key in ("endpoint", "bucket", "access_key", "secret_key", "region", "prefix"):
            cfg[key] = value(key, "WORLD_MAKER_S3_" + key.upper(),
                             {"region": "auto", "prefix": "world-maker/kiln"}.get(key, ""))
        if not all(cfg[k] for k in ("endpoint", "bucket", "access_key", "secret_key")):
            raise ValueError("s3 requires endpoint, bucket, access_key and secret_key")
        _https(cfg["endpoint"])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", cfg["bucket"]):
            raise ValueError("Invalid S3 bucket")
        if not re.fullmatch(r"[A-Za-z0-9-]+", cfg["region"]):
            raise ValueError("Invalid S3 region")
        _relative(cfg["prefix"])
        expires = os.environ.get("WORLD_MAKER_S3_UPLOAD_EXPIRES", data.get("upload_expires", S3_UPLOAD_EXPIRES))
        try:
            if type(expires) not in (int, str):
                raise ValueError
            expires = int(expires)
            if not 1 <= expires <= 604800:
                raise ValueError
        except ValueError:
            raise ValueError("S3 upload_expires must be an integer in 1..604800") from None
        cfg["upload_expires"] = expires
    elif transport == "drive":
        cfg["drive_root"] = value("drive_root", "WORLD_MAKER_DRIVE_ROOT")
        cfg["drive_prefix"] = _relative(value("drive_prefix", "WORLD_MAKER_DRIVE_PREFIX", "world-maker/kiln"))
        cfg["rclone_remote"] = value("rclone_remote", "WORLD_MAKER_RCLONE_REMOTE")
        if not cfg["drive_root"] and not cfg["rclone_remote"]:
            raise ValueError("drive requires drive_root or rclone_remote")
        if cfg["drive_root"] and not Path(cfg["drive_root"]).is_dir():
            raise ValueError("drive_root must be an existing local Drive directory")
        if cfg["rclone_remote"] and not re.fullmatch(r"[A-Za-z0-9_-]+", cfg["rclone_remote"]):
            raise ValueError("rclone_remote must be a configured remote name without a colon")
        if not cfg["drive_root"] and shutil.which("rclone") is None:
            raise ValueError("drive rclone fallback requires rclone on PATH")
    else:
        cfg["repo_id"] = value("repo_id", "WORLD_MAKER_HF_ARTIFACT_REPO")
        cfg["prefix"] = _relative(value("prefix", "WORLD_MAKER_HF_ARTIFACT_PREFIX", "kiln"))
        if not re.fullmatch(r"[\w-]+/[\w.-]+", cfg["repo_id"], flags=re.ASCII):
            raise ValueError("hf requires repo_id in owner/repository form")
        token = os.environ.get("WORLD_MAKER_HF_TOKEN") or os.environ.get("HF_TOKEN")
        if not token:
            try:
                token = (home / "hf.key").read_text("utf-8-sig").strip()
            except OSError:
                raise ValueError("hf requires WORLD_MAKER_HF_TOKEN, HF_TOKEN or hf.key") from None
        if not token.strip():
            raise ValueError("HF artifact token is empty")
        cfg["hf_token"] = token.strip()
    return cfg


def upload_spec(cfg, job_id, name, *, multipart=False):
    """Create transient job.json instructions immediately before upload."""
    transport = cfg["transport"]
    if transport == "sidecar":
        return {"transport": transport}
    suffix = _relative(job_id) + "/" + _relative(name)
    if transport == "drive":
        return {"transport": transport, "drive_prefix": cfg["drive_prefix"]}
    key = cfg["prefix"] + "/" + suffix
    if transport == "hf":
        return {"transport": transport, "repo_id": cfg["repo_id"], "repo_path": key}
    expires = cfg.get("upload_expires", S3_UPLOAD_EXPIRES)
    if multipart:
        upload_id = create_s3_multipart(cfg, key)
        return {"transport": "s3", "object_key": key, "multipart": {
            "upload_id": upload_id,
            "part_size": S3_MULTIPART_PART_SIZE,
            "part_urls": [_s3_url("PUT", key, cfg, expires=expires,
                                  extra_query={"partNumber": str(i), "uploadId": upload_id})
                          for i in range(1, S3_MULTIPART_MAX_PARTS + 1)],
            "complete_url": _s3_url("POST", key, cfg, expires=expires, extra_query={"uploadId": upload_id}),
            "abort_url": _s3_url("DELETE", key, cfg, expires=expires, extra_query={"uploadId": upload_id}),
        }}
    return {"transport": transport, "object_key": key,
            "put_url": _s3_url("PUT", key, cfg, expires=expires)}


def _s3_url(method, key, cfg, *, expires=S3_DOWNLOAD_EXPIRES, extra_query=None):
    return presign_s3(method, key=key, expires=expires, extra_query=extra_query, **{k: cfg[k] for k in
                      ("endpoint", "bucket", "access_key", "secret_key", "region")})


def create_s3_multipart(cfg, key):
    import httpx

    _protect_http_logs()
    try:
        url = _s3_url("POST", key, cfg, extra_query={"uploads": ""})
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.post(url)
        if not 200 <= response.status_code < 300:
            raise RuntimeError("S3 multipart initiation failed")
        upload_id = ET.fromstring(response.content).findtext("{*}UploadId")
        if not upload_id or not upload_id.strip():
            raise RuntimeError("S3 multipart UploadId missing")
        return upload_id
    except Exception:
        raise RuntimeError("Artifact s3 multipart initiation failed") from None


def abort_s3_multipart(cfg, key, upload_id):
    import httpx

    _protect_http_logs()
    try:
        url = _s3_url("DELETE", key, cfg, extra_query={"uploadId": upload_id})
        with httpx.Client(timeout=30, follow_redirects=False) as client:
            response = client.delete(url)
        if not (200 <= response.status_code < 300 or response.status_code == 404):
            raise RuntimeError("S3 multipart abort failed")
    except Exception:
        raise RuntimeError("Artifact s3 multipart abort failed") from None


def validate_info(info, cfg, job_id, name):
    """Validate untrusted done metadata before persisting or using any path."""
    transport = cfg["transport"] if name.endswith((".tar", ".gguf")) else "sidecar"
    if not isinstance(info, dict) or info.get("transport", "sidecar") != transport:
        raise RuntimeError("Artifact transport mismatch")
    expected = {}
    if transport != "sidecar":
        suffix = _relative(job_id) + "/" + _relative(name)
        if transport == "drive":
            expected = {"drive_path": cfg["drive_prefix"] + "/" + suffix}
        elif transport == "s3":
            expected = {"object_key": cfg["prefix"] + "/" + suffix}
        else:
            expected = {"repo_id": cfg["repo_id"], "repo_path": cfg["prefix"] + "/" + suffix}
    if (set(info) - {"sha256", "bytes", "transport"} != set(expected)
            or any(info.get(k) != v for k, v in expected.items())):
        raise RuntimeError("Unexpected artifact location or metadata")


def load_runtime_token(out):
    """The token is sent separately from job.json and consumed before ML work."""
    path = Path(out) / "hf.token"
    if path.exists():
        try:
            return path.read_text("utf-8")
        finally:
            path.unlink(missing_ok=True)


def check_ready(spec, *, drive_root="/content/drive"):
    if spec.get("transport") == "drive":
        root = Path(drive_root) / "MyDrive"
        if not root.is_dir():
            raise RuntimeError(f"Google Drive is not mounted at {root.as_posix()}; "
                               "mount Drive in the Colab notebook before starting the job")
        _under(root, spec["drive_prefix"])


class _FileSlice:
    """Bound each HTTP read and stop exactly at the current part boundary."""

    def __init__(self, stream, length):
        self.stream, self.remaining = stream, length

    def read(self, size=-1):
        length = min(self.remaining, CHUNK, size if size >= 0 else CHUNK)
        data = self.stream.read(length)
        if length and not data:
            raise RuntimeError("Artifact ended before the declared size")
        self.remaining -= len(data)
        return data


def _stage_s3_multipart(path, size, multipart):
    from urllib.request import Request, urlopen

    part_size = multipart["part_size"]
    if type(part_size) is not int or part_size <= 0:
        raise ValueError("Invalid S3 part size")
    needed = max(1, (size + part_size - 1) // part_size)
    urls = multipart["part_urls"]
    if needed > len(urls):
        raise ValueError("Too many S3 multipart parts")
    for url in [multipart["complete_url"], multipart["abort_url"], *urls[:needed]]:
        if urlsplit(url).scheme != "https":
            raise ValueError("S3 multipart requires HTTPS")
    complete = ET.Element("CompleteMultipartUpload")
    with path.open("rb") as stream:
        for idx in range(needed):
            length = min(part_size, size - idx * part_size)
            request = Request(urls[idx], data=_FileSlice(stream, length), method="PUT",
                              headers={"Content-Length": str(length), "Content-Type": "application/octet-stream"})
            with urlopen(request, timeout=600) as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError("S3 part upload failed")
                etag = response.headers.get("ETag")
                if not etag:
                    raise RuntimeError("S3 part ETag missing")
            part = ET.SubElement(complete, "Part")
            ET.SubElement(part, "PartNumber").text = str(idx + 1)
            ET.SubElement(part, "ETag").text = etag
    body = ET.tostring(complete, encoding="utf-8")
    request = Request(multipart["complete_url"], data=body, method="POST",
                      headers={"Content-Type": "application/xml", "Content-Length": str(len(body))})
    with urlopen(request, timeout=600) as response:
        if not 200 <= response.status < 300 or ET.fromstring(response.read()).tag.endswith("Error"):
            raise RuntimeError("S3 multipart completion failed")


def stage(path, info, spec, job_id, *, hf_token=None, drive_mount=None, drive_root="/content/drive"):
    """Colab primary-artifact upload. Never return URLs or credentials."""
    transport = spec.get("transport", "sidecar")
    if transport == "sidecar":
        return info
    path = Path(path)
    s3_completed = False
    try:
        if transport == "drive":
            check_ready(spec, drive_root=drive_root)
            relative = _relative(spec["drive_prefix"] + "/" + job_id + "/" + path.name)
            root = Path(drive_root)
            target = _under(root / "MyDrive", relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".part")
            try:
                shutil.copyfile(path, partial)
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
            location = {"drive_path": relative}
        elif transport == "s3":
            from urllib.request import Request, urlopen
            location = {"object_key": _relative(spec["object_key"])}
            if "multipart" in spec:
                _stage_s3_multipart(path, info["bytes"], spec["multipart"])
            else:
                if info["bytes"] > S3_SINGLE_PUT_LIMIT:
                    raise ValueError("S3 single PUT size limit exceeded")
                # urllib streams the file object; Content-Length avoids chunked PUT.
                url = spec["put_url"]
                if urlsplit(url).scheme != "https":
                    raise ValueError("S3 PUT requires HTTPS")
                with path.open("rb") as stream:
                    request = Request(url, data=stream, method="PUT",
                                      headers={"Content-Length": str(info["bytes"]),
                                               "Content-Type": "application/octet-stream"})
                    with urlopen(request, timeout=600) as response:
                        if not 200 <= response.status < 300:
                            raise RuntimeError("S3 PUT failed")
            s3_completed = True
        elif transport == "hf":
            from huggingface_hub import HfApi
            _protect_http_logs()
            api = HfApi(token=hf_token or os.environ["HF_TOKEN"])
            # A mistaken public repo must not expose a private training artifact.
            if not api.repo_info(spec["repo_id"], repo_type="model").private:
                raise ValueError("HF artifact repository must be private")
            api.upload_file(path_or_fileobj=str(path), path_in_repo=_relative(spec["repo_path"]),
                            repo_id=spec["repo_id"], repo_type="model")
            location = {"repo_id": spec["repo_id"], "repo_path": spec["repo_path"]}
        else:
            raise ValueError("Unknown artifact transport")
    except Exception:
        # Provider exceptions can contain signed URLs or Authorization headers.
        raise RuntimeError(f"Artifact {transport} staging failed") from None
    finally:
        if transport == "s3" and "multipart" in spec and not s3_completed:
            try:
                from urllib.request import Request, urlopen
                url = spec["multipart"]["abort_url"]
                if urlsplit(url).scheme == "https":
                    with urlopen(Request(url, method="DELETE"), timeout=30):
                        pass
            except Exception:
                pass
    return {**info, "transport": transport, **location}


def _under(root, relative):
    root = Path(root).resolve()
    path = (root / _relative(relative)).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Artifact path escapes Drive root")
    return path


class _SignedURLFilter(logging.Filter):
    def filter(self, record):
        if "X-Amz-" in record.getMessage():
            record.msg, record.args = "Artifact HTTP request (signed URL redacted)", ()
        return True


def _protect_http_logs():
    for name in ("httpx", "httpcore.http11", "httpcore.http2", "httpcore.connection"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, _SignedURLFilter) for f in logger.filters):
            logger.addFilter(_SignedURLFilter())


def _download(url, partial, info, check, token=None):
    import httpx

    _protect_http_logs()

    async def transfer():
        current = url
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            for _ in range(6):
                parsed = urlsplit(current)
                if parsed.scheme != "https" or parsed.username or parsed.password:
                    raise RuntimeError("Artifact download requires HTTPS")
                headers = {"Accept-Encoding": "identity"}
                if token and parsed.netloc == "huggingface.co":
                    headers["Authorization"] = "Bearer " + token
                async with client.stream("GET", current, headers=headers) as response:
                    if token and response.is_redirect and response.headers.get("location"):
                        current = urljoin(current, response.headers["location"])
                        continue
                    if response.status_code != 200:
                        raise RuntimeError(f"Artifact download HTTP {response.status_code}")
                    count = 0
                    with partial.open("wb") as output:
                        async for chunk in response.aiter_bytes(CHUNK):
                            check()
                            count += len(chunk)
                            if count > info["bytes"]:
                                raise RuntimeError("Artifact size exceeds manifest")
                            output.write(chunk)
                    return
            raise RuntimeError("Too many artifact redirects")

    async def interruptible():
        task = asyncio.create_task(transfer())
        try:
            while not task.done():
                check()
                await asyncio.wait({task}, timeout=0.1)
            return await task
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    try:
        asyncio.run(interruptible())
    except (httpx.HTTPError, httpx.InvalidURL):
        raise RuntimeError("Artifact HTTP transfer failed") from None


def collect(info, dest, cfg, check):
    """Download to .part, check bytes and SHA-256, then atomically publish."""
    dest = Path(dest)
    partial = dest.with_suffix(dest.suffix + ".part")
    transport = info["transport"]
    try:
        check()
        if transport == "drive":
            relative = _relative(info["drive_path"])
            if cfg.get("drive_root"):
                with _under(cfg["drive_root"], relative).open("rb") as source, partial.open("wb") as output:
                    count = 0
                    for chunk in iter(lambda: source.read(CHUNK), b""):
                        check()
                        count += len(chunk)
                        if count > info["bytes"]:
                            raise RuntimeError("Artifact size exceeds manifest")
                        output.write(chunk)
            else:
                args = ["rclone", "copyto", cfg["rclone_remote"] + ":" + relative, str(partial),
                        "--inplace", "--max-transfer", str(info["bytes"] + 1) + "B", "--cutoff-mode", "HARD"]
                proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                try:
                    while proc.poll() is None:
                        check()
                        if partial.exists() and partial.stat().st_size > info["bytes"]:
                            raise RuntimeError("Artifact size exceeds manifest")
                        try:
                            proc.wait(timeout=0.1)
                        except subprocess.TimeoutExpired:
                            pass
                    if proc.returncode:
                        raise RuntimeError("Artifact rclone copy failed")
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
        elif transport == "s3":
            url = _s3_url("GET", info["object_key"], cfg)
            _download(url, partial, info, check)
        elif transport == "hf":
            url = "https://huggingface.co/" + quote(info["repo_id"], safe="/") + "/resolve/main/" + quote(info["repo_path"], safe="/")
            _download(url, partial, info, check, cfg["hf_token"])
        else:
            raise RuntimeError("Unsupported external artifact transport")
        check()
        digest = hashlib.sha256()
        with partial.open("rb") as stream:
            for chunk in iter(lambda: stream.read(CHUNK), b""):
                check()
                digest.update(chunk)
        if partial.stat().st_size != info["bytes"] or digest.hexdigest() != info["sha256"]:
            raise RuntimeError("Artifact bytes or SHA-256 mismatch")
        check()
        partial.replace(dest)
    finally:
        partial.unlink(missing_ok=True)
