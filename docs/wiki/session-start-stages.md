---
description: session.start가 공개 작업 필드 start_stage로 남기는 세 단계(gpu·deliver·register)의 기록 시점과 규칙, 그리고 세션 메뉴의 여는 중 카드와 위 줄 세션 칩이 이를 보이는 방법
---

# 세션 시작의 단계 기록과 단계 보기

세션을 시작하는 데 5~15분이 걸리는 동안 "지금 무엇을 기다리는지"를 화면이 알 길이 없었다. 단계는 서버 안의 `runtime`(`phase`)에만 있고 공개 응답에서 `runtime`은 빠지기 때문이다. 그래서 `session.start`가 표시 전용 공개 필드 `start_stage`를 작업에 남기고, 시작 상태 화면이 그것을 세 단계로 보인다. 필드 모양은 `spec/api.md`의 작업 모델 절에도 있다. 시작 규칙 자체는 [[session-start-gpu-retry]](GPU 다시 잡기)와 [[session-start-delivery]](준비 스크립트 전달)가 정하고, 이 기록은 그 판단에 쓰이지 않는다.

## 서버: `start_stage` 기록 (`server/world_maker/kinds/session.py`)

```
start_stage = {"step": "gpu"|"deliver"|"register", "since": <ISO>,
               "gpu_retries": n, "resends": n, "gpus": [...]}
```

`_start_stage(ctx, step=None, **fields)`가 하나의 쓰기 길이다. `world.jobs.update(ctx.id, start_stage=…)`로 저장하므로 `job` 이벤트가 나간다([[event-pipeline]]).
- 단계 이름이 바뀔 때만 `since`를 새 시각으로 바꾼다. 같은 단계의 재시도·대기 갱신은 `since`를 유지한다.
- 필드가 아직 없는데 단계 이름 없이 부르면 아무것도 하지 않는다(`queued`에는 필드가 없는 것이 정상).

| 단계 | 들어가는 때 |
|---|---|
| `gpu` | 재개가 아닌 갈래에서 잡기 루프에 처음 들어갈 때(첫 `colab new` 전). GPU를 못 받아 다시 요청해도 `gpu`에 머물며(`since`는 처음 들어간 시각) `gpu_retries`만 오른다. `gpus`는 화면 표시용으로 경주면 순위 전체, 이기면 이긴 하나다. |
| `deliver` | GPU를 받아 루프를 나온 직후, `colabcli.upload`를 부르기 **전**. 업로드 실패와 첫 `send()`의 실패도 `deliver`로 남는다. 준비 스크립트를 다시 보낼 때 `resends`가 `len(marks)`로 바뀐다. |
| `register` | 닿음 표식을 확인했을 때(`reached`), 또는 앱이 다시 떠 `phase == "waiting"`인 재개 갈래에서 곧바로. |

- 실패하거나 취소돼도 `start_stage`를 지우지 않는다. 그래서 멈춘 단계가 남는다.
- 단계 판정·기한·다시 보내기 규칙은 바꾸지 않았고 기록만 더했다. 운영 기록(`jobs/`)을 바꾸는 이관 코드는 없다: 옛 기록(이미 끝난 시작 작업)은 필드가 없는 채로 두고, 착륙 때 실행 중이던 작업은 재개 갈래(`register`)나 새 실행으로 필드를 얻는다.
- 시험: `tests/test_colabcli.py`의 `test_session_start_public_stage_transitions`, `test_session_start_retries_gpu_without_owning_while_waiting`, `test_session_start_resends_on_same_runtime` 등이 공개 응답과 저장 기록의 `start_stage` 변화를 본다. 이 위키를 쓰면서 실행하지 않았다.

## 화면: 세 단계 보기 (`web/src/pages/sessions/StartStatus.tsx`)

**열린** `session.start` 작업만 `Card`(영역 "시작 상태")로 그리고 그 안에 세 단계를 슬롯 격자(`role="list"`, `aria-label="세션 시작 단계"`, PC 3칸·휴대폰 2칸)로 놓는다: GPU 할당·준비 스크립트 전달·등록 대기. 타입은 `web/src/pages/sessions/types.ts`의 `StartStage`/`StartJob`, 작업 공통 형은 `web/src/jobs/types.ts`의 `Job.start_stage`다. 위 줄의 세션 칩도 같은 단계로 `<GPU> 여는 중 · <단계 이름> n/3`를 만든다([[top-bar-and-work-drawer]]).

- 지금 단계 번호는 `start_stage?.step`을 `steps` 표에서 찾은 값이다. 앞 단계는 `끝남`(`success`), 지금 단계는 `N분째`(`info`), 뒤 단계는 `남음`이다. 필드가 없으면(`queued`, 옛 기록) 모두 `남음`이고 "아직 단계 기록 없음"이 보인다.
- 끝난 작업은 이 카드로 그리지 않는다. 세션 없이 실패하고 보관되지 않은 시작만 한 줄 오류 알림이 되고 성공·취소는 그리지 않는다. 그래서 끝난 뒤 단계가 모두 `남음`인 채 전체 경과가 지금 시각까지 계속 늘던 카드는 없다. 경과는 열린 작업만 센다.
- 지금 단계에는 `since`부터의 분이 `N분째`로, 카드 머리에는 `created_at`부터의 분이 `N분째 · 보통 5~15분`으로 보인다. `gpu_retries`·`resends`는 0이 아닐 때만 "GPU 할당 다시 요청 N회"·"다시 보냄 N회"로 지금 단계 아래에 보인다. 예전의 `capacity`(상한 대기) 단계와 `wait` 필드는 동시 세션 상한과 함께 2026-11-28에 없앴다.
- 경과는 `useMinuteClock([created_at, since])`(`web/src/core/clock.ts`, [[web-core-runtime]])의 로컬 시계로 바뀐다. 서버를 다시 읽지 않고 단계 전환은 `job` 이벤트로 온다.
- 상태 글자("시작 대기 중" 배지)·로그·확인/취소 버튼은 [[sessions-menu-ui]]에 있다.
- 시험: `web/src/pages/sessions/sessions.test.tsx`. 실제 Colab 세션에서 단계가 이렇게 보이는지는 확인하지 못했다.
