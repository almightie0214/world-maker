---
description: 화면 공통 기반 web/src/core — 토큰 로그인, createApi, 이벤트 구독 EventHub, useResource/readResource 읽기 직렬화, 미리보기 주소 캐시, world-maker 테마와 밝기 선호, useSessionStatus, 분 시계
---

# 화면 공통 기반 (`web/src/core/`)

모든 페이지가 같이 쓰는 로그인·API·이벤트·자원 읽기·미리보기 캐시·테마·위 줄이다. 서버를 반복해서 부르는 타이머는 두지 않고 갱신은 이벤트 구독 하나로 한다([[event-pipeline]]). 전체 지도는 [[web-ui-overview]].
`web/src/core/index.ts`가 `CoreProvider`·`useCore`·`createApi`·`EventHub`·`readResource`·`useResource`·`acquireUrl`·`evictUrls`·`useSessionStatus`를 내보낸다.

## 로그인과 세션 (`token.ts`, `Core.tsx`)

- 토큰은 `localStorage`의 `wm.token`에 둔다(옛 화면과 같은 키라 다시 붙여 넣을 필요가 없다). `loadToken()`은 `#token=…` 주소를 읽어 저장하고 주소에서 지운다. 저장이 막혀도 현재 대화는 유지한다(`storeValue`).
- 토큰이 없으면 `Login`(토큰 입력: `form`+`FormLayout`, `Heading`·`Text`·`Code`)을 그린다. 있으면 `Session`이 `GET /me`로 역할을 읽은 뒤에야 자식 화면을 그리고(`useCore().role`), 그 뒤 `GET /ui-build`를 한 번 읽는다. `user`·`agent`일 때만 이벤트 구독을 시작한다.
- API가 401을 받으면 `expire`가 구독을 멈추고 "토큰이 올바르지 않습니다"와 함께 로그인으로 돌아간다. 세션은 `key`가 바뀌어 화면 상태가 새로 시작한다.
- '가리기'(`wm.hide` 저장)는 `body`에 `hide-media` 클래스를 토글한다.
- `useCore()`가 주는 것: `api`, `events`, `role`, `build`, `hidden`/`setHidden`, `toast`.

## `createApi` (`api.ts`)

`Authorization: Bearer`를 붙이고 본문이 `Uint8Array`면 `octet-stream`, `FormData`면 그대로, 그 밖에는 JSON으로 보낸다. 오류 응답은 서버 `detail` 문구를 메시지로 하고 예외에 `status`를 붙인다. `raw: true`면 `Response`를 돌려준다.
`status`가 있는 실패(작업 없음 등)와 `status`가 없는 실패(응답을 받지 못한 네트워크 오류)를 호출부가 구별한다 — 뒤쪽은 결과가 아니라 죽은 연결의 신호로 본다([[prompt-from-references]]).

## 이벤트 구독 (`events.ts`)

`EventHub` 하나가 `fetch('/events')` 스트림(`EventSource`는 Authorization을 붙일 수 없다)을 읽어 `type`별 처리기에 나눠 준다.
- 끊기면 1초에서 시작해 두 배씩(최대 30초) 기다렸다 다시 잇는다. 30초 이상 이어졌다면 대기를 1초로 되돌린다.
- 45초 동안 아무것도 오지 않으면(stall) 연결을 끊고 재연결한다. 화면이 다시 보이거나(`visibilitychange`) 네트워크가 돌아오면(`online`) 곧바로 다시 잇는다.
- `hello`·`resync`는 모든 구독자에게 간다(재연결 뒤 전체를 한 번 보충 읽기 하게 한다). `interrupt()`는 현재 reader를 끊어 같은 재연결 길로 들어가게 한다.
- 처리기의 예외는 삼켜 경고만 남긴다.

## 자원 읽기 (`resources.ts`)

- `readResource(key, read)`는 같은 키의 읽기를 직렬화한다. 읽는 도중 요청이 오면 대기 콜백 하나로 교체(합침)하고 끝난 뒤 한 번 더 읽는다. **교체된다는 점이 중요하다** — 서로 다른 대상(예: 작업 id별)을 같은 키에 넣으면 앞 요청이 유실된다([[web-ui-review-lessons]]).
- `useResource(key, load, events, hub)`는 마운트 때 한 번 읽고 지정한 이벤트 종류마다 다시 읽는다. 이벤트 목록이 비면 `hello`·`resync`만 따른다. `load`는 `useCallback`으로 고정해야 하고 입력이 바뀌면 `key`와 `load`를 함께 바꾼다. 훅 인스턴스마다 키에 `useId`를 붙여 서로 다른 소비자를 합치지 않는다.

## 미리보기 주소 캐시 (`preview.ts`)

그림·영상은 `Authorization`이 필요해 `<img src>`로 직접 못 읽으므로 blob을 받아 `URL.createObjectURL`로 만든 주소를 캐시한다.
- `acquireUrl(key, load)`는 `{promise, release}`(lease)를 돌려준다. 소비자는 주소를 받기 전부터 쓰기를 포기할 때까지 소유하고 한 lease는 정확히 한 번만 반납된다. 같은 키를 여러 소비자가 공유한다.
- `evictUrls()`는 소유자가 없고 문서의 `img, video`가 쓰지 않는 주소만 상한 300개에 맞춰 `revokeObjectURL` 한다. 모든 주소가 쓰이는 중이면 300개를 넘을 수 있다.
- 쓰는 곳: `usePreviewPath`(`web/src/outputs/media.tsx`), 생성 폼의 `ImageInput`, 레퍼런스 미리보기. 이유: DOM에 붙었는지만 보면 "React 상태로 전달됐지만 아직 commit되지 않은" 주소가 해제된다([[web-ui-review-lessons]]).

## 위 줄과 세션 상태

공통 상태는 모든 화면 위의 한 줄(`CoreHeader.tsx`)이 칩으로 보이고, 확인 대기·작업 목록은 칩이 여는 서랍이 맡는다. 구조와 규칙은 [[top-bar-and-work-drawer]]에 있다. 세션 칩과 만들기 안내 줄이 같은 값을 쓰도록 `useSessionStatus()`(`sessionStatus.ts`)가 켜진 세션·가장 최근 `session.start` 작업·요금을 한 번에 준다. `billing` 이벤트 값은 `/state` 읽기가 시작될 때의 revision과 비교해 늦게 끝난 읽기가 그 사이 온 이벤트를 덮지 않게 한다(세션 화면의 `useSessions`와 같은 규칙). 세션 읽기(`GET /me`)가 실패하거나 끝나기 전에는 `Core.tsx`가 `Failure`+다시 로그인 버튼 또는 `Loading`을 보인다.
- **시계**(`web/src/core/clock.ts`): `useMinuteClock(starts: readonly string[]): number`가 지금 시각(ms)을 돌려주고 시작 시각마다 분 반올림 경계와 정확한 45분 경계에서만 다시 그린다. 서버를 읽지 않는 로컬 `setTimeout`이다. 위 줄, 세션 카드·기록(`Sessions.tsx`, `SessionRecords.tsx`), 시작 단계 보기([[session-start-stages]])가 이 하나를 쓴다(예전 `useSessionClock`은 세션 페이지 안에 있었다).
- **테마**(`web/src/core/theme.tsx`): `worldMakerTheme`이 화면의 테마 하나다. Astryx `defineTheme`로 `neutralTheme`을 이어받고 목업의 바탕·패널·움푹한 칸·선·글자 세 단계·강조(밝게 `#4f46e5`, 어둡게 `#818cf8`)·성공/경고/위험/정보와 약한 바탕을 `--color-*` 토큰의 `[밝게, 어둡게]` 쌍으로 옮기고, 모서리는 컨테이너 10px·요소 8px, 글꼴은 `Pretendard` → `-apple-system` → `Segoe UI` → `Malgun Gothic` 순이다. 목업에서 온 색 값은 이 파일에만 있고 CSS 파일은 변수만 쓴다. `web/index.html`이 Pretendard 스타일시트(jsdelivr `pretendard@v1.3.9`)를 링크하며 받지 못하면 시스템 글꼴로 보인다. `neutralTheme`을 직접 쓰는 곳은 없다.
  `ThemePreferenceProvider`가 이 테마를 `Theme`의 `mode`와 함께 감싼다. 저장 키는 `localStorage`의 `wm.theme`(`light`·`dark`)이고 없거나 다른 값이면 `system`(기기 설정을 따름)이다. 저장이 막혀도(`storeValue`) 지금 대화 동안은 고른 값을 유지한다. 위 줄 버튼은 `useTheme().mode`(실제 모드)의 반대를 저장한다: 이름은 '어둡게'/'밝게'. 되돌려 '기기 설정 따르기'로 가는 세 번째 선택은 없다. 크게 보기만 이 선호와 상관없이 `Theme mode="dark"`로 감싼다([[output-tiles-and-trash-ui]]). 시험은 `web/src/core/theme.test.tsx`·`web/src/core/core.test.tsx`.
- `GET /state` 읽기는 위 줄(`core:state`)과 메뉴 배지(`shell:sessions`, [[web-shell-and-menus]])가 서로 다른 키로 따로 읽는다(코드가 그렇게 둔다. 같은 키에는 같은 대상만 넣는다는 `readResource` 규칙 때문에 소비자를 둘로 나눈 것으로 보이며 설계는 선택을 구현자에게 맡겼다).
- 빌드 실패 띠: `build.ok === false`이면 위 줄 아래에 "새 화면 빌드 실패 — 마지막으로 성공한 화면입니다. 기록: <log>"가 남는다([[web-build-and-serving]]).
- 알림: `Core.tsx`의 `toast`는 `Notice`를 4초 동안 띄운다. 알림 호스트는 `NoticeProvider` 하나로, 모달(native `Dialog`) 안에서도 오류가 보이게 한다.
