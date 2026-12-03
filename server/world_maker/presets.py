"""워크플로별 생성 폼 프리셋. 파일만 정본으로 두고 접수 잠금 안에서 읽고 쓴다."""

from __future__ import annotations

import json

from .files import atomic_write
from .store import RecordError, encode_record, new_id, now
from .workflows import TemplateError, _coerce, for_values


class PresetError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class FormPresets:
    def __init__(self, world):
        self.world = world
        self.path = world.config.home / "form-presets.json"

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("presets"), list):
                raise ValueError("presets 목록의 객체여야 합니다.")
            ids, names = set(), set()
            for item in data["presets"]:
                if (not isinstance(item, dict)
                        or not all(isinstance(item.get(k), str) and item[k]
                                   for k in ("id", "name", "workflow", "updated_at", "updated_by"))
                        or not isinstance(item.get("values"), dict)
                        or type(item.get("revision")) is not int or item["revision"] < 1):
                    raise ValueError("프리셋 필드 형식이 올바르지 않습니다.")
                key = (item["workflow"], item["name"])
                if item["id"] in ids or key in names:
                    raise ValueError("프리셋 id 또는 이름이 중복됩니다.")
                ids.add(item["id"])
                names.add(key)
            encode_record(data)  # 깨진 문자·NaN도 요청 오류로 알린다.
            return data["presets"]
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            raise PresetError(f"프리셋 파일 읽기 실패 ({self.path}): {e}", 503) from e

    def all(self) -> list[dict]:
        with self.world.admit:
            return sorted(self._read(), key=lambda item: item["name"])

    @staticmethod
    def _body(body, allowed: set[str], required: set[str]) -> dict:
        if not isinstance(body, dict) or set(body) - allowed or required - set(body):
            raise PresetError(f"요청은 {sorted(allowed)} 키의 객체여야 합니다 (필수: {sorted(required)}).")
        try:
            encode_record(body)
        except RecordError as e:
            raise PresetError(str(e)) from e
        return body

    @staticmethod
    def _name(value) -> str:
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 80:
            raise PresetError("name은 앞뒤 공백을 뺀 1~80자 문자열이어야 합니다.")
        return value.strip()

    def _values(self, workflow, values) -> dict:
        if not isinstance(workflow, str) or workflow not in (templates := self.world.templates()):
            raise PresetError("없는 워크플로입니다.")
        if not isinstance(values, dict):
            raise PresetError("values는 객체여야 합니다.")
        params = for_values(templates[workflow], values)["params"]
        checked = {}
        for key, value in values.items():
            if key not in params or key == "prompt" or params[key]["type"] == "image":
                raise PresetError(f"프리셋에 담을 수 없는 파라미터: {key}")
            spec = params[key]
            try:
                checked[key] = None if spec.get("optional") and value in (None, "") else _coerce(key, spec, value)
            except TemplateError as e:
                raise PresetError(str(e)) from e
        return checked

    @staticmethod
    def _revision(value, current: dict) -> None:
        if type(value) is not int or value < 1:
            raise PresetError("base_revision은 1 이상의 정수여야 합니다.")
        if value != current["revision"]:
            raise PresetError("다른 곳에서 바뀌었습니다 — 목록을 다시 읽으세요.", 409)

    @staticmethod
    def _find(items: list[dict], pid: str) -> dict:
        item = next((item for item in items if item["id"] == pid), None)
        if item is None:
            raise PresetError("프리셋 없음", 404)
        return item

    def _save(self, items: list[dict], pid: str) -> None:
        try:
            atomic_write(self.path, encode_record({"presets": items}))
        except (OSError, ValueError) as e:
            raise PresetError(f"프리셋 파일 저장 실패 ({self.path}): {e}", 503) from e
        self.world.events.publish("preset", pid)

    @staticmethod
    def _unique(items: list[dict], candidate: dict) -> None:
        if any(item["id"] != candidate["id"] and item["workflow"] == candidate["workflow"]
               and item["name"] == candidate["name"] for item in items):
            raise PresetError("같은 워크플로에 같은 이름의 프리셋이 있습니다.", 409)

    def create(self, body, role: str) -> dict:
        with self.world.admit:
            items = self._read()
            body = self._body(body, {"name", "workflow", "values"}, {"name", "workflow", "values"})
            item = {"id": new_id("preset"), "name": self._name(body["name"]), "workflow": body["workflow"],
                    "values": self._values(body["workflow"], body["values"]), "revision": 1,
                    "updated_at": now(), "updated_by": role}
            self._unique(items, item)
            self._save([*items, item], item["id"])
            return item

    def update(self, pid: str, body, role: str) -> dict:
        with self.world.admit:
            items = self._read()
            old = self._find(items, pid)
            body = self._body(body, {"name", "values", "base_revision"}, {"base_revision"})
            self._revision(body["base_revision"], old)
            item = {**old, "revision": old["revision"] + 1, "updated_at": now(), "updated_by": role}
            if "name" in body:
                item["name"] = self._name(body["name"])
            if "values" in body:
                item["values"] = self._values(old["workflow"], body["values"])
            self._unique(items, item)
            self._save([item if entry["id"] == pid else entry for entry in items], pid)
            return item

    def delete(self, pid: str, base_revision) -> None:
        with self.world.admit:
            items = self._read()
            old = self._find(items, pid)
            self._revision(base_revision, old)
            self._save([item for item in items if item["id"] != pid], pid)
