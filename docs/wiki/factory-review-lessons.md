---
description: 리뷰에서 확인한 지적(서버 종료 오분류, 후보·저장 항목 모양 가정, 굽기 임시자료 정리, 진행 줄의 보관 필터, 문서 범위)와 현재 코드가 지키는 경계
---

# 캐릭터 공장 리뷰 교훈

`generate` Task(1·2), `colab-driver` Task(3), `character-pipeline` Goal의 `fix-audited-items`(4·5)·`pipeline-status`(6)·`docs`(7) Task 첫 시도의 검토 지적과 수정 쌍에서 정리했다. 실패 메시지가 아니라 현재 코드가 지키는 이유와 주의할 의존이다.

## 1. 서버 종료를 사용자 취소로 분류하지 않는다

- 깨진 가정: 허브가 닫히는 것(서버 종료)과 사용자 취소가 같은 "취소" 신호이고, 완료보다 먼저 판정해도 된다.
- 결과였던 결함: 사용자가 취소하지 않은 생성 작업이 `cancelled`로 기록되고, 이미 정상 종료한 명령의 결과도 버려졌다.
- 고친 경계: `server/world_maker/genbackend.py`의 `CommandBackend.run`. 판정 순서는 **사용자 취소 → 완료 → 서버 종료 `JobError` → 기한 초과**이고,
  공통 `finally`의 트리 정리·스레드 join은 유지한다. 서버 종료는 취소 요청이 없는 `failed`로 남는다.
- 완료 직후 허브 종료가 겹쳐도 exit 0이면 성공 결과를, 0이 아닌 종료 코드면 실제 종료 코드 오류를 보존한다.
- 주의할 의존: `JobContext.wait_cancel`은 허브가 닫혀도 `False`로 돌아오고(`server/world_maker/worker.py`), `Worker._end`는 취소 요청이 기록된
  작업을 어떤 예외든 `cancelled`로 처리한다([[job-model-and-lanes]]). 새 kind도 "허브 닫힘 ≠ 취소"를 지켜야 한다.
- 회귀 테스트: `tests/test_generate.py`의 `test_command_shutdown_records_failure`, `test_command_completed_before_shutdown`.

## 2. `concepts.json` 후보 항목의 모양을 믿지 않는다

- 깨진 가정: 반자동 채택(`POST /packs`, `mode=semi`)이 모든 후보를 `concept` 키가 있는 객체라고 믿었다.
- 결과였던 결함: 생성 응답 후보에 문자열·null·빈 객체·`concept` 없는 객체가 섞이면 500으로 끝날 수 있었다.
- 고친 경계: 소비하는 쪽인 `Packs.create`(`server/world_maker/packs.py`)가 `isinstance(c, dict) and c.get("concept") == concept`로 객체 여부와
  `concept` 값을 함께 확인해 잘못된 후보를 비교에서 제외한다. 자동 경로(`kinds/generate.py`)는 이미 후보별로 검증해 `rejected`에 넣는다.
- 결과: 일치 후보가 있으면 `edited=false`, 없으면 `true`로 201 완료.
- 회귀 테스트: `tests/test_generate.py`의 `test_semi_concept_mixed_candidates`.

## 3. 굽기의 Colab 구동: 임시 자료 정리가 해제를 막지 않게 한다

`colab-driver` Task 첫 시도의 검토 지적에서 정리했다.

- 깨진 가정: `remote.start`가 돌려준 exec 핸들을 죽이거나 종료를 관측할 때 임시 폴더(런처, job 사본) 삭제가 항상 성공한다.
- 결과였던 결함: Windows에서 CLI가 아직 런처를 열고 있으면 삭제가 `OSError`로 실패하고, 그 예외가 `kill` 호출자에게 올라가 뒤이은 `colab stop`(런타임 해제)을 막을 수 있었다.
  또 `wait()`·`returncode`는 `__getattr__`로 그대로 위임되어 정리 수명 관리 밖에 있었다.
- 고친 경계: `server/world_maker/kiln/remote.py`의 `_cleanup_temp`가 `OSError`를 삼키고, `_Exec`가 `poll`·`wait`·`returncode`·`kill` 네 관측 모두에서 같은 정리를 한다.
  실패하면 다음 관측에서 다시 시도한다. 실행 중인 런처는 지우지 않는다.
- 규칙: 임시 자료 정리는 호출자의 해제 경로로 실패를 번지게 하지 않는다. 굽기는 "런타임을 만들기 시작한 뒤 어떤 이유로 끝나든 해제를 시도한다"가 핵심 약속이므로([[kiln-bake-job]]),
  그 앞단의 부수 정리는 이 약속을 깨지 않아야 한다.
- 회귀 테스트: `tests/test_kiln_remote.py`의 `test_cleanup_failure_does_not_block_release_and_is_retried`(`PermissionError`·`NotADirectoryError` 주입), `test_wait_timeout_keeps_live_launcher`.
  이 위키 작성 때 실행하지 않았다.

## 4. 저장된 `items.jsonl`도 모양을 믿지 않는다 (감사 수정 경로)

- 깨진 가정: 감사 오류를 고치는 `fix` 경로가 이미 저장된 항목 파일을 정상 형식으로 읽는다고 믿었다. 일반 생성의 입력 검증을 건너뛰었다.
- 결과였던 결함: 줄 형식 오류가 있는 팩이면 접수 거부(400)가 아니라 500이나 `KeyError`/`TypeError`로 끝났다.
- 고친 경계: `server/world_maker/kinds/generate.py`의 `_item_lines`가 UTF-8·JSON·객체·문자열 id를 한 곳에서 검증하고 `JobError`(경로·행 사유 포함)를 낸다.
  접수(`_fix_source`), 교체 판정(`_passing_replacements`), 교체 적용(`replace_items`) 세 소비 지점이 모두 이 함수를 거친다. 접수 거부는 항상 `JobError`(400)다.
- 주의할 의존: 파이프라인은 자식 접수가 `JobError`면 그 사유로 멈춘다([[pipeline-run-job]]). 접수 거부를 다른 예외로 내면 멈춤 사유가 흐려진다.
- 회귀 테스트: `tests/test_generate.py`의 `test_audit_fix_admission`(잘못된 JSON·UTF-8·배열/null/숫자 줄·id 없음·문자열 아닌 id).

## 5. 대조 근거는 한 호출 안에서만 공유한다 (`untouched_auto`)

- 깨진 가정: 항목마다 원천 생성 작업의 초안 파일을 다시 읽어도 된다.
- 결과였던 비효율: 같은 초안 전체를 항목 수만큼 읽고 파싱했다.
- 고친 경계: `untouched_auto(…, drafts=None)`의 `drafts` 사전이 `(pack, from_job)` 키로 내용 집합을 들고, 접수의 전체 후보 대조와 실행의 교체 판정이 각자 한 사전을 나눠 쓴다.
  전역 캐시는 두지 않는다. 초안이 나중에 바뀌거나 사라진 뒤의 새 호출은 다시 읽어 거짓이 되어야 하기 때문이다 (보호하는 쪽으로 실패하는 판정).
- 회귀 테스트: `test_audit_fix_reads_each_draft_once`.

## 6. 표시 자격과 후속 접수 사실을 섞지 않는다 (`pipeline.status`)

- 깨진 가정: 보관된 작업은 작업 이력에서 미리 빼도 된다.
- 결과였던 결함: 같은 `slots`로 이어 간 뒤 그 이어 간 실행을 보관하면 이미 이어진 앞 실행의 멈춘 줄이 다시 나타났다.
- 고친 경계: `server/world_maker/kinds/pipeline.py`의 `status`가 전체 이력을 유지하고 보관 제외를 줄 생성과 최근 실행 선택에만 적용한다. 열린 굽기(`open_bake`)도 보관을 표시에서 제외한다([[pipeline-status-and-tab]]).
- 또 한 가지: 팩 id 열거를 `Packs.all()`(팩마다 `_view` 계산)로 한 뒤 `get()`을 다시 부르면 조회 한 번에 팩당 계산이 두 번이어서(게다가 `jobs.lock`을 잡고 있다) `Packs.ids()`를 추가했다. 팩 폴더 열거는 `Packs` 안에 둔다.
- 회귀 테스트: `tests/test_pipeline.py`의 `test_status_hides_superseded_and_archived_runs`, `test_status_reads_each_pack_once`.

## 7. 문서 갱신은 Goal 범위 안에서만 고친다

- 깨진 가정: "측정하지 않은 수치를 적지 않는다"는 이번 Goal의 규칙이 이미 측정된 기존 이미지 세션 준비 수치(약 19GB·15분·1.5 CU, 보통 5~15분)에도 적용된다는 판단.
- 결과였던 결함: 파이프라인과 무관한 문장이 근거 없이 지워졌다(`docs/colab.md`, `docs/ops.md`, `docs/agent.md`).
- 고친 경계: 기존 문장을 원문으로 복원했다. 이번 Goal의 미측정 굽기·파이프라인 관찰 항목만 숫자 없이 "확인되지 않았다"로 남긴다. 위키도 같은 원칙을 따른다: 기존 측정값을 지우지 않고 새로 보지 못한 것만 "확인하지 못했다"로 쓴다.

## 읽는 법

앞의 둘은 "생성 쪽이 만든 값은 소비하는 쪽 경계에서 다시 해석한다"는 같은 패턴이다. 셋째는 부수 정리와 핵심 해제 경로를 분리하는 경계다. 4번은 2번의 일반화로, 저장된 값도 소비 지점에서 다시 해석한다. 5·6은 한 호출·한 조회 안의 중복 계산을 줄이되
사실(주변 파일이 바뀔 수 있음, 후속 실행이 있었음)을 잃지 않는 경계다. 7번은 작업 범위 판단이다. 결함의 원인을 만든 곳(분류, 비교)을 고쳤고 가드를 여기저기 늘리지 않았다
([[trust-model-and-review-criteria]]).
