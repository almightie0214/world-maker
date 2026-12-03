---
description: 일 없이 켜진 이미지 세션을 Monitor가 10분(직접 사용 표시 시 60분) 뒤 session.stop으로 끄는 규칙 — 묶인 작업 보호, 마지막 활동, 직접 사용 표시, 한계
---

# 세션 유휴 자동 종료

Goal `session-idle-stop`과 `direct-use`에서 시작해 `session-change-models`가 보호 규칙을 바꾼 현재 상태다. 활성 이미지 세션이 일 없이 10분(`World.idle_stop_after`, 600.0초) 켜져 있으면 서버가 스스로 그 세션의 `session.stop`을 접수한다. 사용자가 "직접 사용 중"으로 표시한 세션은 기한이 60분(`World.direct_use_stop_after`, 3600.0초)이다([[session-idle-stop#직접 사용 표시와 세션별 기한]]).
접수된 작업은 사람이나 Muse가 요청한 종료와 같은 작업이다(런타임 해제, 요금 0/hr 확인은 [[billing-runtime-holders]]와 [[job-model-and-lanes]]의 `control` 줄).
계약 문장은 `spec/api.md`의 "유휴 자동 종료" 절, 운영 설명은 `docs/ops.md`·`docs/colab.md`, Muse 안내는 `docs/agent.md`에 있다.

## 왜 만들었나

- 종료를 끝내는 주체가 접수자뿐이었다. 접수자가 잊거나 기다리는 동안을 서버가 대신 판단하지 않았고, 그래서 작업 없이 켜진 세션이 요금을 계속 냈다. 설계가 인용한 기록 관찰은 세션 시간의 43%가 마지막 작업 뒤 종료 요청까지였다는 것이다(설계 자료의 수치이며 이 위키가 다시 집계하지 않았다).
- 판정은 앱이 직접 쓴 기록(작업·세션)으로 하고, 앱을 거치지 않은 사용(ComfyUI 화면 직접 조작)은 Monitor가 이미 읽는 GPU 사용률 하나로 덮는다.
- 하지 않은 것: 브라우저 탭이 열려 있는지를 사용 신호로 쓰기, 화면의 남은 시간 표시, 세션 시작 멈춤 감지, GPU 미할당 재시도. 탭을 연 채 자리를 뜨면 끌 수 없기 때문에 탭 신호는 뺐다. 표시 버튼은 뒤의 `direct-use`에서 더했다.

## 판정 (`server/world_maker/monitor.py`의 `Monitor.stop_idle`)

`Monitor._loop`가 `refresh_probes()` 뒤에 `stop_idle()`을 부른다(요금 조회와 같은 감시 주기, 기본 15초). 접수 잠금 `World.admit` 안에서 판정해,
판정 전에 접수된 작업은 반드시 보인다. 활성 세션이 없으면 작업 목록을 읽지 않는다. 원격 호출은 늘지 않고, 활성 세션이 있는 동안 주기마다 작업 목록을 한 번 읽는다.

1. **묶인 세션은 대상이 아니다.** `World.bound_sessions(jobs)`가 끝나지 않은 작업 가운데 기록이나 명령의 `session_id`가 그 세션인 것, 그리고 끝나지 않은 작업의 `runtime.child`로 적힌 작업의 `session_id`가 그 세션인 것을 모은다([[session-selection#묶인 작업과 직접 사용·유휴 종료]]). 기록만 보므로 누가 언제 무엇을 관찰했는지와 상관없다. 예전의 "세션을 쓰는 열린 작업이 하나라도 있으면 어느 세션도 유휴가 아니다"는 없어졌다. 다른 세션에 묶인 작업이나 세션이 정해지지 않은 대기 작업이 있어도 한가한 세션은 닫히고, 묶인 세션만 남는다. 세션을 쓰는 작업이 `running`으로 바뀔 때 워커가 `session_id`를 같은 `admit` 안에서 기록하므로(고르기와 한 덩어리) 고르기와 유휴 종료 판정 사이에 끼어들 틈이 없다.
2. 세션마다: 사이드카(`sidecar_url`·`sidecar_token`)가 없으면 대상이 아니다(해제를 요청할 수 없다). 모델 준비 상태(`models_pending` 등)로 따로 건너뛰지 않는다. 그 필드는 세션 기록에서 없어졌고, 모델 받기는 작업이 필요할 때 하는 일이라 받는 동안은 그 작업이 세션을 묶는다.
3. **마지막 활동**에서 그 세션의 기한 `World.idle_limit(session)`이 지났어야 한다. 마지막 활동은 다음 중 가장 늦은 시각이다.
   - 세션 기록의 `updated_at`(등록, 직접 사용 표시를 넣고 뺄 때 등).
   - `session_id`가 이 세션인 끝난 작업의 `updated_at`. 끝난 작업을 보관·복원해도 기록이 바뀐 시각부터 다시 센다. 종료를 늦출 뿐 당기지는 않는다.
   - Monitor가 이 세션의 GPU 사용률을 `BUSY_UTILIZATION`(10) 이상으로 읽은 마지막 시각(`_gpu_busy`).
   - Monitor가 만들어진 시각(`since`). 서버가 다시 뜬 직후에는 그 전의 GPU 사용을 알 수 없어 최소 10분을 기다린다.
4. 통과하면 `World.submit("session.stop", {"session_id": sid}, "server")`로 접수하고 그 작업 로그에 "유휴 자동 종료: 마지막 활동 …, N분 경과"를 남긴다. 작업의 `created_by`는 `server`다. `server`는 토큰 역할이 아니고 서버 내부 접수만 쓴다. 호출은 접수한 작업 목록을 돌려준다.

`Monitor.refresh_probes`는 probe 결과의 `sidecar.gpu.utilization`이 숫자이고 10 이상일 때 `_gpu_busy[세션 id]`에 `clock()` 시각을 기록하고, 활성이 아닌 세션의 기록은 지운다. `Monitor`의 `clock`은 생성자 인자라 테스트가 시각을 바꾼다.

종료 작업이 이미 열려 있으면 세션당 열린 종료는 하나라는 `session.stop`의 접수 규칙(`validate_stop`)이 중복을 막는다. 열린 종료 작업도 `params.session_id`로 그 세션을 묶으므로 판정이 건너뛰어 정상적으로는 두 번 접수되지 않는다. 종료가 실패해 세션이 활성으로 남으면 실패한 종료 작업의 끝 시각이 마지막 활동이 되어 10분 뒤 다시 시도한다.

## 직접 사용 표시와 세션별 기한

새 그래프를 짜느라 10분 넘게 아무것도 돌리지 않아도 세션이 꺼지지 않게, 화면 앞의 사람이 한 번 표시한다. 서버는 "사람이 고민 중"을 알 수 없어 추측하지 않고 표시를 받는다.

- **기록**: 세션 기록의 `direct_use_at`은 사용자가 버튼을 마지막으로 누른 시각이고 없으면 `null`이다(`World._put_session`이 새 기록에 `None`으로 둔다). 같은 런타임의 재등록 경로는 정해진 필드만 갱신하므로 표시를 지우지 않고, 서버가 다시 떠도 기록에 남는다.
- **시각으로 둔 이유**: 참·거짓이면 두 번째 누름에는 기록이 바뀌지 않아 `updated_at`이 그대로이고 누른 것이 활동으로 세지지 않는다. 시각이면 누를 때마다 기록이 바뀌어 위의 마지막 활동 규칙이 그대로 일한다. 감시자에 새 시각 계산이 없다.
- **기한 고르는 곳 하나**: `World.idle_limit(session)`(`server/world_maker/core.py`)이 표시가 있으면 `direct_use_stop_after`, 없으면 `idle_stop_after`를 준다. `Monitor.stop_idle`의 판정과 `World.public_session`이 싣는 `idle_stop_after`(초)가 같은 함수를 읽는다. 화면 배지의 분은 이 값에서 오며 60이라는 숫자가 `web/src/pages/sessions/Sessions.tsx`에 없다.
- **넣고 빼기**: `World.mark_direct_use(session_id, role, on)`이 `World.admit` 안에서 `Store.transition`으로 활성 세션만 바꾼다. `user`가 아니면 `PermissionError`(403)다. 넣을 때 그 세션의 열린 `session.stop`이 있거나 그 세션에 `running` 작업이 있으면 `JobError`(400)이고 빼기는 된다. 활성이 아니면 400, 세션이 없으면 `server/world_maker/app.py`의 `POST /sessions/{sid}/direct-use[?on=false]`가 404다. 판정과 같은 잠금 안이므로 표시가 먼저면 판정이 60분을 쓰고, 종료가 먼저 접수됐으면 표시가 이유와 함께 거절된다. 표시를 켜면 ComfyUI로 GPU를 넘기는 요청이 따라가며 그 대기는 잠금 밖이다([[session-gpu-handoff#직접 사용 표시와 넘기기]]).
- **사용자 차례**: 표시가 켜진 세션은 작업 고르기에서 빠지고 그 세션을 `session_id`로 적은 작업은 표시가 꺼질 때까지 기다린다([[session-selection#묶인 작업과 직접 사용·유휴 종료]]).
- **에이전트 종료 거절**: `server/world_maker/kinds/session.py`의 `validate_stop`이 역할이 `agent`이고 세션에 `direct_use_at`이 있으면 `JobError`("사용자에게 요청")로 거절한다. 문서의 당부(`docs/agent.md`)만으로는 묶음을 끝낸 에이전트의 운영 규칙대로의 종료를 막을 수 없어 접수 검증에 두었다. `POST /sessions/:id/stop`과 `POST /jobs` 모두 같은 검증을 지난다. `user`의 종료, 서버의 유휴 종료, 표시 없는 세션의 `agent` 종료는 그대로다. 세션 시작 작업의 취소·실패가 런타임을 해제하는 길(`run_start`의 정리)은 이 거절 범위 밖이다.
- **화면**(`web/src/pages/sessions/Sessions.tsx`의 `openComfy`, [[sessions-menu-ui]]): 사용자 토큰 화면에서만 카드에 **ComfyUI 열기**가 보인다. 누르면 표시를 요청하고(ComfyUI 넘기기 포함) 응답한 뒤 `comfy_url`을 새 탭으로 연다. 거절·넘기기 실패는 이유와 함께 알리고 `direct_use_error`는 카드에 보인다. `direct_use_at`이 있으면 `직접 사용 중 · 유휴 N분 뒤 종료` 배지와 **직접 사용 끝** 버튼이 보인다. 요청이 끝나면 `refreshSessions`로 다시 읽는다. (정확한 화면 동작은 `web/src/pages/sessions/Sessions.tsx`를 본다. 이 위키는 화면을 실행해 보지 않았다.)
- **하지 않은 것**: 남은 시간 표시(마지막 활동·유휴 조건을 알아야 해 세션 보기마다 작업 목록을 읽어야 하고 GPU 시각 변화를 알릴 이벤트도 없다), 탭 열림 판정, 화면에서 기한 바꾸기(두 값 모두 World 필드 기본값이다), 에이전트의 표시 넣고 빼기. 주소를 붙여 넣어 연 세션에는 표시가 없어 10분 규칙이 적용된다.
- 60분은 사용자가 따로 고르지 않은 시작값이다. 설계는 A100 분당 약 0.11 CU로 잊은 세션의 최대 손실을 약 6.6 CU로 어림했다(설계 자료의 수치이며 이 위키가 다시 확인하지 않았다).

## 세션 LLM `prompt.write`와 유휴 판정

`prompt.write`는 `needs_session`이 아니라 세션을 쓰는지가 작업마다 다르다. `server/world_maker/kinds/prompt.py`의 `uses_session(job)`은 접수 때 `plan`에 고정한 모델이 세션 모델(`model.session`)이면 참이고, 접수 뒤 `prompts/models.json`을 바꿔도 판정은 접수한 `plan`을 따른다([[prompt-from-references]]). `World.uses_session`이 이것을 읽어 그 작업을 세션 줄(`gen`)에 세우고 세션을 고른다. 고른 세션은 워커가 `running` 전이와 함께 작업의 `session_id`로 기록하므로(예전처럼 핸들러가 첫 원격 호출 전에 따로 적지 않는다) 열려 있는 동안 그 세션이 묶이고 끝 시각이 마지막 활동에 든다. `session.change_models`와 `kiln.bake`도 같다.

## 남는 한계

- 사이드카가 없는 세션(수동 등록 등)은 대상이 아니다.
- 직접 사용 표시를 넣은 뒤 60분 넘게 아무것도 돌리지 않으면 꺼진다. 그 전에 버튼을 다시 눌러 시각을 갱신해야 한다. 화면에는 남은 시간이 없다.
- 표시된 세션의 시작 작업 취소·실패 정리와의 경합은 이 규칙이 다루지 않는다.
- 10%라는 GPU 사용률 기준은 측정 없이 고른 시작값이다. 실제 Colab에서 작업 없는 세션이 등록 10분 뒤 `server` 종료 작업을 만들고 요금 0/hr까지 가는지, 유휴 A100이 10% 미만으로 읽히는지는 착륙 뒤 사용자 확인 대상이며 이 위키를 쓰며 확인하지 못했다.

## 테스트가 보는 것

- `tests/test_jobs.py`의 `test_idle_stop_*`: `idle_clock` 픽스처가 `world_maker.store.now`·`world_maker.core.now`와 Monitor의 `clock`을 함께 옮겨 10분을 기다리지 않는다. 한 번 접수되고 워커를 돌리면 `stopped`(`test_idle_stop_submits_once_and_runs`), 묶인 작업만 보호하고 끝난 작업 시각을 센다(`test_idle_stop_protects_only_bound_generation_and_counts_completion`), GPU 사용률 값별 재계산, 사이드카 없음, 감시자 재시작, 활성 세션이 없으면 작업 목록을 읽지 않음, 세션 지정 작업 보호와 재시도, 끝난 작업 보관·복원의 시각 갱신.
- `tests/test_jobs.py`의 `test_direct_use_*`: 같은 `idle_clock`으로 60분을 기다리지 않는다. 표시 59분 접수 없음, 재누름으로 `direct_use_at` 갱신, 표시를 뺀 뒤 짧은 기한, 재등록과 서버 재시작 뒤 표시 유지, `agent`·`runtime` 403·없는 세션 404·열린 종료 작업이 있으면 넣기 400·빼기 200·종료된 세션 400, 표시된 세션의 `agent` 종료는 두 엔드포인트 모두 400이고 `user` 종료는 202, 넘기기 실패가 카드에 남음(`test_direct_use_handoff_failure_is_retained_on_card`).
- `test_idle_stop_is_called_by_monitor_loop`: 실제 `Monitor.start()` 스레드로 `_loop` 연결을 본다. 이 저장소의 테스트는 경과 시간으로 완료를 추정하지 않고 동기화 신호(`threading.Event`)를 기다린다.
- `tests/test_misc.py`: `test_prompt_write_uses_session_llm`(세션 LLM `prompt.write`가 세션을 묶음), `test_idle_stop_prompt_uses_admitted_model`(접수한 `plan`의 모델로 판정). `tests/fakes.py`에는 `gpu_utilization` 대역이 있다.
- 이 위키를 쓰며 테스트를 실행하지 않았다.
