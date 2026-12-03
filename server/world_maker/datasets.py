"""학습 데이터셋: 그림(입력 저장소의 input:<sha256>)과 캡션 묶음. 캐릭터 팩과 상관없이 LoRA를 학습할 재료다.

파일 하나(<home>/datasets/<id>.json)가 정본이고 접수 잠금 안에서 읽고 쓴다. 사람의 편집은 revision으로,
작업의 쓰기(캡션 채우기·학습 기록)는 항목 단위 비교로 다른 편집을 덮지 않는다.

    {id, name, purpose, style, trigger, items: [{ref, caption, anchor?, weight?, source?}], runs: [...],
     revision, created_at, updated_at, updated_by}

- purpose: identity(인물 동일성) · style(그림체) · concept(의상·사물 등).
- style: colab/visual.json styles 의 이름 — 학습 프로필과 LoRA를 꽂을 워크플로를 정한다.
- anchor: identity 학습에서 체크포인트마다 얼굴 유사도를 잴 기준 그림(하나). 없으면 마지막 체크포인트를 쓴다.
- weight: 학습에서 이 그림의 강도(0.1~1, 기본 1). 손실에 곱해져 덜 따라 배운다.
- version: 항목(ref·caption·anchor·weight)의 내용 해시 앞 12자리. 내용이 같으면 버전도 같다.
"""

from __future__ import annotations

import hashlib
import json
import re

from . import visual
from .core import JobError
from .files import atomic_write
from .store import RecordError, encode_record, new_id, now

PURPOSES = ("identity", "style", "concept")
MAX_ITEMS = 400
MAX_CAPTION = 2000
ID_RE = re.compile(r"dataset_[A-Za-z0-9_]{1,80}")


class DatasetError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def version(items: list[dict]) -> str:
    core = [{"ref": i["ref"], "caption": i.get("caption", ""), "anchor": bool(i.get("anchor")),
             **({"weight": i["weight"]} if "weight" in i else {})} for i in items]  # 강도가 없으면 예전 버전 그대로
    return hashlib.sha256(encode_record(core)).hexdigest()[:12]


class Datasets:
    def __init__(self, world):
        self.world = world
        self.dir = world.config.home / "datasets"

    # ---------- 읽기 ----------
    def _path(self, did: str):
        if not isinstance(did, str) or not ID_RE.fullmatch(did):
            raise DatasetError("데이터셋 없음", 404)
        return self.dir / f"{did}.json"

    def _load(self, did: str) -> dict:
        try:
            return json.loads(self._path(did).read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise DatasetError("데이터셋 없음", 404) from None
        except (OSError, ValueError) as e:
            raise DatasetError(f"데이터셋 파일 읽기 실패 ({self._path(did)}): {e}", 503) from e

    @staticmethod
    def _view(d: dict) -> dict:
        return {**d, "version": version(d["items"]),
                "captioned": sum(1 for i in d["items"] if i.get("caption", "").strip())}

    def all(self) -> list[dict]:
        with self.world.admit:
            if not self.dir.is_dir():
                return []
            out = []
            for p in sorted(self.dir.glob("dataset_*.json")):
                d = self._view(self._load(p.stem))
                out.append({k: v for k, v in d.items() if k != "items"} | {"count": len(d["items"])})
            return sorted(out, key=lambda d: d["updated_at"], reverse=True)

    def get(self, did: str) -> dict:
        with self.world.admit:
            return self._view(self._load(did))

    # ---------- 검사 ----------
    @staticmethod
    def _body(body, allowed: set[str], required: set[str]) -> dict:
        if not isinstance(body, dict) or set(body) - allowed or required - set(body):
            raise DatasetError(f"요청은 {sorted(allowed)} 키의 객체여야 합니다 (필수: {sorted(required)}).")
        try:
            encode_record(body)
        except RecordError as e:
            raise DatasetError(str(e)) from e
        return body

    def _fields(self, body: dict, out: dict) -> None:
        if "name" in body:
            if not isinstance(body["name"], str) or not 1 <= len(body["name"].strip()) <= 80:
                raise DatasetError("name은 앞뒤 공백을 뺀 1~80자 문자열이어야 합니다.")
            out["name"] = body["name"].strip()
        if "purpose" in body:
            if body["purpose"] not in PURPOSES:
                raise DatasetError(f"purpose는 {', '.join(PURPOSES)} 중 하나여야 합니다.")
            out["purpose"] = body["purpose"]
        if "style" in body:
            try:
                visual.style(body["style"])
            except ValueError as e:
                raise DatasetError(str(e)) from None
            out["style"] = body["style"]
        if "trigger" in body:
            t = body["trigger"]
            if not isinstance(t, str) or not re.fullmatch(r"[^\s,]{2,40}", t):
                raise DatasetError("trigger는 공백·쉼표 없는 2~40자여야 합니다 (예: sera_wm).")
            out["trigger"] = t
        if "items" in body:
            out["items"] = self._items(body["items"])

    def _items(self, items) -> list[dict]:
        if not isinstance(items, list) or len(items) > MAX_ITEMS:
            raise DatasetError(f"items는 {MAX_ITEMS}개 이하의 목록이어야 합니다.")
        out, seen = [], set()
        for item in items:
            if not isinstance(item, dict) or set(item) - {"ref", "caption", "anchor", "weight", "source"}:
                raise DatasetError("항목은 ref·caption·anchor·weight·source 키의 객체여야 합니다.")
            ref, caption = item.get("ref"), item.get("caption", "")
            from .kinds.prompt import image_type  # 학습 도구가 읽을 수 있는 그림만 받는다
            try:
                image_type(self.world.input_path(ref))
            except JobError as e:
                raise DatasetError(f"{ref}: {e}") from None
            if ref in seen:
                raise DatasetError(f"같은 그림이 두 번 들어 있습니다: {ref}")
            if not isinstance(caption, str) or len(caption) > MAX_CAPTION:
                raise DatasetError(f"caption은 {MAX_CAPTION}자 이하의 글이어야 합니다.")
            if "anchor" in item and not isinstance(item["anchor"], bool):
                raise DatasetError("anchor는 true/false여야 합니다.")
            w = item.get("weight", 1)
            if type(w) not in (int, float) or not 0.1 <= w <= 1:
                raise DatasetError("weight(강도)는 0.1~1 사이의 수여야 합니다.")
            if "source" in item and not isinstance(item["source"], str):
                raise DatasetError("source는 글이어야 합니다.")
            seen.add(ref)
            out.append({"ref": ref, "caption": caption.strip(),
                        **({"anchor": True} if item.get("anchor") else {}),
                        **({"weight": round(float(w), 2)} if w != 1 else {}),
                        **({"source": item["source"]} if item.get("source") else {})})
        if sum(1 for i in out if i.get("anchor")) > 1:
            raise DatasetError("기준 그림(anchor)은 하나만 둘 수 있습니다.")
        return out

    @staticmethod
    def _revision(value, current: dict) -> None:
        if type(value) is not int or value < 1:
            raise DatasetError("base_revision은 1 이상의 정수여야 합니다.")
        if value != current["revision"]:
            raise DatasetError("다른 곳에서 바뀌었습니다 — 다시 읽으세요.", 409)

    def _save(self, d: dict) -> dict:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            atomic_write(self._path(d["id"]), encode_record(d))
        except (OSError, ValueError) as e:
            raise DatasetError(f"데이터셋 저장 실패: {e}", 503) from e
        self.world.events.publish("dataset", d["id"])
        return self._view(d)

    # ---------- 사람의 편집 ----------
    def create(self, body, role: str) -> dict:
        body = self._body(body, {"name", "purpose", "style", "trigger", "items"}, {"name", "purpose", "style", "trigger"})
        with self.world.admit:
            d = {"id": new_id("dataset"), "items": [], "runs": [], "revision": 1,
                 "created_at": now(), "updated_at": now(), "updated_by": role}
            self._fields(body, d)
            return self._save(d)

    def update(self, did: str, body, role: str) -> dict:
        body = self._body(body, {"name", "purpose", "style", "trigger", "items", "base_revision"}, {"base_revision"})
        with self.world.admit:
            d = self._load(did)
            self._revision(body["base_revision"], d)
            self._fields(body, d)
            d.update(revision=d["revision"] + 1, updated_at=now(), updated_by=role)
            return self._save(d)

    def delete(self, did: str, base_revision) -> None:
        with self.world.admit:
            d = self._load(did)
            self._revision(base_revision, d)
            for j in self.world.jobs.all():
                if j["kind"].startswith("dataset.") and j["state"] in ("queued", "running") \
                        and j["params"].get("dataset") == did:
                    raise DatasetError(f"이 데이터셋을 쓰는 작업이 열려 있습니다: {j['id']}", 409)
            self._path(did).unlink()
            self.world.events.publish("dataset", did)

    # ---------- 작업의 쓰기 ----------
    def fill_captions(self, did: str, captions: dict[str, str], expected: dict[str, str], by: str) -> dict:
        """ref → 새 캡션. 접수 때의 캡션(expected)과 지금 캡션이 같은 항목만 바꾼다 — 그 사이 사람이 고친 캡션은 둔다."""
        with self.world.admit:
            d = self._load(did)
            changed, kept = 0, 0
            for item in d["items"]:
                if item["ref"] not in captions:
                    continue
                if item.get("caption", "") == expected.get(item["ref"], ""):
                    item["caption"] = captions[item["ref"]][:MAX_CAPTION]
                    changed += 1
                else:
                    kept += 1
            if changed:
                d.update(revision=d["revision"] + 1, updated_at=now(), updated_by=by)
                self._save(d)
            return {"changed": changed, "kept": kept}

    def record_run(self, did: str, run: dict, by: str) -> None:
        """학습 기록을 더하거나(같은 job이면) 바꾼다. 항목은 건드리지 않는다."""
        with self.world.admit:
            d = self._load(did)
            d["runs"] = [r for r in d.get("runs", []) if r["job"] != run["job"]] + [run]
            d.update(revision=d["revision"] + 1, updated_at=now(), updated_by=by)
            self._save(d)
