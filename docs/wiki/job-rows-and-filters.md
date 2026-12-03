---
description: 공통 작업 부품(web/src/jobs/)과 GET /jobs의 kind·state 여러 값 필터, 결과 화면의 실패 줄과 진행 중 묶음, JobActions의 다시 넣기, 공장 작업 카드의 로그·보관
---

# 작업 줄과 여러 값 필터

작업 구역(옛 만들기 메뉴 아래의 작업 방)은 없다. 진행 중·확인 대기인 그림·영상 작업은 위 줄 칩과 서랍([[top-bar-and-work-drawer]]), 만들기 화면의 최근 작업 칸([[media-menu-ui]]), **결과 화면의 `진행 중 N개` 묶음**에서 보고, 실패한 작업은 결과 화면 머리 아래에 **한 줄씩** 쌓인다(별도 실패 보기와 `#/results/failed`는 없다). 이를 읽기 위해 서버 `GET /jobs`가 `kind`·`state`를 여러 값으로 받는다. 세션 작업은 [[sessions-menu-ui]]의 세션 기록에서 같은 부품을 쓴다.

## 서버: `GET /jobs`의 여러 값 필터

- `server/world_maker/app.py`의 `jobs`는 `state`와 `kind`를 `list[str] | None`(`Query`)로 받는다. 같은 이름을 되풀이한다(`?kind=gen.image&kind=gen.ab&state=queued&state=failed`). 준 값 가운데 하나에 맞으면 고르고, 두 필터를 다 주면 둘 다 맞아야 한다. 쉼표로 묶는 형식은 없다.
- 순서는 그대로다: `archived`(기본 `false`)·`session_id`를 포함한 필터를 **먼저** 적용한 뒤 최신 `limit`개(1~1000)를 최신순으로 돌려준다. 값을 안 주면 거르지 않고 하나만 주면 예전과 결과가 같아서 기존 호출(확인 대기 `?state=awaiting_confirm`, 시작 작업 `?kind=session.start&limit=1` 등)은 바뀌지 않았다. 없는 값은 아무 작업과도 맞지 않는다.
- 왜 서버에서 거르나: 넓게 읽고 화면에서 거르면 관계없는 최근 작업이 `limit`을 채워 오래된 대상 작업이 빠진다. 값 하나짜리 필터만으로는 종류×상태 조합마다 요청을 따로 보내야 한다. 그래서 필터를 서버가 먼저 적용한다. 규칙은 `spec/api.md`의 `GET /jobs` 항목에 있고 시험은 `tests/test_jobs.py`다.
- `archived`는 한 값만 받는다. 보관 여부 둘 다 필요한 화면(결과 칸 `gallery.ts`, 세션 기록)은 두 요청을 동시에 보낸다.

## 공통 작업 부품 (`web/src/jobs/`)

작업을 그리는 부품은 한 곳에 모았다. 다른 메뉴 폴더가 서로 import하지 않고 이 폴더를 쓴다(이 폴더 `types.ts`가 `web/src/pages/sessions/types.ts`의 `Session` 형을 읽는 한 방향은 있다).

- `types.ts`: `Job` 형(`OutputJob` 확장), `OPEN`(대기·확인 대기·실행 중), `text`, `jobLabel`, `jobStepLabel(job, session?)`. **작업 줄의 상태 글자는 어디서나 이 `jobStepLabel` 하나에서 나온다**(서랍·최근 작업·결과의 진행·실패 줄). 작업 줄에 세션 시작 단계를 붙이지 않는다. 단계 줄 문구는 시작·종료·모델 바꾸기("모델 바꾸기 <묶음> — 대기/진행 중/완료/실패/취소됨")·생성(대기·확인 대기 — 게이트 이유·만드는 중(A/B면 `n/arms`)·완료 + 영상·그림 개수)이다. 쓰는 곳이 없어진 선언은 지운다(리뷰 교훈, [[web-ui-review-lessons]]).
- `JobLog.tsx`: 접힌 채 시작하는 로그. Astryx `Collapsible`(라벨 "로그")에 `CodeBlock`(`isWrapped`, `maxHeight` 320, 복사 버튼)을 넣는다. 바깥에서 펼침을 정하는 선택 prop `open`·`onOpenChange`가 있고, 주지 않으면 스스로 상태를 가진다(서랍·실패 줄·공장 카드·세션 기록은 스스로, 결과의 진행 중 칸만 칸의 네모에 맞춰 제어한다). 닫혀 있는 동안에는 내용을 그리지 않고 로그도 읽지 않는다. 열 때만 `GET /jobs/:id/logs?offset=`을 읽고 `X-Log-Offset`(UTF-8 바이트 위치)으로 증분한다. `job.log` 이벤트마다 읽되 `readResource`로 직렬화한다. 끝으로 따라 내려가기는 `CodeBlock`의 `ref` 안에서 스크롤 소유 요소를 찾아 내린다. 읽기 실패는 `Failure`로 보인다.
- `JobActions.tsx`: 확인(`user`, `awaiting_confirm`), 거절·취소(`DangerConfirm`), 끝난 작업의 보관·복원(`user`), 그리고 **다시 넣기**. 버튼 줄은 `HStack`이고 `placement`(`end` 기본, `start`)가 부모 줄에서의 위치를 정한다([[web-ui-review-lessons]]). 중복 클릭은 `actionLock.ts`의 잠금으로 막고, 성공하면 `job` 이벤트를 내보낸다([[danger-actions-ui]]). 이 폴더에는 CSS 파일이 없다([[web-astryx-conventions]]).
  - **다시 넣기**는 실패한 `gen.image`·`gen.ab`에만 나온다. 같은 `kind`·`params`로 `POST /jobs`를 보내고, 접수되면 `user`일 때 실패 작업을 보관한다(`agent`는 보관하지 않는다). 보관만 실패하면 새 작업은 그대로 두고 "새 작업은 접수됐지만 실패 작업 보관에 실패했습니다" 알림을 띄운다. 서랍·최근 작업·결과의 실패 줄이 같은 버튼을 쓴다. 실패 작업을 되살리지 않고 새 작업으로 같은 조건을 다시 보내므로 서버는 바뀌지 않았다.
- `useGenWork.ts`: `useResource('gen-work', …, ['job'])`로 두 요청을 `Promise.all`로 동시에 보낸다(둘 다 보관 안 된 작업만).
  - `open`: `/jobs?kind=gen.image&kind=gen.ab&state=queued&state=awaiting_confirm&state=running&limit=1000`
  - `failed`: `/jobs?kind=gen.image&kind=gen.ab&state=failed&limit=1000`
  - 둘로 나눈 까닭: 쌓인 실패가 상한을 채워 진행 중 작업을 밀어내지 못하게 하려는 것이다. 어느 응답이 1000개로 가득 차면 그쪽 `capped`가 참이고 개수 문구는 "N개 이상"이 된다. 위 줄 칩·메뉴 배지·서랍·최근 작업 칸·결과 화면이 이 훅 하나를 쓴다.

## 결과 화면의 진행 중 묶음 (`web/src/pages/results/pending.ts`, `PendingTile.tsx`)

- 읽기: `Outputs.tsx`가 `useGenWork().open`을 결과 칸 읽기(`loadGallery`)와 따로 읽으므로 서로 기다리지 않는다. 둘 다 `job` 이벤트로 다시 읽는다. 읽기 실패는 머리 아래 "작업 읽기 실패"와 다시 읽기 버튼이고 결과 칸의 읽기 실패와 별개다.
- 칸 만들기(`pendingTiles`, 순수 함수): 작업을 최신순으로 훑어 `gen.image`는 칸 1개, `gen.ab`는 `params.arms`의 순번 가운데 `job.outputs`에 `arm`이 같은 항목이 아직 없는 값마다 칸 1개를 만든다(`params.arms`가 배열이 아니면 1개). 값이 끝나면 진행 중 칸이 하나 줄고 결과 칸이 하나 는다. 키는 `<job id>:<arm 또는 '-'>`다.
- 놓기: 종류 필터가 '전체'일 때만 결과 격자 위에 `진행 중 N개`(1000개에 닿으면 `N개 이상`) 묶음(`Grid`, 칸 폭 200 이상)으로 그린다. 워크플로 정의에는 결과가 그림인지 영상인지 적힌 값이 없어 그림·영상 필터에서는 숨긴다(사람이 정한 것). 이 칸은 결과 개수, `shown`(48개씩 "더 보기"), 고르기, 크게 보기 목록, 휴지통 대상에 들어가지 않는다. (`resultGroups(items, [])`는 날짜 묶음만 만든다.)
- `PendingTile`: `figure.wm-output-tile` 안에 네모(`.wm-output-square`, `web/src/outputs/outputs.css`)를 둔다. 네모는 `button`(`aria-label` "… 로그 보기", `aria-expanded`)이라 누르면 칸 아래 `JobLog`가 펼쳐지고 다시 누르면 접힌다. 네모 안에는 `Spinner`("그리는 중")와 `jobStepLabel` 문구, `figcaption`에는 워크플로 이름·프롬프트 앞부분·A/B 값(`축=값`)·접수 시각·`JobActions`(`placement="start"`; 확인·거절·취소)가 있다. 버튼은 작업 전체에 적용되어 같은 A/B 작업의 칸마다 같은 버튼이 있다. 네모를 여는 `button`과 `div`는 직접 만드는 처리의 예외다([[web-astryx-conventions]]).
- 진행률(%)이나 미리보기는 서버가 주지 않아 넣지 않는다.
- `prompt.write`는 프롬프트 도구에서, `pipeline.run`은 캐릭터 화면([[characters-menu-ui]])에서만 본다. 이 묶음과 실패 줄에는 `gen.image`·`gen.ab`만 오른다.

## 결과 화면의 실패 줄 (`web/src/pages/results/Outputs.tsx`)

- `useGenWork().failed`(보관 안 된 실패 `gen.image`·`gen.ab`)를 결과 머리 아래 `실패 N개`(가득 차면 `이상`) 영역에 한 줄(`Card role="article"`)씩 그린다.
- 줄마다 상태 글자(`jobStepLabel`)·프롬프트 앞부분(160자)·오류(`Failure` 컴팩트)·접수 시각·`JobActions`(**다시 넣기**, user의 **보관**)·`job.conditions`가 있을 때 **조건 복제**(`fillFormFrom`)·접힌 `JobLog`가 있다.
- 보관하면 `JobActions`가 내보내는 `job` 이벤트로 다시 읽어 줄이 빠진다. 보관한 작업의 결과 파일은 결과 칸에 남는다(`gallery.ts`가 보관 여부 둘 다 읽는다, [[output-tiles-and-trash-ui]]).

## 공장 작업 카드 (`web/src/pages/characters/factory/FactoryJobs.tsx`)

기록 카드(`JobCard`)마다 `JobLog`가 있고, 끝난 작업(`OPEN`이 아닌 것)에는 `user`용 **보관**(`POST /jobs/:id/archive?archived=true`)이 있다. 보관하면 `!job.archived` 거름 때문에 기록에서 빠진다. 기존 취소·거절·"같은 조건으로 다시 학습"은 그대로다. 이 목록의 읽기는 공장 쪽(`jobs/history`)이 맡고 위 필터를 쓰지 않는다([[factory-ui]], 팩이 없는 작업은 [[characters-menu-ui]]).

## 확인 범위

`tests/test_jobs.py`(여러 값 필터), `web/src/jobs/types.test.ts`, `web/src/jobs/JobActions.test.tsx`(다시 넣기·보관·보관 실패 알림), `web/src/pages/results/pending.test.ts`(칸 만들기·날짜 묶음), `web/src/pages/results/results.test.tsx`(실패 줄·진행 중 묶음·버튼·로그), `web/src/pages/characters/factory/jobs/factory-jobs.test.tsx`가 다룬다. 이 위키를 쓰면서 실행하지 않았다.
