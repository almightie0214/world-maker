---
description: kiln.bake(굽기) Goal의 결과·결정 이유·하지 않기로 한 것과 흐름·모듈 책임 지도 — 굽기 관련 페이지의 진입 hub
---

# 굽기(`kiln.bake`) 개요

굽기는 감사가 ok인 캐릭터 팩에서 데이터셋 빌드 → 맞는 세션에서 GPU 넘기기·학습 → 이름 테스트 → 회수 → 리포트와 런 등록까지
사람 없이 끝내는 월드 메이커 작업이다. 예전에는 저장소 밖 CLI(kiln)와 사람이 브라우저에서 돌리는 노트북이었다. Goal `kiln-bake`가
그 계산을 `server/world_maker/kiln/`으로 옮기고 작업 하나로 묶었고, Goal `session-change-models`가 학습이 따로 런타임을 열던 것을 세션 사이드카 위로 옮겼다. 코드와 다르면 코드가 맞다.

## 결과와 결정의 이유

- 접수는 UI(캐릭터 상세의 학습 탭과 카드의 다음 동작)와 API(`POST /jobs {"kind":"kiln.bake","params":{"pack":"<id>"}}`)가 같은 작업이다. 사람의 말: "나든 뮤즈든, 그 외의
  다른 봇이든 다 같은 유저일 뿐이야." 그래서 user·agent 권한이 같고 게이트가 없다. CU가 나가지만 "확인 없이 바로 실행"이 사용자 결정이고,
  그 대신 열린(`queued`·`running`) 굽기는 하나만 받는다. 줄은 기본 `gen`이라 세션을 쓰는 다른 일과 하나씩 돈다([[session-selection]]).
- 접수 조건은 팩의 S5가 `확정`(지금 팩 버전·지금 레지스트리에서 감사 ok)이다. 팩 확정(S6)은 이후 사람 결정으로 없어졌다([[pack-stages-and-staleness]]).
- 불합격이면 앞 런의 어댑터에서 이어 학습하는 회차 굽기를 접수할 수 있다([[kiln-resume-rounds]]). "캐릭터까지·굽기까지" 정지점까지 자동으로 이어 달리는 일은
  `pipeline.run`이 맡는다([[pipeline-run-overview]]).
- 기본은 GPU `A100`, 모델 `Qwen/Qwen3-8B`다. `Qwen/Qwen2.5-7B-Instruct`와 `Qwen/Qwen3-14B`도 지원한다.
- 학습은 **맞는 GPU의 세션**에서 돈다. 세션이 없으면 접수자의 명령으로 `session.start`가 열리고, GPU를 못 잡았을 때의 다시 잡기는 세션 시작의 규칙이다([[session-start-gpu-retry]]). 학습은 낮은 GPU로 내리지 않으며(`docs/ops.md`의 조용한 다운그레이드 금지) 학습이 시작된 뒤의 실패는 다시 시도하지 않는다. 자세한 단계는 [[kiln-bake-job]].
- 이어 학습의 두 회차는 같은 세션을 쓴다([[session-selection#이어 학습의 세션 유지]]).
- 이름 테스트 불합격(`pass: false`)과 점수 무결성 불일치(`verified: false`, `pass: null`)는 작업 실패가 아니다. 작업은 성공하고 판정이 결과와
  런에 남는다. `succeeded`는 합격이 아니다.
- 학습은 별도 런타임(`wm-kiln`)을 만들거나 해제하지 않고 요금 0/hr도 확인하지 않는다. 런타임의 수명과 요금 확인은 세션 종료(`session.stop`)의 일이다([[billing-runtime-holders]]).

## 하지 않기로 한 것 (이 Goal의 범위 밖)

("어디까지" 이어 달리기와 이어 학습은 이후 Goal `character-pipeline`이 넣었다.) 사람이 Colab에서 돌리는 노트북·수동 결과 넣기, 옛 kiln 자료 판독(`--scoring r2`,
헤더 없는 결과 등), judge 판정, 다캐릭터 병합 어댑터, 어댑터 서빙·내려받기 API, 학습 시간 상한·멈춤 감지, 중단된 학습에 다시 붙기,
과거 서사·흔들리는 지점 정본 필드(구현에 들어온 적이 없고 시뮬레이터 Goal에서 새로 정한다). 학습 시간·CU·어댑터 크기는 측정값이 없어 위키에도
숫자를 적지 않는다.

## 흐름과 소유

```
접수(validate) ─ 로컬 빌드 ─ GPU 넘기기(kiln) ─ 올리기·시작 ─ 종료·결과 대기 ─ 회수 ─ 검증·리포트·런 등록
 kinds/kiln.py    Packs      gen.handoff      kiln/remote.py    사이드카 + kiln_train.py   remote     kiln/verify·report + Packs
```

| 위치 | 책임 | 페이지 |
|---|---|---|
| `server/world_maker/kinds/kiln.py` | 접수 조건, 단계 순서, 재시도, 취소·종료·재개, 결과 | [[kiln-bake-job]] |
| `server/world_maker/kiln/` (`scoring`·`package`·`build`·`verify`·`report`) | 파일을 쓰지 않는 순수 계산 | [[kiln-core-and-scoring]] |
| `colab/kiln_train.py`, `colab/kiln.json`, `server/world_maker/kiln/profile.py` | 런타임 안의 학습·평가, 모델·GPU·학습 설정 | [[kiln-colab-runtime]] |
| `server/world_maker/kiln/remote.py`, `colab/runtime.py`(사이드카) | 사이드카 HTTP로 올리기·시작·상태 읽기·회수, 학습 프로세스·결과 보고 | [[kiln-colab-runtime]], [[session-gpu-handoff]] |
| `server/world_maker/packs.py` | `dataset-build/`·`runs/` 쓰기와 팩 상세의 `runs`·`last_run` | [[pack-builds-and-runs]] |
| `server/world_maker/core.py` `World.pick_session`, `bound_sessions` | 학습이 쓸 세션 고르기와 묶임 | [[session-selection]] |
| `web/src/pages/characters/factory/jobs/Kiln.tsx` | 학습 패널, 런 표, 판정 배지, 다시 학습 | [[factory-ui]] |
| `server/world_maker/kinds/pipeline.py`, `web/src/pages/characters/Characters.tsx` | 굽기를 자동으로 접수·재접수하는 실행, 회차 표시·이어서 더 학습 버튼 | [[pipeline-run-job]], [[pipeline-status-and-tab]], [[characters-menu-ui]] |

## 아직 확인하지 못한 것

자동 테스트는 사이드카를 대역으로 바꿔 끼운다. 실제 Colab·GPU·네트워크로 굽기를 돌린 기록은 없다. 설계는 착륙 뒤 사용자가 직접 확인하기로 했다:
첫 학습에서 `unsloth`가 ComfyUI와 부딪히지 않는지, 학습 기반 모델(Hugging Face 캐시)과 모델 파일이 디스크에 함께 들어가는지, 지원 모델가 지금 학습 설정으로 A100에 올라가는지, 큰 어댑터의 사이드카 전송이 온전한지.
(`docs/colab.md`의 "착륙 뒤 실제 확인 (사용자)") 이 위키 작성 때 위 항목을 관찰하지 않았다.
