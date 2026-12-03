"""kiln.bake (SFT/DPO/ORPO) · kiln.judge (LLM-as-a-Judge) · kiln.export (GGUF/Ollama)."""
from __future__ import annotations

import hashlib
import json

from ..core import Cancelled, JobError
from ..kiln import artifacts, build, dpo, export, forgetting, judge, package, profile, remote, report, verify
from ..kiln.scoring import groups_sha256, probes_sha256
from ..store import encode_record, now
from .factory import emit, write_manifest
from .gen import handoff
from . import prompt as prompt_kind
from .session import GONE_AFTER

INPUTS = ("canon.md", "dataset/items.jsonl", "dataset/eval.jsonl", "dataset/scoring-groups.json")


def _package(packs, pack):
    source, errors = package.load(packs.path(pack))
    if errors:
        raise JobError("학습 계약 오류: " + "; ".join(errors))
    return source


def _hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest(), path.stat().st_size


def _open_kiln_jobs(world):
    for job in world.jobs.all():
        if job["kind"] in ("kiln.bake", "kiln.export") and job["state"] in ("queued", "running"):
            return job
    return None


def validate(world, params, role):
    try:
        transport = artifacts.resolve(world.config.home, params.get("transport", "sidecar"))["transport"]
    except ValueError as exc:
        raise JobError(str(exc)) from None
    packs = world.packs
    with packs.lock:
        current = packs.get(params.get("pack"))
        if current["stages"]["S5"] != "확정":
            raise JobError("학습에는 지금 팩 버전·레지스트리에서 감사 ok(S5 확정)가 필요합니다.")
        method = params.get("method", "sft")
        try:
            model, gpu, train = profile.resolve(
                params.get("model"), params.get("gpu"), resume="resume" in params, method=method)
        except ValueError as exc:
            raise JobError(str(exc)) from None
        open_job = _open_kiln_jobs(world)
        if open_job is not None:
            raise JobError(f"열린 학습 작업이 이미 있습니다: {open_job['id']}")
        include_forgetting = params.get("forgetting", True)
        if type(include_forgetting) is not bool:
            raise JobError("forgetting은 불리언이어야 합니다.")

        source = _package(packs, current["id"])
        resume, round_number, prev_results = None, 1, None
        if "resume" in params:
            if method == "sft":
                last = current["last_run"]
                if (last is None or params["resume"] != last["run"]
                        or last["pack_version"] != current["version"] or last["model"] != model
                        or last["verified"] is not True or last["pass"] is not False):
                    raise JobError("이어 학습에는 지금 팩 버전·같은 모델의 마지막 불합격 런이 필요합니다.")
                meta = packs.run_meta(current["id"], params["resume"])
            else:
                meta = packs.run_meta(current["id"], params["resume"])
                if (meta["pack_version"] != current["version"] or meta["model"] != model
                        or meta["verified"] is not True):
                    raise JobError("선호도 정렬 이어 학습에는 지금 팩 버전·같은 모델의 무결성 통과 런이 필요합니다.")
                prev_results = json.loads(packs.run_file(current["id"], params["resume"], "results.json"))
            resume = {"run": meta["run"], "adapter": {k: meta["adapter"][k] for k in ("sha256", "bytes")}}
            round_number = meta["round"] + 1

        dataset = build.build(source)
        extra = {}
        if method in ("dpo", "orpo"):
            pref, pref_errors = dpo.build_preferences(
                packs.path(current["id"]), previous_results=prev_results, groups=source["groups"])
            if pref_errors:
                raise JobError("선호도 데이터 오류: " + "; ".join(pref_errors))
            extra["preference_version"] = pref["version"]
            extra["preference_counts"] = pref["counts"]
        probes = forgetting.default_probes() if include_forgetting else []
        conditions = {
            "transport": transport,
            "pack_version": current["version"],
            "dataset_version": dataset["version"],
            "method": method,
            "model": model,
            "gpu": gpu,
            "train": train,
            "round": round_number,
            "resume": resume,
            "forgetting": include_forgetting,
            **({"forgetting_sha256": probes_sha256(probes)} if probes else {}),
            **extra,
            "inputs": {name: current["files"][name]["sha256"] for name in INPUTS},
        }
        return {"conditions": conditions}


def _check(ctx):
    ctx.check_cancel()
    if ctx.world.events.closed:
        raise JobError("서버 종료로 학습을 중단했습니다")


def _sleep(ctx, seconds):
    _check(ctx)
    ctx.sleep(seconds)
    _check(ctx)


def _balance(ctx):
    try:
        snap = ctx.world.billing.usage()
        return snap.get("balance") if snap.get("ok") else None
    except Exception as exc:
        ctx.log(f"계정 잔액 읽기 실패: {exc}")
        return None


def _wait_result(ctx, sidecar):
    misses = 0
    while True:
        _check(ctx)
        try:
            state = remote.state(sidecar, ctx.id)
        except Exception as exc:
            misses += 1
            if misses >= GONE_AFTER:
                raise JobError(f"사이드카 상태를 {GONE_AFTER}회 연속 읽지 못했습니다: {exc}") from exc
        else:
            misses = 0
            if not state["running"]:
                result = state.get("result") or {}
                if "done" in result or "error" in result:
                    return result
                raise JobError(f"학습 프로세스 종료 뒤 결과 없음 (종료 코드 {state.get('exit_code')})")
        _sleep(ctx, ctx.world.kiln_poll)


def _finish(ctx, root):
    """회수된 자료만 소비한다. 새 프로세스에서도 원본을 다시 읽지 않는다."""
    ctx.check_cancel()
    rt, conditions = ctx.runtime, ctx.job["conditions"]
    source = rt["package"]
    payload_bytes = (root / "collected" / "results.json").read_bytes()
    payload = json.loads(payload_bytes)
    fg_probes = source.get("forgetting")
    integrity = verify.verify(payload, eval_items=source["eval"], groups=source["groups"],
                              dataset_version=conditions["dataset_version"], model=conditions["model"],
                              previous=[r for r in ctx.world.packs.previous_runs(ctx.params["pack"])
                                        if r["run"] != ctx.id],
                              forgetting_probes=fg_probes)
    header = payload.get("kiln_run", {}) if isinstance(payload, dict) else {}
    header = header if isinstance(header, dict) else {}
    for key in ("method", "preference_version"):
        if key in conditions and header.get(key) != conditions[key]:
            integrity["problems"].append(f"kiln_run.{key} 불일치")
    verdict = report.verdict(integrity["items"], integrity, source["groups"])
    if "meta" in ctx.runtime:
        meta = ctx.runtime["meta"]
    else:
        cu_start, cu_end = rt.get("cu_start"), rt.get("cu_end")
        meta = {"run": ctx.id, "job": ctx.id, "at": now(), "pack": ctx.params["pack"],
                **{k: conditions[k] for k in ("pack_version", "dataset_version", "model", "gpu", "train")},
                "method": conditions.get("method", "sft"),
                "round": conditions["round"],
                "resumed_from": conditions["resume"]["run"] if conditions["resume"] else None,
                "gpu_name": header.get("gpu"), "kiln_run": header,
                **({"canon": source["canon"]} if "canon" in source else {}),
                "verified": not integrity["problems"], "pass": verdict["pass"], "by_type": verdict["by_type"],
                **({"forgetting": verdict["forgetting"]} if "forgetting" in verdict else {}),
                "scoring_groups_sha256": groups_sha256(source["groups"]),
                "adapter": {"name": "adapter.tar", **rt["done"]["files"]["adapter.tar"]},
                "cu_start": cu_start, "cu_end": cu_end,
                "cu_used": cu_start - cu_end if cu_start is not None and cu_end is not None else None,
                "created_by": ctx.job["created_by"]}
        # record_run이 어댑터를 옮긴 직후 중단되어도 같은 메타로 멱등 등록한다.
        ctx.checkpoint(meta=meta)
    files = {"results.json": payload_bytes, "scoring-groups.json": encode_record(source["groups"]),
             "integrity.json": encode_record(integrity), "meta.json": encode_record(meta),
             "report.md": report.render(meta, integrity, integrity["items"], source["groups"]).encode("utf-8")}
    for name in ("results.json", "integrity.json", "report.md"):
        emit(ctx, name, files[name])
    emit(ctx, "run.json", files["meta.json"])
    write_manifest(ctx)
    ctx.world.packs.record_run(ctx.params["pack"], ctx.id, files, root / "collected" / "adapter.tar")
    return {**{k: meta[k] for k in ("pack", "run", "pack_version", "dataset_version", "model", "gpu", "gpu_name",
                                    "verified", "pass", "by_type", "cu_used")},
            "method": meta.get("method", "sft"),
            **({"forgetting": meta["forgetting"]} if "forgetting" in meta else {}),
            "train_seconds": header.get("train_seconds")}


def run(ctx):
    world, cfg = ctx.world, ctx.world.config
    root = cfg.outputs_dir / ctx.id
    root.mkdir(parents=True, exist_ok=True)
    conditions = ctx.job["conditions"]
    method = conditions.get("method", "sft")
    sidecar = None
    completed = owns_process = False
    try:
        phase = ctx.runtime.get("phase")
        if phase == "collected":
            return _finish(ctx, root)
        if ctx.session is not None:
            sidecar = world.sidecar(ctx.session)
        if phase in ("train", "collect"):
            owns_process = True
            if sidecar is None:
                ctx.log("학습 프로세스 종료 요청 실패: 기록된 세션의 사이드카가 없습니다")
            # 이전 실행의 프로세스를 먼저 끝낸다. 세션이 닫혀도 이 경계까지 도달한다.
            raise JobError(f"중단된 학습({phase})은 이어받지 않습니다. 같은 조건으로 다시 접수하세요.")
        if sidecar is None:
            raise JobError("학습에는 사이드카가 있는 세션이 필요합니다")
        artifact_config = artifacts.resolve(cfg.home, conditions.get("transport", "sidecar"))
        if artifact_config["transport"] == "drive" and sidecar.status().get("drive_mounted") is not True:
            raise JobError("Google Drive가 Colab 런타임에 마운트되어 있지 않습니다. 노트북에서 drive.mount('/content/drive')를 먼저 실행한 뒤 다시 시도하세요.")
        _check(ctx)
        ctx.checkpoint(phase="build")
        packs, pack = world.packs, ctx.params["pack"]
        pref = None
        with packs.lock:
            current = packs.get(pack)
            if current["version"] != conditions["pack_version"]:
                raise JobError("학습 접수 뒤 팩 원본이 바뀌었습니다. 다시 감사하고 접수하세요.")
            source = _package(packs, pack)
            dataset = build.build(source)
            if dataset["version"] != conditions["dataset_version"]:
                raise JobError("학습 접수 뒤 데이터셋이 바뀌었습니다.")
            for name in INPUTS:
                data, actual = packs.read(pack, name)
                if actual != conditions["inputs"][name]:
                    raise JobError(f"학습 접수 뒤 입력이 바뀌었습니다: {name}")
                ctx.add_input({"key": name, "name": name, "sha256": actual, "bytes": len(data)})
            build_files = {"train.jsonl": dataset["train"], "manifest.json": encode_record(conditions)}
            if method in ("dpo", "orpo"):
                prev_results = (json.loads(packs.run_file(pack, conditions["resume"]["run"], "results.json"))
                                if conditions["resume"] else None)
                pref, pref_errors = dpo.build_preferences(
                    packs.path(pack), previous_results=prev_results, groups=source["groups"])
                if pref_errors:
                    raise JobError("선호도 데이터 오류: " + "; ".join(pref_errors))
                if pref["version"] != conditions.get("preference_version"):
                    raise JobError("학습 접수 뒤 선호도 데이터셋이 바뀌었습니다.")
            packs.write_dataset_build(pack, conditions["pack_version"], dataset["version"], build_files)
            if method in ("dpo", "orpo") and pref is not None:
                packs.write_preference_build(pack, conditions["pack_version"], dataset["version"], pref["version"],
                                             {"dpo.jsonl": pref["jsonl"], "manifest.json": encode_record(conditions)})
        adapter = None
        if conditions["resume"]:
            adapter = packs.run_adapter(pack, conditions["resume"]["run"])
            try:
                got_sha, size = _hash_file(adapter)
            except OSError as exc:
                raise JobError(f"이어 학습 어댑터 읽기 실패: {exc}") from exc
            expected = conditions["resume"]["adapter"]
            if size != expected["bytes"] or got_sha != expected["sha256"]:
                raise JobError("이어 학습 어댑터 크기·SHA-256 불일치")
        _check(ctx)
        owns_process = True
        handoff(ctx, "kiln")
        _check(ctx)
        probes = forgetting.default_probes() if conditions.get("forgetting") else None
        ctx.checkpoint(package={k: source[k] for k in ("canon", "eval", "groups")}
                       | ({"forgetting": probes} if probes is not None else {}),
                       cu_start=_balance(ctx))
        folder = remote.work_dir(ctx.id)
        job = {**{k: conditions[k] for k in ("dataset_version", "model", "gpu", "train")},
               "method": method,
               "canon": source["canon"], "train_rows": dataset["rows"], "eval": source["eval"],
               "groups": source["groups"], "scoring_groups_sha256": groups_sha256(source["groups"]),
               "out": folder}
        if probes is not None:
            job["forgetting"] = probes
            job["forgetting_sha256"] = probes_sha256(probes)
        if pref is not None:
            job["preference_rows"] = pref["rows"]
            job["preference_version"] = pref["version"]
        if conditions["resume"]:
            job["resume"] = {"path": f"{folder}/resume.tar", **conditions["resume"]["adapter"]}
            cached = remote.cached_adapter(sidecar, conditions["resume"]["run"], conditions["resume"]["adapter"],
                                           lambda: _check(ctx))
            if cached:
                adapter = None
                job["resume"]["path"] = cached
                ctx.log("원격 어댑터 캐시 적중: SHA-256·크기 일치, 업로드 0 bytes")
        ctx.checkpoint(phase="train")
        if artifact_config["transport"] != "sidecar":
            job["job_id"] = ctx.id
            job["artifact_upload"] = artifacts.upload_spec(artifact_config, ctx.id, "adapter.tar")
        remote.start(sidecar, ctx.id, encode_record(job), lambda: _check(ctx), adapter,
                     hf_token=artifact_config.get("hf_token"))
        state = _wait_result(ctx, sidecar)
        if "error" in state:
            error = state["error"]
            raise JobError(f"학습 {error.get('phase', '알 수 없는 단계')} 실패: {error.get('error', error)}")
        remote.validate_done(ctx.id, state["done"], remote.FILES, artifact_config)
        ctx.checkpoint(phase="collect", done={"files": state["done"]["files"]})
        for attempt in range(GONE_AFTER):
            _check(ctx)
            try:
                remote.collect(sidecar, ctx.id, state["done"], root / "collected", lambda: _check(ctx),
                               artifact_config=artifact_config)
                break
            except (Cancelled, JobError):
                raise
            except Exception as exc:
                if attempt == GONE_AFTER - 1:
                    raise JobError(f"학습 결과 회수 실패: {exc}") from exc
                ctx.log(f"학습 결과 회수 다시 시도: {exc}")
                _sleep(ctx, world.kiln_poll)
        ctx.checkpoint(phase="collected", cu_end=_balance(ctx))
        result = _finish(ctx, root)
        completed = True
        return result
    except (JobError, Cancelled):
        raise
    except RuntimeError as exc:
        # 원격 파일/업로드 오류 원문을 작업 실패 사유에 보존한다.
        raise JobError(str(exc)) from exc
    finally:
        if owns_process and not completed and sidecar is not None:
            try:
                sidecar.kiln_stop(ctx.id)
            except Exception as exc:
                ctx.log(f"학습 프로세스 종료 요청 실패: {exc}")
            if conditions.get("transport") == "hf" and not remote.clear_hf_token(sidecar, ctx.id):
                ctx.log("원격 HF 토큰 정리 실패: 세션 연결을 확인하세요")
        if sidecar is not None:
            sidecar.close()


# ---------- 2단 LLM-as-a-Judge 평가 (kiln.judge) ----------

def validate_judge(world, params: dict, role: str) -> dict:
    pack = params.get("pack")
    run_id = params.get("run")
    model_name = params.get("model")
    if not isinstance(pack, str) or not isinstance(run_id, str):
        raise JobError("pack과 run을 지정하세요.")
    m = next((x for x in prompt_kind.models(world) if x["name"] == model_name), None)
    if not m:
        raise JobError(f"심판 모델 없음: {model_name!r} (가능: {[x['name'] for x in prompt_kind.models(world)]})")
    why = prompt_kind.unavailable(world, m)
    if why:
        raise JobError(why)
    with world.packs.lock:
        meta = world.packs.run_meta(pack, run_id)
        if meta.get("verified") is not True:
            raise JobError("무결성을 통과한 런만 심판 평가할 수 있습니다.")
        canon = meta.get("canon")
        if canon is None:
            if world.packs.get(pack)["version"] != meta["pack_version"]:
                raise JobError("이전 팩 버전 런의 정본이 저장되어 있지 않습니다.")
            canon = world.packs.read(pack, "canon.md")[0].decode("utf-8")
    return {"conditions": {"pack": pack, "run": run_id, "model": m["name"], "canon": canon},
            "plan": {"model": m}}


def uses_session_judge(job: dict) -> bool:
    return bool(job["plan"]["model"].get("session"))


def run_judge(ctx) -> dict:
    try:
        return _run_judge(ctx)
    except BaseException:
        if uses_session_judge(ctx.job):
            prompt_kind.stop_fetch(ctx)
        raise


def _run_judge(ctx) -> dict:
    world = ctx.world
    pack = ctx.params["pack"]
    run_id = ctx.params["run"]
    m = ctx.job["plan"]["model"]
    with world.packs.lock:
        canon = ctx.job["conditions"]["canon"]
        meta = world.packs.run_meta(pack, run_id)
        results = json.loads(world.packs.run_file(pack, run_id, "results.json"))
        groups = json.loads(world.packs.run_file(pack, run_id, "scoring-groups.json"))
        integrity = json.loads(world.packs.run_file(pack, run_id, "integrity.json"))

    eval_items = results.get("items") or []
    if not eval_items:
        raise JobError("심판할 평가 문항이 없습니다.")

    judged = []
    for idx, item in enumerate(eval_items, 1):
        _check(ctx)
        swapped = judge.is_swapped(run_id, item["id"])
        user_prompt = judge.build_prompt(canon, item, swapped=swapped)
        parsed = None
        last_err = None
        for attempt in range(2):
            raw = prompt_kind.call_model(ctx, m, judge.JUDGE_SYSTEM, user_prompt)
            _check(ctx)
            try:
                parsed = judge.parse_response(raw, swapped=swapped)
                break
            except ValueError as exc:
                last_err = exc
                ctx.log(f"심판 응답 파싱 재시도 ({item['id']}, {attempt + 1}/2): {exc}")
        if parsed is None:
            raise JobError(f"심판 응답 파싱 실패 ({item['id']}): {last_err}")
        judged.append({
            "id": item["id"],
            "type": item["type"],
            "question": item["question"],
            **parsed,
        })
        ctx.log(f"심판 {idx}/{len(eval_items)} ({item['id']}): winner={parsed['winner']}")

    summary_obj = judge.summarize(m["name"], judged)
    report_bytes = report.render(meta, integrity, integrity["items"], groups, judge=summary_obj).encode("utf-8")
    _check(ctx)
    world.packs.record_judge(pack, run_id, summary_obj, report_bytes)
    emit(ctx, "judge.json", encode_record(summary_obj))
    emit(ctx, "report.md", report_bytes)
    write_manifest(ctx)
    return {"pack": pack, "run": run_id, "model": m["name"], "summary": summary_obj["summary"]}


# ---------- GGUF 병합·양자화 및 Ollama Modelfile 내보내기 (kiln.export) ----------

def validate_export(world, params: dict, role: str) -> dict:
    try:
        transport = artifacts.resolve(world.config.home, params.get("transport", "sidecar"))["transport"]
    except ValueError as exc:
        raise JobError(str(exc)) from None
    pack = params.get("pack")
    run_id = params.get("run")
    if not isinstance(pack, str) or not isinstance(run_id, str):
        raise JobError("pack과 run을 지정하세요.")
    try:
        quant = export.validate_quant(params.get("quant"))
    except ValueError as exc:
        raise JobError(str(exc)) from None
    open_job = _open_kiln_jobs(world)
    if open_job is not None:
        raise JobError(f"열린 학습·내보내기 작업이 이미 있습니다: {open_job['id']}")
    with world.packs.lock:
        meta = world.packs.run_meta(pack, run_id)
        if meta.get("verified") is not True:
            raise JobError("무결성을 통과한 런만 내보낼 수 있습니다.")
        gpu = params.get("gpu") or meta.get("gpu") or profile.load()["default_gpu"]
        from ..colabcli import GPUS
        if not isinstance(gpu, str) or gpu not in GPUS:
            raise JobError(f"허용하지 않는 GPU: {gpu!r}")
        adapter_info = {k: meta["adapter"][k] for k in ("sha256", "bytes")}
    return {"conditions": {"pack": pack, "run": run_id, "model": meta["model"], "gpu": gpu, "transport": transport,
                           "quant": quant, "adapter": adapter_info}}


def _finish_export(ctx, root) -> dict:
    _check(ctx)
    conditions = ctx.job["conditions"]
    pack, run_id, quant = conditions["pack"], conditions["run"], conditions["quant"]
    gguf_name = f"model-{quant}.gguf"
    export_meta = json.loads((root / "collected" / "export.json").read_bytes())
    modelfile = export.render_modelfile(gguf_name, model_id=conditions.get("model")).encode("utf-8")
    ctx.world.packs.record_export(pack, run_id, quant, export_meta,
                                 root / "collected" / gguf_name, modelfile, check=lambda: _check(ctx))
    emit(ctx, "export.json", encode_record(export_meta))
    emit(ctx, f"Modelfile.{quant}", modelfile)
    write_manifest(ctx)
    return {"pack": pack, "run": run_id, "quant": quant, "gguf_file": gguf_name,
            "gguf_bytes": export_meta["gguf_bytes"], "gguf_sha256": export_meta["gguf_sha256"],
            "export_seconds": export_meta.get("export_seconds")}


def run_export(ctx) -> dict:
    world, cfg = ctx.world, ctx.world.config
    root = cfg.outputs_dir / ctx.id
    root.mkdir(parents=True, exist_ok=True)
    conditions = ctx.job["conditions"]
    pack, run_id, quant = conditions["pack"], conditions["run"], conditions["quant"]
    gguf_name = f"model-{quant}.gguf"
    sidecar = None
    s3_multipart = None
    completed = owns_process = False
    try:
        phase = ctx.runtime.get("phase")
        if phase == "collected":
            return _finish_export(ctx, root)
        if ctx.session is not None:
            sidecar = world.sidecar(ctx.session)
        if phase in ("export", "collect"):
            owns_process = True
            raise JobError(f"중단된 내보내기({phase})는 이어받지 않습니다. 다시 접수하세요.")
        if sidecar is None:
            raise JobError("내보내기에는 사이드카가 있는 세션이 필요합니다")
        artifact_config = artifacts.resolve(cfg.home, conditions.get("transport", "sidecar"))
        if artifact_config["transport"] == "drive" and sidecar.status().get("drive_mounted") is not True:
            raise JobError("Google Drive가 Colab 런타임에 마운트되어 있지 않습니다. 노트북에서 drive.mount('/content/drive')를 먼저 실행한 뒤 다시 시도하세요.")
        adapter = world.packs.run_adapter(pack, run_id)
        try:
            got_sha, size = _hash_file(adapter)
        except OSError as exc:
            raise JobError(f"어댑터 읽기 실패: {exc}") from exc
        expected = conditions["adapter"]
        if size != expected["bytes"] or got_sha != expected["sha256"]:
            raise JobError("내보내기 어댑터 크기·SHA-256 불일치")
        _check(ctx)
        owns_process = True
        handoff(ctx, "kiln")
        _check(ctx)
        folder = remote.work_dir(ctx.id)
        job = {
            "model": conditions["model"],
            "gpu": conditions["gpu"],
            "quant": quant,
            "adapter": {"path": f"{folder}/adapter.tar", **expected},
            "out": folder,
        }
        cached = remote.cached_adapter(sidecar, run_id, expected, lambda: _check(ctx))
        if cached:
            adapter = None
            job["adapter"]["path"] = cached
            ctx.log("원격 어댑터 캐시 적중: SHA-256·크기 일치, 업로드 0 bytes")
        ctx.checkpoint(phase="export")
        if artifact_config["transport"] != "sidecar":
            job["job_id"] = ctx.id
            upload = artifacts.upload_spec(artifact_config, ctx.id, gguf_name, multipart=True)
            job["artifact_upload"] = upload
            if upload["transport"] == "s3" and "multipart" in upload:
                s3_multipart = (upload["object_key"], upload["multipart"]["upload_id"])
        remote.start_export(sidecar, ctx.id, encode_record(job), lambda: _check(ctx), adapter,
                            hf_token=artifact_config.get("hf_token"))
        state = _wait_result(ctx, sidecar)
        if "error" in state:
            error = state["error"]
            raise JobError(f"내보내기 {error.get('phase', '알 수 없는 단계')} 실패: {error.get('error', error)}")
        expected_files = {"export.json", gguf_name}
        remote.validate_done(ctx.id, state["done"], expected_files, artifact_config)
        ctx.checkpoint(phase="collect", done={"files": state["done"]["files"]})
        for attempt in range(GONE_AFTER):
            _check(ctx)
            try:
                remote.collect_files(sidecar, ctx.id, state["done"], root / "collected",
                                     lambda: _check(ctx), expected_files, artifact_config=artifact_config)
                break
            except (Cancelled, JobError):
                raise
            except Exception as exc:
                if attempt == GONE_AFTER - 1:
                    raise JobError(f"내보내기 결과 회수 실패: {exc}") from exc
                ctx.log(f"내보내기 결과 회수 다시 시도: {exc}")
                _sleep(ctx, world.kiln_poll)
        ctx.checkpoint(phase="collected")
        result = _finish_export(ctx, root)
        completed = True
        return result
    except (JobError, Cancelled):
        raise
    except RuntimeError as exc:
        raise JobError(str(exc)) from exc
    finally:
        if owns_process and not completed and sidecar is not None:
            try:
                sidecar.kiln_stop(ctx.id)
            except Exception as exc:
                ctx.log(f"내보내기 프로세스 종료 요청 실패: {exc}")
            if conditions.get("transport") == "hf" and not remote.clear_hf_token(sidecar, ctx.id):
                ctx.log("원격 HF 토큰 정리 실패: 세션 연결을 확인하세요")
        if not completed and s3_multipart is not None:
            try:
                artifacts.abort_s3_multipart(artifact_config, *s3_multipart)
            except Exception:
                ctx.log("S3 multipart 업로드 정리 실패: 스토리지 연결을 확인하세요")
        if sidecar is not None:
            sidecar.close()
