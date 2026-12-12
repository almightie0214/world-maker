"""키프레임 영상: video.stills(스틸 후보·자동 검수) → 수동 picks → video.render(구간 영상·잇기)."""
from __future__ import annotations

import shutil
import subprocess

import pytest
from test_visual import face_runner, pack, submit, trained  # noqa: F401  (pack은 fixture)
from world_maker.kinds import video

SEGMENTS = [{"prompt": "she turns toward the window", "seconds": 4}, {"prompt": "she walks out", "seconds": 5}]
CONST = ["navy coat", "rainy harbor"]
FRAMES = ["navy coat, rainy harbor, standing by the railing", "navy coat, rainy harbor, turning around",
          "navy coat, rainy harbor, at the gangway"]


@pytest.fixture
def joined(monkeypatch):
    """가짜 구간은 진짜 mp4가 아니므로 잇기만 바이트 이어 붙이기로 바꾼다 (진짜 ffmpeg는 아래 시험)."""
    calls = []

    def concat(paths, dest):
        calls.append([p.name for p in paths])
        dest.write_bytes(b"".join(p.read_bytes() for p in paths))
    monkeypatch.setattr(video, "concat", concat)
    return calls


def test_stills_auto_review_passes_and_renders(api, colab, pack, joined):  # noqa: F811
    trained(api, colab, pack)
    colab.job_runner = face_runner(off=("k01-c0",))  # 키프레임 1의 첫 후보는 다른 얼굴
    stills = submit(api, "video.stills", character=pack, keyframes=FRAMES, constants=CONST, segments=SEGMENTS)
    assert stills["conditions"]["character"]["lokr"].startswith("ch_haneul-krea2-")
    api.run_all()
    done = api.world.jobs.get(stills["id"])
    assert done["state"] == "succeeded", done["error"]
    result = done["result"]
    assert result["review"] == "pass" and [k["ok"] for k in result["keyframes"]] == [True] * 3
    assert "k01-c1" in result["keyframes"][1]["pick"]  # 닮은 후보를 골랐다
    assert all(k["prompt"] == f for k, f in zip(result["keyframes"], FRAMES))
    render = api.world.jobs.get(result["render"])
    assert render["kind"] == "video.render" and render["created_by"] == "agent"
    assert [p["name"] for p in render["conditions"]["picks"]] == [k["pick"] for k in result["keyframes"]]
    api.run_all()
    render = api.world.jobs.get(result["render"])
    assert render["state"] == "succeeded", render["error"]
    assert render["result"]["seconds"] == 9.0 and len(render["result"]["segments"]) == 2
    assert joined == [render["result"]["segments"]]
    final = next(o for o in render["outputs"] if o.get("final"))
    assert final["name"] == "video.mp4"
    # 구간 i는 스틸 i를 첫 프레임, i+1을 끝 프레임으로 받았다 (입력 SHA-256 기록).
    used = [(i["param"], i["sha256"]) for i in render["inputs"]]
    assert [p for p, _ in used] == ["image", "image_last", "image", "image_last"]
    assert used[1][1] == used[2][1]


def test_needs_review_waits_for_manual_picks(api, colab, pack, joined):  # noqa: F811
    trained(api, colab, pack)
    colab.job_runner = face_runner(off=("k01-",))  # 키프레임 1은 후보가 다 다른 얼굴
    stills = submit(api, "video.stills", character=pack, keyframes=FRAMES, constants=CONST, segments=SEGMENTS)
    api.run_all()
    result = api.world.jobs.get(stills["id"])["result"]
    assert result["review"] == "needs_review" and result["render"] is None
    assert result["keyframes"][1]["pick"] is None and result["keyframes"][1]["ok"] is False
    r = api("POST", "/jobs", json={"kind": "video.render", "params": {"stills": stills["id"], "segments": SEGMENTS}})
    assert r.status_code == 400 and "키프레임 1" in r.json()["detail"]
    other = result["keyframes"][0]["candidates"][0]["name"]
    r = api("POST", "/jobs", json={"kind": "video.render", "params": {
        "stills": stills["id"], "segments": SEGMENTS, "picks": {"1": other}}})
    assert r.status_code == 400 and "후보가 아닙니다" in r.json()["detail"]
    chosen = result["keyframes"][1]["candidates"][1]["name"]
    render = submit(api, "video.render", stills=stills["id"], segments=SEGMENTS, picks={"1": chosen})
    assert render["conditions"]["picks"][1] == {"index": 1, "name": chosen, "manual": True}
    api.run_all()
    assert api.world.jobs.get(render["id"])["state"] == "succeeded"


@pytest.mark.parametrize("params, message", [
    ({"keyframes": ["only one"], "constants": [], "workflow": "krea-txt2img"}, "2~16"),
    ({"keyframes": FRAMES, "constants": CONST}, "workflow를 주세요"),
    ({"keyframes": FRAMES, "constants": CONST, "workflow": "krea-txt2img", "segments": SEGMENTS[:1]}, "2개"),
    ({"keyframes": FRAMES, "constants": CONST, "workflow": "krea-txt2img", "segments": [{"prompt": "a", "seconds": 3}] * 2}, "4~5초"),
    ({"keyframes": FRAMES, "constants": CONST, "workflow": "krea-txt2img", "candidates": 9}, "1~4"),
])
def test_stills_validation(api, params, message):
    r = api("POST", "/jobs", json={"kind": "video.stills", "params": params})
    assert r.status_code == 400 and message in r.json()["detail"], r.text


def test_stills_without_character_picks_first_unchecked(api, colab, joined):
    api.add_session()
    stills = submit(api, "video.stills", workflow="krea-txt2img", keyframes=FRAMES[:2], constants=CONST, candidates=1,
                    segments=SEGMENTS[:1])
    api.run_all()
    result = api.world.jobs.get(stills["id"])["result"]
    # 얼굴 기준이 없으면 미확인 — 자동으로 영상화하지 않는다.
    assert result["review"] == "unchecked" and result["render"] is None
    assert [k["ok"] for k in result["keyframes"]] == [None, None]
    render = submit(api, "video.render", stills=stills["id"], segments=SEGMENTS[:1])
    api.run_all()
    assert api.world.jobs.get(render["id"])["state"] == "succeeded"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg 없음")
def test_concat_with_real_ffmpeg(tmp_path):
    clips = []
    for i, color in enumerate(("red", "blue")):
        clip = tmp_path / f"seg{i}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color={color}:s=64x64:d=1:r=8",
                        "-c:v", "mpeg4", str(clip)], check=True)
        clips.append(clip)
    out = tmp_path / "video.mp4"
    video.concat(clips, out)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(out)],
                           capture_output=True, text=True, check=True)
    assert abs(float(probe.stdout) - 2.0) < 0.3


def test_mcp_video_tools(api, colab, pack, joined):  # noqa: F811
    import json

    from conftest import Api
    from test_mcp_race import rpc
    trained(api, colab, pack)
    colab.job_runner = face_runner(off=("k01-",))
    muse = Api(api.world)
    muse.tokens["muse"] = api.world.config.token("muse")

    def call(name, **args):
        result = rpc(muse, "tools/call", {"name": name, "arguments": args})["result"]
        assert not result["isError"], result
        return json.loads(result["content"][0]["text"])
    [stills] = call("video_stills", character=pack, keyframes=FRAMES, constants=CONST, segments=SEGMENTS)["jobs"]
    api.run_all()
    view = call("wait", jobs=[stills], timeout=0)["jobs"][0]
    assert view["state"] == "succeeded" and view["result"]["review"] == "needs_review"
    pick = view["result"]["keyframes"][1]["candidates"][0]["name"]
    [render] = call("video_render", stills=stills, segments=SEGMENTS, picks={"1": pick})["jobs"]
    api.run_all()
    view = call("wait", jobs=[render], timeout=0)["jobs"][0]
    assert view["state"] == "succeeded" and any(o["name"] == "video.mp4" for o in view["outputs"])



@pytest.mark.parametrize("constants, frames, message", [
    (["navy coat"], ["navy coat, standing", "turning around"], "키프레임 2에 유지할 것이 빠짐: navy coat"),
    ([""], FRAMES, "constants"),
])
def test_prompt_review_blocks_stills(api, constants, frames, message):
    r = api("POST", "/jobs", json={"kind": "video.stills", "params": {
        "keyframes": frames, "constants": constants, "workflow": "krea-txt2img"}})
    assert r.status_code == 400 and "프롬프트 검수 실패" in r.json()["detail"] and message in r.json()["detail"], r.text


def test_prompt_review_ignores_case_and_allows_no_constants():
    assert video.review_prompts(["Navy Coat"], ["a NAVY COAT here", "navy coat there"], None, None) == []
    assert video.review_prompts([], ["anywhere", "elsewhere"], None, None) == []


def test_review_endpoint_is_the_one_rule_for_the_screen(api):
    def review(**body):
        r = api("POST", "/video/review", json=body)
        assert r.status_code == 200, r.text
        return r.json()["problems"]
    assert review(constants=["navy coat"], keyframes=["navy coat, a", "navy coat, b"],
                  segments=[{"prompt": "turns", "seconds": 4}]) == []
    assert review(constants=["navy coat"], keyframes=["navy coat, a", "b"], segments=[{"prompt": " ", "seconds": 4}]) == [
        "키프레임 2에 유지할 것이 빠짐: navy coat", "구간 1: 움직임(prompt)이 필요합니다."]
    assert review(constants=[], keyframes=["a", "b"], segments=[{"prompt": "x", "seconds": 9}])[0].startswith("구간 1: seconds는")
    assert not api.world.jobs.all()  # 검수만 하고 접수하지 않는다


# ---------- 장면 목록 쓰기 (LLM) ----------

GOOD = {"constants": CONST, "keyframes": FRAMES, "segments": SEGMENTS}


@pytest.fixture
def llm(monkeypatch):
    """모델 경계만 바꾼다: 차례대로 답을 돌려주고 받은 지시를 기록한다."""
    import json

    from world_maker.kinds import prompt
    answers, seen = [], []
    monkeypatch.setattr(prompt, "unavailable", lambda world, m: None)

    def call(ctx, m, system, user, paths=None, references=()):
        seen.append(user)
        answer = answers.pop(0)
        if callable(answer):  # 받은 그림 이름으로 답을 만든다 (스틸 내용 판정)
            answer = answer(list(paths or {}))
        return answer if isinstance(answer, str) else "```json\n" + json.dumps(answer) + "\n```"
    monkeypatch.setattr(prompt, "call_model", call)
    return answers, seen


def model_name(api):
    from world_maker.kinds import prompt
    return next(m["name"] for m in prompt.models(api.world) if m.get("argv"))


def test_storyboard_writes_reviewed_list_with_canon(api, pack, llm):  # noqa: F811
    answers, seen = llm
    answers.append(GOOD)
    job = submit(api, "video.storyboard", model=model_name(api), idea="harbor farewell", keyframes=3, character=pack)
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["result"]["keyframes"] == FRAMES and done["result"]["constants"] == CONST
    assert done["result"]["attempts"] == 1 and done["result"]["character"] == pack
    assert "둥근 안경" in seen[0] and "harbor farewell" in seen[0]  # 정본 외형이 지시에 들어갔다
    assert {o["name"] for o in done["outputs"]} == {"attempt-1.txt", "storyboard.json"}


def test_storyboard_retries_once_with_review_reasons(api, llm):
    answers, seen = llm
    bad = {**GOOD, "keyframes": [FRAMES[0], "turning around", FRAMES[2]]}  # 2번째에 유지할 것 빠짐
    answers.extend([bad, GOOD])
    job = submit(api, "video.storyboard", model=model_name(api), idea="x", keyframes=3)
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded" and done["result"]["attempts"] == 2
    assert "키프레임 2에 유지할 것이 빠짐" in seen[1]
    answers.extend(["not json", bad])
    job = submit(api, "video.storyboard", model=model_name(api), idea="x", keyframes=3)
    api.run_all()
    failed = api.world.jobs.get(job["id"])
    assert failed["state"] == "failed" and "2번 모두 프롬프트 검수" in failed["error"]


def test_stills_from_storyboard(api, colab, pack, llm, joined):  # noqa: F811
    answers, _ = llm
    answers.append(GOOD)
    trained(api, colab, pack)
    sb = submit(api, "video.storyboard", model=model_name(api), idea="x", keyframes=3, character=pack)
    api.run_all()
    r = api("POST", "/jobs", json={"kind": "video.stills", "params": {"storyboard": sb["id"], "keyframes": FRAMES}})
    assert r.status_code == 400 and "함께 줄 수 없습니다" in r.json()["detail"]
    colab.job_runner = face_runner()
    stills = submit(api, "video.stills", storyboard=sb["id"])
    c = stills["conditions"]
    assert c["keyframes"] == FRAMES and c["constants"] == CONST and c["character"]["pack"] == pack
    api.run_all()
    result = api.world.jobs.get(stills["id"])["result"]
    assert result["review"] == "pass" and result["prompt_review"] == "pass" and result["render"]


# ---------- 스틸 내용 검수 (그림 보는 모델) ----------

def judge_name(api):
    from world_maker.kinds import prompt
    return next(m["name"] for m in prompt.models(api.world) if m.get("vision") and not m.get("session"))


def verdict(*hidden):
    """후보 차례대로 안 보이는 유지할 것."""
    return lambda names: {"images": [{"name": n, "visible": {c: c not in h for c in CONST}}
                                     for n, h in zip(names, hidden)]}


def test_stills_content_review_picks_candidates_that_show_the_constants(api, colab, llm):
    answers, seen = llm
    api.add_session()
    answers.extend([
        verdict(["navy coat"], []),             # 키프레임 1: 첫 후보는 코트가 안 보인다 → 둘째
        "그림을 보니 둘 다 좋습니다", verdict([], []),  # 키프레임 2: 모양 오류 한 번 뒤 정상 → 첫째
        "no", "still no",                        # 키프레임 3: 두 번 다 모양 오류 → 판정 없음(통과 아님)
    ])
    job = submit(api, "video.stills", keyframes=FRAMES, constants=CONST, workflow="krea-txt2img",
                 judge=judge_name(api))
    assert job["conditions"]["judge"] == judge_name(api)
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    r = done["result"]
    assert r["content_review"] == "on" and r["face_review"] == "off" and r["review"] == "needs_review"
    k0, k1, k2 = r["keyframes"]
    assert k0["ok"] and k0["pick"].startswith("k00-c1") and k0["candidates"][0]["missing"] == ["navy coat"]
    assert k1["ok"] and k1["pick"].startswith("k01-c0") and k1["candidates"][1]["missing"] == []
    assert k2["ok"] is False and k2["pick"] is None and k2["candidates"][0]["missing"] is None
    assert "Your previous answer was rejected" in seen[2] and "navy coat" in seen[0] and "k00-c0" in seen[0]
    assert {o["name"] for o in done["outputs"] if o["name"].startswith("judge-")} == {
        "judge-k00-1.txt", "judge-k01-1.txt", "judge-k01-2.txt", "judge-k02-1.txt", "judge-k02-2.txt"}
    assert done["runtime"]["content"]["0"]  # 키프레임 단위 체크포인트(재개 때 다시 부르지 않는다)


def test_judge_must_exist_and_see_images(api, llm):
    r = api("POST", "/jobs", json={"kind": "video.stills", "params": {
        "keyframes": FRAMES, "constants": CONST, "workflow": "krea-txt2img", "judge": "nope"}})
    assert r.status_code == 400 and "판정 모델 없음" in r.json()["detail"], r.text
    from world_maker.kinds import prompt
    listed = {m["name"]: m["judge"] for m in api("GET", "/prompt-models").json()}
    assert listed == {m["name"]: m.get("vision") is True for m in prompt.models(api.world)}


def test_session_llm_judges_on_the_same_session_after_generation(api, colab, monkeypatch):
    """판정용 세션을 따로 열지 않는다: 스틸을 다 만든 뒤 같은 세션의 GPU를 LLM에 넘겨 판정한다."""
    import json
    import re

    import httpx
    from world_maker.kinds import prompt
    monkeypatch.setattr(prompt, "unavailable", lambda world, m: None)
    session = api.add_session()
    judge = next(m["name"] for m in prompt.models(api.world) if m.get("session") and m.get("vision"))
    seen = []

    def post(url, **kwargs):
        seen.append((url, list(colab.gpu_requests)))
        text = kwargs["json"]["messages"][1]["content"][0]["text"]
        names = re.findall(r"^\d+\. (\S+)$", text, flags=re.M)
        answer = {"images": [{"name": n, "visible": {c: True for c in CONST}} for n in names]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(answer)}}]})
    monkeypatch.setattr("world_maker.kinds.prompt.httpx.post", post)
    job = submit(api, "video.stills", keyframes=FRAMES, constants=CONST, workflow="krea-txt2img", judge=judge)
    api.run_all()
    done = api.world.jobs.get(job["id"])
    assert done["state"] == "succeeded", done["error"]
    assert done["session_id"] == session["id"] and len(api.world.sessions.all()) == 1  # 세션은 하나 그대로
    assert done["result"]["review"] == "pass" and all(k["ok"] for k in done["result"]["keyframes"])
    assert len(seen) == 3 and all(url.endswith(":11434/v1/chat/completions") for url, _ in seen)
    assert seen[0][1] == ["comfy", "llm"]  # 생성이 끝난 뒤 넘겼다
    assert colab.gpu_requests == ["comfy", "llm", "llm", "llm"]


def test_no_constants_means_nothing_to_judge(api, llm):
    job = submit(api, "video.stills", keyframes=["a", "b"], constants=[], workflow="krea-txt2img", judge=judge_name(api))
    assert job["conditions"]["judge"] is None and "judge" not in api.world.jobs.get(job["id"])["plan"]


def test_parse_judgement_is_strict():
    names = ["a.png", "b.png"]
    ok = '{"images": [{"name": "a.png", "visible": {"x": true}}, {"name": "b.png", "visible": {"x": false}}]}'
    assert video.parse_judgement(ok, names, ["x"]) == {"a.png": [], "b.png": ["x"]}
    for bad in ['{"images": [{"name": "a.png", "visible": {"x": true}}]}',  # 빠진 그림
                '{"images": [{"name": "a.png", "visible": {"x": "yes"}}, {"name": "b.png", "visible": {"x": false}}]}',
                '{"images": [{"name": "a.png", "visible": {}}, {"name": "b.png", "visible": {"x": false}}]}']:
        with pytest.raises(ValueError):
            video.parse_judgement(bad, names, ["x"])
