"""이름 테스트 판정과 보고서. 파일 쓰기는 호출자의 책임이다."""

from .scoring import fact_score_v1, fact_score_v2, forgetting_summary, has_cjk, type_averages

TYPES = ("재현", "적용", "경계")


def verdict(items, integrity, groups):
    """재계산한 v2 평균으로 판정하고 양쪽의 한자 혼입 문항을 센다."""
    def scorer(answer, checklist):
        return fact_score_v2(answer, checklist, groups)

    base = type_averages(items, "base", scorer)
    adapter = type_averages(items, "adpt", scorer)
    by_type = {}
    for kind in TYPES:
        before = base.get(kind, 0)
        after = adapter.get(kind, 0)
        by_type[kind] = {"base": before, "adapter": after, "pass": after >= before}
    passed = bool(items) and all(row["pass"] for row in by_type.values())
    if integrity["problems"]:
        passed = None
    out = {
        "pass": passed,
        "by_type": by_type,
        "cjk": {
            "base": sum(has_cjk(item["base_ans"]) for item in items),
            "adapter": sum(has_cjk(item["adpt_ans"]) for item in items),
        },
    }
    fg = forgetting_summary(integrity.get("forgetting") or [])
    if fg is not None:
        out["forgetting"] = fg
    return out


def _cell(value):
    """문항과 실행 값이 Markdown 표의 행 경계를 바꾸지 않게 한다."""
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _score(value):
    return "—" if value is None else f"{value:.3f}"


def _num(value, suffix=""):
    return "—" if value is None else f"{value}{suffix}"


def render(meta, integrity, items, groups, judge=None):
    """판정, 실행 정보, 무결성, 텔레메트리, 퇴화 측정, (선택) Judge, 유형별·문항별 점수를 Markdown으로 만든다."""
    result = verdict(items, integrity, groups)
    label = {True: "합격", False: "불합격", None: "판정 없음"}[result["pass"]]
    run = meta.get("kiln_run", {})
    lines = [
        "# 이름 테스트 리포트",
        "",
        f"판정: **{label}**",
        "",
        "## 실행 정보",
        "",
        "| 항목 | 값 |",
        "|---|---|",
        f"| 모델 | {_cell(meta.get('model', '기록 없음'))} |",
        f"| GPU | {_cell(meta.get('gpu', '기록 없음'))} |",
        f"| 실제 GPU | {_cell(meta.get('gpu_name', '기록 없음'))} |",
        f"| 데이터셋 버전 | {_cell(meta.get('dataset_version', '기록 없음'))} |",
    ]
    if meta.get("method") or run.get("method"):
        lines.append(f"| 학습 방식 | {_cell((meta.get('method') or run.get('method')).upper())} |")
    if run.get("train_count") is not None:
        lines.append(f"| 학습/검증 분할 | {run.get('train_count')} / {run.get('val_count', 0)} |")
    lines.extend([
        f"| 학습 시간(초) | {_cell(run.get('train_seconds', '기록 없음'))} |",
        f"| 첫 손실 | {_cell(run.get('loss_first', '기록 없음'))} |",
        f"| 마지막 손실 | {_cell(run.get('loss_last', '기록 없음'))} |",
    ])
    if run.get("eval_loss_best") is not None:
        lines.append(f"| 최적 검증 손실 (에포크) | {_cell(run['eval_loss_best'])} (epoch {_cell(run.get('best_epoch', '—'))}) |")
    if run.get("reward_margin_last") is not None:
        lines.append(f"| 마지막 보상 마진 | {_cell(run['reward_margin_last'])} |")

    lines.extend([
        "",
        "## 무결성",
        "",
        "무결성: " + ("실패 — 판정의 근거로 쓰지 않습니다." if integrity["problems"] else "통과"),
    ])
    for problem in integrity["problems"]:
        lines.append(f"- 문제: {_cell(problem)}")
    for warning in integrity["warnings"]:
        lines.append(f"- 경고: {_cell(warning)}")

    telemetry = run.get("telemetry")
    if isinstance(telemetry, dict):
        lines.extend([
            "",
            "## 토큰 · 지연 비교 (정본 내재화 효과)",
            "",
            "| 지표 | 기준선 (Base+정본) | 어댑터 (정본 제거) | 변화 |",
            "|---|---:|---:|---:|",
            f"| 평균 입력 토큰 | {_num(telemetry.get('base_avg_input_tokens'))} "
            f"| {_num(telemetry.get('adpt_avg_input_tokens'))} "
            f"| {_num(telemetry.get('input_token_reduction_pct'), '% 절감') if telemetry.get('input_token_reduction_pct') is not None else '—'} |",
            f"| 평균 출력 토큰 | {_num(telemetry.get('base_avg_output_tokens'))} "
            f"| {_num(telemetry.get('adpt_avg_output_tokens'))} | — |",
            f"| 평균 응답 지연(ms) | {_num(telemetry.get('base_avg_latency_ms'))} "
            f"| {_num(telemetry.get('adpt_avg_latency_ms'))} | — |",
        ])

    lines.extend([
        "",
        "## 한자 혼입",
        "",
        f"기준선: {result['cjk']['base']}문항 / 어댑터: {result['cjk']['adapter']}문항",
        "",
        "## 유형별 점수",
        "",
        "| 유형 | 기준선 v2 | 어댑터 v2 | 기준선 v1 | 어댑터 v1 | 판정 |",
        "|---|---:|---:|---:|---:|---|",
    ])
    base_v1 = type_averages(items, "base", fact_score_v1)
    adpt_v1 = type_averages(items, "adpt", fact_score_v1)
    for kind, row in result["by_type"].items():
        type_label = "합격" if row["pass"] else "불합격"
        lines.append(
            f"| {kind} | {_score(row['base'])} | {_score(row['adapter'])} "
            f"| {_score(base_v1.get(kind, 0))} | {_score(adpt_v1.get(kind, 0))} | {type_label} |"
        )

    fg_items = integrity.get("forgetting") or []
    fg_sum = result.get("forgetting")
    if fg_items and fg_sum:
        fg_label = "유지" if fg_sum["pass"] else "퇴화 경고"
        lines.extend([
            "",
            "## 일반 능력 퇴화 (Catastrophic Forgetting)",
            "",
            f"판정: **{fg_label}** (기준선 {fg_sum['base']:.3f} → 어댑터 {fg_sum['adapter']:.3f}, "
            f"변화 {fg_sum['delta']:+.3f}, 유지율 {_score(fg_sum['retention'])})",
            "",
            "| id | 분류 | 기준선 | 어댑터 |",
            "|---|---|---:|---:|",
        ])
        for probe in fg_items:
            lines.append(
                f"| {_cell(probe['id'])} | {_cell(probe.get('category', '—'))} "
                f"| {_score(probe.get('base_score'))} | {_score(probe.get('adpt_score'))} |"
            )

    if isinstance(judge, dict):
        summary = judge.get("summary") or {}
        lines.extend([
            "",
            "## LLM-as-a-Judge 평가",
            "",
            f"심판 모델: `{_cell(judge.get('model', '기록 없음'))}` · "
            f"승률(어댑터 vs 기준선): **{_num(summary.get('adapter_win_rate_pct'), '%')}** "
            f"(어댑터 승 {summary.get('adapter_wins', 0)} / 무승부 {summary.get('ties', 0)} / 기준선 승 {summary.get('base_wins', 0)})",
            "",
            "| 루브릭 축 (1~5) | 기준선 평균 | 어댑터 평균 | 차이 |",
            "|---|---:|---:|---:|",
        ])
        for axis, vals in (summary.get("rubric") or {}).items():
            lines.append(
                f"| {_cell(axis)} | {_score(vals.get('base'))} | {_score(vals.get('adapter'))} "
                f"| {vals.get('delta', 0):+.3f} |"
            )

    lines.extend([
        "",
        "## 문항별 v2 점수",
        "",
        "| id | 유형 | 질문 | 기준선 v2 | 어댑터 v2 |",
        "|---|---|---|---:|---:|",
    ])
    for item in items:
        base = fact_score_v2(item["base_ans"], item["checklist"], groups)
        adapter = fact_score_v2(item["adpt_ans"], item["checklist"], groups)
        lines.append(
            f"| {_cell(item['id'])} | {_cell(item['type'])} | {_cell(item['question'])} "
            f"| {_score(base)} | {_score(adapter)} |"
        )
    return "\n".join(lines) + "\n"
