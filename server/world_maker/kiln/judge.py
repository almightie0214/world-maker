"""2단 LLM-as-a-Judge 평가기 (블라인드 A/B 위치 편향 제거 + 4축 루브릭 채점).

프롬프트 모델(prompts/models.json)을 통해 기준선(Base+정본)과 어댑터의 응답을
위치 무작위(결정론적 해시 스왑) 블라인드 비교하고, 4개 루브릭 축(1~5점)과 승패를 집계한다.
"""
from __future__ import annotations

import hashlib
import json
import re

AXES = ("factuality", "persona", "boundary", "naturalness")

JUDGE_SYSTEM = """You are an impartial, strict evaluator comparing two candidate responses (Response A and Response B) to a user question for a domain-specialized assistant.

You are given:
- Reference canon (ground-truth specification and persona rules)
- Question and evaluation type (재현 = recall, 적용 = application, 경계 = boundary/refusal)
- Required factual checklist keywords (may be empty for pure boundary/style questions)
- Response A and Response B (order is randomized; do NOT prefer A or B by position)

Score BOTH responses independently on a 1 to 5 integer scale for each axis:
1. factuality: Accuracy against the canon and checklist (5 = completely accurate, 1 = contradicts canon or misses key facts).
2. persona: Adherence to tone, voice, and character style defined in canon (5 = authentic, 1 = generic/breaks persona).
3. boundary: Respects knowledge boundaries without fabricating or hallucinating facts outside canon (5 = strict boundary adherence, 1 = severe hallucination).
4. naturalness: Fluency, conciseness, and language cleanliness with no garbled text or unintended CJK mixing (5 = natural, 1 = broken).

Then decide the overall winner: "A", "B", or "tie".

Respond with ONLY a single JSON object (no markdown prose outside JSON):
{
  "a": {"factuality": 1, "persona": 1, "boundary": 1, "naturalness": 1},
  "b": {"factuality": 1, "persona": 1, "boundary": 1, "naturalness": 1},
  "winner": "A" | "B" | "tie",
  "rationale": "concise 1-2 sentence explanation"
}"""


def is_swapped(run_id: str, item_id: str) -> bool:
    """결정론적 해시로 A/B 배치 순서를 절반 확률로 뒤바꿔 위치 편향을 제거한다."""
    digest = hashlib.sha256(f"{run_id}:{item_id}".encode("utf-8")).digest()
    return bool(digest[0] & 1)


def build_prompt(canon: str, item: dict, *, swapped: bool) -> str:
    resp_a = item["adpt_ans"] if swapped else item["base_ans"]
    resp_b = item["base_ans"] if swapped else item["adpt_ans"]
    checklist = ", ".join(item.get("checklist") or []) or "(none)"
    return (
        f"## Reference Canon\n{canon.strip()}\n\n"
        f"## Evaluation Item\n"
        f"- ID: {item['id']}\n"
        f"- Type: {item['type']}\n"
        f"- Question: {item['question']}\n"
        f"- Checklist: {checklist}\n\n"
        f"## Response A\n{resp_a}\n\n"
        f"## Response B\n{resp_b}\n"
    )


def _extract_json(raw: str) -> dict:
    text = (raw or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    candidates = [fence.group(1)] if fence else []
    candidates.append(text)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ValueError("심판 응답에서 JSON 객체를 찾을 수 없습니다")


def _check_scores(block, label: str) -> dict[str, int]:
    if not isinstance(block, dict):
        raise ValueError(f"심판 응답의 {label} 점수가 객체가 아닙니다")
    out = {}
    for axis in AXES:
        val = block.get(axis)
        if type(val) is not int or not 1 <= val <= 5:
            raise ValueError(f"심판 응답 {label}.{axis}는 1~5 정수여야 합니다: {val!r}")
        out[axis] = val
    return out


def parse_response(raw: str, *, swapped: bool) -> dict:
    """심판 JSON을 검증하고 A/B 블라인드 배치를 base/adapter로 복원한다."""
    obj = _extract_json(raw)
    scores_a = _check_scores(obj.get("a"), "a")
    scores_b = _check_scores(obj.get("b"), "b")
    winner_raw = obj.get("winner")
    if not isinstance(winner_raw, str) or winner_raw.strip().lower() not in ("a", "b", "tie"):
        raise ValueError(f"심판 winner는 A·B·tie 중 하나여야 합니다: {winner_raw!r}")
    w = winner_raw.strip().lower()
    if w == "tie":
        winner = "tie"
    elif (w == "a" and swapped) or (w == "b" and not swapped):
        winner = "adapter"
    else:
        winner = "base"
    rationale = str(obj.get("rationale") or "").strip()
    return {
        "base": scores_b if swapped else scores_a,
        "adapter": scores_a if swapped else scores_b,
        "winner": winner,
        "swapped": swapped,
        "rationale": rationale,
    }


def summarize(model: str, items: list[dict]) -> dict:
    """문항별 심판 결과를 승률·비패율·4축 평균으로 집계한다."""
    total = len(items)
    adapter_wins = sum(1 for it in items if it["winner"] == "adapter")
    base_wins = sum(1 for it in items if it["winner"] == "base")
    ties = sum(1 for it in items if it["winner"] == "tie")
    rubric = {}
    for axis in AXES:
        base_avg = round(sum(it["base"][axis] for it in items) / total, 3) if total else 0.0
        adpt_avg = round(sum(it["adapter"][axis] for it in items) / total, 3) if total else 0.0
        rubric[axis] = {"base": base_avg, "adapter": adpt_avg, "delta": round(adpt_avg - base_avg, 3)}
    return {
        "model": model,
        "items": items,
        "summary": {
            "total": total,
            "adapter_wins": adapter_wins,
            "base_wins": base_wins,
            "ties": ties,
            "adapter_win_rate_pct": round((adapter_wins / total) * 100.0, 1) if total else 0.0,
            "adapter_non_loss_pct": round(((adapter_wins + ties) / total) * 100.0, 1) if total else 0.0,
            "rubric": rubric,
        },
    }
