---
description: session.start가 GPU를 못 받으면(colab new 실패) 한도 없이 다시 잡는 규칙, 런타임 소유 표시 두 개의 일치, 재개, 간격 설정(GET·PUT /settings, settings.json, 화면 칸)
---

# 세션 시작의 GPU 다시 잡기와 간격 설정

`session.start`(`server/world_maker/kinds/session.py`의 `run_start`)는 `colab new`가 실패하면 작업을 실패시키지 않고 설정한 간격을 기다려 다시 잡는다. 이 페이지는 그 되풀이의 규칙과 이유, 간격을 바꾸는 설정 경로를 설명한다. 준비 스크립트의 전달 확인과 다시 보내기는 [[session-start-delivery]], 런타임 이름·등록 판정은 [[session-selection]], 런타임 소유 표시를 세는 쪽은 [[billing-runtime-holders]]에 있다.

## 결정의 이유

- 근거(설계 자료 기준): GPU 할당 거절로 `session.start`가 실패하면 사람이나 에이전트가 같은 시작을 다시 접수하곤 했다. 서버가 그 다시 접수를 대신한다. 할당이 거절된 `colab new`는 CLI의 로컬 세션 상태를 쓰지 않고 끝나 해제할 런타임이 없고 CU가 들지 않는다는 것이 사용자 결정의 전제다("실행을 명령해놨는데 GPU를 받지 못해서 자동으로 멈췄다"가 더 나쁜 결과). 이 전제와 작업 기록 집계는 설계 자료의 설명이며 이 위키 작성 때 CLI 소스를 다시 확인하지 않았다.
- 그래서 횟수 한도가 없다. 끝나는 길은 성공·취소·서버 종료뿐이다. 다른 `session.start`는 열린 시작 작업이 하나라는 접수 규칙(`validate_start`) 때문에 기다리는 동안에도 거절되므로, 다른 GPU를 바로 띄우려면 이 작업을 취소한다.
- 해제 결과로 다시 잡을지를 정하지 않는다. `colab stop` 결과로는 런타임이 있었는지 알 수 없다([[session-start-delivery]]의 "구조로 보장되는 신호만 쓴다"와 같은 원칙). 다시 잡는 것은 `colabcli.create`가 `RuntimeError`를 냈을 때뿐이다.
- 잡은 **뒤**의 실패(업로드 실패, 다시 보내기 소진, 런타임 실패 줄, 등록 기한)는 다시 잡지 않는다. 사용자 결정: 스크립트가 끝내 닿지 않은 런타임은 해제하고 실패한다. `ValueError`(예: 실행 때 인증 키 파일이 사라져 `colabcli.check`가 실패)도 다시 잡지 않고 `JobError`로 실패한다.
- 예전에는 굽기(`kiln.bake`)도 같은 간격으로 `wm-kiln` 런타임을 6번까지 다시 잡았다(`World.gpu_retries`). 학습이 맞는 세션을 쓰게 되면서 그 재시도는 없어졌고, `gpu_retry_wait`는 세션 시작만의 값이다([[kiln-bake-job]]).

## `run_start`의 되풀이 루프

`phase`가 `creating`이거나 처음 시작이면 다음 순서를 돈다(`waiting` 재개는 아래).

1. `ctx.check_cancel()`, `world.events.closed`(서버 종료로 실패).
2. `cu_start`는 기록에 그 키가 **없을 때만** `world.billing.usage()`로 `colab usage`를 한 번 새로 읽어 적는다(못 읽으면 `None`). `None`으로 적혔어도 재시도·재개에서 덮어쓰지 않는다. 그래서 처음 잡기 전 잔액 하나다.
3. `world.admit` 안에서 취소를 다시 보고 `ctx.checkpoint(phase="creating", colab_runtime=True)`와 지역 변수 `owns = True`를 함께 올린다. 세션 수 상한은 없다(예전 `_wait_capacity`는 2026-11-28에 없앴다).
4. 잠금 밖에서 `colabcli.create`를 부른다(원격 대기를 공유 접수 잠금 안에 두지 않는다, [[session-runtime-review-lessons]]). `ValueError`는 `JobError`가 된다.
5. `RuntimeError`면: `colabcli.release`를 시도하고 결과를 로그에 남긴 뒤(실패해도 계속) `owns`와 `colab_runtime`을 함께 내리고, `GPU를 받지 못했습니다 — N분 뒤 다시 요청합니다(k번째)` 한 줄을 남기고 `ctx.sleep(wait)`한 뒤 1번으로 돌아간다. `wait`은 기다리기 시작할 때의 `world.gpu_retry_wait`다.
6. 성공하면 루프를 나가 업로드 → 준비 스크립트 보내기 → 등록 대기로 간다([[session-start-delivery]]).

예전의 "같은 빌드의 응답하는 활성 세션이 있으면 실패"와 `before`(이 작업의 런타임이 아닌 활성 세션 id를 `colab new` 직전에 다시 정하기)는 없다. 등록은 `host`가 이 작업의 런타임 이름인 세션만 자기 것으로 보므로(`wm-<작업 id>`) 먼저 등록된 다른 세션을 잘못 집지 않는다.

### 소유 표시 두 개는 함께 움직인다

런타임을 쥐었다는 표시는 지역 변수 `owns`(바깥 `except`가 끝날 때 해제할지 정함)와 기록의 `colab_runtime`(`World.held_runtimes`와 요금 확인이 셈) 둘이다. 재시도를 위한 해제가 돌아오면 둘 다 내리고 다음 `colab new` 직전에 둘 다 올린다. 그 결과:

- 기다리는 동안 이 작업은 런타임을 쥔 것으로 세지 않는다(`held_runtimes()`가 0).
- 기다리는 중 취소·서버 종료나 다음 확인에서의 실패는 `colab stop`을 다시 내지 않는다. 같은 CLI 이름의 런타임을 다른 실행이 띄웠어도 그것을 내리지 않는다(이름이 시작 작업마다 따로라 더 그렇다).

### 서버가 다시 떴을 때

- `phase="waiting"`: 등록만 기다린다(`host` == 런타임 이름). 새 런타임·업로드·exec·조회가 없다.
- `phase="creating"`: 남았을 수 있는 런타임의 해제를 **루프에 들어가기 전에** 먼저 시도하고 두 표시를 내린다. 그다음 루프의 확인을 거친다. 남은 대기는 잇지 않고 곧바로 GPU 잡기부터 한다.
- 복구 해제를 취소·종료 확인보다 앞에 두는 이유(리뷰 교훈): 처음 구현은 지역 소유를 `waiting`에서만 복원하고 `creating` 복구 해제를 새 루프의 취소·종료 확인 뒤에 두어, 재개 직후 취소되면 기록에 남은 런타임을 해제하지 못했다. 지금은 소유를 `colab_runtime`에서도 복원하고 복구 해제를 루프 앞으로 분리했다(`run_start` 첫머리 주석). 영속된 런타임의 정리 책임을 새 시도의 시작 조건으로 다루지 않는다.
- `waiting` 재개에서는 `owns`가 참으로 복원되므로 이후 실패는 해제를 시도한다. 취소·종료의 해제는 소유 표시가 올라 있을 때 한 번만 한다.

## 간격 설정

- 값은 `World.gpu_retry_wait`(`server/world_maker/core.py`, 기본 300초)이고 세션 시작의 GPU 재요청 대기가 쓴다. 대기는 기다리기 시작할 때의 값을 쓰고, 바뀐 값은 다음 대기부터 적용된다. 같은 설정 길에 `gpu_race`·`race_grace`·`idle_stop_after`가 얹혀 있다(`spec/api.md`).
- 검사 함수 `check_settings`: 키가 `SETTINGS`(`gpu_retry_wait`·`gpu_race`·`race_grace`·`idle_stop_after`) 중에서만 이루어진 객체이고, `gpu_retry_wait`는 불리언이 아닌 수로 60~3600(양 끝 포함)이어야 하며, 어긋나면 `JobError`다. 없앤 `session_limit`도 모르는 키라 PUT에서 400이다.
- `GET /settings`(`server/world_maker/app.py`)는 `user`·`agent`가 읽고 네 키를 돌려준다. `runtime` 토큰은 403이다. `PUT /settings`는 `user`만 쓴다: `World.save_settings(values, role)`이 `user`가 아니면 `PermissionError`(403), 검사 실패는 `JobError`(400)다. **담은 키만 바꾸고** 담지 않은 키는 지금 값을 그대로 둔다.
- 저장은 `World.admit` 안에서 `<데이터 디렉터리>/settings.json`을 `atomic_write`로 쓰고 **그다음에** 실행 중 값을 바꾼다. 쓰기가 실패하면 파일도 값도 그대로이고, 겹친 저장에서 파일과 값이 갈라지지 않게 같은 잠금 안에서 한다.
- `World.__post_init__`이 뜰 때 파일이 있으면 같은 `check_settings`로 읽는다. 없는 키는 기본값이다. `session_limit`이 남은 옛 파일은 읽을 때 그 키를 버리고(`World.__post_init__`), 다음 저장에서 파일에서도 빠진다. JSON이 아니거나 검사를 어기면 파일 경로와 이유를 담은 `ValueError`로 서버가 뜨지 않는다. 0이나 음수 간격이 무제한 재시도의 대기를 없애지 않게 하려는 것이다.
- 화면(`web/src/pages/sessions/Settings.tsx`, [[sessions-menu-ui]]): 세션 화면의 **설정** 카드(시작 폼은 머리의 **세션 추가** 팝오버와 없음 카드에 따로 있고 GPU 선택만 있다, 기본 A100)의 간격 칸 하나다. 분 단위 숫자(1~60, 정수)다. `GET /settings`로 채우고 칸에서 빠져나오거나 Enter를 누르면 값을 검사해 `PUT /settings`로 저장하고 토스트로 알린다. `user` 토큰 화면에만 칸이 보인다(다른 역할에서는 그리지 않는다). 다시 요청은 작업 로그를 펼치면 보인다. 사용자에게 보이는 글에는 '굽기'·'다시 잡기'를 쓰지 않는다('학습', 'GPU 할당 다시 요청').

## 테스트

`tests/test_colabcli.py`: `test_session_start_retries_gpu_without_owning_while_waiting`(대기 중 `held_runtimes()` 0, `colab new` 직전 1, `cu_start` 보존, 해제 종료 코드와 무관), `test_session_start_gpu_wait_rechecks_without_releasing_again`, `test_session_start_matches_only_its_host_registration`, `test_session_start_execution_check_failure_is_not_gpu_retry`, `test_session_start_upload_failure_is_not_gpu_retry`, `test_session_start_resumes_creating_without_wait_or_replacing_balance`(재개 조합·복구 해제), 설정은 `test_settings_*`(권한, 잘못된 본문(`session_limit` 포함), 저장 후 재로드, 파일 오류 시 `ValueError`, 쓰기 실패, 겹친 저장, 한 키만 PUT·`session_limit`이 남은 옛 파일). 이 위키 작성 때 테스트를 실행하지 않았다.

## 아직 확인하지 못한 것

실제 GPU 할당 거절 때 작업 로그의 다시 요청 줄과 성공·취소로 끝나는지, 제어판 칸의 화면 모양은 설계가 착륙 뒤 확인으로 남겼으며 이 위키를 쓰면서 관찰하지 않았다.

기준 문서: `spec/api.md`(설정 절과 `session.start` 절), `docs/colab.md`, `docs/ops.md`, `docs/agent.md`.
