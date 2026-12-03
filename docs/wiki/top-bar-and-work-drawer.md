---
description: 모든 화면 위에 한 줄로 붙는 위 줄(세션·작업·실패·확인 대기 칩, CU·가리기·밝기·역할)과 칩이 여는 오른쪽 서랍(작업·확인 대기 탭), 두 곳이 같이 쓰는 useSessionStatus
---

# 위 줄과 작업 서랍 (`web/src/core/CoreHeader.tsx`)

예전에는 머리 영역에 역할·숫자·체크박스·세션 목록·확인 대기 띠가 늘어서 확인 대기가 생기면 모든 화면의 본문이 밀렸다. 지금은 **한 줄의 위 줄**이 공통 상태를 칩으로 보이고, 자세한 목록은 칩이 여는 **서랍**으로 보낸다.
Shell이 이 컴포넌트를 `header` 자리에 넣는 방식은 [[web-shell-and-menus]], 읽기·이벤트 기반은 [[web-core-runtime]], 전체 지도는 [[web-ui-overview]]에 있다.

## 위 줄

`CoreHeader`는 `HStack` 한 줄(`.wm-top-line`)이다. 왼쪽부터 순서는 다음과 같다. 칩은 Astryx `Button`(`size="sm"`)이고 모양 클래스(`wm-status-chip`·`wm-chip-warning`·`wm-chip-error`)는 `web/src/core/core.css`의 테마 변수만 쓴다.

- **앱 이름**: PC는 `world-maker`, 휴대폰은 `W`.
- **세션 칩**(누르면 `#/sessions/sessions`): 켜진 세션마다 `GPU · N분 · 쓴 CU`를 보인다. 쓴 CU는 `cu_start`와 `cu_end`(없으면 지금 잔액)의 차이고 알 수 없으면 `CU 확인 불가`다. 45분부터는 경고 색과 `운영 규칙: 45분부터 상태 보고` 설명이 붙는다. 열린 `session.start`가 있으면 `<GPU> 여는 중 · <단계 이름> n/3`(`start_stage`가 아직 없으면 `단계 확인 중`)를 따로 보인다. 단계 이름은 [[session-start-stages]]의 세 단계와 같다. 둘 다 없으면 `GPU 세션 없음`이고, 읽기 중이면 `GPU 세션 확인 중`, 실패하면 `GPU 세션 확인 불가`다. 휴대폰에서는 상태 점과 GPU 이름만 남는다.
- **작업 칩** `작업 N개 진행 중`, **실패 칩** `실패 M`, **확인 대기 칩** `확인 대기 K`(경고 색). 0이면 칩이 없다. 작업·실패 수는 `useGenWork`([[job-rows-and-filters]])와 같은 기준이라 그림·영상 작업만 세고, 조회 상한 1000개에 닿으면 `1000개 이상`이다.
- **오른쪽 끝**: CU 잔액·시간당 사용률(`CU 12.3 · 10/hr`, 읽지 못하면 `CU 확인 불가`; 휴대폰에서는 빠지고 [[sessions-menu-ui]] 머리에서 본다), **가리기**(`aria-pressed`, [[web-core-runtime]]), **밝게/어둡게**, `역할: <role>`.

위 줄 아래에는 빌드 실패 띠(`build.ok === false`일 때 `Banner status="error"`, [[web-build-and-serving]])와 읽기 실패 `Failure`가 놓인다. 확인 대기 띠는 없다.
경과 분과 45분 경고는 서버를 읽지 않는 `useMinuteClock`([[web-core-runtime]])으로 센다.

## 서랍

작업·실패 칩은 작업 탭, 확인 대기 칩은 확인 대기 탭으로 Astryx `Drawer`(`side="end"`)를 연다. 폭은 PC 480px, 휴대폰은 화면 폭 전체다. 안쪽 `TabList`는 `작업`·`확인 대기` 두 탭이다.

- **작업 탭**: `useGenWork().open`과 `failed`의 작업마다 `DrawerJob` 카드가 있다. 상태 글자는 `jobStepLabel`(`web/src/jobs/types.ts`) 하나에서 나오고, 프롬프트 앞부분 등 요약(`jobSummary`)·오류·`JobActions`·접힌 `JobLog`가 이어진다. 아래 `결과에서 보기` 링크는 `#/results/outputs`로 간다. 작업 줄에 세션 시작 단계를 붙이지 않는다 — 어느 시작을 기다리는지는 서버만 알고 공개 작업 자료에는 없기 때문이다.
- **확인 대기 탭**: `GET /jobs?state=awaiting_confirm&limit=1000`을 `job` 이벤트로 다시 읽는다(`useResource('core:gates')`). 작업마다 종류, 사유(`gate.reason`), 명령자·`jobSummary`·시각이 보이고 상세 글자에는 `wm-gate-detail` 클래스가 있어 가리기 흐림을 받는다. `user`만 **확인**·**거절**을 쓰고 거절은 `DangerConfirm`을 거친다([[danger-actions-ui]]). 다른 역할에는 `사용자만 확인할 수 있습니다`가 보인다. 접수 중복은 `inFlight` 집합으로 막고, 처리 뒤 상태·확인 대기·작업 목록을 다시 읽는다.

## `useSessionStatus` (`web/src/core/sessionStatus.ts`)

위 줄의 세션 칩과 만들기 화면의 안내 줄([[media-menu-ui]])이 같은 세션 사실을 보게 하는 훅이다(`web/src/core/index.ts`가 내보낸다).
- `GET /state`(`session`·`job` 이벤트로 다시 읽음)에서 `sessions`와 `billing`을, `GET /jobs?kind=session.start&limit=1`(`job` 이벤트)에서 가장 최근 시작 작업 `start`를 받는다. `billing` 이벤트는 `/state` 읽기가 시작될 때의 revision과 비교해 늦게 끝난 읽기가 그 사이 온 이벤트를 덮지 않게 한다.
- 합친 `error`·`loading` 외에 목록 전용 `sessionsError`·`sessionsLoading`을 따로 준다. 시작 작업 조회만 실패했을 때 이미 종료된 세션 선택을 그대로 두면 안 되기 때문이다 — 만들기 화면의 세션 선택 정리는 목록 상태만 본다([[web-ui-review-lessons]]).

## 시험

`web/src/core/core.test.tsx`가 billing 이벤트 우선, 세션별 경과와 정확한 45분 경고, 확인 대기 서랍(user는 확인·거절 확인 창, agent는 볼 수만 있음), 1000개 상한의 `이상` 표시, 가리기·테마 저장을 다룬다. 이 위키를 쓰면서 실행하지 않았다.
