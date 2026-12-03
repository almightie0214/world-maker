---
description: server/world_maker/kiln/의 순수 계산 모듈 — 채점 한 벌, 굽기 계약 로드, 데이터셋 빌드 해시, 결과 무결성 검증, 이름 테스트 판정과 리포트
---

# kiln 코어: 계약·빌드·채점·검증·리포트

`server/world_maker/kiln/`의 다섯 모듈은 파일을 쓰지 않고 작업 모델도 모른다. 쓰기는 `Packs`가, 순서는 `kinds/kiln.py`가 맡는다
([[kiln-bake-job]]). 옛 kiln CLI에서 규칙만 옮겼고 옛 자료를 읽는 분기(헤더 없는 결과, `r2` 프로필, 파일럿 그룹, judge 병합)는 가져오지 않았다.

## 채점은 한 벌 (`scoring.py`)

노트북 문자열 안과 `scoring.py` 두 곳에 같은 규칙이 따로 있던 것을 한 파일로 모았다. 이 파일은 표준 라이브러리(`hashlib`·`json`·`re`·`collections`)만 쓰고
전체가 ASCII다(한자 범위는 `\u4e00-\u9fff` 이스케이프). 그래서 PC가 같은 바이트를 Colab 런타임에 `kiln_scoring`으로 올리고, 서버가 회수한 뒤
같은 함수로 다시 계산한다([[kiln-colab-runtime]]).

- `fact_score_v1`: 체크리스트 키워드가 답에 그대로 들어간 비율. 빈 체크리스트는 `None`.
- `fact_score_v2`: 공백을 지운 답에 키워드의 동의 표현 그룹 중 하나라도 있으면 적중. 그룹 없는 키워드는 자기 자신으로 본다.
- `has_cjk`, `type_averages`(유형별 평균, 소수 셋째 자리), `groups_sha256`(정렬된 JSON의 SHA-256), `groups_errors`(그룹 모양 오류).

## 굽기 계약 (`package.py`)

`load(pack_dir) -> (package, errors)`가 `canon.md`, `dataset/items.jsonl`, `dataset/eval.jsonl`, `dataset/scoring-groups.json` 넷을 읽는다. 파일 없음·파싱 실패·
그룹 모양 오류와 함께 **평가 체크리스트의 모든 키워드에 동의 표현 그룹이 있어야** 한다는 계약을 오류로 낸다. 필드·유형·개수 검사는 하지 않는다 —
접수 조건인 감사 ok가 이미 본다(`server/world_maker/kinds/factory.py`).

감사와 굽기의 계약이 다른 이유: 감사는 그룹 누락을 경고만 하지만 채점은 그룹이 없으면 사실상 v1로 떨어져 판정이 의미를 잃는다. 이 차이는 감사를
오류로 바꾸는 대신 굽기 접수가 400으로 알리게 했다(`spec/factory.md`의 scoring-groups 절).

## 빌드 (`build.py`)

`build(package) -> {version, rows, train}`. 행은 `{"messages": [user: prompt, assistant: response], "source_id", "format"}`이고 `train`은 행마다
`json.dumps(ensure_ascii=False)`를 줄바꿈으로 이은 UTF-8 바이트다. `version`은 그 SHA-256 앞 12자리라 같은 items면 같은 버전이다. 접수 때 계산한
`dataset_version`을 `conditions`에 고정하고 실행 때 다시 계산해 대조하는 근거가 이것이다.

## 무결성 검증 (`verify.py`)

`verify(payload, *, eval_items, groups, dataset_version, model, previous) -> {problems, warnings, items}`. 런타임이 만든 `results.json`을 믿지 않고
항목마다 `base`·`adpt` 양쪽의 `v1`·`v2`·`cjk`를 다시 계산해 내장값과 대조한다(1e-9 초과 차이, 한쪽만 `None`, 키 누락, 빈 답변은 problem).
헤더의 `dataset_version`·`scoring_groups_sha256`·`model_id`가 접수 조건과 다르거나 문항 id 집합이 평가 원본과 다르면 problem이다.
`previous`(이전 런의 `[{run, dataset_version, results}]`) 중 데이터셋 버전이 다른데 어댑터 답변이 전부 같은 런이 있으면 오염 의심 warning이다.
problem이 있어도 런은 남지만 판정의 근거로 쓰지 않는다.

## 판정과 리포트 (`report.py`)

- `verdict(items, integrity, groups)`: 유형 `재현`·`적용`·`경계`마다 어댑터 v2 평균 ≥ 기준선 v2 평균이면 그 유형이 통과, 문항이 있고 전 유형 통과면 전체 `pass`.
  `integrity.problems`가 있으면 `pass`는 `None`이다. 기준선은 학습 전 모델에 정본을 system으로 준 답이고 어댑터는 system 없이 답한 것이다.
- `render(meta, integrity, items, groups)`: 판정, 실행 정보(모델·GPU·손실·학습 시간), 무결성 줄과 경고, 한자 혼입 수, 유형 표(v2·v1), 문항별 v2 표를 Markdown으로 만든다.

## 테스트

`tests/test_kiln_core.py`. 이 위키 작성 때 실행하지 않았다.
