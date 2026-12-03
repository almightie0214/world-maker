"""gen.image / gen.ab — ComfyUI 로 이미지 생성.

흐름: 입력 준비(SHA-256 대조 후 업로드) → 그래프 렌더 → /prompt 큐 → 완료 대기
→ 결과 파일 회수 + 로컬 SHA-256 + (사이드카가 있으면) 원격 SHA-256 대조 → 매니페스트.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from .. import colabcli
from ..core import Cancelled, JobError, World, sha256_file
from ..files import atomic_write
from ..remote import DISCONNECTED, ComfyClient, RemoteError, SidecarClient
from ..workflows import TemplateError, for_values, render, resolve_values, template_digest
from ..worker import sleep_interval

MAX_ARMS = 16
# 결과 파일의 로컬 이름은 앱이 만든다 (그날 전체 결과 통틀어 오르는 일련번호 + 확장자).
# 이름이 곧 식별자다 — 같은 날에 만든 결과는 작업·세션이 달라도 번호가 겹치지 않는다.
# 원격 이름은 메타데이터로만 남는다 — 원격 값이 로컬 경로·이름이 되는 길 자체를 두지 않는다
# (경로 탈출, 대소문자 충돌, 예약 이름 문제의 원인).
OUTPUT_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4", ".webm", ".mp3", ".wav", ".flac"}
_SERIAL_NAME = re.compile(r"([0-9]{4})-([0-9]+)\.[a-z0-9]+\Z")
_SERIAL_LOCK = threading.Lock()


def _local_name(prefix: str, day: str, serial: int, remote_filename: str) -> str:
    ext = Path(remote_filename).suffix.lower() if isinstance(remote_filename, str) else ""
    return f"{prefix}{day}-{serial:03d}{ext if ext in OUTPUT_EXT else '.bin'}"


def _day_max_serial(outputs_dir: Path, day: str) -> int:
    """오늘(day=MMDD) 디스크에 남아 있는 결과 이름의 최대 일련번호. 없으면 0."""
    best = 0
    if outputs_dir.is_dir():
        for p in outputs_dir.rglob("*"):
            m = _SERIAL_NAME.fullmatch(p.name)
            if m and m.group(1) == day:
                best = max(best, int(m.group(2)))
    return best


def next_serial(outputs_dir: Path, day: str) -> int:
    """파일을 회수하기 전에 그날의 다음 번호를 대장에 예약한다."""
    with _SERIAL_LOCK:
        path = outputs_dir / "serial.json"
        ledger = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        serial = max(ledger.get(day, 0), _day_max_serial(outputs_dir, day)) + 1
        ledger[day] = serial
        atomic_write(path, json.dumps(ledger, ensure_ascii=False, indent=2).encode("utf-8"))
        return serial


def remember_serial(outputs_dir: Path, name: str) -> None:
    """파일을 지우기 전에 이름의 번호를 대장에 남긴다 (A/B 하위 경로도 포함)."""
    match = _SERIAL_NAME.fullmatch(Path(name).name)
    if not match:
        return
    day, serial = match.group(1), int(match.group(2))
    with _SERIAL_LOCK:
        path = outputs_dir / "serial.json"
        ledger = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        ledger[day] = max(ledger.get(day, 0), serial)
        atomic_write(path, json.dumps(ledger, ensure_ascii=False, indent=2).encode("utf-8"))


# ---------- 접수 검증 ----------

def _template(world: World, params: dict) -> dict:
    if "graph" in params:
        if "workflow" in params:
            raise JobError("workflow 와 graph 중 하나만 주세요.")
        graph = params["graph"]
        if not graph or not all(isinstance(n, dict) and isinstance(n.get("inputs", {}), dict)
                                for n in graph.values()):
            raise JobError("graph 는 ComfyUI API 형식 그래프(객체)여야 합니다.")
        # 그래프 직접 지정(사용자만)은 입력을 앱이 알 수 없으므로, 입력 검증이 안 됐다고 결과에 남긴다.
        return {"name": "(raw graph)", "params": {}, "graph": graph, "inputs_verified": False}
    name = params.get("workflow")
    templates = world.templates()
    if name not in templates:
        raise JobError(f"워크플로 없음: {name!r} (가능: {sorted(templates)})")
    # repeat 칸은 요청이 쓰는 번호까지 늘린다(값의 키와 A/B 축). 늘린 템플릿이 계획에 고정된다.
    values = params.get("values") if isinstance(params.get("values"), dict) else {}
    try:
        return for_values(templates[name], [*values, params.get("axis")])
    except TemplateError as e:
        raise JobError(str(e)) from None


def _resolve(world: World, t: dict, values: dict) -> dict:
    try:
        resolved = resolve_values(t, values)
    except TemplateError as e:
        raise JobError(str(e)) from None
    for pname, spec in t["params"].items():
        v = resolved.get(pname)
        if v is None:
            continue
        if spec["type"] == "image":
            world.input_path(v)
        elif spec["type"] == "lora":
            listed = {m["dest"] for b in colabcli.load_models().values() for m in b.get("files", [])}
            if "loras/" + v in listed or v in {d[6:] for d in listed if d.startswith("loras/")}:
                raise JobError(f"LoKr {v!r} 는 목록의 loras 파일과 같은 이름입니다. PC 파일과 목록 파일은 한 길로만 씁니다.")
            world.lora_path(v)
    try:
        render(t, resolved, {})
    except TemplateError as e:
        raise JobError(str(e)) from None
    return resolved


def _prompt_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _admit(world: World, params: dict, t: dict, runs: list[dict], conditions: dict | None) -> dict:
    """접수 시점에 정한 실행 계획. 실행은 이 계획만 본다 — 접수 뒤 템플릿이나 LoKr 파일이 디스크에서
    바뀌어도 기록된 조건과 다른 것이 돌지 않는다 (바뀐 LoKr 는 실행 때 실패로 드러난다).

    plan (내부): 템플릿 스냅샷 + 실행마다의 값 + LoKr SHA-256
    conditions (공개): 비교·복제용 고정 조건 + 템플릿 SHA-256 + LoKr SHA-256
    """
    if "prompt_job" in params:
        if "graph" in params:
            raise JobError("prompt_job 은 graph 직접 지정과 함께 줄 수 없습니다.")
        if "prompt" not in t["params"]:
            raise JobError("prompt_job 은 prompt 파라미터가 있는 워크플로에만 쓸 수 있습니다.")
        jid = params["prompt_job"]
        if not isinstance(jid, str) or not jid:
            raise JobError("prompt_job 은 작업 id 문자열이어야 합니다.")
        source = world.jobs.get(jid)  # 저장소가 돌려준 사본을 접수 조건에 고정한다 (보관 여부 무관).
        if (not source or source["kind"] != "prompt.write" or source["state"] != "succeeded"
                or not (source.get("conditions") or {}).get("references")):
            raise JobError("prompt_job 은 레퍼런스를 쓴 성공한 prompt.write 작업이어야 합니다.")
        original = _prompt_text(source["result"]["text"])
        edited = not any(isinstance(run["values"].get("prompt"), str)
                         and _prompt_text(run["values"]["prompt"]) == original for run in runs)
        conditions = {**conditions, "prompt_job": jid,
                      "references": source["conditions"]["references"], "prompt_edited": edited}
    files = {}
    for run in runs:
        for pname, spec in t["params"].items():
            v = run["values"].get(pname)
            if spec["type"] == "lora" and v is not None:
                files[v] = world.lora_sha(world.lora_path(v))
    tsha = template_digest(t)
    if conditions is not None:
        # 어떤 파라미터가 파일을 가리키는지는 템플릿 타입이 정한다 — 보는 쪽이 값 문자열로 짐작하지 않게
        file_params = sorted(k for k, sp in t["params"].items() if sp["type"] == "lora")
        conditions = {**conditions, "template_sha256": tsha, "files": files, "file_params": file_params}
    return {"conditions": conditions, "plan": {"template": t, "runs": runs, "files": files}}


def prepare(world: World, params: dict) -> None:
    """접수 잠금 밖에서 미리 할 무거운 일: 참조된 LoKr 파일 해시(캐시를 채운다). 잠금 안의 검증은 캐시를 쓴다."""
    vals = params.get("values") if isinstance(params.get("values"), dict) else {}
    arms = params.get("arms") if isinstance(params.get("arms"), list) else []
    for v in [*vals.values(), *arms]:
        if isinstance(v, str):
            try:
                world.lora_sha(world.lora_path(v))
            except (JobError, OSError):
                pass  # LoKr 가 아니거나 없는 이름 — 판단은 잠금 안의 검증이 한다


def _character(world: World, params: dict) -> tuple[dict, dict | None]:
    from .visual import character_params  # visual이 gen을 쓰므로 여기서 늦게 읽는다
    return character_params(world, params)


def validate_image(world: World, params: dict, role: str) -> dict:
    """검증하고 실행 계획·고정 조건을 돌려준다 (그래프 직접 지정은 앱이 조건을 알 수 없어 conditions=None)."""
    params, character = _character(world, params)
    t = _template(world, params)
    values = _resolve(world, t, params.get("values") or {})
    conditions = None if "graph" in params else {"workflow": t["name"], "values": values}
    if character:
        conditions["character"] = character
    return _admit(world, params, t, [{"key": "main", "values": values}], conditions)


def validate_ab(world: World, params: dict, role: str) -> dict:
    params, character = _character(world, params)
    t = _template(world, params)
    axis, arms = params.get("axis"), params.get("arms")
    if axis not in t["params"]:
        raise JobError(f"axis 는 워크플로 파라미터 중 하나: {sorted(t['params'])}")
    if not 2 <= len(arms or []) <= MAX_ARMS:
        raise JobError(f"arms 는 값 2~{MAX_ARMS}개의 목록")
    base = params.get("values") or {}
    if axis in base:
        raise JobError(f"values 에 축 파라미터 {axis} 를 넣지 마세요 (arms 로만 바꿉니다).")
    resolved = [_resolve(world, t, {**base, axis: v}) for v in arms]
    runs = [{"key": f"arm{i}", "values": r, "arm": i, "value": r[axis]} for i, r in enumerate(resolved)]
    conditions = None if "graph" in params else {
        "workflow": t["name"], "fixed": {k: v for k, v in resolved[0].items() if k != axis},
        "axis": axis, "arms": [r[axis] for r in resolved]}
    if character:
        conditions["character"] = character
    return _admit(world, params, t, runs, conditions)


# ---------- 실행 ----------

def _prepare_inputs(ctx, t: dict, values: dict, comfy: ComfyClient,
                    sidecar: SidecarClient | None) -> dict:
    """image/lora 파라미터를 Colab 쪽에 올리고 원격 이름을 돌려준다."""
    world, remote = ctx.world, {}
    for pname, spec in t["params"].items():
        v = values.get(pname)
        if v is None or spec["type"] not in ("image", "lora"):
            continue
        ctx.check_cancel()
        if spec["type"] == "image":
            path = world.input_path(v)
            want = v[len("input:"):]
            got = sha256_file(path)
            if got != want:  # 입력 대체는 최악의 실패로 취급한다
                raise JobError(f"입력 SHA-256 불일치 ({pname}): 참조 {want[:12]} ≠ 파일 {got[:12]}")
            rname = f"wm_{want[:16]}{path.suffix}"
            rname = comfy.upload_image(path, rname)
            entry = {"key": f"{pname}:{want}", "param": pname, "ref": v, "sha256": want,
                     "bytes": path.stat().st_size, "remote_name": rname, "remote_verified": False}
            if sidecar:
                r = sidecar.sha256("input", rname)
                if not r or r["sha256"] != want:
                    raise JobError(f"업로드한 입력의 원격 SHA-256 불일치 ({pname})")
                entry["remote_verified"] = True
            ctx.log(f"입력 {pname}: {rname} sha256={want[:12]}… "
                    + ("원격 대조 OK" if entry["remote_verified"] else "원격 대조 생략(사이드카 없음)"))
            ctx.add_input(entry)
            remote[pname] = rname
        else:
            path = world.lora_path(v)
            sha = world.lora_sha(path)
            planned = ctx.job["plan"]["files"].get(v)
            if sha != planned:  # 접수 뒤 같은 이름의 파일이 바뀌었다 — 다른 조건으로 조용히 돌리지 않는다
                raise JobError(f"LoKr {v} 가 접수 뒤 바뀌었습니다 (접수 {str(planned)[:12]}… ≠ 지금 {sha[:12]}…). "
                               "조건 복제로 다시 접수하세요.")
            entry = {"key": f"{pname}:{sha}", "param": pname, "name": v, "sha256": sha,
                     "bytes": path.stat().st_size, "remote_verified": False}
            if sidecar:
                r = sidecar.sha256("loras", v)
                if r and r["sha256"] == sha:
                    ctx.log(f"LoKr {v}: 원격에 같은 파일 있음 (sha256={sha[:12]}…)")
                else:
                    ctx.log(f"LoKr {v}: 업로드 중 ({path.stat().st_size} bytes)")
                    if sidecar.upload_lora(path, v, sha) != sha:
                        raise JobError(f"LoKr 업로드 후 SHA-256 불일치: {v}")
                entry["remote_verified"] = True
            else:
                ctx.log(f"경고: 사이드카 없음 — Colab models/loras/{v} 가 같은 파일이라고 가정 (검증 안 됨)")
            ctx.add_input(entry)
            remote[pname] = v
    return remote


def _evt(ctx, event: str, **fields) -> None:
    """진단 이벤트 기록 (core.World.evt 가 실패를 전부 삼킨다)."""
    session = ctx.session or {}
    ctx.world.evt(event, job_id=ctx.id, session_id=session.get("id"), **fields)


def _run_prompt(ctx, key: str, graph: dict, comfy: ComfyClient) -> list[dict]:
    """그래프를 큐에 넣고 끝날 때까지 기다린다. prompt_id 는 체크포인트로 남겨 재개·취소 정리에 쓴다."""
    prompts = dict(ctx.runtime.get("prompts", {}))
    pid = prompts.get(key)
    if pid:
        ctx.log(f"[{key}] 기존 prompt {pid} 이어서 대기")
        _evt(ctx, "gen.prompt_queued", key=key, prompt_id=pid, resumed=True)
    else:
        pid = comfy.queue_prompt(graph, client_id=ctx.id)
        prompts[key] = pid
        ctx.checkpoint(prompts=prompts)
        ctx.log(f"[{key}] 큐 등록: prompt {pid}")
        _evt(ctx, "gen.prompt_queued", key=key, prompt_id=pid, resumed=False)
    watch = ctx.world.comfy_watch(comfy, ctx.id)
    try:
        return _await_prompt(ctx, key, pid, comfy, watch)
    finally:
        if watch:
            watch.close()


def _await_prompt(ctx, key: str, pid: str, comfy: ComfyClient, watch) -> list[dict]:
    """끝났는지는 언제나 /history 가 정한다. 알림(watch)은 다시 볼 때를 앞당길 뿐이다."""
    missing = 0
    while True:
        ctx.check_cancel()
        if watch:
            watch.changed.clear()  # 확인 전에 지워야 확인과 대기 사이에 온 알림을 놓치지 않는다
        try:
            st = comfy.prompt_state(pid)
        except RemoteError as e:
            # 2026-11-22 VIDEO 2 가 여기서 죽었다 — 실패 원문을 그대로 남겨야
            # 다음에 런타임 소실인지 ComfyUI 만의 문제인지 가릴 수 있다.
            _evt(ctx, "gen.poll_failed", key=key, prompt_id=pid, error=str(e))
            raise
        if st and st.error:
            _evt(ctx, "gen.prompt_error", key=key, prompt_id=pid, error=st.error)
            raise JobError(f"[{key}] ComfyUI 실행 오류: {st.error}")
        if st and st.done:
            _evt(ctx, "gen.prompt_done", key=key, prompt_id=pid, outputs=len(st.outputs))
            return st.outputs
        if st is None:
            try:
                running, pending = comfy.queue_ids()
            except RemoteError as e:
                _evt(ctx, "gen.poll_failed", key=key, prompt_id=pid, error=str(e), where="queue")
                raise
            missing = 0 if pid in running + pending else missing + 1
            if missing >= 3:
                _evt(ctx, "gen.prompt_missing", key=key, prompt_id=pid, missing=missing)
                raise JobError(f"[{key}] ComfyUI 큐와 기록에서 prompt {pid} 가 사라짐 "
                               "(런타임 재시작 가능성)")
        if watch and watch.alive and not ctx.world.events.closed:
            if ctx.wait_cancel(ctx.world.comfy_safety, until=watch.changed):
                raise Cancelled()
        else:
            sleep_interval(ctx, ctx.world.poll_interval)


def _cleanup_prompts(ctx, comfy: ComfyClient) -> None:
    """성공하지 못하고 끝나는 작업(실패·취소 모두)이 큐에 넣었던 모든 prompt 를 원격 큐에서 지운다.
    작업 기록 기준이라 어디서·왜 끝났든 같다. 최선 노력: 단계마다 따로 시도하고, 실패해도 결과는 그대로."""
    pids = list(ctx.runtime.get("prompts", {}).values())
    if not pids:
        return
    for pid in pids:
        try:
            comfy.delete_from_queue(pid)
        except RemoteError as e:
            ctx.log(f"원격 큐에서 {pid} 삭제 실패: {e}")
    try:
        running, _ = comfy.queue_ids()
        if any(pid in running for pid in pids):
            comfy.interrupt()
    except RemoteError as e:
        ctx.log(f"원격 실행 중단 확인 실패: {e}")
    ctx.log(f"원격 큐 정리 시도: prompt {len(pids)}개")


def _collect(ctx, outputs: list[dict], comfy: ComfyClient, sidecar: SidecarClient | None,
             prefix: str = "", meta: dict | None = None) -> list[str]:
    """결과 파일 회수. 로컬 SHA-256 을 계산하고 사이드카가 있으면 원격 값과 대조한다."""
    files_dir = ctx.world.config.outputs_dir / ctx.id / "files"
    names = []
    # 일련번호는 대장과 디스크의 최대값에서 이어받아 파일보다 먼저 남긴다.
    day = datetime.now().strftime("%m%d")
    for item in outputs:
        fname, sub, node = item["filename"], item["subfolder"], item["node"]
        remote = "/".join(p for p in (sub, fname) if p)
        done = next((o for o in ctx.job["outputs"] if o["remote"] == remote and o["node"] == node), None)
        if done:  # 재개: 이미 회수한 파일
            names.append(done["name"])
            continue
        ctx.check_cancel()
        # 번호는 그날 전체에서 다음 번호, 이 작업에 이미 있는 이름은 건너뛴다 — 결과 이름은 그날 안에서 유일하다
        taken = {o["name"] for o in ctx.job["outputs"]}
        serial = next_serial(ctx.world.config.outputs_dir, day)
        while (name := _local_name(prefix, day, serial, fname)) in taken:
            serial = next_serial(ctx.world.config.outputs_dir, day)
        data = comfy.view(fname, sub, "output")
        atomic_write(files_dir / name, data)
        sha = hashlib.sha256(data).hexdigest()
        entry = {"name": name, "sha256": sha, "bytes": len(data), "node": node,
                 "remote": remote, "remote_sha256": None, "verified": False, **(meta or {})}
        if sidecar:
            r = sidecar.sha256("output", remote)
            if not r:
                raise JobError(f"원격 결과 파일을 찾을 수 없음: {remote}")
            entry["remote_sha256"] = r["sha256"]
            if r["sha256"] != sha or r["bytes"] != len(data):
                raise JobError(f"결과 회수 검증 실패: {name} 로컬 {sha[:12]} ≠ 원격 {r['sha256'][:12]}")
            entry["verified"] = True
        ctx.add_output(entry)
        names.append(name)
        ctx.log(f"회수: {name} ← {remote} sha256={sha[:12]}… "
                + ("원격 대조 OK" if entry["verified"] else "원격 대조 생략(사이드카 없음)"))
    return names


def _write_manifest(ctx, inputs_verified: bool = True) -> None:
    job = ctx.job
    # 매니페스트만으로 재현·감사가 되도록: 접수 시점 조건(템플릿·파일 SHA-256 포함)과 어디서 돌았는지까지
    manifest = {"job": job["id"], "kind": job["kind"], "created_by": job["created_by"],
                "session_id": job.get("session_id"), "params": job["params"],
                "conditions": job.get("conditions"),
                "inputs": job["inputs"], "outputs": job["outputs"],
                "inputs_verified": inputs_verified}
    # 결과 파일(files/)과 다른 이름공간에 쓴다
    atomic_write(ctx.world.config.outputs_dir / ctx.id / "manifest.json",
                 json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))


def _clients(ctx):
    return ctx.world.comfy(ctx.session), ctx.world.sidecar(ctx.session)


MODEL_TIMEOUT = 3600
# 받는 동안 사이드카 상태를 이만큼 연속으로 못 읽어야 실패한다. 11/23: 사이드카는 살아 있었는데
# tailnet 한 번 흔들림(ConnectError 1회)으로 모델 받기가 통째로 실패했다. 120초는 GPU 넘기기 기한과 같은 시작값.
STATUS_GRACE = 120.0


def handoff(ctx, for_: str) -> None:
    sidecar = ctx.world.sidecar(ctx.session)
    if not sidecar:
        raise JobError("GPU 넘기기에 필요한 사이드카가 없습니다")
    ctx.check_cancel()
    result = sidecar.gpu(for_)
    if result.get("error"):
        raise JobError(f"GPU 넘기기 실패: {result['error']}")
    ctx.check_cancel()


def stop_fetch(ctx) -> None:
    try:
        sidecar = ctx.world.sidecar(ctx.session)
        if sidecar:
            sidecar.fetch_models([])
    except Exception as e:
        ctx.log(f"모델 받기 중단 요청 실패: {e}")


def ensure_models(ctx, items: list[dict]) -> None:
    """있는 항목까지 전체 목록을 보내 사용 시각과 다운로드 소유권을 갱신한다."""
    sidecar = ctx.world.sidecar(ctx.session)
    if not sidecar:
        raise JobError("모델 갖추기에 필요한 사이드카가 없습니다")
    try:
        ctx.check_cancel()
        sidecar.fetch_models(items)
        deadline = time.monotonic() + MODEL_TIMEOUT
        lost = None  # 상태를 처음 못 읽은 시각. 한 번 읽으면 지운다.
        while True:
            ctx.check_cancel()
            try:
                state = sidecar.status()
            except RemoteError as e:
                lost = lost or time.monotonic()
                if time.monotonic() - lost >= STATUS_GRACE:
                    raise JobError(f"사이드카 상태를 {STATUS_GRACE:g}초 동안 읽지 못했습니다: {e}",
                                   code=DISCONNECTED) from e
                ctx.log(f"사이드카 상태 읽기 실패 — 다시 봅니다: {e}")
                sleep_interval(ctx, max(ctx.world.poll_interval, 1.0))
                continue
            lost = None
            files, llms = set(state.get("models", [])), set(state.get("llms", []))
            missing = [m.get("dest") or "llm/" + m["llm"] for m in items
                       if (m["dest"] not in files if "dest" in m else m["llm"] not in llms)]
            errors = state.get("fetch_errors", {})
            failed = [(key, errors[key]) for key in missing if key in errors]
            if failed:
                raise JobError("모델 받기 실패: " + "; ".join(f"{k}: {v}" for k, v in failed))
            if not missing:
                return
            if time.monotonic() >= deadline:
                raise JobError("모델 받기 1시간 기한 초과: " + ", ".join(missing))
            sleep_interval(ctx, ctx.world.poll_interval)
    except BaseException:
        stop_fetch(ctx)
        raise


def graph_models(plan: dict) -> list[dict]:
    """모든 팔을 렌더한 그래프의 문자열 값과 목록 파일 이름의 정확한 교집합."""
    used = set()

    def walk(value):
        if isinstance(value, str):
            used.add(value)
        elif isinstance(value, dict):
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    t = plan["template"]
    for run in plan["runs"]:
        remote = {k: v for k, v in run["values"].items()
                  if t["params"][k]["type"] in ("image", "lora") and v is not None}
        walk(render(t, run["values"], remote))
    items = {}
    for bundle in colabcli.load_models().values():
        for item in bundle.get("files", []):
            if item["dest"].split("/", 1)[-1] in used:
                items[item["dest"]] = item
    return list(items.values())


def _plan(ctx) -> dict:
    plan = ctx.job.get("plan")
    if not plan:
        raise JobError("실행 계획이 없는 작업입니다 (이전 버전에서 접수됨). 조건 복제로 다시 접수하세요.")
    return plan


def run_image(ctx) -> dict:
    comfy, sidecar = _clients(ctx)
    try:  # 작업의 모든 단계가 이 안에 있다 — 어디서 끝나든 아래 정리가 돈다
        plan = _plan(ctx)
        t, values = plan["template"], plan["runs"][0]["values"]
        handoff(ctx, "comfy")
        ensure_models(ctx, graph_models(plan))
        remote = _prepare_inputs(ctx, t, values, comfy, sidecar)
        outputs = _run_prompt(ctx, "main", render(t, values, remote), comfy)
        names = _collect(ctx, outputs, comfy, sidecar)
        if not names:
            raise JobError("ComfyUI 가 결과 이미지를 내지 않았습니다 (SaveImage 노드 확인).")
        _write_manifest(ctx, t.get("inputs_verified", True))
    except BaseException:  # 성공 외의 모든 끝(실패·취소)에서 원격에 남은 prompt 를 치운다
        _cleanup_prompts(ctx, comfy)
        stop_fetch(ctx)
        raise
    finally:
        comfy.close()
        sidecar and sidecar.close()
    verified = t.get("inputs_verified", True)
    return {"workflow": t["name"], "values": values, "outputs": names, "inputs_verified": verified}


def _slug(v) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(v))[:40] or "v"


def run_ab(ctx) -> dict:
    comfy, sidecar = _clients(ctx)
    result_arms = []
    try:  # 작업의 모든 단계가 이 안에 있다 — 어디서 끝나든 아래 정리가 돈다
        plan = _plan(ctx)
        t, axis = plan["template"], ctx.params["axis"]
        handoff(ctx, "comfy")
        ensure_models(ctx, graph_models(plan))
        for run in plan["runs"]:
            i, values = run["arm"], run["values"]
            prefix = f"arm{i}-{_slug(run['value'])}/"
            done = ctx.runtime.get("arms_done", [])
            if i in done:
                names = [o["name"] for o in ctx.job["outputs"] if o.get("arm") == i]
            else:
                ctx.log(f"arm {i}: {axis}={run['value']!r}")
                remote = _prepare_inputs(ctx, t, values, comfy, sidecar)
                outputs = _run_prompt(ctx, run["key"], render(t, values, remote), comfy)
                names = _collect(ctx, outputs, comfy, sidecar, prefix,
                                 {"arm": i, "axis": axis, "value": run["value"]})
                ctx.checkpoint(arms_done=done + [i])
            result_arms.append({"index": i, "value": run["value"], "outputs": names})
        _write_manifest(ctx, t.get("inputs_verified", True))
    except BaseException:  # 성공 외의 모든 끝(실패·취소)에서 원격에 남은 prompt 를 치운다
        _cleanup_prompts(ctx, comfy)
        stop_fetch(ctx)
        raise
    finally:
        comfy.close()
        sidecar and sidecar.close()
    fixed = {k: v for k, v in plan["runs"][0]["values"].items() if k != axis}
    return {"workflow": t["name"], "axis": axis, "fixed": fixed, "arms": result_arms}
