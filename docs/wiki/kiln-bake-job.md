---
description: kinds/kiln.py의 kiln.bake 작업 — 접수 조건, 맞는 세션의 사이드카에서 도는 단계 순서, 종료·결과 대기와 회수, 성공 못 하고 끝날 때의 종료 요청, 재개 규칙, 결과와 실패의 구분
---

# `kiln.bake` 작업

`server/world_maker/kinds/kiln.py`(`validate`, `run`). `server/world_maker/kinds/__init__.py`에서 params `{pack, model, gpu, resume, session_id}`(`resume`은 이어 학습용 선택, [[kiln-resume-rounds]]. `session_id`는 선택)로 등록되고 **세션이 필요한 작업**이다. 게이트 없음이고 줄은 기본 `gen`이다. 세션을 쓰는 다른 일(그림·세션 LLM·모델 바꾸기)과 한 줄에서 하나씩 돈다([[session-selection]], [[job-model-and-lanes]]).
학습은 이제 자기 런타임을 열지 않는다. 예전의 `kiln` 줄, `wm-kiln` 런타임, GPU 재시도(`World.gpu_retries`), 끝의 해제·요금 0/hr 확인, 학습용 `colab` CLI는 없어졌다. 맞는 GPU의 세션이 없으면 접수한 사용자·에이전트의 명령으로 `session.start`가 열린다(같은 규칙). 확인 주기는 `World.kiln_poll`(60초)이고 테스트는 줄여 쓴다(`server/world_maker/core.py`). 전체 맥락은 [[kiln-bake-overview]].

## 접수 (`validate`)

`Packs.lock` 안에서 다음을 보고 하나라도 어긋나면 400이며 원격을 부르지 않는다.

1. 팩 `stages.S5 == "확정"`.
2. `profile.resolve(model, gpu, resume=…)`가 통과(모르는 모델·GPU는 거부, [[kiln-colab-runtime]]).
   `resume`이 있으면 그 런이 팩의 `last_run`이고 지금 팩 버전·같은 모델이며 불합격(`verified` 참, `pass` 거짓)이어야 한다.
3. 열린 `kiln.bake`가 없음.
4. `package.load` 오류 없음. 감사는 그룹 누락을 경고로만 보지만 굽기는 오류로 본다(문항 id·키워드를 짚는다). 감사 ok인 팩도 여기서 걸릴 수 있다([[kiln-core-and-scoring]]).

`session_id`를 주면 `World.submit`이 그 세션이 활성이고 열린 종료가 없는지 확인한다. 통과하면 `conditions = {pack_version, dataset_version, model, gpu, train, round, resume, inputs: {네 입력: sha256}}`(`round`는 처음 1, `resume`은 `{run, adapter{sha256, bytes}}` 또는 `null`)를 접수 시점에 고정한다. 필요한 GPU는 `conditions.gpu`다(`World.required_gpu`).

## 실행 (`run`) — 단계 순서

작업의 `runtime` 체크포인트에 `phase`를 남기며 간다: `build` → `train` → `collect` → `collected`. 세션은 워커가 고른 것(`ctx.session`)이고 사이드카가 없으면 "학습에는 사이드카가 있는 세션이 필요합니다"로 실패한다.

1. **로컬 빌드** (`phase=build`): `Packs.lock` 안에서 지금 팩 버전과 입력 SHA-256이 `conditions`와 같은지 본다. 다르면 실패.
   `build.build`의 `version`이 `conditions.dataset_version`과 같음을 확인한 뒤 `Packs.write_dataset_build`로 `dataset-build/<버전>/`을 쓴다([[pack-builds-and-runs]]).
1′. **어댑터 대조**(이어 학습만): 디스크의 앞 런 `adapter.tar`를 접수 때 고정한 크기·SHA-256과 대조한다. 다르면 GPU를 넘기기 전에 실패한다.
2. **GPU 넘기기**: `handoff(ctx, "kiln")`. 이 줄부터 실패·취소는 학습 프로세스 종료를 요청한다(아래). 사이드카가 다른 GPU 프로세스(ComfyUI·Ollama)를 끝낸 뒤 반환한다([[session-gpu-handoff]]).
3. **계정 잔액 시작값**: `_balance`가 `world.billing.usage()`로 `cu_start`를 읽는다. 못 읽으면 `None`이며 학습은 막지 않는다. 학습 자료(코드·채점 모듈·job)와 `job.json`의 `out`은 작업 폴더 `/content/kiln/<작업 id>`다.
4. **올리기·시작** (`phase=train`): `kiln.remote.start`가 코드·`kiln_scoring.py`·`job.json`(이어 학습이면 앞 어댑터 `resume.tar`)을 사이드카로 SHA-256 대조하며 올리고 `POST /kiln/start`를 부른다. 올리기 실패는 작업 실패다.
5. **기다림**(`_wait_result`): `kiln_poll`초마다 `remote.state`로 사이드카의 학습 상태를 읽는다. 아직 `running`이면 기다린다. 프로세스가 끝났고 결과가 `done`이거나 `error`면 그것을 돌려준다. **끝났는데 결과가 없으면** "학습 프로세스 종료 뒤 결과 없음 (종료 코드 N)"으로 실패한다. 상태를 `GONE_AFTER`(3)번 연속 읽지 못하면 실패한다. `error`면 단계와 오류를 적어 실패한다(`kiln_train.py`가 쓴 `error.json`). 대기 내내 취소와 `world.events.closed`(서버 종료)를 본다.
6. **회수** (`phase=collect`): `remote.collect`로 `results.json`·`adapter.tar`를 사이드카에서 내려받아 SHA-256·크기를 대조해 `outputs/<작업 id>/collected/`에 둔다. 내려받기 실패는 `kiln_poll`초 기다려 다시 하고 `GONE_AFTER`번 안에 안 되면 실패한다. 불일치는 실패이고 런을 등록하지 않는다. 취소·서버 종료는 재시도 오류로 바꾸지 않는다.
7. **끝** (`phase=collected`, `cu_end` = 회수 뒤 계정 잔액): `_finish`가 회수한 자료만 읽어 `verify.verify` → `report.verdict` → `report.render`, `meta.json`(회차 `round`, 이어받은 런 `resumed_from` 포함)을 만들고(`meta` 체크포인트) `Packs.record_run`으로 등록한다. 작업 결과 폴더에도 `report.md`·`results.json`·`integrity.json`·`run.json`을 `emit`으로 남긴다. 이전 런과의 오염 검사는 `Packs.previous_runs`로 한다(자기 자신은 뺀다). 끝난 뒤 세션은 활성으로 남아 다음 작업이 쓴다.

결과: `{pack, run, pack_version, dataset_version, model, gpu, gpu_name, verified, pass, by_type, cu_used, train_seconds}`. 런 메타·결과에서 `attempts`, `billing_verified`, 요금 확인 필드는 빠졌다. `cu_start`·`cu_end`는 학습 시작 전·회수 뒤 계정 잔액(못 읽으면 `null`)이고 `cu_used`는 그 차이라 같은 시간에 돈 다른 런타임의 사용분이 섞인다.

## 성공과 실패의 구분

| 경우 | 작업 상태 | 런 |
|---|---|---|
| 합격 | `succeeded`, `pass: true` | 등록 |
| 불합격 | `succeeded`, `pass: false` | 등록 |
| 무결성 불일치 | `succeeded`, `verified: false`·`pass: null`, 리포트에 실패 기록 | 등록 |
| GPU 넘기기 실패, 학습 단계 실패(`resume` 단계 포함), 종료 뒤 결과 없음, 어댑터 대조·올리기 실패, 회수 불일치, 원본 변경 | `failed` | 없음 |

## 성공하지 못하고 끝나면 그 작업이 학습 프로세스 종료를 요청한다

`run`의 `finally`는 `owns_process`(GPU를 넘기기 직전부터 참)이고 `completed`가 아니면 `sidecar.kiln_stop(작업 id)`을 부른다. 실패·취소·서버 종료·예상 못 한 오류 모두 같다. 요청이 실패해도 작업 결과는 그대로이고 로그만 남는다. 이 정리는 예전에 `gen._cleanup_prompts`가 맡던 자리와 같은 원칙(작업 수명 경계에서 정리)이다. `RuntimeError`(원격 업로드·상태 오류)는 `JobError`로 바꿔 사유를 보존한다. 서버 종료는 취소가 아니므로 `failed`로 남고, 취소는 user·agent 모두 할 수 있다.

## 재개

앱이 죽었다 다시 뜬 `running` 작업은 기록의 세션을 상태와 상관없이 넘겨받는다. `phase`로 정한다.

- `build` 이전·`build`: 처음부터 다시 한다(세션이 필요하다).
- `train`·`collect`: 세션 사이드카로 `kiln_stop`을 요청한 뒤(사이드카에 닿지 않으면 로그만) "중단된 학습(phase)은 이어받지 않습니다. 같은 조건으로 다시 접수하세요"로 실패한다. 세션이 닫혔거나 열린 종료가 있어도 이 정리 경계까지 닿는다. 자동 재시도 없음.
- `collected`(회수가 끝남): **세션 없이** PC에 받아 둔 자료로 `_finish`부터 마친다. `meta` 체크포인트가 있으면 같은 메타로 멱등 등록한다(`Packs.record_run`).

## 테스트

`tests/test_kiln_bake.py`, `tests/test_kiln_remote.py`, `tests/test_kiln_train.py`가 사이드카 대역·가짜 backend로 학습 흐름을 다룬다. 설계가 정한 테스트 범위는 끝에서 끝까지, 노트북으로 등록한 세션에서의 학습, 앞 회차 결과를 읽지 않음, 종료 뒤 결과 없음, 내려받기 한 번 실패 뒤 성공, 실패·취소 때 종료 요청, 재개 규칙이다(이 위키는 개별 테스트 이름을 대조하지 않았다). 이 위키 작성 때 테스트를 실행하지 않았다.
