---
description: 결과 화면(작업물·휴지통)이 쓰는 메이슨리 결과 칸·고르기 막대·비교함, 항상 어두운 크게 보기(잘리지 않는 무대, 정보 칸, 안 넓어지는 내용), 확인·되돌리기 흐름과 이벤트로 지우는 항목 정리
---

# 결과 칸·크게 보기·휴지통 (화면)

결과를 그리는 부품은 `web/src/outputs/`에 한 벌만 있고 결과 메뉴의 작업물·휴지통이 같은 `OutputTile`로 쓴다(실패한 작업은 결과 칸이 아니라 줄이다, [[job-rows-and-filters]]).
칸의 겹친 고르기 칸·덧칠·재생 표시는 직접 만드는 마크업(`outputs.css`)이고 칸의 글자·버튼·날짜 제목·빈 상태·실패는 Astryx다. 이유와 대응표는 [[web-astryx-conventions]]에 있다.
서버 규칙은 [[output-trash]], 위험 조작 부품은 [[danger-actions-ui]], 화면 지도는 [[web-ui-overview]]에 있다.

## 구성

- `OutputsProvider`(`web/src/outputs/OutputsProvider.tsx`): 로그인 경계 안에 한 번 놓인다(`Shell`이 `CoreProvider` 안에 배치). 메뉴를 옮겨도 열린 확인 창·되돌리기·비교함이 유지된다. `openViewer`·`compareAdd`·`openCompare`·`trashOutputs`·`restoreOutputs`와 `busy`를 `useOutputs()`로 준다. 이 안에 크게 보기(`OutputViewer`)·비교(`Compare`)·휴지통 확인(`DangerConfirm`)·되돌리기(`UndoToast`)가 있다.
- **`OutputTile`**: 그림·영상이 같은 칸이고 **원래 비율**이다. 칸 하나는 `figure.wm-output-tile`이고 안에 미리보기를 여는 `button`(`img` 또는 `video`와 영상의 `▶`), 왼쪽 위 고르기 `label`+체크박스, 오른쪽 위 빠른 동작, 아래 설명 덧칠(`figcaption`)이 겹쳐 있다. 정사각형 틀이 없어 그림을 자르지 않는다. 영상은 `muted`·`preload="metadata"`·`playsInline`·`controls` 없는 `video`로 첫 장면만 보인다.
  - 평소에는 그림만 보인다. 마우스를 올리거나 초점이 가면 고르기 칸, **비교**(그림)·**조건 복제**, 설명(워크플로 · LoRA와 세기 · 시각 · `미대조` 배지)이 나타난다. **영상으로**는 크게 보기에만 있고 **삭제 버튼은 어디에도 없다**.
  - 하나라도 고른 동안(`wm-output-selecting`)에는 모든 칸에 고르기 칸이 보이고, 칸을 누르면 크게 보기 대신 고르기가 바뀐다. 터치 기기(`@media (hover: none)`)에서는 고르기 칸이 늘 보이고 빠른 동작은 숨겨 크게 보기에서 한다.
  - 체크는 휴지통으로 보낼 수 있는 항목(`canTrashOutput`)에만 나온다. `outputs.css`의 `.wm-output-masonry`가 날짜 묶음마다 CSS 다단(`columns: 5 210px`, 휴대폰 2단)을 만든다.
- **크게 보기와 비교 무대**: 아래 절.
- **비교함**: 그림만, 최대 6개, 다른 값은 강조한다. 비교함에 항목이 있고 아무것도 고르지 않았으면(`selecting.size === 0`) 오른쪽 아래에 썸네일과 `비교 n/6 · 보기 · 비우기` 막대(`aside`)가 뜬다. `wm.compare`(localStorage)에 저장한다. 비교 창(`Compare.tsx`)은 `Dialog` 안 스크롤 가능한 `VStack`에 칸 묶음 `Grid`와 접을 수 있는 조건 `Table`(`Collapsible`, 처음 열림, 다른 줄은 행 강조·행 머리 칸 유지)을 두며 변수가 둘 이상이면 알린다([[web-ui-review-lessons]]). 영상 비교·확대는 하지 않기로 했다.
- **비교 동기 확대**: `ZoomImage`(`web/src/outputs/ZoomImage.tsx`)는 배율 `k`(1~8)와 위치 `x`·`y`(무대 너비·높이에 대한 비율 `ZoomView`)를 제어형으로 주고받는다(`view`·`onView`). 비율로 주고받기 때문에 크기가 다른 칸끼리도 같은 부위가 맞는다. 제어 값 없이 쓰면(크게 보기) 자기 안에서만 확대하고 미디어가 바뀌면 1배로 돌아간다. `Compare`는 보기 상태 하나를 들고 모든 칸의 `ZoomImage`에 넘긴다. 그림을 누르면 열리던 크게 보기는 칸 아래 **크게 보기** 버튼으로 옮겨졌고 **확대 초기화**가 모두를 1배로 돌린다. 시험은 `web/src/outputs/outputs.test.tsx`.
- 모델(`web/src/outputs/model.ts`): `outputKey`=`JSON.stringify([job, name])`, `canTrashOutput`은 서버 `_trashable`과 같은 조건(`gen.image`·`gen.ab`이고 `succeeded`·`failed`·`cancelled`)이며 `user`·`agent`만 쓴다(`canEditOutputs`). 휴지통 표시를 클라이언트가 판정하지 않는다.
- 미리보기: `usePreview`/`usePreviewPath`(`web/src/outputs/media.tsx`)가 `acquireUrl` lease를 effect 수명으로 소유한다. 상한 300과 "사용 중" 판정은 `img, video`를 모두 본다([[web-core-runtime]]).
- **조건 복제**와 **영상으로**는 `genForm`(생성 폼 상태, [[media-menu-ui]])을 채우고 `#/media/media`로 간다. 휴대폰이 결과로 열려 폼을 아직 열지 않았어도 `pendingCopy`가 카탈로그가 올 때까지 기다린다(`fillFormFrom`).

## 크게 보기 (`OutputViewer.tsx`, `ZoomImage.tsx`, `outputs.css`)

화면 전체를 쓰는 어두운 보기다. Astryx `Lightbox`가 아니라 `Dialog`(`variant="fullscreen"`, `padding={0}`)를 쓴다 — 정보 칸과 버튼이 그림 옆에 있어야 하는데 `Lightbox`는 그림·영상만 띄우기 때문이다. 안쪽은 `ThemeContext`에서 받은 테마를 `Theme mode="dark"`로 다시 감싸, 테마 선호와 상관없이 항상 어둡다.

- **위 막대**: `i / n`, 파일 이름(넘치면 줄임)·가로×세로, `다운로드`·`비교에 추가`(그림)·`조건 복제`(조건이 있을 때)·`영상으로`(그림), 끝 칸의 위험 버튼 `휴지통으로`(`HStack minHeight={44}`), `정보`(`aria-pressed`)·`닫기`. 휴대폰에서는 글자를 숨기고 아이콘과 접근 이름만 남기며 막대는 자기 안에서 가로로 스크롤한다.
- **무대 규칙**: 그림은 항상 잘리지 않고 다 보인다. 이전에는 `.wm-zoom-stage`가 그리드 칸 안에서 `max-height: 100%`로 맞췄는데 그 칸의 높이가 auto라서 100%가 기준을 잃어, 세로 그림이 원래 높이로 그려지고 넘친 부분이 `overflow: hidden`에 잘렸다. 지금은 보기 배치가 무대(`.wm-viewer-media`)의 크기를 정하고 `.wm-zoom-stage`가 `position: relative; width/height: 100%`인 상자가 되며, 그림은 `position: absolute; inset: 0; margin: auto`에 `max-width/height: calc(100% - 32px)`로 **무대 상자**를 기준으로 맞춘다. 크기 계산이 격자 칸의 auto 높이에 기대지 않는다. 비교 창의 무대(`.wm-comparison-media`의 `.wm-zoom-stage`)도 같은 `ZoomImage`라 같은 규칙을 받는다. 영상은 `.wm-viewer-media > video`가 무대에 `object-fit: contain`으로 맞춘다.
- **확대·이동**: 휠·두 손가락·두 번 누르기·끌기와 1~8배 경계는 `ZoomImage` 그대로다(위). 양옆 큰 이전·다음 버튼, ←/→ 넘기기, Esc 닫기가 있고 확인 창이 중첩되면(`blocked`) 바깥 뷰어가 키를 먼저 소비하지 않는다. 입력·`select`·`video` 등이 키를 소유하면(정보 칸 입력 중 포함) 화살표가 결과를 넘기지 않는다. 무대 아래 안내는 `전체가 보이게 맞춤 · 휠·두 번 눌러 확대 · ←/→ 넘기기`, 확대 중에는 `N% · 두 번 눌러 원래대로`이고 휴대폰에서는 숨긴다. 영상은 `controls autoplay`로 재생하고 닫거나 넘기면 멈춘다.
- **정보 칸**(`ViewerInfo`, `i` 키 또는 `정보` 버튼으로 켜고 끔): PC는 오른쪽 폭 380px 고정, 휴대폰은 무대(높이 58dvh) 아래다. 위에서부터 `프롬프트`와 `복사`, `조건 · <워크플로>`(비교 조건에서 프롬프트를 뺀 열쇠-값을 두 칸 격자로, 입력 그림은 썸네일과 이름), A/B 값, 레퍼런스 기록, `입력 검증 안 됨` 배지, 처음 접힌 `파일 정보 · 원격 대조 OK/미대조`(작업 종류·id, 크기, sha256, 원격 이름) 순이다. 조건 칸의 입력 그림은 값이 `input:<64자 16진수>` 형식인지로 알아본다 — 서버 `file_params`는 LoKr만 담고 입력 그림은 담지 않기 때문에 그것을 입력 파일 목록으로 가정하면 썸네일 분기에 들어가지 못했다([[web-ui-review-lessons]]).
- **내용이 보기를 넓히지 않는다**: 긴 sha256·원격 이름·프롬프트는 칸 안에서 줄바꿈한다(`overflow-wrap: anywhere`, `pre-wrap`). 두 칸 본문의 첫 칸은 `minmax(0, 1fr)`이고 조건 격자의 자식은 `min-width: 0`이다. 세로 스크롤은 정보 칸(`.wm-viewer-info`) 안에서만 일어나고 무대는 스크롤하지 않는다. 가로 스크롤 막대의 정확한 원인은 확정하지 못했고(후보는 두 칸 `Grid` 자식의 최소 폭), 실제 브라우저 확인은 착륙 뒤 일로 남았다.

## 고르기 → 막대 → 확인 → 되돌리기

1. 칸의 체크로 고르면 `useSelection`이 키를 모은다. `OutputSelectionScope`가 목록/필터마다(`scope`: 작업물 `gallery`, 휴지통 `trash`) 선택 영역을 감싸고, 서버에서 사라지거나 `purging`인 항목은 정리한다. 필터를 바꾸면 비운다.
2. 하나 이상이면 `OutputSelectionBar`가 화면 아래 막대를 띄운다: `N개 고름 · 고르기 해제 | 비교 | 받기 | 휴지통으로`(휴지통 보기에서는 `받기 | 복원`, 비교 없음). 목록 칸은 그 자리에 있다. **비교**는 고른 그림을 비교함에 넣고(최대 6) 비교 창을 연다. **받기**는 고른 결과마다 원본 다운로드 링크를 차례로 누르며(`acquireUrl` lease를 1초 뒤 반납) 실패하면 `받기 실패: …` 알림이다.
3. **휴지통으로**는 `trashOutputs`가 `DangerConfirm`("휴지통으로 옮길까요?", 기본 초점 취소)을 연다. 확인하면 `POST /outputs/trash`를 한 번 보내고, 성공하면 열린 크게 보기·비교함에서 그 항목을 빼고(`removed`) 다음 항목을 보이며 남은 것이 없으면 닫는다. 실패하면 확인 창과 선택이 남아 같은 항목으로 다시 시도할 수 있다.
4. 성공하면 `UndoToast`("휴지통으로 옮겼습니다 (N개)")가 10초 보이고 **되돌리기**는 `POST /outputs/restore`를 같은 항목으로 한 번 보낸다. 다른 결과 조작이 진행 중이면(`lock`) "다른 결과 조작이 진행 중입니다"로 실패한다.
5. 조작 뒤에는 영향을 받은 작업 id마다 `job` 이벤트를 내보내 목록들이 서버 상태를 다시 읽게 한다.

다른 사용자·에이전트의 삭제는 `OutputsProvider`가 `job`·`hello`·`resync` 이벤트마다 열린 뷰어·비교함이 가진 작업만 `GET /jobs/:id`로 대조해(작업 id별 `readJob`) 사라진 항목을 뺀다([[web-ui-review-lessons]]). 404도 "사라짐"으로 본다.

## 결과 메뉴

- **작업물**(`web/src/pages/results/Outputs.tsx`, `gallery.ts`의 `loadGallery`): `PageHeader` `결과`와 종류 `SegmentedControl`(전체·그림·영상), 개수, 오른쪽 `휴지통 N` 버튼(`#/results/trash`)이 머리다. 머리 아래에 실패 줄과 진행 중 묶음([[job-rows-and-filters]])이 오고 그 아래가 날짜 묶음(`Heading level={3}`) 메이슨리다. 보관 여부 둘 다 `GET /jobs?archived=…&limit=1000`으로 읽어 그림·영상 파일을 최근 순으로 모으고 48개씩 **더 보기**한다. `job` 이벤트로 다시 읽는다.
- **휴지통**(`web/src/pages/results/Trash.tsx`): 머리는 `휴지통`, 같은 종류 전환, `결과로`, 끝 칸(`HStack minHeight={44}`)의 `휴지통 비우기`(`DangerConfirm`에 개수, "되돌릴 수 없습니다")다. `GET /trash`(`job` 이벤트로 보충)를 같은 `OutputTile`(`restore`)로 그린다 — 칸은 `GET /jobs/:id/trash/:name`으로 미리보기를 받고 크게 보기는 열지 않으며 누르면 고르기가 바뀐다. 칸마다 **복원**이 있고 막대의 **복원**도 있다. `purging` 항목은 `비우기 중단됨`만 보이고 복원·체크가 없다. 비우기는 일부만 끝나고 실패할 수 있어 성공·실패와 관계없이 휴지통과 작업물을 다시 읽는다.

## 확인 범위

시험은 `web/src/outputs/outputs.test.tsx`(칸에 삭제 없음, 고를 때 목록 DOM 불변·막대 양 끝, 확인·취소·되돌리기, 크게 보기에서 지운 뒤 다음 항목, 다른 사람의 삭제 반영, 비교함 규칙, 조건 복제, 입력 그림 썸네일), `web/src/outputs/media.test.tsx`, `web/src/pages/results/results.test.tsx`다. jsdom은 레이아웃을 재지 못해 무대·정보 칸의 배치와 가로 넘침은 시험이 보지 못한다. 이 위키를 쓰면서 실행하지 않았고, 영상이 있는 실제 세션·작업물·휴지통 화면과 PC·휴대폰 실제 배치는 확인하지 못했다.
