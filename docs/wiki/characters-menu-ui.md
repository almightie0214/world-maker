---
description: 캐릭터 메뉴의 한 보기(list, 주소 인자 = 팩 id) — 카드 목록, 단계 막대와 다음 동작, 상세(머리·단계 카드·다음 할 일·탭), 새 캐릭터 대화상자의 세 출발, 공통 레지스트리 서랍, 팩 없는 생성 작업
---

# 캐릭터 메뉴 (목록과 상세)

캐릭터 메뉴(`characters`)의 보기는 `list` 하나이고 `param: true`다([[web-shell-and-menus]]). `#/characters/list`는 목록, `#/characters/list/<팩 id>`는 상세다. 고른 팩의 정본은 주소이고 팩 선택을 따로 기억하는 상태는 없다. 이전의 파이프라인·공장 두 보기와 둘 사이의 이동 버튼, 공장의 팩 선택 상태는 없다.
진입 파일은 `web/src/pages/characters/Characters.tsx`다. 줄 계산과 문구는 서버 `GET /pipeline`([[pipeline-status-and-tab]])을 그대로 읽고, 상세의 원본·작업 기록·학습 탭은 [[factory-ui]]에 있다. 전체 지도는 [[web-ui-overview]]다. 사용자에게 보이는 글은 '굽기' 대신 '학습'을 쓴다.

## 읽기

`useResource`로 `GET /pipeline`(`job`·`pack` 이벤트), `GET /packs`(`job`·`pack`·`registry` 이벤트 — 단계 S5는 원본뿐 아니라 감사·학습 작업 결과에서도 계산되므로 `job`을 포함한다), 세계 목록(`/pack-registry/_worlds.json`, 404는 빈 목록, `registry` 이벤트), `GET /kiln/profile`을 읽고 `hello`·`resync`에 한 번 보충한다([[web-core-runtime]], [[event-pipeline]]). 서버를 반복 호출하는 타이머는 없다. 줄의 순수 계산(`rowStatus`·`continueParams`·`locked`·`rowName`·`rowCast` 등)은 `web/src/pages/characters/pipeline/model.ts`에 있다.

## 목록

- 머리: `캐릭터` + `N명`, 오른쪽 `공통 레지스트리`와 주 버튼 `새 캐릭터`. 비면 `Empty`("아직 캐릭터가 없습니다").
- 카드 격자(`Grid`, 칸 폭 270 이상, 휴대폰 1칸). 카드 한 장은 `Avatar`(이름 첫 글자), 이름, `토큰 · 버전 · 세계 이름`, 상태 `Badge`(`rowStatus`의 글자와 색), 네 단계 막대, 다음 동작 버튼 하나다. 카드를 누르면(버튼·링크 제외, Enter·Space 포함) 상세 주소로 간다.
- **네 단계 막대**(`CharacterStages.tsx`): `컨셉`(S1)·`정본`(S2)·`데이터`(S5)·`학습`. 앞 셋은 서버가 계산한 `packs[].stages`(`확정`·`재실행 필요`·미시작)를 쓰고, 진행 중은 지금 실행의 공개 단계(`run.step`)나 열린 학습(`open_bake`)에서 온다. 학습은 `통과`·`미통과`·`진행 중`·`없음`이다. 열린 실행·학습이 있으면(`locked`) 과거 실행의 실패가 현재 진행 표시를 덮지 않는다. 카드는 `ProgressBar` 넷, 상세는 `Stepper`(`variant="detail"`, 실패·아직 같은 글자 포함), 진행 탭은 단계별 `Badge` 줄(`variant="progress"`)로 같은 계산을 그린다.
- **다음 동작**(`NextAction`)은 줄의 상태로 하나를 고른다: 열린 실행이면 위험 버튼 `취소`(`DangerConfirm` "실행을 취소할까요?"), 학습 기록이 있으면 판정 없음 → `다시 학습`(`kiln.bake`, 같은 모델·GPU) / 불합격 → `이어서 더 학습`(`kiln.bake`에 `resume`으로 **한 회차**, 자동 한도 없음) / 합격 → `리포트`, 학습 기록이 없으면 생성 미완이거나 멈춘 실행 → `이어 가기`(`continueParams`: 가장 최근 실행과 같은 `through`·`model`·`gpu`, 팩이 없는 줄은 같은 `slots`, 기록이 없으면 `through: "character"`), 생성이 끝났으면 `학습까지 보내기`. 버튼 줄은 `HStack justify="between"`이고 `취소`가 놓이는 끝 칸(`minHeight={44}`)은 실행이 끝나도 같은 자리에 남는다([[danger-actions-ui]]).
- **팩이 아직 없는 실행**(새 캐릭터 생성 중)도 카드다. 그 상세 주소 인자는 `rowKey`인 `job:<실행 id>`이고 `진행` 탭만 있다. 실행이 팩을 배정받아 `identity`가 팩 id로 바뀌면 화면이 같은 `run.job`으로 줄을 찾아 정식 팩 주소로 `location.replace`하고 열린 상세·로그·진행 탭·취소는 그대로 이어진다([[web-ui-review-lessons]]).
- 목록 아래 접힌 `팩 없는 생성 작업 N`(아래).

## 상세

`← 캐릭터`(목록으로) 아래에 다음 순서다. 주소의 팩이 줄 목록에 없으면 `Empty`("캐릭터를 찾을 수 없습니다")다. 상세는 `identity`를 `key`로 받아, 주소의 팩이 바뀌면 다른 팩의 편집기·작업 기록·폼 상태가 보이지 않는다.

1. **머리**: `Avatar`, 이름, `토큰 · 버전 · 세계`, 상태 `Badge`, 오른쪽에 `학습까지 보내기`(열린 실행·학습이 없고 학습 기록이 없는 팩에서 보이며, 모델·GPU 프로필을 읽기 전에는 꺼져 있다).
2. **단계 카드**: 네 단계 `Stepper`(단계마다 `컨셉 확정`·`진행 중`·`재실행 필요`·`실패`·`아직`)와 **다음 할 일** 상자. 상자는 지금 상태 한 문장과 주 동작 하나다 — 멈춘 실행이면 `<생성|학습>에서 멈춤 — <사유>`(가장 최근 실행이 `failed`이고 목표가 아직 이뤄지지 않았을 때), 재실행 필요면 `재실행 필요: <바뀐 원본 목록>`, 아니면 상태 글자다.
3. **탭**(`CharacterWorkspace.tsx`, `TabList`): `진행`·`원본`·`작업 기록`·`학습`.
   - **진행**(`Characters.tsx` 안): 지금 실행의 id와 목표(`캐릭터까지`/`학습까지`), 상태 요약(`runSummary` — 실행 중일 때만 진행형 문장, 끝난 실행은 `실행 완료/실패/취소 · 마지막 단계: …`; 종료된 실행의 마지막 단계를 진행 중으로 읽지 않는다), 단계 줄, 멈춘 이유, `로그`·`이유 보기` 버튼과 학습 기록이 있으면 `리포트`. 결과는 같은 탭 안 영역(`CodeBlock` 로그 또는 `Markdown` 리포트)에 읽는다. 목록 카드의 `리포트`나 이 버튼을 누르면 상세가 열리고 진행 탭으로 간다(`progressRequest`).
   - **원본·작업 기록·학습**: 팩이 있을 때만 보인다. 내용은 [[factory-ui]].
4. 원본·작업 기록·학습 탭이 쓰는 팩 상세 읽기(`GET /packs/:id`)가 실패하면 `Failure`에 `다시 시도` 버튼이 붙고 그 버튼이 다시 읽는다(탭을 다시 열어도 조회는 다시 나가지 않는다).

## 새 캐릭터 대화상자

`Dialog`(폭 600)이고 맨 위 `출발` 선택(`Selector`)에 따라 접수하는 것이 다르다. 작성값(`출발`·세계·팩·어디까지·모델·GPU)과 접수 잠금은 `web/src/pages/characters/pipeline/state.ts`의 `PipelineDraft`가 로그인 세션 수명으로 보존한다(메뉴를 왕복하고 대화상자를 닫아도 남는다). 조회에 없는 선택은 성공한 조회 뒤에만 정리하고 읽는 중·실패는 선택 해제로 보지 않는다.

- **새 캐릭터**: 세계(`세계 미지정 — 자유롭게` 포함; 세계는 [[worlds-ui]]에서 만든다)와 `어디까지`. `시작`이 `pipeline.run`(`world` 또는 빈 `slots`)을 접수한다.
- **있는 캐릭터**: 팩과 `어디까지`. `시작`이 `pipeline.run`(`pack`)을 접수한다.
- `어디까지`는 `캐릭터까지`·`학습까지`다. 학습까지면 모델·GPU를 고르고 `학습은 확인 없이 바로 진행되고 CU가 나갑니다`가 보인다. 두 출발 모두 **확인 창 없이** 접수한다(`spec/factory.md` 7절의 결정). 접수가 성공하면 대화상자를 닫는다.
- **접수 잠금**: `PipelineDraft.operation(keys, work)`가 키 여럿을 한꺼번에 잡는다 — 기존 팩으로 시작할 때 `['start', 'pack:<id>']`를 잡아 같은 팩 카드의 학습 접수 버튼과 서로 막는다. 서버는 이 교차 접수를 막지 않기 때문이다([[web-ui-review-lessons]]).
- **컨셉부터**: `pipeline.run`을 접수하지 않는다(`ConceptStart.tsx`). 공장의 컨셉 세 동작이 여기로 왔다 — 컨셉 후보 생성(`ConceptGenerate`: 장르·세계·후보 수·모드로 `factory.generate`, `target: "concept"`, [[generate-and-command-backend]]), 끝난 **반자동** 컨셉 작업의 후보 보기와 채택(`NewPack.tsx`의 `ConceptCandidates`, 채택하면 `POST /packs`로 팩을 만든다), 수동 컨셉 JSON·토큰으로 팩 만들기(`CreatePack`, `POST /packs`). 팩이 만들어지면 대화상자를 닫고 그 팩의 상세로 가며 생성·학습은 시작하지 않는다. 작성값·후보 선택·접수 잠금은 `newPackState.ts`와 `jobs/Generate.tsx`의 컴포넌트 밖 저장소가 소유한다.

## 공통 레지스트리 서랍

`RegistryDrawer.tsx`가 오른쪽 `Drawer`(PC 900px, 휴대폰 전체 폭)에 `_tags.json`·`_boundary.json` 탭과 `PackEditor`(팩 없는 모드)를 연다. 모든 팩이 공유하며 user·agent 모두 서버에서 쓸 수 있다. 편집 규칙은 팩 원본과 같다([[factory-ui]]).

## 팩 없는 생성 작업

목록 아래 접힌 `팩 없는 생성 작업 N`(`NoPackJobs.tsx`)이 `params.pack`이 없는 공장 작업(컨셉 후보 생성, 세계 생성 등)을 `JobCard`로 보인다 — 상태·오류·로그·`결과·초안 보기`(자동 생성의 탈락 결과 포함)·취소·보관([[job-rows-and-filters]]). 예전 공장은 고른 팩의 작업과 팩 없는 작업을 한 목록에 섞었지만 지금은 작업 기록 하나가 "팩 하나" 또는 "팩 없음" 하나를 보인다: 상세의 `작업 기록` 탭이 앞의 것, 이 접기가 뒤의 것이다. 목록은 화면이 열릴 때 `useHistory`가 읽고(`GET /jobs?limit=1000`에서 `factory.`·`kiln.` 작업) `job` 이벤트로 개별 갱신하며, 접기를 열면 보인다. 서버에 남은 작업이라 화면을 떠났다 돌아와도 남는다. 컨셉부터 출발의 후보 채택은 성공한 반자동 컨셉 작업만 다루고 실행 중·실패·자동 컨셉 작업은 여기서 본다.

## 확인 범위

`web/src/pages/characters/pipeline/pipeline.test.tsx`(카드·단계·다음 동작·새 캐릭터 대화상자·접수 잠금·팩 없는 실행)와 `web/src/pages/characters/factory/packs.test.tsx`·`jobs/factory-jobs.test.tsx`가 있다. 이 위키를 쓰면서 실행하지 않았고 실제 브라우저에서 새 캐릭터를 학습까지 시작해 보는 사람 확인도 하지 못했다.
