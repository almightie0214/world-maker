---
description: web/src/nav/menus.ts 목록 하나에서 왼쪽 메뉴·아래 탭·첫 화면·주소 인자·지연 로드를 만드는 화면 뼈대, 화면이 직접 그리는 PageHeader, 위 줄 자리, 메뉴를 하나 더하는 방법
---

# 화면 뼈대와 메뉴 목록

메뉴를 늘려 갈 수 있게, 메뉴·보기·페이지 연결의 정의는 `web/src/nav/menus.ts`의 `menus` 배열 하나뿐이다. 뼈대(`web/src/shell/Shell.tsx`)는 이 목록에서 모든 것을 만든다.
전체 지도는 [[web-ui-overview]]에 있다.

## 목록의 모양

- `MenuDef { id, label, icon, views: ViewDef[], mobile: boolean }`, `ViewDef { id, label, param?, load }`. `load`는 `() => import(페이지)`다. `param: true`인 보기는 주소 끝에 인자를 받는다(아래 경로).
- 현재 목록(순서대로): `media`(**만들기**, 보기 `media` 하나, [[media-menu-ui]]) · `results`(**결과**: `outputs` 작업물, `trash` 휴지통, [[output-tiles-and-trash-ui]]) · `characters`(**캐릭터**: 보기 `list` 하나, `param: true`, [[characters-menu-ui]]) · `worlds`(**세계**, [[worlds-ui]]) · `sessions`(**세션**, [[sessions-menu-ui]]). 다섯 모두 `mobile: true`다. 메뉴 id는 예전 그대로이고 첫 메뉴 이름만 "그림·영상"에서 "만들기"로 바뀌었다. 실패 보기(`failed`)와 캐릭터의 `pipeline`·`factory` 두 보기는 없다.
- 페이지는 `lazy(view.load)`로 감싸 처음 열 때만 받는다. 그래서 메뉴가 늘어도 첫 화면 읽기가 커지지 않는다. 페이지 기본 내보내기가 화면이다.

## 뼈대가 하는 일 (`Shell.tsx`, `shell.css`, `web/src/nav/route.tsx`)

- **경로**: `#/<메뉴 id>/<보기 id>`, 보기에 `param: true`가 있으면 `#/<메뉴>/<보기>/<인자>`도 같은 보기다(`readRoute`, `pathFor`; 인자는 `encodeURIComponent`). 화면은 `useRouteParam()`으로 인자를 읽는다. 인자가 없는 주소도 같은 보기이고, 그 밖의 주소나 깨진 인코딩은 폭에 맞는 첫 화면으로 `replaceState` 한다 — PC는 `media`(`#/media/media`), 휴대폰은 `results`(`#/results/outputs`).
  옛 `#/make/make`·`#/results/failed`·`#/characters/pipeline`·`#/characters/factory`도 모르는 경로라 같은 길로 첫 화면에 간다. `#token=`으로 시작하는 주소는 경로보다 먼저 `loadToken()`이 읽고 주소에서 지운 뒤 첫 화면 경로로 바뀐다([[web-core-runtime]]).
- **폭 기준**: `MOBILE_QUERY = '(max-width: 768px)'`. `useMobile`(`web/src/shell/useMobile.ts`)이 `matchMedia` 변경을 따르고 `Shell.tsx`가 다시 내보내 페이지들이 칸 수를 정하는 데 쓴다([[web-astryx-conventions]]).
- **PC**: Astryx `AppShell` + `SideNav`(메뉴마다 `SideNavItem`). `AppShell`의 모바일 내비는 폭과 상관없이 끄고(`mobileNav={{ breakpoint: 'none', hasToggle: false }}`), 휴대폰 폭에서는 `SideNav`를 주지 않고 직접 만든 아래 탭을 쓴다.
- **휴대폰 아래 탭**: Astryx에 아래 탭 부품이 없어 `Button`과 테마 변수로 만든다(`.wm-bottom-tabs`, 높이 변수 `--wm-bottom-tabs-height`). `mobile: true`인 메뉴가 5개 이하면 모두 탭으로 보이고(지금 다섯 개 전부), 6개 이상이면 앞의 4개만 보이고 나머지는 "더보기"(`BottomSheet`)로 간다(`Shell.tsx`의 `tabCount`).
  페이지 아래 여백(`.wm-page-mobile`)과 선택 막대 위치도 이 높이 변수를 쓴다([[danger-actions-ui]]).
- **화면 머리는 화면이 그린다**: Shell은 메뉴 이름 `Heading level={1}`도 보기 전환 `SegmentedControl`도 그리지 않는다. 공용 `PageHeader`(`web/src/ui/PageHeader.tsx`: 제목 1수준·보조 글자·오른쪽 동작 칸)를 각 화면의 진입 파일이 한 번 그린다. 그래서 페이지 안의 다른 제목은 2수준부터다. 페이지를 받는 동안의 대기는 `ui/status`의 `Loading`이다.
- **위 줄 자리**: `<header class="wm-header">`(`aria-label="공통 상태"`)의 `AppShell` `topNav` 자리에 `CoreHeader`와 `Shell`이 받은 `header` 속성을 넣는다. 위 줄의 구성·서랍·확인 대기는 [[top-bar-and-work-drawer]]에 있다. 높이는 `max-height: 50dvh`에 세로 스크롤이다([[web-ui-review-lessons]]).
- **감싸는 순서**: `Shell`은 `ThemePreferenceProvider`(`web/src/core/theme.tsx`, world-maker 테마 하나와 밝기 선호, [[web-core-runtime]]) → `CoreProvider`(로그인 경계) → `OutputsProvider` → `ShellContent` → `ShellLayout`이다. `ShellLayout`도 같은 모드·같은 `worldMakerTheme`으로 `Theme`를 한 번 더 감싼다. `ShellLayout`은 로그인 경계 안쪽의 배치만 맡고 `counts` 속성으로 개수를 받아 배치 시험이 따로 쓴다.
- **메뉴 배지**: `ShellContent`가 메뉴 id별 개수를 계산해 `ShellLayout`에 `counts`로 넘긴다. 결과 = `useGenWork()`(`web/src/jobs/useGenWork.ts`)의 `open.length + failed.length`(어느 쪽이든 1000개 상한에 닿으면 "1000+"), 세션 = `GET /state`의 `sessions.length`(`session` 이벤트로 다시 읽음). 0이면 배지를 그리지 않는다. 왼쪽 `SideNavItem`은 `endContent`로, 아래 탭은 글자 옆에, 더보기 시트 안 메뉴는 `Button endContent`로 같은 `Badge`를 그리며 '더보기' 버튼에는 숨은 메뉴의 합계가 보인다. 배지는 `role="img"`에 "결과 3개 진행·실패"·"세션 2개 켜짐" 같은 이름을 가지고 메뉴에 `aria-describedby`로 연결된다. 시험은 `web/src/shell/ShellBadges.test.tsx`.
- 진입점 `web/src/main.tsx`가 Astryx CSS와 테마 CSS를 불러와 `Shell`을 그린다.

## 메뉴를 하나 더하려면

1. `web/src/pages/<새 메뉴>/` 폴더에 페이지를 만들고 진입 파일이 `PageHeader`를 그리게 한다.
2. `menus.ts`에 한 항목을 더한다. 왼쪽 메뉴·아래 탭·첫 화면은 따로 고치지 않는다. 휴대폰 메뉴가 6개 이상이 되면 5번째부터 자동으로 "더보기"에 들어간다.

시험의 경계: 실제 메뉴의 보기 id를 단언하는 시험은 `web/src/nav/menus.test.tsx` 하나이고 메뉴 선언만 본다. `web/src/shell/Shell.test.tsx`·`ShellBadges.test.tsx`·`web/src/core/core.test.tsx`는 시험 안에서 만든 메뉴 정의로 주소·탭·숫자를 보며 실제 보기 id에 기대지 않는다. 그래서 보기를 바꾸는 변경은 `menus.ts`와 `menus.test.tsx`만 함께 고치면 된다. 휴대폰 아래 탭 버튼의 배치 규칙은 실제 Astryx `Button`과 실제 `shell.css`를 적용한 시험으로 지킨다(Astryx `Button`에 `xds-button` 클래스가 있다는 가정이 틀렸던 사연은 [[web-ui-review-lessons]]).
