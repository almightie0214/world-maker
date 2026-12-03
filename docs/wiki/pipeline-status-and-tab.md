---
description: GET /pipeline과 pipeline.status가 캐릭터마다 한 줄로 계산하는 진행 상황의 모양·계산 경계, 그리고 그 줄을 캐릭터 목록·상세가 어떻게 읽어 보이는지(화면 쪽은 characters-menu-ui)
---

# 진행 상황(`GET /pipeline`)과 캐릭터 화면의 줄

작업의 `runtime`은 API로 나가지 않고 팩 목록에는 런이 없어서, 캐릭터가 어디까지 왔는지 한 번에 읽을 길이 없었다.
`server/world_maker/kinds/pipeline.py`의 `status(world)`가 그 계산을 한 곳에서 하고 `server/world_maker/app.py`의 `GET /pipeline`(user·agent 200, runtime 토큰 403)과 화면이 같은 값을 읽는다.
실행 쪽은 [[pipeline-run-job]], 맥락은 [[pipeline-run-overview]].

## 줄의 모양

```
{pack, name, token, version, character, stale,
 bake: {run, job, at, round, model, gpu, verified, pass} | null,
 open_bake: <kiln.bake 작업 id> | null,
 run: {job, state, through, slots, world, model, gpu, step, stop: {at, reason, job} | null, created_at} | null}
```

- `character`: `ready`(S5 `확정`이고 `stale`이 빔) / `partial` / `none`(팩이 아직 없는 줄).
- `bake`: 팩 `last_run`이 지금 팩 버전의 것이면 그 요약, 아니면 `null`. 원본을 고쳐 버전이 바뀌면 이전 런의 판정은 보이지 않는다([[pack-builds-and-runs]]).
- `open_bake`: 이 팩의 열린(`queued`·`running`) `kiln.bake`. 파이프라인 밖에서 직접 접수한 굽기도 보인다.
- `run`: 이 팩의 가장 최근 보관되지 않은 `pipeline.run`. 팩이 정해진 뒤에는 `runtime.pack`으로, 아직 돌지 않은 `queued` 실행은 `params.pack`으로 찾는다. `step`·`stop`은 `runtime`에서 온다.
- 팩마다 한 줄이다. 팩이 아직 없는 실행(`slots` 시작)은 열린 상태면 실행마다 한 줄을 더한다(`pack: null`). 팩이 없는 채 `failed`로 끝난 실행은 **같은 `slots`로 그 뒤에 접수된 `pipeline.run`이 없을 때만** 한 줄을 더한다.
  그래서 이어 가기를 누르면 앞서 멈춘 줄이 사라지고, 멈춘 줄을 치우려면 그 작업을 보관한다.

## 계산의 경계

- `Packs.lock`과 `jobs.lock`을 함께 잡고(팩 쓰기도 이 순서) 같은 조회 안에서 버전·판정·실행을 맞춘다.
- 보관(`archived`) 필터는 줄 후보와 최근 실행 선택에만 쓴다. "뒤에 같은 `slots`로 접수됐다"는 사실은 전체 작업 이력으로 판정한다. 처음에는 보관 작업을 이력에서 미리 빼서, 뒤 실행을 보관하면
  이미 이어 간 실행의 멈춘 줄이 되살아났다([[factory-review-lessons]]).
- 팩 id 열거는 `Packs.ids()`다. `Packs.all()`의 상세 계산을 거쳐 `get()`을 또 부르면 팩마다 `_view`가 두 번 계산되기 때문이다(`all()`도 `ids()`를 공유한다).

## 화면이 줄을 읽는 방식

줄은 캐릭터 메뉴의 목록 카드와 상세가 읽는다(`web/src/pages/characters/Characters.tsx`가 `GET /pipeline`을 `job`·`pack` 이벤트로 다시 읽는다). 카드·상세의 단계 막대, 다음 동작 하나(`취소`·`리포트`·`다시 학습`·`이어서 더 학습`·`이어 가기`·`학습까지 보내기`), 멈춤 표시(`<생성|학습>에서 멈춤 — <사유>`와 근거 작업 로그 `이유 보기`), 새 캐릭터 대화상자와 접수 잠금은 [[characters-menu-ui]]에 있다. 줄의 순수 계산(`rowStatus`·`continueParams`·`locked`)은 `web/src/pages/characters/pipeline/model.ts`에 있다.
이전의 파이프라인 보기와 공장 보기 사이의 팩 이동 링크는 지워졌다. 같은 팩을 고르는 정본은 이제 주소다.

## 테스트

`tests/test_pipeline.py`: `test_status_rows_follow_pack_and_run`, `test_status_shows_stop_and_verdict`, `test_status_hides_superseded_and_archived_runs`, `test_status_shows_open_bake`,
`test_status_character_requires_no_stale`, `test_status_roles`, `test_status_reads_each_pack_once`. 화면 시험은 `web/src/pages/characters/pipeline/pipeline.test.tsx`다. 이 위키를 쓰면서 실행하지 않았다.
