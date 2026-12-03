---
description: 캐릭터를 정한 정지점(캐릭터까지·굽기까지)까지 무인으로 보내는 pipeline.run Goal의 결과·결정 이유·범위 밖과 관련 페이지 지도 (파이프라인 hub)
---

# 파이프라인(`pipeline.run`) 개요

Goal `character-pipeline`이 만든 것이다. 새 캐릭터(장르·세계) 또는 이미 있는 팩을 접수하면 월드 메이커가 사람 없이 컨셉 → 설정 문서 → 학습 계획표 →
질문·답 → 시험 문항 → 전체 감사 → (굽기) → 불합격이면 이어 학습까지 진행하고, 정한 정지점에 닿거나 멈춘 이유를 남긴다. 코드와 다르면 코드가 맞다.
설계는 영상·시뮬레이션 단계까지 내다보지만 지금 정지점은 둘뿐이다.

## 결과와 결정의 이유

- **정지점**: `character`와 `bake`(`server/world_maker/kinds/pipeline.py`의 `STOPS`). "캐릭터까지"는 생성이 끝나 굽기를 접수할 수 있는 상태, 곧 팩의 S5가
  `확정`이고 재실행 필요 원본이 없는 상태다. "굽기까지"는 지금 팩 버전의 마지막 런이 합격인 상태다. 캐릭터 생성이 끝난 것과 학습이 끝난 것을 나누자는
  사람의 말이 이 구분의 근거다. 영상·시뮬레이션은 그 단위를 만드는 Goal이 `STOPS`에 더한다.
- **조작 주체를 나누지 않는다**: 사람, Muse, 다른 봇이 모두 같은 user·agent 권한으로 접수·취소한다. 게이트는 없다.
  굽기까지를 고르면 확인 없이 CU가 나가며 이것이 사용자 결정이다.
- **실행 하나에 캐릭터 하나**. 실행은 `pipeline` 줄에서 한 번에 하나씩 돈다. 여러 개를 접수해 둘 수 있지만 뒤 실행은 앞 실행이 끝나거나 멈춘 뒤에 시작한다.
- **진행을 따로 저장하지 않는다**: 다음 일은 항상 팩의 지금 상태에서 정한다. 그래서 멈춘 뒤 같은 팩으로 다시 접수(이어 가기)하면 이미 있는 원본은 다시 만들지 않고,
  굽기에서 멈췄으면 생성 없이 굽기부터 간다. 상세는 [[pipeline-run-job]].
- **판정은 기존 kind에 한 벌만 둔다**: 실행은 `World.submit`으로 자식 작업(`factory.generate`·`factory.audit`·`kiln.bake`)을 접수하고 기다릴 뿐이다.
  팩 파일은 직접 읽거나 쓰지 않는다([[job-model-and-lanes]]).
- **고쳐서 다시 받는다**: 검사에 걸린 생성물은 걸린 것과 이유를 프롬프트에 실어 같은 단계를 다시 받는다([[generate-fix-and-repair]]). 정한 횟수(`World.pipeline_tries`, 3)
  안에 안 되면 멈춘다. 생성 명령 자체의 실패(종료 코드 비정상·기한 초과)는 환경 문제라 다시 시도하지 않고 그 오류로 멈춘다.
- **불합격이면 이어 학습**: 굽기 회차 한 번이 `kiln.bake` 하나이고 런 하나를 남긴다. 불합격이면 앞 런의 어댑터에서 이어 굽는 회차를 `World.bake_more`(2)번까지 더
  접수한다. 처음 포함 3회차에도 불합격이면 멈춘다. GPU를 못 잡으면 굽기 작업 안의 재시도가 처리하고, 다 실패한 작업은 보존된 팩 상태에서 다음 실행이 굽기부터 시작한다
  ([[kiln-resume-rounds]]).
- **팩 확정을 없앴다**: 사람 결정("팩 확정이라는걸 없애자. 괜히 복잡하기만 해")으로 kind `factory.build_pack`, `builds`·`last_build`, 단계 `S6`, 공장 탭의 확정 버튼이
  사라졌다. 게이트 장치(`Kind.gate`, `awaiting_confirm`, user 전용 확인·거절)는 남았지만 지금 게이트가 달린 kind는 없다([[pack-stages-and-staleness]]).
- **호환 코드를 두지 않는다**: `builds`가 있는 옛 pack.json이나 회차가 없는 옛 런 메타를 읽는 분기는 없다.

## 하지 않기로 한 것

여러 실행 동시 진행, 한 실행이 여러 캐릭터를 만드는 것, 컨셉·설정 문서에서 멈춰 사람이 고르는 반자동 정지, 회차 안의 중간 저장과 이어받기(끊긴 회차는 처음부터), 항목 교체로 고칠 수
없는 감사 오류(학습 계획표·시험 문항·정본 결함)의 자동 수정, 질문·답을 한 번에 몇 개 요청할지 나누는 일, 생성 명령 실패의 자동 재시도, 상세 학습 탭 패널의 이어 굽기 버튼(버튼은 캐릭터 카드·상세의 다음 동작에만),
불합격 원인 분석과 런·어댑터 디스크 정리. 프로세스가 자식 접수와 기록 사이에서 강제로 죽었을 때 남는 자식 작업의 회수도 하지 않는다.

## 코드 지도

| 위치 | 책임 | 페이지 |
|---|---|---|
| `server/world_maker/kinds/pipeline.py` | `validate`·`run`(캐릭터·굽기 구간), `status` | [[pipeline-run-job]], [[pipeline-status-and-tab]] |
| `server/world_maker/kinds/generate.py` | `fix`, 읽을 수 없는 응답의 탈락 처리, `empty_cells`, `untouched_auto` | [[generate-fix-and-repair]] |
| `server/world_maker/kinds/kiln.py`, `server/world_maker/kiln/remote.py`, `colab/kiln_train.py`, `colab/kiln.json` | `resume`, 회차, 어댑터 올리기·이어 학습 | [[kiln-resume-rounds]] |
| `server/world_maker/core.py` | `World.pipeline_tries`(3), `World.bake_more`(2) | [[pipeline-run-job]] |
| `server/world_maker/app.py` | `GET /pipeline` | [[pipeline-status-and-tab]] |
| `web/src/pages/characters/Characters.tsx`, `web/src/pages/characters/pipeline/` | 캐릭터 메뉴의 목록·상세와 새 캐릭터 대화상자 | [[characters-menu-ui]], [[pipeline-status-and-tab]] |

## 아직 확인하지 못한 것

테스트는 가짜 생성 백엔드와 가짜 Colab만 쓴다(`tests/test_pipeline.py`, `tests/test_kiln_bake.py`). 실제 글 모델·Colab·GPU로 돌린 기록이 없다. 설계가 착륙 뒤 사람이 관찰하기로 한 것:
자동 생성만으로 감사 ok까지 가는지, 한 호출이 질문·답을 몇 개나 주는지, 큰 어댑터가 이 PC에서 Colab으로 올라가는지, 이어 학습이 실제 라이브러리에서 도는지, 한 회차의 시간과 CU,
더 학습하면 합격에 가까워지는지. 이 위키는 이 항목들을 관찰하지 않았고 숫자를 적지 않는다. 이어 학습 한 회차 분량 4 epoch(`resume_epochs`)는 측정 근거 없는 시작값이다.
