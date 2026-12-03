---
description: 팩의 S1~S5 단계 상태와 재실행 필요를 원본의 based_on과 마지막 감사에서 계산하는 규칙(팩 확정 S6는 없다)
---

# 단계 상태와 재실행 필요

단계는 `pack.json`에 저장하지 않는다. `Packs._view`(`server/world_maker/packs.py`)가 조회 때마다
`files[*].based_on`, 현재 원본 해시, 마지막 감사로 계산한다. 저장하지 않는 이유는 윗단계가 바뀔 때
아랫단계 값을 따로 갱신하다 어긋나는 원인을 없애려는 것이다. 저장소 쓰기는 [[pack-store-and-api]].

## 윗단계 표 (`upstream`)

| 원본 | 윗단계 |
|---|---|
| `concept.json` | 없음 |
| `canon.md`, `canon.json` | `concept.json` |
| `refs/refs.json`, `dataset/coverage.json`, `dataset/eval.jsonl` | `canon.md` + `canon.json` |
| `dataset/items.jsonl` | `canon.md` + `canon.json` + `dataset/coverage.json` |
| `dataset/scoring-groups.json` | `dataset/eval.jsonl` |
| `identity/<작풍>/selection.json` | `refs/refs.json` |

## 재실행 필요

원본이 재실행 필요인 경우는 셋 중 하나다.

1. `based_on`이 지금 기록된 윗단계 `{경로: sha256}`와 다르다.
2. 쓴 뒤에 윗단계가 새로 생겼다(집합이 달라진다).
3. 윗단계 원본이 재실행 필요다(재귀).

같은 바이트는 같은 해시이므로 출처·시각만 바뀐 쓰기는 아래 단계를 무효로 만들지 않는다. 정본을 다시 쓰면 coverage·items·eval·
scoring-groups만 재실행 필요가 되고 concept은 아니다(`tests/test_packs.py`의 stale 체인 테스트). 낡은 입력으로 만든 초안을
채택하면 `based_on`이 그 낡은 입력을 가리키므로 채택해도 재실행 필요로 드러난다.

## 단계

| 단계 | 대상 원본 |
|---|---|
| S1 | `concept.json` |
| S2 | `canon.md` + `canon.json` |
| S3 | `refs/refs.json` |
| S4 | 기록된 `identity/*/selection.json`들 |
| S5 | `dataset/` 네 파일 |

S1~S5: 대상 원본이 하나도 없으면 `미시작`, 있는 것 중 하나라도 재실행 필요면 `재실행 필요`, 다 있으면 `확정`, 일부만 있으면 `진행 중`.

**S5의 추가 조건**: 네 원본이 다 있고 낡지 않아도, 마지막으로 성공한 `factory.audit`가 지금 팩 버전에서 `ok`여야 확정이다.
감사 매니페스트 `inputs`의 `_tags.json (팩 루트)`·`_boundary.json (팩 루트)` SHA-256이 지금 레지스트리 파일(없으면 `null`)과 같아야 한다.
아니면 `진행 중`이다. 감사 작업의 성공과 감사 결과 `ok`는 다르다(감사 오류가 있어도 작업은 성공할 수 있다).
레지스트리만 바뀌어도 S5의 최신성은 달라지지만 팩 버전은 바뀌지 않는다.

**S6(팩 확정)은 없다.** 사람 결정으로 kind `factory.build_pack`, `Packs.record_build`, pack.json의 `builds`, 응답의 `last_build`와 `S6`이 모두 사라졌다.
`stages`의 키는 `S1`~`S5`뿐이다(`tests/test_packs.py`의 `test_pack_has_no_confirmation_record`). "캐릭터까지" 도달 판정은 S5 `확정`이고 `stale`이 빈 상태이며, 굽기 접수 조건도 S5 `확정`이다
([[pipeline-run-overview]], [[kiln-bake-job]]).

## 응답으로 나가는 모습

- `GET /packs`: `[{id, name, token, version, stages, stale}]`.
- `GET /packs/:id`: `pack.json` 내용 + `stages`·`stale`(재실행 필요 경로 목록)·`last_audit{job, pack_version, ok, errors, warnings}`
  (뒤 둘은 개수)·`runs`·`last_run`([[pack-builds-and-runs]]). 마지막 감사는 `_last_audit`가 성공한 `factory.audit` 작업 중 접수 시각 순서로 마지막 것을 고른다.

## 이 계산을 쓰는 곳

- `pipeline.run`의 캐릭터 구간이 S5·`stale`로 다음 일을 정하고, `GET /pipeline`의 `character`가 같은 값을 쓴다: [[pipeline-run-job]], [[pipeline-status-and-tab]]
- 굽기 접수 조건(S5 확정): [[kiln-bake-job]]
- UI의 단계 배지와 굽기 버튼 활성화: [[factory-ui]]
- `last_audit`가 읽는 감사 결과 파일: [[audit-and-banned-patterns]]
