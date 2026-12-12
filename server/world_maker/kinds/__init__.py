"""작업 kind 레지스트리. 새 kind 는 여기서 등록한다.

비용이 나가거나 되돌리기 어려운 kind 는 gate 사유를 단다 — API 로도 우회할 수 없다.
"""

from __future__ import annotations

from ..core import Kind
from . import dataset, factory, gen, generate, kiln, pipeline, prompt, session, video, visual


def register_all(world) -> None:
    for k in (
        Kind("gen.image", gen.run_image, gen.validate_image,
             params={"workflow": str, "graph": dict, "values": dict, "session_id": str, "prompt_job": str,
                     "character": str, "characters": list, "style": str, "world": str},
             prepare=gen.prepare),
        Kind("gen.ab", gen.run_ab, gen.validate_ab,
             # graph 직접 지정은 축으로 쓸 파라미터 정의가 없어 A/B 가 성립하지 않는다 — 받지 않는다
             params={"workflow": str, "values": dict, "axis": str, "arms": list, "session_id": str,
                     "prompt_job": str, "character": str, "characters": list, "style": str, "world": str},
             prepare=gen.prepare),
        # 게이트 없음(사용자 결정): 에이전트가 혼자 띄울 수 있다. 준비가 15분까지 걸리므로 종료(control)와
        # 줄을 나눈다 — 시작이 도는 동안에도 종료는 바로 돈다.
        Kind("session.start", session.run_start, session.validate_start, needs_session=False,
             params={"gpu": str, "fit": bool}, lane="provision"),
        # 세션을 스스로 고른다: 재시작 후 '이미 stopped 된 세션'의 요금 확인을 이어 가야 해서.
        # 세션 종료는 게이트 없음 (2026-11-10): 확인을 기다리는 동안에도 CU 과금이 계속돼
        # 게이트가 보호 목적과 정반대로 작동했다. 접수 즉시 실행한다.
        Kind("session.stop", session.run_stop, session.validate_stop, needs_session=False,
             params={"session_id": str}, lane="control"),
        Kind("session.change_models", session.run_change_models, session.validate_change_models,
             params={"session_id": str, "bundles": list}),
        # 프롬프트 쓰기: 로컬 명령이나 HTTP 호출 — 세션 LLM 사용 여부는 고정된 계획으로 판정한다.
        Kind("prompt.write", prompt.run, prompt.validate, needs_session=False,
             params={"model": str, "text": str, "workflow": str, "references": list, "mode": str, "session_id": str},
             lane="prompt", uses_session=prompt.uses_session),
        Kind("factory.generate", generate.run_generate, generate.validate_generate, needs_session=False,
             params={"target": str, "mode": str, "pack": str, "cells": list, "slots": dict, "world": str,
                     "count": int, "fix": str},
             lane="factory-gen"),
        # 로컬 파일만 읽는다 — 세션이 필요 없고, 생성 줄 뒤에 줄 서지 않는다.
        Kind("factory.audit", factory.run_audit, factory.validate_audit, needs_session=False,
             params={"pack": str}, lane="factory"),
        Kind("pipeline.run", pipeline.run, pipeline.validate, needs_session=False,
             params={"pack": str, "slots": dict, "world": str, "through": str, "model": str, "gpu": str,
                     "style": str},
             lane="pipeline"),
        # S3: 레퍼런스 대량 생성(ComfyUI) → 얼굴 임베딩(사이드카 작업 칸) → 선정 → refs/refs.json (auto).
        Kind("factory.screen", visual.run_screen, visual.validate_screen,
             params={"pack": str, "style": str, "session_id": str}),
        # S4: 정체성 LoRA 학습·체크포인트 선택 → selection.json + LoKr 설치. pick은 학습 없이 고친 선택만 설치.
        Kind("factory.train_identity", visual.run_train, visual.validate_train, needs_session=False,
             uses_session=visual.uses_session_train,
             params={"pack": str, "style": str, "pick": int, "steps": int, "session_id": str,
                     "download": list, "fetch": list}),
        # 키프레임 영상: 스틸샷 후보·자동 검수 → (수동 picks) → 스틸 쌍 사이 영상화·잇기.
        # 장면 목록 쓰기: 사람 대신 LLM이 쓴다(prompt.write와 같은 모델·길). 결과는 프롬프트 검수를 통과해야 한다.
        Kind("video.storyboard", video.run_storyboard, video.validate_storyboard, needs_session=False,
             params={"model": str, "idea": str, "keyframes": int, "seconds": int, "character": str, "session_id": str},
             lane="prompt", uses_session=prompt.uses_session),
        Kind("video.stills", video.run_stills, video.validate_stills,
             params={"keyframes": list, "constants": list, "storyboard": str, "candidates": int, "character": str,
                     "style": str, "workflow": str, "values": dict, "segments": list, "judge": str,
                     "session_id": str}),
        Kind("video.render", video.run_render, video.validate_render,
             params={"stills": str, "segments": list, "picks": dict, "workflow": str, "values": dict,
                     "session_id": str}),
        # 사용자 결정: CU를 쓰지만 확인 없이 실행. 열린 학습은 validate에서 하나로 제한한다.
        # 데이터셋: 빈 캡션 채우기(비전 모델 — 세션 LLM이면 그 세션의 GPU를 넘겨 쓴다)와 LoRA 학습.
        # 학습은 CU를 쓰지만 정체성 학습과 같이 확인 없이 실행하고, 데이터셋마다 열린 학습을 하나로 제한한다.
        Kind("dataset.caption", dataset.run_caption, dataset.validate_caption, needs_session=False,
             params={"dataset": str, "model": str, "overwrite": bool, "session_id": str},
             lane="prompt", uses_session=dataset.uses_session_caption),
        Kind("dataset.train", dataset.run_train, dataset.validate_train, needs_session=False,
             uses_session=dataset.uses_session_train,
             params={"dataset": str, "steps": int, "pick": int, "run": str, "session_id": str,
                     "download": list, "fetch": list}),
        Kind("kiln.bake", kiln.run, kiln.validate,
             params={"pack": str, "model": str, "gpu": str, "resume": str, "method": str,
                     "forgetting": bool, "session_id": str, "transport": str}),
        Kind("kiln.judge", kiln.run_judge, kiln.validate_judge, needs_session=False,
             params={"pack": str, "run": str, "model": str, "session_id": str},
             lane="prompt", uses_session=kiln.uses_session_judge),
        Kind("kiln.export", kiln.run_export, kiln.validate_export,
             params={"pack": str, "run": str, "quant": str, "gpu": str, "session_id": str, "transport": str}),
    ):
        world.kinds[k.name] = k

