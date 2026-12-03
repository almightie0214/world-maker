---
description: 끝난 그림·영상 생성 결과를 휴지통으로 보내고 복원·영구 삭제하는 서버 규칙 — 결과 항목의 네 상태, API, 비우기 순서, 일련번호 대장
---

# 생성 결과 휴지통 (서버)

끝난 `gen.image`·`gen.ab` 작업의 결과 파일을 `user`와 `agent`가 지울 수 있게 한 기능의 서버 쪽 규칙이다.
화면 쪽(칸·크게 보기·휴지통 탭)은 [[output-tiles-and-trash-ui]]에 있다. 경계 명세는 `spec/api.md`의 "생성 결과 휴지통" 절과 에이전트용 `docs/agent.md`의 "결과 휴지통·복원·영구 삭제" 절이다.

## 왜 이렇게 두었나

- **표시만 바꾸고 파일은 옮기지 않는다.** 휴지통은 작업 기록의 `outputs` 항목에 `trashed_at`을 쓰는 것이다. 파일은 `outputs/<작업 id>/files/<이름>` 그대로라 복원은 표시를 지우는 일뿐이고, 기록과 파일 위치가 어긋나지 않으며 원래 순서도 유지된다.
- **판정·변경은 `World` 한 곳.** `server/world_maker/core.py`의 `World.trash_outputs`·`restore_outputs`·`empty_trash`·`trash`가 전부 맡고, `server/world_maker/app.py`는 `outputs_write`에서 `JobError`→400, `OSError`·`ValueError`→500으로만 바꾼다.
- **작업 로그(`job.log`)는 건드리지 않는다.** 영구 삭제로 빼는 것은 작업 기록의 `outputs`·`result`와 `manifest.json`뿐이다(사람 결정 "로그는 남기고").
- 하지 않는 것: 작업 단위 삭제, 공장·굽기 결과(팩이 읽는다)와 `inputs/` 삭제, 휴지통 자동 비우기, 일부만 영구 삭제, OS 휴지통 연동.

## 결과 항목의 네 상태

살아 있음(표시 없음) → 휴지통(`trashed_at`) → 비우는 중(`trashed_at`과 `purging: true`) → 기록에서 빠짐.

- 복원은 휴지통 상태이면서 `purging`이 아니고 파일이 디스크에 있는 항목만 받는다(`World._change_outputs`의 `restore=True`).
- `purging`은 파일을 지우기 전에 기록에 남는다. 그래서 파일이 없을 수 있는 항목은 언제나 이 표시를 가지고, 복원 대상에서 빠진다. 파일이 없는 결과가 목록에 돌아오지 않는 근거다.
- 공개 작업(`_public_job`, `server/world_maker/app.py`)의 `outputs`에는 `trashed_at`이 없는 항목만 나간다. 화면·에이전트·비교함이 휴지통 결과를 따로 거를 필요가 없고, `GET /jobs/:id/outputs/:name`은 휴지통 결과에 404를 준다.

## API

쓰기는 `user`·`agent`만(runtime 토큰은 403, `World._outputs_role`). 읽기는 모든 역할이다.

| 경로 | 동작 |
|---|---|
| `POST /outputs/trash` `{items:[{job,name}]}` | → `{trashed:n}`. 1~1000개. |
| `POST /outputs/restore` | → `{restored:n}` |
| `GET /trash` | `[{job:<공개 작업>, output:<항목>}]`, `trashed_at` 최신순 |
| `GET /jobs/:id/trash/:name` | 휴지통 결과 파일. 휴지통에 없으면 404 |
| `POST /trash/empty` | → `{deleted:n}` |

보내기·복원은 전체 항목을 `self.jobs.lock` 안에서 먼저 검증하고 하나라도 틀리면 400으로 전부 거절한다(없는 작업, 끝나지 않은 작업, 대상이 아닌 kind, 상태가 맞지 않는 이름, 같은 짝 중복, 빈 목록·상한 초과). 보관된 작업의 결과도 대상이다. 대상 판정은 `World._trashable`이다.
열린 작업의 결과는 지울 수 없는데, 재개 중인 결과 회수(`_collect`)가 `outputs`를 쓰기 때문이다.

## 비우기 순서와 중간 실패

`World.empty_trash`는 휴지통·비우는 중 항목마다 같은 lock 안에서 다음 순서로 진행한다.

1. 항목에 `purging: true`를 기록(`jobs.put`). 실패하면 그 항목은 휴지통 상태 그대로이고 파일도 남아 복원할 수 있다.
2. `remember_serial`로 일련번호 대장을 올린다.
3. 파일 삭제(없으면 넘어감).
4. `manifest.json`이 있으면 `outputs`에서 그 이름을 빼고 `atomic_write`.
5. 작업 기록의 `outputs`와 `result.outputs`·`result.arms[].outputs`에서 그 이름을 뺀다.

1 뒤 어디서 멈추면 항목은 비우는 중으로 남아 복원은 400이 되고, 다시 비우기가 남은 단계를 끝낸다. 중간 실패는 500으로 알리며 이미 끝낸 항목은 되돌리지 않는다. 같은 작업의 앞선 항목 변경을 보존하려고 항목마다 `jobs.get`으로 다시 읽는다.
이 구조는 `Store.put`이 기록을 lock 안에서 쓰고 이벤트를 내는 규칙에 기대며, 기록 쓰기 실패 때 그 작업 기록을 바꾸지 않는다([[event-pipeline]], [[job-model-and-lanes]]).

## 일련번호 대장

결과 이름 `MMDD-NNN.ext`의 번호는 그날 쓴 가장 큰 번호 위로만 오른다. 마지막 파일을 영구 삭제해도 같은 번호를 다시 쓰지 않기 위해 `outputs/serial.json`(`{"1114": 13}`)이 있다. 구현은 `server/world_maker/kinds/gen.py`다.

- 불변식: 번호가 붙은 파일이 디스크에서 사라지기 전에 대장의 그날 값이 그 번호 이상이다. 그래서 대장과 디스크 중 하나는 늘 그날의 최대 번호를 가진다.
- `next_serial(outputs_dir, day)`: `max(대장[day], 디스크 최대값) + 1`을 파일을 쓰기 전에 대장에 쓴다. 결과 회수(`_collect`)가 부른다.
- `remember_serial(outputs_dir, name)`: 이름의 날·번호로 대장을 올린다(비우기가 파일 삭제 전에 부른다). 번호 없는 옛 이름은 무시하고, A/B 하위 경로 이름도 `Path(name).name`으로 읽는다.
- 대장이 없는 기존 설치는 디스크가 근거이고 첫 비우기가 지우기 전에 대장에 남기므로 따로 옮길 일이 없다. 두 함수는 같은 `_SERIAL_LOCK` 안에서 대장을 읽고 쓰며 이름 정규식(`_SERIAL_NAME`)은 디스크 스캔과 공유한다.

## 확인

`tests/test_outputs_trash.py`가 보내기·복원(보관 작업·kind별), 전부 거절, 역할, 비우기와 중단 단계별 복원 불가, 파일 없는 복원 거절, 비운 뒤·대장 없는 첫 비우기의 번호 유지, 기록 실패 보존, 대장 단조성을 다룬다. 이 위키 작성 때 테스트를 실행하지는 않았다.
