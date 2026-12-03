"""굽기 모델·GPU·학습 설정의 단일 프로필."""

import json

from ..colabcli import COLAB, GPUS

METHODS = ("sft", "dpo", "orpo")
QUANT_FORMATS = ("q4_k_m", "q5_k_m", "q8_0", "f16")


def load() -> dict:
    return json.loads((COLAB / "kiln.json").read_text(encoding="utf-8"))


def resolve(model: str | None, gpu: str | None, resume: bool = False,
            method: str = "sft") -> tuple[str, str, dict]:
    profile = load()
    model = profile["default_model"] if model is None else model
    gpu = profile["default_gpu"] if gpu is None else gpu
    if not isinstance(model, str) or model not in profile["models"]:
        raise ValueError(f"허용하지 않는 학습 모델: {model!r}")
    if not isinstance(gpu, str) or gpu not in GPUS:
        raise ValueError(f"허용하지 않는 학습 GPU: {gpu!r}")
    if not isinstance(method, str) or method not in METHODS:
        raise ValueError(f"허용하지 않는 학습 방식: {method!r} (가능: {list(METHODS)})")
    train = dict(profile["models"][model])
    train.setdefault("adapter_dtype", profile.get("adapter_dtype", "bf16"))
    if train["adapter_dtype"] not in ("bf16", "fp16", "fp32"):
        raise ValueError("adapter_dtype must be bf16, fp16 or fp32")
    resume_epochs = train.pop("resume_epochs")
    dpo_epochs = train.pop("dpo_epochs", 3)
    dpo_lr = train.pop("dpo_lr", 5e-5)
    dpo_beta = train.pop("dpo_beta", 0.1)
    if method == "sft":
        if resume:
            train["epochs"] = resume_epochs
    else:
        train.pop("response_only", None)
        train["epochs"] = dpo_epochs
        train["lr"] = dpo_lr
        train["beta"] = dpo_beta
    return model, gpu, train
