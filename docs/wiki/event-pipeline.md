---
description: 변경 허브(Hub)와 GET /events로 UI·Muse·워커의 polling을 이벤트 구독으로 바꾼 구조와 서버 종료 순서
---

# 이벤트 파이프라인

## 왜 이렇게 했나

UI는 작업·확인 대기를 2초, 세션을 15초, CU를 60초마다 읽었고, 워커 유휴 대기와 취소 확인도 주기 확인이었다.
사람의 결정은 "polling은 없어야 한다, 이벤트 구독형으로 가져간다"였다. 그래서 **실제로 바뀐 것만** 프로세스 안 허브에
알리고, 모든 대기자(워커·취소 대기·SSE 구독자)가 그 알림으로만 깨어난다. 근거: `server/world_maker/events.py`.

## Hub (`server/world_maker/events.py`)

| 요소 | 역할 |
|---|---|
| `Hub.publish(type, id=None, **extra)` | `seq`를 올리고 모든 구독자 큐에 넣는다. 쓰는 쪽은 막히지 않는다. |
| `Hub.wake()` | `seq`만 올려 내부 대기를 깨운다. 구독자에게는 보내지 않는다(자원 변경이 아님). |
| `Hub.wait(after_seq, timeout)` | `seq`가 넘거나 기한이 되거나 허브가 닫히면 돌아온다. |
| `Hub.subscribe()` → `Subscription` | 구독자마다 크기 제한 큐(`queue_size`, 시작값 256). `get(timeout)`은 시간 초과 시 `queue.Empty`. |
| `Hub.close()` | 모든 구독을 끝내고 대기를 깨운다. 닫힌 뒤 `publish`는 무시된다. |

느린 구독자 처리: 큐가 가득 차면 **그 구독자의 큐만 비우고** `resync` 이벤트 하나를 넣는다. 저장·작업 실행은
구독자 때문에 기다리지 않는다. `seq`는 `wake()`로도 증가하므로 연속 번호를 보장하지 않는다(`spec/api.md`).

## 누가 무엇을 알리나

- `Store.put`(`server/world_maker/store.py`): 내용이 실제로 달라졌을 때만 쓰고 알린다. `updated_at`만 다르면
  쓰지도, 알리지도 않는다. 작업 저장소는 `job{id, state}`, 세션 저장소는 `session{id}`.
- `JobStore.append_log`: 로그를 쓴 뒤 `job.log{id, offset}`. offset은 로그 파일의 끝 위치다.
- `Monitor`(`server/world_maker/monitor.py`): probe와 요금 결과에서 `checked_at`을 뺀 내용이 직전과 다를 때만
  `session.probe{id, probe}`·`billing{billing}`을 보낸다. 값을 이벤트에 담아 UI가 다시 읽지 않게 한다.
  같은 감시 주기에서 probe 뒤 `stop_idle`이 유휴 세션의 `session.stop`을 접수하기도 한다([[session-idle-stop]]).
- `FormPresets`(`server/world_maker/presets.py`): 저장이 성공한 뒤에만 `preset{id}`(생성·수정·삭제 모두, [[form-presets]]).
- `Packs`(`server/world_maker/packs.py`): 팩 쓰기 뒤 `pack{id}`, 레지스트리 바이트가 달라질 때 `registry{name}`.
  자세히는 [[pack-store-and-api]].

## 기다리는 쪽

- `Worker._loop`(`server/world_maker/worker.py`): 할 일이 없으면 `events.wait`로 다음 변경을 기다린다. 미뤄 둔
  재시도(`_retry_at`)가 있으면 가장 이른 시각을 기한으로 삼는다. `Worker.stop`은 `wake()`로 깨운다.
- `JobContext.wait_cancel(timeout, until=None)`과 `JobContext.sleep(seconds)`: 취소 요청이 기록되거나 허브가 닫히거나
  `until` 이벤트가 set되거나 기한이 되면 돌아온다. 조회 전에 `seq`를 먼저 잡아 조회와 대기 사이의 알림을 놓치지 않는다.
  `wait_cancel`은 취소로 깨어났는지를 `True`로 알리고, **`sleep`은 취소가 요청되어 있으면 `Cancelled`를 낸다**(예전에는 결과를 버려
  `run_start`·`run_stop`·모델 받기·`verify_billing`·굽기의 대기가 저마다 `check_cancel`을 붙여야 했다). 허브가 닫히면 `wait_cancel`·`sleep`은
  기다리지 않고 바로 `False`/반환한다. 종료를 스스로 알아채는 곳(세션 시작의 등록 대기, 학습의 `_sleep`, 생성 명령의 `wait_cancel`)이
  이 동작에 기댄다.
- `sleep_interval(ctx, seconds)`(`server/world_maker/worker.py`): 간격만 필요한 대기용이다. `ctx.sleep(seconds)`를 부른 뒤
  허브가 닫혀 있고 취소가 요청되지 않았으면 처음 요청한 시간에서 남은 만큼을 `time.sleep`으로 기다리고, 끝에서 `ctx.check_cancel()`을 한다.
  서버를 끄는 동안 원격 확인 반복이 간격 없이 돌지 않게 하려는 것이다. 쓰는 곳은 `kinds/session.py`의 `run_stop` 종료 확인과 `verify_billing`,
  `kinds/gen.py`의 `_run_prompt`와 모델 받기 확인(`ensure_models`)이다. 허브가 닫힌 뒤 들어온 취소는 이 대기의 끝에서 알아챈다.
  워커를 기다리는 한도(`Worker.stop`의 워커당 5초)는 그대로다. ([[job-model-and-lanes]])
- 세션을 기다리는 작업은 세션 저장 이벤트로 다시 후보가 된다.

서버가 외부(ComfyUI·사이드카·`colab usage`)를 주기적으로 읽는 일은 **그대로**다. 외부가 알림을 주지 않기 때문이며,
값이 바뀔 때만 이벤트로 UI에 전달된다.

## GET /events (`server/world_maker/app.py`)

- `user`·`agent`만(runtime은 403). 응답은 `text/event-stream`이고 첫 메시지가 `hello{seq}`다.
- 이어서 `data: {"type", "seq", "id"?, ...}`를 보내며, 15초 동안 이벤트가 없으면 `: ping` 주석을 보낸다.
- 이벤트에는 무엇이 바뀌었는지만 담는다(Monitor 값만 예외). 자원 내용은 기존 GET으로 읽는다.
- 이벤트 종류 표는 `spec/api.md`의 "변경 구독" 절이 기준이다.

## 서버 종료 순서

uvicorn은 열린 연결이 모두 닫힌 뒤에야 lifespan 종료를 실행하므로, lifespan이 허브를 닫는 구조면 열린 스트림과 종료가
서로를 기다린다. 그래서 `AppServer(uvicorn.Server)`가 `handle_exit`에서 먼저 `world.events.close()`를 부른 뒤
원래 종료 처리를 한다. 스트림이 끝나 연결이 닫히면 lifespan이 Monitor와 워커를 멈춘다. `server/world_maker/cli.py`의
`cmd_serve`가 이 서버 클래스를 쓴다. 허브 종료가 실행 중 생성 작업에 주는 영향은 [[generate-and-command-backend]]를 본다.

## UI 쪽 구독

[[web-core-runtime]]의 `web/src/core/events.ts`: `EventHub`가 `fetch`로 `/events` 스트림을 읽는다(`EventSource`는 Authorization
헤더를 붙일 수 없다). 끊기면 1초에서 최대 30초까지 늘려 가며 재연결하고, 45초 동안 아무것도 오지 않으면 끊고 다시 잇는다. `hello`·`resync`는 모든 구독자에게 가서 전체를 한 번 보충해 읽게 한다.
각 화면은 `useResource`/`readResource`로 필요한 자원만 읽는다([[web-ui-overview]]). 세션 경과 분과 45분 표시는 서버가 아니라 `created_at`으로 UI가 계산하고, `useMinuteClock`(`web/src/core/clock.ts`)의 `setTimeout`은 서버에
요청하지 않는 로컬 타이머다. `preset{id}` 이벤트는 생성 폼의 프리셋 목록을 다시 읽게 한다([[form-presets]]). `session.start` 작업의 `start_stage`가 바뀌면 일반 `job` 이벤트가 나간다([[session-start-stages]]).

## 테스트

`tests/test_events.py`가 워커 깨움, 취소 깨움, 세션 대기 작업 깨움, 이벤트 스트림, Monitor의 변경 시에만 알림,
느린 구독자의 `resync`, 열린 스트림이 있어도 끝나는 서버 종료를 다룬다. `test_sleep_interval`은 `worker` 모듈의 `time`
바인딩만 기록용 대역으로 바꿔(다른 스레드의 시계를 건드리지 않는다) 닫힘·남은 시간·열림·취소 경우에 시계 대기가 요청되는지
보고, `test_sleep_interval_preserves_wrapper_shutdown`은 굽기 감싸개의 예외가 그대로 나오는지 본다. `test_slow_subscriber`는
`world.events.queue_size`를 2로 줄여 쓰기 몇 번으로 큐를 넘기게 하므로 PC가 바빠도 쓰기 속도에 기대지 않는다.
