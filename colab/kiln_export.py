"""Unattended GGUF merge and quantization export on Colab runtime."""

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path, PurePosixPath


GPU_NAME_HINTS = {
    "G4": ("RTX PRO 6000",),
    "A100": ("A100",),
    "H100": ("H100",),
    "L4": ("L4",),
    "T4": ("T4",),
    "V100": ("V100",),
    "P100": ("P100",),
}
GPU_EQUIV_TIERS = {"A100", "H100", "G4"}


def gpu_tier(value):
    if not value:
        return ""
    text = value.strip().upper()
    if text in GPU_NAME_HINTS:
        return text
    lowered = value.lower()
    for tier, hints in GPU_NAME_HINTS.items():
        if any(hint.lower() in lowered for hint in hints):
            return tier
    return text


def gpu_matches(required, actual):
    req, have = gpu_tier(required), gpu_tier(actual)
    if not req or not have:
        return False
    if req == have:
        return True
    return req in GPU_EQUIV_TIERS and have in GPU_EQUIV_TIERS


def write_json(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))
    tmp.replace(path)


def file_info(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def unpack_adapter(adapter_spec, dest):
    path = Path(adapter_spec["path"])
    if file_info(path) != {key: adapter_spec[key] for key in ("sha256", "bytes")}:
        raise ValueError("Adapter size or SHA-256 mismatch")
    with tarfile.open(path) as archive:
        members = archive.getmembers()
        for member in members:
            parts = PurePosixPath(member.name).parts
            if (not parts or parts[0] != "adapter" or ".." in parts
                    or "\\" in member.name or ":" in member.name
                    or not (member.isdir() or member.isfile())
                    or (len(parts) == 1 and not member.isdir())):
                raise ValueError("Adapter tar members must be under adapter/")
        for member in members:
            target = dest.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)
    adapter = dest / "adapter"
    if not adapter.is_dir():
        raise ValueError("Adapter tar has no adapter directory")
    return adapter


def run(job, backend, out_dir):
    out = Path(out_dir)
    phase = "gpu"
    tmp_dir = None
    try:
        out.mkdir(parents=True, exist_ok=True)
        upload = job.get("artifact_upload") or {}
        artifact_token = None
        if upload.get("transport", "sidecar") != "sidecar":
            import kiln_artifacts
            artifact_token = kiln_artifacts.load_runtime_token(out)
        for name in ("done.json", "error.json", "export.json"):
            (out / name).unlink(missing_ok=True)

        def status(value):
            write_json(out / "status.json", {"phase": value})

        status(phase)
        gpu = backend.gpu()
        if not gpu_matches(job["gpu"], gpu):
            write_json(out / "error.json", {"phase": phase, "gpu": gpu})
            return
        if upload.get("transport") == "drive":
            phase = "artifact_ready"
            status(phase)
            kiln_artifacts.check_ready(upload)
        phase = "unpack"
        status(phase)
        tmp_dir = tempfile.TemporaryDirectory(prefix="kiln-export-")
        adapter_dir = unpack_adapter(job["adapter"], Path(tmp_dir.name))
        phase = "install"
        status(phase)
        backend.install()
        phase = "export"
        status(phase)
        quant = job["quant"]
        if quant not in ("q4_k_m", "q5_k_m", "q8_0", "f16"):
            raise ValueError("Unsupported quantization: " + str(quant))
        gguf_name = f"model-{quant}.gguf"
        (out / gguf_name).unlink(missing_ok=True)
        started = time.monotonic()
        gguf_path = backend.export_gguf(job["model"], adapter_dir, Path(tmp_dir.name) / "gguf_work", quant, out / gguf_name)
        export_seconds = round(time.monotonic() - started, 2)
        if not Path(gguf_path).is_file():
            raise RuntimeError("GGUF export produced no output file")
        info = file_info(Path(gguf_path))
        meta = {
            "model_id": job["model"],
            "quant": quant,
            "gpu": gpu,
            "adapter_sha256": job["adapter"]["sha256"],
            "export_seconds": export_seconds,
            "gguf_file": gguf_name,
            "gguf_bytes": info["bytes"],
            "gguf_sha256": info["sha256"],
        }
        write_json(out / "export.json", meta)
        if upload.get("transport", "sidecar") != "sidecar":
            phase = "upload"
            status(phase)
            info = kiln_artifacts.stage(Path(gguf_path), info, upload, job.get("job_id", out.name),
                                        hf_token=artifact_token)
        write_json(out / "done.json", {"files": {
            "export.json": file_info(out / "export.json"),
            gguf_name: info,
        }})
    except Exception as exc:
        try:
            write_json(out / "error.json", {"phase": phase, "error": str(exc)})
        except Exception as rec_err:
            print(f"kiln export {phase}: {exc}; cannot write error.json: {rec_err}", flush=True)
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


def find_gguf_split(extra_roots=()):
    tool = shutil.which("llama-gguf-split")
    if tool:
        return Path(tool)
    for root in (Path.cwd(), *map(Path, extra_roots), Path("/content")):
        for relative in ("llama.cpp/llama-gguf-split", "llama.cpp/build/bin/llama-gguf-split"):
            candidate = root / relative
            if candidate.is_file():
                return candidate
    return None


def collect_gguf(candidates, quant, dest_path, *, splitter=None):
    files = list(dict.fromkeys(Path(p).resolve() for p in candidates if Path(p).is_file()))
    single = [p for p in files if p.name.lower().endswith("." + quant + ".gguf")]
    if len(single) == 1:
        shutil.move(str(single[0]), str(dest_path))
        return dest_path
    if len(single) > 1:
        raise RuntimeError("Expected exactly one GGUF for quantization " + quant)

    groups = {}
    for path in files:
        match = re.fullmatch(r"(.+)\." + re.escape(quant) + r"-(\d+)-of-(\d+)\.gguf",
                             path.name, flags=re.IGNORECASE)
        if match:
            stem, idx, total = match.group(1), int(match.group(2)), int(match.group(3))
            if total >= 2 and 1 <= idx <= total:
                groups.setdefault((path.parent, stem.lower(), total), []).append((idx, path))
    complete = [shards for (_, _, total), shards in groups.items()
                if len(shards) == total and {idx for idx, _ in shards} == set(range(1, total + 1))]
    if len(complete) != 1:
        raise RuntimeError("Expected exactly one complete GGUF shard group for quantization " + quant)
    shards = [path for _, path in sorted(complete[0])]
    tool = splitter or find_gguf_split(p.parent for p in shards)
    if tool is None:
        raise RuntimeError("llama-gguf-split is required to merge sharded GGUF output")
    dest = Path(dest_path)
    dest.unlink(missing_ok=True)
    try:
        subprocess.run([str(tool), "--merge", str(shards[0]), str(dest_path)], check=True)
        if not dest.is_file() or dest.stat().st_size == 0:
            raise RuntimeError("GGUF merge produced no output")
    except Exception:
        dest.unlink(missing_ok=True)
        raise RuntimeError("GGUF merge failed") from None
    return dest_path


class UnslothExportBackend:
    def gpu(self):
        result = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                                capture_output=True, text=True, check=True)
        return result.stdout.strip().splitlines()[0]

    def install(self):
        import importlib
        try:
            importlib.import_module("unsloth")
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "unsloth"], check=True)

    def export_gguf(self, model_name, adapter_dir, work_dir, quant, dest_path):
        from unsloth import FastLanguageModel

        model, tokenizer = FastLanguageModel.from_pretrained(
            model_name=str(adapter_dir), max_seq_length=2048, dtype=None, load_in_4bit=True)
        if hasattr(tokenizer, "tokenizer") and hasattr(tokenizer, "image_processor"):
            tokenizer = tokenizer.tokenizer
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
        result = model.save_pretrained_gguf(str(work), tokenizer, quantization_method=quant)
        candidates = ([Path(p) for p in result["gguf_files"]]
                      if isinstance(result, dict) and "gguf_files" in result else
                      [*work.rglob("*.gguf"), *work.with_name(work.name + "_gguf").rglob("*.gguf")])
        return collect_gguf(candidates, quant, dest_path, splitter=find_gguf_split((work,)))


def main(job_path):
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    run(job, UnslothExportBackend(), job["out"])


if __name__ == "__main__":
    main(sys.argv[1])
