"""S3·S4 — 레퍼런스 선정(factory.screen)·정체성 학습(factory.train_identity)과 파이프라인의 style."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

import pytest
from test_packs import CANON, create, detail, payload, write
from world_maker import visual
from world_maker.kinds import visual as kinds_visual

CANON_MD = "# 하늘\n## 기본\n바닷가 등대지기\n## 외형\n- 키 175cm, 마른 체형\n- 짧은 검은 머리, 둥근 안경\n## 성격\n침착함"


def done_files(files: dict[str, bytes]) -> dict:
    return {"files": {n: {"sha256": hashlib.sha256(d).hexdigest(), "bytes": len(d)} for n, d in files.items()}}


def face_runner(off=(), blank=False):
    """가짜 임베딩: 기본은 같은 사람(거의 같은 벡터), off에 든 이름 조각이 있으면 다른 사람."""
    def run(job, script, files):
        assert script == "visual_screen.py" and "visual_screen.py" in files
        names = json.loads(files["job.json"])["images"]
        faces = {}
        for i, n in enumerate(names):
            if blank:
                faces[n] = {"emb": None, "det": 0.0, "faces": 0}
            elif any(o in n for o in off):
                faces[n] = {"emb": [0.0, 1.0, 0.0], "det": 0.9, "faces": 1}
            else:
                faces[n] = {"emb": [1.0, 0.02 * (i % 5), 0.0], "det": 0.9, "faces": 1}
        results = json.dumps({"faces": faces}).encode()
        return {"done": done_files({"results.json": results})}, {"results.json": results}
    return run


def train_runner(scores):
    def run(job, script, files):
        assert script == "visual_train.py" and {"visual_train.py", "visual_screen.py"} <= set(files)
        spec = json.loads(files["job.json"])
        process = spec["config"]["config"]["process"][0]
        trigger = process["trigger_word"]
        assert all(i["caption"].startswith(trigger + ", ") for i in spec["images"])
        # 샘플마다 트리거와 정본 외형(앵커)이 들어 있다. 원격 경로만 자리표시로 남는다.
        assert all(trigger in s and "둥근 안경" in s for s in process["sample"]["prompts"])
        assert process["datasets"][0]["folder_path"] == "{dataset}" and process["training_folder"] == "{output}"
        assert sum(i["anchor"] for i in spec["images"]) == 1
        produced = {f"ckpt-{s}.safetensors": f"weights-{s}".encode() for s in scores}
        results = {"scores": {str(s): v for s, v in scores.items()},
                   "checkpoints": {str(s): done_files({f"ckpt-{s}.safetensors": produced[f"ckpt-{s}.safetensors"]})
                                   ["files"][f"ckpt-{s}.safetensors"] for s in scores}, "samples": {}}
        produced["results.json"] = json.dumps(results).encode()
        return {"done": done_files(produced)}, produced
    return run


@pytest.fixture
def pack(api):
    create(api)
    write(api, "canon.md", CANON_MD.encode("utf-8"))
    write(api, "canon.json", payload(CANON))
    assert detail(api)["stages"]["S2"] == "확정"
    api.add_session()
    return "haneul"


@pytest.fixture
def trainable():
    """krea2는 프로필(colab/visual.json profiles.krea2)이 있어 그대로 학습할 수 있다."""


def submit(api, kind, **params):
    r = api("POST", "/jobs", json={"kind": kind, "params": params})
    assert r.status_code == 202, r.text
    return r.json()


# ---------- 순수 판정 ----------

def test_appearance_and_prompts_keep_identity_out_of_captions():
    look = visual.appearance(CANON_MD)
    assert look == "키 175cm, 마른 체형 짧은 검은 머리, 둥근 안경"
    with pytest.raises(ValueError):
        visual.appearance("# 하늘\n## 성격\n침착")
    refs = visual.ref_prompts(visual.load(), look, 1)
    assert [sum(r["panel"] == p for r in refs) for p in visual.PANELS] == [24, 20, 16]
    assert all(look in r["prompt"] and look not in r["caption"] for r in refs)
    assert refs == visual.ref_prompts(visual.load(), look, 1)  # 같은 batch는 같은 그림
    assert refs[0]["seed"] != visual.ref_prompts(visual.load(), look, 2)[0]["seed"]


CFG = visual.load()["screen"]


def test_screen_picks_by_mix_and_rejects_drift_and_shortage():
    faces = {f"{p}{i}": {"emb": [1.0, 0.01 * i, 0.0], "det": 0.9} for p, n in (("f", 24), ("m", 20), ("b", 16))
             for i in range(n)}
    faces["f99"] = {"emb": [0.0, 1.0, 0.0], "det": 0.9}  # 다른 사람
    faces["m99"] = {"emb": [1.0, 0.0, 0.0], "det": 0.1}  # 흐림·가림 — 검출 점수 미달
    panels = {n: {"f": "face", "m": "medium", "b": "full"}[n[0]] for n in faces}
    out = visual.screen(faces, panels, CFG)
    assert out["ok"] and out["counts"] == {"face": 16, "medium": 14, "full": 10}
    assert "f99" not in out["picked"] and "m99" not in out["picked"] and out["anchor"] in out["picked"]
    drift = visual.screen(faces, panels, CFG, anchor_emb=[1.0, 0.0, 0.0], previous_mean=1.2)
    assert not drift["ok"] and "표류" in drift["reason"]
    few = visual.screen({k: v for k, v in list(faces.items())[:10]}, panels, CFG)
    assert not few["ok"] and "최소 20장" in few["reason"]


def test_pick_checkpoint_prefers_earliest_near_peak():
    assert visual.pick_checkpoint({250: 0.6, 500: 0.71, 750: 0.715, 1000: 0.70}) == 500
    assert visual.pick_checkpoint({250: 0.9}) == 250


# ---------- 작업 ----------

def test_screen_job_writes_refs_and_reuses_anchor(api, colab, pack):
    colab.job_runner = face_runner(off=("face-03",))
    job = submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    view = detail(api)
    assert view["stages"]["S3"] == "확정"
    refs = json.loads(api("GET", f"/packs/{pack}/files/refs/refs.json").content)
    assert refs["style"] == "krea2" and refs["batch"] == 1 and 20 <= len(refs["refs"]) <= 40
    assert sum(r["role"] == "anchor" for r in refs["refs"]) == 1
    assert not any("face-03" in r["name"] for r in refs["refs"])
    outputs = {o["name"]: o["sha256"] for o in done["outputs"]}
    assert all(outputs[r["name"]] == r["sha256"] and r["caption"] for r in refs["refs"])
    assert colab.gpu_requests[-1] == "kiln" and colab.job_starts == [(job["id"], "visual_screen.py")]
    # 다시 돌리면 새 시드로 뽑되 앞의 앵커를 그대로 쓴다.
    again = submit(api, "factory.screen", pack=pack, style="krea2")
    assert again["conditions"]["batch"] == 2 and again["conditions"]["anchor"]["role"] == "anchor"
    api.run_all()
    assert api.world.jobs.get(again["id"])["state"] == "succeeded"
    second = json.loads(api("GET", f"/packs/{pack}/files/refs/refs.json").content)
    [anchor] = [r for r in second["refs"] if r["role"] == "anchor"]
    assert anchor["job"] == job["id"] and f"{again['id']}/anchor.png" in colab.kiln_files


def test_screen_failure_leaves_refs_untouched(api, colab, pack):
    colab.job_runner = face_runner(blank=True)
    job = submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    failed = api.world.jobs.get(job["id"])
    assert failed["state"] == "failed" and failed["error_code"] == "screen_rejected" and "레퍼런스 선정 실패" in failed["error"]
    assert "refs/refs.json" not in detail(api)["files"]


def test_train_needs_profile_config(api, colab, pack, monkeypatch):
    colab.job_runner = face_runner()
    submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    profile = visual.load()
    profile["styles"]["krea2"]["profile"] = None
    monkeypatch.setattr(visual, "load", lambda: copy.deepcopy(profile))
    r = api("POST", "/jobs", json={"kind": "factory.train_identity", "params": {"pack": pack, "style": "krea2"}})
    assert r.status_code == 400 and "styles.krea2.profile" in r.json()["detail"]
    profile["styles"]["krea2"]["profile"] = "krea2"
    profile["styles"]["krea2"]["samples"] = ["{trigger}, close-up portrait"]  # 외형 앵커 빠짐
    r = api("POST", "/jobs", json={"kind": "factory.train_identity", "params": {"pack": pack, "style": "krea2"}})
    assert r.status_code == 400 and "앵커 누락" in r.json()["detail"]
    r = api("POST", "/jobs", json={"kind": "factory.train_identity", "params": {"pack": pack, "style": "h3"}})
    assert r.status_code == 400 and "작풍" in r.json()["detail"]


def test_train_installs_chosen_checkpoint_and_pick_changes_it(api, colab, pack, trainable):
    colab.job_runner = face_runner()
    submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    colab.job_runner = train_runner({250: 0.6, 500: 0.71, 750: 0.715})
    job = submit(api, "factory.train_identity", pack=pack, style="krea2", download=[750])
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["step"] == 500 and done["result"]["lokr"] == "ch_haneul-krea2-s500.safetensors"
    assert (api.world.config.loras_dir / "ch_haneul-krea2-s500.safetensors").read_bytes() == b"weights-500"
    assert detail(api)["stages"]["S4"] == "확정"
    sel = json.loads(api("GET", f"/packs/{pack}/files/identity/krea2/selection.json").content)
    assert sel["by"] == "auto" and [c["step"] for c in sel["checkpoints"]] == [250, 500, 750]
    assert [c["local"] for c in sel["checkpoints"]] == [False, True, True]
    # 사람이 다른 체크포인트를 고르면 학습 없이 설치한다 (세션을 쓰지 않는다).
    starts = len(colab.job_starts)
    pick = submit(api, "factory.train_identity", pack=pack, style="krea2", pick=750)
    api.run_all()
    assert api.world.jobs.get(pick["id"])["state"] == "succeeded"
    assert len(colab.job_starts) == starts
    sel = json.loads(api("GET", f"/packs/{pack}/files/identity/krea2/selection.json").content)
    assert sel["step"] == 750 and sel["by"] == "pick" and sel["run"] == job["id"]
    assert (api.world.config.loras_dir / "ch_haneul-krea2-s750.safetensors").is_file()
    bad = api("POST", "/jobs", json={"kind": "factory.train_identity", "params": {"pack": pack, "style": "krea2",
                                                                                "pick": 999}})
    assert bad.status_code == 400
    # 남은 250은 학습한 세션으로 더 받는다.
    fetch = submit(api, "factory.train_identity", pack=pack, style="krea2", fetch=[250], session_id=sel["session_id"])
    api.run_all()
    assert api.world.jobs.get(fetch["id"])["state"] == "succeeded", api.world.jobs.get(fetch["id"])["error"]
    sel = json.loads(api("GET", f"/packs/{pack}/files/identity/krea2/selection.json").content)
    assert all(c["local"] for c in sel["checkpoints"]) and sel["step"] == 750


def test_new_refs_make_selection_stale(api, colab, pack, trainable):
    colab.job_runner = face_runner()
    submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    colab.job_runner = train_runner({250: 0.7})
    submit(api, "factory.train_identity", pack=pack, style="krea2")
    api.run_all()
    colab.job_runner = face_runner()
    submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    view = detail(api)
    assert "identity/krea2/selection.json" in view["stale"] and view["stages"]["S4"] == "재실행 필요"


def test_pipeline_style_runs_screen_then_identity(api, colab, pack, trainable, monkeypatch):
    from world_maker.kinds import pipeline
    monkeypatch.setattr(pipeline, "_character", lambda ctx: ctx.checkpoint(pack=ctx.params["pack"]))
    colab.job_runner = face_runner()
    trained = train_runner({250: 0.7, 500: 0.72})

    def runner(job, script, files):
        return (trained if script == "visual_train.py" else face_runner())(job, script, files)
    colab.job_runner = runner
    from test_pipeline import done as finished
    from test_pipeline import workers
    run = submit(api, "pipeline.run", pack=pack, through="character", style="krea2")
    with workers(api, lanes=("pipeline", "gen")):  # 부모가 자식을 기다리므로 줄마다 실제 스레드로 돌린다
        done = finished(api, run)
    assert [s["step"] for s in done["runtime"]["steps"]] == ["screen", "identity"]
    assert detail(api)["stages"]["S3"] == detail(api)["stages"]["S4"] == "확정"
    r = api("POST", "/jobs", json={"kind": "pipeline.run", "params": {"pack": pack, "through": "character",
                                                                      "style": "nope"}})
    assert r.status_code == 400


def test_train_script_fills_slots_and_finds_ai_toolkit_outputs(tmp_path, monkeypatch):
    """원격 스크립트의 순수 부분: 설정 자리표시 채우기, 체크포인트·샘플 파일 찾기."""
    import importlib.util
    import sys
    import types

    from world_maker.colabcli import COLAB
    monkeypatch.setitem(sys.modules, "visual_screen", types.SimpleNamespace(
        embedder=None, file_info=None, finish=None, write_json=None))
    spec = importlib.util.spec_from_file_location("visual_train", COLAB / "visual_train.py")
    vt = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vt)
    slots = {"{dataset}": "/d", "{steps}": 3000, "{samples}": ["a", "b"], "{name}": "identity"}
    assert vt.fill({"folder_path": "{dataset}", "steps": "{steps}", "prompts": "{samples}", "x": ["{name}_v1"]},
                   slots) == {"folder_path": "/d", "steps": 3000, "prompts": ["a", "b"], "x": ["identity_v1"]}
    folder = tmp_path / "identity"
    (folder / "samples").mkdir(parents=True)
    for name in ("identity_000000250.safetensors", "identity.safetensors",
                 "samples/1764_000000250_0.jpg", "samples/1764_000003000_1.png"):
        (folder / name).write_bytes(b"x")
    ckpts, samples = vt.aitk_outputs(tmp_path, "identity", 3000)
    assert sorted(ckpts) == [250, 3000] and sorted(samples) == [250, 3000]

    # 그림 놓기: (강도, 짧은 변 이하의 가장 큰 해상도) 묶음마다 폴더·데이터셋 하나 — 작은 조각을 키우지 않는다
    sizes = {"a.png": (330, 330), "b.png": (640, 640), "c.png": (864, 1536), "d.png": (640, 700)}

    class Img:
        def __init__(self, path): self.size = sizes[path.name]
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setitem(sys.modules, "PIL", types.SimpleNamespace(Image=types.SimpleNamespace(open=Img)))
    root = tmp_path / "place"
    root.mkdir()
    for name in sizes:
        (root / name).write_bytes(b"x")
    images = [{"name": "a.png", "caption": "t, a", "weight": 0.7}, {"name": "b.png", "caption": "t, b", "weight": 0.7},
              {"name": "c.png", "caption": "t, c"}, {"name": "d.png", "caption": "t, d", "weight": 0.9}]
    config = {"job": "extension", "config": {"process": [{"datasets": [
        {"folder_path": "{dataset}", "caption_ext": "txt", "resolution": [512, 768, 1024]}]}]}}
    placed = vt.aitk_place(config, images, root, root / "dataset")
    sets = placed["config"]["process"][0]["datasets"]
    assert [(s["loss_multiplier"], s["resolution"], s["caption_ext"]) for s in sets] ==         [(0.7, [512], "txt"), (1.0, [768], "txt"), (0.9, [512], "txt")]
    assert sorted(p.name for p in Path(sets[0]["folder_path"]).iterdir()) == ["a.png", "a.txt", "b.png", "b.txt"]
    assert (Path(sets[0]["folder_path"]) / "b.txt").read_text(encoding="utf-8") == "t, b"
    assert config["config"]["process"][0]["datasets"][0]["folder_path"] == "{dataset}"  # 원본은 그대로

    # 설치: 휠 없는 고정 버전을 풀고, pip 실패는 출력과 함께 올리며, 실패한 런타임에서 다시 설치한다
    assert vt.relax_pins("-r requirements_base.txt\nscipy==1.12.0\nMatplotlib == 3.10.1\nscipy-x==1\n") == \
        "-r requirements_base.txt\nscipy\nMatplotlib\nscipy-x==1\n"
    aitk = tmp_path / "aitk"
    aitk.mkdir()
    (aitk / "run.py").write_text("")
    (aitk / "requirements.txt").write_text("scipy==1.12.0\n")
    monkeypatch.setattr(vt, "AITK", aitk)
    calls = []
    rc = [1]
    monkeypatch.setattr(vt.subprocess, "run", lambda argv, **kw: calls.append(argv) or
                        types.SimpleNamespace(returncode=rc[0], stdout="", stderr="no wheel for scipy"))
    import pytest
    with pytest.raises(RuntimeError, match="no wheel for scipy"):
        vt.aitk_install("main")
    assert (aitk / "requirements.txt").read_text() == "scipy\n" and not (aitk / ".wm-installed").exists()
    rc[0] = 0
    vt.aitk_install("main")  # run.py가 있어도 설치 표시가 없으면 pip를 다시 돈다
    vt.aitk_install("main")  # 표시가 있으면 건너뛴다
    assert [c for c in calls if "pip" in c] == [calls[0]] * 2


def test_visual_profile_lists_styles_with_train_block_reason(api):
    body = api("GET", "/visual/profile").json()
    assert body["default_style"] == "krea2"
    assert body["styles"]["krea2"]["train_blocked"] is None
    assert body["styles"]["h3"]["train_blocked"] == "이 작풍의 워크플로에 LoKr 자리가 없습니다"


# ---------- 학습 설정 생성 ----------

def test_trainer_config_layers_profiles_and_run_values():
    common = dict(steps=1600, save_every=250, seed=42, dataset="/content/d", output="/content/o")
    krea = visual.trainer_config("krea2", name="canon_v2", trigger="canon", samples=["canon, woman, mole"],
                                 anchors=["woman", "mole"], **common)
    moss = visual.trainer_config("moss", name="moss_v6", trigger="moss", samples=["moss, portrait"], **common)
    k, m = (c["config"]["process"][0] for c in (krea, moss))
    # 1층 공통은 같고
    for p in (k, m):
        assert p["datasets"][0] == {"folder_path": "/content/d", "caption_ext": "txt", "caption_dropout_rate": 0.05,
                                    "cache_latents_to_disk": True, "resolution": [512, 768, 1024]}
        assert {p["train"][x] for x in ("lr", "dtype", "noise_scheduler", "batch_size")} == {0.0001, "bf16", "flowmatch", 1}
        assert p["sample"]["seed"] == 42 and p["save"]["save_every"] == 250 and p["train"]["steps"] == 1600
    # 2층 모델 레시피는 섞이지 않는다
    assert (k["network"]["type"], k["train"]["optimizer"], k["save"]["dtype"], k["model"]["arch"]) == ("lokr", "automagic3", "bf16", "krea2")
    assert (m["network"]["type"], m["train"]["optimizer"], m["save"]["dtype"], m["model"]["arch"]) == ("lora", "adamw8bit", "float16", "moss_image")
    assert "timestep_type" not in m["train"] and m["model"]["quantize"] is False
    # 3층 실행 변수
    assert (krea["config"]["name"], k["trigger_word"], k["sample"]["prompts"]) == ("canon_v2", "canon", ["canon, woman, mole"])


@pytest.mark.parametrize("change, message", [
    ({"samples": ["canon, woman"]}, "샘플 1에 'mole' 없음"),
    ({"samples": ["woman, mole"]}, "'canon'"),
    ({"samples": []}, "비어 있지 않은"),
    ({"save_every": 2000}, "save_every"),
    ({"steps": 0}, "steps"),
    ({"trigger": "two words"}, "trigger"),
    ({"name": "../x"}, "name"),
])
def test_trainer_config_refuses_bad_runs_before_training(change, message):
    run = dict(name="canon_v2", trigger="canon", steps=1600, save_every=250, seed=42,
               samples=["canon, woman, mole"], anchors=["woman", "mole"])
    with pytest.raises(ValueError, match=re.escape(message)):
        visual.trainer_config("krea2", **{**run, **change})
    with pytest.raises(ValueError, match="모르는 모델 프로필"):
        visual.trainer_config("nope", **run)


def test_gen_config_command(tmp_path, capsys):
    from world_maker import cli
    out = tmp_path / "train.yaml"
    cli.main(["gen-config", "--profile", "moss", "--name", "moss_v6", "--trigger", "moss", "--dataset", "/content/m",
              "--steps", "2000", "--sample", "moss, portrait", "--out", str(out)])
    assert json.loads(out.read_text(encoding="utf-8"))["config"]["process"][0]["network"]["type"] == "lora"
    with pytest.raises(SystemExit, match="앵커 누락"):
        cli.main(["gen-config", "--profile", "krea2", "--name", "c", "--trigger", "canon", "--dataset", "/d",
                  "--steps", "1600", "--sample", "canon, woman", "--anchor", "mole"])


def trained(api, colab, pack):
    colab.job_runner = face_runner()
    submit(api, "factory.screen", pack=pack, style="krea2")
    api.run_all()
    colab.job_runner = train_runner({250: 0.6, 500: 0.71})
    submit(api, "factory.train_identity", pack=pack, style="krea2")
    api.run_all()
    assert detail(api)["stages"]["S4"] == "확정"


def test_generate_with_character_uses_identity_lokr_and_trigger(api, colab, pack):
    r = api("POST", "/jobs", json={"kind": "gen.image", "params": {"character": pack, "values": {"prompt": "x"}}})
    assert r.status_code == 400 and "정체성 LoRA가 없거나" in r.json()["detail"]
    trained(api, colab, pack)
    job = submit(api, "gen.image", character=pack, values={"prompt": "walking on a pier", "seed": 3})
    values = job["conditions"]["values"]
    assert job["conditions"]["workflow"] == "krea-txt2img"
    assert values["lokr"] == "ch_haneul-krea2-s500.safetensors" and values["prompt"] == "ch_haneul, walking on a pier"
    assert job["conditions"]["character"] == {"pack": pack, "style": "krea2", "token": "ch_haneul",
                                              "lokr": "ch_haneul-krea2-s500.safetensors", "run": job["conditions"]["character"]["run"],
                                              "step": 500}
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    assert colab.loras["ch_haneul-krea2-s500.safetensors"] == b"weights-500"  # 세션으로 올라갔다
    ab = submit(api, "gen.ab", character=pack, axis="prompt", arms=["smiling", "ch_haneul, crying"])
    assert ab["conditions"]["arms"] == ["ch_haneul, smiling", "ch_haneul, crying"]
    for params, message in (({"values": {"lokr": "other.safetensors"}}, "다른 값을 넣지"),
                            ({"axis": "lokr", "arms": ["a", "b"]}, "축 비교")):
        kind = "gen.ab" if "axis" in params else "gen.image"
        r = api("POST", "/jobs", json={"kind": kind, "params": {"character": pack, **params}})
        assert r.status_code == 400 and message in r.json()["detail"], r.text


def test_mcp_generate_with_character(api, colab, pack):
    from test_mcp_race import rpc
    trained(api, colab, pack)
    api.tokens["muse"] = api.world.config.token("muse")
    from conftest import Api
    muse = Api(api.world)
    muse.tokens["muse"] = api.tokens["muse"]
    result = rpc(muse, "tools/call", {"name": "generate", "arguments": {"character": pack, "values": {"prompt": "x"},
                                                                       "seeds": [1, 2]}})["result"]
    assert not result["isError"], result
    jobs = json.loads(result["content"][0]["text"])["jobs"]
    assert [api.world.jobs.get(j)["conditions"]["values"]["lokr"] for j in jobs] == ["ch_haneul-krea2-s500.safetensors"] * 2


def second_character(api, pack):
    """두 번째 캐릭터: 학습을 다시 돌리지 않고 첫 캐릭터의 선택 기록을 손으로 옮기고 LoKr 파일만 따로 설치한다."""
    from test_packs import CONCEPT, sha
    r = api("POST", "/packs", json={"concept": {**CONCEPT, "name": "바다"}, "token": "ch_bada"})
    assert r.status_code == 201, r.text
    other = r.json()["id"]
    chosen = json.loads(api("GET", f"/packs/{pack}/files/identity/krea2/selection.json").content)
    lokr = "ch_bada-krea2-s500.safetensors"
    (api.world.config.loras_dir / lokr).write_bytes(b"bada-weights")
    data = json.dumps({**chosen, "lokr": lokr}).encode()
    url = f"/packs/{other}/files/identity/krea2/selection.json"
    r = api("PUT", url, content=data, headers={"X-Sha256": sha(data), "X-Base-Sha256": ""})
    assert r.status_code == 200, r.text
    return other, lokr


def test_scene_with_world_and_several_characters_stacks_identity_lokrs(api, colab, pack):
    trained(api, colab, pack)
    other, lokr = second_character(api, pack)
    listing = {p["id"]: p["identity_styles"] for p in api("GET", "/packs").json()}
    assert listing == {pack: ["krea2"], other: ["krea2"]}
    world = {"id": "w_port", "name": "항구", "genre": "판타지", "lore": "비가 그치지 않는다.",
             "cast": {pack: "home", other: "cameo"}}
    from test_packs import write as write_file
    write_file(api, "_worlds.json", json.dumps({"worlds": [world]}).encode(), registry=True)
    job = submit(api, "gen.image", characters=[pack, other], world="w_port",
                 values={"prompt": "ch_bada waving on a pier", "seed": 1})
    c = job["conditions"]
    assert c["workflow"] == "krea-txt2img" and c["world"] == {"id": "w_port", "name": "항구"}
    assert c["values"]["lokr"] == "ch_haneul-krea2-s500.safetensors" and c["values"]["lokr_2"] == lokr
    assert c["values"]["prompt"] == "ch_haneul, ch_bada waving on a pier"  # 이미 쓴 트리거는 다시 넣지 않는다
    assert [x["pack"] for x in c["characters"]] == [pack, other] and "character" not in c
    assert set(c["files"]) == {"ch_haneul-krea2-s500.safetensors", lokr}
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    # 캐릭터 없이도 세계만 기록할 수 있다
    plain = submit(api, "gen.image", workflow="krea-txt2img", world="w_port", values={"prompt": "empty harbor"})
    assert plain["conditions"]["world"] == {"id": "w_port", "name": "항구"} and "characters" not in plain["conditions"]
    for params, message in (({"characters": [pack, pack]}, "겹치지 않는"),
                            ({"characters": []}, "겹치지 않는"),
                            ({"characters": [pack], "character": pack}, "하나만"),
                            ({"characters": [pack, other], "values": {"lokr_2": "other.safetensors"}}, "lokr_2는"),
                            ({"characters": [pack], "world": "w_none"}, "세계 없음"),
                            ({"characters": [pack, other], "workflow": "moss-txt2img"}, "LoKr 자리")):
        r = api("POST", "/jobs", json={"kind": "gen.image", "params": {"values": {"prompt": "x"}, **params}})
        assert r.status_code == 400 and message in r.json()["detail"], (params, r.text)
