---
description: 월드 메이커 위키의 진입점 — 캐릭터 공장·굽기·무인 파이프라인·GPU 세션 런타임·React+Astryx 제어판 화면의 설계 결과, 코드 구조, 리뷰 교훈 페이지 목록
---

# 월드 메이커 위키

로컬 제어판 앱(서버 `server/world_maker/`, 화면 `web/`)에서 캐릭터 공장과 굽기, 둘을 정한 정지점까지 무인으로 잇는 파이프라인, 그리고 이 작업들이 차례로 쓰는 GPU 세션(런타임·모델·GPU 넘기기)이 어떻게 동작하는지, 왜 그렇게 정했는지 정리한 위키다.
코드와 다르면 코드가 맞다. 사람이 쓴 페이지는 human 폴더에 두며 현재는 없다.

## 먼저 읽기

- [[character-factory-overview]] — 캐릭터 공장의 결과·범위 밖·큰 구조·설정 메모
- [[pipeline-run-overview]] — 캐릭터까지·굽기까지 무인 실행(`pipeline.run`)의 결과·결정 이유·범위 밖, 코드 지도 (파이프라인 hub)
- [[kiln-bake-overview]] — 굽기(`kiln.bake`)의 결과·결정 이유·흐름 (굽기 hub)
- [[session-selection]] — 세션을 쓰는 일이 `gen` 줄에서 하나씩 도는 구조, 세션 고르기·열기 (세션 hub)
- [[web-ui-overview]] — React+Vite+Astryx 제어판 화면의 결과·결정 이유·`web/` 폴더 지도·메뉴별 페이지 (화면 hub). 화면을 짓는 부품 규칙은 [[web-astryx-conventions]]

## 설계 결정

- [[trust-model-and-review-criteria]] — 신뢰 모델, 막을 결함의 범위, 하지 않기로 한 것
- [[web-ui-review-lessons]] — 화면(React+Astryx) 이식과 부품 전환의 리뷰 교훈과 지켜지는 경계
- [[factory-review-lessons]] — 리뷰에서 확인한 교훈 일곱 가지(서버 종료 분류, 후보·저장 항목 모양, 굽기 임시 자료 정리, 대조 근거 공유, 진행 줄의 보관 필터, 문서 범위)와 지켜지는 경계
- [[session-runtime-review-lessons]] — 세션 런타임 변경의 리뷰 교훈 셋(원격 대기를 접수 잠금 밖에, 받기 정리를 작업 수명 경계에, 전송 중 취소 관찰 유지)와 지켜지는 경계

## 팩과 단계

- [[pack-store-and-api]] — `Packs`, `pack.json`, 모드, `X-Base-Sha256` 덮어쓰기 방지, 팩 API (파생물은 [[pack-builds-and-runs]])
- [[pack-stages-and-staleness]] — S1~S5 계산(팩 확정 S6는 없다), `based_on`, 재실행 필요, S5 감사 최신성

## 작업

- [[audit-and-banned-patterns]] — `factory.audit`, 공유 판정 함수, 금기 정규식 제한
- [[generate-and-command-backend]] — `factory.generate`, 반자동·자동, `CommandBackend`
- [[generate-fix-and-repair]] — `fix`로 탈락한 생성물·감사에 걸린 항목 고쳐 받기, 읽을 수 없는 응답의 탈락 처리, `untouched_auto`
- [[job-model-and-lanes]] — 접수 고정 조건, 줄(lane)별 워커(세션 일은 `gen` 줄 하나씩, `pipeline` 줄 포함), kind 등록, 게이트 현황

## 파이프라인(`pipeline.run`)

- [[pipeline-run-overview]] — 정지점, 결정 이유, 범위 밖, 코드 지도 (hub)
- [[pipeline-run-job]] — 접수 조건, 자식 작업 대기·취소·재진입, 캐릭터 구간 단계 표와 횟수 규칙, 굽기 구간 표, 멈춤 기록
- [[pipeline-status-and-tab]] — `GET /pipeline`의 줄 모양·계산 경계와 캐릭터 화면이 줄을 읽는 방식(화면 쪽은 [[characters-menu-ui]])
- [[kiln-resume-rounds]] — 불합격 런의 어댑터에서 이어 학습하는 회차 굽기
- [[kiln-character-chat]] — 학습 런의 어댑터·GGUF·Modelfile 받기와 서버 쪽 Ollama로 하는 캐릭터 대화 테스트

## 굽기(kiln)

- [[kiln-bake-overview]] — 결과·결정 이유·범위 밖, 흐름과 모듈 책임 지도 (굽기 hub)
- [[kiln-bake-job]] — `kiln.bake` 접수 조건, 단계 순서(GPU 넘기기·사이드카 학습·회수), 실패 때 학습 종료 요청, 재개
- [[kiln-core-and-scoring]] — 채점 한 벌, 굽기 계약, 빌드 해시, 무결성 검증, 판정·리포트
- [[kiln-colab-runtime]] — `colab/kiln.json` 프로필, `kiln_train.py`(사이드카가 띄움), `kiln/remote.py`(사이드카 HTTP 전송)
- [[pack-builds-and-runs]] — `dataset-build/`·`runs/<작업 id>/` 쓰기와 팩 상세의 `runs`·`last_run`(회차 포함)
- [[billing-runtime-holders]] — 요금 0/hr 판정이 런타임을 쥔 작업도 세는 법, 사이드카로 살아 있는 세션 세기

## GPU 세션 런타임

세션은 GPU 런타임 하나이고, 모델과 GPU 프로세스는 작업이 필요할 때 갖춘다. 세션을 쓰는 일은 `gen` 줄에서 하나씩 돈다.

- [[session-selection]] — 줄과 세션 고르기, 맞는 세션이 없을 때 여는 법, 런타임 이름·등록, 묶인 작업·직접 사용, 이어 학습의 세션 유지 (세션 hub)
- [[session-model-provisioning]] — `colab/models.json` 묶음, 사이드카 받기 요청(전체 목록 교체), 있음·실패 판정, 자리가 모자랄 때만 지우기, 누가 무엇을 갖추나, `session.change_models`
- [[session-gpu-handoff]] — GPU는 한 번에 한 프로세스(ComfyUI·Ollama·학습), 종료로 넘기는 이유와 `POST /gpu`, 직접 사용 넘기기, 런타임 생존 판정
- [[colab-session-runtime-and-notebooks]] — `colab/runtime.py` 사이드카의 책임, 세션을 띄우는 두 길(Colab CLI·수동 노트북), 노트북을 저장소에 두지 않고 `world-maker notebook`으로 만드는 결정
- [[session-start-delivery]] — `session.start`가 준비 스크립트의 도착을 표식 파일(`wm_delivered`)로 확인하고, 닿지 못하면 같은 런타임에 최대 3번 다시 보내는 규칙: 표식·등록·실패 줄 신호, 확인 순서, 기한 값, `REQUEST_TIMEOUT=30`
- [[session-start-gpu-retry]] — `colab new`가 GPU를 못 받으면 `session.start`가 한도 없이 다시 잡는 규칙(소유 표시 두 개의 일치, `creating` 재개)과 설정(`GET`·`PUT /settings`의 `gpu_retry_wait`, `settings.json`, 제어판 칸)
- [[session-start-stages]] — `session.start`가 공개 필드 `start_stage`(GPU 잡기·준비 스크립트 전달·등록 대기)로 남기는 단계 기록의 시점·규칙과 세션 메뉴의 여는 중 카드·위 줄 칩의 세 단계 보기
- [[session-idle-stop]] — 일 없이 켜진 세션을 Monitor가 10분(직접 사용 표시 시 60분) 뒤 `session.stop`(`created_by: "server"`)으로 끄는 규칙: 묶인 작업만 보호, 마지막 활동 시각, 직접 사용 표시(`direct_use_at`)와 에이전트 종료 거절, 한계

## 프롬프트 쓰기와 레퍼런스

- [[prompt-from-references]] — 레퍼런스 그림(최대 4장)으로 `prompt.write` 하기, `prompt_job` 기록, 생성 폼의 레퍼런스 칸

## 생성 결과 보기와 지우기

- [[output-trash]] — 끝난 그림·영상 결과를 휴지통으로 보내고 복원·비우는 서버 규칙: 결과 항목의 네 상태(`trashed_at`·`purging`), API, 비우기 순서와 중간 실패, 일련번호 대장(`serial.json`)
- [[output-tiles-and-trash-ui]] — 메이슨리 결과 칸·항상 어두운 크게 보기(잘리지 않는 무대·정보 칸)·비교함, 고르기 막대→확인→되돌리기 흐름, 결과 메뉴의 작업물·휴지통

## 실시간 갱신과 화면

- [[event-pipeline]] — 변경 허브, `GET /events`, 서버 종료 순서
- [[web-ui-overview]] — 화면 hub: 결과·결정 이유·하지 않는 것, `web/src/` 폴더 지도, 메뉴 → 페이지 표, 시험
- [[web-astryx-conventions]] — 화면 전체를 Astryx 부품으로 짓는 규칙: 맨 HTML→부품 대응표, 공용 `Loading`·`Empty`·`Failure`, 직접 만드는 예외와 이유, 남은 CSS 넷, `astryx-check` 검사
- [[web-shell-and-menus]] — `web/src/nav/menus.ts` 목록 하나에서 왼쪽 메뉴·아래 탭·첫 화면·주소 인자가 나오는 방식, 화면이 그리는 `PageHeader`, 메뉴 개수 배지, 테마 감싸기, 메뉴를 더하는 법
- [[web-build-and-serving]] — `ensure_web_build`의 지문·`current` 교체 한 번 게시, 실패 때 이전 화면 유지·안내 페이지, `GET /ui-build`
- [[web-core-runtime]] — 로그인·`createApi`·`EventHub`·`useResource`·미리보기 주소 캐시·world-maker 테마와 밝기 선호·`useSessionStatus`·분 시계
- [[top-bar-and-work-drawer]] — 모든 화면 위 한 줄(세션·작업·실패·확인 대기 칩, CU·가리기·밝기·역할)과 칩이 여는 작업·확인 대기 서랍
- [[danger-actions-ui]] — 확인 창·고정 선택 막대·되돌리기 알림과 위험 조작 적용 표
- [[media-menu-ui]] — 만들기 메뉴: 작성 칸(생성 폼 `genForm`, 자주 바꾸는 값, A/B, 붙는 제출 줄과 세션 안내 문구, 조건 복제, 프롬프트 도구)과 최근 작업 칸
- [[form-presets]] — 생성 폼 프리셋: `form-presets.json`과 `/form-presets` API(revision 409, `preset` 이벤트), 머리 줄 프리셋 메뉴의 선택·저장·고치기·되돌리기·지우기
- [[sessions-menu-ui]] — 세션 메뉴: 머리(세션 추가·CU), 지금 영역(여는 중·켜진 세션·없음, 끝난 시작은 실패 한 줄만), 기록 표, 설정 카드
- [[job-rows-and-filters]] — 공통 작업 부품(`web/src/jobs/`), `GET /jobs`의 `kind`·`state` 여러 값 필터, 결과 화면의 진행 중 묶음·실패 줄, `다시 넣기`, 공장 작업 카드의 로그·보관
- [[characters-menu-ui]] — 캐릭터 메뉴의 한 보기: 카드 목록·단계 막대·다음 동작, 주소 인자 상세, 새 캐릭터 대화상자의 세 출발, 공통 레지스트리 서랍, 팩 없는 생성 작업
- [[factory-ui]] — 캐릭터 상세의 원본·작업 기록·학습 탭: 원본 표·편집기 서랍(해시 헤더·409)·생성·감사·학습 패널·런 표
- [[worlds-ui]] — 세계 메뉴: `_worlds.json` 해시 조건 저장, 출연, LLM 세계관 쓰기, 409·삭제·작성값 보존
- [[web-ui-review-lessons]] — 화면 이식·Astryx 전환·화면 재구성 중 리뷰 교훈: 읽기 키 공유, 미리보기 소유, 입력 키 격리, 작성값 수명, 접수 잠금, 알림 호스트, 지운 CSS의 배치 계약·Dialog 스크롤·공용 부품 기본값

## 저장소 안의 기준 문서

`spec/api.md`(제어 API 명세 v0.2), `spec/factory.md`(캐릭터 공장 명세 v0.2), `docs/agent.md`(Muse 운영 가이드), `README.md`.
