---
description: 작업(job) 접수·고정 조건·줄(lane)별 워커·kind 등록 구조와 공장 kind·굽기 kind가 거기에 걸리는 방식
---

# 작업 모델과 줄(lane)

공장은 새 실행 체계를 만들지 않고 기존 작업 모델 위에 kind를 얹었다(`factory.generate`·`factory.audit`, 굽기 `kiln.bake`([[kiln-bake-job]]), 그것들을 차례로 접수하는 `pipeline.run`([[pipeline-run-job]])). 사용자(UI)와 Muse(API)가 같은 작업 객체를 만들고 움직인다는
원칙은 `spec/api.md`의 "작업 모델"과 "신뢰 모델" 절에 있다. 세션을 쓰는 kind가 어느 세션에서 어떤 차례로 도는지는 [[session-selection]], 세션이 가질 모델은 [[session-model-provisioning]]에 있다.

## 구성요소

| 위치 | 책임 |
|---|---|
| `server/world_maker/core.py` `World` | 저장소·Monitor·허브·팩 저장소·kind 레지스트리를 묶는다. `submit`이 `check_params` → `Kind.validate` → `JobStore.create`를 접수 잠금(`admit`) 안에서 한다. `confirm`·`cancel`이 게이트 규칙(user 전용)을 적용한다 |
| `core.py` `Kind` | `{name, handler, validate, needs_session, gate, params, prepare, lane, uses_session}`. `params`는 키 → 타입 스키마, 그 밖의 키는 접수 거부. `uses_session(job)`은 `needs_session`이 아닌 kind(`prompt.write`)가 작업별로 세션 사용 여부를 답하며 `World.uses_session`이 읽어 세션 고르기와 줄 고르기에 쓴다([[session-selection]]) |
| `server/world_maker/kinds/__init__.py` `register_all` | 모든 kind 등록. 새 kind는 여기서 등록하고 게이트 사유도 여기서 단다 |
| `server/world_maker/store.py` | `Store`(파일 하나 = 레코드 하나, 파일을 먼저 쓰고 성공해야 메모리에 반영), `JobStore` |
| `server/world_maker/worker.py` | 줄마다 워커 하나. 줄 안에서는 재개할 `running` → 오래된 `queued` 순서. 차례마다 `World.admit` 안에서 작업 고르기 → 세션 고르기 → `running`·`session_id` 기록을 한 덩어리로 한다. `JobContext.sleep`은 취소가 요청되어 있으면 `Cancelled`를 낸다 |

## 접수 시점에 고정하는 것

`Kind.validate`가 `{conditions, plan}`을 돌려주면 작업 기록에 그대로 남는다. 작업이 성공하든 실패하든 같은 조건으로 비교·복제할 수 있고,
실행은 접수 시점의 계획만 따른다. `plan`은 API로 내보내지 않는다(`app.py`의 `_public_job`). 공장에서는 `factory.generate`가
템플릿 스냅샷과 입력 SHA-256을, `kiln.bake`가 팩 버전·회차·이어받을 어댑터를, `pipeline.run`이 정지점·횟수 한도를 고정한다(`fix`가 있으면 생성 작업은 그 근거 파일의 SHA-256도 고정한다). `prompt.write`는 `conditions{mode, references}`와 레퍼런스의
`mime`·첨부 이름을 고정하고, `gen.image`·`gen.ab`는 `prompt_job`을 받으면 원천 작업의 레퍼런스 사본을 `conditions`에 고정한다([[prompt-from-references]]).

## 줄(lane)

| 줄 | kind | 의미 |
|---|---|---|
| `gen` | `gen.image`, `gen.ab`, `kiln.bake`, `session.change_models`, 세션 LLM을 쓰는 `prompt.write` | **세션을 쓰는 일은 이 줄에서 하나씩** 돈다(그림·영상, 학습, 모델 바꾸기, 세션 LLM). 줄은 작업마다 `World.lane_of`가 정한다([[session-selection]]) |
| `control` | `session.stop` | 세션 종료(게이트 없이 즉시 실행). 사람·Muse가 접수하되(직접 사용 표시가 있는 세션은 Muse의 접수를 `validate_stop`이 거절), 유휴 세션에 대해 서버가 `created_by: "server"`로 접수한다([[session-idle-stop]]) |
| `factory` | `factory.audit` | 로컬 파일만 읽는 감사 |
| `factory-gen` | `factory.generate` | 로컬 명령 생성 |
| `provision` | `session.start` | 세션 시작 (`session.stop`의 `control`과 분리). 열린 시작은 하나 |
| `prompt` | `prompt.write`(세션 LLM이 아닌 것) | 프롬프트 쓰기: 로컬 명령이나 외부 API 호출, 세션 불필요라 그림과 동시에 돈다(대기 중 `queued`·재개 `running` 모두). 레퍼런스 그림 계약은 [[prompt-from-references]] |
| `pipeline` | `pipeline.run` | 무인 실행: 자식 작업(생성·감사·굽기)을 접수하고 끝날 때까지 기다린다. 줄마다 워커가 하나라 실행은 한 번에 하나씩 돈다([[pipeline-run-overview]]) |

지금 게이트(`Kind.gate`)가 달린 kind는 없다. 게이트 장치(`awaiting_confirm`, user 전용 확인·거절·취소)는 `World.confirm`·`World.cancel`에 남아 있다.

`create_app`은 등록된 kind의 줄 집합마다 `Worker`를 만든다. 생성 줄이 외부 명령이나 원격에 묶여도 확인된 세션 종료와 팩 감사는
별도 줄에서 돈다("제어는 생성 뒤에 줄 서지 않는다"). 작업 하나의 실패는 그 작업만 끝내고 큐는 계속 돈다. 상태 기록 자체가 실패한 작업은
실패로 확정하지 않고 잠시(`retry_after`, 기본 5초) 건너뛰었다가 다시 시도한다.

## 취소의 해석

`Worker._end`는 **취소 요청이 기록된 작업이면 어떤 예외로 끝났든 `cancelled`**로 처리한다. 서버 종료 같은 다른 원인은 취소가 아니므로 생성
백엔드가 그 경우 취소 예외를 던지지 않도록 분류한다([[generate-and-command-backend]]). 대기 방식은 [[event-pipeline]]. `pipeline.run`은 취소되면 열린 자식 작업에도 `World.cancel`을 요청하고, 서버 종료는 취소가 아니라 "서버 종료" 사유의 실패로 끝난다([[pipeline-run-job]]).

## 기다림이 남은 곳

`kinds/gen.py`(ComfyUI 결과 대기, 모델 받기 확인), `kinds/session.py`(종료 확인·요금), `kinds/kiln.py`(사이드카 학습 상태 읽기, 취소·서버 종료에 깨어난다)는 원격을 다시 확인하는 간격이 남아 있다. 외부가 알림을
주지 않기 때문이고 설계는 이를 의도적으로 제외했다. `ctx.sleep`은 취소 요청이 기록되어 있으면 `Cancelled`를 내고(부르는 곳마다 `check_cancel`을 붙이지 않는다), 허브가 닫히면 바로 돌아온다.
그중 종료를 스스로 판정하지 않는 반복(세션 종료 확인, 요금 조회 `verify_billing`, `_run_prompt`, 모델 받기 확인 `ensure_models`)은 `sleep_interval`로 기다려, 서버를 끄는 동안에도 간격을 지킨다([[event-pipeline]]). 학습과 세션 시작의
대기는 종료 때 바로 돌아오는 `sleep`에 기대어 종료를 알아채므로 `ctx.sleep` 그대로다. 서버가 먼저 끝나 `running`으로 남은 작업이
다음 시작 때 다시 실행되는 동작은 바뀌지 않았다.
