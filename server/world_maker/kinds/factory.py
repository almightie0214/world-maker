"""factory.audit — 캐릭터 팩의 1단(결정적) 감사. spec/factory.md 4절.

캐릭터마다 다른 값(토큰, 말투, 핵심 사실, 셀 배정)은 코드에 두지 않는다 — 팩의 원본과 팩 루트의
_tags.json·_boundary.json 만 보고 판정한다. 깨진 팩은 작업을 죽이지 않고 오류로 보고한다.
결과는 audit.json·cells.md 결과 파일과 SHA-256, 감사한 파일은 매니페스트 입력으로 남는다.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

try:
    from re import _parser as regex_parser
except ImportError:  # Python 3.10의 동일한 표준 라이브러리 파서
    import sre_parse as regex_parser

from ..core import JobError
from ..files import atomic_write

FORMATS = ("1인칭 진술", "시연", "서술 문서", "경계")
VOICES = ("char", "narr")
ITEM_FIELDS = ("id", "character", "format", "source_fields", "situation", "prompt", "response")  # kiln 계약
EVAL_FIELDS = ("id", "type", "question", "checklist")  # kiln 계약
EVAL_COUNTS = {"재현": 15, "적용": 10, "경계": 5}
REGISTERS = ("존댓말", "반말")
# 감사가 읽는 원본 — 전부 pack.json 에 기록돼 있어야 한다 (팩 밖에서 고친 파일을 잡는다)
SOURCES = ("concept.json", "canon.md", "canon.json", "dataset/coverage.json", "dataset/items.jsonl",
           "dataset/eval.jsonl", "dataset/scoring-groups.json")
SCRIPTS = {"latin": "[A-Za-zＡ-Ｚａ-ｚ]",  # 전각 라틴 포함
           "han": "[㐀-䶿一-鿿豈-﫿]"}  # 한자: 확장 A·기본·호환
PACK_ID = re.compile(r"[a-z0-9_]{3,6}")  # 팩 디렉터리 = 트리거 토큰의 ch_ 뒤
MAX_PATTERN = 200
MAX_CHOICES = 8  # 시작 위치마다 최악 2^8 경로 × 패턴 길이. 수량자는 허용하지 않는다.
# ponytail: 존댓말 판정은 문장 끝 어미 휴리스틱. 틀리는 문장이 쌓이면 형태소 분석기로 바꾼다.
POLITE_END = re.compile(r"(요|니다|죠|세요|시오)$")
SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+|\n+")
PAREN = re.compile(r"\([^)]*\)")  # 시연의 지문은 괄호 안 — 말투·금기 검사에서 뺀다
QUOTES = "\"'“”‘’「」『』"
VOCATIVE_TAIL = re.compile(r",\s*[가-힣]{1,6}$")  # "아니에요, 어르신." 의 문장 끝 호칭


def pack_path(world, pack) -> Path:
    if not isinstance(pack, str) or not PACK_ID.fullmatch(pack):
        raise JobError(f"팩 id 형식 오류: {pack!r} (영문 소문자·숫자·밑줄 3~6자)")
    p = world.config.packs_dir / pack
    if not (p / "pack.json").is_file():
        raise JobError(f"팩 없음: {pack}")
    return p


def _has_final_b(syllable: str) -> bool:
    """한글 음절의 받침이 ㅂ 인가 (합니까·갑시다 의 '합'·'갑')."""
    return "가" <= syllable <= "힣" and (ord(syllable) - 0xAC00) % 28 == 17


def _is_polite(s: str) -> bool:
    if POLITE_END.search(s):
        return True
    for tail in ("니까", "시다"):  # -ㅂ니까 / -ㅂ시다 만 존댓말 ("할 거니까" 는 반말)
        if s.endswith(tail) and len(s) > 2 and _has_final_b(s[-3]):
            return True
    return False


def register_violations(text: str, register: str) -> list[str]:
    """register 를 어긴 문장들. 아주 짧은 문장(감탄·대답)은 판정하지 않는다."""
    bad = []
    for sent in SENT_SPLIT.split(PAREN.sub(" ", text)):
        s = sent.strip()
        while s and s[-1] in QUOTES + ".!?…~ ":  # '"안녕하세요."' 처럼 따옴표 안 마침표까지 벗긴다
            s = s[:-1]
        s = s.lstrip(QUOTES).strip()
        if len(re.sub(r"\s+", "", s)) <= 3:
            continue
        polite = _is_polite(s) or _is_polite(VOCATIVE_TAIL.sub("", s))
        if (register == "존댓말") != polite:
            bad.append(s[-20:])
    return bad


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _is_str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


class _Reader:
    """파일을 한 번만 읽어, 같은 바이트로 해시하고 파싱한다. 읽은 파일은 감사 입력으로 남는다."""

    def __init__(self, errors: list):
        self.errors = errors
        self.inputs: list[dict] = []

    def raw(self, path: Path, label: str, required: bool = True) -> bytes | None:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            if required:
                self.errors.append(f"{label} 없음")
            return None
        except OSError as e:  # 파일 자리에 디렉터리, 권한 등
            self.errors.append(f"{label} 을 읽을 수 없음: {e.__class__.__name__}")
            return None
        self.inputs.append({"key": f"pack:{label}", "name": label,
                            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
        return data

    def text(self, path, label, required=True) -> str | None:
        data = self.raw(path, label, required)
        if data is None:
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            self.errors.append(f"{label}: UTF-8 이 아님")
            return None

    def obj(self, path, label, required=True) -> dict | None:
        text = self.text(path, label, required)
        if text is None:
            return None
        try:
            v = json.loads(text)
        except json.JSONDecodeError as e:
            self.errors.append(f"{label} JSON 오류: {e}")
            return None
        if not isinstance(v, dict):
            self.errors.append(f"{label}: 객체가 아님")
            return None
        return v

    def rows(self, path, label) -> list[dict]:
        text = self.text(path, label)
        rows = []
        for i, line in enumerate((text or "").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as e:
                self.errors.append(f"{label} {i}행 JSON 오류: {e}")
                continue
            if not isinstance(row, dict):
                self.errors.append(f"{label} {i}행: 객체가 아님")
                continue
            rows.append(row)
        return rows


def pack_version(files: dict) -> str:
    """spec/factory.md 1절: 원본 목록(경로 → SHA-256)을 정렬한 JSON 의 SHA-256 앞 12자리."""
    shas = {p: f.get("sha256") for p, f in files.items()}
    return hashlib.sha256(json.dumps(shas, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def _compile_pattern(pattern: str):
    """실행할 re와 같은 파서로 문법을 제한한다 (수량자·역참조 등은 실행하지 않는다)."""
    tree = regex_parser.parse(pattern, 0)

    def check(nodes):
        for op, arg in nodes:
            if op == regex_parser.SUBPATTERN:
                check(arg[3])
            elif op == regex_parser.BRANCH:
                for branch in arg[1]:
                    check(branch)
            elif op in (regex_parser.ASSERT, regex_parser.ASSERT_NOT):
                check(arg[1])
            elif op not in (regex_parser.LITERAL, regex_parser.NOT_LITERAL, regex_parser.IN,
                            regex_parser.ANY, regex_parser.AT, regex_parser.CATEGORY):
                raise ValueError(f"허용하지 않는 정규식 문법: {op}")

    check(tree)
    # 파서가 없애는 전역 플래그와 문자 집합으로 합치는 선택(a|b)도 검사한다.
    # Tokenizer는 escape를 한 토큰으로 읽는다. 문자 집합·주석 안의 |는 선택이 아니다.
    tokens = regex_parser.Tokenizer(pattern)
    choices = 0
    while tokens.next is not None:
        char = tokens.get()
        if char == "[":
            tokens.match("^")
            tokens.match("]")  # 첫 ]는 문자 집합의 원소
            while tokens.next is not None and tokens.get() != "]":
                pass
        elif char == "(" and tokens.match("?"):
            if tokens.match("#"):
                while tokens.next is not None and tokens.get() != ")":
                    pass
            elif tokens.next is not None and tokens.next in "aiLmsux-":
                raise ValueError("인라인 플래그는 허용하지 않음")
        elif char == "|":
            choices += 1
    if choices > MAX_CHOICES:
        raise ValueError(f"선택(|) {choices}개 > {MAX_CHOICES}개")
    return re.compile(pattern)


def _check_canon(canon: dict, errors: list) -> tuple[dict, dict, list]:
    """canon.json 구조 검사. (elements, speech, 컴파일된 금기 패턴) — 틀린 부분은 비워서 넘긴다."""
    for k in ("name", "token"):
        if not isinstance(canon.get(k), str) or not canon.get(k):
            errors.append(f"canon.json: {k} 가 비어 있지 않은 문자열이 아님")
            canon[k] = None
    elements = canon.get("elements")
    if not isinstance(elements, dict):
        errors.append("canon.json: elements 가 객체가 아님")
        elements = {}
    for code, el in list(elements.items()):
        if not isinstance(el, dict) or not _is_str_list(el.get("keys", [])) or "" in el.get("keys", []):
            errors.append(f"canon.json: 요소 {code} 의 모양 오류 ({{label, keys: [..]}})")
            elements.pop(code)
    speech = canon.get("speech")
    if not isinstance(speech, dict):  # 말투·금기 검사가 조용히 꺼지지 않게
        errors.append("canon.json: speech 가 객체가 아님")
        speech = {}
    reg = speech.get("register")
    if reg is not None and not (reg in REGISTERS or (
            isinstance(reg, dict) and reg.get("default") in REGISTERS and isinstance(reg.get("by_situation", {}), dict)
            and all(v in REGISTERS for v in reg.get("by_situation", {}).values()))):
        errors.append(f"canon.json: speech.register 오류 {reg!r} (존댓말|반말 또는 {{default, by_situation}})")
        speech = {**speech, "register": None}
    for key in ("banned", "banned_patterns", "scripts_banned"):
        if not _is_str_list(speech.get(key, [])):
            errors.append(f"canon.json: speech.{key} 가 문자열 목록이 아님")
            speech = {**speech, key: []}
    for s in speech.get("scripts_banned", []):
        if s not in SCRIPTS:
            errors.append(f"canon.json: 모르는 금지 문자 종류 {s!r} (가능: {sorted(SCRIPTS)})")
    patterns = []
    for pat in speech.get("banned_patterns", []):
        if len(pat) > MAX_PATTERN:
            errors.append(f"canon.json: 금기 패턴이 너무 김 ({len(pat)}자 > {MAX_PATTERN})")
            continue
        try:
            patterns.append((pat, _compile_pattern(pat)))
        except (re.error, ValueError) as e:
            errors.append(f"canon.json: 금기 패턴 오류 {pat!r}: {e}")
    return elements, speech, patterns


def _check_coverage(cov: dict, elements: dict, errors: list) -> dict:
    """coverage.json 구조 검사 — 정본에 없는 요소·모르는 형식·잘못된 수는 오류. 쓸 수 있는 부분만 돌려준다."""
    def counts(where, per, allowed):
        if not isinstance(per, dict):
            errors.append(f"coverage.json {where}: 객체가 아님")
            return {}
        good = {}
        for k, n in per.items():
            if k not in allowed:
                errors.append(f"coverage.json {where}: 모르는 키 {k!r}")
            elif not isinstance(n, int) or isinstance(n, bool) or n < 0:
                errors.append(f"coverage.json {where}/{k}: 0 이상의 정수가 아님 ({n!r})")
            else:
                good[k] = n
        return good

    out = {"format_totals": counts("format_totals", cov.get("format_totals", {}), FORMATS), "cells": {},
           "pairs": {}, "voices": {}}
    def section(key):
        v = cov.get(key, {})
        if not isinstance(v, dict):
            errors.append(f"coverage.json {key}: 객체가 아님")
            return {}
        return v

    for code, per in section("cells").items():
        if code not in elements:
            errors.append(f"coverage.json cells: 정본에 없는 요소 {code}")
        else:
            out["cells"][code] = counts(f"cells/{code}", per, FORMATS)
    for pair, per in section("pairs").items():
        codes = pair.split("+")
        if len(codes) != 2 or not all(c in elements for c in codes):
            errors.append(f"coverage.json pairs: '{pair}' 는 정본 요소 두 개(A+B)가 아님")
        else:
            out["pairs"][pair] = counts(f"pairs/{pair}", per, FORMATS)
    for fmt, per in section("voices").items():
        if fmt not in FORMATS:
            errors.append(f"coverage.json voices: 모르는 형식 {fmt!r}")
        else:
            out["voices"][fmt] = counts(f"voices/{fmt}", per, VOICES)
    sb = cov.get("shared_boundary")
    if sb is not None and (not isinstance(sb, int) or isinstance(sb, bool) or sb < 0):
        errors.append(f"coverage.json shared_boundary: 0 이상의 정수가 아님 ({sb!r})")
        sb = None
    out["shared_boundary"] = sb
    return out


def _expected_register(register, situation: list, axes: dict) -> str | None:
    """항목에 기대하는 말투. 상대가 둘 이상이라 기준이 갈리면 None."""
    if isinstance(register, str):
        return register
    by = register.get("by_situation", {})
    hits = [t for t in situation if t in by]
    if not hits:
        return register.get("default")
    # 걸린 태그와 같은 축에 by_situation 밖의 태그가 또 있으면 (아이 + 손님) 기준이 갈린다
    same_axis = {t for vals in axes.values() if any(h in vals for h in hits) for t in vals}
    if len({by[t] for t in hits}) > 1 or any(t in same_axis and t not in by for t in situation):
        return None
    return by[hits[0]]


def item_env(canon: dict, tags: dict, skel: dict, token) -> dict:
    """항목 판정에 공유할 정본·레지스트리. 구조 오류는 errors에 따로 둔다."""
    errors = []
    elements, speech, patterns = _check_canon(canon, errors)
    axes = tags.get("axes") if isinstance(tags.get("axes"), dict) else {}
    if not all(_is_str_list(v) for v in axes.values()):
        errors.append("_tags.json: axes 는 {축: [값, ...]} 이어야 함")
        axes = {k: v for k, v in axes.items() if _is_str_list(v)}
    skeletons = skel.get("skeletons") if isinstance(skel.get("skeletons"), list) else []
    skeleton_ids = {s["id"] for s in skeletons if isinstance(s, dict) and isinstance(s.get("id"), str)}
    if len(skeleton_ids) != len(skeletons):
        errors.append("_boundary.json: id 가 없는 뼈대가 있음")
    return {"elements": elements, "speech": speech, "patterns": patterns, "axes": axes,
            "allowed_tags": {v for vals in axes.values() for v in vals}, "skeleton_ids": skeleton_ids,
            "name": canon.get("name"), "token": token, "errors": errors}


def _item_schema(it: dict, n: int, env: dict) -> tuple[list, bool]:
    """스키마 오류와 집계 가능한 항목인지 여부. 기존 감사의 제외 경계를 유지한다."""
    errors = []
    iid = it.get("id") if isinstance(it.get("id"), str) else f"#{n}"
    missing = [f for f in ITEM_FIELDS if f not in it]
    if missing:
        return [f"{iid}: 필드 누락 {missing}"], False
    bad_types = [f for f in ("id", "character", "format", "prompt", "response") if not isinstance(it[f], str)]
    bad_types += [f for f in ("source_fields", "situation") if not _is_str_list(it[f])]
    if bad_types:
        return [f"{iid}: 필드 타입 오류 {bad_types}"], False
    if it["character"] != env["token"]:
        errors.append(f"{iid}: character {it['character']!r} ≠ 팩 토큰 {env['token']!r}")
    if it["format"] not in FORMATS:
        return errors + [f"{iid}: format 오류 {it['format']!r}"], False
    if it.get("voice", "char") not in VOICES:
        return errors + [f"{iid}: voice 오류 {it.get('voice')!r}"], False
    for code in it["source_fields"]:
        if code not in env["elements"]:
            errors.append(f"{iid}: 정본에 없는 요소 {code}")
    for tag in it["situation"]:
        if tag not in env["allowed_tags"]:
            errors.append(f"{iid}: 태그 레지스트리에 없는 상황 태그 {tag!r}")
    if "skeleton" in it and not isinstance(it["skeleton"], str):
        return errors + [f"{iid}: skeleton 이 문자열이 아님"], False
    if "skeleton" in it and it["skeleton"] not in env["skeleton_ids"]:
        errors.append(f"{iid}: 없는 경계 뼈대 {it['skeleton']!r}")
    return errors, True


def _voice(it: dict) -> str:
    return it.get("voice") or ("narr" if it["format"] == "서술 문서" else "char")


def check_item(it: dict, n: int, env: dict) -> tuple[list, list]:
    """단일 항목의 오류·경고. id/본문 중복·배정 수 등 집합 규칙은 호출자가 판정한다."""
    errors, usable = _item_schema(it, n, env)
    warnings = []
    if not usable:
        return errors, warnings
    iid, both = it["id"], it["prompt"] + it["response"]
    token, name, speech = env["token"], env["name"], env["speech"]
    bare = both.replace(token, "") if isinstance(token, str) and token else both  # 토큰은 지칭 수단
    for script in speech.get("scripts_banned", []):
        if script in SCRIPTS and re.search(SCRIPTS[script], bare):
            errors.append(f"{iid}: 금지 문자 혼입 ({script})")
    if not (name and name in both) and not (token and token in both):
        (warnings if it["format"] == "시연" else errors).append(f"{iid}: 이름·토큰 미등장")
    if _voice(it) != "char":
        return errors, warnings
    spoken = PAREN.sub(" ", it["response"])  # 괄호 안 지문은 말투·금기 검사 밖
    for banned in speech.get("banned", []):
        if banned in spoken:
            errors.append(f"{iid}: 금기 표현 {banned!r}")
    for pat, rx in env["patterns"]:
        if rx.search(spoken):
            errors.append(f"{iid}: 금기 표현 패턴 {pat!r}")
    register = speech.get("register")
    if register:
        want = _expected_register(register, it["situation"], env["axes"])
        if want is None:
            warnings.append(f"{iid}: 상대가 둘 이상이라 말투 기준이 갈림 — 사람 확인")
        else:
            for sent in register_violations(it["response"], want):
                errors.append(f"{iid}: {want} 아님 — …{sent}")
    return errors, warnings


def cell_counts(items: list[dict]) -> Counter:
    return Counter((code, it["format"]) for it in items for code in set(it["source_fields"]))


def pair_counts(items: list[dict], pairs) -> Counter:
    return Counter((pair, it["format"]) for pair in pairs for it in items
                   if set(pair.split("+")) <= set(it["source_fields"]))


def audit(pack_dir: Path, packs_root: Path, rd: _Reader | None = None) -> dict:
    """rd 를 넘기면 안전망이 감사 도중에 멈춰도 그때까지 읽은 입력·오류를 보고할 수 있다."""
    rd = rd if rd is not None else _Reader([])
    errors = rd.errors
    warnings: list[str] = []

    meta = rd.obj(pack_dir / "pack.json", "pack.json") or {}
    files = meta.get("files") if isinstance(meta.get("files"), dict) else {}
    if not isinstance(meta.get("files"), dict):
        errors.append("pack.json: files 가 객체가 아님")
    version = pack_version(files) if all(isinstance(f, dict) for f in files.values()) else None
    if meta.get("version") != version:
        errors.append(f"pack.json version {meta.get('version')!r} ≠ 원본 기록으로 계산한 {version!r}")

    canon = rd.obj(pack_dir / "canon.json", "canon.json") or {}
    cov_raw = rd.obj(pack_dir / "dataset/coverage.json", "dataset/coverage.json") or {}
    items = rd.rows(pack_dir / "dataset/items.jsonl", "dataset/items.jsonl")
    evals = rd.rows(pack_dir / "dataset/eval.jsonl", "dataset/eval.jsonl")
    groups = rd.obj(pack_dir / "dataset/scoring-groups.json", "dataset/scoring-groups.json") or {}
    rd.raw(pack_dir / "canon.md", "canon.md")
    rd.raw(pack_dir / "concept.json", "concept.json")
    tags = rd.obj(packs_root / "_tags.json", "_tags.json (팩 루트)") or {}
    if not (packs_root / "_boundary.json").exists():
        warnings.append("_boundary.json (팩 루트) 없음 — 공통 경계 뼈대를 대조하지 못했다")
    skel = rd.obj(packs_root / "_boundary.json", "_boundary.json (팩 루트)", required=False) or {}

    # --- 원본 무결성: 감사가 읽는 원본은 전부 기록돼 있어야 하고, 기록된 원본은 전부 SHA-256 이 같아야 한다 ---
    for rel in SOURCES:
        if not isinstance(files.get(rel), dict):
            errors.append(f"원본이 pack.json 에 기록돼 있지 않음: {rel}")
    read = {i["name"]: i["sha256"] for i in rd.inputs}
    for rel, rec in files.items():
        if pack_dir.resolve() not in (pack_dir / rel).resolve().parents:
            errors.append(f"pack.json 에 팩 밖 경로: {rel}")
            continue
        if rel not in read:  # 감사가 내용을 보지 않는 원본(refs.json, selection.json …)도 해시는 대조한다
            data = rd.raw(pack_dir / rel, rel)
            if data is None:
                continue  # rd 가 '없음'·'읽을 수 없음' 을 오류로 남겼다
            read[rel] = rd.inputs[-1]["sha256"]
        if not isinstance(rec, dict) or read.get(rel) != rec.get("sha256"):
            errors.append(f"원본이 pack.json 기록과 다름: {rel}")

    env = item_env(canon, tags, skel, meta.get("token"))
    errors.extend(env["errors"])
    if canon.get("token") != meta.get("token"):
        errors.append(f"canon.json: token {canon.get('token')!r} ≠ pack.json token {meta.get('token')!r}")
    elements = env["elements"]
    cov = _check_coverage(cov_raw, elements, errors)

    # --- 항목 판정과 집계 대상 선별 ---
    ids, good = set(), []
    for n, it in enumerate(items, 1):
        item_errors, item_warnings = check_item(it, n, env)
        errors.extend(item_errors)
        warnings.extend(item_warnings)
        # id 유일성은 집합 규칙. 필드 타입이 맞으면 format 등으로 제외된 항목도 대조한다.
        if all(f in it for f in ITEM_FIELDS) and all(
                isinstance(it[f], str) for f in ("id", "character", "format", "prompt", "response")) and all(
                _is_str_list(it[f]) for f in ("source_fields", "situation")):
            if it["id"] in ids:
                errors.append(f"{it['id']}: id 중복")
            ids.add(it["id"])
        if _item_schema(it, n, env)[1]:
            good.append(it)
    items = good

    # --- 형식 총량·셀·경계 셀·목소리·공통 뼈대 ---
    fmt_counts = Counter(it["format"] for it in items)
    for fmt, want in cov["format_totals"].items():
        if fmt_counts.get(fmt, 0) != want:
            errors.append(f"형식 {fmt}: {fmt_counts.get(fmt, 0)} ≠ 목표 {want}")
    counted_cells = cell_counts(items)
    counted_pairs = pair_counts(items, cov["pairs"])
    cells = {}
    for code in elements:
        for fmt in FORMATS:
            want = cov["cells"].get(code, {}).get(fmt, 0)
            got = counted_cells.get((code, fmt), 0)
            cells.setdefault(code, {})[fmt] = {"want": want, "got": got}
            if got != want:
                errors.append(f"셀 {code}/{fmt}: {got} ≠ 배정 {want}")
    for pair, per in cov["pairs"].items():
        for fmt, want in per.items():
            got = counted_pairs.get((pair, fmt), 0)
            if got != want:
                errors.append(f"경계 셀 {pair}/{fmt}: {got} ≠ 배정 {want}")
    for fmt, per in cov["voices"].items():
        vc = Counter(_voice(it) for it in items if it["format"] == fmt)
        for v, want in per.items():
            if vc.get(v, 0) != want:
                errors.append(f"목소리 {fmt}/{v}: {vc.get(v, 0)} ≠ 배정 {want}")
    if cov["shared_boundary"] is not None:
        got = sum(1 for it in items if "skeleton" in it)
        if got != cov["shared_boundary"]:
            errors.append(f"공통 경계 뼈대 항목: {got} ≠ 배정 {cov['shared_boundary']}")

    # --- 중복·패러프레이즈 하한 ---
    for key in ("prompt", "response"):
        seen = {}
        for it in items:
            h = _norm(it[key])
            if h in seen:
                errors.append(f"{it['id']}: {key} 중복 ({seen[h]})")
            seen[h] = it["id"]
    for code, el in elements.items():
        for k in el.get("keys", []):
            n = sum(1 for it in items if k in it["prompt"] + it["response"])
            if n < 3:
                errors.append(f"사실 {code} '{k}': {n}개 항목 < 3")

    # --- 평가 문항 (빈 파일도 30개가 아니므로 오류) ---
    eids, good_ev = set(), []
    for n, ev in enumerate(evals, 1):
        eid = ev.get("id") if isinstance(ev.get("id"), str) else f"#{n}"
        missing = [f for f in EVAL_FIELDS if f not in ev]
        if missing or not all(isinstance(ev.get(f), str) for f in ("id", "type", "question")) \
                or not _is_str_list(ev.get("checklist")):
            errors.append(f"평가 {eid}: 필드 누락·타입 오류")
            continue
        if eid in eids:
            errors.append(f"평가 {eid}: id 중복")
        eids.add(eid)
        for k in ev["checklist"]:
            if k not in groups:
                warnings.append(f"평가 {eid}: 체크리스트 '{k}' 의 동의 표현 그룹 없음 (키워드 그대로 채점)")
        good_ev.append((eid, ev))
    ev_counts = Counter(ev.get("type") for _, ev in good_ev)
    if dict(ev_counts) != EVAL_COUNTS:
        errors.append(f"평가 문항 유형 수 {dict(ev_counts)} ≠ {EVAL_COUNTS}")
    prompts = {_norm(it["prompt"]) for it in items}
    for eid, ev in good_ev:
        if _norm(ev["question"]) in prompts:
            errors.append(f"평가 {eid}: 학습 항목과 같은 질문 (평가 오염)")

    return {"pack": pack_dir.name, "pack_version": version, "ok": not errors,
            "errors": errors, "warnings": warnings, "cells": cells, "inputs": rd.inputs,
            "counts": {"items": len(items), "eval": len(good_ev), "formats": dict(fmt_counts)}}


def cells_table(report: dict) -> str:
    """사람용 셀 표 (coverage.json 에서 만든다 — 손으로 고치지 않는다)."""
    lines = [f"# {report['pack']} 셀 표 (팩 {report['pack_version']})", "",
             "| 요소 | " + " | ".join(FORMATS) + " |", "| --- |" + " ---: |" * len(FORMATS)]
    for code, per in report["cells"].items():
        row = []
        for fmt in FORMATS:
            c = per[fmt]
            row.append(f"{c['got']}/{c['want']}" + ("" if c["got"] == c["want"] else " ✗"))
        lines.append(f"| {code} | " + " | ".join(row) + " |")
    return "\n".join(lines) + "\n"


def validate_audit(world, params: dict, role: str) -> None:
    pack_path(world, params.get("pack"))


def emit(ctx, name: str, payload: bytes) -> None:
    """결과 바이트와 그 바이트의 SHA-256을 작업에 함께 기록한다."""
    atomic_write(ctx.world.config.outputs_dir / ctx.id / "files" / name, payload)
    ctx.add_output({"name": name, "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload),
                    "node": None, "remote": None, "remote_sha256": None, "verified": False})


def write_manifest(ctx) -> None:
    job = ctx.job
    atomic_write(ctx.world.config.outputs_dir / ctx.id / "manifest.json",
                 json.dumps({"job": job["id"], "kind": job["kind"], "created_by": job["created_by"],
                             "session_id": None, "params": job["params"], "conditions": job.get("conditions"),
                             "inputs": job["inputs"], "outputs": job["outputs"], "inputs_verified": True},
                            ensure_ascii=False, indent=2).encode("utf-8"))


def run_audit(ctx) -> dict:
    pack_dir = pack_path(ctx.world, ctx.params["pack"])
    rd = _Reader([])
    try:
        report = audit(pack_dir, ctx.world.config.packs_dir, rd)
    except Exception as e:  # 안전망: 구조 검사가 놓친 모양도 작업을 죽이지 않고, 그때까지의 입력·오류와 함께 보고한다
        report = {"pack": pack_dir.name, "pack_version": None, "ok": False, "warnings": [], "cells": {},
                  "inputs": rd.inputs, "counts": {},
                  "errors": rd.errors + [f"감사 중 처리하지 못한 팩 구조: {e.__class__.__name__}: {e}"]}
    for entry in report["inputs"]:
        ctx.add_input(entry)
    for name, data in (("audit.json", json.dumps(report, ensure_ascii=False, indent=2)),
                       ("cells.md", cells_table(report))):
        emit(ctx, name, data.encode("utf-8"))
    write_manifest(ctx)
    ctx.log(f"감사 {report['pack']} (팩 {report['pack_version']}): 오류 {len(report['errors'])}, "
            f"경고 {len(report['warnings'])}")
    return {"pack_version": report["pack_version"], "ok": report["ok"],
            "errors": len(report["errors"]), "warnings": len(report["warnings"])}
