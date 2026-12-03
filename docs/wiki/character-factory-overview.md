---
description: 캐릭터 공장을 월드 메이커에 넣은 Goal의 결과와 이유, 범위 밖 선택, 코드 지도(굽기 연결 포함)를 한 곳에 모은 진입 페이지
---

# 캐릭터 공장 개요

캐릭터 공장은 컨셉 한 줄에서 캐릭터 팩 하나를 완성하는 월드 메이커 모듈이다. 사용자(UI)와 Muse(API)가
**같은 팩**을 S1 컨셉 → S2 정본 → S5 데이터까지 진행한다(팩 확정 단계는 없다). 이 페이지는 Goal `character-factory`가
남긴 지도에 후속 Goal(굽기 `kiln-bake`, 무인 실행 `character-pipeline`)의 변화를 반영한 것이며, 상세는 아래 연결된 페이지에 있다.

## 지금 되는 것

- 팩 API와 원본 저장: [[pack-store-and-api]]
- 단계 상태와 재실행 필요 계산: [[pack-stages-and-staleness]]
- 감사(`factory.audit`)의 공유 판정과 금기 정규식 제한: [[audit-and-banned-patterns]]
- 원본 생성(`factory.generate`)과 로컬 명령 백엔드: [[generate-and-command-backend]]
- 파이프라인(`pipeline.run`: 캐릭터까지·굽기까지 무인 실행, 수정하기, 이어 학습, 진행 상황, 캐릭터 화면의 새 캐릭터 대화상자): [[pipeline-run-overview]]
- 변경 허브와 `GET /events`(polling 제거): [[event-pipeline]]
- 화면(React+Astryx, 메뉴 목록·공통 기반·위험 조작 부품): [[web-ui-overview]], 캐릭터 화면은 [[characters-menu-ui]], 상세의 원본·학습 탭은 [[factory-ui]], 세계 메뉴는 [[worlds-ui]]
- 작업 모델·줄(lane)·kind 등록: [[job-model-and-lanes]]
- 굽기(`kiln.bake`: 데이터셋 빌드·세션 사이드카 학습·이름 테스트·런 등록): [[kiln-bake-overview]]
- 세션(런타임·모델·GPU 넘기기·고르기): [[session-selection]]
- 신뢰 모델과 검토 기준, 하지 않기로 한 것: [[trust-model-and-review-criteria]]
- 리뷰에서 확인한 교훈: [[factory-review-lessons]]

## 아직 없는 것 (범위 밖으로 둔 결정)

설계가 명시적으로 뺀 것이다. `factory.screen`(S3 선정), `factory.train_identity`(S4 LoKr 학습), 2단 judge 감사,
생성 모델 채택. (kiln 연동은 이후 Goal `kiln-bake`가 `kiln.bake`로 넣었다 — [[kiln-bake-overview]]. 팩 확정(`factory.build_pack`, S6)은 이후 사람 결정으로 없어졌다 — [[pipeline-run-overview]].)
S3·S4 원본(`refs/refs.json`, `identity/<작풍>/selection.json`)은 수동 편집만 된다. 근거: `spec/factory.md` 3절·미결.

## 큰 구조

```
UI(web/: React+Astryx)               ─┐         ┌ Packs (server/world_maker/packs.py)
                                      ├─ FastAPI ┤ JobStore/Store (store.py) → Hub (events.py)
Muse (agent 토큰)                    ─┘ (app.py) ├ Worker 줄: gen(세션 일은 하나씩) · control · provision · prompt · factory · factory-gen · pipeline
                                                 └ kinds/: factory.py(audit) generate.py kiln.py pipeline.py
```

- 팩 파일의 소유자는 `Packs` 하나다. 쓰기는 잠금 안에서 원본 → `pack.json` → `pack` 이벤트 순이다.
- 상태 변화는 모두 `Hub.publish`로 나가고 UI·Muse·워커가 같은 신호로 움직인다. 주기 조회가 없다.
- 감사와 자동 생성은 같은 판정 함수(`item_env`·`check_item`·`cell_counts`)를 쓴다.

## 설정과 운영 메모

- 팩 루트는 `Config.packs_dir`(`$WORLD_MAKER_PACKS`, 기본 `<home>/packs`), 프롬프트 템플릿은 `Config.prompts_dir`
  (`REPO_ROOT/prompts/factory`)다. 근거: `server/world_maker/config.py`.
- 생성 명령 설정은 [[generate-and-command-backend]]의 설정 표를 본다.
- 이전 형식의 팩은 읽거나 변환하지 않는다. 사람 결정에 따라 착륙 뒤 사용자가 지우고(필요하면 백업) 공장에서
  새로 만든다. 운영 데이터(데이터 디렉터리 .world-maker)는 개발 작업에서 바꾸지 않는다. 근거: `README.md`, `spec/factory.md` 1절.
- CI는 `.github/workflows/ci.yml`에서 백엔드 전체 테스트와 프런트엔드 테스트·빌드를 실행한다. 스타일 규칙은 `node web/scripts/astryx-check.mjs web/src`로 별도 확인할 수 있다.

## 확인되지 않은 것

이 위키는 코드를 읽어 쓴 것이다. 테스트 실행 결과나 브라우저 동작을 직접 관찰하지 않았다. UI 동작은 부품 시험(Vitest+jsdom)까지만 자동이고 실제 화면은 설계에서
착륙 뒤 사람이 확인하기로 했으며([[web-ui-overview]]), 실제 생성 명령(`["claude","-p"]` 등)으로
돌려 본 기록도 없다.
