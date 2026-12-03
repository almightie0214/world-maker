---
description: 위험한 조작의 공통 부품(DangerConfirm 확인 창·SelectionBar 고정 막대·UndoToast 되돌리기·Notice·useSelection)과 어떤 조작에 확인·되돌리기가 붙는지의 규칙
---

# 위험한 조작의 공통 규칙 (`web/src/ui/danger/`)

계기: 결과 칸을 고르면 마우스가 있던 자리에 삭제 버튼이 생겨 선택을 풀려다 지울 뻔했다. 사람이 고른 해법은 "고르면 화면 아래 같은 자리에 막대가 뜨고 목록은 밀리지 않으며, 삭제는 해제 버튼과 반대쪽 끝에 두고, 칸마다 있던 삭제 버튼은 없앤다 + 확인 창 + 옮긴 뒤 되돌리기"다.
화면 전체의 지도는 [[web-ui-overview]], 결과 화면의 사용은 [[output-tiles-and-trash-ui]]에 있다.

## 부품

- `DangerConfirm`(`DangerConfirm.tsx`): Astryx `Dialog`(`purpose="form"`)와 `DialogHeader`(제목). 본문은 무슨 일이 생기는지와 되돌릴 수 있는지를 적은 설명 `Text`, **취소**(`data-autofocus`, 기본 초점), 빨간 실행 버튼이며 두 버튼은 `HStack justify="between"`의 양 끝이다. 확인 전에는 요청을 보내지 않는다.
  실행 중에는 닫기·중복 실행을 막고, `onConfirm`이 던진 오류는 창 안에 `Failure`(`role="alert"`)로 보이며 창은 열린 채 같은 대상으로 다시 시도할 수 있다. 대상이 바뀌면 호출부가 대상 id를 `key`로 준다.
  Astryx `AlertDialog`는 설명을 글자 하나로만 받고 창 안의 실패 칸이 없어 쓰지 않는다. `DialogHeader`가 다시 실행되어도 처음 초점은 취소에 있도록 마운트 때 취소 버튼에 초점을 다시 준다.
- `SelectionBar`·`SelectionArea`(`SelectionBar.tsx`): 막대는 `createPortal`로 `document.body`에 그려 **목록 DOM을 바꾸지 않는다**. 안쪽은 `HStack justify="between"`이고 왼쪽 끝은 "N개 고름 · 고르기 해제"(휴대폰에서는 세로), 가운데는 선택 동작 묶음 `actions`(결과에서는 `비교`·`받기`, 각 동작의 잠금은 호출자가 건다), 오른쪽 끝은 실행 버튼(위험하면 `destructive`, 복원은 `primary`). 고정 위치·높이·z-index는 `danger.css`의 규칙이다.
  `SelectionArea`는 막대가 있든 없든 막대 높이(`--wm-selection-height`)만큼 아래 여백을 늘 비워 둔다. 휴대폰 폭에서는 막대가 아래 탭 위에 뜬다(`danger.css`가 `--wm-bottom-tabs-height`를 쓴다, [[web-shell-and-menus]]).
- `UndoToast`(`UndoToast.tsx`): 10초 동안 보이는 알림에 **되돌리기**. 한 번만 실행되고 기한이 지난 뒤에는 공유 알림 호스트의 종료 애니메이션에 버튼이 남아도 실행하지 않는다. 실패하면 "되돌리기 실패: …" 오류 알림으로 바뀐다.
- `Notice`·`NoticeProvider`(`Notice.tsx`): Astryx `ToastViewport`/`useToast` 위의 알림. `NoticeProvider`는 로그인 세션 전체를 한 번 감싸 공통 알림·되돌리기·선택 안내가 **하나의 목록**에 쌓이게 한다([[web-ui-review-lessons]]).
- `useSelection(scope)`(`useSelection.tsx`): 고른 키 집합. `scope`(목록+필터를 합친 키)가 바뀌면 비운다. 한 번에 1000개까지(서버 상한과 같다)이며 넘으면 안내를 띄운다. `run`이 실행 동안 잠그고, `prune`이 서버에서 사라진 항목을 정리한다(잠금 중에도).

## 적용 대상

| 조작 | 확인 창 | 되돌리기 | 코드 |
| --- | --- | --- | --- |
| 결과 휴지통으로(고른 것, 크게 보기에서 하나) | 예 | 예 — `POST /outputs/restore` | `web/src/outputs/OutputsProvider.tsx` |
| 휴지통 비우기 | 예(개수, "되돌릴 수 없습니다") | 아니요 | `web/src/pages/results/Trash.tsx` |
| 세션 종료 | 예 | 아니요 | `web/src/pages/sessions/Sessions.tsx` |
| 작업 취소·거절 | 예 | 아니요 | `web/src/jobs/JobActions.tsx`(서랍·최근 작업·결과의 진행/실패 줄·세션 기록), `web/src/core/CoreHeader.tsx`(확인 대기 서랍의 거절), 세션 시작 `StartStatus.tsx`, 공장 `FactoryJobs.tsx` |
| 세계 삭제 | 예 | 아니요 | `web/src/pages/worlds/Worlds.tsx` |
| 프리셋 지우기 | 예 | 아니요 | `web/src/pages/media/generate/Presets.tsx` |
| 작성값 버리고 다시 읽기 | 예 | 아니요 | `web/src/pages/characters/factory/PackEditor.tsx` |
| 파이프라인 실행 취소 | 예 | 아니요 | `web/src/pages/characters/Characters.tsx` |

새 캐릭터 대화상자의 **시작**(`pipeline.run`)은 확인 없이 접수한다는 기존 결정(`spec/factory.md` 7절)을 지킨다. 학습 접수 안내 문구도 그대로다.

## 배치 규칙

위험 버튼은 눌렀을 때 뜨거나 끼어드는 자리에 두지 않는다. 막대의 오른쪽 끝, 카드·대화창의 정해진 동작 줄 끝에만 둔다.
전용 CSS 클래스는 없고, 안전한 버튼 묶음과 위험 버튼을 `HStack justify="between"`의 두 칸으로 나눠 위험 버튼 칸(`HStack minHeight={44}`)이 버튼이 없어도 자리를 지키게 한다. 적용 위치:

- 세션 카드 `SessionActions`(`web/src/pages/sessions/Sessions.tsx`): 끝 칸이 "세션 종료"(마지막 자식). 휴대폰에서는 `Grid columns={2}`이고 종료가 둘째 칸이다.
- 여는 중 카드 `Status`(`web/src/pages/sessions/StartStatus.tsx`): 확인·로그 묶음과 끝 칸의 취소·거절을 따로 둔다. 작업 상태가 바뀌어도 같은 자리를 다른 종류 버튼이 차지하지 않는다([[web-ui-review-lessons]]).
- 결과 크게 보기(**휴지통으로**), 결과 › 휴지통 머리(**휴지통 비우기**), 캐릭터 카드·상세의 다음 동작 줄(**취소**), 세계 편집의 저장 줄(**삭제**), 공장 작업 카드(**취소·거절**)도 같은 모양이다.
- 공통 `JobActions`(`web/src/jobs/JobActions.tsx`)는 `placement`(기본 `end`)에 따라 부모 줄 끝으로 밀리거나(`marginInlineStart: auto`) 왼쪽에 붙는다(`start`, 결과의 '그리는 중' 칸). 부모 줄의 정렬 계약은 이 인자가 맡는다.

## 시험

`web/src/ui/danger/danger.test.tsx`가 막대가 목록 밖에 있고 목록 노드·순서가 그대로라는 것, 해제와 실행이 양 끝에 있다는 것, 확인은 명시적 실행만 한 번 보낸다는 것, 되돌리기가 한 번만 실행되고 10초 뒤 사라진다는 것, 1000개 상한을 다룬다. `web/src/outputs/outputs.test.tsx`가 칸에 삭제 버튼이 없다는 것, 취소는 요청이 없다는 것, 되돌리기가 같은 항목으로 `POST /outputs/restore`를 한 번 보낸다는 것을 다룬다. jsdom이라 실제 화면 위치는 재지 못한다([[web-ui-overview]]).
