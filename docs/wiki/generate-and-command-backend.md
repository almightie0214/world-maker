---
description: factory.generate의 접수 snapshot, 반자동·자동 쓰기, 자동 판정과 로컬 명령 생성 백엔드(CommandBackend)의 기한·취소·종료 처리
---

# 원본 생성과 로컬 명령 백엔드

`factory.generate`(`server/world_maker/kinds/generate.py`)는 팩 원본을 만드는 작업이다. 줄 `factory-gen`, 세션 불필요, 게이트 없음.
생성 모델은 정하지 않았고, 사용자가 환경 변수로 정한 **로컬 명령**을 `server/world_maker/genbackend.py`의 `CommandBackend`가 실행한다.

## params와 target

`{target, mode?, pack?, cells?, slots?, count?, fix?}` (`kinds/__init__.py`에 등록). `fix`(앞 작업 id)로 걸린 것을 고쳐 받는 길은 [[generate-fix-and-repair]]. `count`가 정수라서 `check_params`와
`GET /kinds`(`app.py`의 `names`)가 `int`를 받는다(불리언은 정수로 받지 않는다). `mode` 기본값은 `semi`.

| target | 입력 원본 (`INPUTS`) | 결과 초안 (`TARGETS`) |
|---|---|---|
| `concept` | 없음 (`slots` 장르·세계만) | `concepts.json` = `[{concept, token}]` |
| `canon` | `concept.json` | `canon.md`, `canon.json` |
| `coverage` | `canon.md`, `canon.json` | `dataset/coverage.json` |
| `items` | canon 두 파일, `coverage.json`, 기존 `items.jsonl`(없어도 됨) + `_tags.json`(필수)·`_boundary.json`(선택) | `dataset/items.jsonl` (접수 때 items + 새 항목 **전체 파일**) |
| `eval` | canon 두 파일 | `dataset/eval.jsonl`, `dataset/scoring-groups.json` |

학습 항목과 평가 문항은 서로의 입력이 아니다(평가 오염 방지). 프롬프트 템플릿은 `prompts/factory/concept.md`, `prompts/factory/canon.md`,
`prompts/factory/coverage.md`, `prompts/factory/items.md`, `prompts/factory/eval.md`이고 위치는 `Config.prompts_dir`.

## 접수: 조건을 고정한다 (`validate_generate`)

`conditions`에 `{target, mode, backend{argv, model}, template_sha256, inputs{경로: sha256}, registry{이름: sha256|null}, expect, count, cells?, slots?}`를
고정하고, `plan`에 템플릿 본문 스냅샷을 담는다. `WORLD_MAKER_GEN_CMD`가 없으면 접수 400.
items는 `item_cells`로 **빈 셀 = 배정 − 실제 셀 수**를 계획하며, 두 요소 경계 셀의 남은 몫을 단일 요소 셀에서 먼저 예약한다.
`cells`를 주면 그중 선택한 셀만 계획하고, 배정이 없거나 이미 찬 셀이면 400.

`expect`는 입력과 대상 원본의 SHA-256(없으면 null)이다. 실행 때 입력·레지스트리·대상이 달라졌으면(`_snapshot`) 실패한다.

## 실행 (`run_generate`)

1. `ctx.runtime`에 `backend_started`가 이미 있으면 **백엔드를 다시 부르지 않고 실패**한다(재개된 작업의 이중 호출 방지; 새 작업을 접수한다).
2. 입력 스냅샷 확인 → `prompt.md` 기록 → 백엔드 호출 직전에 `ctx.checkpoint(backend_started=True)`.
3. 응답은 JSON 객체 하나여야 하며 ```` ```json ```` 코드 블록 전체 감싸기만 받는다. `response.txt`를 남긴다. 읽을 수 없는 응답은 반자동이면 작업 실패,
   **자동이면 target을 id로 한 탈락으로 성공** 처리한다([[generate-fix-and-repair]]).
4. 초안을 원본과 같은 이름으로 `emit`하고 `questions.json`(응답의 `questions`, 없으면 `[]`)을 남긴다.
5. 반자동이면 `result{drafts}`, 자동이면 판정 뒤 쓴다. 마지막에 `write_manifest`.

### 반자동

원본과 `pack.json`을 건드리지 않는다. 채택은 `PUT …?mode=semi&from_job=` 또는 `POST /packs`(concept)이며
[[pack-store-and-api]]가 출처·`edited`·`based_on`을 기록한다.

### 자동

통과분만 쓴다. `result{written, rejected: [{id, reasons}]}`, 탈락이 있으면 `rejected.json`(`items`의 탈락 항목은 `{id, reasons, item}`으로 모델이 낸 본문을 함께 남긴다). **모두 탈락해도 작업은 성공**이고 `written`은 빈 목록이다.
파이프라인은 이 `rejected`가 비어 있지 않으면 다음 접수에 `fix`로 앞 작업을 준다([[pipeline-run-job]]).

- `canon`: `_check_canon` 구조, `canon.json` 토큰 = 팩 토큰, 비어 있지 않은 `canon.md`.
- `coverage`: 감사와 같은 `_check_coverage` 구조 검사.
- `items`: 항목마다 `check_item` + id/본문 중복 + 계획한 셀 몫. 한 항목은 감사의 `cell_counts`처럼 **모든 출처 셀을 소비**하므로
  경계 셀 몫을 요소 셀 항목이 먹지 않는다. 통과분만 기존 items 뒤에 붙인다.
- `eval`: 필드·id 중복·유형별 개수(15/10/5)와 체크리스트 동의 표현 그룹을 함께 보고, eval과 scoring-groups를 **짝으로만** 쓴다.
- `concept`: 후보를 순서대로 `Packs.create(…, mode="auto", from_job)`에 넣는다. 형식·토큰 규약·토큰 중복으로 거절되면 사유와 함께
  `rejected`에 넣고 다음 후보로 넘어가 첫 성공 후보로 팩 **하나**만 만든다.
- 그 밖: `Packs.write_auto`가 잠금 안에서 입력·대상·레지스트리 해시를 다시 대조한 뒤 쓴다. 바뀌었으면 실패하며 사용자가 고친 내용이 남는다.
  탈락만 있어도 이 대조는 한다(입력 변경을 성공으로 숨기지 않는다).

자동 쓰기는 전체 팩 감사 `ok`를 대신하지 않는다. S5 확정에는 별도 `factory.audit`가 필요하다([[pack-stages-and-staleness]]). 빈 셀 계산은 `empty_cells(world, pack)` 한 함수이고
접수와 파이프라인이 함께 쓴다.

## CommandBackend

환경 변수(`server/world_maker/config.py`가 읽는다):

| 변수 | 의미 |
|---|---|
| `WORLD_MAKER_GEN_CMD` | 문자열 argv의 JSON 배열(예 `["claude","-p"]`). OS마다 따옴표 규칙이 달라 배열로 받는다. 없으면 generate 접수 400 |
| `WORLD_MAKER_GEN_MODEL` | 선택. `conditions.backend.model`에 기록만 하고 인자는 자동으로 붙이지 않는다 |
| `WORLD_MAKER_GEN_TIMEOUT` | 유한한 양수 초, 기본 1800 |

동작(`CommandBackend.run`):

- `argv[0]`은 `shutil.which`로 PATH에서 찾는다. Windows의 `.cmd`·`.bat` 진입점은 셸을 거쳐 실행한다.
- 프롬프트는 `prompt.md`를 표준 입력으로 준다. 표준 출력은 `response.txt`, 표준 오류는 `stderr.txt` **파일**로 받는다. 파이프가 없으므로
  명령이 남긴 자식이 출력 핸들을 쥐어도 작업 줄이 기다리지 않는다.
- 프로세스 종료는 별도 스레드가 `proc.wait()`로 기다렸다가 `done`을 켜고 허브를 `wake()`한다. 메인은 `ctx.wait_cancel(timeout, until=done)`으로
  종료·기한·취소 중 먼저 오는 것에 깨어난다. 주기적으로 확인하지 않는다([[event-pipeline]]).
- **원인 분류 순서**: 사용자 취소 → 정상 완료 → 서버 종료(`JobError`, 취소 아님) → 기한 초과. 서버 종료를 사용자 취소로 합치거나 이미 끝난
  명령의 결과를 버리면 원인이 잘못 기록된다([[factory-review-lessons]]).
- **트리 정리**: 살아 있는 명령은 Windows에서 `taskkill /T /F /PID`, POSIX에서 `start_new_session`과 `killpg(SIGKILL)`로 끝낸다.
  POSIX는 정상 종료 뒤에도 같은 프로세스 그룹에 남은 자손을 `killpg`로 회수한다. Windows는 부모가 끝나면 `/T`로 자손을 찾을 수 없어 쫓지 않는다.
  정상 사용 결함 네 가지(데이터 손실, 단계 판정 오류, 게이트 우회, 줄 멈춤) 어디에도 해당하지 않고 출력이 파일이라 줄이 멈추지 않기 때문에 범위 밖이다.
- `run(ctx, prompt, attach=None)`: `attach={이름: 원본 경로}`가 있으면 작업 파일 폴더(`outputs/<id>/files`)에 그 이름으로 복사하고, 그 폴더를
  명령의 작업 폴더(`cwd`)로 실행하며, 끝나면(성공·실패·취소 모두) 복사본을 지운다. 이때 상대 경로 명령이 깨지지 않도록 실행 파일 경로를 절대 경로로 바꾼다.
  `attach`가 없으면 기존 동작 그대로이며 `factory.generate`는 쓰지 않는다. 쓰는 곳은 레퍼런스를 명령 모델에 넘기는 `prompt.write`다([[prompt-from-references]]).
- 종료 코드가 0이 아니면 실패하고 `stderr.txt` 끝 4096바이트를 작업 로그에 남긴다.

생성 줄 `factory-gen`은 감사·확정의 `factory` 줄과 독립이므로 명령이 멈춰도 감사·확정은 계속 돈다([[job-model-and-lanes]]).

## 테스트

`tests/test_generate.py`는 `sh` 없이 `sys.executable` Python 스크립트와 가짜 백엔드만 쓴다(Windows·POSIX 공통). 반자동 원본 보존, 자동 통과분 쓰기,
concept 후보 토큰 중복, 입력·대상 변경 실패, 재개 시 재호출 금지, 셀 몫, 자식이 출력을 쥔 경우, 기한·취소 트리 종료, 서버 종료 기록, 줄 독립을 다룬다.
