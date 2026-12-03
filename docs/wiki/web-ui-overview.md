---
description: Astryx(React+Vite) 제어판 화면의 결과·결정 이유·하지 않는 것, web/ 폴더 지도와 메뉴별 페이지가 어디에 있는지 안내하는 화면 hub
---

# 제어판 화면 개요 (React + Vite + Astryx)

`world-maker serve`가 여는 제어판은 `web/`의 React 19 + TypeScript + Vite 앱이고, 부품은 Astryx(`@astryxdesign/core`·`@astryxdesign/theme-neutral` 0.7.16)다. 화면의 색·글꼴·모서리는 neutral을 이어받은 **world-maker 테마 하나**(`web/src/core/theme.tsx`)가 정하고, 밝기는 기기 설정을 따르다가 위 줄 토글로 바꾼 값을 기억한다([[web-core-runtime]]).
이전의 빌드 없는 순수 JS 화면(옛 `ui` 폴더)은 저장소에 없다. 서버 API와 작업 동작은 그대로이고 바뀐 것은 배치·조작 방식뿐이다(서버가 더한 것은 `GET /ui-build` 하나, [[web-build-and-serving]]).
배치·글자·표·접기·로그·로딩·빈 상태·실패도 Astryx 부품으로 그리고, 직접 만드는 것은 아래 탭·고른 항목 막대·결과 칸·크게 보기뿐이다. 규칙·예외·검사 스크립트는 [[web-astryx-conventions]]에 있다.
코드와 다르면 코드가 맞다.

## 왜 이렇게 지었나

- 계기(첫 이식): 결과 칸을 고르면 마우스 자리에 삭제 버튼이 생겨, 선택을 풀려다 지울 뻔했다. 그래서 고르기·지우기를 "자리를 옮기지 않는 막대 + 확인 창 + 되돌리기"로 바꿨다([[danger-actions-ui]]).
- 계기(화면 재구성): 부품만 옮기고 짜임은 옛 화면 그대로여서 상태 숫자가 머리에 글자로 늘어서고, 확인 대기 띠가 본문을 밀고, 끝난 시작 작업이 진행 카드로 남고, 크게 보기에서 세로 그림이 잘리고, 같은 캐릭터를 두 보기(파이프라인·공장)가 나눠 다뤘다. 사용자가 승인한 목업대로 정보 구조·흐름·배치·보기를 바꿨다. 서버·API·데이터 코드(`api.ts`, `events.ts`, `resources.ts`, `preview.ts`, 각 `model.ts`·`state.ts`, `genForm.ts` 등)는 바꾸지 않았다.
- 사람이 정한 것: React+Vite로 다시 쓰고 서버가 빌드 결과를 내보낸다 / 처음에는 기기 설정을 따르고 토글로 바꾸면 기억(크게 보기는 항상 어둡다) / PC가 주, 휴대폰으로 결과 보기·지우기 / 메뉴는 **만들기·결과·캐릭터·세계·세션** 다섯 개(PC 첫 화면은 만들기, 휴대폰은 결과) / 화면 시험은 부품 시험까지(실제 브라우저 시험은 하지 않는다).
- 화면은 서버가 정하는 것(작업의 GPU, 고를 세션, 실행 시점, 작업과 세션 시작의 연결)을 단정하지 않는다. 공개 작업 자료에 없기 때문이다. 그래서 만들기의 세션 안내는 아는 사실만 적고 작업 줄의 상태 글자는 `jobStepLabel` 하나에서 나온다([[media-menu-ui]], [[job-rows-and-filters]]).
- 메뉴가 늘어날 것을 전제로 메뉴·보기·페이지 연결을 목록 하나에 모았다([[web-shell-and-menus]]).
- 하지 않은 것: 서버 API·작업 동작 변경(`GET /ui-build` 제외; 이후 서버가 더한 `/form-presets`와 `start_stage` 필드는 아래 페이지들에), 실제 브라우저 시험(Playwright), 자동 빌드의 시간 제한, 영상 비교·확대, 테마를 '기기 설정 따르기'로 되돌리는 세 번째 선택, 소리·브라우저 알림.
  글꼴은 `web/index.html`이 Pretendard 스타일시트(jsdelivr)를 링크하고 받지 못하면 시스템 글꼴로 보인다.

## 메뉴와 페이지

| 메뉴 · 보기 | 진입 파일 | 설명 페이지 |
| --- | --- | --- |
| 만들기 | `web/src/pages/media/index.tsx`(생성 폼 + 최근 작업 칸) | [[media-menu-ui]], 프리셋은 [[form-presets]], 프롬프트 도구는 [[prompt-from-references]] |
| 결과 · 작업물/휴지통 | `web/src/pages/results/Outputs.tsx`(실패 줄·진행 중 묶음 `PendingTile.tsx`), `Trash.tsx` | [[output-tiles-and-trash-ui]], 진행·실패 작업은 [[job-rows-and-filters]] |
| 캐릭터 · 목록(+팩 id 인자) | `web/src/pages/characters/Characters.tsx` | [[characters-menu-ui]], 상세의 원본·작업 기록·학습 탭은 [[factory-ui]], 줄 계산은 [[pipeline-status-and-tab]] |
| 세계 | `web/src/pages/worlds/Worlds.tsx` | [[worlds-ui]] |
| 세션 | `web/src/pages/sessions/index.tsx`(지금·기록·설정) | [[sessions-menu-ui]], 단계는 [[session-start-stages]] |
| (모든 화면) 위 줄과 서랍 | `web/src/core/CoreHeader.tsx` | [[top-bar-and-work-drawer]] |

## 폴더 지도 (`web/src/`)

| 폴더 | 책임 | 페이지 |
| --- | --- | --- |
| `web/src/nav/` | `menus.ts` 메뉴 목록(유일한 정의 자리), `route.tsx`(경로·인자) | [[web-shell-and-menus]] |
| `web/src/shell/` | 왼쪽 메뉴·아래 탭·위 줄 자리·화면 폭 기준 | [[web-shell-and-menus]] |
| `web/src/core/` | 로그인·`createApi`·이벤트 구독 `EventHub`·`useResource`·미리보기 주소 캐시·위 줄(`CoreHeader.tsx`)·`useSessionStatus`·테마(`theme.tsx`)·분 시계(`clock.ts`) | [[web-core-runtime]], [[top-bar-and-work-drawer]] |
| `web/src/ui/` | 공용 상태 표시 `status.tsx`(`Loading`·`Empty`·`Failure`), 화면 머리 `PageHeader.tsx` | [[web-astryx-conventions]] |
| `web/src/ui/danger/` | `DangerConfirm`·`SelectionBar`·`UndoToast`·`Notice`·`useSelection` | [[danger-actions-ui]] |
| `web/src/outputs/` | 결과 칸·크게 보기·비교함·휴지통 보내기/복원(여러 화면이 공유) | [[output-tiles-and-trash-ui]] |
| `web/src/jobs/` | 작업 공통 부품: `Job` 형·`jobStepLabel`, `JobLog`, `JobActions`(다시 넣기 포함), `useGenWork` | [[job-rows-and-filters]] |
| `web/src/pages/` | 메뉴별 페이지 폴더 | 위 표 |
| `web/src/test/` | 가짜 `fetch`·이벤트 스트림·`matchMedia`·jsdom 보정(`setup.ts`) | 이 페이지의 "시험" |
| `web/scripts/` | `astryx-check.mjs`(맨 HTML 태그·CSS 파일·색 값 검사)와 그 시험 | [[web-astryx-conventions]] |

의존 방향: `pages`와 `outputs` 폴더는 `core`와 `ui/danger` 폴더를 쓴다. `core`는 `ui/danger`의 `Notice`·`DangerConfirm`과 `jobs/`·`pages/sessions/types.ts`의 형을 읽는다(위 줄이 작업 목록·세션 형을 쓰기 때문이다). `web/src/outputs/`는 조건 복제 때문에 `web/src/pages/media/generate/genForm.ts`를 읽는다(역방향 의존이 한 군데 있다). `web/src/jobs/types.ts`는 `web/src/pages/sessions/types.ts`의 `Session` 형을 읽는다.

참고: 루트 `.gitignore`의 outputs 항목은 앞에 슬래시를 붙여 루트에만 걸리게 했다. 슬래시가 없으면 `web/src/outputs` 소스 폴더도 무시되기 때문이다. 같은 파일이 화면 빌드 결과 폴더와 `build.log`, `node_modules`를 무시한다.

## 시험

- 부품 시험은 Vitest + jsdom + Testing Library이며 각 화면 폴더 안의 `*.test.tsx`(예: `web/src/shell/Shell.test.tsx`, `web/src/ui/danger/danger.test.tsx`, `web/src/pages/results/results.test.tsx`)에 있다.
  API 응답은 `web/src/test/fetch.ts`의 `mockFetch`가 주고, 등록하지 않은 요청은 실패시켜 예상 밖 호출이 드러나게 한다. 이벤트 스트림은 `web/src/test/eventStream.ts`가 흘린다.
- 경계: 실제 메뉴의 보기 id를 단언하는 시험은 `web/src/nav/menus.test.tsx` 하나이고, Shell·core의 시험(`Shell.test.tsx`, `ShellBadges.test.tsx`, `core.test.tsx`)은 시험 안에서 만든 메뉴 정의를 쓴다. 각 화면 본문은 그 화면의 시험이 본다.
- jsdom은 레이아웃을 계산하지 않는다. "목록이 밀리지 않는다"는 목록 DOM이 고르기 전후로 같고 막대가 목록 바깥(portal)에 있다는 것으로 확인할 뿐, 실제 위치·크기·가로 넘침은 재지 못한다.
  `web/vite.config.ts`는 CSS를 시험에 싣는 파일을 `shell.css`·`danger.css`·`core.css`·`outputs.css`와 Astryx CSS로 한정한다(화면 CSS는 이 넷만 남아 있다, [[web-astryx-conventions]]). 배치 계산값을 보는 시험은 `web/src/outputs/testStyles.ts`로 실제 Astryx CSS의 해당 규칙만 적용한다.
- CI는 `.github/workflows/ci.yml`에서 백엔드 전체 테스트와 프런트엔드 테스트·빌드를 실행한다. 스타일 규칙은 `node web/scripts/astryx-check.mjs web/src`로 별도 확인할 수 있다.
- 착륙 뒤 확인으로 남은 것: 1440×900·390×844 × 밝게·어둡게의 다섯 화면과 크게 보기 캡처를 목업과 비교하는 일, 세로·가로 그림과 긴 sha256·원격 이름에서 크게 보기의 가로 넘침이 없는지, 사용자가 PC·휴대폰에서 다섯 메뉴를 써 보는 일. 이 위키 작성 때 확인한 것은 없다.

리뷰에서 나온 교훈은 [[web-ui-review-lessons]]에 있다.
