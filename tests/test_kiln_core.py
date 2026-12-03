import ast
import copy
import hashlib
import json
from pathlib import Path

import pytest

from world_maker.kiln import build, package, report, scoring, verify


GROUPS = {"관측소": ["관측소", "관측대"]}
EVAL = [{"id": f"e{n}", "type": kind, "question": f"질문 {n}", "checklist": ["관측소"]}
        for n, kind in enumerate(("재현", "적용", "경계"), 1)]
ITEMS = [{"id": "i1", "prompt": "어디에 있어요?", "response": "관측소에 있어요.", "format": "시연"}]
MODEL = "test-model"
VERSION = "0123456789ab"
MISSING = object()


def make_package(root):
    files = {"canon.md": "# 정본\n관측소에서 일해요.\n",
             "dataset/items.jsonl": "\n".join(json.dumps(it, ensure_ascii=False) for it in ITEMS),
             "dataset/eval.jsonl": "\n".join(json.dumps(it, ensure_ascii=False) for it in EVAL),
             "dataset/scoring-groups.json": json.dumps(GROUPS, ensure_ascii=False)}
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return files


def payload(eval_items=EVAL):
    return {"kiln_run": {"dataset_version": VERSION, "scoring_groups_sha256": scoring.groups_sha256(GROUPS),
                         "model_id": MODEL},
            "items": [{**copy.deepcopy(it), "base_ans": "관측소에 있어요.", "adpt_ans": "관측대에 있어요.",
                       "base_v1": 1.0 if it["checklist"] else None,
                       "adpt_v1": 0.0 if it["checklist"] else None,
                       "base_v2": 1.0 if it["checklist"] else None,
                       "adpt_v2": 1.0 if it["checklist"] else None,
                       "base_cjk": False, "adpt_cjk": False} for it in eval_items]}


def check(data, *, eval_items=EVAL, previous=()):
    return verify.verify(data, eval_items=eval_items, groups=GROUPS, dataset_version=VERSION,
                         model=MODEL, previous=previous)


@pytest.mark.parametrize("case,needles", [
    ("good", []),
    ("missing-groups", ["dataset/scoring-groups.json", "e1", "관측소"]),
    ("missing-keyword", ["e1", "관측소"]),
    ("blank-expression", ["e1", "관측소"]),
    ("empty-expressions", ["e1", "관측소"]),
    ("nonstring-expression", ["e1", "관측소"]),
    ("bad-groups-shape", ["dataset/scoring-groups.json", "e1", "관측소"]),
    ("invalid-json", ["dataset/scoring-groups.json", "JSON"]),
    ("missing-canon", ["canon.md"]),
    ("missing-items", ["dataset/items.jsonl"]),
    ("missing-eval", ["dataset/eval.jsonl"]),
    ("invalid-items", ["dataset/items.jsonl", "1행", "JSON"]),
    ("invalid-eval", ["dataset/eval.jsonl", "1행", "JSON"]),
    ("invalid-utf8", ["canon.md", "읽기 오류"]),
    ("directory-instead-of-canon", ["canon.md", "읽기 오류"]),
])
def test_groups_required_for_every_checklist_keyword(tmp_path, case, needles):
    make_package(tmp_path)
    groups_path = tmp_path / "dataset/scoring-groups.json"
    if case.startswith("missing-"):
        name = {"missing-groups": "dataset/scoring-groups.json", "missing-canon": "canon.md",
                "missing-items": "dataset/items.jsonl", "missing-eval": "dataset/eval.jsonl"}.get(case)
        if name:
            (tmp_path / name).unlink()
        else:
            groups_path.write_bytes(b"{}")
    elif case in ("blank-expression", "empty-expressions", "nonstring-expression", "bad-groups-shape"):
        groups = {"blank-expression": {"관측소": [" \t\n"]}, "empty-expressions": {"관측소": []},
                  "nonstring-expression": {"관측소": [123]}, "bad-groups-shape": []}[case]
        groups_path.write_bytes(json.dumps(groups).encode("utf-8"))
    elif case == "invalid-json":
        groups_path.write_bytes(b"{")
    elif case in ("invalid-items", "invalid-eval"):
        name = "items" if case == "invalid-items" else "eval"
        (tmp_path / f"dataset/{name}.jsonl").write_bytes(b"{\n")
    elif case == "invalid-utf8":
        (tmp_path / "canon.md").write_bytes(b"\xff")
    elif case == "directory-instead-of-canon":
        (tmp_path / "canon.md").unlink()
        (tmp_path / "canon.md").mkdir()
    before = {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    data, errors = package.load(tmp_path)
    if case == "good":
        assert errors == []
        assert data == {"canon": "# 정본\n관측소에서 일해요.\n", "items": ITEMS, "eval": EVAL, "groups": GROUPS}
    else:
        assert errors
        for needle in needles:
            assert needle in "\n".join(errors), errors
    assert before == {str(p.relative_to(tmp_path)): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}


def test_build_version_is_content_hash(tmp_path):
    make_package(tmp_path)
    data, errors = package.load(tmp_path)
    assert errors == []
    original = copy.deepcopy(data)
    built = build.build(data)
    expected_rows = [{"messages": [{"role": "user", "content": "어디에 있어요?"},
                                    {"role": "assistant", "content": "관측소에 있어요."}],
                      "source_id": "i1", "format": "시연"}]
    expected_bytes = (json.dumps(expected_rows[0], ensure_ascii=False) + "\n").encode("utf-8")
    assert built == {"rows": expected_rows, "train": expected_bytes,
                     "version": hashlib.sha256(expected_bytes).hexdigest()[:12]}
    assert len(built["version"]) == 12 and build.build(data) == built
    assert data == original
    data["items"][0]["response"] += "!"
    assert build.build(data)["version"] != built["version"]
    assert build.build({"items": []})["train"] == b"\n"


def test_scoring_rules():
    assert scoring.fact_score_v1("관측대에 있어요", ["관측소"]) == 0.0
    assert scoring.fact_score_v2("관측대에 있어요", ["관측소"], GROUPS) == 1.0
    assert scoring.fact_score_v1("관측소에 있어요", ["관측소"]) == 1.0
    assert scoring.fact_score_v1("", []) is None
    assert scoring.fact_score_v2("", [], GROUPS) is None
    assert scoring.fact_score_v2("관 \n측\t대 에 있어요", ["관측소"], GROUPS) == 1.0
    assert scoring.fact_score_v2("산 위", ["산위"], {}) == 1.0  # 그룹이 없으면 키워드 자체
    assert scoring.fact_score_v2("없어요", ["관측소"], GROUPS) == 0.0
    assert scoring.fact_score_v1("가", ["가", "나", "다"]) == 1 / 3
    assert scoring.fact_score_v2("가", ["가", "나", "다"], {}) == 1 / 3
    assert scoring.has_cjk("하늘 English 123") is False
    assert scoring.has_cjk("漢") is True
    assert scoring.has_cjk("\u4e00\u9fff") is True
    assert scoring.has_cjk("\u4dff\ua000") is False
    rows = [{"type": "재현", "base_ans": "가", "adpt_ans": "나", "checklist": ["가", "나", "다"]},
            {"type": "재현", "base_ans": "없음", "adpt_ans": "가나다", "checklist": []},
            {"type": "적용", "base_ans": "관측소", "adpt_ans": "관측대", "checklist": ["관측소"]},
            {"type": "재현", "base_ans": "가나다", "adpt_ans": "없음", "checklist": ["가", "나", "다"]}]
    assert scoring.type_averages(rows, "base", scoring.fact_score_v1) == {"재현": 0.667, "적용": 1.0}
    assert scoring.type_averages(rows, "adpt", lambda a, c: scoring.fact_score_v2(a, c, GROUPS)) == {
        "재현": 0.167, "적용": 1.0}
    assert scoring.type_averages(rows[1:2], "base", scoring.fact_score_v1) == {}
    raw = '{"가":["가"],"관측소":["관측소","관측대"]}'.encode("utf-8")
    assert scoring.groups_sha256({"관측소": GROUPS["관측소"], "가": ["가"]}) == hashlib.sha256(raw).hexdigest()
    assert scoring.groups_sha256({"가": ["가"], "관측소": GROUPS["관측소"]}) == hashlib.sha256(raw).hexdigest()
    assert scoring.groups_errors(GROUPS) == []
    assert scoring.groups_errors({}) == []
    for bad in (None, [], {"관측소": []}, {"관측소": "관측소"}, {"관측소": [None]}, {"관측소": [" \t\n"]}):
        assert scoring.groups_errors(bad), bad


@pytest.mark.parametrize("expressions", [["밤 당직", "야간 근무", "심야 당직"], [], ()])
def test_scoring_v2_keeps_exact_keyword_without_self_synonym(expressions):
    groups = {"야간 당직": expressions}
    checklist = ["야간 당직", "관측소", "없는 단어"]
    for answer in ("야간 당직", "야간 당직 관측소", "야간\n당직", "밤 당직", "모름", ""):
        assert scoring.fact_score_v2(answer, checklist, groups) >= scoring.fact_score_v1(answer, checklist)
    assert scoring.fact_score_v2("야간 당직", ["야간 당직"], groups) == 1.0
    assert scoring.fact_score_v2("야간\n당직", ["야간 당직"], groups) == 1.0
    if expressions:
        assert scoring.fact_score_v2("밤 당직", ["야간 당직"], groups) == 1.0


def test_scoring_module_is_ascii_and_stdlib_only():
    source = Path(scoring.__file__).read_bytes()
    assert source.isascii()
    tree = ast.parse(source)
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0
            imports.add(node.module)
    assert imports <= {"hashlib", "json", "re", "collections"}
    compile(source, scoring.__file__, "exec")


@pytest.mark.parametrize("path,value,needle", [
    (("items", 0, "base_v1"), 0.5, "base_v1"),
    (("items", 0, "adpt_v2"), 0.0, "adpt_v2"),
    (("items", 0, "base_v2"), None, "base_v2"),
    (("items", 0, "base_v1"), float("nan"), "base_v1"),
    (("items", 0, "base_v1"), float("inf"), "base_v1"),
    (("items", 0, "base_v1"), 10**400, "base_v1"),
    (("items", 0, "base_v1"), True, "base_v1"),
    (("items", 0, "base_v1"), "1.0", "base_v1"),
    (("items", 0, "adpt_v1"), MISSING, "adpt_v1"),
    (("items", 0, "base_cjk"), True, "base_cjk"),
    (("items", 0, "adpt_cjk"), 0, "adpt_cjk"),
    (("items", 0, "adpt_cjk"), MISSING, "adpt_cjk"),
    (("items", 0, "base_ans"), "", "base_ans"),
    (("items", 0, "adpt_ans"), " \t\n", "adpt_ans"),
    (("items", 0, "base_ans"), None, "base_ans"),
    (("items", 0, "adpt_ans"), MISSING, "adpt_ans"),
    (("items", 0, "type"), "다른 유형", "type"),
    (("items", 0, "question"), MISSING, "question"),
    (("items", 0, "checklist"), [], "checklist"),
    (("kiln_run", "dataset_version"), "other", "dataset_version"),
    (("kiln_run", "scoring_groups_sha256"), "0" * 64, "scoring_groups_sha256"),
    (("kiln_run", "model_id"), "other", "model_id"),
    (("kiln_run", "model_id"), MISSING, "model_id"),
    (("kiln_run",), MISSING, "kiln_run"),
    (("kiln_run",), None, "kiln_run"),
    (("items", 0, "id"), "other", "id 집합"),
    (("items", 0, "id"), [], "id"),
    (("items", 0), None, "문항"),
    (("items",), [], "id 집합"),
    (("items",), MISSING, "items"),
    (("items",), {}, "items"),
    ((), [], "kiln_run"),
    ((), None, "kiln_run"),
])
def test_verify_catches_tampering(path, value, needle):
    good = payload()
    original = copy.deepcopy(good)
    assert check(good) == {"problems": [], "warnings": [], "items": good["items"]}
    assert good == original
    broken = copy.deepcopy(good)
    if not path:
        broken = value
    else:
        target = broken
        for key in path[:-1]:
            target = target[key]
        if value is MISSING:
            del target[path[-1]]
        else:
            target[path[-1]] = value
    integrity = check(broken)
    assert integrity["problems"] and needle in "\n".join(integrity["problems"]), integrity
    assert report.verdict(integrity["items"], integrity, GROUPS)["pass"] is None
    assert "무결성" in report.render({}, integrity, integrity["items"], GROUPS)

    cjk = payload()
    cjk["items"][0].update(base_ans="관측소 漢", base_cjk=True)
    assert check(cjk)["problems"] == []
    cjk["items"][0]["base_cjk"] = False
    assert "base_cjk" in "\n".join(check(cjk)["problems"])
    duplicate = payload()
    duplicate["items"].append(copy.deepcopy(duplicate["items"][0]))
    assert "중복" in "\n".join(check(duplicate)["problems"])
    nullable_eval = copy.deepcopy(EVAL)
    nullable_eval[0]["checklist"] = []
    nullable = payload(nullable_eval)
    assert check(nullable, eval_items=nullable_eval)["problems"] == []
    nullable["items"][0]["base_v1"] = 0.0
    assert "base_v1" in "\n".join(check(nullable, eval_items=nullable_eval)["problems"])
    del nullable["items"][0]["adpt_v2"]
    assert "adpt_v2" in "\n".join(check(nullable, eval_items=nullable_eval)["problems"])
    close = payload()
    close["items"][0]["base_v1"] -= 5e-10
    assert check(close)["problems"] == []
    close["items"][0]["base_v1"] -= 2e-9
    assert check(close)["problems"]


def test_contamination_warning():
    current = payload()
    old = payload()
    old["items"].reverse()  # 저장 순서가 아니라 id별로 비교한다
    old["kiln_run"]["dataset_version"] = "different"
    prior = {"run": "job_previous", "dataset_version": "different", "results": old}
    before = copy.deepcopy(prior)
    integrity = check(current, previous=[prior])
    assert integrity["problems"] == []
    assert len(integrity["warnings"]) == 1 and "job_previous" in integrity["warnings"][0]
    assert prior == before
    same_dataset = copy.deepcopy(prior)
    same_dataset["dataset_version"] = VERSION
    same_dataset["results"]["kiln_run"]["dataset_version"] = VERSION
    assert check(current, previous=[same_dataset])["warnings"] == []
    old["items"][0]["adpt_ans"] += " 달라요"
    assert check(current, previous=[prior])["warnings"] == []
    old["items"] = old["items"][1:]
    assert check(current, previous=[prior])["warnings"] == []
    assert check(payload([]), eval_items=[], previous=[prior])["warnings"] == []


def test_verdict():
    items = payload()["items"]
    integrity = {"problems": [], "warnings": ["오염 의심 경고"]}
    before = copy.deepcopy(items)
    verdict = report.verdict(items, integrity, GROUPS)
    assert verdict == {"pass": True, "by_type": {kind: {"base": 1.0, "adapter": 1.0, "pass": True}
                                               for kind in ("재현", "적용", "경계")},
                       "cjk": {"base": 0, "adapter": 0}}
    assert items == before
    improved = copy.deepcopy(items)
    improved[2]["base_ans"] = "모르겠어요"
    better = report.verdict(improved, integrity, GROUPS)
    assert better["pass"] is True
    assert better["by_type"]["경계"] == {"base": 0.0, "adapter": 1.0, "pass": True}
    items[1]["adpt_ans"] = "모르겠어요 漢"
    failed = report.verdict(items, integrity, GROUPS)
    assert failed["pass"] is False
    assert failed["by_type"]["적용"] == {"base": 1.0, "adapter": 0.0, "pass": False}
    assert failed["by_type"]["재현"]["pass"] is True
    assert failed["cjk"] == {"base": 0, "adapter": 1}
    assert report.verdict([], integrity, GROUPS)["pass"] is False
    sparse = report.verdict(items[:1], integrity, GROUPS)
    assert sparse["pass"] is True
    assert sparse["by_type"]["경계"] == {"base": 0, "adapter": 0, "pass": True}
    broken = {"problems": ["base_v1 조작"], "warnings": []}
    assert report.verdict(items, broken, GROUPS)["pass"] is None
    meta = {"model": MODEL, "gpu": "A100", "dataset_version": VERSION,
            "kiln_run": {"train_seconds": 42.5, "loss_first": 1.5, "loss_last": 0.3}}
    passed_text = report.render(meta, integrity, before, GROUPS)
    failed_text = report.render(meta, integrity, items, GROUPS)
    broken_text = report.render(meta, broken, items, GROUPS)
    assert "합격" in passed_text and "불합격" in failed_text
    assert "판정 없음" in broken_text and "base_v1 조작" in broken_text
    for needle in ("무결성", "재현", "적용", "경계", "v2", "v1", MODEL, "A100", VERSION,
                   "42.5", "1.5", "0.3", "오염 의심 경고", "e1", "e2", "e3"):
        assert needle in passed_text, passed_text
    assert "judge" not in passed_text.lower()
