---
description: 학습의 Colab 쪽 구성 — colab/kiln.json 프로필, 사이드카가 띄우는 학습 스크립트 kiln_train.py의 단계·산출물, PC 쪽 kiln/remote.py의 올리기·상태·회수(사이드카 HTTP)
---

# 학습의 Colab 쪽: 프로필, 학습 스크립트, remote

PC에서 세션 사이드카까지의 길이다. 학습은 별도 런타임을 만들지 않고 **맞는 세션의 사이드카**에서 돈다(`wm-kiln` 런타임, `colab` CLI 전송, 해제·요금 확인은 없어졌다). 단계 순서·재시도·재개 책임은 [[kiln-bake-job]]이 갖고, 여기 모듈들은 한 번의 호출만 한다. GPU를 학습으로 넘기는 규칙은 [[session-gpu-handoff]]에 있다.

## 프로필 (`colab/kiln.json`, `server/world_maker/kiln/profile.py`)

허용 모델, 기본 모델·GPU, 모델별 학습 설정 `{epochs, rank, alpha, lr, batch, grad_accum, max_seq}`와 이어 학습 한 회차 분량 `resume_epochs`(4, 측정 없는 시작값)의 **유일한 자리**다. 세션의 모델 묶음(`colab/models.json`, [[session-model-provisioning]])과는 별개 파일이다. 기본은 `Qwen/Qwen3-8B`·`A100`이며 `Qwen/Qwen2.5-7B-Instruct`와 `Qwen/Qwen3-14B`도 허용한다.
`profile.resolve(model, gpu, resume=False) -> (model, gpu, train)`은 생략값을 기본으로 채우고 목록 밖 모델이나 `colabcli.GPUS` 밖 GPU에 `ValueError`를 낸다.
`resume`이 참이면 `train.epochs`가 `resume_epochs`로 바뀐다. `train`에 `resume_epochs` 키는 없다([[kiln-resume-rounds]]).
`GET /kiln/profile`(`server/world_maker/app.py`)은 `{default_model, default_gpu, models, gpus}`를 주며 runtime 토큰은 `actor` 의존성에서 403이다.

## 런타임 안의 학습 (`colab/kiln_train.py`)

사이드카가 `POST /kiln/start`로 **기본 Python의 별도 프로세스**로 띄운다: `python kiln_train.py <작업 폴더>/job.json`(작업 폴더 `/content/kiln/<작업 id>/`가 작업 디렉터리, `colab/runtime.py`의 `kiln_start`). 그래서 `kiln_train.py`는 스크립트로 실행된다(`if __name__ == "__main__": main(sys.argv[1])`). 설계가 짚은 대로 세션 런타임의 커널은 `serve_forever`가 붙잡고 있어 별도 환경 없이 사이드카가 띄우는 편이 맞고, `unsloth`와 ComfyUI가 부딪힌다는 근거는 없다(둘은 따로 뜬 프로세스다. 실제 충돌 여부는 첫 학습에서 확인할 일이다).

PC가 올린 job JSON(`{dataset_version, model, gpu, train, canon, train_rows, eval, groups, scoring_groups_sha256, out}` + 이어 학습이면 `resume{path, sha256, bytes}`)을 읽어 무인으로 돈다. 한글 자료는 JSON으로
받으므로 파일은 ASCII다. `run(job, backend, out_dir)`은 예외를 밖으로 내지 않고 결과를 모두 파일로 남기며, 실제 라이브러리는 `UnslothBackend`
뒤에 있어 테스트가 가짜 backend로 PC에서 `run`을 돌린다(`tests/test_kiln_train.py`).

`status.json`의 `phase` 순서: `gpu` → (`resume`, 이어 학습만) → `install` → `load` → `baseline` → `train` → `eval` → `save`.

- `gpu`: 실제 GPU 이름에 요청 값이 대소문자 무시로 들어 있지 않으면 `error.json {phase: "gpu", gpu: <실제 이름>}`만 쓰고 끝낸다. 설치·로드는 부르지 않는다. 세션은 앱이 GPU로 골라 이미 맞춰 두므로 이것은 마지막 안전장치다. 예전에는 서버가 이 `gpu` 오류를 "GPU를 못 잡음"으로 보고 런타임을 다시 잡았으나(`World.gpu_retries`), 지금은 다시 잡을 런타임이 없으므로 다른 오류와 같은 실패다.
- `install`: 기본 Python에 `unsloth`가 없으면 `pip install -q unsloth`(가져올 수 있으면 건너뜀, `UnslothBackend.install`).
- `resume`(이어 학습만): 올린 `resume.tar`의 크기·SHA-256과 tar 멤버 경로를 확인하고 푼다. 어긋나면 `error.json {phase: "resume"}`만 쓰고 설치·로드를 하지 않는다([[kiln-resume-rounds]]).
- `baseline`: 학습 전 모델에 정본을 system으로 주고 평가 문항에 답하게 한다. `eval`: 학습 뒤 system 없이 같은 문항에 답한다(이름만으로 정본이 나오는지 보려는 것).
- 점수는 올린 `kiln_scoring` 모듈로 계산한다. `save`는 어댑터 폴더를 `adapter.tar` 하나로 묶는다.
- 산출(`out`): `status.json`, `results.json`(`{kiln_run: 헤더, items}`, 헤더에 `resume_sha256`이 있고 첫 회차는 `null`), `adapter.tar`, 마지막에 `done.json {files: {이름: {sha256, bytes}}}`. 실패하면
  `error.json {phase, error}`만 남기고 `done.json`은 쓰지 않는다. `done.json`이 성공의 유일한 표지다. 작업마다 폴더가 따로이고 `kiln_start`가 시작 때 이전 표지를 지운다.

## 사이드카의 학습 상태 (`colab/runtime.py`)

`GET /status`의 `kiln`은 `{job_id, running, exit_code, result}`다. `result`는 **프로세스가 끝난 뒤** 그 작업 폴더의 `done.json`·`error.json` 가운데 있는 것(`{"done": …}` 또는 `{"error": …}`), 둘 다 없으면 `null`이다. 읽을 수 없는 JSON은 `{"error": {"error": "결과 읽기 실패: …"}}`다. 이전의 `kiln/remote.state`는 내려받기 실패를 건너뛰어 `{}`가 되었고 출력 폴더가 하나라 같은 세션의 두 회차가 섞였다. 지금은 결과를 **사이드카가 그 작업 폴더에 있다고 알린 것만** 읽는다.

## PC 쪽 구동 (`server/world_maker/kiln/remote.py`)

호출자(`kinds/kiln.py`)가 `SidecarClient`와 취소·종료 판정 `check`를 넘기므로 테스트가 가짜 사이드카를 끼운다(`tests/test_kiln_remote.py`).

| 함수 | 하는 일 |
|---|---|
| `work_dir(job_id)` | 작업 폴더 경로 `/content/kiln/<작업 id>` |
| `start(sidecar, job_id, job_bytes, check, adapter=None)` | `colab/kiln_train.py`·`server/world_maker/kiln/scoring.py`(→ `kiln_scoring.py`)·`job.json`(이어 학습이면 `resume.tar`도)을 `PUT /files/kiln/<작업 id>/<이름>`으로 올린다. 올리기 전 로컬 SHA-256을 계산해 `X-Sha256`로 보내고 사이드카가 계산한 값과 대조한다(LoKr 올리기와 같은 규칙). 어긋나면 `RuntimeError`. 마지막에 `POST /kiln/start` |
| `state(sidecar, job_id)` | `status()["kiln"]`을 읽고 `job_id`가 이 작업이 아니거나 `running`·`result` 모양이 틀리면 `RuntimeError`("다른 작업의 결과를 이 작업의 완료로 해석하지 않는다") |
| `collect(sidecar, job_id, done, dest_dir, check)` | `done.files`가 `results.json`·`adapter.tar` 둘이고 크기·SHA-256 형식이 맞는지 보고, 각각 `GET /files/kiln/<작업 id>/<이름>`으로 받아 바이트 수·SHA-256을 대조한다. 불일치·실패는 `RuntimeError` |

사이드카 쪽 파일 길은 `colab/runtime.py`의 `_file`·`do_PUT`·`do_GET`이고 뿌리는 `kiln`(`/content/kiln`)이다. 요청마다 다른 임시 이름(`.part`)에 쓰고 SHA-256·길이가 맞을 때만 최종 이름으로 바꾼다. `GET /files/sha256`의 뿌리에도 `kiln`이 있다. 업로드·다운로드는 진행 중에도 `check`(취소·서버 종료)를 0.05초 간격으로 본다([[session-runtime-review-lessons]]).

지킬 것: `exec` 종료 코드가 아니라 사이드카가 알린 **프로세스 종료와 작업 폴더의 결과 파일**로 성공을 판단한다. 큰 어댑터 회수는 `download_kiln`의 600초 기한과 `MAX_FILE_BYTES` 상한 안에서 한다.

## 확인하지 못한 것

실제 `unsloth`가 지원 모델을 4bit로 여는지, 지원 모델가 이 설정으로 A100에 들어가는지, 큰 어댑터를 사이드카로 올리고 내려받는 일이 온전한지는 실행으로 확인되지 않았다.
이어 학습(`PeftModel.from_pretrained(…, is_trainable=True)`)도 실제 라이브러리에서 돌려 본 기록이 없다.
`UnslothBackend`의 값(LoRA 대상 모듈, `max_new_tokens=256`, 시드 3407 등)은 파일럿 노트북을 옮긴 것이다. 학습 기반 모델(Hugging Face 캐시)과 모델 파일이 디스크에 함께 들어가는지도 착륙 뒤 확인 대상이다.
