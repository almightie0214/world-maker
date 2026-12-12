"""키프레임 영상 — 3~5초 간격의 스틸샷을 만들고(video.stills), 검수한 스틸 쌍 사이를 영상으로 잇는다(video.render).

    video.stills  키프레임마다 후보 N장 생성 → 자동 검수(캐릭터면 대표 얼굴 유사도, judge면 유지할 것이 그림에
                  보이는지 그림 보는 모델 판정) → 키프레임별 고른 후보
                  segments를 같이 주면 자동 검수가 다 통과했을 때 video.render를 바로 접수한다.
    video.render  고른 스틸 (i, i+1)을 첫·끝 프레임으로 구간 영상 → PC의 ffmpeg로 이어 붙인 한 편

수동 검수는 video.render의 picks({키프레임 번호: 후보 이름})로 한다 — 자동 선택을 덮거나, 통과 못 한 키프레임을 채운다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from .. import visual
from ..workflows import for_values
from ..core import JobError, sha256_file
from . import gen
from .visual import _output_file, _refs, _remote, character_params, generate_runs

MAX_KEYFRAMES = 16
SECONDS = (3.0, 5.0)  # 사용자 결정(2026-11-26): 3~5초 단위. 워크플로의 길이 범위와 겹치는 구간만 쓴다.
# 첫·끝 프레임을 받는 워크플로와 그 파라미터 이름. ponytail: 지금은 h3-fl2va 하나 — 다른 키프레임 워크플로가 생기면 더한다.
KEYFRAME_WORKFLOWS = {"h3-fl2va": {"first": "image", "last": "image_last", "seconds": "duration"}}
DEFAULT_RENDER = "h3-fl2va"


# ---------- 프롬프트 검수 (누가 썼든 — 사람·LLM) ----------

def review_prompts(constants, keyframes, segments, t: dict | None) -> list[str]:
    """얼굴은 스틸을 보고 검수하지만 옷·장소·빛의 연속은 프롬프트에 달려 있다 — 그래서 프롬프트를 기계로 검수한다.
    constants(장면 내내 유지할 것)는 모든 키프레임에 그대로(대소문자 무시) 들어 있어야 한다. 빈 목록은
    '일부러 유지할 것 없음'이다. segments는 주었을 때만 수·길이를 본다. 빠진 것을 돌려준다.
    ponytail: 글자 포함 검사뿐 — 같은 뜻 다른 말은 잡지 못한다. 그게 문제가 되면 LLM 판정을 더한다."""
    problems = []
    if (not isinstance(constants, list) or len(constants) > 8
            or not all(isinstance(c, str) and c.strip() for c in constants)):
        problems.append("constants(장면 내내 유지할 것)는 비어 있지 않은 문자열 0~8개의 목록입니다")
        constants = []
    if (not isinstance(keyframes, list) or not 2 <= len(keyframes) <= MAX_KEYFRAMES
            or not all(isinstance(f, str) and f.strip() for f in keyframes)):
        return problems + [f"keyframes는 비어 있지 않은 프롬프트 2~{MAX_KEYFRAMES}개입니다"]
    for i, frame in enumerate(keyframes, 1):
        missing = [c for c in constants if c.strip().lower() not in frame.lower()]
        if missing:
            problems.append(f"키프레임 {i}에 유지할 것이 빠짐: {', '.join(missing)}")
    if segments is not None:
        try:
            _segments(segments, len(keyframes), t)
        except JobError as e:
            problems.append(str(e))
    return problems


# ---------- 스틸 내용 검수 (그림 보는 모델) ----------

JUDGE_TRIES = 2


def judge_model(world, name) -> dict:
    """판정 모델: 그림을 받는 것. 세션 LLM도 된다 — 판정은 스틸 생성·얼굴 비교가 끝난 뒤라 같은 세션의 GPU를
    LLM에 넘겨 쓴다(사용자 결정 2026-11-26: 판정용 세션을 따로 열지 않는다). 영상화는 시작할 때 ComfyUI로 되돌린다."""
    from .prompt import models, unavailable
    m = next((x for x in models(world) if x["name"] == name), None)
    if not m:
        raise JobError(f"판정 모델 없음: {name!r} (가능: {[x['name'] for x in models(world) if x.get('vision')]})")
    if m.get("vision") is not True:
        raise JobError(f"판정 모델은 그림을 받는 모델이어야 합니다: {name}")
    why = unavailable(world, m)
    if why:
        raise JobError(why)
    return m


def parse_judgement(text: str, names: list[str], constants: list[str]) -> dict[str, list[str]]:
    """판정 답(JSON)을 {그림 이름: 안 보이는 유지할 것}으로. 모양이 정확히 맞지 않으면 ValueError."""
    data = parse_storyboard(text)
    items = data.get("images")
    if not isinstance(items, list):
        raise ValueError("images 목록이 없습니다")
    out = {}
    for item in items:
        if not isinstance(item, dict) or item.get("name") not in names or item["name"] in out:
            raise ValueError(f"images의 name은 {names} 중 하나씩이어야 합니다")
        visible = item.get("visible")
        if (not isinstance(visible, dict) or set(visible) != set(constants)
                or not all(isinstance(v, bool) for v in visible.values())):
            raise ValueError(f"{item['name']}의 visible은 유지할 것 {constants} 각각에 true/false여야 합니다")
        out[item["name"]] = [c for c in constants if not visible[c]]
    if set(out) != set(names):
        raise ValueError(f"판정이 빠진 그림: {sorted(set(names) - set(out))}")
    return out


def judge_stills(ctx, by_frame: dict[int, list[str]]) -> dict[str, list[str] | None]:
    """키프레임마다 한 번 부른다(후보를 같이 보낸다). 답 모양이 틀리면 이유를 붙여 한 번 더, 그래도 틀리면 그
    키프레임은 판정 없음(None — 통과로 치지 않는다). 키프레임 단위로 체크포인트해 재개 때 다시 부르지 않는다."""
    from .factory import emit
    from .prompt import call_model, image_type
    c, plan = ctx.job["conditions"], ctx.job["plan"]
    files_dir = ctx.world.config.outputs_dir / ctx.id / "files"
    done = dict(ctx.runtime.get("content") or {})
    m = plan["judge"]
    for i, names in sorted(by_frame.items()):
        if str(i) in done:
            continue
        ctx.check_cancel()
        paths = {n: files_dir / n for n in names}
        refs = [{"name": n, "mime": image_type(paths[n])[0]} for n in names]
        where = " (image files in the current directory)" if m.get("argv") else " (attached in this order)"
        user = ("Images" + where + ":\n" + "\n".join(f"{k}. {n}" for k, n in enumerate(names, 1))
                + "\n\nConstants:\n" + json.dumps(c["constants"], ensure_ascii=False))
        verdict, note = None, ""
        for attempt in range(1, JUDGE_TRIES + 1):
            text = call_model(ctx, m, plan["judge_system"], user + note, paths, refs)
            emit(ctx, f"judge-k{i:02d}-{attempt}.txt", text.encode("utf-8"))
            try:
                verdict = parse_judgement(text, names, c["constants"])
                break
            except ValueError as e:
                note = f"\n\nYour previous answer was rejected: {e}. Return the JSON exactly as specified."
                ctx.log(f"키프레임 {i + 1} 판정 답 모양 오류({attempt}/{JUDGE_TRIES}): {e}")
        done[str(i)] = verdict if verdict is not None else {n: None for n in names}
        ctx.checkpoint(content=done)
    return {n: miss for frame in done.values() for n, miss in frame.items()}


# ---------- video.stills ----------

def _from_storyboard(world, params) -> dict:
    """storyboard(성공한 video.storyboard 작업 id)를 주면 그 장면 목록을 쓴다. 같은 항목을 따로 주면 거절한다."""
    if "storyboard" not in params:
        return params
    clash = [k for k in ("keyframes", "constants", "segments") if k in params]
    if clash:
        raise JobError(f"storyboard와 {', '.join(clash)}를 함께 줄 수 없습니다 — 장면 목록을 고치려면 직접 주세요.")
    job = world.jobs.get(params["storyboard"]) if isinstance(params["storyboard"], str) else None
    if not job or job["kind"] != "video.storyboard" or job["state"] != "succeeded":
        raise JobError("storyboard는 성공한 video.storyboard 작업 id여야 합니다.")
    sb = job["result"]
    out = {**params, **{k: sb[k] for k in ("keyframes", "constants", "segments")}}
    if sb.get("character") and "character" not in params:
        out["character"] = sb["character"]
    return out


def validate_stills(world, params, role):
    params = _from_storyboard(world, params)
    frames = params.get("keyframes")
    if "constants" not in params:
        raise JobError("constants(장면 내내 유지할 것: 옷·장소·빛)가 필요합니다 — 일부러 없으면 []를 주세요.")
    problems = review_prompts(params["constants"], frames, params.get("segments"), world.templates().get(DEFAULT_RENDER))
    if problems:
        raise JobError("프롬프트 검수 실패: " + "; ".join(problems))
    count = params.get("candidates", 2)
    if type(count) is not int or not 1 <= count <= 4:
        raise JobError("candidates는 1~4입니다.")
    judge = judge_model(world, params["judge"]) if "judge" in params else None
    base = {k: params[k] for k in ("character", "style", "workflow", "values") if k in params}
    character = anchor = None
    runs = []
    for i, frame in enumerate(frames):
        p, record = character_params(world, {**base, "values": {**(params.get("values") or {}), "prompt": frame}})
        character = record.get("character")
        if not p.get("workflow"):
            raise JobError("character가 없으면 workflow를 주세요.")
        t = gen._template(world, p)
        if "prompt" not in t["params"]:
            raise JobError(f"워크플로 {t['name']}에 prompt 파라미터가 없습니다.")
        for c in range(count):
            values = dict(p["values"])
            if "seed" in t["params"] and "seed" not in (params.get("values") or {}):
                values["seed"] = 1000 * i + c
            runs.append({"key": f"k{i:02d}-c{c}", "values": gen._resolve(world, t, values), "keyframe": i})
    if character:
        refs = _refs(world, character["pack"]) or {}
        anchor = next((r for r in refs.get("refs", []) if r.get("role") == "anchor"), None)
        if anchor:
            _output_file(world, anchor["job"], anchor["name"], anchor["sha256"])
    conditions = {"workflow": t["name"], "keyframes": frames, "constants": params["constants"],
                  "segments": params.get("segments"), "storyboard": params.get("storyboard"),
                  "candidates": count, "character": character,
                  "anchor": anchor, "min_similarity": visual.load()["screen"]["min_similarity"],
                  "judge": judge["name"] if judge and params["constants"] else None}
    out = gen._admit(world, {}, t, runs, conditions)
    if conditions["judge"]:  # 모델 정의·지시문을 접수 때 고정한다(키는 담지 않는다)
        out["plan"] = {**out["plan"], "judge": judge,
                       "judge_system": (world.config.prompts_dir.parent / "still-review.md").read_text(encoding="utf-8")}
    return out


def review(candidates: dict[int, list[str]], sims: dict[str, float] | None, floor: float,
           missing: dict[str, list[str] | None] | None = None) -> list[dict]:
    """키프레임마다 고른 후보. 통과 = 얼굴 비교가 있으면 하한 이상, 내용 판정이 있으면 유지할 것이 다 보임([]).
    판정 없음(None)은 통과가 아니다. 통과한 것 중 가장 닮은 것(얼굴 비교 없으면 첫 것), 없으면 pick 없음·ok False.
    검사가 하나도 없으면 첫 후보를 고르고 ok None(미확인)."""
    out = []
    for i in sorted(candidates):
        names = candidates[i]
        if sims is None and missing is None:
            out.append({"index": i, "pick": names[0], "ok": None})
            continue
        good = [n for n in names if (sims is None or sims.get(n, 0.0) >= floor)
                and (missing is None or missing.get(n) == [])]
        best = (max(good, key=lambda n: sims[n]) if sims is not None else good[0]) if good else None
        out.append({"index": i, "pick": best, "ok": best is not None})
    return out


def run_stills(ctx) -> dict:
    world, c = ctx.world, ctx.job["conditions"]
    plan = gen._plan(ctx)
    comfy, sidecar = gen._clients(ctx)
    if sidecar is None:
        raise JobError("스틸샷에는 사이드카가 있는 세션이 필요합니다")
    try:
        if ctx.runtime.get("phase") != "review":
            generate_runs(ctx, plan, comfy, sidecar, lambda run: {"keyframe": run["keyframe"], "candidate": run["key"]})
            ctx.checkpoint(phase="review")
        stills = [o for o in ctx.job["outputs"] if "keyframe" in o]
        sims = None
        if c["anchor"]:
            files_dir = world.config.outputs_dir / ctx.id / "files"
            upload = [(files_dir / o["name"], o["name"]) for o in stills]
            a = c["anchor"]
            upload.append((_output_file(world, a["job"], a["name"], a["sha256"]), "anchor.png"))
            result, _ = _remote(ctx, sidecar, "visual_screen.py", {"images": [n for _, n in upload]}, upload,
                                world.config.outputs_dir / ctx.id / "review")
            faces = result["faces"]
            anchor_emb = (faces.get("anchor.png") or {}).get("emb")
            if not anchor_emb:
                raise JobError("대표 얼굴 그림에서 얼굴을 찾지 못했습니다.")
            sims = {o["name"]: round(visual.cosine(anchor_emb, faces[o["name"]]["emb"]), 4)
                    if (faces.get(o["name"]) or {}).get("emb") else 0.0 for o in stills}
    except BaseException:
        gen._cleanup_prompts(ctx, comfy)
        gen.stop_fetch(ctx)
        raise
    finally:
        comfy.close()
        sidecar.close()
    by_frame: dict[int, list[str]] = {}
    for o in stills:
        by_frame.setdefault(o["keyframe"], []).append(o["name"])
    missing = None
    if c.get("judge"):
        try:
            missing = judge_stills(ctx, by_frame)  # 세션 LLM이면 여기서 GPU를 LLM에 넘긴다(call_model)
        except BaseException:
            if ctx.job["plan"]["judge"].get("session"):
                gen.stop_fetch(ctx)  # 받던 LLM 묶음을 멈춘다(prompt.write와 같이)
            raise
    picks = review(by_frame, sims, c["min_similarity"], missing)
    keyframes = [{**p, "prompt": c["keyframes"][p["index"]],
                  "candidates": [{"name": n, "similarity": sims.get(n) if sims else None,
                                  **({"missing": missing.get(n)} if missing is not None else {})}
                                 for n in by_frame[p["index"]]]}
                 for p in picks]
    checked = sims is not None or missing is not None
    verdict = "unchecked" if not checked else "pass" if all(p["ok"] for p in picks) else "needs_review"
    result = {"keyframes": keyframes, "review": verdict, "prompt_review": "pass", "constants": c["constants"],
              "face_review": "on" if sims is not None else "off",
              "content_review": "on" if missing is not None else "off",
              "segments": c["segments"], "render": None}
    ctx.log(f"검수: {verdict} — " + ", ".join(f"#{p['index']} {'OK' if p['ok'] else '확인 필요' if p['ok'] is False else '미확인'}"
                                           for p in picks))
    ctx.checkpoint(review=result)  # 영상화 접수가 끝나기 전의 이 작업 결과를 읽을 수 있게
    if verdict == "pass" and c["segments"] is not None:
        render = world.submit("video.render", {"stills": ctx.id, "segments": c["segments"]},
                              ctx.job["created_by"])
        result["render"] = render["id"]
        ctx.log(f"자동 검수 통과 → 영상화 접수 {render['id']}")
    return result


# ---------- video.render ----------

def _segments(segments, frames: int, t: dict | None) -> list[dict]:
    if not t:
        raise JobError(f"키프레임 영상 워크플로가 없습니다: {DEFAULT_RENDER}")
    spec = t["params"][KEYFRAME_WORKFLOWS[t["name"]]["seconds"]]
    low, high = max(SECONDS[0], spec.get("min", SECONDS[0])), min(SECONDS[1], spec.get("max", SECONDS[1]))
    if not isinstance(segments, list) or len(segments) != frames - 1:
        raise JobError(f"segments는 키프레임 사이마다 하나, {frames - 1}개입니다.")
    out = []
    for i, s in enumerate(segments):
        if not isinstance(s, dict) or not isinstance(s.get("prompt"), str) or not s["prompt"].strip():
            raise JobError(f"구간 {i + 1}: 움직임(prompt)이 필요합니다.")
        sec = s.get("seconds", high)
        if isinstance(sec, bool) or not isinstance(sec, (int, float)) or not low <= sec <= high:
            raise JobError(f"구간 {i + 1}: seconds는 {low:g}~{high:g}초입니다 ({t['name']}의 범위와 3~5초가 겹치는 곳).")
        out.append({"prompt": s["prompt"], "seconds": float(sec)})
    return out


def validate_render(world, params, role):
    sid = params.get("stills")
    stills = world.jobs.get(sid) if isinstance(sid, str) else None
    # 자동 검수 통과 직후 stills 자신이 접수할 때는 아직 running이지만 검수 결과는 runtime에 있다.
    result = stills and (stills["result"] or (stills["runtime"].get("review") if stills["state"] == "running" else None))
    if not stills or stills["kind"] != "video.stills" or not result:
        raise JobError("stills는 성공한 video.stills 작업 id여야 합니다.")
    name = params.get("workflow", DEFAULT_RENDER)
    if name not in KEYFRAME_WORKFLOWS:
        raise JobError(f"첫·끝 프레임을 받는 워크플로만 됩니다: {sorted(KEYFRAME_WORKFLOWS)}")
    t = world.templates().get(name)
    if t and isinstance(params.get("values"), dict):
        t = for_values(t, params["values"])
    segments = _segments(params.get("segments"), len(result["keyframes"]), t)
    manual = params.get("picks") or {}
    if not isinstance(manual, dict):
        raise JobError("picks는 {키프레임 번호: 후보 이름}입니다.")
    outputs = {o["name"]: o for o in stills["outputs"] if "keyframe" in o}
    picks = []
    for k in result["keyframes"]:
        chosen = manual.get(str(k["index"]), k["pick"])
        if chosen is None:
            raise JobError(f"키프레임 {k['index']}이 자동 검수를 통과하지 못했습니다 — picks로 후보를 고르세요.")
        if chosen not in {c["name"] for c in k["candidates"]}:
            raise JobError(f"키프레임 {k['index']}의 후보가 아닙니다: {chosen}")
        picks.append({"index": k["index"], "name": chosen, "manual": str(k["index"]) in manual})
    refs = []
    for p in picks:  # 고른 스틸을 입력으로 등록한다 — 실행 때 SHA-256을 다시 대조한다
        path = _output_file(world, sid, p["name"], outputs[p["name"]]["sha256"])
        refs.append(world.save_input(path.read_bytes(), p["name"])["ref"])
    keys = KEYFRAME_WORKFLOWS[name]
    runs = []
    for i, seg in enumerate(segments):
        values = {**(params.get("values") or {}), "prompt": seg["prompt"], keys["seconds"]: seg["seconds"],
                  keys["first"]: refs[i], keys["last"]: refs[i + 1]}
        if "seed" in t["params"] and "seed" not in (params.get("values") or {}):
            values["seed"] = i
        runs.append({"key": f"seg{i:02d}", "values": gen._resolve(world, t, values), "segment": i})
    conditions = {"workflow": name, "stills": sid, "picks": picks, "segments": segments}
    return gen._admit(world, {}, t, runs, conditions)


def concat(paths: list[Path], dest: Path) -> None:
    """구간 영상을 다시 인코딩하지 않고 잇는다(같은 워크플로라 코덱이 같다).
    ponytail: 이웃 구간의 경계 프레임(같은 스틸)이 한 번 겹친다 — 거슬리면 앞 구간 끝 한 프레임을 자른다."""
    exe = shutil.which("ffmpeg")
    if not exe:
        raise JobError("PC에 ffmpeg가 없어 구간을 잇지 못했습니다. 구간 영상은 결과에 있습니다.")
    with tempfile.TemporaryDirectory(prefix="wm-concat-") as tmp:
        listing = Path(tmp) / "list.txt"
        listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in paths), encoding="utf-8")
        done = subprocess.run([exe, "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                               "-c", "copy", str(dest)], capture_output=True, text=True)
    if done.returncode != 0:
        raise JobError(f"ffmpeg 잇기 실패: {done.stderr.strip()[-500:]}")


def run_render(ctx) -> dict:
    world = ctx.world
    plan = gen._plan(ctx)
    comfy, sidecar = gen._clients(ctx)
    try:
        generate_runs(ctx, plan, comfy, sidecar, lambda run: {"segment": run["segment"]})
    except BaseException:
        gen._cleanup_prompts(ctx, comfy)
        gen.stop_fetch(ctx)
        raise
    finally:
        comfy.close()
        sidecar and sidecar.close()
    files = world.config.outputs_dir / ctx.id / "files"
    segments = sorted((o for o in ctx.job["outputs"] if "segment" in o), key=lambda o: o["segment"])
    videos = [o for o in segments if Path(o["name"]).suffix.lower() in (".mp4", ".webm", ".mov", ".mkv")]
    if len(videos) != len(plan["runs"]):
        raise JobError(f"구간마다 영상 하나가 필요한데 {len(videos)}/{len(plan['runs'])}개입니다.")
    final = files / f"video{Path(videos[0]['name']).suffix.lower()}"
    concat([files / o["name"] for o in videos], final)
    data = final.read_bytes()
    ctx.add_output({"name": final.name, "sha256": sha256_file(final), "bytes": len(data), "node": None,
                    "remote": None, "remote_sha256": None, "verified": False, "final": True})
    gen._write_manifest(ctx)
    return {"video": final.name, "segments": [o["name"] for o in videos],
            "seconds": sum(s["seconds"] for s in ctx.job["conditions"]["segments"])}


# ---------- video.storyboard (장면 목록 쓰기 — LLM) ----------

STORYBOARD_TRIES = 2  # 검수에 걸리면 걸린 이유를 붙여 한 번 더 쓰게 한다


def validate_storyboard(world, params, role):
    from .prompt import MAX_NOTE, models, unavailable
    m = next((x for x in models(world) if x["name"] == params.get("model")), None)
    if not m:
        raise JobError(f"모델 없음: {params.get('model')!r} (가능: {[x['name'] for x in models(world)]})")
    why = unavailable(world, m)
    if why:
        raise JobError(why)
    idea = params.get("idea")
    if not isinstance(idea, str) or not idea.strip() or len(idea) > MAX_NOTE:
        raise JobError(f"idea는 1~{MAX_NOTE}자의 글입니다.")
    n = params.get("keyframes", 4)
    if type(n) is not int or not 2 <= n <= MAX_KEYFRAMES:
        raise JobError(f"keyframes는 2~{MAX_KEYFRAMES}개입니다.")
    t = world.templates().get(DEFAULT_RENDER)
    seconds = params.get("seconds", 5)
    _segments([{"prompt": "check", "seconds": seconds}], 2, t)  # 길이 범위만 확인
    character = None
    if "character" in params:
        pack = params["character"]
        with world.packs.lock:
            view = world.packs.get(pack)
            if view["stages"]["S2"] != "확정":
                raise JobError("장면 목록에는 캐릭터의 확정된 정본(S2)이 필요합니다.")
            canon = world.packs.read(pack, "canon.md")[0].decode("utf-8")
        try:
            character = {"pack": pack, "name": view["name"], "appearance": visual.appearance(canon)}
        except ValueError as e:
            raise JobError(str(e)) from None
    brief = {"idea": idea, "keyframes": n, "seconds": seconds, "character": character}
    system = (world.config.prompts_dir.parent / "storyboard.md").read_text(encoding="utf-8")
    return {"conditions": {"keyframes": n, "seconds": seconds, "character": params.get("character")},
            "plan": {"model": m, "system": system, "brief": brief}}


def parse_storyboard(text: str) -> dict:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("JSON 객체가 없습니다")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON 객체가 아닙니다")
    return data


def run_storyboard(ctx) -> dict:
    from .factory import emit
    from .prompt import call_model, uses_session
    plan, c = ctx.job["plan"], ctx.job["conditions"]
    t = ctx.world.templates().get(DEFAULT_RENDER)
    user = "Brief:\n" + json.dumps(plan["brief"], ensure_ascii=False, indent=2)
    problems: list[str] = []
    try:
        for attempt in range(1, STORYBOARD_TRIES + 1):
            text = call_model(ctx, plan["model"], plan["system"], user)
            emit(ctx, f"attempt-{attempt}.txt", text.encode("utf-8"))
            try:
                sb = parse_storyboard(text)
            except ValueError as e:
                problems = [f"JSON으로 읽을 수 없음: {e}"]
            else:
                problems = review_prompts(sb.get("constants"), sb.get("keyframes"), sb.get("segments"), t)
                if isinstance(sb.get("keyframes"), list) and len(sb["keyframes"]) != c["keyframes"]:
                    problems.append(f"키프레임이 {len(sb['keyframes'])}개 — {c['keyframes']}개여야 합니다")
            if not problems:
                break
            ctx.log(f"{attempt}번째 장면 목록 검수 실패: " + "; ".join(problems))
            user += ("\n\nYour previous answer failed the review:\n- " + "\n- ".join(problems)
                     + "\nReturn the corrected JSON only.")
        else:
            raise JobError(f"장면 목록이 {STORYBOARD_TRIES}번 모두 프롬프트 검수에 걸렸습니다: " + "; ".join(problems))
    except BaseException:
        if uses_session(ctx.job):
            gen.stop_fetch(ctx)
        raise
    segments = [{"prompt": s["prompt"], "seconds": float(s.get("seconds", c["seconds"]))} for s in sb["segments"]]
    result = {"constants": sb["constants"], "keyframes": sb["keyframes"], "segments": segments,
              "character": c["character"], "attempts": attempt, "model": plan["model"]["name"]}
    emit(ctx, "storyboard.json", json.dumps(result, ensure_ascii=False, indent=2).encode("utf-8"))
    ctx.log(f"장면 목록 {len(sb['keyframes'])}장면 · 유지할 것 {len(sb['constants'])}개 · {attempt}번째에 검수 통과")
    return result
