"""팩 원본 생성: 접수 snapshot, 초안, 감사와 같은 판정, 잠금 안 자동 쓰기."""
from __future__ import annotations

import copy
import json
from collections import Counter

from ..core import JobError
from ..genbackend import CommandBackend
from ..packs import CANON, DATASET, REGISTRY, digest
from ..store import encode_record
from .factory import (
    EVAL_COUNTS,
    EVAL_FIELDS,
    _check_canon,
    _check_coverage,
    _is_str_list,
    _norm,
    _voice,
    cell_counts,
    check_item,
    emit,
    item_env,
    pair_counts,
    write_manifest,
)

TARGETS = {
    "concept": (), "canon": CANON, "coverage": (DATASET[0],),
    "items": (DATASET[1],), "eval": DATASET[2:], "world": (),
}
PACKLESS = ("concept", "world")  # 팩 없이 slots만 받는 단계
INPUTS = {"concept": (), "world": (), "canon": ("concept.json",), "coverage": CANON,
          "items": (*CANON, DATASET[0], DATASET[1]), "eval": CANON}
SLOTS = ("genre", "world", "lore")


def rows(data: bytes) -> list:
    return [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]


def jsonl(items: list) -> bytes:
    return b"".join((json.dumps(it, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
                    for it in items)


def append_items(old: bytes, items: list) -> bytes:
    return old + (b"\n" if old and not old.endswith(b"\n") else b"") + jsonl(items)


def _item_lines(data: bytes) -> list:
    """감사 수정의 현재 항목을 검증하고, 교체 때 보존할 원문 줄과 함께 반환한다."""
    lines = []
    for n, line in enumerate(data.splitlines(keepends=True), 1):
        try:
            text = line.decode("utf-8")
            item = json.loads(text) if text.strip() else None
        except ValueError as e:
            raise JobError(f"fix 입력 {DATASET[1]} {n}행: UTF-8·JSON 형식 오류: {e}") from e
        if text.strip() and (not isinstance(item, dict) or not isinstance(item.get("id"), str)):
            raise JobError(f"fix 입력 {DATASET[1]} {n}행: 문자열 id가 있는 항목 객체여야 합니다.")
        lines.append((line, item))
    return lines


def replace_items(old: bytes, replacements: dict) -> bytes:
    """교체하지 않는 줄은 공백·줄바꿈까지 원문 그대로 둔다."""
    lines = []
    for line, item in _item_lines(old):
        iid = item["id"] if item is not None else None
        if iid in replacements:
            ending = b"\r\n" if line.endswith(b"\r\n") else line[-1:] if line.endswith((b"\n", b"\r")) else b""
            line = jsonl([replacements[iid]]).rstrip(b"\n") + ending
        lines.append(line)
    return b"".join(lines)


def untouched_auto(world, pack, item, *, drafts=None) -> bool:
    """표시가 아니라 성공한 자동 생성 초안과 JSON 내용을 대조한다. 근거가 없으면 보호한다."""
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return False
    origin = item.get("origin")
    if not isinstance(origin, dict) or origin.get("mode") != "auto":
        return False
    jid = origin.get("from_job")
    if not isinstance(jid, str):
        return False
    # 한 호출 안에서만 공유하고, 다음 접수·실행에는 대조 근거를 다시 읽는다.
    drafts = {} if drafts is None else drafts
    key = (pack, jid)
    if key not in drafts:
        drafts[key] = set()
        source = world.jobs.get(jid)
        if (source and source["kind"] == "factory.generate" and source["state"] == "succeeded"
                and source["params"].get("pack") == pack
                and (source.get("conditions") or {}).get("mode") == "auto"
                and (source.get("conditions") or {}).get("target") == "items"):
            try:
                draft = rows(world.packs._draft(source, DATASET[1]))
                drafts[key] = {json.dumps(it, sort_keys=True) for it in draft if isinstance(it, dict)}
            except (JobError, OSError, ValueError):
                pass
    return json.dumps(item, sort_keys=True) in drafts[key]


def item_cells(cov: dict, existing: list) -> list[dict]:
    """경계 셀의 남은 몫을 단일 요소 셀에서 먼저 예약한다."""
    got, pairs = cell_counts(existing), pair_counts(existing, cov["pairs"])
    remaining_pairs = {(p, f): max(0, n - pairs[p, f])
                       for p, per in cov["pairs"].items() for f, n in per.items()}
    planned = []
    for code, per in cov["cells"].items():
        for fmt, want in per.items():
            reserved = sum(n for (pair, f), n in remaining_pairs.items()
                           if f == fmt and code in pair.split("+"))
            n = max(0, want - got[code, fmt] - reserved)
            if n:
                planned.append({"element": code, "format": fmt, "count": n})
    planned.extend({"element": p, "format": f, "count": n}
                   for (p, f), n in remaining_pairs.items() if n)
    return planned


def _read_snapshot(world, pack, target):
    packs = world.packs
    meta = packs._load(pack)
    data, inputs, registry = {}, {}, {}
    for name in INPUTS[target]:
        if name not in meta["files"]:
            if name == DATASET[1]:
                continue
            raise JobError(f"생성 입력 없음: {name}")
        raw, sha = packs.read(pack, name)
        data[name], inputs[name] = raw, sha
    if target == "items":
        for name in REGISTRY:
            path = packs.root / name
            raw = path.read_bytes() if path.is_file() else None
            registry[name] = digest(raw) if raw is not None else None
            if raw is not None:
                data[name] = raw
        if registry["_tags.json"] is None:
            raise JobError("생성 입력 없음: _tags.json")
    expect = {name: digest((packs.path(pack) / name).read_bytes())
              if name in meta["files"] else None
              for name in set(INPUTS[target]) | set(TARGETS[target])}
    return meta, data, inputs, registry, expect


def empty_cells(world, pack) -> list:
    """접수와 실행이 함께 쓰는, 지금 팩의 남은 항목 셀 계획."""
    with world.packs.lock:
        try:
            _, data, _, _, _ = _read_snapshot(world, pack, "items")
            canon, coverage = json.loads(data["canon.json"]), json.loads(data[DATASET[0]])
            if not isinstance(canon, dict) or not isinstance(coverage, dict):
                raise ValueError("canon.json·coverage.json은 객체여야 합니다.")
            errors = []
            elements, _, _ = _check_canon(copy.deepcopy(canon), errors)
            cov = _check_coverage(coverage, elements, errors)
            planned = item_cells(cov, rows(data.get(DATASET[1], b"")))
        except (OSError, ValueError, TypeError, KeyError) as e:
            raise JobError(f"항목 생성 입력 형식 오류: {e}") from e
        if errors:
            raise JobError("; ".join(errors))
        return planned


def _fix_source(world, params, mode):
    if mode != "auto":
        raise JobError("fix는 mode auto에서만 가능합니다.")
    source = world.jobs.get(params["fix"])
    if source and source["kind"] == "factory.audit":
        pack = params.get("pack")
        if (params["target"] != "items" or "cells" in params
                or source["state"] != "succeeded" or source["params"].get("pack") != pack
                or source["result"].get("ok") is not False
                or source["result"].get("pack_version") != world.packs._load(pack)["version"]):
            raise JobError("fix는 같은 팩의 지금 버전을 검사한 오류 감사여야 하며 items·cells 없음만 가능합니다.")
        current = [it for _, it in _item_lines(world.packs.read(pack, DATASET[1])[0]) if it is not None]
        drafts = {}
        if not any(untouched_auto(world, pack, it, drafts=drafts) for it in current):
            raise JobError("fix로 바꿀 고치지 않은 자동 항목이 없습니다.")
        raw = world.packs._draft(source, "audit.json")
        return {"job": source["id"], "kind": "audit", "sha256": digest(raw)}
    if (not source or source["kind"] != "factory.generate" or source["state"] != "succeeded"
            or source["conditions"]["mode"] != "auto"
            or source["conditions"]["target"] != params["target"]
            or source["params"].get("pack") != params.get("pack")
            or not source["result"].get("rejected")):
        raise JobError("fix는 같은 target·pack의 탈락이 있는 성공한 자동 생성 작업이어야 합니다.")
    raw = world.packs._draft(source, "rejected.json")
    return {"job": source["id"], "kind": "rejected", "sha256": digest(raw)}


def _fix_prompt(world, fix):
    source = world.jobs.get(fix["job"])
    name = "audit.json" if fix["kind"] == "audit" else "rejected.json"
    raw = world.packs._draft(source, name)
    if digest(raw) != fix["sha256"]:
        raise JobError(f"fix 접수 뒤 {name}이 바뀌었습니다.")
    if fix["kind"] == "audit":
        return {"audit_errors": json.loads(raw)["errors"]}
    payload = {"rejected": json.loads(raw)}
    target = source["conditions"]["target"]
    names = ("concepts.json",) if target == "concept" else TARGETS[target]
    available = {o["name"] for o in source["outputs"]}
    if not any(name in available for name in names):
        payload["response"] = world.packs._draft(source, "response.txt").decode("utf-8")
    elif target != "items":
        payload["drafts"] = {name: world.packs._draft(source, name).decode("utf-8") for name in names}
    return payload


def validate_generate(world, params: dict, role: str) -> dict:
    target, mode = params.get("target"), params.get("mode", "semi")
    if target not in TARGETS:
        raise JobError(f"target은 {list(TARGETS)} 중 하나여야 합니다.")
    if mode not in ("semi", "auto"):
        raise JobError("생성 mode는 semi·auto만 가능합니다.")
    if not world.config.gen_cmd:
        raise JobError("WORLD_MAKER_GEN_CMD가 설정되지 않았습니다.")
    count = params.get("count", 1)
    if count is None or count < 1:
        raise JobError("count는 양의 정수여야 합니다.")
    slots = params.get("slots", {})
    if slots is None or any(k not in SLOTS or not isinstance(v, str) for k, v in slots.items()):
        raise JobError("slots는 genre·world·lore 문자열 객체여야 합니다.")
    if "world" in params:
        if target not in PACKLESS:
            raise JobError("world는 concept·world 단계에만 지정합니다.")
        # 세계의 지금 값을 접수 때 고정한다. 함께 준 비지 않은 slots는 그 위에 덮는 씨앗이다.
        w = world.packs.find_world(params["world"])
        slots = {k: v for k, v in {"genre": w["genre"], "world": w["name"], "lore": w["lore"], **{
            k: v for k, v in slots.items() if v}}.items() if v}
    try:
        template = (world.config.prompts_dir / f"{target}.md").read_bytes().decode("utf-8")
    except OSError as e:
        raise JobError(f"생성 템플릿을 읽을 수 없습니다: {e}") from e
    conditions = {"target": target, "mode": mode,
                  "backend": {"argv": list(world.config.gen_cmd), "model": world.config.gen_model},
                  "template_sha256": digest(template.encode("utf-8")), "inputs": {}, "registry": {},
                  "expect": {}, "count": count}
    if target in PACKLESS:
        if params.get("pack") or params.get("cells"):
            raise JobError(f"{target}에는 pack·cells를 지정하지 않습니다.")
        if target == "world" and "fix" in params:
            raise JobError("world에는 fix를 지정하지 않습니다.")
        conditions["slots"] = slots
        if "world" in params:
            conditions["world"] = params["world"]
    else:
        with world.packs.lock:
            _, data, inputs, registry, expect = _read_snapshot(world, params.get("pack"), target)
            conditions.update(inputs=inputs, registry=registry, expect=expect)
            if "fix" in params:
                conditions["fix"] = _fix_source(world, params, mode)
            if target == "items" and conditions.get("fix", {}).get("kind") == "audit":
                conditions["cells"] = []
            elif target == "items":
                planned = empty_cells(world, params.get("pack"))
                if params.get("cells") is not None:
                    cells = params["cells"]
                    if any(not isinstance(c, dict) or not isinstance(c.get("element"), str)
                           or not isinstance(c.get("format"), str) for c in cells):
                        raise JobError("cells는 [{element, format}] 목록이어야 합니다.")
                    keys = {(c["element"], c["format"]) for c in cells}
                    available = {(c["element"], c["format"]) for c in planned}
                    if not keys <= available:
                        raise JobError("cells에 배정이 없거나 이미 찬 셀이 있습니다.")
                    planned = [c for c in planned if (c["element"], c["format"]) in keys]
                conditions["cells"] = planned
    if target == "concept" and "fix" in params:
        conditions["fix"] = _fix_source(world, params, mode)
    return {"conditions": conditions, "plan": {"template": template}}


def _snapshot(ctx):
    c = ctx.job["conditions"]
    if c["target"] in PACKLESS:
        return None, {}
    with ctx.world.packs.lock:
        meta, data, inputs, registry, expect = _read_snapshot(ctx.world, ctx.params["pack"], c["target"])
        if inputs != c["inputs"] or registry != c["registry"] or expect != c["expect"]:
            raise JobError("생성 접수 뒤 입력 또는 대상 원본이 바뀌었습니다.")
    return meta, data


def _drafts(target, answer, old, ctx):
    """응답 객체의 단계별 키를 원본과 같은 이름의 결과로 옮긴다."""
    if target == "concept":
        candidates = answer.get("concepts")
        if not isinstance(candidates, list):
            raise JobError("응답 concepts는 [{concept, token}] 목록이어야 합니다.")
        # 준 슬롯은 응답이 옮겨 적은 값이 아니라 접수 값 그대로 컨셉에 남긴다. 세계관이 canon 입력까지 간다.
        given = {k: v for k, v in ctx.job["conditions"].get("slots", {}).items() if v}
        for cand in candidates if given else ():
            concept = cand.get("concept") if isinstance(cand, dict) else None
            if isinstance(concept, dict) and isinstance(concept.get("slots", {}), dict):
                concept["slots"] = {**concept.get("slots", {}), **given}
        return {"concepts.json": encode_record(candidates)}
    if target == "world":
        return {"world.json": encode_record(answer.get("world"))}
    if target == "canon":
        markdown = answer.get("canon.md")
        return {"canon.md": markdown.encode("utf-8") if isinstance(markdown, str) else b"",
                "canon.json": encode_record(answer.get("canon.json"))}
    if target == "coverage":
        return {DATASET[0]: encode_record(answer.get("coverage"))}
    if target == "eval":
        if not isinstance(answer.get("eval"), list):
            raise JobError("응답 eval은 문항 목록이어야 합니다.")
        return {DATASET[2]: jsonl(answer["eval"]), DATASET[3]: encode_record(answer.get("scoring-groups"))}
    items = answer.get("items")
    if not isinstance(items, list) or any(not isinstance(it, dict) for it in items):
        raise JobError("응답 items는 항목 객체 목록이어야 합니다.")
    annotated = [dict(it, origin={"mode": ctx.job["conditions"]["mode"],
                                 "from_job": ctx.id, "edited": False}) for it in items]
    if ctx.job["conditions"].get("fix", {}).get("kind") == "audit":
        replacements = {it["id"]: it for it in annotated if isinstance(it.get("id"), str)}
        return {DATASET[1]: replace_items(old[DATASET[1]], replacements)}
    return {DATASET[1]: append_items(old.get(DATASET[1], b""), annotated)}


def _passing_replacements(ctx, items, raw, env):
    old = [it for _, it in _item_lines(raw) if it is not None]
    existing = {it["id"]: it for it in old}
    old_ids = Counter(it["id"] for it in old)
    ids = Counter(it["id"] for it in items if isinstance(it.get("id"), str))
    reasons, passing, positions = [], {}, {}
    drafts = {}
    for n, it in enumerate(items, 1):
        why, _ = check_item(it, n, env)
        iid = it.get("id")
        previous = existing.get(iid) if isinstance(iid, str) else None
        if previous is None:
            why.append("교체할 기존 id가 없습니다.")
        elif old_ids[iid] != 1:
            why.append("기존 id 중복으로 교체할 항목을 정할 수 없습니다.")
        elif not untouched_auto(ctx.world, ctx.params["pack"], previous, drafts=drafts):
            why.append("고치지 않은 자동 항목만 교체할 수 있습니다.")
        else:
            if it.get("format") != previous["format"]:
                why.append("교체는 format을 유지해야 합니다.")
            if "format" in it and _voice(it) != _voice(previous):
                why.append("교체는 목소리(voice)를 유지해야 합니다.")
            if not _is_str_list(it.get("source_fields")) or set(it["source_fields"]) != set(previous["source_fields"]):
                why.append("교체는 source_fields 집합을 유지해야 합니다.")
            if it.get("skeleton") != previous.get("skeleton"):
                why.append("교체는 skeleton을 유지해야 합니다.")
        if isinstance(iid, str) and ids[iid] != 1:
            why.append("응답 안의 id 중복")
        reasons.append(why)
        if not why:
            passing[iid] = dict(it, origin={"mode": "auto", "from_job": ctx.id, "edited": False})
            positions[iid] = n - 1

    # 응답 순서가 아니라 교체 뒤 전체를 본다. 탈락으로 복원된 원본과의 충돌도 다시 검사한다.
    while passing:
        final = [passing.get(it["id"], it) for it in old]
        counts = {key: Counter(_norm(it[key]) for it in final if isinstance(it.get(key), str))
                  for key in ("prompt", "response")}
        conflicts = {iid: [f"교체 뒤 {key} 본문 중복" for key in counts if counts[key][_norm(it[key])] > 1]
                     for iid, it in passing.items()}
        conflicts = {iid: why for iid, why in conflicts.items() if why}
        if not conflicts:
            break
        for iid, why in conflicts.items():
            reasons[positions[iid]].extend(why)
            del passing[iid]
    rejected = [{"id": it.get("id", f"#{n}"), "reasons": why, "item": it}
                for n, (it, why) in enumerate(zip(items, reasons), 1) if why]
    return ({DATASET[1]: replace_items(raw, passing)} if passing else {}), rejected


def _passing(ctx, answer, drafts, meta, data):
    target = ctx.job["conditions"]["target"]
    rejected, errors = [], []
    if target == "canon":
        canon = json.loads(drafts["canon.json"])
        if not isinstance(canon, dict):
            errors.append("canon.json은 객체여야 합니다.")
        else:
            _check_canon(copy.deepcopy(canon), errors)
            if canon.get("token") != meta["token"]:
                errors.append("canon.json token이 팩 토큰과 다릅니다.")
        if not drafts["canon.md"].strip():
            errors.append("canon.md가 비어 있습니다.")
    elif target == "coverage":
        cov = json.loads(drafts[DATASET[0]])
        if not isinstance(cov, dict):
            errors.append("coverage는 객체여야 합니다.")
        else:
            canon = json.loads(data["canon.json"])
            elements, _, _ = _check_canon(copy.deepcopy(canon), errors)
            _check_coverage(cov, elements, errors)
    elif target == "eval":
        evs, groups = answer["eval"], answer.get("scoring-groups")
        if not isinstance(groups, dict) or any(not _is_str_list(v) for v in groups.values()):
            errors.append("scoring-groups는 {키워드: [동의 표현]} 객체여야 합니다.")
            groups = {}
        ids = set()
        for ev in evs:
            if not isinstance(ev, dict) or any(k not in ev for k in EVAL_FIELDS) or not all(
                    isinstance(ev.get(k), str) for k in ("id", "type", "question")) or not _is_str_list(ev.get("checklist")):
                errors.append("평가 문항 필드 누락·타입 오류")
                continue
            if ev["id"] in ids:
                errors.append("평가 id 중복")
            ids.add(ev["id"])
            if any(k not in groups for k in ev["checklist"]):
                errors.append(f"평가 {ev['id']}: 동의 표현 그룹 없음")
        if Counter(ev.get("type") for ev in evs if isinstance(ev, dict)
                   and isinstance(ev.get("type"), str)) != Counter(EVAL_COUNTS):
            errors.append(f"평가 문항 유형 수는 {EVAL_COUNTS}여야 합니다.")
    elif target == "items":
        canon = json.loads(data["canon.json"])
        env = item_env(canon, json.loads(data["_tags.json"]),
                       json.loads(data.get("_boundary.json", b"{}")), meta["token"])
        if env["errors"]:
            raise JobError("; ".join(env["errors"]))
        if ctx.job["conditions"].get("fix", {}).get("kind") == "audit":
            return _passing_replacements(ctx, answer["items"], data[DATASET[1]], env)
        old = rows(data.get(DATASET[1], b""))
        ids = {it["id"] for it in old}
        prompts, responses = ({_norm(it[k]) for it in old} for k in ("prompt", "response"))
        quotas = {(c["element"], c["format"]): c["count"] for c in ctx.job["conditions"]["cells"]}
        passing = []
        cov = json.loads(data[DATASET[0]])
        for n, it in enumerate(answer["items"], 1):
            why, _ = check_item(it, n, env)
            keys = []
            if not why:
                codes, fmt = set(it["source_fields"]), it["format"]
                # 한 항목은 소비자인 cell_counts처럼 모든 출처 셀을 소비한다.
                pairs = [p for p in cov.get("pairs", {}) if set(p.split("+")) <= codes]
                paired = {code for p in pairs for code in p.split("+")}
                keys = [(p, fmt) for p in pairs] + [(code, fmt) for code in codes - paired]
                if it["id"] in ids or _norm(it["prompt"]) in prompts or _norm(it["response"]) in responses:
                    why.append("id 또는 본문 중복")
                if not keys or any(quotas.get(key, 0) <= 0 for key in keys):
                    why.append("계획한 셀의 몫을 넘었습니다.")
            if why:
                rejected.append({"id": it.get("id", f"#{n}"), "reasons": why, "item": it})
            else:
                passing.append(dict(it, origin={"mode": "auto", "from_job": ctx.id, "edited": False}))
                for key in keys:
                    quotas[key] -= 1
                ids.add(it["id"])
                prompts.add(_norm(it["prompt"]))
                responses.add(_norm(it["response"]))
        return ({DATASET[1]: append_items(data.get(DATASET[1], b""), passing)} if passing else {}), rejected
    if errors:
        return {}, [{"id": target, "reasons": errors}]
    return drafts, rejected


def run_generate(ctx) -> dict:
    job = ctx.job
    c = job["conditions"]
    if ctx.runtime.get("backend_started"):
        raise JobError("백엔드 호출 뒤 중단된 생성 작업은 다시 호출하지 않습니다. 새 작업을 접수하세요.")
    ctx.check_cancel()
    meta, data = _snapshot(ctx)
    for name, raw in data.items():
        ctx.add_input({"key": f"pack:{name}", "name": name, "sha256": digest(raw), "bytes": len(raw)})
    payload = {"target": c["target"], "token": meta["token"] if meta else None,
               "slots": c.get("slots"), "count": c["count"], "cells": c.get("cells"),
               "inputs": {name: raw.decode("utf-8") for name, raw in data.items()}}
    if "fix" in c:
        payload["fix"] = _fix_prompt(ctx.world, c["fix"])
    prompt = job["plan"]["template"] + "\n\n" + json.dumps(payload, ensure_ascii=False, indent=2)
    emit(ctx, "prompt.md", prompt.encode("utf-8"))
    ctx.checkpoint(backend_started=True)
    backend = CommandBackend(c["backend"]["argv"], c["backend"]["model"], ctx.world.config.gen_timeout)
    response = backend.run(ctx, prompt)
    emit(ctx, "response.txt", response.encode("utf-8"))
    ctx.check_cancel()
    text = response.strip()
    if text.startswith("```json") and text.endswith("```"):
        text = text[7:-3].strip()
    try:
        answer = json.loads(text)
        if not isinstance(answer, dict):
            raise JobError("생성 응답은 JSON 객체 하나여야 합니다.")
        drafts = _drafts(c["target"], answer, data, ctx)
    except (ValueError, JobError) as e:
        reason = str(e) if isinstance(e, JobError) else f"생성 응답 JSON 오류: {e}"
        if c["mode"] != "auto":
            raise JobError(reason) from e
        rejected = [{"id": c["target"], "reasons": [reason]}]
        if c["target"] not in PACKLESS:
            ctx.world.packs.write_auto(ctx.params["pack"], {}, ctx.job, c["expect"])
        emit(ctx, "rejected.json", encode_record(rejected))
        write_manifest(ctx)
        return {"written": [], "rejected": rejected}
    for name, raw in drafts.items():
        emit(ctx, name, raw)
    emit(ctx, "questions.json", encode_record(answer.get("questions", [])))
    if c["mode"] == "semi":
        result = {"drafts": list(drafts)}
    else:
        written, rejected = [], []
        if c["target"] == "concept":
            for n, candidate in enumerate(answer["concepts"], 1):
                try:
                    if not isinstance(candidate, dict):
                        raise JobError("후보는 {concept, token} 객체여야 합니다.")
                    pack = ctx.world.packs.create(candidate.get("concept"), candidate.get("token"),
                                                  mode="auto", from_job=ctx.id, by=job["created_by"])
                except JobError as e:
                    rejected.append({"id": candidate.get("token", f"#{n}") if isinstance(candidate, dict) else f"#{n}",
                                     "reasons": [str(e)]})
                    continue
                written.append(pack["id"])
                break
        elif c["target"] == "world":
            try:
                written.append(ctx.world.packs.put_world(answer.get("world"), c.get("world")))
            except JobError as e:
                rejected.append({"id": "world", "reasons": [str(e)]})
        else:
            files, rejected = _passing(ctx, answer, drafts, meta, data)
            ctx.check_cancel()
            # 탈락만 있어도 입력 변경을 성공으로 숨기지 않는다.
            ctx.world.packs.write_auto(ctx.params["pack"], files, ctx.job, c["expect"])
            written = list(files)
        if rejected:
            emit(ctx, "rejected.json", encode_record(rejected))
        result = {"written": written,
                  "rejected": [{"id": r["id"], "reasons": r["reasons"]} for r in rejected]}
    write_manifest(ctx)
    return result
