---
description: 화면 이식·Astryx 전환·화면 재구성 중 리뷰에서 깨진 가정과 현재 코드가 지키는 경계 — 공유 읽기 키, 미리보기 주소 소유, 입력 키 격리, 작성값 수명, 접수 잠금, 알림 호스트, 지운 CSS의 배치 계약·Dialog 스크롤·공용 부품 기본값, 프리셋의 optional null·409 안내 전달
---

# 화면 리뷰 교훈

Astryx 화면을 옮기며 리뷰가 지적하고 고친 것들이다. 실패 메시지가 아니라 "어떤 가정이 깨졌고 지금 어디서 지키는가"를 적는다. 화면 지도는 [[web-ui-overview]]다.
서버 쪽 교훈은 [[factory-review-lessons]], [[session-runtime-review-lessons]]에 있다.

## 읽기와 갱신

- **같은 키의 읽기는 마지막 요청으로 교체된다.** `readResource`(`web/src/core/resources.ts`)는 진행 중 읽기 뒤에 대기 콜백을 하나만 둔다. 작업 id별 변경 이벤트를 한 키에 넣으면 다른 작업의 이벤트가 유실돼 삭제된 항목이 뷰어·비교함에 남았다.
  `OutputsProvider`는 읽기를 인스턴스·작업 id별(`outputs:media:<instance>:<id>`)로 나눈다. 공통 `readResource`의 합치기 규칙 자체는 의도라 바꾸지 않았다. 새로 `readResource`를 쓸 때는 키가 "서로 바꿔 써도 되는 같은 자원"인지 먼저 본다. ([[web-core-runtime]], [[output-tiles-and-trash-ui]])
- **대상만 정확히 읽으려면 필터를 서버에서 먼저 걸고 상한을 적용한다.** 너무 넓게 읽고 화면에서 거르면 관계없는 최근 작업이 `limit`을 채워 오래된 진행 중 작업이 빠진다. 그래서 `GET /jobs`가 `kind`·`state`를 여러 값으로 받고, 화면은 진행 중(`open`)과 실패(`failed`)를 두 요청으로 나눠 동시에 보낸다(쌓인 실패가 진행 중을 밀어내지 않게). 세션 기록도 세션 작업 종류만 서버에서 거른다. ([[job-rows-and-filters]], [[sessions-menu-ui]])
- **`job` 이벤트는 id만 담고 있어 처음 보는 id는 소속을 확인해야 한다.** 세션 기록은 `GET /jobs/:id`로 소속 세션과 종류를 확인한 뒤에만 다시 읽는다(`web/src/pages/sessions/SessionRecords.tsx`).
- **지운 코드의 마지막 호출자가 남긴 선언도 정리한다.** 작업 구역(작업 방)을 지우면서 마지막 소비자가 사라진 공통 상태 표 `STATE_KO`가 `web/src/jobs/types.ts`에 남아 있었다. 같은 이유의 `isLife`와 함께 지웠고, 저장소 전체에서 더 이상 참조가 없음을 확인했다. 공통 부품은 실제 소비자가 있는 것만 남긴다.
- **시계는 한 곳에 둔다.** 45분 경고·경과 분을 세션 페이지 안의 훅이 가지고 있으면 위 줄·시작 단계 보기가 같은 계산을 복사하게 된다. 그래서 `useMinuteClock`(`web/src/core/clock.ts`)으로 옮겨 세 곳이 같은 경계(분 반올림·정확한 45분)에서 서버 조회 없이 갱신한다. ([[web-core-runtime]], [[session-start-stages]])
- **증분 로그는 대상별 커서로 읽는다.** `StartStatus`의 시작 로그는 모든 로그 이벤트마다 처음부터 받던 것을, 작업 id 필터 + `X-Log-Offset`(UTF-8 바이트 offset) 커서 + 누적 본문 + 직렬 읽기 + 열림 수명으로 고쳤다. 접어도 커서를 유지하고 실패 뒤 같은 offset으로 다시 읽는다.
- **409 때 작성 중인 폼을 지키는 수명은 호출 하나가 아니라 상태가 소유한다.** 세계 폼의 `refresh(preserveForm)` 인자는 직렬화 큐의 다른 읽기와 공유되지 않아 이벤트 읽기가 출연 선택을 덮었다. `web/src/pages/worlds/model.ts`는 쓰기 시작점에서 `castPinned`를 걸고 모든 조회 병합점이 이를 확인한다(명시적으로 다시 열 때까지). ([[worlds-ui]])

## 수명과 소유

- **미리보기 주소는 DOM이 아니라 소유자가 지킨다.** 주소 생성이 끝났다고 소비자가 붙인 것은 아니다. 한 소비자의 effect가 다른 소비자에게 전달 중인(React 상태로는 갔지만 commit 전인) 주소를 해제할 수 있었다. `acquireUrl`의 lease(소유 수, 중복 반납 무시)로 바꾸고 `usePreviewPath`·`ImageInput`·`PromptTools`의 같은 패턴을 모두 effect 수명 소유로 옮겼다.
  정리는 소유자가 없고 `img, video`가 쓰지 않는 주소에만 걸린다. ([[web-core-runtime]])
- **화면(unmount)보다 오래 살아야 하는 작성값은 컴포넌트 밖에 둔다.** 새 팩 작성값·후보 선택·접수 잠금이 공장 화면을 떠나면 확인 없이 사라졌다. `newPackState.ts`의 외부 저장소로 옮기고 작업·후보별로 나눴다. 같은 이유로 생성 폼(`genForm`), 파이프라인 초안(`PipelineDraft`), 세계 모델, 편집기 맵이 모듈·세션 수명이다.
  작성값을 버리는 조작은 [[danger-actions-ui]]의 확인을 거친다. ([[factory-ui]])
- **접수 잠금은 같은 대상에 대해 하나의 키 집합으로 잡는다.** 파이프라인 폼 시작과 줄 동작이 서로 다른 키만 잡아, 같은 팩에서 시작과 학습 접수가 동시에 나갈 수 있었다(서버는 이 교차를 막지 않는다). `PipelineDraft.operation`이 키 여럿을 원자적으로 잡도록 하고 폼 시작이 `['start', 'pack:<id>']`를 잡는다. ([[pipeline-status-and-tab]])

## 값 처리

- **optional 파라미터의 `null`은 유효한 값이다.** 서버가 정상 처리해 기록한 "안 씀"(`null`)을 `castValue`가 거부해 조건 복제·A/B 재접수가 막혔다. 공통 변환(`genForm.ts`)에서 optional의 `null`·빈 문자열을 `null`로 처리하고, 직접 입력과 조건 복제가 같은 길을 쓴다. 옵션이 아닌 잘못된 값은 여전히 거부한다. ([[media-menu-ui]])
- **프리셋 적용도 같은 규칙을 쓴다.** 프리셋이 저장한 optional의 `null`을 `applyPreset`(`web/src/pages/media/generate/genForm.ts`)이 빈 문자열로 바꾼 뒤 선택지 목록에 있어야 하는 값으로 다뤄, 정상인 "안 씀"(`null`)이 없는 선택지로 알려졌다. 이제 optional 비사용 값은 선택지 검증 전에 처리하고, 실제로 없는 선택지와 필수 choice의 `null`·빈 문자열은 여전히 거부한다. 프리셋과 폼의 차이 비교(`Presets.tsx`)도 양쪽에 `castValue`를 적용한다. ([[form-presets]])
- **409 안내는 실패를 소유한 표면에 전달한다.** 프리셋 이름 바꾸기·지우기의 409가 재조회 결과를 바깥 알림 상태에만 쓰고 원래 오류를 다시 던져, 열린 모달에는 "다른 곳에서 바뀌었습니다 — 목록을 다시 읽었습니다"가 없었다. `Presets.tsx`의 `failure()`가 409에서 목록을 다시 읽고 안내 `Error`를 돌려주어 수정·이름 바꾸기·지우기가 자기 오류 영역에 보이게 했다. 시험(`web/src/pages/media/generate/presets.test.tsx`)은 열린 `dialog` 안에서 안내와 입력값 유지를 본다. ([[form-presets]])

## 알림과 모달

- 공통 알림을 모달 바깥의 고정 div로 그리면, native `Dialog`가 열린 동안 inert 영역에 남아 모달 안 조작의 실패를 전달하지 못한다. `Notice`는 Astryx `ToastViewport`/`useToast`로 그려 모달 안에서도 보이게 한다.
- 알림마다 독립된 viewport를 만들면 공통 알림과 되돌리기가 같은 자리에서 서로 가린다. `NoticeProvider` 하나가 인증 세션 전체를 감싸 모든 알림이 한 목록에 쌓인다. 되돌리기의 조작 수명(10초)은 공유 호스트의 종료 애니메이션과 독립이다. ([[danger-actions-ui]])

## Astryx 부품으로 바꿀 때 (`astryx-everywhere`)

맨 HTML·직접 CSS를 부품으로 바꾸며 깨진 가정이다. 규칙 전체는 [[web-astryx-conventions]]다.

- **지운 CSS가 부모 안에서 하던 배치까지 부품 안으로 옮긴다.** `JobActions`의 안쪽 정렬만 `HStack`으로 바꾸자, 지운 작업 부품용 CSS 파일이 하던 "부모 줄 끝으로 밀기"가 사라졌다. `placement`(`end`/`start`)에 따라 바깥 여백(`marginInlineStart`)과 안쪽 `justify`를 함께 정하게 했고, 모든 소비자(세션 기록·실패 줄은 기본 `end`, '그리는 중' 칸은 `start`)를 다시 찾았다. 사라진 클래스를 선택하던 결과 화면 CSS 규칙도 지웠다. 시험(`web/src/jobs/JobActions.test.tsx`)은 실제 Astryx CSS로 가로 줄에서의 여백·정렬 계산값을 본다. 삭제·이름 변경 때는 남은 소비자를 검색한다. ([[danger-actions-ui]], [[job-rows-and-filters]])
- **`Dialog`는 자식에게 스크롤 경계를 주지 않는다.** 비교 창(`web/src/outputs/Compare.tsx`)이 옛 `.wm-output-comparison`의 높이 상한과 `overflow:auto`를 지우고 `Dialog`의 `maxHeight`만 믿었더니, 그림이 많고 조건이 길 때 아래 항목과 조건 표에 닿을 수 없었다. `Dialog` 안쪽은 `overflow:hidden`이고 기본 `VStack`에는 스크롤이 없다. 같은 자리의 `VStack`에 `isScrollable`·`minHeight={0}`·`maxHeight`를 줘 스크롤 소유자를 되살렸다. 크게 보기(`OutputViewer.tsx`)는 이 교훈의 대상이 아니라 화면 전체 `Dialog`이고 스크롤은 정보 칸만 가진다([[output-tiles-and-trash-ui]]). 비교 창 시험은 그림 6개·조건 60개로 PC·휴대폰 모드의 스크롤 경계와 마지막 행 도달을 본다.
- **숫자를 `&&`의 왼쪽에 직접 쓰지 않는다.** 세션 카드의 VRAM 항목(`web/src/pages/sessions/Sessions.tsx`)이 `probe.vram_total && …`로 그려 총량이 `0`이면 이름 없는 숫자 `0`이 화면에 남았다. 조건을 `!!probe.vram_total`로 불리언화했고 지금도 그렇다. 0·미제공이면 VRAM 칸이 없고 양수이면 GiB 내용이 보인다.
- **공용 부품의 기본값이 화면 전체의 규칙을 깰 수 있다.** `ui/status.tsx`의 `Empty`가 Astryx `EmptyState`의 기본 제목 수준 3에 기대어, 결과 화면에 날짜가 아닌 3수준 제목이 생겼다(결과 화면의 3수준은 날짜 묶음뿐이어야 한다). `Empty`가 `headingLevel`(기본 3)을 받게 하고 결과 화면의 호출부(`Outputs.tsx`·`Trash.tsx`)가 2를 준다. 시험(`web/src/ui/status.test.tsx`, `results.test.tsx`)이 기본 3·전달 2와 결과 화면의 3수준이 날짜뿐임을 본다.
- **위험 버튼의 끝 칸은 상태가 바뀌어도 같은 DOM 자리에 있어야 한다.** 시작 상태(`StartStatus.tsx`)가 안전·위험 동작을 하나의 시작 정렬 `HStack`에 조건부로 넣어, 상태가 바뀌면 같은 자리를 다른 종류 버튼이 차지할 수 있었다. `justify="between"` 바깥 줄 안에 항상 있는 안전 묶음과 위험 끝 칸으로 나누고 둘 다 `minHeight={44}`를 준다. 시험은 PC·휴대폰 × 실패·취소 상태에서 대기→실행→확인 대기→종료 전환 동안 칸이 유지되는지 본다.

## 배치와 부품 가정

- **Astryx 부품의 내부 클래스를 가정하지 않는다.** 아래 탭 버튼의 배치 CSS가 `Button`에 `xds-button` 클래스가 있다고 가정해 적용되지 않았다. 지금은 `Shell.tsx`가 `wm-bottom-tab`·`wm-more-menu-button` 클래스를 명시하고 `shell.css`가 그 클래스를 선택하며, 아이콘·문구 세로 배치는 `wm-bottom-tab-content` 래퍼가 맡는다. 시험은 실제 `Button`과 실제 `shell.css`를 쓴다. ([[web-shell-and-menus]])
- **고정 높이 화면의 긴 목록은 스크롤 경계가 있어야 한다.** (아래 Astryx 전환의 비교 창도 같은 교훈이다.) 확인 대기 작업이 많으면 머리 영역이 본문을 밀어내 목록과 본문에 닿을 수 없었다. 지금은 확인 대기·작업 목록이 위 줄이 아니라 서랍 안에 있어 본문을 밀지 않고, 위 줄 자체는 높이 제한과 스크롤, 키보드 접근(`shell.css`의 `.wm-header`)을 유지한다. ([[top-bar-and-work-drawer]])

## 화면 재구성(`ui-redesign`) 중

화면 짜임을 바꾸며 리뷰가 지적한 것들이다. 지금 코드가 지키는 경계만 적는다.

- **서버가 기록하는 것이 모든 입력 파일의 목록이라고 가정하지 않는다.** 크게 보기 정보 칸이 입력 그림을 `file_params`에서 찾았지만 서버 `gen._admit`의 `file_params`는 LoKr만 기록해 실제 작업의 입력 그림은 썸네일 분기에 들어가지 못했다. 입력 그림은 공개 값의 `input:<sha256>` 형식으로 알아본다(`web/src/outputs/OutputViewer.tsx`의 `ViewerInfo`). `outputs/model.ts`의 다른 `file_params` 사용은 LoKr 대조가 목적이라 그대로다. ([[output-tiles-and-trash-ui]])
- **화면이 안내하는 조건과 실제 제출 조건이 같은 상태를 봐야 한다.** 만들기 화면이 `/state`와 `session.start` 조회의 합산 loading/error를 세션 목록의 유효성으로 보아, 시작 작업 조회 오류가 종료된 세션 선택까지 남기는 일이 있었다. `useSessionStatus`가 목록 전용 `sessionsLoading`·`sessionsError`를 노출하고 선택 정리·안내는 그것만 쓴다. 합산 상태를 쓰는 소비자(위 줄)는 그대로다. ([[media-menu-ui]], [[top-bar-and-work-drawer]])
- **마지막 소비자를 잃은 선언과 임시 공용 부품도 정리한다.** 만들기 제출 줄이 바뀌면서 `genForm.ts`의 `advancedTitle`과 그 시험, `shell.css`의 해당 규칙이 쓰이지 않게 남았고, 보기 전환을 화면 머리로 옮기는 중간 단계용 `PageViewSwitcher`와 유일한 소비자를 잃은 `useRoute`도 남아 있었다. 모두 지웠고 저장소 전체 재검색으로 참조 0건을 확인했다. 실제 소비자가 있는 `PageHeader`·`useRouteParam`·`RouteContext`·경로 함수는 남긴다. ([[web-shell-and-menus]])
- **주소의 팩이 바뀔 때 상세는 그 팩의 것만 보이고, 팩 배정으로 달라지는 식별자를 영구 식별자로 가정하지 않는다.** 팩 없는 실행에 팩이 배정되면 `identity`(`pack ?? rowKey`)가 바뀌어 열린 상세가 사라졌다. 상세가 공개 `run.job`으로 같은 실행을 계속 찾고 정식 팩 주소로 전환하며 로그 표시도 같은 실행의 것을 유지한다. ([[characters-menu-ui]])
- **파생 상태는 그 입력이 바뀔 때 다시 읽는다.** 감사가 끝나 S5가 바뀌는데 `/packs` 구독이 감사·학습 작업 결과를 놓쳤다. `useResource`의 이벤트에 `job`을 넣어 카드·Stepper·진행 줄이 함께 갱신된다. 열린 재학습이 있을 때 과거 실패가 현재 진행 표시를 덮지 않도록 카드·상세·다음 할 일 모두 같은 `locked(row)` 판정을 쓴다. 종료된 실행의 마지막 `step`은 진행형 문장이 아니라 종료 요약(`runSummary`)으로 보인다. ([[characters-menu-ui]])
- **접수 잠금의 수명은 화면 부품이 아니라 접수가 정한다.** 감사 잠금이 `FactoryJobs` 컴포넌트 상태였는데 진행 탭이나 팩 주소가 바뀔 때 unmount되면서 진행 중 잠금과 늦게 도착한 실패가 사라졌다. 팩 id별 외부 `Map`+`useSyncExternalStore`로 옮겨, 비동기 요청이 시작한 팩의 상태를 끝까지 갱신한다. 생성·학습 폼은 이미 같은 구조였다. ([[factory-ui]])
- **오류 안내는 실제로 있는 복구 동작과 일치해야 한다.** 상세 조회를 탭 밖에서 소유하면서 "탭을 다시 열면 재시도한다"는 안내가 거짓이 됐다. 조회 실패 `Failure`에 연결된 `다시 시도` 버튼이 직접 다시 읽고, 작업 기록의 안내는 실제 재조회 경계인 상세 재진입으로 고쳤다. ([[factory-ui]])
- **여러 곳에 보이는 작업 상태 글자는 한 함수에서 나온다.** 작업 줄 상태 글자는 `jobStepLabel` 하나에서만 나오고 세션 시작 단계는 붙이지 않는다 — 공개 작업 자료에 작업과 시작의 연결이 없기 때문이다. 세션 상태는 세션 칩·세션 화면이 독립된 사실로 보인다. ([[job-rows-and-filters]], [[sessions-menu-ui]])
- **좁은 폭에서 정보를 숨기지 않고 배치를 바꾼다.** 여는 중 카드의 네 단계를 한 행 `Stepper`로 두고 최소 폭 0을 주자 휴대폰에서 단계 이름과 상태 배지가 거의 잘렸다. 반응형 `Grid`와 세로 슬롯으로 바꿔 네 단계의 이름·상태·상세가 모두 남는다. ([[sessions-menu-ui]])
