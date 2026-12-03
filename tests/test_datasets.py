"""데이터셋 — 저장(revision), 결과 그림을 입력으로 옮기기, dataset.caption, dataset.train(pick 포함)."""
from __future__ import annotations

import hashlib
import json

import pytest

from test_visual import done_files


PNG = bytes.fromhex("89504e470d0a1a0a")


def upload(api, data: bytes, name="a.png") -> str:
    r = api("POST", "/inputs", files={"file": (name, PNG + data, "image/png")})
    assert r.status_code == 201, r.text
    return r.json()["ref"]


def new(api, **fields) -> dict:
    body = {"name": "세라 얼굴", "purpose": "identity", "style": "krea2", "trigger": "sera_wm", **fields}
    r = api("POST", "/datasets", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def put(api, d: dict, **fields) -> dict:
    r = api("PUT", f"/datasets/{d['id']}", json={"base_revision": d["revision"], **fields})
    assert r.status_code == 200, r.text
    return r.json()


def submit(api, kind, **params):
    r = api("POST", "/jobs", json={"kind": kind, "params": params})
    assert r.status_code == 202, r.text
    return r.json()


def test_store_validates_versions_and_guards_revision(api):
    d = new(api)
    assert d["items"] == [] and d["version"] and d["revision"] == 1
    refs = [upload(api, bytes([i]) * 10, f"{i}.png") for i in range(3)]
    d2 = put(api, d, items=[{"ref": r, "caption": f"pose {i}"} for i, r in enumerate(refs)])
    assert d2["revision"] == 2 and d2["captioned"] == 3 and d2["version"] != d["version"]
    # 오래된 revision은 409, 잘못된 항목은 400
    stale = api("PUT", f"/datasets/{d['id']}", json={"base_revision": 1, "name": "x"})
    assert stale.status_code == 409
    text = api("POST", "/inputs", files={"file": ("n.txt", b"not a picture", "text/plain")}).json()["ref"]
    for bad in ([{"ref": "input:" + "0" * 64}], [{"ref": text}], [{"ref": refs[0]}, {"ref": refs[0]}],
                [{"ref": refs[0], "anchor": True}, {"ref": refs[1], "anchor": True}]):
        assert api("PUT", f"/datasets/{d['id']}", json={"base_revision": 2, "items": bad}).status_code == 400
    assert api("POST", "/datasets", json={"name": "x", "purpose": "nope", "style": "krea2", "trigger": "t1"}).status_code == 400
    assert api("POST", "/datasets", json={"name": "x", "purpose": "style", "style": "krea2", "trigger": "a b"}).status_code == 400
    listed = api("GET", "/datasets").json()
    assert listed[0]["id"] == d["id"] and listed[0]["count"] == 3 and "items" not in listed[0]
    assert api("DELETE", f"/datasets/{d['id']}?base_revision=1").status_code == 409
    assert api("DELETE", f"/datasets/{d['id']}?base_revision=2").status_code == 204
    assert api("GET", f"/datasets/{d['id']}").status_code == 404


def test_item_weight_is_validated_kept_and_sent_to_trainer(api, colab):
    d = filled(api)
    items = d["items"]
    for bad in (0, 1.5, "0.7", True):
        r = api("PUT", f"/datasets/{d['id']}", json={"base_revision": d["revision"],
                                                       "items": [{**items[0], "weight": bad}, *items[1:]]})
        assert r.status_code == 400, bad
    same = put(api, d, items=[{**items[0], "weight": 1}, *items[1:]])  # 1은 없는 것과 같다 — 버전도 그대로
    assert "weight" not in same["items"][0] and same["version"] == d["version"]
    weighted = put(api, same, items=[{**items[0], "weight": 0.7}, *items[1:]])
    assert weighted["items"][0]["weight"] == 0.7 and weighted["version"] != d["version"]
    api.add_session()
    sent = []
    runner = train_runner([250])
    colab.job_runner = lambda job, script, files: sent.append(json.loads(files["job.json"])["images"]) or runner(job, script, files)
    job = submit(api, "dataset.train", dataset=d["id"], steps=250)
    api.run_all()
    assert api.world.jobs.get(job["id"])["state"] == "succeeded"
    assert [i["weight"] for i in sent[0]] == [0.7, 1, 1, 1, 1]


def test_output_copies_into_inputs_with_sha_check(api):
    job = api.world.jobs.create("gen.image", {"workflow": "krea-txt2img"}, "user", None)
    data = b"generated-picture"
    files = api.world.config.outputs_dir / job["id"] / "files"
    files.mkdir(parents=True)
    (files / "o.png").write_bytes(data)
    api.world.jobs.update(job["id"], outputs=[{"name": "o.png", "sha256": hashlib.sha256(data).hexdigest()}])
    r = api("POST", "/inputs/from-output", json={"job": job["id"], "name": "o.png"})
    assert r.status_code == 201, r.text
    assert r.json()["ref"] == "input:" + hashlib.sha256(data).hexdigest()
    assert api("POST", "/inputs/from-output", json={"job": job["id"], "name": "x.png"}).status_code == 404
    (files / "o.png").write_bytes(b"changed")
    assert api("POST", "/inputs/from-output", json={"job": job["id"], "name": "o.png"}).status_code == 409


@pytest.fixture
def llm(monkeypatch):
    from world_maker.kinds import prompt
    answers, seen = [], []
    monkeypatch.setattr(prompt, "unavailable", lambda world, m: None)

    def call(ctx, m, system, user, paths=None, references=()):
        seen.append((system, user, list(paths or {})))
        return answers.pop(0)
    monkeypatch.setattr(prompt, "call_model", call)
    return answers, seen


def vision_model(api):
    from world_maker.kinds import prompt
    return next(m["name"] for m in prompt.models(api.world) if m.get("vision") and not m.get("session"))


def test_caption_fills_empty_only_and_keeps_human_edits(api, llm):
    answers, seen = llm
    refs = [upload(api, bytes([i]) * 10, f"{i}.png") for i in range(3)]
    d = put(api, new(api), items=[{"ref": refs[0], "caption": "kept"}, {"ref": refs[1]}, {"ref": refs[2]}])
    job = submit(api, "dataset.caption", dataset=d["id"], model=vision_model(api))
    assert api.world.jobs.get(job["id"])["conditions"]["count"] == 2
    # 접수 뒤 사람이 2번 캡션을 직접 쓴다 — 작업은 그것을 덮지 않는다.
    put(api, api("GET", f"/datasets/{d['id']}").json(),
        items=[{"ref": refs[0], "caption": "kept"}, {"ref": refs[1], "caption": "by hand"}, {"ref": refs[2]}])
    answers.extend(["  close-up,\n smiling  ", "full body, street"])
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"] == {"dataset": d["id"], "changed": 1, "kept": 1}
    items = api("GET", f"/datasets/{d['id']}").json()["items"]
    assert [i["caption"] for i in items] == ["kept", "by hand", "full body, street"]
    assert "identity dataset" in seen[0][0] and seen[0][1] == "Dataset purpose: identity"
    again = api("POST", "/jobs", json={"kind": "dataset.caption", "params": {"dataset": d["id"], "model": vision_model(api)}})
    assert again.status_code == 400 and "없습니다" in again.json()["detail"]


def train_runner(steps, scores=None):
    def run(job, script, files):
        assert script == "visual_train.py"
        spec = json.loads(files["job.json"])
        assert spec["name"] == "lora" and spec["config"]["config"]["name"] == "lora"
        assert all(i["caption"].startswith("sera_wm, ") for i in spec["images"])
        produced = {f"ckpt-{s}.safetensors": f"weights-{s}".encode() for s in steps}
        produced |= {f"sample-{s}-0.jpg": f"sample-{s}".encode() for s in steps}
        results = {"scores": {str(s): v for s, v in (scores or {}).items()},
                   "checkpoints": {str(s): done_files({f"ckpt-{s}.safetensors": produced[f"ckpt-{s}.safetensors"]})
                                   ["files"][f"ckpt-{s}.safetensors"] for s in steps},
                   "samples": {str(s): [f"sample-{s}-0.jpg"] for s in steps}}
        produced["results.json"] = json.dumps(results).encode()
        return {"done": done_files(produced)}, produced
    return run


def filled(api, n=5, anchor=False) -> dict:
    refs = [upload(api, bytes([i + 1]) * 10, f"{i}.png") for i in range(n)]
    return put(api, new(api), items=[{"ref": r, "caption": f"pose {i}", **({"anchor": True} if anchor and i == 0 else {})}
                                     for i, r in enumerate(refs)])


def test_train_refuses_small_or_uncaptioned_sets(api):
    small = filled(api, n=3)
    r = api("POST", "/jobs", json={"kind": "dataset.train", "params": {"dataset": small["id"]}})
    assert r.status_code == 400 and "5장 이상" in r.json()["detail"]
    d = filled(api)
    items = [{**i, "caption": ""} if k == 0 else i for k, i in enumerate(d["items"])]
    d = put(api, d, items=items)
    r = api("POST", "/jobs", json={"kind": "dataset.train", "params": {"dataset": d["id"]}})
    assert r.status_code == 400 and "캡션이 빈 항목이 1개" in r.json()["detail"]


def test_train_without_anchor_uses_last_checkpoint_and_pick_reinstalls(api, colab):
    api.add_session()
    colab.job_runner = train_runner([250, 500])
    d = filled(api)
    job = submit(api, "dataset.train", dataset=d["id"], steps=500, download=[250])
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    lora = done["result"]["lora"]
    assert done["result"]["step"] == 500 and lora.startswith("sera_wm-") and lora.endswith("-s500.safetensors")
    assert (api.world.config.loras_dir / lora).read_bytes() == b"weights-500"
    assert {o["name"] for o in done["outputs"]} >= {"sample-250-0.jpg", "sample-500-0.jpg"}
    run = api("GET", f"/datasets/{d['id']}").json()["runs"][0]
    assert run["by"] == "auto" and [c["step"] for c in run["checkpoints"]] == [250, 500]
    starts = len(colab.job_starts)
    pick = submit(api, "dataset.train", dataset=d["id"], run=job["id"], pick=250)
    api.run_all()
    assert api.world.jobs.get(pick["id"])["state"] == "succeeded"
    assert len(colab.job_starts) == starts  # 고르기는 세션을 쓰지 않는다
    run = api("GET", f"/datasets/{d['id']}").json()["runs"][0]
    assert run["step"] == 250 and run["by"] == "pick" and (api.world.config.loras_dir / run["lora"]).is_file()


def test_train_downloads_auto_and_chosen_then_fetches_rest_while_session_lives(api, colab, monkeypatch):
    from world_maker.kinds import visual
    s = api.add_session()
    colab.job_runner = train_runner([250, 500, 750, 1000], {250: 0.6, 500: 0.71, 750: 0.715, 1000: 0.5})
    d = filled(api, anchor=True)
    gets = []
    monkeypatch.setattr(visual, "PARALLEL", 2)
    original = visual._download
    monkeypatch.setattr(visual, "_download", lambda ctx, sc, jid, files, dest: gets.append(sorted(files))
                        or original(ctx, sc, jid, files, dest))
    job = submit(api, "dataset.train", dataset=d["id"], steps=1000, download=[1000])
    api.run_all()
    assert api.world.jobs.get(job["id"])["state"] == "succeeded"
    dest = api.world.config.home / "datasets" / d["id"] / "runs" / job["id"]
    # results.json 먼저, 그다음 샘플 전부 + 자동(500)·미리 고른(1000) 체크포인트만.
    assert gets[0] == ["results.json"] and "ckpt-250.safetensors" not in gets[1]
    assert {"ckpt-500.safetensors", "ckpt-1000.safetensors", "sample-250-0.jpg"} <= set(gets[1])
    run = api("GET", f"/datasets/{d['id']}").json()["runs"][0]
    assert run["session_id"] == s["id"]
    assert {c["step"]: c["local"] for c in run["checkpoints"]} == {250: False, 500: True, 750: False, 1000: True}
    assert not (dest / "ckpt-250.safetensors").exists()
    # 받지 않은 것은 pick 할 수 없고, 학습한 세션으로만 더 받는다.
    r = api("POST", "/jobs", json={"kind": "dataset.train", "params": {"dataset": d["id"], "run": job["id"], "pick": 250}})
    assert r.status_code == 400 and "fetch" in r.json()["detail"]
    for bad in ({"fetch": [500]}, {"fetch": [250]}, {"fetch": [999], "session_id": s["id"]}):
        r = api("POST", "/jobs", json={"kind": "dataset.train", "params": {"dataset": d["id"], "run": job["id"], **bad}})
        assert r.status_code == 400, bad
    fetch = submit(api, "dataset.train", dataset=d["id"], run=job["id"], fetch=[250, 750], session_id=s["id"])
    api.run_all()
    assert api.world.jobs.get(fetch["id"])["state"] == "succeeded", api.world.jobs.get(fetch["id"])["error"]
    assert (dest / "ckpt-750.safetensors").read_bytes() == b"weights-750"
    run = api("GET", f"/datasets/{d['id']}").json()["runs"][0]
    assert all(c["local"] for c in run["checkpoints"]) and run["step"] == 500
    pick = submit(api, "dataset.train", dataset=d["id"], run=job["id"], pick=250)
    api.run_all()
    assert api.world.jobs.get(pick["id"])["state"] == "succeeded"


def test_fetch_after_session_ends_is_discarded(api, colab):
    s = api.add_session()
    colab.job_runner = train_runner([250, 500])
    d = filled(api)
    job = submit(api, "dataset.train", dataset=d["id"], steps=500)
    api.run_all()
    api.world.sessions.update(s["id"], state="stopped")
    r = api("POST", "/jobs", json={"kind": "dataset.train",
                                   "params": {"dataset": d["id"], "run": job["id"], "fetch": [250], "session_id": s["id"]}})
    assert r.status_code == 400 and "폐기" in r.json()["detail"]


def test_train_with_anchor_picks_by_score(api, colab):
    api.add_session()
    colab.job_runner = train_runner([250, 500, 750], {250: 0.6, 500: 0.71, 750: 0.715})
    d = filled(api, anchor=True)
    job = submit(api, "dataset.train", dataset=d["id"])
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["step"] == 500


def test_loras_list_origin_and_usable_workflows(api, config):
    """우리가 학습한 LoRA는 출처와 쓸 수 있는 워크플로가 붙는다 — 화면이 모델별로 거르고 설명한다."""
    from world_maker.kinds.dataset import lora_file
    d = new(api, name="비 오는 골목", purpose="style", style="moss", trigger="rainy_wm")
    for name in (lora_file("rainy_wm", d["id"], 2750), "sera-krea2-s1500.safetensors", "armV5.safetensors"):
        (config.loras_dir / name).write_bytes(b"x")
    by = {lo["name"]: lo for lo in api("GET", "/loras").json()}
    mine = by[lora_file("rainy_wm", d["id"], 2750)]
    assert mine["style"] == "moss" and mine["workflows"] == ["moss-image-edit", "moss-txt2img"]
    assert mine["about"] == "비 오는 골목 데이터셋 · 화풍 · 트리거 rainy_wm · 2750스텝"
    assert by["sera-krea2-s1500.safetensors"]["workflows"] == ["krea-txt2img"]
    assert "workflows" not in by["armV5.safetensors"]  # 출처 모름 — 화면은 어디서나 보여 준다
