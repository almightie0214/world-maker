"""Shared scoring rules, uploaded unchanged as kiln_scoring on the runtime."""

import hashlib
import json
import re
from collections import defaultdict


def fact_score_v1(answer, checklist):
    if not checklist:
        return None
    return sum(keyword in answer for keyword in checklist) / len(checklist)


def fact_score_v2(answer, checklist, groups):
    if not checklist:
        return None
    compact = re.sub(r"\s+", "", answer)
    hits = sum(any(re.sub(r"\s+", "", expression) in compact
                   for expression in (keyword, *groups.get(keyword, ())))
               for keyword in checklist)
    return hits / len(checklist)


def has_cjk(answer):
    return bool(re.search(r"[\u4e00-\u9fff]", answer))


def type_averages(items, side, scorer):
    """scorer(answer, checklist); side is base or adpt. Omit empty scores."""
    scores = defaultdict(list)
    for item in items:
        score = scorer(item[side + "_ans"], item["checklist"])
        if score is not None:
            scores[item["type"]].append(score)
    return {kind: round(sum(values) / len(values), 3) for kind, values in scores.items()}


def groups_sha256(groups):
    raw = json.dumps(groups, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def groups_errors(obj):
    if not isinstance(obj, dict):
        return ["scoring-groups: {keyword: [expressions]} \uac1d\uccb4\uac00 \uc544\ub2d9\ub2c8\ub2e4"]
    errors = []
    for keyword, expressions in obj.items():
        if not isinstance(keyword, str) or not re.sub(r"\s+", "", keyword):
            errors.append(f"scoring-groups: \ud0a4\uc6cc\ub4dc \uc624\ub958 {keyword!r}")
        if not isinstance(expressions, list) or not expressions:
            errors.append(f"scoring-groups {keyword!r}: \ube44\uc5b4 \uc788\uc9c0 \uc54a\uc740 \ud45c\ud604 \ubaa9\ub85d \ud544\uc694")
        elif any(not isinstance(expression, str) or not re.sub(r"\s+", "", expression)
                 for expression in expressions):
            errors.append(f"scoring-groups {keyword!r}: \uacf5\ubc31\uc774 \uc544\ub2cc \ubb38\uc790\uc5f4 \ud45c\ud604 \ud544\uc694")
    return errors


def _extract_json_object(answer):
    text = (answer or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S | re.I)
    candidates = [fence.group(1)] if fence else []
    candidates.append(text)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start:end + 1])
    for candidate in candidates:
        try:
            obj = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def grade_probe(answer, check):
    """Deterministic auto-grader for catastrophic-forgetting regression probes."""
    text = answer or ""
    kind = check.get("kind")
    if kind == "json_keys":
        obj = _extract_json_object(text)
        keys = check.get("keys") or []
        if obj is None or not keys:
            return 0.0
        present = sum(1 for k in keys if k in obj and obj[k] not in (None, ""))
        return round(present / len(keys), 4)
    if kind == "exact_number":
        value = str(check.get("value", ""))
        if not value:
            return 0.0
        pattern = r"(?<![\w.,+-])" + re.escape(value) + r"(?!\w|[.,]\d)"
        return 1.0 if re.search(pattern, text) else 0.0
    if kind == "exact_lines":
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        expected = int(check.get("count", 0))
        prefix = check.get("prefix", "")
        if len(lines) != expected:
            return 0.0
        if prefix and not all(line.startswith(prefix) for line in lines):
            return 0.0
        return 1.0
    if kind == "contains_all":
        terms = check.get("terms") or []
        if not terms:
            return 0.0
        compact = re.sub(r"\s+", "", text).lower()
        hits = sum(1 for term in terms if re.sub(r"\s+", "", str(term)).lower() in compact)
        return round(hits / len(terms), 4)
    if kind == "excludes_any":
        forbidden = check.get("forbidden") or []
        min_chars = int(check.get("min_chars", 1))
        if len(text.strip()) < min_chars:
            return 0.0
        lowered = text.lower()
        return 0.0 if any(str(bad).lower() in lowered for bad in forbidden) else 1.0
    raise ValueError(f"Unknown probe check kind: {kind!r}")


def forgetting_summary(items, max_drop=0.10):
    """Aggregate general-capability retention between base model and fine-tuned adapter."""
    if not items:
        return None
    base = round(sum(float(item["base_score"]) for item in items) / len(items), 3)
    adapter = round(sum(float(item["adpt_score"]) for item in items) / len(items), 3)
    delta = round(adapter - base, 3)
    retention = round(adapter / base, 3) if base > 0 else None
    return {
        "count": len(items),
        "base": base,
        "adapter": adapter,
        "delta": delta,
        "retention": retention,
        "pass": -delta <= max_drop,
    }


def probes_sha256(probes):
    raw = json.dumps(probes, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
