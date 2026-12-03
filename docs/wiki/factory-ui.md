---
description: 캐릭터 상세의 원본·작업 기록·학습 탭(web/src/pages/characters/factory) — 원본 표와 편집기 서랍의 해시 헤더·409 처리, 원본 생성·감사·학습 패널·런 표·작업 기록, 팩별로 화면 왕복에도 남는 작성값과 접수 잠금
---

# 캐릭터 상세의 공장 탭 (원본·작업 기록·학습)

예전에는 캐릭터 메뉴의 두 번째 보기인 **공장**이 팩 목록·새 팩·편집기·작업 패널을 한 화면에 담았다. 지금은 보기가 하나(`list`, [[characters-menu-ui]])이고 공장의 내용은 **캐릭터 상세의 탭**이다. 공장 전용 진입 파일과 팩 선택 상태는 없고, 어떤 팩인지는 주소(`#/characters/list/<팩 id>`)가 정한다. `web/src/pages/characters/factory/factoryState.ts`에는 형(`PackSummary`·`Pack`)과 원본 경로 목록(`sources`)·주소 도우미(`sourceUrl`)만 남았다.
결과 칸·휴지통은 [[output-tiles-and-trash-ui]], 이벤트 구독은 [[web-core-runtime]], 화면 지도는 [[web-ui-overview]]에 있다. 화면 명세는 `spec/factory.md` 7절이다. 사용자에게 보이는 글은 '굽기' 대신 '학습'을 쓴다.

## 탭 구성 (`CharacterWorkspace.tsx`)

`CharacterWorkspace`가 `TabList`(`진행`·`원본`·`작업 기록`·`학습`)와 팩 상세 읽기(`GET /packs/:id`, `job`·`pack`·`registry` 이벤트로 다시 읽음)를 소유하고, 상세 부모가 팩 id를 `key`로 주므로 열린 편집기·결과·탭은 다른 팩으로 넘어가지 않는다. 팩이 아직 없는 실행은 `진행` 탭만 보인다. 단계 판정은 서버가 계산한 `stages`·`stale`을 그대로 쓴다([[pack-stages-and-staleness]]).

- **원본 탭**: 위에서부터 `원본 생성`(`jobs/Generate.tsx`의 `Generate`: 단계 `S2 정본`·`S5 셀 배정`·`S5 학습 항목`·`S5 평가·동의 표현`, 모드 반자동(초안 검토 후 채택)·자동(통과분만 원본에 쓰기), items일 때 셀 JSON → `factory.generate`, [[generate-and-command-backend]]), `감사 실행`(`factory.audit`), 그리고 **원본 표**(원본·모드·수정됨·상태: 저장됨/미시작/재실행 필요)와 `추가 선정 원본 경로` 입력(`identity/<작풍>/selection.json`만 허용)이다. 컨셉 후보 생성은 여기 없고 새 캐릭터 대화상자의 컨셉부터 출발이 맡는다([[characters-menu-ui]]).
- **작업 기록 탭**(`FactoryJobs.tsx`의 `JobCard`): 최근 미보관 작업 최대 1000개 중 이 팩(`params.pack`)의 `factory.`·`kiln.` 작업 카드(`data-job` 유지). 카드마다 `JobLog`, `결과·초안 보기`(`jobs/Outputs.tsx`의 `JobOutputs`: 반자동 초안은 현재 원본과 나란히 보이고 **초안을 편집·채택**), 실패한 `kiln.bake`의 `같은 조건으로 다시 학습`, 끝난 작업의 user용 `보관`, 끝 칸의 `취소·거절`(`DangerConfirm`; 학습은 게이트가 없으므로 user·agent 모두 취소 가능)이 있다. 읽기 실패 안내는 "캐릭터 상세를 다시 열면 재시도합니다"이고 실제 재조회는 `jobs/history.ts`의 `useHistory`(마운트 때 `GET /jobs?limit=1000`, `job` 이벤트로 개별 갱신, 목록 보충 읽기가 그 사이 도착한 개별 작업을 과거 상태로 되돌리지 않게 revision을 비교)가 한다. 팩이 없는 작업은 [[characters-menu-ui]]의 접기가 같은 `JobCard`로 보인다.
- **학습 탭**(`jobs/Kiln.tsx`): `GET /kiln/profile`로 모델·GPU 선택을 채우고 `학습 접수`(`kiln.bake {pack, model, gpu}`)를 둔다. "접수하면 확인 없이 바로 실행되고 CU가 나갑니다." 안내가 있고 팩의 S5가 `확정`일 때만 켜진다. 프로필을 못 읽으면 알린다([[kiln-bake-overview]]). 그 아래 감사 패널(`AuditPanel`: `pack.last_audit.job`의 `outputs/audit.json` 셀 표(현재 수/배정 수)·오류·경고, 팩 확정 버튼은 없다, [[pipeline-run-overview]])과 학습 런 표(`PackResults`: 시각·모델·GPU·데이터셋 버전·무결성(통과/실패)·판정(합격/불합격/판정 없음)과 `리포트 보기`(`outputs/report.md`, `Markdown`))가 있다. 판정은 `verified !== true`거나 `pass == null`이면 "판정 없음"이다. 제목 줄에 `last_run`의 마지막 이름 테스트 배지(`LastRunBadge`)가 붙는다([[pack-builds-and-runs]]). 이어서 더 학습·다시 학습 버튼은 캐릭터 카드·상세의 다음 동작에 있다([[characters-menu-ui]]).

표는 Astryx `Table`(영역 이름 "원본 목록"·"학습 런 목록"·"감사 셀 표")이고 넓이가 모자라면 가로로 스크롤한다. 리포트는 `Markdown`, 로그·감사 오류·경고·작업 결과 파일은 `CodeBlock`이다. 화면별 CSS 파일은 없다([[web-astryx-conventions]]).

## 편집기 서랍 규칙 (`PackEditor.tsx`, `editors.ts`)

원본 표의 원본 이름을 누르면 오른쪽 `Drawer`(PC 900px, 휴대폰 전체 폭)에 `PackEditor`가 열린다. 주소의 팩 밖 경로는 열지 않는다(`openEditor`가 `/packs/<id>/files/`로 시작하는 주소만 허용). 두 칸 비교(현재 원본·생성 초안)는 `Grid columns={{ minWidth: 240, repeat: 'fit' }}`다. 공통 레지스트리 서랍도 같은 편집기를 쓴다([[characters-menu-ui]]).

- 하나의 편집기가 원본·레지스트리·초안 채택을 모두 맡는다. 편집기 상태는 대상별(`url|draft job`)로 모듈 수준 `editors` 맵에 보존되어 서랍을 닫아도 작성값이 남고, 미저장·저장 중이면 `beforeunload` 보호가 걸린다.
- 읽을 때 받은 `X-Sha256`을 기준 해시(`base`)로 보관하고, `PUT`에 본문의 `X-Sha256`과 `X-Base-Sha256`을 붙인다(`sha256.ts`는 Web Crypto가 없는 LAN HTTP에서도 같은 결과를 낸다). 원본은 `?mode=manual` 또는 초안이면 `mode=semi&from_job=`를 붙인다. 서버 규칙은 [[pack-store-and-api]].
- 이벤트로 서버 원본이 바뀐 것을 알아도 미저장 작성값을 덮지 않고 "서버 원본 변경됨 — 작성값은 보존됩니다"만 표시한다(`observeEditor`).
- 409면 최신 원본을 읽어 비교로 보이되 기준 해시를 자동으로 올리지 않는다(초안 채택이면 "생성 뒤 원본이 바뀜"). 사용자가 작성값을 복사해 둔 뒤 **최신 원본 다시 읽기**를 눌러야 기준이 갱신된다. 작성값이 있으면 이 버튼은 `DangerConfirm`("작성값 버리고 다시 읽기")을 거친다. 초안에서 다시 읽기로 가면 초안은 보관하고 수동 편집기를 연다 — 낡은 윗단계에서 만든 초안이 수동 쓰기로 위장되지 않게 한다.

## 화면을 떠나도 남는 상태

탭을 옮기거나 다른 팩·다른 메뉴로 가면 컴포넌트가 unmount되므로, 잃으면 안 되는 작성값과 접수 잠금은 컴포넌트 밖 저장소가 소유한다: 편집기(`editors.ts`), 새 팩 작성값·후보 선택·접수 잠금(`newPackState.ts`), 원본 생성 폼과 잠금(`jobs/Generate.tsx`, 팩 id별), 학습 모델·GPU와 잠금(`jobs/Kiln.tsx`, 팩 id별), **감사 접수 잠금과 오류**(`FactoryJobs.tsx`의 팩 id별 외부 `Map`과 `useSyncExternalStore`). 감사 잠금은 처음 컴포넌트 상태였다가 진행 탭·다른 팩·화면 재진입으로 unmount되면 진행 중 잠금과 늦게 도착한 실패가 사라졌고, 그래서 비동기 요청이 시작한 팩의 상태를 끝까지 갱신하도록 옮겼다([[web-ui-review-lessons]]).
새 팩의 수동 작성값이 화면을 떠나면 확인 없이 사라지던 문제도 같은 이유로 이렇게 옮겼다.

## 확인 범위

`web/src/pages/characters/factory/packs.test.tsx`(원본 표·편집기 서랍·409 작성값 보존·주소의 팩 전환·새 팩)와 `web/src/pages/characters/factory/jobs/factory-jobs.test.tsx`(생성·감사·학습·기록)가 있다. 이 위키를 쓰면서 실행하지 않았다. 착륙 뒤 사람이 하기로 한 확인(새 캐릭터 → 반자동 정본 → 초안 수정 → 감사, 네트워크 탭에 주기 요청 없음, Ctrl+C 한 번으로 종료)은 하지 못했다.
