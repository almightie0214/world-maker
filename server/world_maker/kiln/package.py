"""감사 ok인 팩에서 굽기에 필요한 네 입력을 읽는다. 파일을 쓰지 않는다."""

import json
from pathlib import Path

from .scoring import groups_errors


def load(pack_dir):
    """(package, errors). 필드·유형·개수 검사는 팩 감사가 맡는다."""
    root = Path(pack_dir)
    errors = []

    def text(name):
        try:
            return (root / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            errors.append(f"{name} 없음")
        except (OSError, UnicodeError) as exc:
            errors.append(f"{name} 읽기 오류: {exc}")
        return None

    def rows(name):
        raw = text(name)
        parsed = []
        if raw is not None:
            for n, line in enumerate(raw.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    parsed.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    errors.append(f"{name} {n}행 JSON 오류: {exc}")
        return parsed

    canon = text("canon.md")
    items = rows("dataset/items.jsonl")
    eval_items = rows("dataset/eval.jsonl")
    raw_groups = text("dataset/scoring-groups.json")
    groups = None
    if raw_groups is not None:
        try:
            groups = json.loads(raw_groups)
        except json.JSONDecodeError as exc:
            errors.append(f"dataset/scoring-groups.json JSON 오류: {exc}")
        else:
            errors.extend(f"dataset/scoring-groups.json: {error}" for error in groups_errors(groups))
    # 그룹 모양 오류가 있어도 문항과 키워드를 짚는다. 다른 입력 스키마는 감사의 책임이다.
    for item in eval_items:
        for keyword in item["checklist"]:
            if not isinstance(groups, dict) or keyword not in groups:
                errors.append(f"평가 {item['id']}: 체크리스트 {keyword!r} 의 동의 표현 그룹 없음")
            elif groups_errors({keyword: groups[keyword]}):
                errors.append(f"평가 {item['id']}: 체크리스트 {keyword!r} 의 동의 표현 그룹 오류")
    return {"canon": canon, "items": items, "eval": eval_items, "groups": groups}, errors
