---
description: 제어판 화면을 Astryx 부품으로만 짓는 규칙 — 배치·글자·표·접기·로그·상태 표시 대응표, 직접 만들어도 되는 예외와 그 이유, 남은 CSS 네 개, 검사 스크립트 astryx-check
---

# 화면의 Astryx 부품 규칙

화면은 처음 옮길 때([[web-ui-overview]])는 버튼·입력·대화상자·알림에만 Astryx를 썼고 표·접기·배치·글자·로딩·빈 상태는 직접 만든 HTML과 CSS였다. 지금은 **Astryx에 맞는 부품이 있으면 그 부품을 쓴다**가 규칙이다.
기능·흐름·서버 요청은 그대로이고 바뀐 것은 화면을 그리는 마크업뿐이다. 데이터·상태·요청 코드(`web/src/core/api.ts`, `events.ts`, `resources.ts`, `preview.ts`와 각 `model.ts`·`state.ts`, `genForm.ts` 등)와 메뉴 목록 `web/src/nav/menus.ts`는 건드리지 않았다.
코드와 다르면 코드가 맞다.

## 맨 HTML 대신 쓰는 부품

| 이전 | 지금 | 메모 |
| --- | --- | --- |
| `div`·`flex`·`grid`+`gap` 클래스 | `HStack`·`VStack`·`Stack`, `Grid`(`columns`, `GridSpan`) | 간격은 Astryx 단계 숫자(`gap={4}`)만 쓴다 |
| `h1`~`h4`, `p`, `strong`, `span`, `code` | `Heading`, `Text`, `Code` | 아래 "제목 수준" |
| `table` | `Table` | 넓이가 모자라면 Table이 가로로 스크롤한다 |
| `details`·`summary` | `Collapsible` | 아래 "접기" |
| `pre` 로그 | `CodeBlock`(`isWrapped`, `maxHeight`, 복사 버튼) | 리포트 파일은 `Markdown density="compact"` |
| 직접 그린 테두리 묶음 | `Card` | `role="article"`·영역 이름은 그대로 단다 |
| `fieldset`(체크 목록) | `CheckboxList` | 세션 모델 바꾸기·레퍼런스 사용처 |
| 링크 `a`, 시각 `time` | `Link`, `Timestamp` | 열쇠-값 줄은 `MetadataList` |
| 상태 글자 | `Badge` | 원격 대조/미대조, 반영됨/반영 안 됨, 비우기 중단됨 |

- **두 칸 화면**(만들기·세계)은 `Grid`의 `gridTemplateColumns`에 `mobile ? 'minmax(0, 1fr)' : <왼쪽> <오른쪽>`(만들기는 `minmax(0, 1fr) 340px`, 세계는 `280px minmax(0, 1fr)`)를 준다. `mobile`은 `useMobile()`(`web/src/shell/useMobile.ts`, `MOBILE_QUERY = '(max-width: 768px)'`)이고 `web/src/shell/Shell.tsx`가 다시 내보낸다. `web/src/ui/danger/SelectionBar.tsx`는 순환을 피하려고 `useMobile.ts`를 직접 읽는다.
- 칸 수가 저절로 바뀌는 목록(결과 칸·비교 칸·레퍼런스·공장 비교)은 `Grid columns={{ minWidth, repeat }}`다. 결과 칸은 이 규칙이 아니라 CSS 다단 메이슨리(`.wm-output-masonry`)다. 캐릭터 카드는 `columns={mobile ? 1 : { minWidth: 270, repeat: 'fill' }}`다.
- **제목 수준**: 보기 제목 1수준은 Shell이 아니라 각 화면이 공용 `PageHeader`(`web/src/ui/PageHeader.tsx`)로 한 번 그린다. 그래서 화면 안의 다른 제목은 2수준부터다. 결과 화면의 3수준 제목은 날짜 묶음뿐이어야 해서, 결과 화면의 빈 상태는 `Empty`에 `headingLevel={2}`를 준다([[web-ui-review-lessons]]).
- **접기**: Astryx `Collapsible`은 `<button aria-expanded>`와 내용 `div`를 그리고 기본값이 "열림"이며 닫혀도 내용을 숨긴 채 남긴다. 그래서 모든 곳이 `isOpen`을 직접 적고, 닫혀 있는 동안에는 내용을 그리지 않는다(`{open && …}`). 열 때만 읽는 곳은 `JobLog`의 로그 받기와 세션 기록의 작업 목록이다([[job-rows-and-filters]], [[sessions-menu-ui]]).
- **테마**: 화면은 `web/src/core/theme.tsx`의 world-maker 테마 하나(`defineTheme`로 neutral을 이어받아 목업 색·글꼴·모서리를 Astryx 토큰에 옮긴 것)를 쓴다. `neutralTheme`을 직접 쓰는 곳은 없고 색 값이 정의되는 곳은 이 파일뿐이다([[web-core-runtime]]).
- **로그 끝으로 따라가기**: `JobLog`는 `CodeBlock`의 `ref`(`<pre>`) 안에서 스크롤 소유 요소를 찾아 끝으로 내린다. 내부 클래스 이름에 기대지 않는다.

## 공용 상태 표시 (`web/src/ui/status.tsx`)

로딩·빈 상태·실패를 보이는 맨 `<p>`는 이 셋으로 바뀌었다. 시험은 `web/src/ui/status.test.tsx`다.

- `Loading({label})`: Astryx `Spinner`(`progressbar` 역할, 이름은 `label`). 이전에 로딩 글자를 `status` 역할로 찾던 시험은 이 역할과 이름으로 찾는다.
- `Empty({title, description?, actions?, headingLevel = 3})`: `EmptyState isCompact`. 제목 수준은 호출자가 정할 수 있다.
- `Failure({message, onRetry?, compact?})`: 기본은 `Banner status="error"`(`role="alert"`)이고 `onRetry`가 있으면 "다시 시도" 버튼이 붙는다. `compact`는 칸 안의 짧은 실패(결과 칸·비교 칸 미리보기 실패)용으로 같은 알림 역할의 `Text` 한 줄이다.

## 직접 만들어도 되는 것과 이유

Astryx에 맞는 부품이 없거나 맞지 않는 것만 맨 요소·직접 CSS로 남는다.

- **휴대폰 아래 탭**(`web/src/shell/Shell.tsx`의 `wm-bottom-tabs`, 높이 변수 `--wm-bottom-tabs-height`): Astryx `MobileNav`는 옆에서 나오는 서랍이고 아래 탭 부품이 없다. 탭 안 세로 묶음 `span`(`wm-bottom-tab-content`)이 Shell의 유일한 예외다([[web-shell-and-menus]]).
- **고른 항목 막대**(`SelectionBar`·`SelectionArea`): `document.body`에 붙는 고정 막대, 목록이 밀리지 않게 늘 비워 둔 아래 여백, 아래 탭 위에 쌓기, z-index 순서는 CSS 규칙이다. 안쪽 배치는 `HStack`이다([[danger-actions-ui]]).
- **결과 칸**(`web/src/outputs/OutputTile.tsx`, `web/src/pages/results/PendingTile.tsx`): 원래 비율 메이슨리 칸, 그 위에 겹친 44px 고르기 칸·덧칠(마우스를 올리거나 초점이 가면 보임), 재생 표시, 미리보기를 여는 `button`이 맨 요소다. Astryx `CheckboxInput`은 늘 보이는 이름표를 그리고 `Thumbnail`은 64px 첨부용이기 때문이다. 휴지통 화면(`Trash.tsx`)은 결과 칸을 직접 그리지 않고 `OutputTile`을 쓰므로 이제 이 예외가 없다. 칸의 글자·버튼은 Astryx다. 비교 칸 미리보기 단추(`web/src/outputs/Compare.tsx`)도 같은 이유로 맨 `button`이다.
- **크게 보기와 `ZoomImage`**(`web/src/outputs/OutputViewer.tsx`, `ZoomImage.tsx`): 정보 칸과 버튼(다운로드·영상으로·비교·휴지통으로)이 그림 옆에 있어야 한다. Astryx `Lightbox`는 그림·영상만 띄우는 대화상자라 이 칸을 담지 못한다. 그래서 `Dialog`(`variant="fullscreen"`)를 쓰고 확대·이동·두 손가락 확대·화살표 이동은 직접 둔다. 무대·정보 칸의 높이·스크롤 경계는 `outputs.css`가 맡고, 그 자리인 `OutputViewer.tsx`의 `div`(뷰어 바깥·본문·무대 칸)와 `ZoomImage.tsx`의 무대 `div`가 맨 요소다([[output-tiles-and-trash-ui]]).
- **`Video`**(`web/src/outputs/media.tsx`): 맨 `<video>`(속성, 화면에서 사라질 때 멈춤). **가리기** 흐림(`body.hide-media`)은 `img`·`video`·`textarea`·`.wm-gate-detail`에 걸린다([[web-core-runtime]]).
- **위 줄의 스크롤 경계**(`shell.css`의 `50dvh`)와 칩 모양 클래스(`core.css`). 위 줄은 상태 표시이지 이동 메뉴가 아니므로 Astryx `TopNav` 대신 `<header>` 안의 `HStack`을 `AppShell`의 `topNav` 자리에 넣는다. 칩·서랍·확인 대기 목록 자체는 Astryx `Button`·`Drawer`·`TabList`로 그린다([[top-bar-and-work-drawer]]).
- **위험 버튼의 끝 칸**: 안전한 버튼이 위험 버튼 자리로 밀려 들어가지 않게, `HStack justify="between"`의 끝 칸을 항상 두고 `minHeight`(44)로 자리를 비워 둔다. 적용 위치는 [[danger-actions-ui]]의 "배치 규칙"에 있다.

## 남은 CSS와 검사 스크립트

CSS 파일은 `web/src/shell/shell.css`, `web/src/ui/danger/danger.css`, `web/src/outputs/outputs.css`, `web/src/core/core.css` 넷뿐이다. 이전의 화면별 CSS(작업·파이프라인·공장·생성·레퍼런스·결과·실패·세션·세계)는 없다. 색은 테마 변수(`--color-*`)만 쓰고 `white`·`black`·`#` 색·`rgb(`는 쓰지 않는다. `web/vite.config.ts`는 이 넷과 Astryx CSS만 시험에 싣는다.

`web/scripts/astryx-check.mjs`(`node web/scripts/astryx-check.mjs <폴더나 파일…>`)가 이 규칙을 지킨다. Node 기본 모듈만 쓰고 의존성을 더하지 않는다.
- 시험이 아닌 `.tsx`에서 금지 태그(`div`·`span`·`p`·`h1`~`h6`·`pre`·`table`·`details`·`a`·`ul`·`button`·`input`·`label` 등)가 JSX 여는 태그로 나오면 `파일:줄`과 이유를 찍고 1로 끝난다.
- 허용 태그는 `form`·`section`·`article`·`aside`·`nav`·`header`·`figure`·`figcaption`·`img`·`video`·`svg`·`path`와 Fragment다.
- 파일별 예외는 스크립트의 `exceptions` 표가 전부다: `web/src/shell/Shell.tsx`(`span`), `web/src/outputs/ZoomImage.tsx`·`web/src/outputs/OutputViewer.tsx`(`div`), `web/src/outputs/OutputTile.tsx`(`div`·`button`·`label`·`input`·`span`), `web/src/pages/results/PendingTile.tsx`(`div`·`button`), `web/src/outputs/Compare.tsx`(`button`). 경로가 `/web/src/` 아래 그 위치일 때만 예외가 걸리고 다른 폴더의 같은 이름 파일에는 걸리지 않는다.
- `.css`는 위 네 파일이 아니면 어긴 것이고, 허용 파일 안에서도 테마 변수가 아닌 색 값을 거부한다(주석은 줄 번호를 유지한 채 무시).
- 시험은 `web/scripts/astryx-check.test.mjs`(임시 폴더에 어긴 예·예외 예·CSS 예를 만들어 종료 코드를 본다)이고 vitest 기본 `include`로 `npm test`와 함께 돈다.
- CI는 `.github/workflows/ci.yml`에서 백엔드 전체 테스트와 프런트엔드 테스트·빌드를 실행한다. 스타일 규칙은 `node web/scripts/astryx-check.mjs web/src`로 별도 확인할 수 있다.

## 시험이 마크업에 기대는 방식

부품 시험은 동작을 본다. `details`·`summary`·`pre`·클래스 이름·`p` 선택자 대신 역할·이름(`button[aria-expanded]`, `progressbar`, `region`, `article`)과 부품이 그리는 실제 DOM·CSS를 쓴다. 배치 선언을 보는 시험은 실제 Astryx CSS를 `web/src/outputs/testStyles.ts`의 `applyAstryxStyles`로 필요한 규칙만 걸러 적용해 계산값을 본다(jsdom은 레이아웃을 재지 못한다).

## 알려진 한계

- 빌드 청크 크기 경고(500kB 초과)는 이 변경 전부터 있었고, 부품을 더 들여오면 커질 수 있다. 줄이는 일은 하지 않았다.
- 실제 브라우저(PC·휴대폰)에서의 결과 칸 고르기·크게 보기 확대·로그 접기·공장 표 가로 스크롤은 확인하지 못했다(사람 확인으로 남았고 이 위키 작성 때 하지 않았다).
