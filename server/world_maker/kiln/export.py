"""GGUF 내보내기 및 Ollama Modelfile 생성 유틸리티."""
from __future__ import annotations

import re

from .profile import QUANT_FORMATS


def validate_quant(quant: str | None) -> str:
    value = "q4_k_m" if quant is None else quant
    if not isinstance(value, str) or value not in QUANT_FORMATS:
        raise ValueError(f"허용하지 않는 GGUF 양자화 형식: {value!r} (가능: {list(QUANT_FORMATS)})")
    return value


def _uses_qwen3_non_thinking(model_id: str | None) -> bool:
    return bool(model_id and re.search(r"qwen3(?:\.\d+)?(?=$|[^0-9])", model_id.lower()))


STOP_TOKENS = ("<|im_start|>", "<|im_end|>")


def chat_template(model_id: str | None = None) -> str:
    """Modelfile과 Ollama /api/create가 같이 쓰는 ChatML 템플릿."""
    non_thinking = "<think>\n\n</think>\n\n" if _uses_qwen3_non_thinking(model_id) else ""
    return ("{{- range .Messages }}\n"
            "<|im_start|>{{ .Role }}\n"
            "{{ .Content }}<|im_end|>\n"
            "{{- end }}\n"
            f"<|im_start|>assistant\n{non_thinking}")


def render_modelfile(gguf_filename: str, *, model_id: str | None = None,
                     temperature: float = 0.7, num_ctx: int = 4096) -> str:
    """정본 시스템 프롬프트 없이도 바로 추론할 수 있는 ChatML 기반 Ollama Modelfile을 생성한다."""
    stops = "".join(f'PARAMETER stop "{token}"\n' for token in STOP_TOKENS)
    return (
        f"FROM ./{gguf_filename}\n\n"
        f'TEMPLATE """{chat_template(model_id)}"""\n\n'
        f"{stops}"
        f"PARAMETER temperature {temperature}\n"
        f"PARAMETER num_ctx {num_ctx}\n"
    )
