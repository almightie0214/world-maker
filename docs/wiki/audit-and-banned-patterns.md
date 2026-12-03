---
description: factory.audit의 1단 감사 구조, 자동 생성과 공유하는 판정 함수, 금기 정규식 문법 제한과 한도 근거
---

# 감사와 금기 정규식

`server/world_maker/kinds/factory.py`가 `factory.audit`(줄 `factory`, 세션 불필요)를 구현한다. 팩 원본과 팩 루트의
`_tags.json`·`_boundary.json`만 보고 결정적으로 판정하고, 캐릭터마다 다른 값은 코드에 두지 않는다. 깨진 팩은 작업을
죽이지 않고 오류로 보고한다. 규칙 전체는 `spec/factory.md` 4절.

## 공유 함수로 나눈 이유

자동 생성(`factory.generate`)이 감사와 **같은 판정**을 써야 한다. 그래서 `audit()` 안에 묶여 있던 것을 셋으로 나누었다.

| 분리된 것 | 함수 | 쓰는 곳 |
|---|---|---|
| 항목 판정 | `item_env(canon, tags, skel, token)`, `check_item(it, n, env) -> (errors, warnings)` | `audit()`, `kinds/generate.py`의 `_passing` |
| 셀 셈 | `cell_counts(items)`, `pair_counts(items, pairs)` | `audit()`, `kinds/generate.py`의 `item_cells` |
| 결과·매니페스트 쓰기 | `emit(ctx, name, payload)`, `write_manifest(ctx)` | `run_audit`, `kinds/generate.py` |

구조 검사 `_check_canon`·`_check_coverage`도 자동 생성의 canon/coverage 판정이 그대로 호출한다.
집합 규칙(id·본문 중복, 형식 총량, 패러프레이즈 하한 등)은 단일 항목 함수가 아니라 전체 감사가 본다.
자동 생성이 쓴 뒤에도 전체 감사 `ok`는 별도 `factory.audit`가 있어야 얻는다([[generate-and-command-backend]]).
저장 뒤 전체 감사에만 걸리는 집합 규칙(본문 중복, 사실 키워드 수 등)의 오류는 `fix`가 감사 작업을 가리키는 생성 작업이 고친다([[generate-fix-and-repair]]);
파이프라인이 이 두 작업을 이어 붙인다([[pipeline-run-job]]).

## 감사가 하는 일 (요약)

- 원본 무결성: 감사가 읽는 원본이 전부 `pack.json`에 기록돼 있고, 기록된 모든 원본의 SHA-256이 파일과 같다. `pack.json`의
  `version`은 감사가 다시 계산해 대조한다.
- `canon.json`의 `token`이 `pack.json`의 `token`과 다르면 오류(`audit-shared`에서 추가됨).
- 셀: 요소 × 형식마다 실제 항목 수 = 배정 수. 경계 셀(`pairs`), 목소리(`voices`), 공통 뼈대(`shared_boundary`)도 대조한다.
- 말투·금기·금지 문자·지칭·중복·패러프레이즈 하한, 평가 문항 30개(재현 15/적용 10/경계 5)와 학습 항목과의 겹침.
- 감사한 모든 파일은 SHA-256과 함께 작업 매니페스트 `inputs`에 남는다. 팩 루트 파일도 포함하므로 S5의 최신성 판정이
  이 입력과 현재 레지스트리를 비교한다([[pack-stages-and-staleness]]).
- 결과 파일은 `audit.json`(셀 표 `cells`, 오류·경고 본문)과 `cells.md`. `result`는 `{pack_version, ok, errors, warnings}`(개수).
- `run_audit`는 구조 검사가 놓친 모양에도 작업을 죽이지 않는 안전망이 있고, 그때까지 읽은 입력·오류와 함께 보고한다.

## 금기 정규식 문법 제한 (`_compile_pattern`)

`speech.banned_patterns`는 agent도 쓸 수 있는 입력이라 정규식 ReDoS가 `factory` 줄 전체를 멈출 수 있다. 설계의 검토 기준에서
유일하게 "일부러 조작한 입력"이어도 막기로 한 예외다([[trust-model-and-review-criteria]]).

- 길이 `MAX_PATTERN = 200`자 이하.
- 실행할 `re`와 같은 파서(`re._parser`, Python 3.10에서는 `sre_parse`)의 패턴 트리로 검사한다. 트리를 보므로 `(?x)` 주석 같은 방법으로
  수량자를 숨길 수 없다.
- 허용 노드: 리터럴, 문자 집합, 점, 위치 앵커, 범주, 일반 그룹, 선택, 전후방 탐색(`ASSERT`·`ASSERT_NOT`).
- 거부: 수량자, 역참조, 인라인 플래그(전역·부분), 원자 그룹, 조건부 그룹. 거부되거나 컴파일에 실패하면 감사 오류다.
- 선택 `|`은 `MAX_CHOICES = 8`개까지. 파서가 문자 집합으로 합쳐 버리는 선택과 지워 버리는 전역 플래그는 `Tokenizer`
  토큰 검사로 따로 센다(이스케이프·문자 집합·주석 안의 `|`는 세지 않는다).
- 한도의 근거: 수량자가 없으면 한 시작 위치에서 시도하는 경로 수는 선택 분기의 곱을 넘지 않는다. `|` 8개의 최악은 `2^8 = 256`경로이고
  경로마다 패턴 길이(≤200자)만큼 비교하므로 문장 길이에 비례하는 시간으로 묶인다. 8은 설계의 첨부 카드 값이다.
- 통과 예: `(?<![가-힣])헐(?![가-힣])`. 거부 예: `(a+)+`, `\1`, `(?i)`, `|` 9개.

내부 파서 모듈을 쓰므로 Python 버전이 바뀌면 제일 먼저 확인할 의존이다(`pyproject.toml`은 `>=3.10`).

## 테스트

`tests/test_factory.py`: 기존 감사 동작, 문법 제한(`test_pattern_grammar`), 토큰 불일치, `check_item`과 감사 오류의 일치.
