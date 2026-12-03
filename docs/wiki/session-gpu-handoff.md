---
description: GPU는 한 번에 한 프로세스(ComfyUI·Ollama·학습)가 쓰고, 넘길 때 앞 프로세스를 끝낸 뒤 시작하는 규칙 — 사이드카 POST /gpu, 작업의 단계 순서, 직접 사용 넘기기, 런타임 생존 판정
---

# GPU 넘기기: 한 번에 한 프로세스

세션 GPU를 쓰는 서버·프로세스는 **ComfyUI 서버, Ollama 서버, 학습 프로세스 가운데 하나**다. 일은 시작 전에 사이드카에 자기 GPU 프로세스를 요청하고(`handoff`), 사이드카는 떠 있는 다른 GPU 프로세스를 끝내고 그 **종료**를 확인한 뒤 요청한 서버를 띄운다. 모델 받기는 [[session-model-provisioning]], 어느 세션에서 도는지는 [[session-selection]]에 있다.

## 왜 종료로 넘기나

설계는 "다른 쪽이 일을 끝냈다"를 그 쪽의 부분 보고로 읽은 것이 검토에서 되풀이된 결함이라고 적었다. 판정을 프로세스 종료라는 하나의 신호로 바꾸고 나머지 장치를 지웠다.

- 쓰지 않는 신호: ComfyUI `/free`의 200(표시만 남기고 일꾼이 나중에 내린다), PyTorch 예약 메모리 수치, Ollama `/api/ps`(로딩 중인 모델을 담지 않는다), 작업의 `_cleanup_prompts`(중단을 요청만 한다). 앞의 셋은 설계가 공개 소스를 근거로 든 것이고 이 위키가 소스를 다시 확인하지 않았다.
- 보장되는 신호: 프로세스가 끝나면 그 GPU 메모리는 돌아온다.
- 대가: 세션 LLM·학습과 그림이 번갈아 오면 ComfyUI를 다시 띄우는 시간이 든다. 측정값은 없다.
- ComfyUI를 끝내면 그 안에서 돌던 prompt(취소된 그림 작업이 남긴 것 포함)도 끝난다. 그림 작업끼리는 ComfyUI가 차례로 돌린다.

## 사이드카: `POST /gpu {"for": "comfy"|"llm"|"kiln"}`

`colab/runtime.py`의 `handoff(target)`이 하는 일이다(`GPU_TIMEOUT` 120초).

1. `_gpu_lock` 안에서 `_gpu_proc`에 `switching`을 적는다.
2. 대상이 아닌 프로세스(대상이 `kiln`이면 셋 모두)를 `_stop_process`로 끝내고 종료를 기다린다. Ollama는 runner가 같은 프로세스 그룹이므로 그룹 전체가 사라질 때까지 기다리고, 앞 서버의 종료만으로 runner의 종료를 추정하지 않는다(`start_new_session`으로 띄운 그룹에 `killpg`).
3. `comfy`·`llm`이면 서버가 없거나 죽어 있을 때 `_spawn_server`로 띄우고(ComfyUI는 `main.py --listen 127.0.0.1 --port 8188`, Ollama는 필요하면 설치 후 `ollama serve`) 응답(`comfy_alive`·`_llm_alive`)을 기다린다. `kiln`이면 띄울 서버가 없다.
4. 120초 안에 안 되면 그 이유로 실패하고 `gpu_proc.error`에 남는다. 클라이언트는 `SidecarClient.gpu`(`server/world_maker/remote.py`, 기한 130초)이고 앱 쪽 `kinds/gen.py`의 `handoff(ctx, for_)`가 오류를 `JobError("GPU 넘기기 실패: …")`로 바꾼다.

`GET /status`의 `gpu_proc`(`for`·`switching`·`error`)가 지금 GPU 프로세스와 넘기기 상태다. 서버는 `comfy_alive`를 따로 알리지만 런타임 생존 판정에는 쓰지 않는다(아래).

## 작업의 순서와 부르는 곳

고르기 → GPU 넘기기 → 갖추기 → 실행이다.

| 작업 | 넘기는 대상 |
|---|---|
| `gen.image`·`gen.ab` | `comfy` (`gen.run_image`·`run_ab`) |
| 세션 LLM `prompt.write` | `llm` (`prompt._run`) |
| `session.change_models` | LLM 묶음이 있을 때만 `llm` |
| `kiln.bake` | `kiln` (`kinds/kiln.py`의 `run`, 학습 자료를 올리기 전에) |
| 사용자의 **ComfyUI 열기**(직접 사용 표시) | `comfy` (`World.mark_direct_use`) |

### 직접 사용 표시와 넘기기

`mark_direct_use`(`server/world_maker/core.py`)는 표시와 소유 기록을 `admit` 안에서 하고 **GPU 응답은 잠금 밖에서** 기다린다(타임아웃 125초). 응답이 온 뒤 다시 `admit`을 잡고 요청 identity(`_direct_use_requests`)·세션 활성·표시·열린 종료를 재검증해, 그 사이 표시가 해제되거나 같은 시각에 재요청되거나 종료가 접수됐으면 옛 응답을 반영하지 않는다. 실패는 세션 기록의 `direct_use_error`로 남아 세션 카드에 보인다. 화면은 ComfyUI가 응답한 뒤에 연다. 켜기는 그 세션에 `running` 작업이 없을 때만 된다([[session-selection#직접 사용·유휴 종료]]). 이 잠금 경계의 사연은 [[session-runtime-review-lessons]]에 있다.

## 학습 프로세스

`kiln`으로 넘기면 서버 없이 사이드카가 "학습용으로 비워진" 상태(`gpu_proc.for == "kiln"`)가 된다. `POST /kiln/start {"job_id"}`(`kiln_start`)는 다른 GPU 프로세스가 살아 있으면 409, 넘기기가 `kiln`이 아니면 오류, 작업 폴더 `/content/kiln/<작업 id>/`에 `job.json`·`kiln_train.py`가 없으면 400이다. 시작하면 이전 `done.json`·`error.json`·`status.json`을 지우고 기본 Python으로 `kiln_train.py <job.json>`을 띄운다. `POST /kiln/stop`이 그 프로세스를 끝낸다. 학습 쪽 흐름은 [[kiln-bake-job]], 파일 구성은 [[kiln-colab-runtime]]이다.

## 런타임 생존은 사이드카로 본다

ComfyUI는 필요할 때만 뜨므로 ComfyUI 무응답은 런타임이 내려갔다는 뜻이 아니다. 사이드카는 커널 안에 있어 런타임이 있는 동안 응답한다. 그래서:

- `kinds/session.py`의 `run_stop`은 사이드카가 있으면 `status()`로 "연속 `GONE_AFTER`(3)번 무응답"을 판정하고, 사이드카 없는 세션만 `system_stats()`(ComfyUI)를 쓴다.
- `verify_billing`이 살아 있는 세션을 셀 때도 사이드카가 있으면 사이드카 응답(`probe` 결과의 `sidecar`)을, 없으면 `comfy`를 본다([[billing-runtime-holders]]).

## 확인하지 못한 것

실제 Colab에서 ComfyUI를 다시 띄우는 시간, 120초 기한이 충분한지, 학습 프로세스 종료 뒤 GPU 메모리가 즉시 돌아오는지는 이 위키가 관찰하지 못했다.
