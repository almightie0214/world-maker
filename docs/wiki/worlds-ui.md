---
description: 세계 메뉴 화면(web/src/pages/worlds)의 목록·편집 폼·출연·LLM 세계관 쓰기, _worlds.json 해시 조건 저장, 409·삭제·화면 왕복 때 작성값 보존 규칙
---

# 세계 메뉴 화면

세계는 `_worlds.json` 하나에 담긴 목록이고 화면(`web/src/pages/worlds/Worlds.tsx`)이 그 전체를 해시 조건으로 다시 쓴다. 화면 명세는 `spec/factory.md` 7절의 "세계 메뉴", 새 캐릭터에서 세계를 고르는 쪽은 [[characters-menu-ui]], 지도는 [[web-ui-overview]]에 있다.

## 화면

`PageHeader` "세계" 아래 PC는 왼쪽 목록(약 280px)과 오른쪽 편집 카드, 휴대폰은 한 칸이다(`Grid`의 `gridTemplateColumns`). 편집은 `Card` 안의 `form`이다([[web-astryx-conventions]]).

- **세계 목록**: 세계마다 이름과 `장르 · 소속 n명`(장르가 없으면 `장르 미지정`)이 보이는 버튼이고 마지막에 `새 세계`가 있다.
- **세계 편집** 카드: 이름(필수)·장르가 한 줄, `세계관` 이름표 줄 오른쪽의 `초안 받기`·`자동으로 쓰기`와 그 아래 글 칸·쓰는 중 상태, 그리고 **출연** 목록(캐릭터마다 `Avatar`·`이름 · 토큰`과 `SegmentedControl` `안 나옴`·`소속`·`까메오`가 한 줄). 카드 하단에 붙는(sticky) 저장 줄에는 `저장`(주)과 `저장하지 않은 변경`/`바뀐 내용 없음` 글자, 끝 칸의 위험 버튼 `삭제`가 있다. 다른 세계 소속인 캐릭터에는 "지금 소속: 그 세계"가 함께 보인다.
- **저장**은 목록 전체를 `PUT /pack-registry/_worlds.json`으로 쓴다. 본문의 `X-Sha256`과 읽을 때 받은 `X-Base-Sha256`을 붙이고, 해시는 `web/src/pages/worlds/sha256.ts`가 계산한다(Web Crypto가 없는 LAN HTTP에서는 같은 결과를 내는 JS 구현). 새 세계의 id는 화면이 `w_` + 6자 16진수로 만든다.
  소속을 이 세계로 옮기면 저장할 때 예전 세계의 소속에서 뺀다. 같은 이름은 저장하지 않는다.
- **초안 받기**(semi)는 폼 값을 씨앗(`slots`)으로 `factory.generate {target: "world"}`를 접수하고, 끝나면 `world.json`의 세계관을 폼에 넣는다(빈 이름·장르만 채운다). **자동으로 쓰기**(auto)는 저장된 세계를 고치는 중이면 `world`를 함께 보내 서버가 바로 쓰고, 화면은 쓴 세계를 다시 연다.
  작업이 도는 동안 두 버튼이 꺼진다. 결과는 `job` 이벤트로 받는다(타이머 없음).
- **삭제**는 `DangerConfirm`("세계 삭제", 캐릭터는 남고 이 세계와의 소속·까메오만 사라진다, 되돌릴 수 없다)을 거친다. 버튼은 저장 줄(`HStack justify="between"`)의 끝 칸(`HStack minHeight={44}`)에 있고, 눌러도 확인 창만 열리며 요청은 확인 뒤에만 나간다([[danger-actions-ui]]).

## 상태 소유 (`model.ts`)

`worldsModel(api, events, toast)`가 `WeakMap<Api, WorldsModel>`로 로그인 세션마다 하나다. 폼·진행 중 작업·읽기 상태가 React 컴포넌트가 아니라 이 모델에 있어, 메뉴를 떠났다 돌아와도 작성값과 작업 결과를 잃지 않는다(`useSyncExternalStore`로 구독).

- 갱신: `registry`(`_worlds.json`)·`pack` 이벤트, 메뉴 진입, `hello`·`resync` 때 `readResource`로 목록과 `GET /packs`를 읽는다. 404는 한 번도 저장하지 않은 빈 목록으로 본다.
- **409**: 목록만 다시 읽고 작성 중인 폼은 둔다. 출연 선택(`cast`)이 서버 값에 덮이지 않게 `castPinned`가 있다. 저장·삭제를 시도한 순간부터, 사용자가 세계를 명시적으로 다시 열기 전까지 진행 중이거나 예약된 모든 읽기가 목록만 갱신한다.
  호출별 인자가 아니라 쓰기 시작점에서 상태로 걸어 둔 이유는 [[web-ui-review-lessons]]에 있다.
- 자동 쓰기 결과가 도착했을 때 사용자가 이미 다른 세계로 옮겼거나(`target`) 폼을 고쳤다면(`revision`) 폼을 덮지 않는다.

## 확인 범위

`web/src/pages/worlds/worlds.test.tsx`가 목록·저장·삭제 확인·409 보존(지연시킨 보충 읽기 중 이벤트 포함)·재진입 보존을 다룬다. 이 위키를 쓰면서 실행하지 않았다.
