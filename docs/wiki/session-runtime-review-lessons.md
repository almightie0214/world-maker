---
description: session-change-models 리뷰에서 확인한 교훈 세 가지 — 원격 대기를 접수 잠금 밖에 두기, 모델 받기 정리를 작업 수명 경계에 두기, 학습 자료 전송 중 취소·종료 관찰 유지 — 와 지금 코드가 지키는 경계
---

# 세션 런타임 변경의 리뷰 교훈

Goal `session-change-models`(세션을 GPU 런타임 하나로 열고 모델은 작업이 필요할 때 받는다)의 첫 시도에서 검토자가 짚은 결함 셋이다. 설계의 결과는 [[session-model-provisioning]], [[session-gpu-handoff]], [[session-selection]]에 있고, 여기서는 깨진 가정과 현재 코드가 지키는 경계만 적는다. 고친 뒤의 동작을 보는 테스트 이름은 확인한 것만 적었으며 이 위키를 쓰며 테스트를 실행하지 않았다.

## 1. 원격 대기가 공유 접수 잠금을 잡고 있었다

- 깨진 가정: "상한 확인과 생성 의도 기록을 `admit` 한 범위에 넣으면 원자적이니 원격 호출까지 넣어도 된다". `session.run_start`가 상한 확인·생성 의도 기록과 `colabcli.create`의 원격 대기를 한 `admit` 범위로 묶었고, `World.mark_direct_use`도 GPU 응답을 받을 때까지 공유 잠금을 쥐었다. `admit`은 종료 접수·입력 저장·설정을 직렬화하는 공유 잠금이라, 원격이 오래 걸리면 별도 `control` 줄의 종료 접수까지 막혔다(설계의 줄 분리와 `spec/api.md`의 제어 줄 독립성에 어긋난다).
- 지금 경계: **표시·소유 기록은 잠금 안, 원격 대기는 잠금 밖.**
  - `kinds/session.py`의 `run_start`는 `admit` 안에서 `phase="creating"`·`colab_runtime=True`를 기록한 뒤 `colabcli.create`를 잠금 밖에서 부른다.
  - `World.mark_direct_use`(`server/world_maker/core.py`)는 표시를 기록하고 요청 identity를 둔 뒤 잠금을 풀고 GPU 응답을 기다리며, 응답이 돌아오면 다시 잠금을 잡아 identity·세션 활성·표시·열린 종료를 재검증한다. 표시가 해제됐거나 같은 시각에 다시 요청됐거나 종료가 접수됐으면 옛 응답은 반영되지 않는다.
  - `server/world_maker/app.py`의 `upload_input`도 `World.save_input`의 잠금 대기를 `asyncio.to_thread`로 분리해 이벤트 루프를 막지 않는다.
- 같은 방식으로 지킬 것: 새 원격 호출을 `admit` 아래에 두지 않는다. 필요한 상태는 잠금 안에서 기록하고, 응답은 현재 상태를 다시 읽어 반영한다.
- 테스트: `tests/test_colabcli.py`의 `test_colab_create_wait_does_not_block_control_or_inputs`, `tests/test_jobs.py`의 `test_direct_handoff_wait_keeps_other_control_independent`.

## 2. 취소가 갖추기 진입 전에 오면 받기가 남았다

- 깨진 가정: "받기 정리는 `ensure_models` 안에서 하면 된다". `run_change_models`가 그 안의 정리에만 기대어, GPU 넘기기 이전의 취소·실패는 작업 수명 경계 밖에 있었다. 재개한 `running` 작업이 이전 실행이 남긴 받기를 이어받은 채 끝나면 런타임이 계속 받았다.
- 지금 경계: `run_change_models`가 같은 핸들러의 목록 구성·GPU 넘기기·갖추기·반환 전체를 하나의 `try`로 감싸고, 성공하지 못하고 끝나면(`BaseException`) `stop_fetch`로 빈 목록을 보낸다. `gen.run_image`·`run_ab`와 세션 LLM의 `prompt.run`도 같은 모양이다. "기다리던 작업이 성공하지 못하고 끝나면 빈 목록을 보낸다"는 작업 전체 수명의 규칙이지 `ensure_models` 내부의 규칙이 아니다.
- 테스트: `tests/test_misc.py`의 `test_change_models_resumed_before_ensure_stops_existing_fetch`(실제 `colab/runtime.py` 사이드카가 `.part`를 받는 중에 재개한 작업을 취소하거나 GPU 넘기기를 실패시켜, 기존 전송이 끝나고 받을 목록이 비며 최종 파일이 생기지 않음을 본다).

## 3. 학습 자료 전송 중의 취소·서버 종료 관찰이 사라졌었다

- 깨진 가정: 전송 수단을 CLI 프로세스에서 사이드카 HTTP로 옮기면서 "전송 중 취소·서버 종료를 관찰한다"를 파일 전후 검사로 줄였다. 큰 `resume.tar` 업로드나 결과 다운로드가 막혀 있는 동안 취소가 닿지 않았다. 기존 테스트가 보호하던 동작을 약화한 것이다.
- 지금 경계: `server/world_maker/remote.py`의 `RemoteHttp.request(check=…)`가 진행 중 판정을 받아 0.05초 간격으로 확인하고, 판정이 예외를 내면 실제 asyncio 요청을 취소·합류해 연결과 스트림을 닫는다. 이 `check`가 `SidecarClient.upload_kiln`·`download_kiln`, `kiln/remote.py`의 `start`·`collect`, `kinds/kiln.py`의 `run`까지 전달된다(`_check`: 취소 확인 + 서버 종료 확인). 회수 중 취소·종료는 "내려받기 다시 시도"로 바꾸지 않는다(`except (Cancelled, JobError): raise`).
- 지킬 것: 진행 중 외부 I/O는 취소·서버 종료를 요청 단위로 관찰한다. 전송 수단을 바꿀 때도 취소 지점이 줄지 않는지 본다.

세 가지의 공통점: 검토 지적은 기능이 아니라 **경계**(잠금 범위, 작업 수명, 전송 중 관찰)가 새 구조에서 옮겨지지 않은 곳이었다.
