---
description: 세션용 Colab 런타임(colab/runtime.py 사이드카)을 띄우는 두 길 — Colab CLI와 수동 노트북 — 사이드카가 하는 일과 등록 본문, 노트북을 저장소에 두지 않고 world-maker notebook으로 만드는 결정
---

# 세션 런타임과 노트북 (저장소에 없는 생성물)

세션은 **GPU 런타임 하나**다. 예전의 빌드(ComfyUI 버전·모델 목록·`require_gpu`를 담은 빌드별 JSON 파일과 그 폴더)는 없어졌고, 런타임 바탕은 고정이다: ComfyUI 최신(`install_comfyui`, 실행 인자 없음)과 VideoHelperSuite. 시작 때 모델·LLM을 받지 않는다. 모델은 작업이 필요할 때 사이드카로 받고([[session-model-provisioning]]), GPU 프로세스는 요청 때 넘긴다([[session-gpu-handoff]]). 학습의 Colab 쪽(`colab/kiln.json`, `colab/kiln_train.py`)은 별개 파일이며 [[kiln-colab-runtime]]이 다룬다. 이 페이지는 런타임 코드 `colab/runtime.py`의 책임과, **노트북이 저장소 상태가 아니라는 결정**을 설명한다.

## `colab/runtime.py`가 하는 일

`up(gpu, name)`이 준비하고 `serve_forever()`가 커널을 붙잡는다.

1. `check_gpu(gpu)`: `nvidia-smi` 이름에 요청 GPU가 대소문자 무시로 들어 있어야 한다(아니면 실패). 앱의 세션 고르기도 같은 규칙으로 맞춘다([[session-selection]]).
2. `start_tailscale`: 런타임 이름(`name`)을 tailnet 호스트 이름으로 쓴다.
3. `install_comfyui`, 사이드카 토큰(`sidecar_token`)과 사이드카 서버 시작(`start_sidecar`, 포트 8189, ComfyUI 포트 8188, Ollama 포트 11434).
4. 등록: 앱에 `POST /sessions`로 `{name, comfy_url, sidecar_url, sidecar_token, gpu}`를 보낸다(`gpu`는 `nvidia-smi`가 읽은 이름). 앱 주소·런타임 토큰이 없으면 JSON을 출력해 사람이 붙여 넣게 한다.

모델 받기·GPU 넘기기·학습 시작·파일 올리기와 내려받기(`/files/loras`, `/files/kiln`), `/status`, `/shutdown`은 모두 사이드카 `SidecarHandler`의 몫이다. ComfyUI는 시작 때 뜨지 않고 `POST /gpu`로 처음 요청받을 때 뜬다. `run()`은 준비가 실패하면 과금이 남지 않게 `unassign()`으로 런타임을 스스로 해제하며, 앱이 `mark`를 넘겼으면 해제 전에 `[wm-failed <mark>]` 줄을 찍는다([[session-start-delivery]]).

## 결정: 노트북은 추적하지 않고 필요할 때 만든다

- 저장소의 colab 폴더에는 노트북 파일이 없다. `.gitignore`가 이름이 world_maker_runtime으로 시작하는 노트북 파일(`.ipynb`)을 무시한다.
- 노트북이 필요하면 `world-maker notebook`(`server/world_maker/cli.py`의 `cmd_notebook`)이 colab 폴더에 노트북 파일 **하나**(`world_maker_runtime.ipynb`)를 만든다. 빌드마다 노트북이 있던 시절의 `--build`는 없다. 내용은 그때의 `colab/runtime.py` 그대로다(`server/world_maker/notebook.py`의 `build_notebook`: 안내, `%%writefile /content/wm_runtime.py` 셀에 `colab/runtime.py` 본문, 설정(`GPU = 'A100'`, `HOSTNAME = 'wm-colab'`), 준비 `wm.up(gpu=GPU, name=HOSTNAME)`, 대기 안내, 대기 `wm.serve_forever()`; `metadata.colab.gpuType`은 `A100`).
- 이유: 예전에는 생성물을 추적하고 테스트가 "저장본 = 지금 생성한 것"을 요구해서, `colab/runtime.py`를 고칠 때마다 사람이 재생성·commit을 해야 했고 한 번 잊으면 gate가 막혔다. 사용자가 "저장소에서 빼기"를 골랐다. 원본을 고친 뒤 노트북을 다시 만들 일도, 노트북이 어긋났다고 gate가 실패할 일도 없다.
- 대가: Colab의 "GitHub에서 열기"로는 노트북을 열 수 없고 명령으로 만든 파일을 Colab에 올려 연다(`docs/colab.md`, `README.md`).
- 같은 커널에서 설정 셀을 다시 돌려도 이미 올라 있는 `wm_runtime` 모듈(사이드카·GPU 프로세스 기록의 소유자)을 다시 로드하지 않는다. 설정 셀은 `import wm_runtime as wm`만 한다(`tests/test_misc.py`의 `test_render_notebook`이 두 번 실행해 같은 모듈임을 본다).

## 두 가지 시작 길

| 길 | 쓰는 것 | 노트북 파일 |
|---|---|---|
| 앱의 `session.start` 작업, 터미널 `world-maker colab up [--gpu G]`(서버에 `session.start`를 접수) | `server/world_maker/colabcli.py`: `colab new --gpu <GPU>` → `colab/runtime.py`·비밀값 파일 업로드 → `colab exec`로 `wm.run(gpu, name, mark)` | 읽지 않는다 |
| 수동(Colab 웹) | `world-maker notebook`이 만든 노트북을 올려 [모두 실행] | 필요 |

- 앞의 길은 `colabcli.upload`가 `colab/runtime.py`를 `/content/wm_runtime.py`로 올리고(비밀값 파일 `wm_env.json`도 함께), `colabcli.exec_argv`가 커널 스크립트(`exec_script(gpu, name, mark)`)를 만든다. 앱의 `session.start`는 GPU를 못 받으면 설정한 간격으로 한도 없이 다시 잡고([[session-start-gpu-retry]]), 스크립트가 런타임에서 돌기 시작했는지를 표식 파일로 확인하고 못 하면 같은 런타임에 `exec_argv`만 다시 불러 보낸다([[session-start-delivery]]). 런타임 이름은 시작 작업마다 `wm-<작업 id>`이고 등록 판정은 `host`가 그 이름인지로 한다([[session-selection#세션 시작의 이름과 등록]]).
- 노트북 경로의 세션도 사이드카를 가지므로 모델 받기·GPU 넘기기·학습이 같은 방식으로 된다. 노트북 경로에는 `run()`의 자동 해제 안전장치가 없다(지켜보는 화면이 있다고 보기 때문이다. `colab/runtime.py`의 `up`·`serve_forever` 직접 호출).
- 세션 종료·요금 확인은 길과 무관하게 같다([[billing-runtime-holders]], [[job-model-and-lanes]]의 `provision`·`control` 줄). 런타임이 살아 있는지는 ComfyUI가 아니라 사이드카 응답으로 본다([[session-gpu-handoff]]).

## 테스트가 보는 것 (`tests/test_misc.py`)

- `test_render_notebook`: 저장된 파일을 읽지 않고 `render_notebook()` 결과가 JSON이고, 둘째 셀이 `%%writefile /content/wm_runtime.py`로 시작해 `colab/runtime.py` 본문으로 끝나며, `gpuType`이 `A100`이고 준비 셀이 `wm.up(gpu=GPU, name=HOSTNAME)`을 부르고, 설정 셀을 두 번 실행해도 모듈이 그대로임을 본다.
- `test_notebook_single_name`: 노트북 이름은 `world_maker_runtime.ipynb` 하나다.
- 추적하지 않는 로컬 생성 파일은 저장소 상태가 아니므로 테스트가 보지 않는다.

이 위키를 쓰며 테스트를 실행하지 않았다.

## 확인하지 못한 것

실제 Colab에서 빌드 없이 시작한 런타임이 ComfyUI를 처음 `POST /gpu` 요청 때 띄우는 데 걸리는 시간은 관찰하지 못했다. 착륙 뒤 확인 계획(노트북이 `git status`에 나타나지 않는지)도 실행하지 않았다.
