---
description: kinds/pipeline.py의 pipeline.run — 접수 조건, 자식 작업 대기·취소·재진입, 캐릭터 구간 단계 표와 횟수 규칙, 굽기 구간 표, 멈춤 기록과 결과
---

# `pipeline.run` 작업

`server/world_maker/kinds/pipeline.py`의 `validate`와 `run`. `server/world_maker/kinds/__init__.py`에서 params `{pack, slots, through, model, gpu}`, 세션 불필요,
게이트 없음, 줄 `pipeline`으로 등록된다. 맥락은 [[pipeline-run-overview]].

## 접수 (`validate`)

- `through`는 `STOPS = ("character", "bake")` 중 하나. `pack`과 `slots` 중 **정확히 하나**. `slots`는 `genre`·`world` 문자열만 가진 객체이고, `slots`로 시작하면
  `WORLD_MAKER_GEN_CMD`가 설정돼 있어야 한다. `pack`은 있는 팩이어야 한다(`world.packs.get`).
- 같은 팩의 열린(`queued`·`running`) `pipeline.run`이 있으면 400. 팩 id는 `runtime.pack`, 없으면 `params.pack`으로 비교한다. `slots`로 시작한 실행은 팩이 없어 이 검사 대상이 아니다.
- `model`·`gpu`는 `through`가 `bake`일 때만 받고 `profile.resolve`로 확인한다. `character`에 주면 400.
- `conditions = {through, model, gpu, tries, bake_rounds}`. `tries`는 `World.pipeline_tries`(3), `bake_rounds`는 `1 + World.bake_more`(3)이다. `character`면 `model`·`gpu`는 `null`.
  두 조정값은 `World`(`server/world_maker/core.py`)의 필드이고 테스트가 바꾼다.

## 자식 작업을 다루는 법

- 자식은 `World.submit(kind, params, 실행의 created_by)`로 접수한다. 접수가 `JobError`면 그 사유로 멈춘다(`_submit`). 접수 직후 `runtime`에 `step`과 `child`를 체크포인트한다.
- 기다림은 변경 허브의 `hub.wait(seq)`다(`_wait_child`). 조회 전에 `seq`를 읽어 조회와 대기 사이의 완료 알림을 놓치지 않는다. 타이머로 읽지 않는다([[event-pipeline]]).
- 자식이 `failed`·`cancelled`로 끝나면 그 오류를 사유로 멈춘다. 실행은 자식의 실패를 다시 시도하지 않는다. 읽을 수 없는 응답은 자식 실패가 아니라 탈락이므로
  아래 횟수 규칙으로 간다([[generate-fix-and-repair]]).
- 실행이 취소되면 `finally`에서 열린 자식을 `World.cancel`로 취소한다. 다른 오류와 취소가 겹쳐도 빠뜨리지 않는다. 허브가 닫히면(서버 종료) `JobError("서버 종료")`로 실패한다.
  이때 열린 자식은 건드리지 않는다.
- **재진입**: 프로세스가 죽어 `running`으로 남은 실행이 다시 돌면 `runtime.child`의 자식을 먼저 기다려 소비한 뒤 이어 간다. 같은 자식을 다시 접수하지 않는다(`_consume`이 자식 결과와
  소비 표식을 한 체크포인트로 고정해 중복 집계를 막는다).
- 현재 원본 확인과 자식 접수는 `world.admit`과 `world.packs.lock` 안에서 묶는다. 접수 뒤 원본이 바뀌면 생성 쪽 `Packs.write_auto`의 입력 대조가 거부한다([[pack-store-and-api]]).

`runtime`에 두는 것: `pack`, `step`, `child`, 단계별 `misses`와 `previous`(직전 자식), `repairs`, `audit`(이 실행이 한 마지막 감사), `steps`(지난 단계 목록), `stop`.

## 캐릭터 구간 (`_character` → `_next_character`)

`pack`으로 시작한 실행은 시작할 때 `runtime.pack`을 기록한다. 매 반복마다 열린 자식을 먼저 소비하고, 없으면 `Packs.get`의 지금 상태를 위에서부터 보고 **처음 맞는 일**을 한다.

| 순서 | 지금 상태 | 하는 일 (`step`) |
|---|---|---|
| 0 | 팩이 아직 없다(`slots` 시작) | `concept`: `factory.generate {target: concept, mode: auto, slots}`. `written[0]`이 팩 id가 되어 `runtime.pack`에 기록 |
| 1 | `stale`이 비어 있지 않다 | 멈춤(`at: "character"`, 재실행 필요 원본 목록) |
| 2 | `canon.md`·`canon.json`이 둘 다 없다 | `canon`. 하나만 있으면 멈춤 |
| 3 | `dataset/coverage.json`이 없다 | `coverage` |
| 4 | `generate.empty_cells`가 비어 있지 않다 | `items` |
| 5 | `eval.jsonl`·`scoring-groups.json`이 둘 다 없다 | `eval`. 하나만 있으면 멈춤 |
| 6 | S5가 `확정`이 아니다 | 이 실행이 지금 팩 버전을 감사한 적이 없으면 `audit`(`factory.audit`), 있고 오류면 `repair`(`factory.generate {target: items, mode: auto, fix: <그 감사>}`) |
| 7 | S5가 `확정` | 캐릭터 도달 |

- 생성 자식은 모두 `mode: auto`이고 이미 있는 원본은 다시 만들지 않는다. 사람이 쓴 원본을 덮어쓰거나 고치지 않는다. 정본이나 시험 문항 짝이 한쪽만 있으면 만들지 않고 멈춘다.
- 빈 셀 계산은 `generate.empty_cells` 한 곳이고 `factory.generate` 접수와 같은 계산이다.
- **횟수**(`_consume`, `_check_misses`): `concept`·`canon`·`coverage`·`eval`은 자식의 `written`이 비면 한 번 센다(읽을 수 없는 응답 포함). `items`는 `written`이 비면 세고 하나라도 쓰면
  0으로 돌려 `tries`번 **연속**일 때 멈춘다(한 호출이 모자란 만큼을 다 주지 못해도 진전이 있으면 계속한다). `repair`는 접수할 때마다 한 번 세고 `tries`번 접수한 뒤의 감사가 여전히 오류면 멈춘다.
  통과한 교체가 없으면 팩 버전이 그대로이므로 `repair` 뒤에는 `runtime.audit`를 지워 매번 재감사한다.
- **수정하기 연결**(`_generate`): 같은 단계를 다시 접수할 때 직전 자식의 `rejected`가 비어 있지 않으면 `params.fix`에 그 작업을 준다. `items`는 통과분이 있었더라도 탈락이 있었으면 준다.
- 감사 자식이 `ok`인데 S5가 `확정`이 아니면(그 사이 레지스트리가 바뀐 경우) 그 사유로 멈춘다.

## 굽기 구간 (`_bake`, `through: "bake"`)

캐릭터 도달 뒤 팩 상세의 `last_run`만 보고 정한다. 판정·열린 굽기 확인·접수는 `world.admit`과 `world.packs.lock` 안에서 한 덩어리다.

| 지금 상태 | 하는 일 |
|---|---|
| `last_run`이 없거나 그 `pack_version`이 지금 버전이 아니다 | 처음 굽기 `kiln.bake {pack, model, gpu}` |
| `last_run.pass`가 참 | 굽기 도달, 성공. 결과의 `run`이 그 런 |
| `last_run.verified`가 거짓 | 멈춤("판정 없음") |
| `last_run.model`이 `conditions.model`과 다르다 | 처음 굽기(이어 학습하지 않는다) |
| `last_run.round`가 `conditions.bake_rounds` 이상 | 멈춤("불합격 (N회차)") |
| 그 밖(불합격, 한도 안) | 이어 굽기 `kiln.bake {…, resume: last_run.run}` |

- 접수 전에 열린 `kiln.bake`가 있으면 `step`을 `bake-wait`로 두고 허브로 기다린다. 굽기 접수 조건이 "열린 굽기는 하나"이기 때문이다([[kiln-bake-job]]).
- 굽기 자식이 `failed`·`cancelled`면 그 오류로 멈춘다(`at: "bake"`). 학습은 맞는 세션에서 돌고 세션이 없으면 자식 작업이 `session.start`를 연다. 예전의 굽기 GPU 재시도는 굽기 작업 안에 더 이상 없다([[kiln-bake-job]]).
- **같은 세션으로 이어 학습**: 회차를 접수할 때 파이프라인 자신의 `session_id`가 가리키는 세션이 아직 활성이면 자식의 `params.session_id`로 넣는다. 자식 결과를 소비하는 `_consume`이 같은 기록 갱신(`world.admit` 안)에서 자식의 `session_id`를 파이프라인의 `session_id`로 옮겨 적으므로, 자식이 도는 동안은 자식 기록이, 끝난 뒤 소비 전까지는 `runtime.child`가, 소비 뒤에는 파이프라인 기록이 세션을 묶어 유휴 종료가 끼어들 틈이 없다([[session-selection#이어 학습의 세션 유지]]).
- 표는 팩의 상태만 본다. 그래서 굽기에서 멈춘 뒤 다시 접수하면 생성 자식 없이 굽기부터 가고, 자동 한도를 넘은 팩은 다시 접수해도 굽지 않고 같은 사유로 멈춘다.
  원본이 바뀌어 `last_run`의 팩 버전이 달라지면 다시 처음 굽기다.

## 멈춤 기록과 결과

- 멈춤: `_stop(ctx, at, reason, job)`가 `runtime.stop = {at, reason, job}`을 기록하고 `JobError(reason)`로 끝낸다. 작업은 `failed`다. 다른 이유로 `JobError`가 나왔는데 `stop`이 없으면
  `run`의 `except`가 지금 `step`과 열린 자식(또는 마지막 감사)을 근거로 기록한다. `at` 값은 `concept`·`canon`·`coverage`·`items`·`eval`·`audit`·`repair`·`character`(재실행 필요)·`bake` 등이다.
- 성공 결과: `{pack, through, reached, steps: [{step, job, outcome}], run}`. `run`은 굽기까지 간 실행의 합격 런 id이고 아니면 `null`.
- 작업의 `runtime`은 API로 나가지 않으므로 화면과 Muse는 [[pipeline-status-and-tab]]의 `GET /pipeline`으로 `step`·`stop`을 읽는다.

## 테스트

`tests/test_pipeline.py`(가짜 생성 백엔드·가짜 Colab): 도달, 탈락·읽을 수 없는 응답의 수정, 3번 실패 뒤 멈춤, 질문·답 진전 시 횟수 초기화, 감사 오류 수정, 기존 팩 이어 가기(원본 불변), 재실행 필요·반쯤 쓴 팩의 멈춤,
접수 거부, 취소가 자식에 전파됨, 자식 실패·서버 종료, 재진입, 굽기 구간(합격·이어 굽기·한도·재개·열린 굽기 대기·판정 없음·모델 변경·옛 버전 런). 이 위키 작성 때 실행하지 않았다.
