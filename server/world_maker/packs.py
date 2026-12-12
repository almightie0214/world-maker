"""캐릭터 팩 원본·출처·레지스트리. 단계는 저장하지 않고 원본 기록에서 계산한다."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import threading
from datetime import datetime
from pathlib import Path

from .core import JobError, sha256_file
from .files import atomic_write
from .store import encode_record, now

CANON = ("canon.md", "canon.json")
DATASET = tuple("dataset/" + n for n in (
    "coverage.json", "items.jsonl", "eval.jsonl", "scoring-groups.json"))
SOURCES = ("concept.json", *CANON, "refs/refs.json", *DATASET)
REGISTRY = ("_tags.json", "_boundary.json")
WORLDS = "_worlds.json"  # 같은 읽기·쓰기 규칙을 쓰지만 생성·감사 입력은 아니다. 값은 접수 때 slots로 복사된다.
WORLD_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
CAST_ROLES = ("home", "cameo")  # 소속은 팩마다 한 세계, 까메오는 여러 세계에 둘 수 있다.
SELECTION = re.compile(r"identity/[a-z0-9][a-z0-9_-]*/selection\.json")


def identity_styles(view: dict) -> list[str]:
    """정체성 LoRA가 지금 쓸 수 있는(선택이 있고 재실행 필요가 아닌) 작풍들 — 장면 생성이 고를 수 있는 것."""
    return sorted(p.split("/")[1] for p in view["files"] if SELECTION.fullmatch(p) and p not in view["stale"])
RUN_ID = re.compile(r"job_[0-9]{14}_[0-9a-f]{6}")
DATASET_VERSION = re.compile(r"[0-9a-f]{12}")
BUILD_FILES = {"train.jsonl", "manifest.json", "dpo.jsonl"}
RUN_FILES = {"results.json", "scoring-groups.json", "integrity.json", "report.md", "meta.json"}
RUN_SUMMARY = ("run", "job", "at", "pack_version", "dataset_version", "model", "gpu", "verified", "pass",
               "round", "resumed_from")
RUN_OPTIONAL = ("method", "forgetting", "judge", "exports")
EXPORT_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")


class PackError(JobError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_concept(concept) -> None:
    if not isinstance(concept, dict) or any(
        not isinstance(concept.get(k), str) or not concept[k].strip()
        for k in ("name", "identity", "place")
    ):
        raise PackError("컨셉은 name·identity·place가 있는 객체여야 합니다.")
    seeds = concept.get("seeds")
    if not isinstance(seeds, list) or not 2 <= len(seeds) <= 3 or any(
        not isinstance(s, str) or not s.strip() for s in seeds
    ):
        raise PackError("컨셉 seeds는 비어 있지 않은 문자열 2~3개여야 합니다.")
    if "slots" in concept:
        slots = concept["slots"]
        if not isinstance(slots, dict) or any(not isinstance(v, str) for v in slots.values()):
            raise PackError("컨셉 slots는 {genre, world} 문자열 객체여야 합니다.")


def upstream(path: str) -> tuple[str, ...]:
    if path in CANON:
        return ("concept.json",)
    if path in ("refs/refs.json", DATASET[0], DATASET[2]):
        return CANON
    if path == DATASET[1]:
        return (*CANON, DATASET[0])
    if path == DATASET[3]:
        return (DATASET[2],)
    if SELECTION.fullmatch(path):
        return ("refs/refs.json",)
    return ()


class Packs:
    def __init__(self, world):
        self.world = world
        self.root = world.config.packs_dir
        # 레지스트리와 팩 쓰기·조회도 같은 잠금에 참여한다.
        self.lock = threading.RLock()

    def path(self, pack: str):
        from .kinds.factory import PACK_ID
        if not isinstance(pack, str) or not PACK_ID.fullmatch(pack):
            raise PackError("팩 id는 영문 소문자·숫자·밑줄 3~6자여야 합니다.")
        return self.root / pack

    def _load(self, pack: str) -> dict:
        path = self.path(pack) / "pack.json"
        if not path.is_file():
            raise PackError(f"팩 없음: {pack}", 404)
        return json.loads(path.read_bytes())

    @staticmethod
    def _source(path: str) -> None:
        if path not in SOURCES and not SELECTION.fullmatch(path):
            raise PackError(f"원본 경로가 아님: {path}")

    def _generated(self, jid: str | None, pack: str | None = None) -> dict:
        job = self.world.jobs.get(jid) if jid else None
        if not job or job["kind"] != "factory.generate" or job["state"] != "succeeded":
            raise PackError("semi는 성공한 factory.generate from_job이 필요합니다.")
        if pack is not None and job["params"].get("pack") != pack:
            raise PackError("생성 작업의 팩이 다릅니다.")
        return job

    def _draft(self, job: dict, path: str) -> bytes:
        if path not in {o["name"] for o in job["outputs"]}:
            raise PackError(f"생성 작업에 같은 이름의 초안이 없음: {path}")
        p = self.world.config.outputs_dir / job["id"] / "files" / path
        if not p.is_file():
            raise PackError(f"초안 파일 없음: {path}")
        return p.read_bytes()

    def _based_on(self, meta: dict, path: str, job: dict | None) -> dict:
        if job is None:
            return {p: meta["files"][p]["sha256"] for p in upstream(path) if p in meta["files"]}
        inputs = (job.get("conditions") or {}).get("inputs", {})
        outputs = {o["name"] for o in job["outputs"]}
        # eval+scoring-groups처럼 함께 만든 윗단계 초안은 접수 입력보다 새롭다.
        return {p: digest(self._draft(job, p)) if p in outputs else inputs[p]
                for p in upstream(path) if p in outputs or p in inputs}

    def _entry(self, data: bytes, mode: str, from_job: str | None, edited: bool,
               based_on: dict, by: str) -> dict:
        return {"sha256": digest(data), "bytes": len(data), "mode": mode,
                "from_job": from_job, "edited": edited, "based_on": based_on, "by": by, "at": now()}

    def _save(self, meta: dict, files: dict[str, bytes]) -> None:
        from .kinds.factory import pack_version
        meta["version"] = pack_version(meta["files"])
        payload = encode_record(meta)
        base = self.path(meta["id"])
        for path, data in files.items():
            atomic_write(base / path, data)
        atomic_write(base / "pack.json", payload)
        self.world.events.publish("pack", meta["id"])

    def create(self, concept: dict, token: str, mode: str = "manual",
               from_job: str | None = None, by: str = "agent") -> dict:
        from .kinds.factory import PACK_ID
        check_concept(concept)
        if not isinstance(token, str) or not token.startswith("ch_") or not PACK_ID.fullmatch(token[3:]):
            raise PackError("토큰은 ch_ + 이름에서 도출한 영문 소문자·숫자·밑줄 3~6자여야 합니다.")
        if mode not in ("manual", "semi", "auto"):
            raise PackError("모드는 manual·semi·auto 중 하나여야 합니다.")
        if mode == "manual" and from_job is not None:
            raise PackError("manual에는 from_job을 지정할 수 없습니다.")
        data = encode_record(concept)
        with self.lock:
            edited = False
            if mode == "semi":
                job = self._generated(from_job)
                if job["params"].get("target") != "concept":
                    raise PackError("컨셉 생성 작업이 아닙니다.")
                candidates = json.loads(self._draft(job, "concepts.json"))
                edited = not any(isinstance(c, dict) and c.get("concept") == concept for c in candidates)
            pack = token[3:]
            if self.path(pack).exists():
                raise PackError(f"토큰 중복: {token}", 409)
            meta = {"id": pack, "token": token, "name": concept["name"], "version": None,
                    "files": {"concept.json": self._entry(data, mode, from_job, edited, {}, by)}}
            self._save(meta, {"concept.json": data})
            # 세계를 골라 만든 컨셉은 그 세계 소속으로 시작한다. 자동·반자동 모두 생성 작업의 조건에서 읽는다.
            source = self.world.jobs.get(from_job) if from_job else None
            if source and (source.get("conditions") or {}).get("world"):
                self.set_home(source["conditions"]["world"], pack)
            return self._view(meta)

    def write(self, pack: str, path: str, data: bytes, *, sha256: str | None,
              base_sha256: str | None, mode: str = "manual", from_job: str | None = None,
              by: str = "agent") -> dict:
        self._source(path)
        if sha256 is None:
            raise PackError("X-Sha256이 필요합니다.")
        if digest(data) != sha256:
            raise PackError("X-Sha256이 본문과 다릅니다.", 422)
        if base_sha256 is None:
            raise PackError("X-Base-Sha256이 필요합니다 (새 파일은 빈 값).")
        if mode not in ("manual", "semi"):
            raise PackError("PUT 모드는 manual·semi만 가능합니다.")
        if mode == "manual" and from_job is not None:
            raise PackError("manual에는 from_job을 지정할 수 없습니다.")
        concept = None
        if path == "concept.json":
            try:
                concept = json.loads(data)
            except (ValueError, UnicodeError):
                raise PackError("컨셉 JSON 형식 오류") from None
            check_concept(concept)
        with self.lock:
            meta = self._load(pack)
            current = meta["files"].get(path, {}).get("sha256", "")
            if base_sha256 != current:
                raise PackError("원본이 바뀌었습니다. 최신 내용을 다시 읽으세요.", 409)
            job, edited = None, False
            if mode == "semi":
                job = self._generated(from_job, pack)
                draft = self._draft(job, path)
                inputs = (job.get("conditions") or {}).get("inputs", {})
                if path in inputs and current != inputs[path]:
                    raise PackError("생성 뒤 원본이 바뀌었습니다.", 409)
                edited = data != draft
            meta["files"][path] = self._entry(data, mode, from_job, edited,
                                                self._based_on(meta, path, job), by)
            if concept is not None:
                meta["name"] = concept["name"]
            self._save(meta, {path: data})
            return self._view(meta)

    def write_auto(self, pack: str, files: dict[str, bytes], job: dict,
                   expect: dict[str, str | None]) -> dict:
        """생성에 사용한 원본·레지스트리가 그대로일 때 초안을 함께 게시한다."""
        for path in files:
            self._source(path)
        with self.lock:
            meta = self._load(pack)
            base = self.path(pack)
            for path, expected in expect.items():
                self._source(path)
                source = base / path
                actual = digest(source.read_bytes()) if source.is_file() else None
                recorded = meta["files"].get(path, {}).get("sha256")
                if actual != expected or recorded != expected:
                    raise PackError(f"생성 뒤 원본이 바뀌었습니다: {path}", 409)
            conditions = job["conditions"]
            for name, expected in conditions.get("registry", {}).items():
                source = self._registry_path(name)
                actual = digest(source.read_bytes()) if source.is_file() else None
                if actual != expected:
                    raise PackError(f"생성 뒤 레지스트리가 바뀌었습니다: {name}", 409)
            inputs = conditions["inputs"]
            generated = {path: digest(data) for path, data in files.items()}
            for path, data in files.items():
                based_on = {p: generated[p] if p in generated else inputs[p]
                            for p in upstream(path) if p in generated or p in inputs}
                meta["files"][path] = self._entry(
                    data, "auto", job["id"], False, based_on, job["created_by"])
            if files:
                self._save(meta, files)
            return self._view(meta)

    def write_dataset_build(self, pack: str, pack_version: str, version: str,
                            files: dict[str, bytes]) -> None:
        """원본 버전을 확인한 뒤 파생 빌드를 쓴다. pack.json은 바꾸지 않는다."""
        if not isinstance(version, str) or not DATASET_VERSION.fullmatch(version):
            raise PackError("데이터셋 버전은 12자리 SHA-256이어야 합니다.")
        if set(files) - BUILD_FILES:
            raise PackError("빌드 파일은 train.jsonl·manifest.json·dpo.jsonl만 가능합니다.")
        with self.lock:
            if self._load(pack)["version"] != pack_version:
                raise PackError("데이터셋 빌드 전에 원본이 바뀌었습니다.", 409)
            base = self.path(pack) / "dataset-build" / version
            for name, data in files.items():
                atomic_write(base / name, data)

    def write_preference_build(self, pack: str, pack_version: str, dataset_version: str,
                               preference_version: str, files: dict[str, bytes]) -> None:
        """같은 SFT 데이터셋의 선호도 입력을 내용 버전별로 보존한다."""
        for version in (dataset_version, preference_version):
            if not isinstance(version, str) or not DATASET_VERSION.fullmatch(version):
                raise PackError("데이터셋·선호도 버전은 12자리 SHA-256이어야 합니다.")
        if set(files) - {"dpo.jsonl", "manifest.json"}:
            raise PackError("선호도 빌드 파일은 dpo.jsonl·manifest.json만 가능합니다.")
        with self.lock:
            if self._load(pack)["version"] != pack_version:
                raise PackError("선호도 빌드 전에 원본이 바뀌었습니다.", 409)
            base = self.path(pack) / "dataset-build" / dataset_version / "preferences" / preference_version
            for name, data in files.items():
                atomic_write(base / name, data)

    def record_run(self, pack: str, run: str, files: dict[str, bytes], adapter: Path) -> None:
        """meta.json을 마지막에 게시해 완성된 런만 조회되게 한다."""
        if not isinstance(run, str) or not RUN_ID.fullmatch(run):
            raise PackError("런은 작업 id 모양이어야 합니다: job_<14자리>_<6자리 hex>")
        if set(files) != RUN_FILES:
            raise PackError("런 파일은 results.json·scoring-groups.json·integrity.json·report.md·meta.json이 필요합니다.")
        with self.lock:
            self._load(pack)
            base = self.path(pack) / "runs" / run
            if (base / "meta.json").is_file():
                return
            for name, data in files.items():
                if name != "meta.json":
                    atomic_write(base / name, data)
            target = base / "adapter.tar"
            adapter = Path(adapter)
            if adapter.is_file():
                # 팩 루트가 다른 볼륨이어도 atomic 게시 후에만 원본을 지운다.
                atomic_write(target, adapter.read_bytes())
                adapter.unlink()
            elif not target.is_file():
                raise FileNotFoundError(adapter)
            # 회수 파일을 옮긴 직후 중단됐어도 같은 런으로 다시 게시할 수 있다.
            atomic_write(base / "meta.json", files["meta.json"])
            self.world.events.publish("pack", pack)

    def run_meta(self, pack: str, run: str) -> dict:
        """완성된 런의 메타만 읽는다. meta.json 게시 전의 런은 등록되지 않았다."""
        if not isinstance(run, str) or not RUN_ID.fullmatch(run):
            raise PackError("런은 작업 id 모양이어야 합니다: job_<14자리>_<6자리 hex>")
        with self.lock:
            self._load(pack)
            path = self.path(pack) / "runs" / run / "meta.json"
            if not path.is_file():
                raise PackError(f"런 없음: {run}", 404)
            return json.loads(path.read_bytes())

    def run_adapter(self, pack: str, run: str) -> Path:
        """등록된 런의 어댑터 경로를 준다. 파일 무결성은 굽기에서 대조한다."""
        with self.lock:
            self.run_meta(pack, run)
            return self.path(pack) / "runs" / run / "adapter.tar"

    def run_file(self, pack: str, run: str, name: str) -> bytes:
        """등록된 런의 정규 결과 파일(results.json·report.md·judge.json 등)을 읽는다."""
        if name not in (*RUN_FILES, "judge.json"):
            raise PackError(f"허용하지 않는 런 파일: {name}")
        with self.lock:
            self.run_meta(pack, run)
            path = self.path(pack) / "runs" / run / name
            if not path.is_file():
                raise PackError(f"런 파일 없음: {run}/{name}", 404)
            return path.read_bytes()

    def record_judge(self, pack: str, run: str, judge_data: dict, report_bytes: bytes) -> dict:
        """런에 LLM-as-a-Judge 결과와 갱신된 리포트를 원자적으로 기록한다."""
        with self.lock:
            meta = self.run_meta(pack, run)
            base = self.path(pack) / "runs" / run
            atomic_write(base / "judge.json", encode_record(judge_data))
            atomic_write(base / "report.md", report_bytes)
            meta = {**meta, "judge": {**(judge_data.get("summary") or {}), "model": judge_data.get("model")}}
            atomic_write(base / "meta.json", encode_record(meta))
            self.world.events.publish("pack", pack)
            return meta

    def record_export(self, pack: str, run: str, quant: str, export_meta: dict,
                      gguf_source: Path, modelfile_bytes: bytes, *, check=None) -> dict:
        """런의 exports/ 아래에 GGUF·Modelfile·메타를 원자적으로 게시한다."""
        with self.lock:
            meta = self.run_meta(pack, run)
            from .kiln.export import validate_quant
            validate_quant(quant)
            exp_dir = self.path(pack) / "runs" / run / "exports"
            gguf_name = f"model-{quant}.gguf"
            expected = {"model_id": meta["model"], "quant": quant,
                        "adapter_sha256": meta["adapter"]["sha256"], "gguf_file": gguf_name}
            if not isinstance(export_meta, dict) or any(export_meta.get(k) != v for k, v in expected.items()):
                raise PackError("내보내기 메타데이터 불일치")
            target = exp_dir / gguf_name
            gguf_source = Path(gguf_source)
            candidate = gguf_source if gguf_source.is_file() else target
            if (not candidate.is_file() or type(export_meta.get("gguf_bytes")) is not int
                    or candidate.stat().st_size != export_meta["gguf_bytes"]
                    or sha256_file(candidate) != export_meta.get("gguf_sha256")):
                raise PackError("내보내기 GGUF 크기·SHA-256 불일치")
            if check is not None:
                check()
            if gguf_source.is_file():
                exp_dir.mkdir(parents=True, exist_ok=True)
                staged = target.with_suffix(".gguf.tmp")
                try:
                    shutil.copyfile(gguf_source, staged)
                    if check is not None:
                        check()
                    staged.replace(target)
                finally:
                    staged.unlink(missing_ok=True)
                if gguf_source != target:
                    gguf_source.unlink()
            elif not target.is_file():
                raise FileNotFoundError(gguf_source)
            modelfile_name = f"Modelfile.{quant}"
            meta_name = f"export.{quant}.json"
            atomic_write(exp_dir / modelfile_name, modelfile_bytes)
            atomic_write(exp_dir / meta_name, encode_record(export_meta))
            exports = sorted({*(meta.get("exports") or []), gguf_name})
            meta = {**meta, "exports": exports}
            atomic_write(self.path(pack) / "runs" / run / "meta.json", encode_record(meta))
            self.world.events.publish("pack", pack)
            return meta

    def run_exports(self, pack: str, run: str) -> list[dict]:
        """런에 게시된 GGUF·Modelfile 목록과 크기·SHA-256을 돌려준다."""
        with self.lock:
            self.run_meta(pack, run)
            exp_dir = self.path(pack) / "runs" / run / "exports"
            if not exp_dir.is_dir():
                return []
            out = []
            for path in sorted(exp_dir.iterdir()):
                if path.is_file() and EXPORT_FILE.fullmatch(path.name):
                    out.append({"name": path.name, "bytes": path.stat().st_size})
            return out

    def run_export_file(self, pack: str, run: str, name: str) -> Path:
        if not isinstance(name, str) or not EXPORT_FILE.fullmatch(name):
            raise PackError(f"내보내기 파일명 오류: {name!r}")
        with self.lock:
            self.run_meta(pack, run)
            path = self.path(pack) / "runs" / run / "exports" / name
            if not path.is_file():
                raise PackError(f"내보내기 파일 없음: {run}/{name}", 404)
            return path

    def benchmark(self, pack: str) -> dict:
        """팩의 모든 완료 런을 교차 비교하는 벤치마크 요약."""
        from .kiln import benchmark as kiln_benchmark
        with self.lock:
            self._load(pack)
            return kiln_benchmark.summarize_pack(self.path(pack), self._runs(pack))

    def _runs(self, pack: str) -> list[dict]:
        metas = [json.loads(path.read_bytes())
                 for path in (self.path(pack) / "runs").glob("*/meta.json")
                 if RUN_ID.fullmatch(path.parent.name)]
        return sorted(metas, key=lambda meta: datetime.fromisoformat(meta["at"]))

    def previous_runs(self, pack: str) -> list[dict]:
        with self.lock:
            self._load(pack)
            return [{"run": meta["run"], "dataset_version": meta["dataset_version"],
                     "results": json.loads((self.path(pack) / "runs" / meta["run"] / "results.json").read_bytes())}
                    for meta in self._runs(pack)]

    def read(self, pack: str, path: str) -> tuple[bytes, str]:
        self._source(path)
        with self.lock:
            meta = self._load(pack)
            if path not in meta["files"]:
                raise PackError(f"원본 없음: {path}", 404)
            data = (self.path(pack) / path).read_bytes()
            return data, digest(data)

    def _registry_path(self, name: str):
        if name not in (*REGISTRY, WORLDS):
            raise PackError("레지스트리는 _tags.json·_boundary.json·_worlds.json만 가능합니다.")
        return self.root / name

    def registry_read(self, name: str) -> tuple[bytes, str]:
        with self.lock:
            path = self._registry_path(name)
            if not path.is_file():
                raise PackError(f"레지스트리 없음: {name}", 404)
            data = path.read_bytes()
            return data, digest(data)

    def registry_write(self, name: str, data: bytes, *, sha256: str | None,
                       base_sha256: str | None) -> dict:
        path = self._registry_path(name)
        if sha256 is None or base_sha256 is None:
            raise PackError("X-Sha256·X-Base-Sha256이 필요합니다.")
        if digest(data) != sha256:
            raise PackError("X-Sha256이 본문과 다릅니다.", 422)
        try:
            obj = json.loads(data)
        except (ValueError, UnicodeError):
            raise PackError("레지스트리 JSON 형식 오류") from None
        valid = isinstance(obj, dict)
        if name == "_tags.json":
            axes = obj.get("axes") if valid else None
            valid = isinstance(axes, dict) and all(
                isinstance(v, list) and all(isinstance(s, str) for s in v) for v in axes.values())
        elif name == WORLDS:
            with self.lock:
                valid = self._worlds_ok(obj)
        else:
            skeletons = obj.get("skeletons") if valid else None
            valid = isinstance(skeletons, list) and all(
                isinstance(s, dict) and isinstance(s.get("id"), str) for s in skeletons)
        if not valid:
            raise PackError("레지스트리 모양 오류: axes: {축: [문자열]}, skeletons: [{id: 문자열}] 또는 "
                            "worlds: [{id, name, genre, lore, cast: {있는 팩: home|cameo}}] "
                            "(id·이름은 겹치지 않고, 팩의 home은 한 세계뿐)")
        with self.lock:
            old = path.read_bytes() if path.is_file() else None
            if base_sha256 != (digest(old) if old is not None else ""):
                raise PackError("레지스트리가 바뀌었습니다. 최신 내용을 다시 읽으세요.", 409)
            if old != data:
                atomic_write(path, data)
                self.world.events.publish("registry", name=name)
            return {"name": name, "sha256": digest(data), "bytes": len(data)}

    def _worlds_ok(self, obj) -> bool:
        from .kinds.factory import PACK_ID
        worlds = obj.get("worlds") if isinstance(obj, dict) else None
        if not isinstance(worlds, list) or any(
            not isinstance(w, dict) or set(w) != {"id", "name", "genre", "lore", "cast"}
            or any(not isinstance(w[k], str) for k in ("id", "name", "genre", "lore"))
            or not WORLD_ID.fullmatch(w["id"]) or not w["name"].strip() or not isinstance(w["cast"], dict)
            or any(not isinstance(p, str) or not PACK_ID.fullmatch(p) or role not in CAST_ROLES
                   or not (self.root / p / "pack.json").is_file() for p, role in w["cast"].items())
            for w in worlds
        ):
            return False
        homes = [p for w in worlds for p, role in w["cast"].items() if role == "home"]
        return (len({w["id"] for w in worlds}) == len({w["name"] for w in worlds}) == len(worlds)
                and len(set(homes)) == len(homes))

    def worlds(self) -> list[dict]:
        with self.lock:
            path = self.root / WORLDS
            return json.loads(path.read_bytes())["worlds"] if path.is_file() else []

    def find_world(self, wid) -> dict:
        found = next((w for w in self.worlds() if w["id"] == wid), None)
        if found is None:
            raise PackError(f"세계 없음: {wid}")  # 작업 params의 잘못된 값이다.
        return found

    def _write_worlds(self, worlds: list[dict]) -> None:
        if not self._worlds_ok({"worlds": worlds}):
            raise PackError("세계 모양 오류: 이름·장르·세계관은 문자열이고 이름은 비지 않으며 겹치지 않아야 합니다.")
        atomic_write(self.root / WORLDS, encode_record({"worlds": worlds}))
        self.world.events.publish("registry", name=WORLDS)

    def put_world(self, fields, wid: str | None) -> str:
        """자동 생성 결과를 새 세계로 넣거나, 있는 세계의 장르·세계관을 바꾼다. 이름과 출연진은 두고 바꾼다."""
        if not isinstance(fields, dict) or any(
                not isinstance(fields.get(k), str) for k in ("name", "genre", "lore")) or not fields["lore"].strip():
            raise PackError("응답 world는 {name, genre, lore} 문자열 객체이고 lore는 비지 않아야 합니다.")
        with self.lock:
            worlds = self.worlds()
            if wid is None:
                wid = "w_" + secrets.token_hex(3)
                worlds.append({"id": wid, "name": fields["name"].strip(), "genre": fields["genre"],
                               "lore": fields["lore"], "cast": {}})
            else:
                target = next((w for w in worlds if w["id"] == wid), None)
                if target is None:
                    raise PackError(f"세계 없음: {wid}", 404)
                target.update(genre=fields["genre"], lore=fields["lore"])
            self._write_worlds(worlds)
            return wid

    def set_home(self, wid: str, pack: str) -> None:
        """새 팩을 만든 세계에 소속시킨다. 그사이 지워진 세계면 팩만 남긴다."""
        with self.lock:
            worlds = self.worlds()
            target = next((w for w in worlds if w["id"] == wid), None)
            if target is None:
                return
            for w in worlds:
                if w["cast"].get(pack) == "home":
                    del w["cast"][pack]
            target["cast"][pack] = "home"
            self._write_worlds(worlds)

    def _last_audit(self, pack: str) -> tuple[dict | None, dict | None]:
        jobs = [j for j in self.world.jobs.all() if j["kind"] == "factory.audit"
                and j["params"].get("pack") == pack and j["state"] == "succeeded"]
        if not jobs:
            return None, None
        job = jobs[-1]
        result = job["result"]
        summary = {"job": job["id"], **{k: result[k] for k in ("pack_version", "ok", "errors", "warnings")}}
        path = self.world.config.outputs_dir / job["id"] / "manifest.json"
        manifest = json.loads(path.read_bytes()) if path.is_file() else None
        return summary, manifest

    def _view(self, meta: dict) -> dict:
        files = meta["files"]
        stale = set()

        def is_stale(path):
            rec = files[path]
            current = {p: files[p]["sha256"] for p in upstream(path) if p in files}
            changed = rec["based_on"] != current or any(is_stale(p) for p in current)
            if changed:
                stale.add(path)
            return changed

        for path in files:
            is_stale(path)

        def stage(paths):
            present = [p for p in paths if p in files]
            if not present:
                return "미시작"
            if any(p in stale for p in present):
                return "재실행 필요"
            return "확정" if len(present) == len(paths) else "진행 중"

        last_audit, manifest = self._last_audit(meta["id"])
        stages = {"S1": stage(("concept.json",)), "S2": stage(CANON),
                  "S3": stage(("refs/refs.json",)),
                  "S4": stage([p for p in files if SELECTION.fullmatch(p)]), "S5": stage(DATASET)}
        audit_current = bool(last_audit and last_audit["ok"]
                             and last_audit["pack_version"] == meta["version"] and manifest is not None)
        if audit_current:
            inputs = {i["name"]: i["sha256"] for i in manifest["inputs"]}
            for name in REGISTRY:
                path = self.root / name
                sha = digest(path.read_bytes()) if path.is_file() else None
                if inputs.get(name + " (팩 루트)") != sha:
                    audit_current = False
        if stages["S5"] == "확정" and not audit_current:
            stages["S5"] = "진행 중"
        return {**meta, "stages": stages, "stale": sorted(stale), "last_audit": last_audit}

    def get(self, pack: str) -> dict:
        with self.lock:
            view = self._view(self._load(pack))
            runs = [{**{key: meta[key] for key in RUN_SUMMARY},
                     **{key: meta[key] for key in RUN_OPTIONAL if key in meta}}
                    for meta in self._runs(pack)]
            return {**view, "runs": runs, "last_run": runs[-1] if runs else None}

    def ids(self) -> list[str]:
        with self.lock:
            return [path.parent.name for path in sorted(self.root.glob("*/pack.json"))]

    def all(self) -> list[dict]:
        with self.lock:
            keys = ("id", "name", "token", "version", "stages", "stale")
            return [{**{k: view[k] for k in keys}, "identity_styles": identity_styles(view)}
                    for pack in self.ids()
                    for view in (self._view(self._load(pack)),)]
