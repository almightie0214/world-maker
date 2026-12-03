"""실패 데이터 기반 DPO/ORPO 선호도 쌍(prompt, chosen, rejected) 구축기.

두 출처를 결합해 재현 가능한 선호도 데이터셋과 내용 해시(12자리 SHA-256)를 만든다:
1. 앞선 SFT 런의 평가 오답·한자 혼입 자동 마이닝 (base_ans -> chosen, adpt_ans -> rejected)
2. 팩에 직접 작성된 선택적 dataset/dpo.jsonl (경계/스타일 하드 네거티브)
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .scoring import fact_score_v2, has_cjk


def mine_from_results(results_payload: dict, groups: dict) -> list[dict]:
    """완료된 런의 results.json에서 어댑터가 기준선보다 떨어진 문항을 선호도 쌍으로 추출한다."""
    pairs = []
    for item in results_payload.get("items") or []:
        question = (item.get("question") or "").strip()
        base_ans = (item.get("base_ans") or "").strip()
        adpt_ans = (item.get("adpt_ans") or "").strip()
        if not question or not base_ans or not adpt_ans or base_ans == adpt_ans:
            continue
        checklist = item.get("checklist") or []
        base_v2 = fact_score_v2(base_ans, checklist, groups)
        adpt_v2 = fact_score_v2(adpt_ans, checklist, groups)
        base_cjk = has_cjk(base_ans)
        adpt_cjk = has_cjk(adpt_ans)
        fact_drop = base_v2 is not None and adpt_v2 is not None and base_v2 > adpt_v2
        cjk_leak = adpt_cjk and not base_cjk
        if fact_drop or cjk_leak:
            reasons = []
            if fact_drop:
                reasons.append(f"v2:{adpt_v2:.2f}<{base_v2:.2f}")
            if cjk_leak:
                reasons.append("cjk_leak")
            pairs.append({
                "prompt": question,
                "chosen": base_ans,
                "rejected": adpt_ans,
                "source": "mined_eval",
                "eval_id": item.get("id"),
                "type": item.get("type"),
                "reason": ",".join(reasons),
            })
    return pairs


def load_pack_preferences(pack_dir: Path) -> tuple[list[dict], list[str]]:
    """팩의 선택 파일 dataset/dpo.jsonl을 읽고 형식을 검증한다."""
    path = Path(pack_dir) / "dataset" / "dpo.jsonl"
    if not path.is_file():
        return [], []
    pairs, errors = [], []
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return [], [f"dataset/dpo.jsonl 읽기 오류: {exc}"]
    for n, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"dataset/dpo.jsonl {n}행 JSON 오류: {exc}")
            continue
        if not isinstance(obj, dict):
            errors.append(f"dataset/dpo.jsonl {n}행: 객체여야 합니다")
            continue
        prompt = obj.get("prompt")
        chosen = obj.get("chosen")
        rejected = obj.get("rejected")
        if not all(isinstance(v, str) and v.strip() for v in (prompt, chosen, rejected)):
            errors.append(f"dataset/dpo.jsonl {n}행: prompt·chosen·rejected 문자열이 필요합니다")
            continue
        if chosen.strip() == rejected.strip():
            errors.append(f"dataset/dpo.jsonl {n}행: chosen과 rejected가 같습니다")
            continue
        pairs.append({
            "prompt": prompt.strip(),
            "chosen": chosen.strip(),
            "rejected": rejected.strip(),
            "source": "pack_dpo",
            **({"type": obj["type"]} if isinstance(obj.get("type"), str) else {}),
        })
    return pairs, errors


def build_preferences(pack_dir: Path, *, previous_results: dict | None = None,
                      groups: dict | None = None) -> tuple[dict, list[str]]:
    """팩 DPO 파일 + 앞 런 실패 마이닝 쌍을 중복 제거해 정규 선호도 데이터셋을 만든다."""
    manual, errors = load_pack_preferences(pack_dir)
    if errors:
        return {"version": "", "rows": [], "jsonl": b"", "counts": {}}, errors
    mined = mine_from_results(previous_results, groups or {}) if previous_results else []
    seen = set()
    rows = []
    for row in (*mined, *manual):
        key = (row["prompt"], row["chosen"], row["rejected"])
        if key in seen:
            continue
        seen.add(key)
        rows.append(row)
    if not rows:
        return {"version": "", "rows": [], "jsonl": b"", "counts": {"mined": 0, "manual": 0}}, [
            "선호도 학습 쌍이 없습니다 — dataset/dpo.jsonl을 작성하거나 실패 문항이 있는 SFT 런을 이어받으세요."
        ]
    jsonl = ("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n").encode("utf-8")
    return {
        "version": hashlib.sha256(jsonl).hexdigest()[:12],
        "rows": rows,
        "jsonl": jsonl,
        "counts": {
            "mined": sum(1 for r in rows if r.get("source") == "mined_eval"),
            "manual": sum(1 for r in rows if r.get("source") != "mined_eval"),
            "total": len(rows),
        },
    }, []
