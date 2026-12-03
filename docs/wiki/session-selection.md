---
description: 세션을 쓰는 일이 gen 줄에서 하나씩 도는 구조와 세션 고르기, 맞는 세션이 없을 때 여는 법, 직접 사용·유휴 종료가 묶인 작업을 보는 방식
---

# 세션 고르기·열기

세션은 여러 작업이 **차례로** 쓴다. 이 페이지는 그 차례를 만드는 줄, 작업의 세션 고르기, 맞는 세션이 없을 때 작업이 세션을 여는 법을 설명한다. 순차 사용은 기존 `gen` 줄(워커 하나)로 성립시키고, 동시 사용을 조율하는 장치는 두지 않았다(사용자 결정: "작업 하나가 끝나면 다음 작업이 리소스를 사용하는 개념"). 모델은 [[session-model-provisioning]], GPU는 [[session-gpu-handoff]], 작업 줄의 일반 구조는 [[job-model-and-lanes]]에 있다.

## 한 줄

- 세션을 쓰는 일 — `gen.image`, `gen.ab`, 세션 LLM의 `prompt.write`, `kiln.bake`, `session.change_models` — 은 모두 `gen` 줄에서 하나씩 돈다. 세션이 둘이어도 차례로 돈다(병렬은 요구되지 않았다).
- 줄은 작업마다 정한다. `World.lane_of(job)`(`server/world_maker/core.py`)은 세션 LLM을 쓰는 `prompt.write`를 `gen`으로, 그 밖의 `prompt.write`(외부 API·로컬 명령)는 등록된 `prompt` 줄로 돌려준다. `Worker.run_once`는 `JobStore.next_runnable(skip, accept)`의 `accept`로 이 판정을 넘긴다(`server/world_maker/worker.py`, `server/world_maker/store.py`). `session.start`는 `provision`, `session.stop`은 `control`, 파이프라인·공장은 각자의 줄이라 그대로다.
- **고르기와 `running`·`session_id` 기록은 `World.admit` 안에서 한 덩어리다.** `run_once`가 `admit` 안에서 `next_runnable` → `_prepare`(세션 고르기 + `running` 전이)를 한다. 줄 밖에서 세션 상태를 바꾸는 쪽(유휴 종료, 직접 사용 표시, 종료 접수)이 이미 `admit` 아래라서, 예전처럼 워커가 `admit` 밖에서 고르면 고른 세션이 그 사이 닫히거나 표시가 켜질 수 있었다.
- 한 줄이라 차례 사이에는 세션 일이 돌지 않는다. 그래서 "일하는 중이면 끝나는 즉시 바꾼다"가 따로 장치 없이 성립한다(아래).
- 사용자·에이전트의 `prompt.write` 외부 호출이 그림과 동시에 도는 것은 그대로다.

## 세션 고르기 (`World.pick_session`)

`None`을 돌려주면 그 작업은 이번 차례에 건너뛰고 다시 후보가 된다(직접 사용·다른 GPU 시작을 기다림).

- **쓸 수 있는 세션**: 활성, 사이드카(`sidecar_url`·`sidecar_token`) 있음, 열린 `session.stop` 없음(`World.stopping`), 직접 사용 표시 없음, 필요한 GPU가 세션 `gpu`에 대소문자 무시로 들어 있음(`runtime.check_gpu`와 같은 규칙). 그 가운데 가장 최근 것이다.
- **필요한 GPU**(`World.required_gpu`): 그림·영상은 워크플로의 `"gpu"`(없으면 `A100`, `workflows/smoke-txt2img.json`은 `L4`), 세션 LLM은 `A100`, 학습은 `conditions.gpu`.
- **명령에 `session_id`가 있으면 그 세션만.** 접수 때(`World.submit`) 활성이 아니거나 열린 종료가 있으면 거절하고, 차례에 그러면 실패한다. 직접 사용 중이면 표시가 꺼질 때까지 기다린다. `session.change_models`는 `session_id`가 필수이고 GPU 대조를 하지 않는다.
- **이어 가는 `running` 작업**은 기록의 세션을 상태와 상관없이 넘겨받는다(고르기·열기 없음). 세션이 없거나 닫혔으면 작업이 처리한다(그림은 원격이 닿지 않아 실패, 학습은 [[kiln-bake-job#재개]]).
- 사이드카가 없는 세션(수동 등록 등)은 자동으로 고르지 않는다. 학습 자료 전송이 사이드카로 하므로 노트북으로 연 세션에서도 학습이 되는 대신 사이드카가 필수다.

## 맞는 세션이 없으면 그 작업이 연다

`session_id`가 없는 작업이 쓸 수 있는 세션을 못 찾으면(`pick_session` 뒤쪽):

1. 이미 `runtime.start`가 적혀 있으면 그 시작을 본다. 실패·취소로 끝났으면 이 작업도 그 이유로 실패하고, 아직 끝나지 않았으면 기다리고, 성공했으면 아래 후보 찾기를 다시 한다(시작이 런타임 소유를 세션에 넘긴 뒤에만 쓴다).
2. 열린 `session.start`가 있고 **같은 GPU**면 합류해 기다린다(시작은 하나). **다른 GPU**면 새로 접수하지 않고 그 시작이 끝날 때까지 기다린다. 열린 시작이 없으면 `session.start {gpu}`를 **그 작업의 명령자로 접수**한다.
3. 접수·합류한 시작의 id를 그 작업의 `runtime.start`에 적고 두 작업 로그에 서로를 남긴다("이 작업에 맞는 GPU(G)의 세션을 엽니다 — …").

원칙은 "런타임도 모델도 필요할 때 갖춘다. 일을 명령하는 것은 늘 사용자나 에이전트이고, 세션을 열고 바꾸는 것은 그 명령을 수행하는 일의 일부"다(사용자 결정). 시스템이 스스로 시작하는 것이 아니다. 열기로 접수한 시작이 실패하면 기다리던 쪽도 실패하고 다시 접수하지 않는다.

세션 수 상한은 없다. 다른 GPU가 필요한 작업은 세션을 하나 더 열고, 쓰지 않게 된 세션은 유휴 자동 종료로 닫힌다([[session-idle-stop]]). 예전의 동시 세션 상한(`session_limit`)·상한 대기(`_wait_capacity`)·바꿔 열기(`World.replace_session`)는 2026-11-28에 없앴다.

## 세션 시작의 이름과 등록

`kinds/session.py`의 `run_start`(다시 잡기 [[session-start-gpu-retry]], 전달 확인 [[session-start-delivery]])가 열고, 접수 조건 `validate_start`는 서버가 tailnet에 열려 있고(`app_url`) GPU와 Tailscale 키가 맞는지, 열린 시작이 하나뿐인지 본다. 빌드는 없다: `session.start {gpu}`(기본 `A100`, `colabcli.GPUS`).

- 런타임 이름은 시작 작업마다 따로다: `colabcli.session_name(job_id)` = `wm-` + 작업 id를 소문자·숫자·`-`로 바꾼 것(`store.new_id`의 `_`는 tailnet 호스트 이름에 못 쓴다). CLI 세션 이름, 런타임 로그(`<데이터 디렉터리>/colab-cli/<이름>.log`), tailnet 호스트 이름이 모두 이것이다.
- 시작은 `host`가 자기 런타임 이름인 활성 세션을 자기 등록으로 본다(`run_start`의 `s.get("host") == name`). 예전의 `before`와 "같은 빌드" 판정을 대신하며 재개 `waiting`도 같다. 다른 세션이 먼저 등록돼도 섞이지 않는다.
- 등록 본문은 `name`, `comfy_url`, `sidecar_url`, `sidecar_token`, `gpu`(런타임이 `nvidia-smi`로 읽은 이름). 세션 기록·`public_session`에 `build`·`models_pending`·`models_error`·`llm_*`는 없고 `gpu`가 있다.
- 런타임을 만드는 길은 `session.start` 하나다. 터미널의 `world-maker colab up [--gpu G]`(`colabcli.up`)도 `colab new`를 하지 않고 떠 있는 서버에 사용자 토큰으로 `session.start`를 접수한 뒤 그 로그를 보여 준다(서버에 닿지 못하면 그 이유로 끝). `colab stop --name <런타임 이름>`은 비상 해제로 남아 있다.

## 묶인 작업과 직접 사용·유휴 종료

`World.bound_sessions(jobs)`가 한 곳에서 세션이 묶였는지 판정한다. 끝나지 않은 작업 가운데 **작업 기록의 `session_id`나 명령 `params.session_id`가 그 세션인 것**, 그리고 끝나지 않은 작업의 `runtime.child`로 적힌 작업의 `session_id`가 그 세션인 것이다. 누가 언제 무엇을 관찰했는지와 상관없이 **기록만** 본다. 부모가 자식의 `running`을 본다는 보장이 없기 때문이다(`kinds/pipeline.py`의 `_wait_child`는 깨어났을 때 이미 끝난 자식을 볼 수 있다).

- 이 판정을 유휴 종료(`Monitor.stop_idle`, [[session-idle-stop]])가 쓴다. 유휴 종료는 묶인 작업이 있는 세션만 건너뛴다. 예전의 "세션을 쓰는 열린 작업이 하나라도 있으면 판정 안 함"과 `models_pending` 건너뛰기는 없어졌고, 다른 세션에 묶인 작업·세션이 정해지지 않은 대기 작업이 있어도 한가한 세션은 닫힌다.
- 열린 종료가 있는 세션은 고르기에서 빠지므로 다음 작업이 그 세션을 잡지 않는다.

### 직접 사용·유휴 종료

직접 사용(`direct_use_at`) 표시가 켜진 동안 그 세션은 사용자 차례다. 고르기에서 빠지고, 그 세션을 `session_id`로 적은 작업은 표시가 꺼질 때까지 기다린다. 켜기는 그 세션에 `running` 작업이 없을 때만 된다(`World.mark_direct_use`, 열린 종료가 있어도 거절). 표시를 켜면 ComfyUI로 넘기기를 함께 요청한다([[session-gpu-handoff]]). 유휴 기한 계산(10분·60분)은 [[session-idle-stop]]에 있다.

## 이어 학습의 세션 유지

`kinds/pipeline.py`의 `_bake`는 이어 학습 회차를 같은 세션에서 돌린다. 자식이 도는 동안은 자식 기록이, 끝난 뒤 소비 전까지는 파이프라인의 `runtime.child`가 세션을 묶는다. `_consume`은 자식 결과를 소비하는 **같은 기록 갱신**(`world.admit` 안)에서 자식의 `session_id`를 파이프라인 자신의 `session_id`로 적고(bake 단계만), 다음 회차 명령에 그 세션이 활성이면 `params.session_id`로 넣는다. 그래서 첫 회차가 세션을 잡은 때부터 파이프라인이 끝날 때까지 끊김 없이 묶이고, 서버를 다시 띄워도 기록 그대로다([[pipeline-run-job]], [[kiln-resume-rounds]]).

## 공용 대기와 취소

`JobContext.sleep`(`server/world_maker/worker.py`)은 취소가 요청되어 있으면 `Cancelled`를 낸다(`wait_cancel`의 결과를 버리지 않는다). 그래서 부르는 곳마다 `check_cancel`을 붙일 필요가 없다. 예전에는 `run_start`·`run_stop`·`run_add_models`·`verify_billing`·`kiln._sleep`이 저마다 `check_cancel`을 붙여야 했다. `sleep_interval`도 같은 규칙이다([[event-pipeline]]).

## 확인하지 못한 것

실제 Colab에서 GPU가 다른 작업이 세션을 하나 더 열고 남은 세션이 유휴 종료로 닫히는 흐름은 이 위키가 관찰하지 못했다. 자동 테스트는 대역으로 본다(`tests/test_colabcli.py`, `tests/test_jobs.py`, `tests/test_billing_runtimes.py`). 이 위키를 쓰며 테스트를 실행하지 않았다.
