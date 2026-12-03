---
description: 세션이 모델을 시작 때 받지 않고 작업이 필요할 때 갖추는 구조 — colab/models.json 묶음, 사이드카 받기 요청(교체), 있음·실패 판정, 지우기, 누가 무엇을 갖추나, session.change_models
---

# 모델 갖추기: 묶음 목록, 받기 요청, 바꾸기

세션은 GPU 런타임 하나이고 모델은 **작업이 필요할 때** 받는다. 예전에는 빌드(빌드별 JSON 프로필)가 시작 때 모델과 LLM을 받았고, 세션에 없는 모델은 작업이 `models_pending`을 기다리거나 실행 중 실패했다. 그 빌드·`models_pending`·`session.add_models`는 모두 없어졌다. 이 페이지는 모델 쪽 계약을 설명한다. GPU 프로세스를 넘기는 쪽은 [[session-gpu-handoff]], 세션 고르기와 상한은 [[session-selection]], 런타임을 여는 흐름은 [[colab-session-runtime-and-notebooks]]에 있다.

## 목록 하나: `colab/models.json`

- 형식: 묶음 이름 → `{"files": [{dest, url, sha256?, auth?, drive?}], "llm"?: "<Ollama 모델>"}`. `dest`는 ComfyUI의 models 폴더 아래 경로다. 지금 묶음은 `krea`, `h3-image`, `h3-video`, `wan-video`, `smoke`, `qwen-llm`(파일 없이 `llm`만)이다.
- 같은 `dest`는 같은 항목이다. `h3-image`와 `h3-video`가 같은 Qwen3-VL-32B 인코더를 가리키는 것이 그 경우다. `krea`의 `drive`는 Drive에 둔 사본 이름이다.
- 읽는 곳은 `server/world_maker/colabcli.py`의 `load_models()`(전체)와 `bundle_models(bundles)`(고른 묶음을 항목 목록으로 풀되 같은 `dest`는 하나, LLM은 `{"llm": 모델}` 항목). 모르는 묶음은 `ValueError`다.
- `GET /models`(`server/world_maker/app.py`)는 `{"gpus", "bundles"}`를 돌려준다. 제어판 생성 폼의 모델 선택지와 세션 카드의 "있는 묶음"이 이것을 읽는다(`web/src/pages/sessions/useSessions.ts`의 `models`, `web/src/pages/sessions/types.ts`의 `bundleStatus`).
- 하지 않은 것: 목록에 PC에서 올리는 LoKr(`krea2_GPT2_lokr`) 넣기, 빌드별 `--lowvram` 같은 실행 인자(사용자 결정으로 없앴다).

## 사이드카의 받기 요청은 "전체 목록 교체"다

`colab/runtime.py`의 `replace_models(models)`(HTTP `POST /models/fetch {"models": [...]}`, `server/world_maker/remote.py`의 `SidecarClient.fetch_models`)가 받을 목록을 **바꾼다**.

- 항목은 파일 항목(`dest`·`url` 필수, `sha256`은 64자리 소문자 hex, `.part`·`.aria2`로 끝나는 이름과 모델 폴더 밖 경로는 거절)이나 `{"llm"}`이다. 모양이 틀리면 400이다.
- 요청에 있는 것: 이미 있으면 받지 않고, 받는 중이면 이어 받고(`aria2c -c`, `.part`), 없는 것만 받는다. 요청에 없어진 받기는 멈춘다. 새 요청은 전에 실패한 항목도 다시 시도한다.
- 요청한 모든 항목의 "마지막으로 쓰인 때"(`_managed`)를 지금으로 적는다. 그래서 **이미 있는 항목까지 포함한 전체 목록**을 보내야 한다. 빠뜨리면 방금 쓴 파일이 지우기 후보가 된다.
- 이전의 `409`(받기 중이면 거절)는 없다. 깨진 가정은 "받기 요청은 하나씩 따로"였다. 한 줄에서 차례로 일하므로 지금 차례의 작업이 런타임이 가질 것을 정하는 주인이고, 재개도 같은 목록을 보내 이어 받는다.
- 파일 받기: Drive 항목이 있으면 먼저 복사하고(`_drive_source`), 없거나 `sha256`이 다르면 버리고 `url`로 받는다(`aria2c`, `HF_TOKEN`은 `auth: "hf"`일 때). 받기와 복사는 모두 `.part`에 쓰고 `sha256`(있으면)을 맞춘 뒤에만 `os.replace`로 최종 이름이 된다. 목록이 바뀐 뒤 늦게 끝난 전송은 최종 이름을 게시하지 못한다(`_fetch_file` 끝의 `_desired` 대조).
- `GET /status`(`status()`)는 `models`(최종 파일의 `dest`, `.part` 제외), `fetching`, `fetch_errors`, `llms`(Ollama 목록)를 준다. `SidecarClient.status`가 이 필드만 타입을 맞춰 넘긴다.

### 있음과 실패의 판정

- 있음: 최종 이름의 파일이 있다. LLM은 Ollama 모델 목록에 있다. 서버가 꺼져 있어도 마지막으로 확인한 설치 목록(`_known_llms`)을 쓰므로 GPU를 넘겨도 모델 존재가 지워지거나 다시 받기가 일어나지 않는다.
- 실패: 런타임이 그 항목에 남긴 오류(`fetch_errors`). 둘 다 없이 `MODEL_TIMEOUT`(3600초)가 지나면 남은 항목을 적어 실패한다(`server/world_maker/kinds/gen.py`의 `ensure_models`).
- 이유: "있으면 그 일이 일어났다"가 보장되는 신호만 판정에 쓰고 없음은 기한이 정한다는 같은 원칙이다([[session-start-delivery]]). `.part`를 바로 최종 이름으로 두면 다 받지 못한 파일을 있는 것으로 본다.
- ComfyUI는 모델 폴더의 수정 시각이 바뀌면 목록을 다시 읽으므로, 폴더 안에서 이름을 바꾸는 받기에는 예전의 인식 확인(`_unrecognized`, 30초 대기)이 필요 없다(설계 근거는 공개 소스 `folder_paths.py` 설명이고 이 위키가 소스를 다시 확인하지 않았다).

### 지우기는 자리가 모자랄 때만

`_space(size, cancel)`은 받기 전에 크기를 알 수 있을 때(HTTP `Content-Length`, Drive 파일 크기, 이미 받은 `.part`는 뺀 값) 남은 자리와 비교한다. 모자라면 **런타임이 받은** 모델 파일 가운데 이번 요청에 없는 것을 마지막 사용이 오래된 순서로 지운다. 그래도 모자라면 그 항목만 "디스크 부족: 필요 X GB, 남은 Y GB"로 실패한다. 크기를 모르면 지우지 않는다. 지우지 않는 것: 이번 요청 파일, PC에서 올린 LoKr, LLM, 학습 자료. 첫 학습의 Hugging Face 캐시와 모델 파일이 디스크에 함께 들어가는지는 확인된 적이 없다(아래).

## 누가 무엇을 갖추나

작업은 자기에게 필요한 **전체** 항목을 보내고 `ensure_models`로 다 있을 때까지 기다린다. 같은 배치를 다시 돌리면 요청은 가지만 받는 것은 없다.

| 작업 | 갖추는 항목 | 근거 |
|---|---|---|
| `gen.image`·`gen.ab` | 렌더한 그래프(A/B는 모든 팔)의 문자열 값 가운데 목록 파일 이름(`dest`에서 첫 폴더 이름을 뺀 이름)과 같은 것 | `kinds/gen.py`의 `graph_models(plan)` |
| `prompt.write`(세션 LLM) | `prompts/models.json`의 세션 모델이 가리키는 묶음의 LLM(`"bundle": "qwen-llm"`) | `kinds/prompt.py`의 `_run` |
| `session.change_models {session_id, bundles}` | 고른 묶음의 파일과 LLM | `kinds/session.py`의 `run_change_models` |
| `kiln.bake` | 없음. `kiln_train.py`가 기본 Python에 `unsloth`를 설치하고(가져올 수 있으면 건너뜀) 기반 모델을 받는다. 별도 환경 없음 | [[kiln-colab-runtime]] |

- `lora` 파라미터 값은 PC 파일이라 `gen._prepare_inputs`가 올린다. **모델 파일 하나는 한 길로만 쓴다**: `lora` 값이 목록의 loras 폴더 파일 이름과 같으면 `gen._resolve`가 접수를 거절한다.
- 작업은 성공하지 못하고 끝나면(실패·취소 모두) `stop_fetch`로 **빈 목록**을 보내 받기를 멈춘다. `gen.run_image`·`run_ab`, `prompt.run`(세션 LLM), `run_change_models`가 같은 방식이다. `run_change_models`는 목록 구성·GPU 넘기기·갖추기·반환 전체를 한 경계로 감싼다. 재개 직후 취소되거나 GPU 넘기기가 실패해도 이전 실행이 남긴 받기가 끝난다([[session-runtime-review-lessons]]).
- 순서는 고르기 → GPU 넘기기 → 갖추기 → 실행이다. Ollama 서버는 넘기기로만 뜨므로 LLM 항목은 LLM으로 넘긴 뒤 갖춘다(`change_models`도 LLM 묶음이 있을 때만 `handoff(ctx, "llm")`). 파일 받기는 GPU를 쓰지 않아 넘기기가 없다.

## `session.change_models`

`user`·`agent`가 게이트 없이 접수한다(`kinds/__init__.py`, 줄은 `gen`). `session_id`와 `bundles`(묶음 이름 목록)가 필요하고 모르는 묶음은 접수 때 거절한다(`validate_change_models`). 제어판 세션 카드의 **모델 바꾸기** 버튼(`web/src/pages/sessions/ChangeModels.tsx`, [[sessions-menu-ui]])이 묶음을 골라 접수한다. `session.add_models`를 대신하며 빌드 단위가 아니라 묶음 단위다.

## 확인하지 못한 것

설계는 착륙 뒤 확인으로 남겼고 이 위키는 실행해 관찰하지 못했다: h3-image가 `--lowvram` 없이 도는지, 첫 학습에서 `unsloth`와 ComfyUI가 부딪히지 않는지, 학습 기반 모델과 모델 파일이 디스크에 함께 들어가는지. 자동 테스트는 `tests/fakes.py`와 `tests/test_misc.py`의 실제 `colab/runtime.py` 대역으로 받기·지우기·갖추기를 본다(이 위키를 쓰며 테스트를 실행하지 않았다).
