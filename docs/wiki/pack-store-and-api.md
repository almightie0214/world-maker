---
description: Packs 저장소가 소유하는 팩 디렉터리·pack.json·원본 쓰기 규칙(모드, X-Base-Sha256 덮어쓰기 방지)과 팩 API
---

# 팩 저장소와 팩 API

`server/world_maker/packs.py`의 `Packs`(`world.packs`)가 팩 디렉터리와 `pack.json`을 소유한다. `POST /packs`,
원본 GET·PUT, 공통 레지스트리 API, 자동 생성의 쓰기가 모두 이 클래스를 거친다. 라우트는 `server/world_maker/app.py`의
"캐릭터 팩" 구간에 있고 `PackError(status)`를 HTTP 상태로 바꿔 준다.

## 팩의 모양

- 팩은 `$WORLD_MAKER_PACKS/<id>/`다. `id`는 토큰에서 `ch_`를 뺀 부분이고 `PACK_ID`(`server/world_maker/kinds/factory.py`,
  영문 소문자·숫자·밑줄 3~6자)를 따른다. 토큰은 디렉터리로 유일하다(중복 생성은 409).
- `pack.json`: `{id, token, name, version, files: {경로: {sha256, bytes, mode, from_job, edited, based_on, by, at}}}`.
  `version`은 `pack_version(files)`(원본 목록 `{경로: sha256}`의 SHA-256 앞 12자리)이며 쓸 때마다 다시 계산한다.
  **단계는 저장하지 않고 조회 때 계산한다**([[pack-stages-and-staleness]]).
- 원본 경로는 `concept.json`, `canon.md`, `canon.json`, `refs/refs.json`, `dataset/{coverage.json, items.jsonl, eval.jsonl, scoring-groups.json}`,
  `identity/<작풍>/selection.json`뿐이다(`SOURCES`, `SELECTION`). 다른 경로는 400.
- 공통 레지스트리는 팩 루트의 `_tags.json`(`{axes: {축: [문자열]}}`)과 `_boundary.json`(`{skeletons: [{id, ...}]}`)이다.
  팩 버전 밖에 있지만 S5의 감사 최신성에는 포함된다.

## 쓰기의 순서와 잠금

`Packs.lock`(RLock) 안에서 파일들(`files.atomic_write`) → `pack.json`(atomic) → `pack` 이벤트 순으로 쓴다
(`_save`). 파일은 임시 파일 후 이름 바꾸기로 게시한다. 읽기·레지스트리 쓰기·런 등록도 같은 잠금에 참여하므로
감사·굽기·파이프라인 판정이 쓰기와 어긋나지 않는다([[pipeline-run-job]]).

## 모드와 출처

| 모드 | 어디서 | 의미 |
|---|---|---|
| `manual` (기본) | PUT/POST | `from_job` 없음 |
| `semi` | PUT/POST | `from_job` 필수. 같은 팩에 대한 성공한 `factory.generate` 작업이어야 하고 같은 이름의 초안 결과(`outputs/<job>/files/<경로>`)가 있어야 한다. `edited` = 본문이 초안과 다른가 |
| `auto` | `write_auto`, `create(mode="auto")` | PUT/POST로는 400. `factory.generate`만 쓴다 |

`POST /packs`의 semi는 target `concept` 생성 작업이어야 하고, `edited`는 후보 `concepts.json`의 어떤 `concept`과도
같지 않은지로 정한다. 후보 목록에 문자열·null·`concept` 없는 객체가 섞여도 객체이면서 `concept` 값이 같은 후보만
비교하고 500으로 끝나지 않는다([[factory-review-lessons]]).

## 덮어쓰기 방지: `X-Sha256`·`X-Base-Sha256`

- `X-Sha256`: 보내는 본문 바이트의 SHA-256, 필수. 본문과 다르면 422이고 쓰지 않는다.
- `X-Base-Sha256`: 편집을 시작한 내용의 SHA-256, 필수. 새 파일이면 빈 값. 지금 기록(레지스트리는 현재 바이트)과 다르면
  409이고 쓰지 않는다. 헤더가 없으면 400.
- 근거: UI 편집기와 Muse가 같은 원본을 고칠 때 나중 쓰기가 앞 쓰기를 지운다. 정상 사용에서 일어나는 데이터 손실이라
  막는다([[trust-model-and-review-criteria]]).
- semi 쓰기에서 대상 경로가 그 작업의 `conditions.inputs`에도 있으면(예: items 초안은 접수 때 items 위에 만든다), 지금 기록이
  그 접수 입력 SHA-256과 같을 때만 쓴다. 아니면 409. 생성이 도는 동안 고친 항목이 초안 채택으로 지워지는 것을 막는다.

## `based_on`

원본마다 "그것을 만든 쪽이 근거로 삼은 윗단계 `{경로: sha256}`"을 기록한다(`_based_on`).
수동 쓰기는 쓰는 순간의 윗단계, 생성 작업에서 온 쓰기는 작업의 `conditions.inputs`와 그 작업이 함께 만든 윗단계 초안을
쓴다. 윗단계 표(`upstream`)와 재실행 필요 계산은 [[pack-stages-and-staleness]].

## 자동 쓰기

- `write_auto(pack, files, job, expect)`: 잠금 안에서 `expect`의 입력·대상 원본이 실제 파일과 `pack.json` 기록 둘 다
  접수 때 SHA-256 그대로인지, `conditions.registry`가 그대로인지 먼저 확인한다. 하나라도 다르면 409로 쓰지 않는다.
  통과하면 파일들 → `pack.json` 한 번 순서로 쓴다. 사용자가 생성 도중 고친 내용을 지우지 않기 위한 대조다. 파일이 없는 호출(`{}`)도 이 대조는 하므로
  탈락만 있는 자동 생성이 입력 변경을 성공으로 숨기지 못한다. 감사 오류 수정(`fix`)의 전체 파일 교체도 이 경로로 쓴다([[generate-fix-and-repair]]).
- 팩 확정 기록(`record_build`, `builds`)은 없다. 팩 확정이 사라졌다([[pipeline-run-overview]]).

## 파생물: 데이터셋 빌드와 굽기 런

`dataset-build/<버전>/`과 `runs/<작업 id>/`도 같은 `Packs.lock` 안에서 `Packs`가 쓴다. 원본 목록·`pack.json`의 `files`·`version`은 바꾸지 않는다.
쓰기 규칙과 팩 상세의 `runs`·`last_run`은 [[pack-builds-and-runs]]. 파이프라인이 읽는 진행 상황은 [[pipeline-status-and-tab]].

## 엔드포인트 요약

`POST /packs`(201), `GET /packs`, `GET /packs/:id`(+`stages`·`stale`·`last_audit`·`runs`·`last_run`),
`GET·PUT /packs/:id/files/<경로>`(`?mode=&from_job=`), `GET·PUT /pack-registry/_tags.json|_boundary.json`.
모두 user·agent가 쓰고 runtime은 403이다. 레지스트리는 user·agent 모두 쓸 수 있다는 사람의 결정이다
("유저는 보통 보기만 하고 agent한테 다 시킬 예정"). 레지스트리 모양 오류는 400, 바이트가 같으면 쓰지도 이벤트를 보내지도 않는다.
정확한 필드는 `spec/api.md`와 `spec/factory.md`가 기준이다.

## 테스트

`tests/test_packs.py`가 생성·헤더 검사·semi 출처·재실행 필요 체인·S5 최신성·레지스트리 역할·`pack` 이벤트를 다룬다.
