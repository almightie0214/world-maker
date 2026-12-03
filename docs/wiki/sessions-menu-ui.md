---
description: 세션 메뉴 — 머리(자동 시작 안내·CU·세션 추가 팝오버), 지금 영역(끝난 시작은 실패 한 줄만·여는 중 카드·켜진 세션 카드·없음 카드), 기록 표, 설정 카드와 직접 등록
---

# 세션 메뉴

세션 화면은 자기 메뉴(`sessions`, 주소 `#/sessions/sessions`)이고 메뉴 목록의 마지막이며 휴대폰 아래 탭에도 들어 있다([[web-shell-and-menus]]).
`web/src/pages/sessions/index.tsx`가 `useSessions()` 한 번의 결과를 `Sessions`에 넘기고, `Sessions`가 `StartStatus`·`SessionRecords`·`Settings`·`ChangeModels`를 조립한다. 세션 쪽 서버 규칙은 [[session-selection]]에서 시작한다.
읽기: `useSessions`(`web/src/pages/sessions/useSessions.ts`)가 `GET /sessions?probe=true`·`?archived=true`, `GET /billing`, `GET /models`, 가장 최근 `session.start` 작업(`GET /jobs?kind=session.start&limit=1`)을 `useResource`로 읽는다. Monitor가 보내는 `session.probe`·`billing` 이벤트는 값을 바로 표시하되, 그 사이 늦게 끝난 `GET`보다 이벤트가 우선하도록 revision을 비교한다.
경과 분과 45분 경고는 서버 조회가 아니라 `created_at`으로 계산하는 로컬 시계 `useMinuteClock`(`web/src/core/clock.ts`, 위 줄과 공유, [[web-core-runtime]])다([[event-pipeline]]). 세션 칩·CU는 모든 화면 위의 위 줄([[top-bar-and-work-drawer]])에도 보이지만 휴대폰에서는 CU가 위 줄에서 빠지고 이 화면 머리에서만 본다.

## 머리 (`Sessions.tsx`)

`PageHeader` "세션"과 보조 글자 두 줄이다.
- 첫 줄: `GPU 런타임 · 작업이 필요할 때 자동으로 열고, 쓸 일이 없으면 10분 뒤 닫습니다`([[session-idle-stop]]).
- 둘째 줄: `CU <잔액> · <rate>/hr · 런타임 <수>`(읽지 못하면 `CU 확인 불가`, 설명은 `Tooltip`).
- 오른쪽 **세션 추가**는 `Popover`로 GPU 선택(`models.gpus`, 기본 A100)과 **세션 시작**(`session.start` 접수)을 연다. 켜진 세션이 있어도 쓸 수 있고 user·agent 모두 쓴다. 옛 "세션 추가" 접기는 없다.

## 지금 영역

아래 넷만 그린다. 시작 중과 켜짐은 함께 보일 수 있다.

- **끝난 시작 작업은 카드가 아니다.** `StartStatus.tsx`는 열린 시작 작업만 진행 카드로 그리고, 경과도 열린 작업만 지금 시각으로 센다. 세션 없이(`session_id` 없음) 실패했고 보관되지 않은 작업만 한 줄 오류 알림(`마지막 시작 <끝난 시각> — <오류>`, **로그**, user의 **닫기** = 그 작업 보관)으로 보인다. 성공·취소한 시작은 그리지 않는다 — 성공은 켜진 세션 카드가, 취소는 사용자 자신의 조작이 대신한다. 이전에는 며칠 전 취소된 시작을 네 단계가 전부 "남음"이고 전체 경과가 계속 늘어나는 진행 카드로 그리던 문제가 있었다.
- **여는 중**(열린 `session.start`): 카드 머리에 `Spinner`, `<GPU> 세션 여는 중`, `N분째 · 보통 5~15분`, `시작 대기 중` 배지(`queued`), **로그**(`StartLog`), `awaiting_confirm`이면 user의 **확인**, 끝 칸에 위험 버튼 **취소**(확인 대기면 **거절**)가 있다. 아래에 세 단계 `GPU 할당`·`준비 스크립트 전달`·`등록 대기`가 슬롯 격자(PC 3칸, 휴대폰 2칸)로 놓이고 각각 `끝남`/`N분째`/`남음` 배지다. 지금 단계에는 `GPU 할당 다시 요청 n회`·`다시 보냄 n회`가 붙는다. 단계 기록은 [[session-start-stages]]다. 이 카드에 "기다리는 작업을 시작한다" 같은 문구는 없다 — 어느 작업이 어느 시작을 기다리는지는 서버만 알고 공개 자료에 없다. 휴대폰에서 단계 이름과 상태가 한 줄에 눌려 잘리던 것을 격자·세로 슬롯으로 바꿨다([[web-ui-review-lessons]]).
- **켜진 세션**: 세션마다 `Card` 하나. 머리 줄에 상태 점, GPU, 이름, `런타임 정상/응답 없음/확인 중` 배지, 45분 경고 배지, `직접 사용 중 · 유휴 N분 뒤 종료` 배지가 있다. 숫자 넷 `경과`·`쓴 CU`·`요금`·`VRAM 여유`(값이 없으면 칸 없음)와, 이어서 `bundleStatus(session, bundles)`(`web/src/pages/sessions/types.ts`)가 만든 모델 상태 글자를 한 줄로 그대로 보인다(화면이 판정을 다시 만들거나 글자를 쪼개지 않는다). 접힌 **자세히**(`Collapsible`+`MetadataList`)에는 ComfyUI 주소(`Code`)와, 사이드카가 없으면 `사이드카 없음(원격 검증·종료 불가)`가 있다. 동작: **모델 바꾸기**(`ChangeModels.tsx`, 사이드카가 있을 때, [[session-model-provisioning]]), user의 **ComfyUI 열기**(직접 사용 표시를 켠 뒤 탭을 연다)·**직접 사용 끝**([[session-idle-stop]], [[session-gpu-handoff]]), 끝 칸의 위험 버튼 **세션 종료**(`DangerConfirm`, `POST /sessions/:id/stop`). 휴대폰에서는 동작 줄이 `Grid columns={2}`이고 종료가 둘째 칸이다([[danger-actions-ui]]).
- **없음**(켜진 세션도 열린 시작도 없고 읽기가 끝났을 때): `켜진 세션 없음` 카드가 "그림·학습을 넣으면 맞는 GPU 세션을 자동으로 엽니다. 미리 열어 두려면:"과 GPU 전환·**세션 시작**을 보인다. 머리의 세션 추가와 같은 접수다.

## 기록 (`SessionRecords.tsx`)

- 줄 목록은 세션 자료만 쓰므로 **작업 목록을 기다리지 않는다**. `useSessions`의 `sessions`(보관 안 된 것, 켜진 세션 포함)를 최신순 `Table`로 보이고 머리의 **보관된 것도** 체크를 켜면 `archived` 목록도 더한다. 열은 세션·GPU·시간(시작~종료, `stopped_at`이 없으면 `N분째`)·쓴 CU(`cu_start`−`cu_end`, 활성이면 지금 잔액과의 차)·끝 상태 배지(켜짐·종료·보관됨)다. user의 **지난 세션 정리**가 머리에 있다.
- 세션 이름 버튼으로 줄을 펼칠 때만(`isOpen`) 그 세션의 작업을 읽는다. `SessionJobs`는 `session_id`와 `kind=session.start`·`session.change_models`·`session.stop`을 걸고 `archived=false`·`archived=true` 두 요청을 `Promise.all`로 동시에 보내(`limit=1000`) 시간순으로 합친다. 종류를 서버가 걸러 주므로 그 세션의 생성 작업이 아무리 많아도 세션 작업을 밀어내지 않는다([[job-rows-and-filters]]). `archived`는 한 값만 받는 필터라 요청을 둘로 나눈 것이다.
- 작업마다 `jobStepLabel`·게이트 이유·오류·`JobLog`·`JobActions`가 있다. `job` 이벤트가 오면 이미 가진 작업이면 다시 읽고, 처음 보는 id면 `GET /jobs/:id`로 소속 세션과 종류를 확인한 뒤 읽는다.

## 설정 카드

카드 하나에 user 전용 `Settings.tsx`가 "GPU 할당이 안 되면 다시 요청하는 간격"(분, 1~60)을 둔다([[session-start-gpu-retry]]). 저장은 `PUT /settings`이고 값은 원문을 보존하고 검증한 뒤에만 보낸다. 칸은 `NumberInput`이 아니라 `TextInput`이다 — 범위 밖 값을 멋대로 바꾸지 않기 위해서다. 같은 카드의 처음 닫힌 **직접 등록 — Colab 노트북의 세션 JSON 붙여 넣기**(`Collapsible`)가 `POST /sessions`로 세션을 등록한다.

## 없앤 것

작업 방(세션별 방, 상태 필터, 작업 보관함 보기, **끝난 작업 정리** 버튼), 켜진 세션이 없을 때 펼쳐지고 있으면 접히던 "세션 추가" 접기(시작 폼은 머리 팝오버와 없음 카드로, 설정은 설정 카드로, 직접 등록은 설정 카드의 접기로 갔다), 끝난 시작 작업을 그리던 진행 카드는 없다. 작업 방에 있던 입력 미리보기·A/B arm 비교 한 번에 열기·대기 중 "모델 받는 중" 덧붙임은 옮기지 않았다(묶음 상태는 세션 카드의 모델 줄, 비교는 결과 칸의 `비교`).

## 확인 범위

`web/src/pages/sessions/sessions.test.tsx`가 머리·카드·기록의 요청과 상태 규칙을 다룬다. 이 위키를 쓰면서 실행하지 않았고, 실제 Colab 세션·GPU와 실제 브라우저 배치는 확인하지 못했다.
