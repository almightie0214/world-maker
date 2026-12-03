import copy
import hashlib
import importlib.util
import io
import json
import math
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from world_maker import colabcli
from world_maker.kiln import build, profile, scoring, verify


ROOT = Path(__file__).resolve().parents[1]
MODEL = "Qwen/Qwen3-8B"
SETTINGS = {"epochs": 8, "rank": 16, "alpha": 16, "lr": 2e-4, "batch": 2, "grad_accum": 4, "max_seq": 512}
V2_SETTINGS = {**SETTINGS, "response_only": True, "val_ratio": 0.1, "early_stopping_patience": 2,
               "adapter_dtype": "bf16"}
MODELS = ["Qwen/Qwen2.5-7B-Instruct", MODEL, "Qwen/Qwen3-14B"]


@pytest.fixture
def script(monkeypatch):
    # This is the very module uploaded as kiln_scoring, not a second scorer.
    monkeypatch.setitem(sys.modules, "kiln_scoring", scoring)
    spec = importlib.util.spec_from_file_location("kiln_train", ROOT / "colab/kiln_train.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def job(tmp_path):
    package = {"items": [{"id": "i1", "format": "시연", "prompt": "어디?", "response": "관측소"}]}
    dataset = build.build(package)
    return {"dataset_version": dataset["version"], "model": MODEL, "gpu": "A100",
            "train": copy.deepcopy(SETTINGS), "canon": "정본: 관측소에서 일한다.",
            "train_rows": dataset["rows"],
            "eval": [{"id": f"e{n}", "type": kind, "question": f"질문 {n}",
                      "checklist": ["관측소"] if n < 3 else []}
                     for n, kind in enumerate(("재현", "적용", "경계"), 1)],
            "groups": {"관측소": ["관측소", "관측대"]},
            "scoring_groups_sha256": scoring.groups_sha256({"관측소": ["관측소", "관측대"]}),
            "out": str(tmp_path / "out")}


class Backend:
    def __init__(self, out, gpu="NVIDIA A100-SXM4-40GB", fail=None):
        self.out, self.gpu_name, self.fail = Path(out), gpu, fail
        self.events, self.trained = [], False

    def record(self, method, *args):
        self.events.append((method, args, json.loads((self.out / "status.json").read_text("utf-8"))["phase"]))
        if self.fail == method or (self.fail == "eval" and method == "answer" and self.trained):
            raise RuntimeError(f"injected {self.fail} failure")

    def gpu(self):
        self.record("gpu")
        return self.gpu_name

    def install(self):
        self.record("install")

    def load(self, model, train):
        self.record("load", model, copy.deepcopy(train))

    def answer(self, messages):
        self.record("answer", copy.deepcopy(messages))
        return "관측대 漢" if self.trained else "관측소"

    def train(self, rows, settings, work_dir, adapter_dir=None):
        self.record("train", copy.deepcopy(rows), copy.deepcopy(settings), work_dir, adapter_dir)
        self.adapter_files = None if adapter_dir is None else {
            p.relative_to(adapter_dir).as_posix(): p.read_bytes()
            for p in adapter_dir.rglob("*") if p.is_file()}
        self.trained = True
        return {"loss_first": 1.25, "loss_last": 0.125}

    def save(self, dest):
        self.record("save", dest)
        dest.mkdir(parents=True)
        (dest / "adapter_model.safetensors").write_bytes(b"fake adapter\x00\xff")
        (dest / "adapter_config.json").write_bytes(b"{}")

    def versions(self):
        self.record("versions")
        return {"unsloth": "fake"}


def read(out, name):
    return json.loads((Path(out) / name).read_text(encoding="utf-8"))


def test_run_writes_verifiable_results(script, job):
    backend = Backend(job["out"])
    before = copy.deepcopy(job)
    script.run(job, backend, job["out"])
    out = Path(job["out"])
    assert {p.name for p in out.iterdir()} >= {"status.json", "results.json", "adapter.tar", "done.json"}
    assert not (out / "error.json").exists()
    assert read(out, "status.json") == {"phase": "save"}
    done = read(out, "done.json")
    assert set(done["files"]) == {"results.json", "adapter.tar"}
    for name, info in done["files"].items():
        raw = (out / name).read_bytes()
        assert info == {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}
    with tarfile.open(out / "adapter.tar") as archive:
        assert archive.extractfile("adapter/adapter_model.safetensors").read() == b"fake adapter\x00\xff"
        assert archive.extractfile("adapter/adapter_config.json").read() == b"{}"
    payload = read(out, "results.json")
    assert verify.verify(payload, eval_items=job["eval"], groups=job["groups"],
                         dataset_version=job["dataset_version"], model=job["model"], previous=[]) == {
                             "problems": [], "warnings": [], "items": payload["items"]}
    header = payload["kiln_run"]
    assert header == {"dataset_version": job["dataset_version"], "model_id": MODEL,
                      "gpu": backend.gpu_name, "scoring_groups_sha256": job["scoring_groups_sha256"],
                      **SETTINGS, "train_seconds": header["train_seconds"], "loss_first": 1.25,
                      "loss_last": 0.125, "versions": {"unsloth": "fake"}, "resume_sha256": None,
                      "method": "sft", "train_count": 1, "val_count": 0, "telemetry": header["telemetry"]}
    assert header["telemetry"] == {
        "base_avg_input_tokens": None, "adpt_avg_input_tokens": None,
        "base_avg_output_tokens": None, "adpt_avg_output_tokens": None,
        "input_token_reduction_pct": None,
        **{f"{side}_avg_latency_ms": round(sum(i[f"{side}_ms"] for i in payload["items"]) / 3, 1)
           for side in ("base", "adpt")}}
    assert header["train_seconds"] >= 0
    assert payload["items"][0]["adpt_v1"] == 0.0 and payload["items"][0]["adpt_v2"] == 1.0
    assert payload["items"][0]["adpt_cjk"] is True
    assert payload["items"][2]["base_v1"] is None
    assert payload["items"][2]["adpt_v2"] is None
    assert job == before
    assert [phase for _, _, phase in backend.events] == [
        "gpu", "install", "load", "baseline", "baseline", "baseline", "train",
        "eval", "eval", "eval", "save", "save"]


def test_baseline_gets_canon_adapter_does_not(script, job):
    backend = Backend(job["out"])
    script.run(job, backend, job["out"])
    assert (Path(job["out"]) / "done.json").is_file()
    assert [name for name, _, _ in backend.events] == [
        "gpu", "install", "load", "answer", "answer", "answer", "train",
        "answer", "answer", "answer", "save", "versions"]
    questions = [args[0] for name, args, _ in backend.events if name == "answer"]
    assert questions[:3] == [[{"role": "system", "content": job["canon"]},
                              {"role": "user", "content": source["question"]}] for source in job["eval"]]
    assert questions[3:] == [[{"role": "user", "content": source["question"]}] for source in job["eval"]]
    assert backend.events[2][1] == (MODEL, SETTINGS)
    training = next(args for name, args, _ in backend.events if name == "train")
    assert training == (job["train_rows"], SETTINGS, Path(job["out"]) / "training", None)


@pytest.mark.parametrize("gpu,accepted", [("Tesla T4", False), ("NVIDIA L4", False),
                                          ("NVIDIA A100-SXM4-40GB", True), ("nvidia a100", True),
                                          ("NVIDIA H100 80GB HBM3", True),
                                          ("NVIDIA RTX PRO 6000 Blackwell Server Edition", True)])
def test_gpu_mismatch_stops_before_load(script, job, gpu, accepted):
    backend = Backend(job["out"], gpu=gpu)
    script.run(job, backend, job["out"])
    if accepted:
        assert (Path(job["out"]) / "done.json").is_file()
        assert any(name == "load" for name, _, _ in backend.events)
    else:
        assert read(job["out"], "error.json") == {"phase": "gpu", "gpu": gpu}
        assert [name for name, _, _ in backend.events] == ["gpu"]
        assert {p.name for p in Path(job["out"]).iterdir()} == {"status.json", "error.json"}


@pytest.mark.parametrize("failure,phase", [("gpu", "gpu"), ("install", "install"), ("load", "load"),
                                          ("answer", "baseline"), ("train", "train"), ("eval", "eval"),
                                          ("save", "save"), ("versions", "save")])
def test_failure_writes_error_json(script, job, failure, phase):
    backend = Backend(job["out"], fail=failure)
    assert script.run(job, backend, job["out"]) is None
    assert read(job["out"], "error.json") == {"phase": phase, "error": f"injected {failure} failure"}
    assert read(job["out"], "status.json") == {"phase": phase}
    assert not (Path(job["out"]) / "done.json").exists()
    assert backend.events[-1][0] == ("answer" if failure == "eval" else failure)


def uploaded_adapter(tmp_path, entries=None):
    entries = entries if entries is not None else [
        ("adapter/adapter_config.json", b"{}"),
        ("adapter/adapter_model.safetensors", b"previous weights\x00\xff")]
    path = tmp_path / "uploaded.tar"
    with tarfile.open(path, "w") as archive:
        for name, raw in entries:
            member = tarfile.TarInfo(name)
            if isinstance(raw, bytes):
                member.size = len(raw)
                archive.addfile(member, io.BytesIO(raw))
            else:
                member.type, member.linkname = raw
                archive.addfile(member)
    raw = path.read_bytes()
    return {"path": str(path), "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def test_resume_trains_from_uploaded_adapter(script, job, tmp_path):
    job["resume"] = uploaded_adapter(tmp_path)
    before = copy.deepcopy(job)
    backend = Backend(job["out"])
    script.run(job, backend, job["out"])
    out = Path(job["out"])
    assert (out / "done.json").is_file()
    assert not (out / "error.json").exists()
    assert backend.adapter_files == {"adapter_config.json": b"{}",
                                     "adapter_model.safetensors": b"previous weights\x00\xff"}
    events = [name for name, _, _ in backend.events]
    assert events == ["gpu", "install", "load", "answer", "answer", "answer", "train",
                      "answer", "answer", "answer", "save", "versions"]
    assert next(args[-1] for name, args, _ in backend.events if name == "train") is not None
    payload = read(out, "results.json")
    assert payload["kiln_run"]["resume_sha256"] == job["resume"]["sha256"]
    assert verify.verify(payload, eval_items=job["eval"], groups=job["groups"],
                         dataset_version=job["dataset_version"], model=job["model"],
                         previous=[])["problems"] == []
    assert job == before


def test_first_round_has_no_adapter(script, job):
    backend = Backend(job["out"])
    script.run(job, backend, job["out"])
    assert (Path(job["out"]) / "done.json").is_file()
    assert backend.adapter_files is None
    assert next(args[-1] for name, args, _ in backend.events if name == "train") is None
    assert read(job["out"], "results.json")["kiln_run"]["resume_sha256"] is None


@pytest.mark.parametrize("bad", ["hash", "size", "missing", "corrupt", "outside", "traversal",
                                  "absolute", "backslash", "drive", "symlink", "hardlink", "fifo"])
def test_resume_rejects_bad_adapter(script, job, tmp_path, bad):
    invalid_members = {
        "outside": [("outside.txt", b"bad")],
        "traversal": [("adapter/../outside.txt", b"bad")],
        "absolute": [("/adapter/outside.txt", b"bad")],
        "backslash": [("adapter/..\\outside.txt", b"bad")],
        "drive": [("adapter/C:outside.txt", b"bad")],
        "symlink": [("adapter/link", (tarfile.SYMTYPE, "../../outside.txt"))],
        "hardlink": [("adapter/link", (tarfile.LNKTYPE, "outside.txt"))],
        "fifo": [("adapter/pipe", (tarfile.FIFOTYPE, ""))],
    }
    resume = uploaded_adapter(tmp_path, invalid_members.get(bad))
    if bad == "hash":
        resume["sha256"] = "0" * 64
    elif bad == "size":
        resume["bytes"] += 1
    elif bad == "missing":
        Path(resume["path"]).unlink()
    elif bad == "corrupt":
        raw = b"not a tar"
        Path(resume["path"]).write_bytes(raw)
        resume.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
    job["resume"] = resume
    backend = Backend(job["out"])
    script.run(job, backend, job["out"])
    error = read(job["out"], "error.json")
    assert error["phase"] == "resume" and error["error"]
    if bad in ("hash", "size"):
        assert "size or SHA-256 mismatch" in error["error"]
    elif bad in invalid_members:
        assert "under adapter/" in error["error"]
    assert read(job["out"], "status.json") == {"phase": "resume"}
    assert [name for name, _, _ in backend.events] == ["gpu"]
    assert {p.name for p in Path(job["out"]).iterdir()} == {"status.json", "error.json"}
    assert not (tmp_path / "outside.txt").exists()


def test_profile_resume_epochs():
    data = profile.load()
    for model, settings in data["models"].items():
        assert settings["resume_epochs"] == 4
        for resume in (False, True):
            resolved_model, gpu, train = profile.resolve(model, None, resume=resume)
            assert resolved_model == model and gpu == data["default_gpu"]
            assert train == {**V2_SETTINGS, "epochs": settings["resume_epochs"] if resume else settings["epochs"]}
            assert "resume_epochs" not in train
    assert profile.resolve(None, None, resume=True)[2]["epochs"] == data["models"][MODEL]["resume_epochs"]


def test_script_is_ascii():
    raw = (ROOT / "colab/kiln_train.py").read_bytes()
    assert raw.isascii()
    compile(raw, "colab/kiln_train.py", "exec")


@pytest.mark.parametrize("dtype", ["bf16", "fp16", "fp32"])
@pytest.mark.parametrize("frozen_for_eval", [False, True])
def test_adapter_save_casts_only_active_lora(script, monkeypatch, tmp_path, dtype, frozen_for_eval):
    class Tensor:
        def __init__(self, dtype="float64"):
            self.dtype = dtype

        def to(self, *, dtype):
            return Tensor(dtype)

    params = {name: SimpleNamespace(data=Tensor(), requires_grad=trainable) for name, trainable in (
        ("layer.lora_A.default.weight", True), ("layer.lora_B.default.weight", True),
        ("layer.lora_A.reference.weight", False), ("layer.base_layer.weight", False),
        ("other_trainable.weight", True))}
    saved = []

    def save(dest, selected_adapters=None):
        saved.append({name: p.data.dtype for name, p in params.items()})
        assert selected_adapters == ["default"]

    model = SimpleNamespace(named_parameters=lambda: params.items(), peft_config={"default": {}, "reference": {}},
                            active_adapter="default", save_pretrained=save)
    backend = script.UnslothBackend()
    backend.model, backend.tokenizer = model, SimpleNamespace(save_pretrained=lambda dest: None)
    backend.adapter_dtype = dtype
    backend.fast = SimpleNamespace(get_peft_model=lambda model, **kw: model, for_training=lambda model: None)
    backend._prepare_peft(SETTINGS, None)
    if frozen_for_eval:
        for param in params.values():
            param.requires_grad = False
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(bfloat16="bfloat16", float16="float16", float32="float32"))
    backend.save(tmp_path)
    wanted = {"bf16": "bfloat16", "fp16": "float16", "fp32": "float32"}[dtype]
    assert saved == [{name: wanted if name.startswith("layer.lora_") and ".default." in name else "float64"
                      for name in params}]


def test_profile_rejects_invalid_adapter_dtype(monkeypatch):
    data = profile.load()
    data["adapter_dtype"] = "int8"
    monkeypatch.setattr(profile, "load", lambda: data)
    with pytest.raises(ValueError, match="adapter_dtype"):
        profile.resolve(None, None)


def test_profile_defaults(api):
    data = profile.load()
    assert data == {"default_model": MODEL, "default_gpu": "A100", "adapter_dtype": "bf16",
                    "models": {model: {**{k: v for k, v in V2_SETTINGS.items() if k != "adapter_dtype"}, "resume_epochs": 4,
                                       "dpo_epochs": 3, "dpo_lr": 5e-5, "dpo_beta": 0.1}
                               for model in MODELS}}
    assert profile.resolve(None, None) == (MODEL, "A100", V2_SETTINGS)
    for model in MODELS:
        for gpu in colabcli.GPUS:
            assert profile.resolve(model, gpu) == (model, gpu, V2_SETTINGS)
    for model, gpu, needle in [("missing", None, "missing"), (None, "missing", "missing"),
                               ("", None, ""), (None, "", "")]:
        with pytest.raises(ValueError) as exc:
            profile.resolve(model, gpu)
        assert needle in str(exc.value)
    for role in ("user", "agent"):
        response = api("GET", "/kiln/profile", role=role)
        assert response.status_code == 200, response.text
        assert response.json() == {"default_model": MODEL, "default_gpu": "A100",
                                   "models": MODELS, "gpus": sorted(colabcli.GPUS),
                                   "methods": ["sft", "dpo", "orpo"],
                                   "quant_formats": ["q4_k_m", "q5_k_m", "q8_0", "f16"],
                                   "transports": ["sidecar", "drive", "s3", "hf"]}
    assert api("GET", "/kiln/profile", role="runtime").status_code == 403
    assert api("GET", "/kiln/profile", role=None).status_code == 401


def test_main_reads_job_and_uses_backend(script, job, monkeypatch):
    path = Path(job["out"]).parent / "job.json"
    path.write_bytes(json.dumps(job, ensure_ascii=False).encode("utf-8"))
    backend = Backend(job["out"])
    monkeypatch.setattr(script, "UnslothBackend", lambda: backend)
    script.main(path)
    assert (Path(job["out"]) / "done.json").is_file()


@pytest.mark.parametrize("resume", [False, True])
def test_backend_load_and_training_contract(script, job, tmp_path, monkeypatch, resume):
    calls = []
    tokenizer = SimpleNamespace(chat_template=None)
    tokenizer.apply_chat_template = lambda messages, **kw: calls.append(("template", messages, kw)) or "text"
    processor = SimpleNamespace(tokenizer=tokenizer, image_processor=object())
    model = SimpleNamespace(save_pretrained=lambda dest: calls.append(("save_model", dest)))
    tokenizer.save_pretrained = lambda dest: calls.append(("save_tokenizer", dest))

    def load(**kw):
        calls.append(("load", kw))
        return model, processor

    def peft(current, **kw):
        assert current is model
        calls.append(("peft", kw))
        return model

    fast = SimpleNamespace(from_pretrained=load, get_peft_model=peft,
                           for_inference=lambda m: calls.append(("inference", m)),
                           for_training=lambda m: calls.append(("training", m)))
    monkeypatch.setitem(sys.modules, "unsloth", SimpleNamespace(FastLanguageModel=fast))
    monkeypatch.setitem(sys.modules, "datasets", SimpleNamespace(Dataset=SimpleNamespace(from_list=lambda rows: rows)))
    resumed_model = SimpleNamespace()

    def load_adapter(current, path, **kw):
        assert current is model
        calls.append(("load_adapter", path, kw))
        return resumed_model

    monkeypatch.setitem(sys.modules, "peft", SimpleNamespace(
        PeftModel=SimpleNamespace(from_pretrained=load_adapter)))

    class Trainer:
        def __init__(self, **kw):
            calls.append(("trainer", kw))
            self.state = SimpleNamespace(log_history=[{"loss": 1.5}, {"epoch": 8}, {"loss": 0.2}])

        def train(self):
            calls.append(("train",))

    monkeypatch.setitem(sys.modules, "trl", SimpleNamespace(SFTTrainer=Trainer, SFTConfig=lambda **kw: kw))
    backend = script.UnslothBackend()
    backend.load(MODEL, SETTINGS)
    assert backend.tokenizer is tokenizer
    assert tokenizer.chat_template == script.CHATML
    assert calls[0] == ("load", {"model_name": MODEL, "max_seq_length": 4096,
                                 "dtype": None, "load_in_4bit": True})
    adapter_dir = tmp_path / "uploaded" if resume else None
    losses = backend.train(job["train_rows"], SETTINGS, tmp_path / "training", adapter_dir=adapter_dir)
    assert losses == {"loss_first": 1.5, "loss_last": 0.2,
                      "loss_curve": [{"loss": 1.5}, {"loss": 0.2}]}
    if resume:
        assert ("load_adapter", str(adapter_dir), {"is_trainable": True}) in calls
        assert not any(event[0] == "peft" for event in calls)
    else:
        assert not any(event[0] == "load_adapter" for event in calls)
        assert next(args for name, *args in calls if name == "peft")[0] == {
            "r": 16, "lora_alpha": 16,
            "target_modules": ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
            "lora_dropout": 0, "bias": "none", "use_gradient_checkpointing": "unsloth", "random_state": 3407}
    trained_model = resumed_model if resume else model
    trainer = next(event[1] for event in calls if event[0] == "trainer")
    assert trainer["model"] is trained_model and trainer["processing_class"] is tokenizer
    assert ("training", trained_model) in calls
    assert trainer["train_dataset"] == [{"text": "text"}]
    assert trainer["args"] == {
        "output_dir": str(tmp_path / "training"), "num_train_epochs": 8,
        "per_device_train_batch_size": 2, "gradient_accumulation_steps": 4,
        "learning_rate": 2e-4, "max_length": 512, "dataset_text_field": "text",
        # One row over eight epochs estimates eight updates: log every two.
        "logging_steps": 2, "optim": "adamw_8bit", "weight_decay": 0.01,
        "lr_scheduler_type": "linear", "seed": 3407, "report_to": "none", "save_strategy": "no"}
    assert calls[-2:] == [("train",), ("inference", trained_model)]
    backend.model = model
    backend.save(tmp_path / "adapter")
    assert calls[-2:] == [("save_model", str(tmp_path / "adapter")),
                          ("save_tokenizer", str(tmp_path / "adapter"))]


@pytest.mark.parametrize("thinking_supported", [True, False])
def test_backend_answer_contract(script, monkeypatch, thinking_supported):
    from contextlib import nullcontext

    calls = []
    messages = [{"role": "user", "content": "질문"}]

    class Inputs(dict):
        def to(self, device):
            assert device == "fake-device"
            return self

    class Tokenizer:
        def apply_chat_template(self, received, **kw):
            assert received == messages
            calls.append(("template", kw))
            if not thinking_supported and "enable_thinking" in kw:
                raise TypeError("unsupported")
            return "prompt"

        def __call__(self, text, **kw):
            assert text == "prompt" and kw == {"return_tensors": "pt"}
            return Inputs(input_ids=SimpleNamespace(shape=(1, 3)))

        def decode(self, tokens, **kw):
            assert tokens == [4, 5] and kw == {"skip_special_tokens": True}
            return "thought</think>more</think>  최종 답변  "

    def generate(**kw):
        assert kw["max_new_tokens"] == 256 and kw["do_sample"] is False
        assert kw["input_ids"].shape == (1, 3)
        return [[1, 2, 3, 4, 5]]

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(inference_mode=nullcontext))
    backend = script.UnslothBackend()
    backend.tokenizer = Tokenizer()
    backend.model = SimpleNamespace(device="fake-device", generate=generate)
    stats = backend.answer_stats(messages)
    assert stats == {"text": "최종 답변", "input_tokens": 3, "output_tokens": 2,
                     "latency_ms": stats["latency_ms"]}
    assert stats["latency_ms"] >= 0
    assert calls[0] == ("template", {"enable_thinking": False, "tokenize": False, "add_generation_prompt": True})
    assert len(calls) == (1 if thinking_supported else 2)
    if not thinking_supported:
        assert calls[1] == ("template", {"tokenize": False, "add_generation_prompt": True})


def test_drive_not_mounted_stops_training_before_install(script, job, monkeypatch, tmp_path):
    from world_maker.kiln import artifacts
    monkeypatch.setitem(sys.modules, "kiln_artifacts", artifacts)
    check_ready = artifacts.check_ready
    monkeypatch.setattr(artifacts, "check_ready", lambda spec: check_ready(spec, drive_root=tmp_path / "absent"))
    job["artifact_upload"] = {"transport": "drive", "drive_prefix": "kiln"}
    backend = Backend(job["out"])
    script.run(job, backend, job["out"])
    assert [event[0] for event in backend.events] == ["gpu"]
    assert "mount Drive in the Colab notebook" in read(job["out"], "error.json")["error"]
    assert not (Path(job["out"]) / "done.json").exists()


@pytest.mark.parametrize("installed", [False, True])
def test_backend_install_and_gpu_commands(script, monkeypatch, installed):
    calls = []

    def execute(argv, **kw):
        calls.append((argv, kw))
        return SimpleNamespace(stdout="NVIDIA A100-SXM4-40GB\n")

    def load(name):
        assert name == "unsloth"
        if not installed:
            raise ImportError("not installed")
        return SimpleNamespace()
    monkeypatch.setattr(script.importlib, "import_module", load)
    monkeypatch.setattr(script.subprocess, "run", execute)
    backend = script.UnslothBackend()
    assert backend.gpu() == "NVIDIA A100-SXM4-40GB"
    backend.install()
    assert calls == [(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                      {"capture_output": True, "text": True, "check": True}),
                     *([] if installed else [([sys.executable, "-m", "pip", "install", "-q", "unsloth"], {"check": True})])]


@pytest.mark.parametrize("active", ["default", "trained", None, ["default"]])
@pytest.mark.parametrize("selection_supported", [True, False])
def test_save_excludes_reference_adapters(script, tmp_path, active, selection_supported):
    chosen = "trained" if active == "trained" else "default"
    configs = {chosen: {}, "ref": {}, "frozen": {}}
    saved, deleted = [], []

    def save(dest, selected_adapters=None):
        Path(dest).mkdir()
        for name in selected_adapters or configs:
            saved.append(name)
            (Path(dest) / (name + ".safetensors")).write_bytes(b"weights")

    def delete(name):
        deleted.append(name)
        del configs[name]

    backend = script.UnslothBackend()
    backend.model = SimpleNamespace(peft_config=configs, active_adapter=active,
                                    delete_adapter=delete,
                                    save_pretrained=save if selection_supported else lambda dest: save(dest))
    tokens = []
    backend.tokenizer = SimpleNamespace(save_pretrained=lambda dest: tokens.append(dest))
    backend.save(tmp_path / "adapter")
    assert saved == [chosen]
    assert deleted == ([] if selection_supported else ["ref", "frozen"])
    assert tokens == [str(tmp_path / "adapter")]
    assert [p.name for p in (tmp_path / "adapter").iterdir()] == [chosen + ".safetensors"]


@pytest.mark.parametrize("method", ["sft", "dpo", "orpo"])
@pytest.mark.parametrize("count,epochs,expected", [(9, 3, 1), (1, 0.5, 1), (32, 3, 3), (800, 3, None)])
def test_adaptive_logging_records_small_run_losses(script, monkeypatch, tmp_path, method, count, epochs, expected):
    configs = []

    class Trainer:
        def __init__(self, **kw):
            self.args = kw["args"]
            self.rows = kw["train_dataset"]
            self.state = SimpleNamespace(log_history=[])
            configs.append(self.args)

        def train(self):
            steps = math.ceil(math.ceil(len(self.rows) / 8) * epochs)
            for step in range(1, steps + 1):
                if step % self.args["logging_steps"] == 0:
                    self.state.log_history.append({"step": step, "loss": 1 / step})

    monkeypatch.setitem(sys.modules, "datasets", SimpleNamespace(Dataset=SimpleNamespace(from_list=lambda rows: rows)))
    monkeypatch.setitem(sys.modules, "trl", SimpleNamespace(**{
        name + suffix: (Trainer if suffix == "Trainer" else lambda **kw: kw)
        for name in ("SFT", "DPO", "ORPO") for suffix in ("Trainer", "Config")}))
    monkeypatch.setitem(sys.modules, "unsloth", SimpleNamespace())
    backend = script.UnslothBackend()
    backend.model = object()
    backend.tokenizer = SimpleNamespace(apply_chat_template=lambda *args, **kw: "prompt")
    backend.fast = SimpleNamespace(for_inference=lambda model: None)
    monkeypatch.setattr(backend, "_prepare_peft", lambda *args: None)
    row = {"messages": []} if method == "sft" else {"prompt": "Q", "chosen": "A", "rejected": "B"}
    settings = {**SETTINGS, "epochs": epochs}
    if method == "sft":
        metrics = backend.train([row] * count, settings, tmp_path)
    else:
        metrics = backend.train_preference([row] * count, settings, tmp_path, method=method)
    assert configs[0]["logging_steps"] == (expected if expected is not None else 20 if method == "sft" else 10)
    assert metrics["loss_first"] is not None and metrics["loss_last"] is not None
    assert metrics["loss_curve"]
    assert metrics["loss_last"] <= metrics["loss_first"]


def test_script_entrypoint_reads_path(script, job, monkeypatch):
    path = Path(job["out"]).parent / "job.json"
    path.write_text(json.dumps(job), encoding="utf-8")
    backend = Backend(job["out"])
    source = (ROOT / "colab/kiln_train.py").read_text(encoding="utf-8")
    source = source.replace("run(job, UnslothBackend(), job[\"out\"])",
                            "run(job, test_backend, job[\"out\"])")
    monkeypatch.setattr(sys, "argv", ["kiln_train.py", str(path)])
    exec(compile(source, "kiln_train.py", "exec"), {"__name__": "__main__", "test_backend": backend})
    assert (Path(job["out"]) / "done.json").is_file()
