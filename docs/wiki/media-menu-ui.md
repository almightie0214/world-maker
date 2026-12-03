---
description: 만들기 메뉴(media) — 작성 칸·최근 작업 두 칸 배치, 머리 줄·프롬프트·자주 바꾸는 값·A/B·붙는 제출 줄과 세션 안내 문구, genForm 상태 보존, 큐에 넣기, 조건 복제, 최근 작업 칸
---

# 만들기 메뉴 (생성 폼)

메뉴 id는 `media`, 이름은 **만들기**, 주소는 `#/media/media`이고 PC가 처음 여는 화면이다([[web-shell-and-menus]]). 옛 "그림·영상" 이름과 버튼 아래 `진행 중 N개 · 실패 M개` 줄은 없다. 그 역할은 위 줄 칩([[top-bar-and-work-drawer]])과 이 화면의 **최근 작업** 칸이 맡는다.
세션 패널은 [[sessions-menu-ui]], 진행·실패 작업은 [[job-rows-and-filters]]와 [[output-tiles-and-trash-ui]]에 있다.

## 구조

- `web/src/pages/media/index.tsx`는 `Generate`만 그린다. `web/src/pages/media/Generate.tsx`가 생성 폼, `web/src/pages/media/generate/RecentWork.tsx`가 최근 작업 칸이다. 보조 코드는 `generate/`(`genForm.ts`, `queueGeneration.ts`, `ImageInput.tsx`, `Presets.tsx`)와 `web/src/pages/media/references/`(`PromptTools.tsx`, `promptJob.ts`)에 있다.
- 폼 상태는 React 상태가 아니라 모듈 단위 저장소 `genForm`(`genForm.ts`, `useGenForm()`)이 소유한다. 메뉴를 왕복하거나 결과 화면에서 조건 복제를 눌러도 작성값이 남는다.
- PC는 두 칸(`minmax(0, 1fr) 340px`), 휴대폰은 한 칸이고 최근 작업이 아래로 간다. 머리는 `PageHeader` "만들기"다.

## 작성 칸 (`Generate.tsx`)

위에서부터 순서는 다음과 같다. 맨 `<form id="gen-form">` 안의 `Card`+`FormLayout`이다.

1. **머리 줄**: 워크플로 선택, 켜진 세션이 둘 이상일 때만 세션 선택(기본 "자동 (GPU에 맞는 세션)"), 프리셋 메뉴 하나, **설명**(워크플로 설명을 `Popover`로 보인다).
2. **입력**: 입력 묶음(`groupParams`의 `input`) — `image` 형식은 `ImageInput`(고르면 바로 미리보기, `그림 고르기/바꾸기`), 프롬프트는 넓은 `TextArea`(비면 안내 글), 그 아래 `PromptTools`(레퍼런스 최대 4장과 사용처 토글, `프롬프트 써 줘`·`레퍼런스 반영`·되돌리기).
3. **자주 바꾸는 값**: 한 줄 격자(`Grid columns={{ minWidth: 140, repeat: 'fit' }}`)에 `slot` 묶음(LoRA와 그 `_strength`)과 `setting` 중 `width`·`height`·`steps`·`seed`를 둔다. 이 이름 목록은 `Generate.tsx`의 상수 `FREQUENT_SETTINGS` 하나다. 나머지 `model`·`setting`은 처음 닫힌 **고급**(`Collapsible`)에 들어가고 닫혀 있는 동안 그리지 않는다(작성값은 `genForm`이 유지).
4. **A/B**: `Switch` "A/B 비교 — 한 가지만 바꿔 여러 장". 켜면 바꿀 것과 값 목록이 보인다.
5. **제출 줄**: 작성 칸 아래에 붙는다(`position: sticky`, 휴대폰에서는 아래 탭 높이 위). 왼쪽은 세션 안내 한 줄, 오른쪽은 `Kbd` `Ctrl ⏎`와 주 버튼 **만들기**(A/B면 `A/B N장 만들기`)다. Ctrl+Enter·Cmd+Enter가 폼을 제출하되, 포털로 뜬 프리셋 대화상자 같은 폼 밖 요소의 키는 받지 않는다.

### 세션 안내 문구

워크플로가 요구하는 GPU와 실제로 고르는 세션은 서버(`required_gpu`, `pick_session`)가 정하고 `/workflows`는 GPU를 주지 않는다. 그래서 화면은 "바로" 또는 특정 GPU를 단정하지 않고 아는 사실만 적는다([[session-selection]]).
- 세션 선택에서 세션을 골랐으면 `<이름>(<GPU>)에서 만듭니다`에, 그 세션이 직접 사용 중(`direct_use_at`)이면 ` · 직접 사용이 끝나면 만듭니다`를 덧붙인다.
- 아니면 켜진 세션 요약(`켜진 세션: A100` 또는 `켜진 세션 없음`, 시작이 열려 있으면 `A100 여는 중`) 뒤에 ` · 작업에 맞는 GPU 세션이 없으면 자동으로 엽니다 (5~15분)`를 붙인다. 읽는 중이면 `세션 상태 확인 중`, 읽기 실패면 `세션 상태 확인 불가`다.
- 값은 `useSessionStatus()`([[web-core-runtime]])가 준다. 고른 세션이 목록에서 사라지면 선택을 비우는데 이때는 목록 전용 상태(`sessionsLoading`·`sessionsError`)만 본다. 시작 작업 조회만 실패·지연된 때 종료된 세션 id가 `POST /jobs`에 실리거나, 반대로 목록 읽기 실패·진행 중에 선택이 날아가는 일이 없도록 한 경계다([[web-ui-review-lessons]]).

## 프리셋 (`generate/Presets.tsx`)

프리셋은 머리 줄의 **메뉴 하나**(`DropdownMenu`, 버튼 글자 `프리셋: <이름> · N곳 바뀜`, 없으면 `없음`)다. 라디오 목록(`(없음)` 포함)으로 고르고, 구분선 아래에 `지금 값을 프리셋으로 저장`, 고른 프리셋이 있으면 `프리셋 고치기`·`이름 바꾸기`·`되돌리기`(저장된 값을 다시 적용)·위험 항목 `지우기`가 있다. 이름 입력은 `Dialog`이고 지우기는 `DangerConfirm`이다. 서버 규칙과 409·optional `null` 처리는 [[form-presets]]에 있다.

## 큐에 넣기와 조건 복제

- 카탈로그는 `GET /workflows`·`/loras`·`/models`를 읽어 `genForm.setCatalog`로 넣는다. 워크플로 선택 → 파라미터를 `groupParams`로 입력·모델·슬롯(LoRA 등)·설정 묶음으로 나눈다. 슬롯 선택은 `wm.slot.<워크플로>.<이름>`에 기억하고 `steps`는 LoRA 이름의 `NNsteps`에서 자동으로 정한다(직접 고치면 멈춘다).
- **큐에 넣기**(`queueGeneration.ts`): 값을 `castValue`로 검사해 오류를 칸에 표시하고, 이미지 칸은 `POST /inputs`로 올려 `ref`를 얻고, `gen.image` 또는 A/B면 `gen.ab`를 접수한다. 접수하면 토스트를 띄우고 `job` 이벤트를 내보내며 **화면은 옮기지 않는다**.
- A/B: 바꿀 축과 값 목록(쉼표 또는 JSON 배열, 2~16개). 선택 파라미터(optional)의 빈 값·`null`은 "안 씀"으로 `null`을 보낸다(복제한 조건을 다시 접수하려면 필요하다, [[web-ui-review-lessons]]).
- **조건 복제**(`fillFormFrom`/`applyCopy`): 작업의 `conditions`로 폼을 채우고 레퍼런스 칸과 `prompt_job` 기억도 복원한 뒤 `#/media/media`로 간다. 카탈로그에 없는 값은 알린다. 결과 칸·크게 보기([[output-tiles-and-trash-ui]])·최근 작업 칸·결과의 실패 줄이 같은 함수를 부른다.
- 프롬프트 도구(`PromptTools.tsx`, `promptJob.ts`): 레퍼런스 목록은 `Grid`, 칸은 `Card`, 사용처 고르기는 `CheckboxList`, 반영 상태는 `role="status"`인 `Badge`("반영됨"/"반영 안 됨")다. 지운 뒤 초점은 목록 안 다음 버튼, 없으면 "레퍼런스 추가"다. 서버 규칙과 상태 기억은 [[prompt-from-references]]에 있다.

## 최근 작업 칸 (`generate/RecentWork.tsx`)

- 범위: 진행 중·실패 그림·영상 작업(`useGenWork`, 최신순) 뒤에 최근 결과(`loadGallery`) 최대 8개를 붙이고 합쳐서 **처음 12줄**만 보인다. 작업이 1000개여도 12줄이다. 머리에 `결과 전체 →`(`#/results/outputs`)가 있다. PC에서는 칸이 화면에 붙고(sticky) 목록이 칸 안에서 스크롤하며, 휴대폰에서는 작성 칸 아래에 그대로 놓인다.
- 작업 줄: 프롬프트 앞부분과 상태 글자(`jobStepLabel`, 진행 중이면 `Spinner`, 실패면 `실패` 배지와 오류)가 보이고 실패 줄에는 `JobActions`(`다시 넣기`·보관)와 `조건 복제`가 있다. 목록에 세션 시작 단계(`세션 여는 중 · <단계>`)를 붙이지 않는다 — 어느 시작을 기다리는지는 서버만 알고 공개 자료에 없다. 세션이 여는 중인지는 위 줄 세션 칩이 따로 보인다.
- 결과 줄: 썸네일(영상은 `Video`)·프롬프트·워크플로 · 시각이 보이고, 누르면 칸에 보이는 결과들을 목록으로 크게 보기를 연다(`openViewer`).

## 확인 범위

`web/src/pages/media/generate/generate.test.tsx`(폼·요청·안내 줄·최근 작업), `presets.test.tsx`, `web/src/pages/media/media.test.tsx`, `web/src/pages/media/references/references.test.tsx`가 있다. 이 위키를 쓰면서 실행하지 않았고, 실제 브라우저·Colab 세션·GPU에서의 동작은 확인하지 못했다.
