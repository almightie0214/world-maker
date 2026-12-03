---
description: 계정 단위 요금 0/hr 판정이 런타임 소유자를 세는 법 — colab_runtime 표시, World.held_runtimes, session.stop이 쓰는 verify_billing과 살아 있는 세션 세기
---

# 요금 판정과 런타임 소유자

`colab usage`는 계정 단위 값이다. 0/hr을 확정하는 조건은 사용률 0·활성 런타임 0이다(`server/world_maker/billing.py`의 `billing_stopped`). 기한(`billing_timeout`, 기본 300초)이 지났을 때 "다른 과금 런타임"을 **등록된 살아 있는 세션**으로만 세면, 세션으로 등록되기 전의 런타임(`session.start`가 `colab new`로 만들었지만 아직 세션이 되지 않은 것)이 있을 때 세션을 종료하는 정상 작업이 300초 뒤 실패한다. 그래서 소유자를 세는 곳을 한 군데로 모았다. 예전에는 굽기가 만든 `wm-kiln` 런타임이 이 목록의 또 다른 주인이었으나, 학습은 이제 세션 사이드카에서 돌아 별도 런타임을 쥐지 않는다([[kiln-bake-job]]). 관련: [[session-start-gpu-retry]], [[session-selection]].

## 표시 규칙과 `World.held_runtimes`

- 세션으로 등록되지 않은 Colab 런타임을 쥔 작업은 `ctx.checkpoint(colab_runtime=True)`를 `colab new` **전에** 남긴다(`kinds/session.py`의 `run_start`, `admit` 안). 해제를 시도했거나 세션으로 등록되면 `colab_runtime=False`로 지운다. 표시는 작업의 `runtime` 내부 필드이며 작업 API 응답에 내보내지 않는다.
- `World.held_runtimes(exclude=None)`(`server/world_maker/core.py`)는 `state == "running"`이고 `runtime.colab_runtime`이 참인 작업 수다. `exclude` 작업 id는 뺀다.
  끝난 작업은 표시가 남아 있어도 세지 않는다. 그래서 해제에 실패한 채 끝난 런타임은 어떤 작업의 것으로도 세지 않고, 다음 요금 확인이 실패로 드러낸다.
- 쓰는 곳은 `run_start` 하나다. `colab new`가 실패해 해제를 시도한 뒤 지역 소유(`owns`)와 `colab_runtime`을 함께 내리고, 다음 `colab new` 직전에 함께 올린다. 그래서 GPU 다시 요청을 기다리는 시작 작업은 세지 않는다([[session-start-gpu-retry]]).

## `verify_billing(ctx)` (`server/world_maker/kinds/session.py`)

세션 종료의 요금 대기를 나눈 함수다. 취소 말고는 예외를 내지 않고 값을 돌려준다.

| 상황 | 반환 |
|---|---|
| `colab usage`를 읽지 못함 | `{billing_verified: false, billing, note}` |
| 사용률 0·활성 런타임 0 | `{billing_verified: true, billing}` |
| `billing_timeout` 뒤, `others > 0`이고 활성 런타임 수 ≤ `others` | `{billing_verified: false, billing, note, other_active_sessions, other_runtime_jobs}` |
| 그 밖(아직 과금 중) | `{billing_verified: false, billing, charging: true}` — `billing`은 마지막 스냅샷 |

`others`는 **응답하는** 다른 활성 세션 수 + `held_runtimes(exclude=ctx.id)`다. 응답 판정은 사이드카가 있는 세션은 `world.probe(other)`의 `sidecar` 응답, 사이드카가 없는 세션만 ComfyUI 응답이다. ComfyUI는 필요할 때만 뜨므로 ComfyUI 무응답을 "내려갔다"로 읽지 않기 위해서다([[session-gpu-handoff#런타임 생존은 사이드카로 본다]]). 기한 전에는 `billing_poll`마다 다시 읽는다.

호출하는 쪽이 `charging`을 실패로 바꾼다. `session.stop`의 `_verify_billing`이 결과에 `shutdown_requested`·`comfy_unreachable`을 더하고, `charging`이면 "…초가 지나도 요금이 0/hr 이 아닙니다 …" `JobError`로 실패한다. 취소 확인은 공용 `sleep_interval`/`ctx.sleep`이 한다.
활성 런타임 수가 알려진 소유자 수보다 많으면 설명되지 않는 런타임이 있는 것이므로 실패한다. 학습은 더 이상 이 함수를 부르지 않는다: 이전에는 학습이 끝날 때 해제와 요금 0/hr 확인을 했고 `billing_verified`·요금 필드를 런 메타에 남겼으나 모두 없어졌다.

`session.stop`은 사이드카가 있으면 사이드카에 종료를 요청하고, 사이드카 무응답이 연속 `GONE_AFTER`(3)번이면 런타임이 내려갔다고 보고 세션을 `stopped`로 적은 뒤 요금을 확인한다. 기록의 `stopped`는 런타임이 내려간 증거가 아니다(무응답으로 적히고 요금을 확인하지 못해도 성공할 수 있다).

## 테스트

`tests/test_billing_runtimes.py`(`test_start_marks_runtime_until_registered` 등)와 `tests/test_jobs.py`의 세션 종료 테스트. 이 위키 작성 때 실행하지 않았다.
