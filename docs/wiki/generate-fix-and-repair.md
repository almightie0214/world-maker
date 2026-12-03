---
description: factory.generate의 fix(탈락한 생성물·감사에 걸린 항목 고쳐 받기), 읽을 수 없는 응답의 탈락 처리, rejected.json 모양, empty_cells와 untouched_auto 판정
---

# 생성 수정하기: `fix`, 탈락 기록, 자동 항목 판정

`server/world_maker/kinds/generate.py`. [[pipeline-run-job]]가 "걸리면 이유를 실어 다시 받는다"를 하려고 `factory.generate`에 더한 것이다. 기본 동작(접수 snapshot, 자동 판정, 쓰기)은
[[generate-and-command-backend]]에 있고 여기는 달라진 부분만 다룬다. 프롬프트 템플릿 `prompts/factory/{concept,canon,coverage,items,eval}.md`에는 `fix`가 있으면 걸린 사유를 고쳐서 내라는 지시가 있다.

## 읽을 수 없는 응답은 자동 모드에서 탈락이다

자동 모드에서 응답이 JSON이 아니거나(앞뒤에 글이 붙음), 객체가 아니거나, target의 목록 모양(`concepts`·`eval`·`items`)이 틀리면 작업을 실패시키지 않고
`result = {written: [], rejected: [{id: <target>, reasons: […]}]}`로 **성공**시킨다(`run_generate`의 `except (ValueError, JobError)` 분기). `prompt.md`·`response.txt`·`rejected.json`·매니페스트만 남기고 초안은 없다.
`concept`이 아니면 탈락만 있어도 `write_auto`의 입력 대조는 거친다. 이유: 실패한 작업에는 `rejected`가 없어 이유를 실어 다시 보낼 수 없기 때문이다. 반자동은 지금처럼 작업 실패이고,
생성 명령 자체의 실패(종료 코드 비정상·기한 초과·실행 불가)는 자동 모드에서도 작업 실패다. 파이프라인은 이 실패를 다시 시도하지 않는다.

## `fix` — 탈락한 생성물 다시 받기

`params.fix`(작업 id 문자열)는 `mode: auto`에서만 받는다(`_fix_source`).

- 접수 조건: 가리키는 작업이 성공한 자동 `factory.generate`이고 target과 pack이 같으며(`concept`은 둘 다 pack 없음) `result.rejected`가 비어 있지 않아야 한다. 아니면 400.
- `conditions.fix = {job, kind: "rejected", sha256}`. `sha256`은 그 작업의 `rejected.json` 해시이고, 실행 때 `_fix_prompt`가 다시 대조해 다르면 백엔드를 부르지 않고 실패한다.
- 프롬프트 JSON의 `fix`: `rejected`(그 작업의 `rejected.json`)와, 초안이 있으면 `drafts`(`concept`은 `concepts.json`, 그 밖은 원본 이름들. `items`는 넣지 않음), 초안이 없으면(읽을 수 없는 응답이었으면)
  `response`(그 작업의 `response.txt`).
- `rejected.json`의 `items` 탈락 항목은 `{id, reasons, item}`으로 모델이 낸 본문을 함께 남긴다. 작업의 `result.rejected`는 `{id, reasons}`만 가진다.
- 판정과 쓰기는 기존 자동 규칙 그대로다. `items`는 남은 빈 셀만 계획하고 통과분을 기존 파일 뒤에 붙인다.

## `fix` — 감사에 걸린 저장 항목 바꾸기

`fix`가 성공한 `factory.audit` 작업을 가리키는 경우다. 자동 쓰기는 붙이기만 하므로 저장된 뒤 전체 감사에 걸린 항목은 이 길로만 고친다.

- 접수 조건: target `items`, `cells` 없음, 감사가 같은 팩의 성공한 작업이고 `result.ok`가 거짓이며 `result.pack_version`이 지금 팩 버전이고, 지금 항목 가운데 `untouched_auto`가 참인 것이 하나 이상 있어야 한다.
  `conditions.fix = {job, kind: "audit", sha256(audit.json)}`, `conditions.cells = []`. 프롬프트에는 `fix.audit_errors`가 실린다.
- 응답 `items`는 **교체 항목**이다(`_passing_replacements`). 통과 조건: 기존 id이고 그 항목이 `untouched_auto`일 것, `format`·목소리·`source_fields` 집합·`skeleton` 유지(그래서 형식 총량·셀·경계 셀·목소리·
  공통 뼈대 수가 변하지 않음), `check_item` 통과, 응답 안 id 비중복, 교체를 적용한 전체에서 정규화한 `prompt`·`response`가 다른 항목과 겹치지 않을 것. 충돌하면 해당 교체를 빼고 다시 검사한다.
- 통과한 교체만 적용한 **전체 파일**을 `replace_items`로 쓴다(항목 순서와 교체하지 않는 줄의 원문은 그대로). 통과가 없으면 원본을 쓰지 않는다. 교체 항목의 `origin`은 `{mode: "auto", from_job: <이 작업>, edited: false}`이고,
  이 작업의 초안 결과 `dataset/items.jsonl`은 응답의 교체를 모두 적용한 전체 파일이라 교체된 항목은 다음 판정에서도 `untouched_auto`가 참이다.
- 쓰기는 `Packs.write_auto`의 대조를 그대로 거친다([[pack-store-and-api]]).
- 현재 `items.jsonl`을 해석하는 곳(`_item_lines`)은 UTF-8·JSON·객체·문자열 id를 검증하고, 어긋나면 `JobError`(접수 400)로 끝난다. 접수·교체 판정·교체 적용이 같은 함수를 쓴다([[factory-review-lessons]]).

### 왜 `untouched_auto`는 내용 대조인가

항목의 `origin`은 생성할 때만 붙고, 파일 편집은 항목 줄을 해석하지 않아 `origin`을 고치지 않는다(`spec/factory.md`). 그래서 사람이 자동 항목의 본문을 고쳐 다시 써도 `origin.mode`는 `auto`로 남는다.
`untouched_auto(world, pack, item, *, drafts=None)`은 아래가 모두 맞을 때만 참이다.

1. 항목에 문자열 `id`가 있고 `origin.mode`가 `auto`이며 `origin.from_job`이 문자열.
2. 그 작업이 같은 팩의 성공한 자동 `factory.generate`(target `items`).
3. 그 작업의 초안 결과 `dataset/items.jsonl`에 지금 항목과 JSON 값으로 같은 항목이 있다. 초안 파일이 없거나 읽을 수 없으면 거짓(근거가 없으면 보호한다).

`drafts` 사전은 한 호출 안에서만 공유해 같은 작업의 초안을 한 번만 읽는다. 전역 캐시는 두지 않는다(초안이 바뀌거나 사라진 뒤의 새 호출은 다시 읽는다).
설계는 파일 편집 API가 `origin`을 고쳐 쓰게 하는 방법을 쓰지 않기로 했다(`origin` 표시 대신 내용 대조).

## `empty_cells(world, pack)`

`items` 접수의 빈 셀 계획(`item_cells`)을 별도 함수로 꺼낸 것이다. 접수의 `conditions.cells`와 같은 계산이고, [[pipeline-run-job]]이 "질문·답이 다 찼는가"를 같은 계산으로 묻는다.
정본·학습 계획표를 읽을 수 없거나 형식 오류면 `JobError`다.

## 테스트

`tests/test_generate.py`: `test_fix_prompt_carries_rejected_and_drafts`, `test_fix_items_carries_rejected_items`, `test_fix_concept_retries_with_reasons`, `test_auto_unreadable_response_is_rejected`,
`test_fix_carries_response_when_no_drafts`, `test_fix_admission`, `test_fix_source_changed_after_admission`, `test_empty_cells_matches_admission_plan`, `test_untouched_auto_follows_content`,
`test_audit_fix_*`(교체·형태 변경과 사람 항목 거부·접수 거부·초안 한 번만 읽기·교체 뒤 감사 ok). 이 위키 작성 때 실행하지 않았다.
