---
description: session.start가 준비 스크립트를 런타임에 보내고 닿음을 표식 파일로 확인하며, 닿지 못하면 같은 런타임에 최대 3번 다시 보내는 규칙과 그 근거
---

# 세션 시작의 전달 확인과 다시 보내기

`session.start`(`server/world_maker/kinds/session.py`의 `run_start`)는 `colab exec`로 준비 스크립트를 런타임 커널에 보낸다. 이 페이지는 그 스크립트가 **런타임에서 돌기 시작했는지**를 어떻게 알고, 모르면 어떻게 하는지 설명한다. 화면에 보이는 단계 기록(`start_stage`)은 [[session-start-stages]]에 있다. 큰 흐름(`colab new` → 업로드 → exec)과 두 시작 길은 [[colab-session-runtime-and-notebooks]], 작업 줄·kind 등록은 [[job-model-and-lanes]], 런타임 소유 표시는 [[billing-runtime-holders]]에 있다.

## 왜 exec 프로세스를 믿지 않나

예전 가정은 "exec가 붙어 있으면 커널의 코드가 돌고, exec가 끝나면 코드도 끝났다"였다. 이 가정이 깨졌다는 것이 이 설계의 출발이다(설계 자료 기준).

- 설계가 인용한 2026-11-14 멈춤 세 번의 런타임 로그에서 같은 원인이 확인됐다고 설계는 적는다. CLI(`colab exec`, google-colab-cli 0.7.5)가 사용자 코드보다 먼저 보내는 한 줄에서 `Connection was lost.`가 났다. 커널 웹소켓이 `REQUEST_TIMEOUT`(기본 10초) 안에 열리지 않았는데, CLI는 열렸는지 확인하지 않고 첫 요청을 보냈다. 스크립트는 가지 않았고 exec 프로세스는 연결 스레드가 남아 끝나지 않았다. 이 로그와 `colab.log` 발췌는 저장소가 아닌 설계 자료의 근거이며 이 위키 작성 때 다시 확인하지 않았다.
- 반대로 연결이 끊겨 exec가 끝나도 커널의 스크립트는 계속 돌 수 있다(`server/world_maker/colabcli.py` 머리말).

그래서 판정에는 "있으면 그 일이 일어났다"가 구조로 보장되는 신호만 쓴다. 없음은 판정하지 않고 기한이 정한다. 런타임이 내려갔는지를 계정 할당 목록이나 조회 실패 횟수로 추정하는 방식은 쓰지 않는다(이름이 로컬 상태로 붙어 빠진 이름이 할당 없음을 뜻하지 않고, 불완전한 출력에서 상태를 추정했던 검토 지적이 있었다).

## 세 가지 신호

| 신호 | 누가 만드나 | 뜻 |
|---|---|---|
| 표식 파일 `wm_delivered/<전달 이름>` | `colabcli.exec_script`가 만드는 커널 스크립트가 맨 앞에서 | 그 스크립트가 커널에서 돌기 시작함("닿았다") |
| 세션 등록 | `colab/runtime.py`의 `up` | 성공 |
| 실패 줄 `[wm-failed <전달 이름>]` | `colab/runtime.py`의 `run`이 준비 실패 때 `unassign()` 전에 | 이 전달의 준비가 실패해 런타임이 스스로 내려감 |

- 전달 이름은 `colabcli.delivery_mark()`(`secrets.token_hex(16)`)로 전달마다 새로 만든다. 그래서 이전 실행이나 다른 작업이 남긴 표식·실패 줄과 섞이지 않는다.
- `exec_script(gpu, name, mark)`는 `WM_ROOT`(없으면 `/content`, `colab/runtime.py`의 `ROOT`와 같은 규칙) 아래 `wm_delivered/<mark>`를 만든 **뒤에야** `wm_env.json`을 읽고 `wm_runtime`을 가져온다. 비밀값은 스크립트에 넣지 않는다. 스크립트는 ASCII만 쓴다(CLI가 로컬 인코딩으로 읽기 때문).
- 실패 줄의 모양은 `colabcli.failure_line(mark)` 하나가 만든다. `colab/runtime.py`는 서버 모듈을 가져올 수 없어 같은 문자열 `[wm-failed {mark}]`을 직접 쓰고, `tests/test_misc.py`의 `test_runtime_run_failure_signals_before_unassign`이 둘이 같은지 본다. `run(gpu, name, mark=None)`은 `mark` 없이 부르면 실패 줄을 찍지 않는다(노트북 경로는 `up`·`serve_forever`를 직접 부르므로 영향이 없다).
- 실패 줄이 **없는** 것은 아무것도 뜻하지 않는다(출력이 끊겼을 수 있다). 이때는 아래 `start_timeout`이 끝낸다. 이름 없는 "준비 실패" 줄이나 CLI의 글(`Connection was lost`)은 실패 신호가 아니다.

## 한 번의 대기 확인 순서

`run_start`의 대기 루프(`registered is None` 동안)는 매번 다음 순서로 본다.

1. 닿기 전이면 조회: `colabcli.delivered(cfg, name, marks, run, timeout)`이 `colab ls -s <런타임> /content/wm_delivered`를 `World.deliver_query_timeout`(15초) 상한으로 실행한다. 종료 코드 0이고 출력 줄 가운데 이 작업이 보낸 이름(`marks`)이 하나라도 있으면 닿은 것이다. 앞서 보낸 전달이 늦게 돌아도 닿은 것이다. 그 밖(0이 아님·이름 없음)은 "아직 모름"이며 다음 확인에서 다시 묻는다. 조회는 작업 로그에 줄을 남기지 않는다.
2. `ctx.check_cancel()` — 취소.
3. 등록 판정: `host`가 이 작업의 런타임 이름(`wm-<시작 작업 id>`, [[session-selection#세션 시작의 이름과 등록]])인 활성 세션이 있으면 성공(`colab_runtime=False`). 다른 세션이 먼저 등록돼도 자기 등록으로 집지 않는다([[session-start-gpu-retry]]).
4. `world.events.closed` — 서버 종료로 실패.
5. 런타임 로그(`<데이터 디렉터리>/colab-cli/<런타임 이름>.log`)에 보낸 이름의 실패 줄이 있으면 실패("런타임 준비 실패").
6. 다시 보내기·기한 판단.

조회가 최대 15초 걸리므로 그동안 들어온 취소·등록이 실패나 다시 보내기보다 먼저 처리된다. 취소와 서버 종료는 조회 한 번만큼 늦게 알 수 있다.

## 다시 보내기와 기한

| 상황 | 동작 |
|---|---|
| 닿기 전, exec 프로세스가 끝났거나 `World.deliver_timeout`(45초, exec마다 새로 셈)이 지남 | 남았으면 앞의 exec를 끝내고 앞 스크립트 파일을 지운 뒤 **같은 런타임에** 새 이름으로 다시 보냄. 작업 로그에 "준비 스크립트 다시 보냄 n/3" 한 줄 |
| 다시 보내기 `World.start_resends`(3)번을 다 쓰고도 닿지 않음 | `JobError`("준비 스크립트가 런타임에서 돌기 시작한 것을 확인하지 못했습니다 (n번 보냄)") → 바깥 `except`가 런타임 해제를 시도 |
| 닿음 | 그때부터 `World.start_timeout`(1800초) 동안 등록을 기다림. 이후 다시 보내지 않음. 닿기 전 간격은 `deliver_poll`(5초), 닿은 뒤는 `poll_interval` |
| 닿은 뒤 exec 프로세스가 끝남 | 신호가 아님. 등록·실패 줄·기한만 본다 |

- 새 런타임을 잡지 않는다. 한 번 잡은 런타임에서 `colab new`와 업로드는 한 번이고(잡기 자체의 되풀이는 [[session-start-gpu-retry]]) `colabcli.exec_argv`만 다시 부른다(`colabcli.prepare`를 `upload`와 `exec_argv`로 나눈 이유).
- 앱은 CLI를 띄울 때 환경 변수 `REQUEST_TIMEOUT=30`을 준다(`colabcli.ENV`, `spawn`·`run_captured`·`_run`이 같이 사용). 멈춤을 직접 줄이는 값이고 다시 보내기는 그보다 더 늦은 경우를 위한 것이다. 학습은 이제 CLI를 부르지 않고 사이드카 HTTP로 전송하므로([[kiln-colab-runtime]]) 이 값은 세션 시작의 CLI 호출에만 쓴다.
- 기한 값(45·5·15초, 3번)은 설계가 정한 시작값이며 `World` 필드(`server/world_maker/core.py`)에서 바꾼다.
- 어떤 끝에서든 살아 있는 exec는 끝내고 남은 스크립트 파일을 지운다(`cleanup_exec`, 바깥 `except`와 `finally`).
- 서버가 다시 떠 `phase`가 `waiting`이면 재개 갈래는 그대로다. 새 런타임·업로드·exec·조회 없이 `host`가 런타임 이름인 등록만 기다린다. 전달 이름과 횟수는 `checkpoint`에 기록하지 않으므로 이 경우 닿음 확인 없이 곧바로 `start_timeout`을 센다(`reached = not marks`).

## 같은 런타임에 다시 보내도 되는 이유

설계의 논거(코드 확인 범위는 `runtime.py` 머리말의 "다시 실행해도 된 단계는 건너뛴다" 수준)는 다음과 같다. 다시 보내는 것은 닿음을 확인하지 못한 때뿐이고, 앞의 스크립트가 늦게 돌면 그 표식이 보여 더 보내지 않는다. 둘 다 커널에 닿더라도 커널은 요청을 차례로 돌리고, 앞의 것은 `serve_forever`로 끝나지 않거나 실패하면 `unassign()`으로 런타임을 내리므로 뒤의 것은 보통 돌지 않는다. 돌더라도 `up`의 단계가 다시 실행해도 되게 쓰여 있고 같은 런타임의 재등록은 주소·토큰이 같은 활성 세션의 갱신이다. 그래서 중복 실행을 막는 별도 장치는 없다.

## 하지 않는 것

- 전달 확인 뒤의 실패(다시 보내기 소진, 실패 줄, 등록 기한)에서는 새 런타임을 잡지 않고 해제하고 실패한다. 실패한 `session.start`를 자동으로 다시 접수하지도 않는다. 다시 잡는 것은 `colab new` 자체가 실패했을 때뿐이며 그 규칙은 [[session-start-gpu-retry]]에 있다.
- 사람이 터미널에서 하는 `world-maker colab up`(`colabcli.up`)은 런타임을 직접 만들지 않고 떠 있는 서버에 `session.start`를 접수해 그 로그를 보여 준다. 그래서 위의 표식 확인과 다시 보내기를 앱의 시작 작업과 똑같이 탄다([[session-selection]]).
- exec 출력의 유무로 판정하지 않는다.

## 로그 길이와 `run_captured`

`colabcli.run_captured(argv, timeout=600)`는 이제 출력 **전체**를 돌려주고 상한을 인자로 받는다. 판정(`delivered`)에 잘린 출력을 쓰면 이름이 앞쪽에 있을 때 놓치기 때문이다. 작업 로그에 남기는 곳(`run_start`의 `run`)이 끝 2000자로 자른다.

## 테스트와 확인하지 못한 것

`tests/test_colabcli.py`의 `test_exec_script_marks_before_secrets_and_runtime`, `test_session_start_resends_on_same_runtime`, `test_session_start_exhausts_deliveries`, `test_session_start_accepts_late_delivery_with_fresh_deadline`, `test_session_start_ignores_exec_exit_after_delivery`, `test_session_start_only_matching_runtime_failure_is_a_signal`, `test_session_start_observes_events_before_resend_or_failure`가 위 규칙을 본다(가짜 exec가 생성된 스크립트를 실제로 실행). `tests/test_billing_runtimes.py`의 `test_start_marks_runtime_until_registered`는 등록 없이 exec가 끝나는 경우의 다시 보내기를 거친다. 이 위키를 쓰면서 테스트를 실행하지는 않았다.

다시 보내기의 실제 효과는 착륙 뒤 작업 로그의 "다시 보냄" 줄 수와 CLI의 `colab.log` 연결 시간으로 볼 계획이며 아직 하지 않았다(`spec/api.md`의 미확인 목록).
