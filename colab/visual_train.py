"""Colab 작업 칸: 레퍼런스로 정체성 LoRA를 학습하고, 체크포인트마다 샘플의 앵커 유사도를 잰다.

    python visual_train.py <작업 폴더>/job.json

job: {trainer, trainer_ref, steps, config, name?, images: [{name, caption, anchor, weight?}]}
- config는 PC(world_maker.visual.trainer_config)가 공통·모델 프로필·실행 변수로 만든 학습 도구 설정이다.
  여기서는 원격 경로 자리표시 {dataset} {output}만 채운다. name은 config의 이름(기본 identity)이다.
- anchor 그림이 없으면 얼굴 유사도를 재지 않는다 — scores는 빈 객체이고 샘플·체크포인트만 돌려준다.
- 결과: ckpt-<step>.safetensors, sample-<step>-<i>.<ext>, results.json
  {"scores": {step: 평균 앵커 유사도}, "checkpoints": {step: 파일 정보}, "samples": {step: [이름]}}.
  고르는 일은 PC가 한다.
ponytail: 학습 도구는 ai-toolkit 하나. 다른 도구는 TRAINERS에 (설치, 실행, 결과 찾기, 그림 놓기)를 더한다.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from visual_screen import embedder, file_info, finish, write_json

AITK = Path("/content/ai-toolkit")


def fill(value, slots):
    if isinstance(value, str):
        if value in slots:
            return slots[value]
        for key, slot in slots.items():
            value = value.replace(key, str(slot))
        return value
    if isinstance(value, list):
        return [fill(v, slots) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, slots) for k, v in value.items()}
    return value


# ai-toolkit이 고정한 버전 중 Colab 파이썬에 휠이 없어 소스 빌드로 죽는 것 — Colab에 깔린 것을 쓴다.
# ponytail: 이름 목록. 새 파이썬에서 또 걸리면 여기에 더한다.
RELAX = ("scipy", "matplotlib")


def relax_pins(text):
    return re.sub(rf"(?im)^({'|'.join(RELAX)})\s*==.*$", r"\1", text)


def aitk_install(ref):
    done = AITK / ".wm-installed"  # run.py만 보면 pip가 실패한 런타임에서 설치를 건너뛴다
    if done.exists():
        return
    if not (AITK / "run.py").exists():
        subprocess.run(["git", "clone", "https://github.com/ostris/ai-toolkit", str(AITK)], check=True)
        subprocess.run(["git", "-C", str(AITK), "checkout", ref], check=True)
        subprocess.run(["git", "-C", str(AITK), "submodule", "update", "--init", "--recursive"], check=True)
    for name in ("requirements.txt", "requirements_base.txt"):
        path = AITK / name
        if path.exists():
            path.write_text(relax_pins(path.read_text()))
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(AITK / "requirements.txt")],
                       capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"pip install 실패 (exit {r.returncode}): {(r.stdout + r.stderr)[-1500:]}")
    done.write_text(ref)


def aitk_run(config, root):
    import yaml  # ai-toolkit 요구 패키지
    path = root / "train.yaml"
    path.write_text(yaml.safe_dump(config, allow_unicode=True), encoding="utf-8")
    with open(root / "trainer.log", "ab") as log:
        subprocess.run([sys.executable, "run.py", str(path)], cwd=AITK, stdout=log, stderr=subprocess.STDOUT, check=True)


def aitk_outputs(out, name, steps):
    """(step → 체크포인트, step → [샘플]). 마지막 저장은 스텝 번호 없이 <name>.safetensors다."""
    folder = out / name
    ckpts = {}
    for p in folder.glob("*.safetensors"):
        m = re.search(r"_(\d+)\.safetensors$", p.name)
        ckpts[int(m.group(1)) if m else steps] = p
    samples = {}
    for p in sorted((folder / "samples").glob("*")):
        m = re.search(r"_(\d{6,})_(\d+)\.(jpg|jpeg|png|webp)$", p.name)
        if m:
            samples.setdefault(int(m.group(1)), []).append(p)
    return ckpts, samples


def aitk_place(config, images, root, dataset):
    """그림을 (강도, 해상도) 묶음 폴더에 나눈다 — 강도는 loss_multiplier, 해상도는 짧은 변을 넘지 않는 가장 큰 것.
    작은 조각을 큰 해상도로 키우면 피부결이 뭉개진 채로 배워 그래픽처럼 된다. 가장 작은 해상도보다 작으면 그것을 쓴다."""
    from PIL import Image
    process = config["config"]["process"][0]
    base = process["datasets"][0]
    sizes = base["resolution"] if isinstance(base["resolution"], list) else [base["resolution"]]
    groups = {}
    for image in images:
        with Image.open(root / image["name"]) as im:
            side = min(im.size)
        fit = max((r for r in sizes if r <= side), default=min(sizes))
        groups.setdefault((float(image.get("weight", 1)), fit), []).append(image)
    sets = []
    for i, ((weight, fit), members) in enumerate(groups.items()):
        folder = dataset / f"set{i}"
        folder.mkdir(parents=True, exist_ok=True)
        for image in members:
            shutil.copyfile(root / image["name"], folder / image["name"])
            (folder / (Path(image["name"]).stem + ".txt")).write_text(image["caption"], encoding="utf-8")
        sets.append({**base, "folder_path": str(folder), "resolution": [fit], "loss_multiplier": weight})
    return {**config, "config": {**config["config"], "process": [{**process, "datasets": sets}, *config["config"]["process"][1:]]}}


TRAINERS = {"ai-toolkit": (aitk_install, aitk_run, aitk_outputs, aitk_place)}


def main(job_path):
    root = Path(job_path).parent
    phase = "load"
    try:
        job = json.loads(Path(job_path).read_text(encoding="utf-8"))
        install, run, outputs, place = TRAINERS[job["trainer"]]
        dataset, out = root / "dataset", root / "out"
        config = place(job["config"], job["images"], root, dataset)
        phase = "install"
        install(job["trainer_ref"])
        phase = "train"
        run(fill(config, {"{dataset}": str(dataset), "{output}": str(out)}), root)
        phase = "score"
        ckpts, samples = outputs(out, job.get("name", "identity"), job["steps"])
        if not ckpts:
            raise RuntimeError("학습이 체크포인트를 남기지 않았습니다")
        anchor = next((i["name"] for i in job["images"] if i.get("anchor")), None)
        embed = embedder() if anchor else None
        anchor_emb = embed(root / anchor)["emb"] if anchor else None
        if anchor and anchor_emb is None:
            raise RuntimeError("앵커 그림에서 얼굴을 찾지 못했습니다")
        scores, infos, names, extra = {}, {}, {}, []
        for step, path in sorted(ckpts.items()):
            sims = []
            for i, sample in enumerate(samples.get(step, [])):
                if anchor:
                    emb = embed(sample)["emb"]
                    sims.append(sum(a * b for a, b in zip(anchor_emb, emb)) if emb else 0.0)
                name = f"sample-{step}-{i}{sample.suffix}"
                shutil.copyfile(sample, root / name)
                names.setdefault(str(step), []).append(name)
                extra.append(name)
            if anchor:
                scores[str(step)] = round(sum(sims) / len(sims), 4) if sims else 0.0
            target = root / f"ckpt-{step}.safetensors"
            shutil.move(str(path), target)  # 디스크를 두 배로 쓰지 않게 옮긴다
            infos[str(step)] = file_info(target)
            extra.append(target.name)
        finish(root, {"scores": scores, "checkpoints": infos, "samples": names}, extra)
    except Exception as error:
        write_json(root / "error.json", {"phase": phase, "error": f"{type(error).__name__}: {error}"})
        raise SystemExit(1)


if __name__ == "__main__":
    main(sys.argv[1])
