"""회수한 정규 결과를 원본 평가 문항과 공용 채점 규칙으로 검증한다."""

from .scoring import fact_score_v1, fact_score_v2, grade_probe, groups_sha256, has_cjk, probes_sha256


def _score_matches(actual, expected):
    if expected is None:
        return actual is None
    return (type(actual) in (int, float) and -1 <= actual <= 2
            and abs(actual - expected) <= 1e-9)


def verify(payload, *, eval_items, groups, dataset_version, model, previous,
           forgetting_probes=None):
    """반환 items는 원본 문항·답변·재계산 점수다. 입력을 변경하지 않는다.

    previous[*].results는 results.json의 정규 payload({kiln_run, items})다.
    옛 목록 형식의 결과를 읽지 않는다.
    """
    problems, warnings, items = [], [], []
    result = {"problems": problems, "warnings": warnings, "items": items}
    if not isinstance(payload, dict):
        problems.append("결과는 kiln_run 헤더와 items 목록을 가진 객체여야 합니다")
        return result
    header = payload.get("kiln_run")
    if not isinstance(header, dict):
        problems.append("kiln_run 헤더가 없거나 객체가 아닙니다")
    else:
        for key, expected in (("dataset_version", dataset_version),
                              ("scoring_groups_sha256", groups_sha256(groups)), ("model_id", model)):
            if header.get(key) != expected:
                problems.append(f"kiln_run.{key} 불일치: {header.get(key)!r} ≠ {expected!r}")
    raw_items = payload.get("items")
    if not isinstance(raw_items, list):
        problems.append("items가 목록이 아닙니다")
        return result

    expected_items = {item["id"]: item for item in eval_items}
    seen = set()
    for n, raw in enumerate(raw_items, 1):
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            problems.append(f"결과 #{n}: 문항 객체 또는 문자열 id가 없습니다")
            continue
        iid = raw["id"]
        if iid in seen:
            problems.append(f"결과 {iid}: 문항 id 중복")
            continue
        seen.add(iid)
        if iid not in expected_items:
            continue  # 아래의 id 집합 비교에서 알린다
        source = expected_items[iid]
        item = dict(source)
        for key in ("type", "question", "checklist"):
            if raw.get(key) != source[key]:
                problems.append(f"결과 {iid}: {key}가 평가 원본과 다릅니다")
        for side in ("base", "adpt"):
            answer = raw.get(side + "_ans")
            if not isinstance(answer, str) or not answer.strip():
                problems.append(f"결과 {iid}: {side}_ans가 없거나 비어 있습니다")
                answer = ""
            item[side + "_ans"] = answer
            scores = {"v1": fact_score_v1(answer, source["checklist"]),
                      "v2": fact_score_v2(answer, source["checklist"], groups), "cjk": has_cjk(answer)}
            for metric, expected in scores.items():
                key = side + "_" + metric
                actual = raw.get(key)
                if metric == "cjk":
                    matches = type(actual) is bool and actual == expected
                else:
                    matches = _score_matches(actual, expected)
                if key not in raw or not matches:
                    problems.append(f"결과 {iid}: {key} 불일치 (내장 {actual!r}, 재계산 {expected!r})")
                item[key] = expected
            for stat_key in ("ms", "input_tokens", "output_tokens"):
                full_key = f"{side}_{stat_key}"
                if full_key in raw:
                    item[full_key] = raw[full_key]
        items.append(item)
    if seen != set(expected_items):
        problems.append(f"문항 id 집합 불일치: 누락 {sorted(set(expected_items) - seen)}, "
                        f"추가 {sorted(seen - set(expected_items))}")

    # 일반 능력 퇴화(Catastrophic Forgetting) 프로브 검증 (선택 포함)
    if forgetting_probes is not None or "forgetting" in payload:
        fg_out = []
        result["forgetting"] = fg_out
        if forgetting_probes is not None and isinstance(header, dict):
            want_sha = probes_sha256(forgetting_probes)
            if header.get("forgetting_sha256") != want_sha:
                problems.append(f"kiln_run.forgetting_sha256 불일치: {header.get('forgetting_sha256')!r} ≠ {want_sha!r}")
        raw_fg = payload.get("forgetting")
        if not isinstance(raw_fg, list):
            problems.append("forgetting이 목록이 아닙니다")
        else:
            expected_fg = ({p["id"]: p for p in forgetting_probes}
                           if forgetting_probes is not None
                           else {p["id"]: p for p in raw_fg if isinstance(p, dict) and isinstance(p.get("id"), str)})
            seen_fg = set()
            for n, raw in enumerate(raw_fg, 1):
                if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
                    problems.append(f"퇴화 프로브 #{n}: 객체 또는 문자열 id가 없습니다")
                    continue
                pid = raw["id"]
                if pid in seen_fg:
                    problems.append(f"퇴화 프로브 {pid}: id 중복")
                    continue
                seen_fg.add(pid)
                if pid not in expected_fg:
                    continue
                source = expected_fg[pid]
                probe = dict(source)
                try:
                    grade_probe("", source["check"])
                except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
                    problems.append(f"퇴화 프로브 {pid}: check 오류 ({exc})")
                    continue
                if forgetting_probes is not None:
                    for key in ("category", "prompt", "check"):
                        if raw.get(key) != source[key]:
                            problems.append(f"퇴화 프로브 {pid}: {key}가 원본과 다릅니다")
                for side in ("base", "adpt"):
                    ans = raw.get(side + "_ans")
                    if not isinstance(ans, str):
                        problems.append(f"퇴화 프로브 {pid}: {side}_ans가 문자열이 아닙니다")
                        ans = ""
                    probe[side + "_ans"] = ans
                    try:
                        expected_score = grade_probe(ans, source["check"])
                    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
                        problems.append(f"퇴화 프로브 {pid}: check 오류 ({exc})")
                        expected_score = 0.0
                    actual_score = raw.get(side + "_score")
                    if (side + "_score") not in raw or not _score_matches(actual_score, expected_score):
                        problems.append(
                            f"퇴화 프로브 {pid}: {side}_score 불일치 (내장 {actual_score!r}, 재계산 {expected_score!r})")
                    probe[side + "_score"] = expected_score
                fg_out.append(probe)
            if forgetting_probes is not None and seen_fg != set(expected_fg):
                problems.append(
                    f"퇴화 프로브 id 집합 불일치: 누락 {sorted(set(expected_fg) - seen_fg)}, "
                    f"추가 {sorted(seen_fg - set(expected_fg))}")

    # id 순서로 정렬한 전체 답변을 비교한다. 일부 문항만 같은 것은 오염 경고가 아니다.
    answers = sorted((item["id"], item["adpt_ans"]) for item in items)
    if answers and len(items) == len(expected_items):
        for old in previous:
            if old["dataset_version"] == dataset_version:
                continue
            old_answers = sorted((item["id"], item["adpt_ans"]) for item in old["results"]["items"])
            if answers == old_answers:
                warnings.append(f"오염 의심: 다른 데이터셋 버전의 런 {old['run']}과 어댑터 답변이 전부 같습니다")
    return result
