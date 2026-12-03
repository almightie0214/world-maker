---
description: 불합격 런의 어댑터에서 이어 학습하는 굽기 — kiln.bake의 resume·round, 어댑터 올리기, kiln_train.py의 resume 단계, resume_epochs 프로필, 런 메타의 회차
---

# 이어 학습(회차) 굽기

굽기는 이전에 항상 새 어댑터에서 시작했다. [[pipeline-run-overview]]의 "불합격이면 더 학습"을 위해 한 굽기 작업(=한 회차)이 앞 런의 어댑터에서 이어 학습할 수 있게 되었다.
기본 굽기 흐름은 [[kiln-bake-job]], Colab 쪽 구성은 [[kiln-colab-runtime]]을 본다.

## 결정의 모양

- 한 회차는 `kiln.bake` 작업 하나이고 런 하나를 남긴다. 이어 굽기도 새 런이며 앞 런 폴더는 바꾸지 않는다([[pack-builds-and-runs]]).
- 회차 안에서 끊긴 학습은 그 회차만 처음부터 다시 한다. 중간 저장은 없다. 중단된 굽기 작업을 이어받지 않고 실패시키는 기존 규칙(`phase`가 `train`·`collect`, 학습 프로세스 종료를 요청한 뒤 실패)도 그대로다([[kiln-bake-job#재개]]).
- 모델을 바꿔 접수하면 앞 런에서 잇지 않고 1회차부터 굽는다(접수 조건이 같은 모델을 요구하고, [[pipeline-run-job]]은 모델이 다르면 `resume` 없이 접수).

## 접수 (`kinds/kiln.py`의 `validate`)

params `{pack, model, gpu, resume}`. `resume`은 앞 런 id이고 아래를 모두 만족해야 한다. 아니면 400이며 Colab을 부르지 않는다.

- 그 런이 팩의 `last_run`이다. `pack_version`이 지금 팩 버전이다. `model`이 이번 모델과 같다. `verified`가 참이고 `pass`가 거짓이다(불합격만 이어 학습한다. 판정 없음·합격은 안 된다).
- `profile.resolve(model, gpu, resume=True)`가 `train.epochs`를 `resume_epochs`로 바꾼다.
- `conditions`에 `round`(처음 1, 이어 굽기는 앞 런 `round` + 1)와 `resume`(`{run, adapter: {sha256, bytes}}` 또는 `null`)이 더해진다. 어댑터의 해시·크기는 앞 런 `meta.json`에서 온다(`Packs.run_meta`).

## 실행: 어댑터 올리기

GPU를 학습으로 넘긴 뒤 `kiln/remote.py`의 `start`가 학습 자료를 올릴 때 앞 런의 `adapter.tar`를 작업 폴더의 `resume.tar`(`/content/kiln/<작업 id>/resume.tar`)로 함께 올린다. 사이드카 HTTP로 올리므로 노트북으로 등록한 세션에서도 된다.

- 경로는 `Packs.run_adapter(pack, run)`이 준다(등록된 런만. 메타가 없는 런과 작업 id 모양이 아닌 이름은 오류). 파일 무결성은 호출자가 대조한다.
- 올리기 전에 디스크의 `adapter.tar` 크기·SHA-256을 `conditions.resume.adapter`와 대조한다. 다르면 GPU를 넘기기 전에 실패한다(`kinds/kiln.py`의 `run`).
- 올리기는 `PUT /files/kiln/<작업 id>/resume.tar`이고 로컬 SHA-256을 `X-Sha256`으로 보내 사이드카가 계산한 값과 대조한다(어긋나면 `RuntimeError`). 진행 중에도 취소·서버 종료를 관찰해 요청을 끊는다([[session-runtime-review-lessons]]). 실패는 작업 실패이고 `finally`가 학습 프로세스 종료를 요청한다. 작업 폴더가 작업마다 따로라 같은 세션의 두 회차가 섞이지 않는다.
- job JSON에 `resume: {path, sha256, bytes}`가 선택 필드로 들어간다(`path`는 작업 폴더의 `resume.tar`).
- 스크립트가 `error.json {phase: "resume"}`을 쓰면 다른 학습 단계 오류와 같은 작업 실패다. 예전의 GPU 재시도 구분은 없어졌다([[kiln-colab-runtime]]).

## 스크립트 쪽 (`colab/kiln_train.py`)

단계 순서: GPU 확인 → (`resume`이 있으면) 어댑터 확인·풀기(`unpack_adapter`, 상태 `phase=resume`) → 설치 → 모델 로드 → 기준선 평가 → 학습 → 어댑터 평가 → 저장.

- `unpack_adapter`는 파일 크기·SHA-256 대조와 tar 멤버 검사(`adapter/` 아래의 파일·디렉터리만, `..`·역슬래시·콜론·링크 거부)를 한다. 어긋나면 `error.json {phase: "resume"}`만 남고 설치·로드를 하지 않는다.
- backend 계약은 `train(rows, settings, work_dir, adapter_dir=None)`. `UnslothBackend.train`은 `adapter_dir`가 있으면 `PeftModel.from_pretrained(…, is_trainable=True)`로 열어 이어 학습하고, 없으면 새 LoRA를 붙인다.
- 기준선 평가는 회차마다 다시 한다. 그래서 `results.json` 모양과 `kiln/verify.py`가 그대로이고, 헤더에 `resume_sha256`(첫 회차는 `null`)만 더해졌다.
- 이어 학습이 실제 unsloth/peft에서 도는지는 확인되지 않았다. 테스트는 가짜 backend다(`tests/test_kiln_train.py`).

## 프로필과 런 메타

- `colab/kiln.json`의 모델마다 `resume_epochs`(4)가 있다. 4는 측정 근거가 없는 시작값이다. `profile.resolve(model, gpu, resume=False)`는 `train`에서 `resume_epochs`를 꺼내고,
  `resume`이 참이면 `epochs`를 그 값으로 바꾼다. 반환된 `train`에는 `resume_epochs` 키가 없다.
- 런 `meta.json`과 팩 상세의 런 요약(`RUN_SUMMARY`)에 `round`와 `resumed_from`(앞 런 id 또는 `null`)이 있다. 이 값을 파이프라인이 읽는다([[pipeline-status-and-tab]]).

## 테스트

`tests/test_kiln_bake.py`, `tests/test_kiln_remote.py`, `tests/test_packs.py`의 `test_run_adapter_path`, `tests/test_kiln_train.py`
(`test_resume_trains_from_uploaded_adapter`, `test_first_round_has_no_adapter`, `test_resume_rejects_bad_adapter`, `test_profile_resume_epochs`). 이 위키 작성 때 실행하지 않았다.
