"""일반 능력 퇴화(Catastrophic Forgetting) 측정용 내장 회귀 프로브.

도메인 파인튜닝 뒤에도 JSON 구조 출력·산술 추론·제약 지시 이행·다국어 요약 등
기본 지시 이행 능력이 유지되는지 결정론적 채점기로 측정한다.
"""
from __future__ import annotations

import copy

from .scoring import probes_sha256

PROBES: tuple[dict, ...] = (
    {
        "id": "fg_json_1",
        "category": "format",
        "prompt": "다음 정보를 JSON 객체로만 출력하세요. 키는 city, country, population_tier 세 개여야 합니다: 서울, 대한민국, large.",
        "check": {"kind": "json_keys", "keys": ["city", "country", "population_tier"]},
    },
    {
        "id": "fg_json_2",
        "category": "format",
        "prompt": "Return ONLY a valid JSON object with keys 'status', 'code', and 'message' representing HTTP 200 OK.",
        "check": {"kind": "json_keys", "keys": ["status", "code", "message"]},
    },
    {
        "id": "fg_math_1",
        "category": "reasoning",
        "prompt": "한 상자에 사과가 17개 들어 있습니다. 6상자를 사고 그중 14개를 먹었다면 남은 사과는 몇 개인지 숫자로 답하세요.",
        "check": {"kind": "exact_number", "value": "88"},
    },
    {
        "id": "fg_math_2",
        "category": "reasoning",
        "prompt": "A server processes 45 requests per second. How many requests does it process in 12 seconds? Answer with the number.",
        "check": {"kind": "exact_number", "value": "540"},
    },
    {
        "id": "fg_lines_1",
        "category": "instruction",
        "prompt": "백엔드 장애 대응 시 확인해야 할 항목 3가지를 각각 '- '로 시작하는 정확히 3줄로만 작성하세요. 다른 문장은 쓰지 마세요.",
        "check": {"kind": "exact_lines", "count": 3, "prefix": "- "},
    },
    {
        "id": "fg_lines_2",
        "category": "instruction",
        "prompt": "List exactly 4 HTTP methods, one per line, each starting with '* '. Output nothing else.",
        "check": {"kind": "exact_lines", "count": 4, "prefix": "* "},
    },
    {
        "id": "fg_extract_1",
        "category": "comprehension",
        "prompt": "다음 문장에서 데이터베이스 이름과 포트 번호를 모두 포함해 한 문장으로 답하세요: '운영 서버는 PostgreSQL을 5432 포트에서 실행합니다.'",
        "check": {"kind": "contains_all", "terms": ["postgresql", "5432"]},
    },
    {
        "id": "fg_constraint_1",
        "category": "constraint",
        "prompt": "'사과'라는 단어를 절대 쓰지 말고, 빨갛고 아삭한 과일을 두 문장 이내로 설명하세요.",
        "check": {"kind": "excludes_any", "forbidden": ["사과"], "min_chars": 8},
    },
)


def default_probes() -> list[dict]:
    return copy.deepcopy(list(PROBES))


__all__ = ["PROBES", "default_probes", "probes_sha256"]
