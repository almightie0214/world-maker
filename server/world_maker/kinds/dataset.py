"""데이터셋 작업 — dataset.caption (비전 모델로 빈 캡션 채우기)과 dataset.train (데이터셋으로 LoRA 학습).

학습은 정체성 학습(factory.train_identity)과 같은 원격 길(사이드카 작업 칸 + colab/visual_train.py)을 쓴다.
다른 점: 재료가 팩의 레퍼런스가 아니라 데이터셋이고, 기준 그림(anchor)이 없으면 얼굴 유사도 대신 마지막
체크포인트를 고른다. 어느 경우든 pick으로 다른 체크포인트를 학습 없이 다시 설치할 수 있다.

1차 LoRA로 데이터를 늘리는 길(부트스트랩)은 이 둘의 조합이다: 작은 데이터셋으로 학습 → 그 LoRA로 생성 →
결과를 데이터셋에 더함(POST /inputs/from-output) → 캡션 → 다시 학습.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from .. import visual
from ..colabcli import COLAB
from ..core import JobError, sha256_file
from ..datasets import DatasetError
from .factory import emit
from . import prompt
from .visual import _remote, checkpoint_list, download_steps, fetch_checkpoints, fetch_steps

MIN_ITEMS = 5
SAFE_LORA = re.compile(r"[^A-Za-z0-9_.-]+")


def _dataset(world, did) -> dict:
    try:
        return world.datasets.get(did)
    except DatasetError as e:
        raise JobError(str(e)) from None


def _record(world, did: str, run: dict, by: str) -> None:
    try:
        world.datasets.record_run(did, run, by)
    except DatasetError as e:
        raise JobError(f"학습은 끝났지만 데이터셋에 기록하지 못했습니다: {e}") from None


def _open(world, did: str, kind: str) -> None:
    for j in world.jobs.all():
        if j["kind"] == kind and j["state"] in ("queued", "running") and j["params"].get("dataset") == did:
            raise JobError(f"이 데이터셋의 같은 작업이 이미 있습니다: {j['id']}")


# ---------- dataset.caption ----------

def validate_caption(world, params, role):
    d = _dataset(world, params.get("dataset"))
    m = next((x for x in prompt.models(world) if x["name"] == params.get("model")), None)
    if not m or m.get("vision") is not True:
        raise JobError(f"캡션 모델은 그림을 받는 모델이어야 합니다 (가능: {[x['name'] for x in prompt.models(world) if x.get('vision')]})")
    why = prompt.unavailable(world, m)
    if why:
        raise JobError(why)
    overwrite = params.get("overwrite") is True
    todo = [i for i in d["items"] if overwrite or not i.get("caption", "").strip()]
    if not todo:
        raise JobError("캡션을 채울 항목이 없습니다 (모두 채워져 있습니다 — 다시 쓰려면 overwrite).")
    _open(world, d["id"], "dataset.caption")
    system = (world.config.prompts_dir.parent / "dataset-caption.md").read_text(encoding="utf-8")
    items = [{"ref": i["ref"], "was": i.get("caption", ""), "mime": prompt.image_type(world.input_path(i["ref"]))[0]}
             for i in todo]
    return {"conditions": {"dataset": d["id"], "version": d["version"], "count": len(items)},
            "plan": {"model": m, "system": system, "purpose": d["purpose"], "items": items}}


def run_caption(ctx) -> dict:
    plan, world = ctx.job["plan"], ctx.world
    done = dict(ctx.runtime.get("captions") or {})
    for item in plan["items"]:
        if item["ref"] in done:
            continue
        ctx.check_cancel()
        path = world.input_path(item["ref"])
        if sha256_file(path) != item["ref"][6:]:
            raise JobError(f"입력 SHA-256 불일치: {item['ref']}")
        name = f"image{path.suffix}"
        text = prompt.call_model(ctx, plan["model"], plan["system"], f"Dataset purpose: {plan['purpose']}",
                          {name: path}, [{"name": name, "mime": item["mime"]}])
        done[item["ref"]] = " ".join(text.split())  # 한 줄로
        ctx.checkpoint(captions=done)
    try:
        result = world.datasets.fill_captions(ctx.params["dataset"], done, {i["ref"]: i["was"] for i in plan["items"]},
                                              ctx.job["created_by"])
    except DatasetError as e:
        raise JobError(f"캡션을 데이터셋에 쓰지 못했습니다: {e}") from None
    ctx.log(f"캡션 {result['changed']}개 채움, 그 사이 사람이 고친 {result['kept']}개는 둠")
    return {"dataset": ctx.params["dataset"], **result}


def uses_session_caption(job) -> bool:
    return prompt.uses_session(job)


# ---------- dataset.train ----------

def lora_file(trigger: str, did: str, step: int) -> str:
    return f"{SAFE_LORA.sub('_', trigger)}-{did[8:20]}-s{step}.safetensors"


def run_dir(world, did: str, job: str) -> Path:
    return world.config.home / "datasets" / did / "runs" / job


def validate_train(world, params, role):
    d = _dataset(world, params.get("dataset"))
    if "pick" in params:
        run = next((r for r in d.get("runs", []) if r["job"] == params.get("run")), None)
        if not run:
            raise JobError("pick에는 이 데이터셋의 학습 run(작업 id)이 필요합니다.")
        known = {c["step"]: c for c in run["checkpoints"]}
        if params["pick"] not in known:
            raise JobError(f"run {run['job']}에 step {params['pick']} 체크포인트가 없습니다.")
        if not known[params["pick"]].get("local", True):
            raise JobError(f"step {params['pick']} 체크포인트를 아직 받지 않았습니다 — 먼저 fetch로 받으세요.")
        return {"conditions": {"dataset": d["id"], "run": run["job"], "pick": params["pick"], "trigger": run["trigger"]}}
    if "fetch" in params:
        run = next((r for r in d.get("runs", []) if r["job"] == params.get("run")), None)
        if not run:
            raise JobError("fetch에는 이 데이터셋의 학습 run(작업 id)이 필요합니다.")
        steps = fetch_steps(world, params, run["checkpoints"], run.get("session_id"))
        return {"conditions": {"dataset": d["id"], "run": run["job"], "fetch": steps,
                               "gpu": world.jobs.get(run["job"])["conditions"]["gpu"]}}
    try:
        name, cfg, profile = visual.style(d["style"])
    except ValueError as e:
        raise JobError(str(e)) from None
    if not cfg.get("profile"):
        raise JobError(f"작풍 {d.get('style')}에 학습 프로필이 없습니다 — colab/visual.json styles.{d.get('style')}.profile")
    if not cfg.get("lora_param"):
        raise JobError(f"작풍 {name}의 워크플로에 LoRA 자리가 없어 학습한 LoRA를 쓸 수 없습니다 (lora_param).")
    items = d["items"]
    if len(items) < MIN_ITEMS:
        raise JobError(f"학습에는 그림이 {MIN_ITEMS}장 이상 필요합니다 (지금 {len(items)}장).")
    empty = sum(1 for i in items if not i.get("caption", "").strip())
    if empty:
        raise JobError(f"캡션이 빈 항목이 {empty}개 있습니다 — 캡션을 채운 뒤 학습하세요.")
    _open(world, d["id"], "dataset.train")
    steps = params.get("steps", cfg["steps"])
    download = download_steps(params.get("download"), steps)
    trigger = d["trigger"]
    samples = [f"{trigger}, {i['caption']}" for i in items[:3]]
    try:
        config = visual.trainer_config(cfg["profile"], trainer=cfg["trainer"], name="lora", trigger=trigger,
                                       steps=steps, save_every=min(cfg["save_every"], steps), seed=cfg["seed"],
                                       samples=samples)
    except ValueError as e:
        raise JobError(str(e)) from None
    return {"conditions": {"dataset": d["id"], "version": d["version"], "style": name, "trigger": trigger,
                           "items": [{"ref": i["ref"], "caption": i["caption"], "anchor": bool(i.get("anchor")),
                                      **({"weight": i["weight"]} if "weight" in i else {})}
                                     for i in items],
                           "trainer": cfg["trainer"], "trainer_ref": profile["trainers"][cfg["trainer"]]["ref"],
                           "profile": cfg["profile"], "steps": steps, "gpu": cfg["gpu"], "config": config,
                           "download": download}}


def _auto(result: dict) -> int:
    scores = {int(s): float(v) for s, v in result.get("scores", {}).items()}
    return visual.pick_checkpoint(scores) if scores else max(int(s) for s in result["checkpoints"])


def _install(world, src: Path, name: str) -> None:
    if not src.is_file():
        raise JobError(f"체크포인트 파일이 없습니다: {src}")
    dest = world.config.loras_dir / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or sha256_file(dest) != sha256_file(src):
        shutil.copyfile(src, dest)


def run_train(ctx) -> dict:
    world, c, did = ctx.world, ctx.job["conditions"], ctx.params["dataset"]
    if "pick" in c:
        d = _dataset(world, did)
        run = next(r for r in d["runs"] if r["job"] == c["run"])
        name = lora_file(c["trigger"], did, c["pick"])
        _install(world, run_dir(world, did, c["run"]) / f"ckpt-{c['pick']}.safetensors", name)
        _record(world, did, {**run, "step": c["pick"], "lora": name, "by": "pick"}, ctx.job["created_by"])
        return {"dataset": did, "step": c["pick"], "lora": name}
    if "fetch" in c:
        run = next(r for r in _dataset(world, did)["runs"] if r["job"] == c["run"])
        checkpoints = fetch_checkpoints(ctx, c["run"], run["checkpoints"], c["fetch"], run_dir(world, did, c["run"]))
        _record(world, did, {**run, "checkpoints": checkpoints}, ctx.job["created_by"])
        return {"dataset": did, "fetched": c["fetch"]}
    if _dataset(world, did)["version"] != c["version"]:
        ctx.log("접수 뒤 데이터셋이 바뀌었습니다 — 접수 때 고정한 항목으로 학습합니다.")
    sidecar = world.sidecar(ctx.session)
    if sidecar is None:
        raise JobError("학습에는 사이드카가 있는 세션이 필요합니다")
    dest = run_dir(world, did, ctx.id)
    try:
        upload, images = [], []
        for i, item in enumerate(c["items"]):
            path = world.input_path(item["ref"])
            if sha256_file(path) != item["ref"][6:]:
                raise JobError(f"입력 SHA-256 불일치: {item['ref']}")
            name = f"img-{i:03d}{path.suffix}"
            upload.append((path, name))
            images.append({"name": name, "caption": f"{c['trigger']}, {item['caption']}", "anchor": item["anchor"],
                           "weight": item.get("weight", 1)})
        job = {**{k: c[k] for k in ("trainer", "trainer_ref", "steps", "config")}, "name": "lora", "images": images}
        upload.append((COLAB / "visual_screen.py", "visual_screen.py"))
        result, paths = _remote(ctx, sidecar, "visual_train.py", job, upload, dest,
                                keep=lambda r: {_auto(r), *c.get("download", [])})
    finally:
        sidecar.close()
    scores = {int(s): float(v) for s, v in result.get("scores", {}).items()}
    step = _auto(result)
    for names in result.get("samples", {}).values():  # 샘플은 작업 결과로 보이게 한다(결과 화면·크게 보기)
        for n in names:
            emit(ctx, n, paths[n].read_bytes())
    lora = lora_file(c["trigger"], did, step)
    _install(world, dest / f"ckpt-{step}.safetensors", lora)
    run = {"job": ctx.id, "session_id": ctx.session["id"], "version": c["version"], "trigger": c["trigger"], "style": c["style"], "steps": c["steps"],
           "step": step, "lora": lora, "by": "auto",
           "reason": "기준 그림 유사도 정점 근처의 가장 이른 체크포인트" if scores else "기준 그림이 없어 마지막 체크포인트",
           "checkpoints": checkpoint_list(result, dest, lambda s: {
               "score": scores.get(s), "samples": result.get("samples", {}).get(str(s), [])})}
    _record(world, did, run, ctx.job["created_by"])
    ctx.log(f"체크포인트 {step} → LoRA {lora}")
    return {"dataset": did, "step": step, "lora": lora, "scores": {str(k): v for k, v in sorted(scores.items())}}


def uses_session_train(job) -> bool:
    return "pick" not in job["params"]
