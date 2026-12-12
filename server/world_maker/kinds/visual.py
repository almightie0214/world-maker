"""S3·S4 — factory.screen (레퍼런스 생성·얼굴 선정 → refs/refs.json)과
factory.train_identity (정체성 LoRA 학습·체크포인트 선택 → identity/<style>/selection.json + LoKr 설치).

둘 다 세션 하나에서 ComfyUI(생성)와 사이드카의 작업 실행 칸(얼굴 임베딩·학습 스크립트)을 차례로 쓴다.
무엇을 고를지는 PC의 visual.py가 정하고, 고른 원본은 사람이 고쳐 쓸 수 있다(팩 파일 PUT) —
고친 refs.json으로 학습을 다시 하거나, selection.json의 step을 고친 뒤 pick으로 그 체크포인트를 설치한다.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import visual
from ..colabcli import COLAB
from ..core import Cancelled, JobError, sha256_file
from ..files import atomic_write
from ..packs import CANON, PackError
from ..store import encode_record
from . import gen
from .kiln import _check, _wait_result

REFS = "refs/refs.json"
SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,200}")
CKPT = re.compile(r"ckpt-(\d+)\.safetensors")
# ponytail: 결과 파일을 통째로 메모리에 받으므로 동시 개수가 곧 메모리 상한(체크포인트 × 4)이다.
# 테일넷 한 연결의 속도가 모자라 여럿을 겹친다. 빠르기를 재 보고 늘리거나 줄인다.
PARALLEL = 4


def selection_path(style: str) -> str:
    return f"identity/{style}/selection.json"


def lora_name(token: str, style: str, step: int) -> str:
    return f"{token}-{style}-s{step}.safetensors"


def _style(name):
    try:
        return visual.style(name)
    except ValueError as e:
        raise JobError(str(e)) from None


def _open_visual(world, pack: str) -> None:
    for j in world.jobs.all():
        if j["kind"] in ("factory.screen", "factory.train_identity") and j["state"] in ("queued", "running") \
                and j["params"].get("pack") == pack:
            raise JobError(f"이 팩의 시각 작업이 이미 있습니다: {j['id']} ({j['kind']})")


def _refs(world, pack: str) -> dict | None:
    view = world.packs.get(pack)
    if REFS not in view["files"]:
        return None
    data, _ = world.packs.read(pack, REFS)
    return json.loads(data)


def _output_file(world, job_id: str, name: str, sha: str) -> Path:
    path = world.config.outputs_dir / job_id / "files" / name
    if not path.is_file() or sha256_file(path) != sha:
        raise JobError(f"레퍼런스 파일이 없거나 SHA-256이 다릅니다: {job_id}/{name}")
    return path


# ---------- 원격 작업 칸 (사이드카의 kiln 칸을 스크립트 이름만 바꿔 쓴다) ----------

def _launch(ctx, sidecar, script: str, job: dict, files: list[tuple[Path, str]]) -> None:
    check = lambda: _check(ctx)  # noqa: E731
    with tempfile.TemporaryDirectory(prefix="wm-visual-") as tmp:
        job_path = Path(tmp) / "job.json"
        job_path.write_bytes(encode_record(job))
        for local, name in [(COLAB / script, script), (job_path, "job.json"), *files]:
            check()
            digest = sha256_file(local)
            if sidecar.upload_kiln(local, ctx.id, name, digest, check=check) != digest:
                raise JobError(f"원격 자료 SHA-256 불일치: {name}")
    check()
    sidecar.kiln_start(ctx.id, script=script)


def _download(ctx, sidecar, job_id: str, files: dict[str, dict], dest: Path) -> dict[str, Path]:
    """사이드카 작업 칸의 파일들을 PARALLEL개씩 동시에 받아 크기·SHA-256을 맞춰 본다."""
    def one(name: str) -> Path:
        _check(ctx)
        raw = sidecar.download_kiln(job_id, name, check=lambda: _check(ctx))
        if len(raw) != files[name].get("bytes") or hashlib.sha256(raw).hexdigest() != files[name].get("sha256"):
            raise JobError(f"회수 파일 크기·SHA-256 불일치: {name}")
        atomic_write(dest / name, raw)
        return dest / name
    dest.mkdir(parents=True, exist_ok=True)
    pool = ThreadPoolExecutor(PARALLEL)
    try:
        return dict(zip(files, pool.map(one, files)))
    finally:
        pool.shutdown(cancel_futures=True)  # 하나가 실패하면 아직 시작 안 한 받기는 버린다


def _collect(ctx, sidecar, done: dict, dest: Path, keep=None) -> dict[str, Path]:
    """keep(results) 가 돌려준 스텝의 체크포인트만 받는다(None 이면 전부). 나머지는 런타임에 남는다."""
    files = done.get("files") if isinstance(done, dict) else None
    if not isinstance(files, dict) or "results.json" not in files:
        raise JobError("원격 결과에 results.json 목록이 없습니다")
    for name, info in files.items():
        if not SAFE.fullmatch(name) or not isinstance(info, dict):
            raise JobError(f"원격 결과 이름·형식 오류: {name!r}")
    out = _download(ctx, sidecar, ctx.id, {"results.json": files["results.json"]}, dest)
    if keep is not None:
        steps = keep(json.loads(out["results.json"].read_bytes()))
        files = {n: i for n, i in files.items() if not (m := CKPT.fullmatch(n)) or int(m[1]) in steps}
    out.update(_download(ctx, sidecar, ctx.id, {n: i for n, i in files.items() if n != "results.json"}, dest))
    return out


def download_steps(value, steps: int) -> list[int]:
    """학습 접수 때 미리 고른, 끝나면 자동으로 받을 스텝. 자동 선택 스텝은 따로 늘 받는다."""
    if value is None:
        return []
    if any(not isinstance(s, int) or isinstance(s, bool) or not 0 < s <= steps for s in value):
        raise JobError(f"download는 1~{steps} 사이 스텝 목록이어야 합니다.")
    return sorted(set(value))


def fetch_steps(world, params: dict, checkpoints: list[dict], session_id: str | None) -> list[int]:
    """학습 뒤 더 받을 스텝을 검사한다. 받지 않은 체크포인트는 학습한 런타임에만 있다."""
    known = {c["step"]: c for c in checkpoints}
    steps = params["fetch"]
    if not steps or any(s not in known or known[s].get("local", True) for s in steps):
        raise JobError("fetch에는 이 학습에서 아직 받지 않은 체크포인트 스텝만 넣을 수 있습니다.")
    session = world.sessions.get(session_id) if session_id else None
    if not session or session["state"] != "active":
        raise JobError("이 학습을 돌린 세션이 끝나 받지 않은 체크포인트는 폐기되었습니다.")
    if params.get("session_id") != session_id:
        raise JobError(f"session_id는 이 학습을 돌린 세션({session_id})이어야 합니다.")
    return sorted(set(steps))


def checkpoint_list(result: dict, dest: Path, extra=None) -> list[dict]:
    extra = extra or (lambda s: {})
    return [{"step": s, **{k: result["checkpoints"][str(s)][k] for k in ("sha256", "bytes")},
             "local": (dest / f"ckpt-{s}.safetensors").is_file(), **extra(s)}
            for s in sorted(int(k) for k in result["checkpoints"])]


def fetch_checkpoints(ctx, run: str, checkpoints: list[dict], steps: list[int], dest: Path) -> list[dict]:
    """학습한 런타임에 남은 체크포인트를 받아 오고, local을 고친 목록을 돌려준다."""
    sidecar = ctx.world.sidecar(ctx.session)
    if sidecar is None:
        raise JobError("체크포인트를 받으려면 학습한 세션의 사이드카가 필요합니다")
    try:
        _download(ctx, sidecar, run, {f"ckpt-{c['step']}.safetensors": c for c in checkpoints if c["step"] in steps},
                  dest)
    except (JobError, Cancelled):
        raise
    except RuntimeError as e:
        raise JobError(f"체크포인트 받기 실패 (런타임이 바뀌었으면 폐기된 것입니다): {e}") from e
    finally:
        sidecar.close()
    ctx.log(f"체크포인트 {', '.join(map(str, steps))} 받음")
    return [{**c, "local": c.get("local", True) or (dest / f"ckpt-{c['step']}.safetensors").is_file()}
            for c in checkpoints]


def _remote(ctx, sidecar, script, job, files, dest, keep=None) -> tuple[dict, dict[str, Path]]:
    """GPU를 작업 칸으로 넘기고 스크립트를 돌려 결과를 회수한다. 끝나지 못하면 그 프로세스를 끈다."""
    finished = False
    try:
        gen.handoff(ctx, "kiln")
        _launch(ctx, sidecar, script, job, files)
        state = _wait_result(ctx, sidecar)
        if "error" in state:
            err = state["error"]
            raise JobError(f"{script} {err.get('phase', '')} 실패: {err.get('error', err)}")
        paths = _collect(ctx, sidecar, state["done"], dest, keep)
        finished = True
        return json.loads(paths["results.json"].read_bytes()), paths
    except (JobError, Cancelled):
        raise
    except RuntimeError as e:
        raise JobError(str(e)) from e
    finally:
        if not finished:
            try:
                sidecar.kiln_stop(ctx.id)
            except Exception as e:
                ctx.log(f"원격 프로세스 종료 요청 실패: {e}")


def generate_runs(ctx, plan: dict, comfy, sidecar, meta) -> None:
    """계획의 실행을 차례로 생성·회수한다 — gen.ab와 같은 길(모델 갖추기·큐·회수·SHA-256 대조).
    재개하면 끝난 실행은 다시 뽑지 않는다. meta(run)은 결과마다 붙일 기록."""
    t = plan["template"]
    gen.handoff(ctx, "comfy")
    gen.ensure_models(ctx, gen.graph_models(plan))
    for run in plan["runs"]:
        done = ctx.runtime.get("runs_done", [])
        if run["key"] in done:
            continue
        remote = gen._prepare_inputs(ctx, t, run["values"], comfy, sidecar)
        outputs = gen._run_prompt(ctx, run["key"], gen.render(t, run["values"], remote), comfy)
        gen._collect(ctx, outputs, comfy, sidecar, f"{run['key']}-", meta(run))
        ctx.checkpoint(runs_done=done + [run["key"]])
    gen._write_manifest(ctx)


# ---------- factory.screen (S3) ----------

def validate_screen(world, params, role):
    pack = params.get("pack")
    name, cfg, profile = _style(params.get("style"))
    with world.packs.lock:
        view = world.packs.get(pack)
        if view["stages"]["S2"] != "확정":
            raise JobError("레퍼런스에는 확정된 정본(S2)이 필요합니다.")
        _open_visual(world, pack)
        try:
            look = visual.appearance(world.packs.read(pack, "canon.md")[0].decode("utf-8"))
        except ValueError as e:
            raise JobError(str(e)) from None
        previous = _refs(world, pack)
        inputs = {p: view["files"][p]["sha256"] for p in CANON}
        refs_sha = view["files"].get(REFS, {}).get("sha256")
    t = world.templates().get(cfg["workflow"])
    if not t:
        raise JobError(f"작풍 {name}의 워크플로가 없습니다: {cfg['workflow']}")
    if "prompt" not in t["params"]:
        raise JobError(f"워크플로 {cfg['workflow']}에 prompt 파라미터가 없습니다.")
    batch = 1 + sum(1 for j in world.jobs.all() if j["kind"] == "factory.screen" and j["state"] == "succeeded"
                    and j["params"].get("pack") == pack and (j["conditions"] or {}).get("style") == name)
    refs = visual.ref_prompts(profile, look, batch)
    runs = []
    for r in refs:
        values = {**cfg["values"], "prompt": r["prompt"]}
        if "seed" in t["params"]:
            values["seed"] = r["seed"]
        runs.append({"key": r["key"], "values": gen._resolve(world, t, values),
                     "panel": r["panel"], "caption": r["caption"]})
    # 같은 작풍의 앞 선정이 있으면 그 앵커를 다시 쓴다 — 세대가 지나도 처음 얼굴에서 샘플한다(표류 방지).
    anchor = None
    if previous and previous.get("style") == name:
        anchor = next((r for r in previous["refs"] if r.get("role") == "anchor"), None)
    conditions = {"style": name, "workflow": t["name"], "batch": batch, "inputs": inputs, "refs_sha256": refs_sha,
                  "anchor": anchor, "previous_mean": previous.get("mean_similarity") if anchor else None,
                  "screen": profile["screen"]}
    admitted = gen._admit(world, {}, t, runs, conditions)
    return admitted


def run_screen(ctx) -> dict:
    world, conditions = ctx.world, ctx.job["conditions"]
    plan = gen._plan(ctx)
    t = plan["template"]
    comfy, sidecar = gen._clients(ctx)
    if sidecar is None:
        raise JobError("레퍼런스 선정에는 사이드카가 있는 세션이 필요합니다")
    try:
        # 1) 생성 — gen.ab와 같은 길(모델 갖추기·큐·회수·SHA-256 대조). 재개하면 끝난 그림은 다시 뽑지 않는다.
        if ctx.runtime.get("phase") != "screen":
            generate_runs(ctx, plan, comfy, sidecar,
                          lambda run: {"ref": run["key"], "panel": run["panel"], "caption": run["caption"]})
            ctx.checkpoint(phase="screen")
        # 2) 얼굴 임베딩 — 원격. 3) 선정 — PC.
        images = [o for o in ctx.job["outputs"] if o.get("ref")]
        files_dir = world.config.outputs_dir / ctx.id / "files"
        upload = [(files_dir / o["name"], o["name"]) for o in images]
        anchor = conditions["anchor"]
        if anchor:
            upload.append((_output_file(world, anchor["job"], anchor["name"], anchor["sha256"]), "anchor.png"))
        job = {"images": [name for _, name in upload]}
        result, _ = _remote(ctx, sidecar, "visual_screen.py", job, upload,
                            world.config.outputs_dir / ctx.id / "screen")
    except BaseException:
        gen._cleanup_prompts(ctx, comfy)
        gen.stop_fetch(ctx)
        raise
    finally:
        comfy.close()
        sidecar.close()
    faces = result["faces"]
    anchor_emb = (faces.get("anchor.png") or {}).get("emb") if anchor else None
    if anchor and not anchor_emb:
        raise JobError("앞 선정의 앵커 그림에서 얼굴을 찾지 못했습니다.")
    panels = {o["name"]: o["panel"] for o in images}
    picked = visual.screen({o["name"]: faces.get(o["name"], {}) for o in images}, panels,
                           conditions["screen"], anchor_emb, conditions["previous_mean"])
    if not picked["ok"]:
        raise JobError(f"레퍼런스 선정 실패: {picked['reason']} — 같은 작업을 다시 접수하면 새 시드로 다시 샘플합니다.",
                       code="screen_rejected")
    by_name = {o["name"]: o for o in images}
    refs = [{"job": ctx.id, "name": n, "sha256": by_name[n]["sha256"],
             "role": "anchor" if n == picked["anchor"] else "ref", "panel": by_name[n]["panel"],
             "caption": by_name[n]["caption"], "similarity": picked["sims"][n]} for n in picked["picked"]]
    if anchor:
        refs.insert(0, {**anchor, "role": "anchor"})
    record = {"style": conditions["style"], "batch": conditions["batch"],
              "mean_similarity": picked["mean"], "refs": refs}
    expect = {**conditions["inputs"], REFS: conditions["refs_sha256"]}
    try:
        world.packs.write_auto(ctx.params["pack"], {REFS: encode_record(record)}, ctx.job, expect)
    except PackError as e:
        raise JobError(str(e)) from None
    ctx.log(f"레퍼런스 {len(refs)}장 선정 (평균 유사도 {picked['mean']}, 구성 {picked['counts']})")
    return {"pack": ctx.params["pack"], "style": conditions["style"], "refs": len(refs),
            "counts": picked["counts"], "mean_similarity": picked["mean"],
            "anchor": next(r["name"] for r in refs if r["role"] == "anchor")}


# ---------- factory.train_identity (S4) ----------

def validate_train(world, params, role):
    pack = params.get("pack")
    name, cfg, profile = _style(params.get("style"))
    with world.packs.lock:
        view = world.packs.get(pack)
        canon_md = world.packs.read(pack, "canon.md")[0].decode("utf-8") if "canon.md" in view["files"] else ""
        if view["stages"]["S3"] != "확정":
            raise JobError("정체성 학습에는 확정된 레퍼런스(S3, refs/refs.json)가 필요합니다.")
        _open_visual(world, pack)
        refs = _refs(world, pack)
        sel = selection_path(name)
        inputs = {REFS: view["files"][REFS]["sha256"]}
        sel_sha = view["files"].get(sel, {}).get("sha256")
        token = view["token"]
    if refs.get("style") != name:
        raise JobError(f"레퍼런스의 작풍({refs.get('style')})과 학습 작풍({name})이 다릅니다. 이 작풍으로 S3부터 다시 돌리세요.")
    if not cfg.get("lora_param"):
        raise JobError(f"작풍 {name}의 워크플로에 LoKr 파라미터가 없어 학습한 LoRA를 쓸 수 없습니다 (colab/visual.json lora_param).")
    if "pick" in params:
        # 사람이 selection.json의 step을 고친 뒤: 학습 없이 그 체크포인트를 설치한다.
        if sel_sha is None:
            raise JobError(f"{sel}이 없습니다. 먼저 학습하세요.")
        chosen = json.loads(world.packs.read(pack, sel)[0])
        step = params["pick"]
        known = {c["step"]: c for c in chosen.get("checkpoints", [])}
        if step not in known:
            raise JobError(f"run {chosen.get('run')}에 step {step} 체크포인트가 없습니다.")
        if not known[step].get("local", True):
            raise JobError(f"step {step} 체크포인트를 아직 받지 않았습니다 — 먼저 fetch로 받으세요.")
        return {"conditions": {"style": name, "token": token, "pick": step, "run": chosen["run"],
                               "inputs": inputs, "selection_sha256": sel_sha}}
    if "fetch" in params:
        if sel_sha is None:
            raise JobError(f"{sel}이 없습니다. 먼저 학습하세요.")
        chosen = json.loads(world.packs.read(pack, sel)[0])
        steps = fetch_steps(world, params, chosen.get("checkpoints", []), chosen.get("session_id"))
        return {"conditions": {"style": name, "token": token, "fetch": steps, "run": chosen["run"],
                               "gpu": world.jobs.get(chosen["run"])["conditions"]["gpu"],
                               "inputs": inputs, "selection_sha256": sel_sha}}
    if not cfg.get("profile"):
        raise JobError(f"작풍 {name}에 학습 프로필이 없습니다 — colab/visual.json styles.{name}.profile에 profiles의 이름을 넣으세요.")
    for r in refs["refs"]:
        _output_file(world, r["job"], r["name"], r["sha256"])
    # 설정은 접수 때 만들어 고정한다: 공통 + 모델 프로필 + 이 실행의 값. 샘플은 트리거와 정본 외형(앵커)을 꼭 담는다.
    try:
        look = visual.appearance(canon_md)
        steps = params.get("steps", cfg["steps"])
        download = download_steps(params.get("download"), steps)
        config = visual.trainer_config(cfg["profile"], trainer=cfg["trainer"], name="identity", trigger=token,
                                       steps=steps, save_every=cfg["save_every"], seed=cfg["seed"],
                                       samples=visual.style_samples(cfg, token, look), anchors=[look])
    except ValueError as e:
        raise JobError(str(e)) from None
    return {"conditions": {"style": name, "token": token, "inputs": inputs, "selection_sha256": sel_sha,
                           "refs": [{k: r[k] for k in ("job", "name", "sha256", "caption", "role")} for r in refs["refs"]],
                           "trainer": cfg["trainer"], "trainer_ref": profile["trainers"][cfg["trainer"]]["ref"],
                           "profile": cfg["profile"], "steps": steps, "gpu": cfg["gpu"], "config": config,
                           "download": download}}


def _install(ctx, run_dir: Path, step: int) -> str:
    """고른 체크포인트를 LoKr 폴더에 설치한다. 이름에 step이 들어가 다른 선택과 섞이지 않는다."""
    c = ctx.job["conditions"]
    src = run_dir / f"ckpt-{step}.safetensors"
    if not src.is_file():
        raise JobError(f"체크포인트 파일이 없습니다: {src}")
    name = lora_name(c["token"], c["style"], step)
    dest = ctx.world.config.loras_dir / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file() or sha256_file(dest) != sha256_file(src):
        shutil.copyfile(src, dest)
    return name


def _write_selection(ctx, record: dict) -> None:
    c = ctx.job["conditions"]
    path = selection_path(c["style"])
    try:
        ctx.world.packs.write_auto(ctx.params["pack"], {path: encode_record(record)}, ctx.job,
                                   {**c["inputs"], path: c["selection_sha256"]})
    except PackError as e:
        raise JobError(str(e)) from None


def run_train(ctx) -> dict:
    world, c = ctx.world, ctx.job["conditions"]
    pack_dir = world.packs.path(ctx.params["pack"])
    if "pick" in c:
        run_dir = pack_dir / "identity" / c["style"] / "runs" / c["run"]
        name = _install(ctx, run_dir, c["pick"])
        chosen = json.loads(world.packs.read(ctx.params["pack"], selection_path(c["style"]))[0])
        _write_selection(ctx, {**chosen, "step": c["pick"], "lokr": name, "by": "pick"})
        return {"pack": ctx.params["pack"], "style": c["style"], "step": c["pick"], "lokr": name}
    if "fetch" in c:
        chosen = json.loads(world.packs.read(ctx.params["pack"], selection_path(c["style"]))[0])
        run_dir = pack_dir / "identity" / c["style"] / "runs" / c["run"]
        checkpoints = fetch_checkpoints(ctx, c["run"], chosen["checkpoints"], c["fetch"], run_dir)
        _write_selection(ctx, {**chosen, "checkpoints": checkpoints})
        return {"pack": ctx.params["pack"], "style": c["style"], "fetched": c["fetch"]}
    sidecar = world.sidecar(ctx.session)
    if sidecar is None:
        raise JobError("정체성 학습에는 사이드카가 있는 세션이 필요합니다")
    run_dir = pack_dir / "identity" / c["style"] / "runs" / ctx.id
    try:
        upload, images = [], []
        for i, r in enumerate(c["refs"]):
            path = _output_file(world, r["job"], r["name"], r["sha256"])
            name = f"ref-{i:03d}{path.suffix}"
            upload.append((path, name))
            images.append({"name": name, "caption": f"{c['token']}, {r['caption']}", "anchor": r["role"] == "anchor"})
        job = {**{k: c[k] for k in ("trainer", "trainer_ref", "steps", "config")}, "images": images}
        upload.append((COLAB / "visual_screen.py", "visual_screen.py"))  # 얼굴 임베딩 코드를 같이 쓴다
        auto = lambda r: visual.pick_checkpoint({int(k): float(v) for k, v in r["scores"].items()})  # noqa: E731
        result, paths = _remote(ctx, sidecar, "visual_train.py", job, upload, run_dir,
                                keep=lambda r: {auto(r), *c.get("download", [])})
    finally:
        sidecar.close()
    scores = {int(step): float(score) for step, score in result["scores"].items()}
    step = auto(result)
    name = _install(ctx, run_dir, step)
    checkpoints = checkpoint_list(result, run_dir, lambda s: {"score": scores.get(s)})
    _write_selection(ctx, {"run": ctx.id, "session_id": ctx.session["id"], "step": step, "lokr": name, "by": "auto",
                           "reason": "앵커 유사도 정점에서 0.01 안의 가장 이른 체크포인트", "checkpoints": checkpoints})
    ctx.log(f"체크포인트 {step} 선택 (점수 {scores[step]}) → LoKr {name}")
    return {"pack": ctx.params["pack"], "style": c["style"], "step": step, "lokr": name,
            "scores": {str(k): v for k, v in sorted(scores.items())}}


def uses_session_train(job) -> bool:
    return "pick" not in job["params"]


# ---------- 캐릭터로 생성 (gen.image·gen.ab의 character·characters·world) ----------

MAX_CAST = 4  # 한 장면에 겹쳐 쓸 정체성 LoKr 수. 더 겹치면 얼굴이 섞여 정체성이 무너진다.


def _identity(world, pack, name: str) -> dict:
    with world.packs.lock:
        view = world.packs.get(pack)
        sel = selection_path(name)
        if sel not in view["files"] or sel in view["stale"]:
            raise JobError(f"캐릭터 {pack}의 {name} 정체성 LoRA가 없거나 재실행 필요입니다 — 그림 탭에서 학습하세요.")
        chosen = json.loads(world.packs.read(pack, sel)[0])
        return {"pack": pack, "style": name, "token": view["token"], "lokr": chosen["lokr"],
                "run": chosen["run"], "step": chosen["step"]}


def _scene_world(world, wid) -> dict:
    if not isinstance(wid, str):
        raise JobError("world는 세계 id 문자열이어야 합니다.")
    found = next((w for w in world.packs.worlds() if w["id"] == wid), None)
    if found is None:
        raise JobError(f"세계 없음: {wid}")
    return {"id": found["id"], "name": found["name"]}


def character_params(world, params: dict) -> tuple[dict, dict]:
    """character(팩 id 하나) 또는 characters(팩 id 목록)가 있으면 그 작풍의 정체성 LoKr·트리거를 값에 넣은
    params와 조건에 기록할 정보를 돌려준다. 캐릭터는 LoKr 자리(lokr, lokr_2 …)를 차례로 맡는다.
    워크플로는 생략하면 작풍의 것, 맡은 자리에 사람이 다른 값을 넣었으면 거절한다(조용히 덮어쓰지 않는다).
    world(세계 id)는 그래프를 바꾸지 않고, 장면이 어느 세계 것인지 조건에 남긴다."""
    record: dict = {}
    if "world" in params:
        record["world"] = _scene_world(world, params["world"])
    if "character" in params and "characters" in params:
        raise JobError("character와 characters 중 하나만 주세요.")
    if "character" not in params and "characters" not in params:
        return {k: v for k, v in params.items() if k != "world"}, record
    if "graph" in params:
        raise JobError("character는 graph 직접 지정과 함께 줄 수 없습니다.")
    many = "characters" in params
    packs = params["characters"] if many else [params["character"]]
    if (not isinstance(packs, list) or not 1 <= len(packs) <= MAX_CAST
            or not all(isinstance(p, str) and p for p in packs) or len(set(packs)) != len(packs)):
        raise JobError(f"characters는 겹치지 않는 팩 id 1~{MAX_CAST}개의 목록이어야 합니다.")
    name, cfg, _ = _style(params.get("style"))
    cast = [_identity(world, pack, name) for pack in packs]
    slot = cfg.get("lora_param")
    workflow = params.get("workflow") or cfg["workflow"]
    t = world.templates().get(workflow)
    if not slot or not t or slot not in t["params"]:
        raise JobError(f"워크플로 {workflow}에 작풍 {name}의 LoKr 자리({slot})가 없습니다.")
    if len(cast) > 1 and not t["params"][slot].get("repeat"):
        raise JobError(f"워크플로 {workflow}의 LoKr 자리({slot})는 하나뿐이라 캐릭터를 여럿 넣을 수 없습니다.")
    values = dict(params.get("values") or {})
    for i, c in enumerate(cast):
        world.lora_path(c["lokr"])  # 설치된 파일이 있는지 — 없으면 JobError
        key = slot if i == 0 else f"{slot}_{i + 1}"
        if values.get(key) not in (None, "", c["lokr"]):
            raise JobError(f"character를 주면 {key}는 캐릭터의 LoKr({c['lokr']})입니다. 다른 값을 넣지 마세요.")
        if params.get("axis") == key:
            raise JobError(f"character와 {key} 축 비교는 함께 쓸 수 없습니다.")
        values[key] = c["lokr"]
    tokens = [c["token"] for c in cast]

    def tag(prompt):
        prompt = prompt if isinstance(prompt, str) else ""
        return ", ".join(p for p in (*[tk for tk in tokens if tk not in prompt], prompt) if p)
    if "prompt" in t["params"] and params.get("axis") != "prompt":
        values["prompt"] = tag(values.get("prompt", ""))
    out = {**params, "workflow": workflow, "values": values}
    if params.get("axis") == "prompt":
        out["arms"] = [tag(a) for a in params.get("arms") or []]
    for key in ("character", "characters", "style", "world"):
        out.pop(key, None)
    record["characters" if many else "character"] = cast if many else cast[0]
    return out, record
