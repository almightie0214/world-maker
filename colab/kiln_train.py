"""Unattended kiln training (SFT / DPO / ORPO). Uploaded with kiln_scoring."""

import hashlib
import importlib
import importlib.metadata
import inspect
import json
import math
import random
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from collections import defaultdict
from pathlib import Path, PurePosixPath

import kiln_scoring


CHATML = "{% for message in messages %}{{ '<|im_start|>' + message['role'] + '\n' + message['content'] + '<|im_end|>\n' }}{% endfor %}{% if add_generation_prompt %}{{ '<|im_start|>assistant\n' }}{% endif %}"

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
    # State readers must never see half a JSON document.
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))
    tmp.replace(path)


def file_info(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def unpack_adapter(resume, dest):
    path = Path(resume["path"])
    if file_info(path) != {key: resume[key] for key in ("sha256", "bytes")}:
        raise ValueError("Resume adapter size or SHA-256 mismatch")
    with tarfile.open(path) as archive:
        members = archive.getmembers()
        for member in members:
            parts = PurePosixPath(member.name).parts
            if (not parts or parts[0] != "adapter" or ".." in parts
                    or "\\" in member.name or ":" in member.name
                    or not (member.isdir() or member.isfile())
                    or (len(parts) == 1 and not member.isdir())):
                raise ValueError("Resume tar members must be files or directories under adapter/")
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
        raise ValueError("Resume tar has no adapter directory")
    return adapter


def split_rows(rows, val_ratio, seed=3407):
    """Deterministic stratified train/val split. Skips split on tiny datasets."""
    items = list(rows)
    if not 0 <= val_ratio < 1:
        raise ValueError("val_ratio must be between 0 (inclusive) and 1 (exclusive)")
    if not val_ratio or val_ratio <= 0 or len(items) < 10:
        return items, []
    rng = random.Random(seed)
    by_group = defaultdict(list)
    for row in items:
        by_group[row.get("format", "_default") if isinstance(row, dict) else "_default"].append(row)
    train_rows, val_rows = [], []
    for key in sorted(by_group):
        bucket = list(by_group[key])
        rng.shuffle(bucket)
        if len(bucket) >= 2:
            n_val = max(1, int(round(len(bucket) * val_ratio)))
            if n_val >= len(bucket):
                n_val = len(bucket) - 1
            val_rows.extend(bucket[:n_val])
            train_rows.extend(bucket[n_val:])
        else:
            train_rows.extend(bucket)
    if not val_rows and len(train_rows) >= 2:
        val_rows.append(train_rows.pop())
    return train_rows, val_rows


def _answer_with_stats(backend, messages):
    if hasattr(backend, "answer_stats"):
        return backend.answer_stats(messages)
    started = time.monotonic()
    text = backend.answer(messages)
    return {"text": text, "latency_ms": round((time.monotonic() - started) * 1000.0, 2),
            "input_tokens": None, "output_tokens": None}


def _summarize_telemetry(items):
    if not items:
        return None
    base_ms = [it["base_ms"] for it in items if it.get("base_ms") is not None]
    adpt_ms = [it["adpt_ms"] for it in items if it.get("adpt_ms") is not None]
    base_in = [it["base_input_tokens"] for it in items if it.get("base_input_tokens") is not None]
    adpt_in = [it["adpt_input_tokens"] for it in items if it.get("adpt_input_tokens") is not None]
    base_out = [it["base_output_tokens"] for it in items if it.get("base_output_tokens") is not None]
    adpt_out = [it["adpt_output_tokens"] for it in items if it.get("adpt_output_tokens") is not None]
    avg_base_in = round(sum(base_in) / len(base_in), 1) if base_in else None
    avg_adpt_in = round(sum(adpt_in) / len(adpt_in), 1) if adpt_in else None
    reduction = None
    if avg_base_in and avg_adpt_in is not None and avg_base_in > 0:
        reduction = round((1.0 - (avg_adpt_in / avg_base_in)) * 100.0, 1)
    return {
        "base_avg_input_tokens": avg_base_in,
        "adpt_avg_input_tokens": avg_adpt_in,
        "input_token_reduction_pct": reduction,
        "base_avg_output_tokens": round(sum(base_out) / len(base_out), 1) if base_out else None,
        "adpt_avg_output_tokens": round(sum(adpt_out) / len(adpt_out), 1) if adpt_out else None,
        "base_avg_latency_ms": round(sum(base_ms) / len(base_ms), 1) if base_ms else None,
        "adpt_avg_latency_ms": round(sum(adpt_ms) / len(adpt_ms), 1) if adpt_ms else None,
    }


def _logging_steps(count, settings, default_steps):
    # Colab uses one GPU; include the final partial accumulation each epoch.
    per_epoch = math.ceil(count / (settings["batch"] * settings["grad_accum"]))
    total_steps = math.ceil(per_epoch * settings["epochs"])
    return max(1, min(default_steps, max(1, total_steps // 4)))


def _extract_history_metrics(log_history):
    train_losses = [entry["loss"] for entry in log_history if "loss" in entry]
    eval_entries = [entry for entry in log_history if "eval_loss" in entry]
    eval_losses = [entry["eval_loss"] for entry in eval_entries]
    margins = [entry["rewards/margins"] for entry in log_history if "rewards/margins" in entry]
    curve = []
    for entry in log_history:
        point = {}
        if "step" in entry:
            point["step"] = entry["step"]
        if "epoch" in entry:
            point["epoch"] = round(float(entry["epoch"]), 3)
        if "loss" in entry:
            point["loss"] = round(float(entry["loss"]), 5)
        if "eval_loss" in entry:
            point["eval_loss"] = round(float(entry["eval_loss"]), 5)
        if "rewards/margins" in entry:
            point["reward_margin"] = round(float(entry["rewards/margins"]), 5)
        if any(k in point for k in ("loss", "eval_loss", "reward_margin")):
            curve.append(point)
    best_epoch = None
    eval_loss_best = None
    if eval_entries:
        best = min(eval_entries, key=lambda e: e["eval_loss"])
        eval_loss_best = round(float(best["eval_loss"]), 5)
        if "epoch" in best:
            best_epoch = round(float(best["epoch"]), 3)
    metrics = {
        "loss_first": train_losses[0] if train_losses else None,
        "loss_last": train_losses[-1] if train_losses else None,
    }
    if eval_losses:
        metrics["eval_loss_first"] = round(float(eval_losses[0]), 5)
        metrics["eval_loss_best"] = eval_loss_best
        metrics["eval_loss_last"] = round(float(eval_losses[-1]), 5)
        metrics["best_epoch"] = best_epoch
    if margins:
        metrics["reward_margin_last"] = round(float(margins[-1]), 5)
    if curve:
        metrics["loss_curve"] = curve
    return metrics


def _invoke_train(backend, method, train_rows, val_rows, settings, work_dir, adapter_dir):
    if method in ("dpo", "orpo"):
        fn = backend.train_preference
        params = inspect.signature(fn).parameters
        kwargs = {"adapter_dir": adapter_dir, "method": method}
        if "val_rows" in params:
            kwargs["val_rows"] = val_rows
        return fn(train_rows, settings, work_dir, **kwargs)
    fn = backend.train
    params = inspect.signature(fn).parameters
    if "val_rows" in params:
        return fn(train_rows, settings, work_dir, adapter_dir=adapter_dir, val_rows=val_rows)
    return fn(train_rows, settings, work_dir, adapter_dir=adapter_dir)


def run(job, backend, out_dir):
    """Record all outcomes as files; done.json is the final success marker.

    backend: gpu(), install(), load(model, train), answer(messages),
    train(rows, settings, work_dir, adapter_dir=None, val_rows=None),
    train_preference(rows, settings, work_dir, adapter_dir=None, method='dpo', val_rows=None),
    save(adapter_dir), versions(). Optional: answer_stats(messages).
    """
    out = Path(out_dir)
    phase = "gpu"
    resume_tmp = None
    try:
        out.mkdir(parents=True, exist_ok=True)
        upload = job.get("artifact_upload") or {}
        artifact_token = None
        if upload.get("transport", "sidecar") != "sidecar":
            import kiln_artifacts
            artifact_token = kiln_artifacts.load_runtime_token(out)
        # A new attempt must not expose an earlier completion or error marker.
        for name in ("done.json", "error.json", "results.json", "adapter.tar"):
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
        adapter_dir = None
        resume_sha256 = None
        if "resume" in job:
            phase = "resume"
            status(phase)
            resume_tmp = tempfile.TemporaryDirectory(prefix="kiln-resume-")
            adapter_dir = unpack_adapter(job["resume"], Path(resume_tmp.name))
            resume_sha256 = job["resume"]["sha256"]
        phase = "install"
        status(phase)
        backend.install()
        phase = "load"
        status(phase)
        backend.load(job["model"], job["train"])

        method = job.get("method", "sft")
        if method not in ("sft", "dpo", "orpo"):
            raise ValueError("Unknown training method: " + str(method))
        phase = "baseline"
        status(phase)
        items = []
        for source in job["eval"]:
            messages = [{"role": "system", "content": job["canon"]},
                        {"role": "user", "content": source["question"]}]
            stat = _answer_with_stats(backend, messages)
            entry = {**source, "base_ans": stat["text"]}
            if stat.get("latency_ms") is not None:
                entry["base_ms"] = stat["latency_ms"]
            if stat.get("input_tokens") is not None:
                entry["base_input_tokens"] = stat["input_tokens"]
            if stat.get("output_tokens") is not None:
                entry["base_output_tokens"] = stat["output_tokens"]
            items.append(entry)

        forgetting_sources = job.get("forgetting") or []
        forgetting_items = []
        for probe in forgetting_sources:
            stat = _answer_with_stats(backend, [{"role": "user", "content": probe["prompt"]}])
            forgetting_items.append({**probe, "base_ans": stat["text"]})

        phase = "train"
        status(phase)
        raw_rows = job["preference_rows"] if method in ("dpo", "orpo") else job["train_rows"]
        val_ratio = float(job["train"].get("val_ratio", 0.0) or 0.0)
        train_rows, val_rows = split_rows(raw_rows, val_ratio)
        started = time.monotonic()
        losses = _invoke_train(backend, method, train_rows, val_rows, job["train"], out / "training", adapter_dir)
        train_seconds = time.monotonic() - started

        phase = "eval"
        status(phase)
        for item in items:
            stat = _answer_with_stats(backend, [{"role": "user", "content": item["question"]}])
            item["adpt_ans"] = stat["text"]
            if stat.get("latency_ms") is not None:
                item["adpt_ms"] = stat["latency_ms"]
            if stat.get("input_tokens") is not None:
                item["adpt_input_tokens"] = stat["input_tokens"]
            if stat.get("output_tokens") is not None:
                item["adpt_output_tokens"] = stat["output_tokens"]
            for side in ("base", "adpt"):
                answer = item[side + "_ans"]
                item[side + "_v1"] = kiln_scoring.fact_score_v1(answer, item["checklist"])
                item[side + "_v2"] = kiln_scoring.fact_score_v2(answer, item["checklist"], job["groups"])
                item[side + "_cjk"] = kiln_scoring.has_cjk(answer)

        for item in forgetting_items:
            stat = _answer_with_stats(backend, [{"role": "user", "content": item["prompt"]}])
            item["adpt_ans"] = stat["text"]
            item["base_score"] = kiln_scoring.grade_probe(item["base_ans"], item["check"])
            item["adpt_score"] = kiln_scoring.grade_probe(item["adpt_ans"], item["check"])

        phase = "save"
        status(phase)
        adapter = out / "adapter"
        if adapter.exists():
            shutil.rmtree(adapter)
        backend.save(adapter)
        with tarfile.open(out / "adapter.tar", "w") as archive:
            archive.add(adapter, arcname="adapter")
        header = {
            "dataset_version": job["dataset_version"],
            "scoring_groups_sha256": job["scoring_groups_sha256"],
            "model_id": job["model"],
            "method": method,
            "gpu": gpu,
            **job["train"],
            "resume_sha256": resume_sha256,
            "train_count": len(train_rows),
            "val_count": len(val_rows),
            "train_seconds": train_seconds,
            "loss_first": losses.get("loss_first"),
            "loss_last": losses.get("loss_last"),
            "versions": backend.versions(),
        }
        for extra_key in ("eval_loss_first", "eval_loss_best", "eval_loss_last",
                          "best_epoch", "reward_margin_last", "loss_curve"):
            if extra_key in losses and losses[extra_key] is not None:
                header[extra_key] = losses[extra_key]
        if method in ("dpo", "orpo") and "preference_version" in job:
            header["preference_version"] = job["preference_version"]
        telemetry = _summarize_telemetry(items)
        if telemetry is not None:
            header["telemetry"] = telemetry
        payload = {"kiln_run": header, "items": items}
        if forgetting_items:
            header["forgetting_sha256"] = job.get("forgetting_sha256") or kiln_scoring.probes_sha256(forgetting_sources)
            payload["forgetting"] = forgetting_items
        write_json(out / "results.json", payload)
        files = {name: file_info(out / name) for name in ("results.json", "adapter.tar")}
        if upload.get("transport", "sidecar") != "sidecar":
            phase = "upload"
            status(phase)
            files["adapter.tar"] = kiln_artifacts.stage(
                out / "adapter.tar", files["adapter.tar"], upload, job.get("job_id", out.name),
                hf_token=artifact_token)
        write_json(out / "done.json", {"files": files})
    except Exception as exc:
        # Even installation/load failures are readable by the driver.
        try:
            write_json(out / "error.json", {"phase": phase, "error": str(exc)})
        except Exception as record_error:
            print(f"kiln {phase}: {exc}; cannot write error.json: {record_error}", flush=True)
    finally:
        if resume_tmp is not None:
            resume_tmp.cleanup()


class UnslothBackend:
    """Heavy imports stay inside runtime-only methods, never at import time."""

    def gpu(self):
        result = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                                capture_output=True, text=True, check=True)
        return result.stdout.strip().splitlines()[0]

    def install(self):
        try:
            importlib.import_module("unsloth")
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", "unsloth"], check=True)

    def load(self, model, train):
        from unsloth import FastLanguageModel

        self.adapter_dtype = train.get("adapter_dtype", "bf16")
        self.fast = FastLanguageModel
        max_len = max(4096, int(train.get("max_seq", 512)), int(train.get("context_length", 0) or 0))
        self.model, self.tokenizer = self.fast.from_pretrained(
            model_name=model, max_seq_length=max_len,
            dtype=None, load_in_4bit=True)
        if hasattr(self.tokenizer, "tokenizer") and hasattr(self.tokenizer, "image_processor"):
            self.tokenizer = self.tokenizer.tokenizer
        if not self.tokenizer.chat_template:
            self.tokenizer.chat_template = CHATML
        self.fast.for_inference(self.model)

    def _render_chat(self, messages, *, add_generation_prompt):
        options = {"tokenize": False, "add_generation_prompt": add_generation_prompt}
        try:
            return self.tokenizer.apply_chat_template(messages, enable_thinking=False, **options)
        except TypeError:
            return self.tokenizer.apply_chat_template(messages, **options)

    def answer_stats(self, messages):
        import torch

        text = self._render_chat(messages, add_generation_prompt=True)
        inputs = self.tokenizer(text, return_tensors="pt").to(self.model.device)
        in_len = int(inputs["input_ids"].shape[-1])
        started = time.monotonic()
        with torch.inference_mode():
            outputs = self.model.generate(**inputs, max_new_tokens=256, do_sample=False)
        elapsed_ms = round((time.monotonic() - started) * 1000.0, 2)
        gen_tokens = outputs[0][in_len:]
        answer = self.tokenizer.decode(gen_tokens, skip_special_tokens=True)
        return {
            "text": answer.rsplit("</think>", 1)[-1].strip(),
            "input_tokens": in_len,
            "output_tokens": len(gen_tokens),
            "latency_ms": elapsed_ms,
        }

    def answer(self, messages):
        return self.answer_stats(messages)["text"]

    def _prepare_peft(self, settings, adapter_dir):
        if adapter_dir is None:
            self.model = self.fast.get_peft_model(
                self.model, r=settings["rank"], lora_alpha=settings["alpha"],
                target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
                lora_dropout=0, bias="none", use_gradient_checkpointing="unsloth", random_state=3407)
        else:
            from peft import PeftModel

            self.model = PeftModel.from_pretrained(self.model, str(adapter_dir), is_trainable=True)
        self.fast.for_training(self.model)
        # for_inference freezes parameters before evaluation and saving.
        self.adapter_parameters = {
            name for name, param in self.model.named_parameters()
            if param.requires_grad and "lora_" in name
        } if hasattr(self.model, "named_parameters") else set()

    def _callbacks(self, has_val, settings):
        patience = int(settings.get("early_stopping_patience", 0) or 0)
        if not has_val or patience <= 0:
            return []
        from transformers import EarlyStoppingCallback
        return [EarlyStoppingCallback(early_stopping_patience=patience)]

    def train(self, rows, settings, work_dir, adapter_dir=None, val_rows=None):
        from datasets import Dataset
        from trl import SFTConfig, SFTTrainer

        self._prepare_peft(settings, adapter_dir)
        texts = [{"text": self._render_chat(
            row["messages"], add_generation_prompt=False)} for row in rows]
        val_texts = [{"text": self._render_chat(
            row["messages"], add_generation_prompt=False)} for row in (val_rows or [])]
        has_val = bool(val_texts)
        cfg_kwargs = {
            "output_dir": str(work_dir),
            "num_train_epochs": settings["epochs"],
            "per_device_train_batch_size": settings["batch"],
            "gradient_accumulation_steps": settings["grad_accum"],
            "learning_rate": settings["lr"],
            "max_length": settings["max_seq"],
            "dataset_text_field": "text",
            "logging_steps": _logging_steps(len(rows), settings, 20),
            "optim": "adamw_8bit",
            "weight_decay": 0.01,
            "lr_scheduler_type": "linear",
            "seed": 3407,
            "report_to": "none",
            "save_strategy": "epoch" if has_val else "no",
        }
        if has_val:
            cfg_kwargs.update({
                "eval_strategy": "epoch",
                "per_device_eval_batch_size": settings["batch"],
                "load_best_model_at_end": True,
                "metric_for_best_model": "eval_loss",
                "greater_is_better": False,
                "save_total_limit": 2,
            })
        args = SFTConfig(**cfg_kwargs)
        trainer_kwargs = {
            "model": self.model,
            "processing_class": self.tokenizer,
            "train_dataset": Dataset.from_list(texts),
            "args": args,
        }
        if has_val:
            trainer_kwargs["eval_dataset"] = Dataset.from_list(val_texts)
            callbacks = self._callbacks(True, settings)
            if callbacks:
                trainer_kwargs["callbacks"] = callbacks
        trainer = SFTTrainer(**trainer_kwargs)
        if settings.get("response_only", False):
            from unsloth.chat_templates import train_on_responses_only

            trainer = train_on_responses_only(
                trainer,
                instruction_part="<|im_start|>user\n",
                response_part="<|im_start|>assistant\n",
            )
        trainer.train()
        self.fast.for_inference(self.model)
        return _extract_history_metrics(trainer.state.log_history)

    def train_preference(self, rows, settings, work_dir, adapter_dir=None, method="dpo", val_rows=None):
        from datasets import Dataset
        import trl

        self._prepare_peft(settings, adapter_dir)
        try:
            from unsloth import PatchDPOTrainer
        except ImportError:
            PatchDPOTrainer = None
        if PatchDPOTrainer is not None:
            PatchDPOTrainer()

        def format_pair(row):
            prompt_text = self._render_chat(
                [{"role": "user", "content": row["prompt"]}],
                add_generation_prompt=True)
            return {"prompt": prompt_text, "chosen": row["chosen"], "rejected": row["rejected"]}

        train_data = [format_pair(r) for r in rows]
        val_data = [format_pair(r) for r in (val_rows or [])]
        has_val = bool(val_data)
        max_len = int(settings["max_seq"])
        max_prompt = max(128, max_len // 2)
        cfg_kwargs = {
            "output_dir": str(work_dir),
            "num_train_epochs": settings["epochs"],
            "per_device_train_batch_size": settings["batch"],
            "gradient_accumulation_steps": settings["grad_accum"],
            "learning_rate": settings["lr"],
            "beta": settings.get("beta", 0.1),
            "max_length": max_len,
            "max_prompt_length": max_prompt,
            "logging_steps": _logging_steps(len(rows), settings, 10),
            "optim": "adamw_8bit",
            "weight_decay": 0.01,
            "lr_scheduler_type": "cosine",
            "seed": 3407,
            "report_to": "none",
            "save_strategy": "epoch" if has_val else "no",
        }
        if has_val:
            cfg_kwargs.update({
                "eval_strategy": "epoch",
                "per_device_eval_batch_size": settings["batch"],
                "load_best_model_at_end": True,
                "metric_for_best_model": "eval_loss",
                "greater_is_better": False,
                "save_total_limit": 2,
            })
        if method == "orpo":
            if hasattr(trl, "ORPOConfig") and hasattr(trl, "ORPOTrainer"):
                config_cls, trainer_cls = trl.ORPOConfig, trl.ORPOTrainer
            else:
                orpo_mod = importlib.import_module("trl.experimental.orpo")
                config_cls, trainer_cls = orpo_mod.ORPOConfig, orpo_mod.ORPOTrainer
            trainer_kwargs = {
                "model": self.model,
                "processing_class": self.tokenizer,
                "train_dataset": Dataset.from_list(train_data),
                "args": config_cls(**cfg_kwargs),
            }
        else:
            config_cls, trainer_cls = trl.DPOConfig, trl.DPOTrainer
            trainer_kwargs = {
                "model": self.model,
                "ref_model": None,
                "processing_class": self.tokenizer,
                "train_dataset": Dataset.from_list(train_data),
                "args": config_cls(**cfg_kwargs),
            }
        if has_val:
            trainer_kwargs["eval_dataset"] = Dataset.from_list(val_data)
            callbacks = self._callbacks(True, settings)
            if callbacks:
                trainer_kwargs["callbacks"] = callbacks
        trainer = trainer_cls(**trainer_kwargs)
        trainer.train()
        self.fast.for_inference(self.model)
        return _extract_history_metrics(trainer.state.log_history)

    def save(self, adapter_dir):
        options = {}
        adapters = getattr(self.model, "peft_config", {})
        if len(adapters) > 1:
            active = getattr(self.model, "active_adapter", None) or "default"
            if isinstance(active, (list, tuple)) and len(active) == 1:
                active = active[0]
            if not isinstance(active, str) or active not in adapters:
                raise ValueError("Saving requires one active training adapter")
            params = inspect.signature(self.model.save_pretrained).parameters
            if "selected_adapters" in params:
                options["selected_adapters"] = [active]
            else:
                # Older PEFT versions cannot select adapters while saving.
                for name in list(adapters):
                    if name != active:
                        self.model.delete_adapter(name)
        dtype = getattr(self, "adapter_dtype", "bf16")
        if dtype in ("bf16", "fp16", "fp32") and hasattr(self.model, "named_parameters"):
            try:
                import torch
            except ImportError:
                torch = None
            if torch is not None:
                target = getattr(torch, {"bf16": "bfloat16", "fp16": "float16", "fp32": "float32"}[dtype])
                trained = getattr(self, "adapter_parameters", set())
                for name, param in self.model.named_parameters():
                    if ("lora_" in name and (param.requires_grad or name in trained)
                            and (len(adapters) <= 1 or active in name.split("."))):
                        param.data = param.data.to(dtype=target)
        self.model.save_pretrained(str(adapter_dir), **options)
        self.tokenizer.save_pretrained(str(adapter_dir))

    def versions(self):
        return {name: importlib.metadata.version(name)
                for name in ("unsloth", "transformers", "trl", "torch", "peft")}


def main(job_path):
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    run(job, UnslothBackend(), job["out"])


if __name__ == "__main__":
    main(sys.argv[1])
