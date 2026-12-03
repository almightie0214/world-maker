"""팩의 모든 학습 런(SFT / 이어 학습 / DPO / ORPO)을 교차 비교하는 벤치마크 집계기."""
from __future__ import annotations

import json
from pathlib import Path

from .report import TYPES
from .scoring import forgetting_summary


def _avg_types(by_type: dict, side: str) -> float | None:
    vals = [row[side] for kind in TYPES if (row := by_type.get(kind)) and row.get(side) is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def summarize_pack(pack_dir: Path, metas: list[dict]) -> dict:
    """팩의 모든 완료 런 메타·결과·심판·내보내기를 하나의 비교 표 데이터로 합친다."""
    rows = []
    for meta in metas:
        run_id = meta["run"]
        run_dir = Path(pack_dir) / "runs" / run_id
        kiln_run = meta.get("kiln_run") or {}
        by_type = meta.get("by_type") or {}
        telemetry = kiln_run.get("telemetry") or {}

        fg_sum = meta.get("forgetting")
        if fg_sum is None:
            res_path = run_dir / "results.json"
            if res_path.is_file():
                try:
                    payload = json.loads(res_path.read_bytes())
                    fg_sum = forgetting_summary(payload.get("forgetting") or [])
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    fg_sum = None

        judge_sum = meta.get("judge")
        if judge_sum is None:
            j_path = run_dir / "judge.json"
            if j_path.is_file():
                try:
                    judge_sum = json.loads(j_path.read_bytes()).get("summary")
                    if not isinstance(judge_sum, dict):
                        judge_sum = None
                except (OSError, ValueError, TypeError, AttributeError):
                    judge_sum = None

        exports_dir = run_dir / "exports"
        exports = sorted(p.name for p in exports_dir.glob("*.gguf") if p.is_file()) if exports_dir.is_dir() else []

        rows.append({
            "run": run_id,
            "at": meta.get("at"),
            "pack_version": meta.get("pack_version"),
            "dataset_version": meta.get("dataset_version"),
            "round": meta.get("round", 1),
            "method": meta.get("method") or kiln_run.get("method") or "sft",
            "resumed_from": meta.get("resumed_from"),
            "model": meta.get("model"),
            "gpu": meta.get("gpu"),
            "verified": meta.get("verified"),
            "pass": meta.get("pass"),
            "base_v2_avg": _avg_types(by_type, "base"),
            "adapter_v2_avg": _avg_types(by_type, "adapter"),
            "by_type": by_type,
            "loss_last": kiln_run.get("loss_last"),
            "eval_loss_best": kiln_run.get("eval_loss_best"),
            "best_epoch": kiln_run.get("best_epoch"),
            "train_seconds": kiln_run.get("train_seconds"),
            "cu_used": meta.get("cu_used"),
            "input_token_reduction_pct": telemetry.get("input_token_reduction_pct"),
            "base_avg_latency_ms": telemetry.get("base_avg_latency_ms"),
            "adpt_avg_latency_ms": telemetry.get("adpt_avg_latency_ms"),
            "forgetting": fg_sum,
            "judge": judge_sum,
            "exports": exports,
        })
    return {"count": len(rows), "runs": rows, "markdown": render_markdown(rows)}


def _fmt(val, suffix=""):
    if val is None:
        return "—"
    if isinstance(val, float):
        return f"{val:.3f}{suffix}" if suffix == "" else f"{val}{suffix}"
    return f"{val}{suffix}"


def render_markdown(rows: list[dict]) -> str:
    if not rows:
        return "# Kiln 벤치마크 요약\n\n아직 등록된 학습 런이 없습니다.\n"
    lines = [
        "# Kiln 벤치마크 요약",
        "",
        "| 런 | 회차 | 방식 | 모델 | 판정 | v2 (기준→어댑터) | 재현 | 적용 | 경계 | 퇴화 변화 | 입력 토큰 절감 | 심판 승률 | CU |",
        "|---|---:|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        verdict = "판정 없음" if row["verified"] is not True or row["pass"] is None else ("합격" if row["pass"] else "불합격")
        bt = row.get("by_type") or {}
        fg = row.get("forgetting") or {}
        fg_text = f"{fg['delta']:+.3f}" if fg.get("delta") is not None else "—"
        j = row.get("judge") or {}
        j_text = f"{j['adapter_win_rate_pct']}%" if j.get("adapter_win_rate_pct") is not None else "—"
        tok = f"{row['input_token_reduction_pct']}%" if row.get("input_token_reduction_pct") is not None else "—"
        v2_pair = f"{_fmt(row['base_v2_avg'])} → {_fmt(row['adapter_v2_avg'])}"
        lines.append(
            f"| `{row['run']}` | {row['round']} | {row['method'].upper()} | `{row['model']}` | {verdict} "
            f"| {v2_pair} | {_fmt((bt.get('재현') or {}).get('adapter'))} "
            f"| {_fmt((bt.get('적용') or {}).get('adapter'))} | {_fmt((bt.get('경계') or {}).get('adapter'))} "
            f"| {fg_text} | {tok} | {j_text} | {_fmt(row.get('cu_used'))} |"
        )
    return "\n".join(lines) + "\n"
