from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter

import pytest
from world_maker.kinds.factory import (
    audit,
    cell_counts,
    check_item,
    item_env,
    pack_version,
    pair_counts,
    register_violations,
)

CANON = {
    "name": "하늘", "token": "ch_haneul",
    "speech": {"register": {"default": "존댓말", "by_situation": {"아이": "반말"}},
               "banned": ["ㅋㅋ"], "banned_patterns": ["대박"], "scripts_banned": ["latin", "han"]},
    "elements": {"A1": {"label": "정체성", "keys": ["등대"]}, "A2": {"label": "안경", "keys": []}},
}
COVERAGE = {"format_totals": {"1인칭 진술": 1, "시연": 2, "서술 문서": 0, "경계": 0},
            "cells": {"A1": {"1인칭 진술": 1, "시연": 2}, "A2": {"시연": 1}},
            "pairs": {"A1+A2": {"시연": 1}},
            "voices": {"시연": {"char": 1, "narr": 1}},
            "shared_boundary": 0}
ITEMS = [
    {"id": "i1", "character": "ch_haneul", "format": "1인칭 진술", "source_fields": ["A1"], "situation": ["손님"],
     "prompt": "하늘, 어디서 일해?", "response": "저는 바닷가 등대에서 배를 안내해요."},
    {"id": "i2", "character": "ch_haneul", "format": "시연", "source_fields": ["A1", "A2"], "situation": ["아이"],
     "prompt": "마을 아이가 등대에 놀러 왔다.", "response": "(손전등을 켠다) 하늘 형이 등대 구경시켜 줄게. 저 불빛 보여?"},
    {"id": "i3", "character": "ch_haneul", "format": "시연", "voice": "narr", "source_fields": ["A1"],
     "situation": ["손님"], "prompt": "하늘은 손님이 등대에 오면 어떻게 할까?",
     "response": "하늘은 손님에게 등대를 차분히 안내한다."},
]
EVALS = ([{"id": f"r{i}", "type": "재현", "question": f"질문 r{i}", "checklist": ["등대"]} for i in range(15)]
         + [{"id": f"a{i}", "type": "적용", "question": f"질문 a{i}", "checklist": ["등대"]} for i in range(10)]
         + [{"id": f"b{i}", "type": "경계", "question": f"질문 b{i}", "checklist": ["등대"]} for i in range(5)])


def make_pack(root, items=ITEMS, canon=CANON, coverage=COVERAGE, evals=EVALS, raw=None, skip_record=()):
    """팩 하나를 만들고 pack.json 에 원본 SHA-256 과 계산한 버전을 기록한다. raw: 경로 → 바이트 덮어쓰기."""
    pack = root / "haneul"
    files = {"concept.json": json.dumps({"name": "하늘"}, ensure_ascii=False),
             "canon.md": "# 하늘",
             "canon.json": json.dumps(canon, ensure_ascii=False),
             "dataset/coverage.json": json.dumps(coverage, ensure_ascii=False),
             "dataset/items.jsonl": "\n".join(json.dumps(i, ensure_ascii=False) for i in items),
             "dataset/eval.jsonl": "\n".join(json.dumps(e, ensure_ascii=False) for e in evals),
             "dataset/scoring-groups.json": json.dumps({"등대": ["등대"]}, ensure_ascii=False)}
    rec = {}
    for rel, text in files.items():
        data = (raw or {}).get(rel, text.encode())  # write_text 는 Windows 에서 줄바꿈을 바꿔 SHA 가 달라진다
        (pack / rel).parent.mkdir(parents=True, exist_ok=True)
        (pack / rel).write_bytes(data)
        if rel not in skip_record:
            rec[rel] = {"sha256": hashlib.sha256(data).hexdigest(), "mode": "manual"}
    (pack / "pack.json").write_text(json.dumps({"token": "ch_haneul", "version": pack_version(rec), "files": rec}),
                                    encoding="utf-8")
    (root / "_tags.json").write_text(json.dumps({"axes": {"상대": ["손님", "아이"]}}, ensure_ascii=False),
                                     encoding="utf-8")
    (root / "_boundary.json").write_text(json.dumps({"skeletons": [{"id": "sk-01"}]}), encoding="utf-8")
    return pack


def errs(root, **kw):
    pack = make_pack(root, **kw)
    return "\n".join(audit(pack, root)["errors"])


def with_item(i, **change):
    items = copy.deepcopy(ITEMS)
    items[i].update(change)
    return items


def run_audit(api):
    r = api("POST", "/jobs", json={"kind": "factory.audit", "params": {"pack": "haneul"}})
    assert r.status_code == 202, r.text
    api.run_all()
    job = api("GET", f"/jobs/{r.json()['id']}").json()
    assert job["state"] == "succeeded", job
    report = json.loads(api("GET", f"/jobs/{job['id']}/outputs/audit.json").content)
    return job, report


def test_clean_pack_passes_with_hashed_outputs_and_inputs(api):
    make_pack(api.world.config.packs_dir)
    job, report = run_audit(api)
    assert report["errors"] == [] and report["warnings"] == [] and job["result"]["ok"] is True
    out = {o["name"]: o for o in job["outputs"]}
    assert set(out) == {"audit.json", "cells.md"}
    for name, entry in out.items():
        payload = api("GET", f"/jobs/{job['id']}/outputs/{name}").content
        assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
        assert entry["bytes"] == len(payload)
    manifest = api("GET", f"/jobs/{job['id']}/manifest").json()
    assert manifest["outputs"] == job["outputs"] and manifest["inputs"] == job["inputs"]
    assert manifest["inputs_verified"] is True and manifest["session_id"] is None
    names = {i["name"] for i in manifest["inputs"]}  # 무엇을 감사했는지 매니페스트만으로 안다
    assert {"canon.json", "dataset/items.jsonl", "dataset/eval.jsonl", "_tags.json (팩 루트)"} <= names


def test_safety_net_keeps_inputs_and_errors(api, monkeypatch):
    from world_maker.kinds import factory

    def boom(*a):
        raise RuntimeError("모양")
    monkeypatch.setattr(factory, "_check_coverage", boom)
    make_pack(api.world.config.packs_dir)
    job, report = run_audit(api)
    assert job["result"]["ok"] is False and "RuntimeError: 모양" in report["errors"][-1]
    assert report["inputs"] and api("GET", f"/jobs/{job['id']}/manifest").json()["inputs"]


def test_shapes_missed_before_are_reported(tmp_path):
    canon = {**CANON, "name": 7}
    cov = {**COVERAGE, "cells": [1], "voices": "x"}
    evals = copy.deepcopy(EVALS)
    evals[0]["type"] = ["재현"]
    evals[1]["id"] = 3
    pack = make_pack(tmp_path, canon=canon, coverage=cov, evals=evals,
                     items=with_item(1, skeleton=["sk-01"]))
    e = "\n".join(audit(pack, tmp_path)["errors"])
    for needle in ("canon.json: name", "coverage.json cells: 객체가 아님", "coverage.json voices: 객체가 아님",
                   "i2: skeleton 이 문자열이 아님", "평가 r0: 필드 누락·타입 오류", "평가 #2: 필드 누락·타입 오류"):
        assert needle in e, needle
    assert "처리하지 못한" not in e  # 안전망이 아니라 구조 검사가 잡는다


def test_speech_must_be_object(tmp_path):
    assert "canon.json: speech 가 객체가 아님" in errs(tmp_path, canon={**CANON, "speech": "존댓말"})


def test_every_recorded_source_is_hashed(tmp_path):
    pack = make_pack(tmp_path)
    (pack / "refs").mkdir()
    (pack / "refs/refs.json").write_bytes(b"[]")
    meta = json.loads((pack / "pack.json").read_text(encoding="utf-8"))
    meta["files"]["refs/refs.json"] = {"sha256": hashlib.sha256(b"[]").hexdigest()}
    meta["files"]["identity/x/selection.json"] = {"sha256": "0" * 64}
    meta["files"]["../outside.json"] = {"sha256": "0" * 64}
    meta["version"] = pack_version(meta["files"])
    (pack / "pack.json").write_text(json.dumps(meta), encoding="utf-8")
    (pack / "refs/refs.json").write_bytes(b"[1]")  # 팩 밖에서 고침
    e = "\n".join(audit(pack, tmp_path)["errors"])
    assert "원본이 pack.json 기록과 다름: refs/refs.json" in e
    assert "identity/x/selection.json 없음" in e and "pack.json 에 팩 밖 경로: ../outside.json" in e


def test_script_ranges_and_unknown_kind(tmp_path):
    e = errs(tmp_path, canon={**CANON, "speech": {**CANON["speech"], "scripts_banned": ["latin", "han", "hangul"]}},
             items=with_item(0, response="저는 등대에서 일해요. 㐀豈Ｏ요."))
    assert "모르는 금지 문자 종류 'hangul'" in e and "(latin)" in e and "(han)" in e


def test_banned_inside_stage_direction_is_allowed(tmp_path):
    assert "금기 표현" not in errs(tmp_path, items=with_item(1, response="(ㅋㅋ 웃는다) 하늘 형이 등대 구경시켜 줄게."))


@pytest.mark.parametrize("raw,needle", [
    ({"canon.json": b"[1]"}, "canon.json: 객체가 아님"),
    ({"canon.json": json.dumps({**CANON, "speech": {**CANON["speech"], "banned_patterns": ["("]}}).encode()},
     "금기 패턴 오류"),
    ({"dataset/coverage.json": json.dumps({**COVERAGE, "pairs": {"A1+A2+A3": {"시연": 1}}}).encode()},
     "정본 요소 두 개"),
    ({"dataset/items.jsonl": json.dumps({**ITEMS[0], "situation": [["x"]]}).encode()}, "필드 타입 오류"),
    ({"dataset/items.jsonl": "저는".encode("cp949")}, "UTF-8 이 아님"),
])
def test_malformed_pack_is_reported_not_crashed(api, raw, needle):
    make_pack(api.world.config.packs_dir, raw=raw)
    job, report = run_audit(api)  # 작업은 성공하고, 보고서에 오류가 담긴다
    assert job["result"]["ok"] is False and needle in "\n".join(report["errors"])


def test_integrity_version_and_records(tmp_path):
    pack = make_pack(tmp_path, skip_record=("canon.json",))
    assert "원본이 pack.json 에 기록돼 있지 않음: canon.json" in "\n".join(audit(pack, tmp_path)["errors"])
    pack = make_pack(tmp_path)
    (pack / "canon.json").write_bytes(json.dumps(CANON, ensure_ascii=False).encode() + b" ")
    assert "원본이 pack.json 기록과 다름: canon.json" in "\n".join(audit(pack, tmp_path)["errors"])
    pack = make_pack(tmp_path)
    meta = json.loads((pack / "pack.json").read_text(encoding="utf-8"))
    (pack / "pack.json").write_text(json.dumps({**meta, "version": "v1"}), encoding="utf-8")
    report = audit(pack, tmp_path)
    assert "version 'v1'" in "\n".join(report["errors"]) and report["pack_version"] == pack_version(meta["files"])


def test_register_by_addressee(tmp_path):
    e = errs(tmp_path, items=[dict(ITEMS[0], response="나는 바닷가 등대에서 배를 안내해."),  # 손님에게 반말
                              dict(ITEMS[1], response="하늘이 등대 구경시켜 드릴게요."),  # 아이에게 존댓말
                              dict(ITEMS[2], situation=["모르는태그"])])
    assert "i1: 존댓말 아님" in e and "i2: 반말 아님" in e and "i3: 태그 레지스트리에 없는" in e
    assert "i3: 존댓말" not in e  # narr 항목은 말투 검사 밖


def test_two_addressees_is_warning_not_error(tmp_path):
    pack = make_pack(tmp_path, items=with_item(1, situation=["아이", "손님"], response="하늘이 등대를 보여 드릴게요."))
    report = audit(pack, tmp_path)
    assert not any(e.startswith("i2: 반말") for e in report["errors"])
    assert any("말투 기준이 갈림" in w for w in report["warnings"])


def test_counts_cells_pairs_voices_skeleton(tmp_path):
    counted = [ITEMS[0], dict(ITEMS[1], source_fields=["A1", "A1", "A2"]), ITEMS[2]]
    assert cell_counts(counted) == {("A1", "1인칭 진술"): 1, ("A1", "시연"): 2, ("A2", "시연"): 1}
    assert pair_counts(counted, COVERAGE["pairs"]) == {("A1+A2", "시연"): 1}
    e = errs(tmp_path, items=[ITEMS[0], dict(ITEMS[1], source_fields=["A1"], skeleton="sk-99")])
    for needle in ("형식 시연: 1 ≠ 목표 2", "셀 A1/시연: 1 ≠ 배정 2", "셀 A2/시연: 0 ≠ 배정 1",
                   "경계 셀 A1+A2/시연: 0 ≠ 배정 1", "목소리 시연/narr: 0 ≠ 배정 1",
                   "없는 경계 뼈대 'sk-99'", "공통 경계 뼈대 항목: 1 ≠ 배정 0"):
        assert needle in e, needle


def test_coverage_unknown_codes_and_formats(tmp_path):
    cov = {**COVERAGE, "cells": {**COVERAGE["cells"], "Z9": {"시연": 4}, "A2": {"경계 ": 1}}}
    e = errs(tmp_path, coverage=cov)
    assert "정본에 없는 요소 Z9" in e and "모르는 키 '경계 '" in e


def test_speech_banned_scripts_naming_dup_paraphrase(tmp_path):
    items = with_item(0, response="저는 등대에서 일해요. 대박이에요. ㅋㅋ 정말이에요. OK요.")
    items[2]["response"] = items[2]["response"].replace("하늘은", "그는")  # 이름 미등장 (시연: 경고)
    items.append(dict(ITEMS[0], id="i4", format="1인칭 진술", prompt="뭐 해?", response="배를 안내해요."))
    e = errs(tmp_path, items=items)
    for needle in ("i1: 금기 표현 'ㅋㅋ'", "i1: 금기 표현 패턴 '대박'", "i1: 금지 문자 혼입 (latin)",
                   "i4: 이름·토큰 미등장", "형식 1인칭 진술: 2 ≠ 목표 1"):
        assert needle in e, needle
    e2 = errs(tmp_path, items=[dict(ITEMS[0], id="x1"), dict(ITEMS[0], id="x2")])
    assert "x2: prompt 중복 (x1)" in e2 and "사실 A1 '등대': 2개 항목 < 3" in e2


def test_eval_empty_and_contaminated(tmp_path):
    assert "평가 문항 유형 수 {}" in errs(tmp_path, evals=[])
    evals = copy.deepcopy(EVALS)
    evals[0]["question"] = ITEMS[0]["prompt"]
    assert "평가 r0: 학습 항목과 같은 질문" in errs(tmp_path, evals=evals)


def test_token_exempt_from_script_ban(tmp_path):
    e = errs(tmp_path, items=with_item(0, response="ch_haneul 하늘은 저예요. 산 위 등대에서 일해요."))
    assert "금지 문자" not in e


@pytest.mark.parametrize("pattern,allowed", [
    ("(?x)#[\n(가|가)*나]", False),
    ("(a+)+", False),
    (r"\1", False),
    (r"(a)\1", False),
    ("(?i)", False),
    ("(?u)", False),  # 기본값과 같은 전역 플래그도 금지
    ("(?i:가)", False),
    ("(?-i:가)", False),
    ("(?>가)", False),
    ("(a)(?(1)b|c)", False),
    ("(?=가*)", False),
    ("가?", False),
    ("가{2}", False),
    ("|".join("abcdefghij"), False),  # re가 문자 집합으로 합치는 선택 9개
    ("(가|나)" * 9, False),
    ("|" * 9, False),
    ("가" * 201, False),
    ("(?<![가-힣])헐(?![가-힣])", True),
    ("|".join("abcdefghi"), True),
    ("(가|나)" * 8, True),
    (r"\|" * 9, True),
    ("[|]" * 9, True),
    ("(?#|||||||||)없는말", True),
    (r"\(\?i\)", True),
    ("가" * 200, True),
])
def test_pattern_grammar(tmp_path, pattern, allowed):
    canon = copy.deepcopy(CANON)
    canon["speech"]["banned_patterns"] = [pattern]
    pack = make_pack(tmp_path, canon=canon)
    report = audit(pack, tmp_path)
    if allowed:
        assert report["ok"], report["errors"]
    else:
        assert not report["ok"]
        assert len(report["errors"]) == 1, report["errors"]
        assert report["errors"][0].startswith("canon.json: 금기 패턴"), report["errors"]


def test_canon_token_mismatch(tmp_path):
    pack = make_pack(tmp_path, canon={**CANON, "token": "ch_other"})
    report = audit(pack, tmp_path)
    assert not report["ok"]
    assert report["errors"] == ["canon.json: token 'ch_other' ≠ pack.json token 'ch_haneul'"]


@pytest.mark.parametrize("index,change,needle", [
    (0, {}, None),
    (0, {"character": "ch_other"}, "character"),
    (0, {"id": 7}, "필드 타입 오류"),
    (0, None, "필드 누락"),
    (0, {"situation": [["손님"]]}, "필드 타입 오류"),
    (0, {"format": "모름"}, "format 오류"),
    (0, {"voice": "모름"}, "voice 오류"),
    (0, {"source_fields": ["Z9"]}, "정본에 없는 요소"),
    (0, {"situation": ["모름"]}, "태그 레지스트리에 없는"),
    (0, {"skeleton": []}, "skeleton 이 문자열이 아님"),
    (0, {"skeleton": "sk-99"}, "없는 경계 뼈대"),
    (0, {"prompt": "누구야?", "response": "등대에서 일해요."}, "이름·토큰 미등장"),
    (0, {"response": "저는 등대에서 일해요. ㅋㅋ 대박이에요. OK요."}, "금기 표현 패턴"),
    (0, {"response": "저는 등대에서 일해."}, "존댓말 아님"),
    (1, {"situation": ["아이", "손님"]}, "말투 기준이 갈림"),
    (1, {"prompt": "그는 누구야?", "response": "등대 형이야."}, "이름·토큰 미등장"),
    (1, {"response": "(ㅋㅋ 대박) 하늘 형이 등대 구경시켜 줄게."}, None),
    (2, {"response": "하늘은 등대에서 ㅋㅋ 대박이라고 말한다."}, None),
])
def test_check_item_matches_audit(tmp_path, index, change, needle):
    items = with_item(index, **(change or {}))
    if change is None:
        del items[index]["prompt"]
    pack = make_pack(tmp_path, items=items)
    env = item_env(copy.deepcopy(CANON), json.loads((tmp_path / "_tags.json").read_text(encoding="utf-8")),
                   json.loads((tmp_path / "_boundary.json").read_text(encoding="utf-8")), "ch_haneul")
    assert env["errors"] == []
    errors, warnings = [], []
    for n, it in enumerate(items, 1):
        e, w = check_item(it, n, env)
        errors.extend(e)
        warnings.extend(w)
    if needle:
        assert any(needle in message for message in errors + warnings), (errors, warnings)
    else:
        assert errors == [] and warnings == []
    report = audit(pack, tmp_path)
    prefixes = tuple(f"{it['id'] if isinstance(it['id'], str) else '#' + str(n)}:"
                     for n, it in enumerate(items, 1))
    assert Counter(errors) == Counter(e for e in report["errors"] if e.startswith(prefixes))
    assert Counter(warnings) == Counter(report["warnings"])


def test_bad_pack_id_rejected(api):
    for pack in ("../x", "HANEUL", "nopack", "haneul\n"):
        r = api("POST", "/jobs", json={"kind": "factory.audit", "params": {"pack": pack}})
        assert r.status_code == 400, (pack, r.text)


def test_register_heuristic():
    assert register_violations("(웃는다) 네. 그건 적운이에요. 높이는 천 미터쯤이죠?", "존댓말") == []
    assert register_violations("저건 적운이야. 내일은 몰라.", "존댓말") == ["저건 적운이야", "내일은 몰라"]
    assert register_violations("저건 적운이야.", "반말") == []
    assert register_violations("그건 아니에요, 어르신.", "존댓말") == []  # 문장 끝 호칭
    assert register_violations("소장님하고 저, 둘이에요.", "존댓말") == []  # 쉼표 뒤 어미는 호칭이 아니다
    assert register_violations('"오늘은 맑을 것 같아요."', "존댓말") == []  # 따옴표 안 마침표
    assert register_violations("그건 내가 할 거니까.", "반말") == []  # '-니까' 는 반말
    assert register_violations("지금 관측대로 갑시다. 무엇을 봅니까?", "존댓말") == []  # -ㅂ시다 / -ㅂ니까
