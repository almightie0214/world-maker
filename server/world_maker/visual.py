"""작풍 프로필(colab/visual.json)과 S3·S4의 순수 판정 — 레퍼런스 프롬프트, 얼굴 선정, 체크포인트 선택.

원격(Colab)은 얼굴 임베딩과 학습만 하고, 무엇을 고를지는 전부 여기서 PC가 정한다.
"""
from __future__ import annotations

import itertools
import json
import math
import random
import re

from .colabcli import COLAB

STYLE_ID = re.compile(r"[a-z0-9][a-z0-9_-]*")
PANELS = ("face", "medium", "full")


def load() -> dict:
    return json.loads((COLAB / "visual.json").read_text(encoding="utf-8"))


def style(name: str | None) -> tuple[str, dict, dict]:
    """(작풍 이름, 작풍 설정, 프로필 전체). 모르는 작풍은 ValueError."""
    profile = load()
    name = profile["default_style"] if name is None else name
    if not isinstance(name, str) or not STYLE_ID.fullmatch(name) or name not in profile["styles"]:
        raise ValueError(f"모르는 작풍: {name!r} (colab/visual.json styles: {sorted(profile['styles'])})")
    return name, profile["styles"][name], profile


def appearance(canon_md: str) -> str:
    """정본의 '외형' 절 본문 (제목 다음부터 같은 깊이 이하의 다음 제목 전까지), 공백을 한 칸으로."""
    lines = canon_md.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"(#+)\s*(.*)", line)
        if m and "외형" in m.group(2):
            depth, body = len(m.group(1)), []
            for nxt in lines[i + 1:]:
                h = re.match(r"(#+)\s", nxt)
                if h and len(h.group(1)) <= depth:
                    break
                body.append(nxt.strip().lstrip("-*").strip())
            text = " ".join(t for t in body if t)
            if text:
                return text
    raise ValueError("정본(canon.md)에 '외형' 절이 없거나 비어 있습니다.")


def ref_prompts(profile: dict, look: str, batch: int) -> list[dict]:
    """패널별 프롬프트. 캡션은 변하는 것(틀·포즈·배경·표정)만 담는다 — 정체성은 트리거 토큰이 맡는다.
    같은 batch는 같은 프롬프트·시드, 다음 batch는 다른 시드로 다시 샘플한다."""
    out = []
    for p_index, panel in enumerate(PANELS):
        spec = profile["panels"][panel]
        combos = list(itertools.product(*spec["vary"].values()))
        random.Random(f"{panel}:{batch}").shuffle(combos)
        for i in range(spec["count"]):
            parts = list(combos[i % len(combos)])
            out.append({"key": f"{panel}-{i:02d}", "panel": panel,
                        "prompt": ", ".join([spec["frame"], look, *parts]),
                        "caption": ", ".join([spec["frame"], *parts]),
                        "seed": batch * 100000 + p_index * 1000 + i})
    return out


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def screen(faces: dict, panels: dict, cfg: dict, anchor_emb: list[float] | None = None,
           previous_mean: float | None = None) -> dict:
    """faces: 이름 → {"emb": [..] | None, "det": 점수}. panels: 이름 → face|medium|full.
    앵커가 없으면 얼굴 패널에서 다른 얼굴과 가장 닮은 것(메도이드)을 앵커로 정한다.
    ponytail: 최대 군집 = 앵커와 코사인 하한 이상. 다중 군집 분리(DBSCAN 등)는 한 배치에 두 얼굴이 섞이는 일이 잦으면.
    흐림·가림은 검출 점수 하한으로만 거른다."""
    usable = {n: f for n, f in faces.items() if f.get("emb") and f.get("det", 0) >= cfg["min_det_score"]}
    anchor = None
    if anchor_emb is None:
        pool = [n for n in usable if panels.get(n) == "face"] or list(usable)
        if not pool:
            return {"ok": False, "reason": "얼굴을 찾은 그림이 없습니다."}
        anchor = max(pool, key=lambda n: sum(cosine(usable[n]["emb"], usable[m]["emb"]) for m in pool if m != n))
        anchor_emb = usable[anchor]["emb"]
    sims = {n: round(cosine(anchor_emb, f["emb"]), 4) for n, f in usable.items()}
    members = sorted((n for n in usable if sims[n] >= cfg["min_similarity"]), key=lambda n: -sims[n])
    mean = round(sum(sims[n] for n in members) / len(members), 4) if members else 0.0
    if previous_mean is not None and mean < previous_mean - cfg["drift_drop"]:
        return {"ok": False, "reason": f"앵커 표류: 이번 평균 유사도 {mean} < 직전 {previous_mean} - {cfg['drift_drop']}",
                "mean": mean, "sims": sims}
    picked = []
    for panel in PANELS:
        quota = round(cfg["max_refs"] * cfg["mix"][panel])
        picked += [n for n in members if panels.get(n) == panel][:quota]
    if anchor and anchor not in picked:
        picked.insert(0, anchor)
    if len(picked) < cfg["min_refs"]:
        return {"ok": False, "reason": f"쓸 만한 레퍼런스 {len(picked)}장 < 최소 {cfg['min_refs']}장 "
                                       f"(얼굴 찾음 {len(usable)}/{len(faces)}, 유사도 하한 통과 {len(members)})",
                "mean": mean, "sims": sims}
    return {"ok": True, "anchor": anchor, "picked": picked, "sims": sims, "mean": mean,
            "counts": {p: sum(1 for n in picked if panels.get(n) == p) for p in PANELS}}


# ---------- 학습 설정 생성: 공통 + 모델 프로필 + 실행 변수 ----------
REMOTE_SLOTS = ("{dataset}", "{output}")  # 원격 경로는 Colab 스크립트가 채운다


def merge(base, extra):
    """extra가 이긴다. 둘 다 객체인 키만 안으로 들어가 합친다."""
    if not isinstance(base, dict) or not isinstance(extra, dict):
        return extra
    return {**base, **{k: merge(base[k], v) if k in base else v for k, v in extra.items()}}


def fill(value, slots: dict):
    """값 전체가 자리표시 하나면 그 값(수·목록)으로, 문자열 안이면 글자로 바꾼다."""
    if isinstance(value, str):
        if value in slots:
            return slots[value]
        for key, slot in slots.items():
            if isinstance(slot, (str, int, float)):
                value = value.replace(key, str(slot))
        return value
    if isinstance(value, list):
        return [fill(v, slots) for v in value]
    if isinstance(value, dict):
        return {k: fill(v, slots) for k, v in value.items()}
    return value


def check_samples(prompts, trigger: str, anchors=()) -> list[str]:
    """샘플 프롬프트마다 트리거와 앵커(성별·헤어·점처럼 그 인물을 고정하는 말)가 다 있는지. 빠진 것을 돌려준다."""
    if not isinstance(prompts, list) or not prompts or not all(isinstance(p, str) and p.strip() for p in prompts):
        return ["샘플 프롬프트는 비어 있지 않은 문자열 목록이어야 합니다"]
    problems = []
    for i, prompt in enumerate(prompts, 1):
        missing = [a for a in (trigger, *anchors) if a not in prompt]
        if missing:
            problems.append(f"샘플 {i}에 {', '.join(repr(m) for m in missing)} 없음")
    return problems


def style_samples(cfg: dict, trigger: str, look: str) -> list[str]:
    return [t.replace("{trigger}", trigger).replace("{look}", look) for t in cfg["samples"]]


def trainer_config(profile_name: str, *, name: str, trigger: str, steps: int, save_every: int, seed: int,
                   samples: list[str], anchors=(), dataset: str = "{dataset}", output: str = "{output}",
                   trainer: str = "ai-toolkit") -> dict:
    """학습 1회의 설정. 공통(고정)·모델 프로필(모델당 하나)은 colab/visual.json, 실행 변수만 인자로 받는다.
    잘못된 실행 변수·앵커 빠진 샘플은 ValueError — 학습을 시작하기 전에 막는다."""
    data = load()
    if trainer not in data["trainers"]:
        raise ValueError(f"모르는 학습 도구: {trainer!r}")
    if profile_name not in data["profiles"]:
        raise ValueError(f"모르는 모델 프로필: {profile_name!r} (colab/visual.json profiles: {sorted(data['profiles'])})")
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", name):
        raise ValueError(f"name은 영문·숫자·_.- 이어야 합니다: {name!r}")
    if not isinstance(trigger, str) or not trigger.strip() or any(c.isspace() for c in trigger):
        raise ValueError(f"trigger는 공백 없는 문자열이어야 합니다: {trigger!r}")
    for key, value in (("steps", steps), ("save_every", save_every), ("seed", seed)):
        if type(value) is not int or value < (0 if key == "seed" else 1):
            raise ValueError(f"{key}는 {'0 이상' if key == 'seed' else '1 이상'} 정수여야 합니다: {value!r}")
    if save_every > steps:
        raise ValueError(f"save_every({save_every})가 steps({steps})보다 큽니다 — 체크포인트가 마지막 하나뿐입니다")
    problems = check_samples(samples, trigger, anchors)
    if problems:
        raise ValueError("샘플 프롬프트 앵커 누락: " + "; ".join(problems))
    common = data["trainers"][trainer]["common"]
    process = merge(common["config"]["process"][0], data["profiles"][profile_name])
    config = {**common, "config": {**common["config"], "process": [process]}}
    slots = {"{name}": name, "{trigger}": trigger, "{steps}": steps, "{save_every}": save_every, "{seed}": seed,
             "{samples}": samples, "{dataset}": dataset, "{output}": output}
    config = fill(config, slots)
    left = sorted(set(re.findall(r"\{[a-z_]+\}", json.dumps(config, ensure_ascii=False))) - set(REMOTE_SLOTS))
    if left:
        raise ValueError(f"채우지 못한 자리표시: {left}")
    return config


def pick_checkpoint(scores: dict[int, float], tolerance: float = 0.01) -> int:
    """앵커 유사도가 정점에서 tolerance 안인 체크포인트 중 가장 이른 것.
    ponytail: '경직 직전'을 '정점 근처의 가장 이른 스텝'으로 근사. 표정·포즈 다양성 측정은 경직이 실제로 보이면."""
    if not scores:
        raise ValueError("체크포인트 점수가 없습니다.")
    best = max(scores.values())
    return min(step for step, score in scores.items() if score >= best - tolerance)
