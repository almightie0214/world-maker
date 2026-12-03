---
description: Packs가 쓰는 파생물 dataset-build/와 runs/<작업 id>/ — 쓰기 순서, 팩 버전 불변, 허용 파일 이름, 팩 상세의 runs·last_run
---

# 팩의 데이터셋 빌드와 런

팩 저장소는 원본만 알았지만 굽기가 파생물을 만든다. 팩 폴더의 모든 쓰기는 `Packs`(`server/world_maker/packs.py`)가 `Packs.lock` 안에서 하는 원칙을 지켜,
굽기 작업도 직접 쓰지 않고 아래 메서드를 거친다. 원본과 `pack.json`의 `files`·`version`·단계 계산은 바뀌지 않는다([[pack-store-and-api]], [[pack-stages-and-staleness]]).

## 파일 배치

```
<팩>/dataset-build/<데이터셋 버전>/{train.jsonl, manifest.json}   # 12자리 hex, 내용 해시
<팩>/runs/<작업 id>/{meta.json, results.json, scoring-groups.json, integrity.json, report.md, adapter.tar}
```

## 쓰기 메서드

- `write_dataset_build(pack, pack_version, version, files)`: 지금 팩 버전이 `pack_version`과 다르면 `PackError` 409이고 쓰지 않는다. 버전은 12자리 hex여야 하고
  `files`는 `train.jsonl`·`manifest.json`만 받는다. 굽기는 `manifest.json`에 접수 `conditions`를 넣는다. 접수 뒤 원본이 바뀌었는데 낡은 빌드가 남지 않게 하려는 것이다.
- `record_run(pack, run, files, adapter)`: `run`은 작업 id 모양(`RUN_ID`: `job_<14자리>_<6자리 hex>`)이어야 하고 `files`는 정확히
  `results.json`·`scoring-groups.json`·`integrity.json`·`report.md`·`meta.json`이어야 한다. 어긋나면 400이고 쓰지 않는다. `meta.json`이 아닌 파일 →
  `adapter.tar`(회수 파일을 팩 쪽으로 쓴 뒤 원본 삭제) → **`meta.json`을 마지막에** 쓰고 `pack` 이벤트를 보낸다. `meta.json`이 이미 있으면 조용히 돌아와 같은 `run`으로 다시 불러도
  결과가 같다(재개). `meta.json`이 없는 런 폴더는 조회되지 않으므로 중간에 죽어도 반쯤 쓴 런이 보이지 않는다.
- `run_meta(pack, run)`·`run_adapter(pack, run)`: 등록된(`meta.json`이 있는) 런의 메타와 `adapter.tar` 경로만 준다. 이어 굽기가 앞 런의 어댑터 해시·경로를 읽는다. 어댑터 파일 무결성은 호출하는 쪽이 대조한다.
- `previous_runs(pack)`: 등록된 런의 `{run, dataset_version, results}`. 이름 테스트의 오염 검사에 쓴다([[kiln-core-and-scoring]]).

## 조회

`GET /packs/:id`(`Packs.get`)가 `runs`와 `last_run`을 더한다. `meta.json`이 있는 런만, `at` 오름차순이고 항목은
`{run, job, at, pack_version, dataset_version, model, gpu, verified, pass, round, resumed_from}`(`RUN_SUMMARY`)다. `round`는 굽기 회차(처음 1), `resumed_from`은 이어 학습한 앞 런 id 또는 `null`이다([[kiln-resume-rounds]]). `last_run`은 마지막 항목 또는 `null`. `GET /packs` 목록은 바꾸지 않았다.
UI의 런 표와 판정 배지가 이 값을 쓰고, 파이프라인이 다음 굽기를 정할 때 `last_run`의 `round`·`pass`·`verified`를 읽는다([[factory-ui]], [[pipeline-run-job]]). 호출하는 작업은 [[kiln-bake-job]].

## 테스트

`tests/test_packs.py`(런 조회, `meta.json` 없는 런 숨김, 변경된 팩의 빌드 거부, 이름 제한). 이 위키 작성 때 실행하지 않았다.
