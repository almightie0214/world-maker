# 캐릭터 공장 (factory) 명세 (v0.2)

컨셉 한 줄에서 시작해, **이름만으로 LLM이 외형과 성격을 아는 캐릭터 1명**을 팩으로 완성하는 world-maker 모듈.
신뢰 모델·작업 모델·게이트는 `spec/api.md` 를 따른다 — 이 문서와 어긋나면 api.md 가 이긴다.
현재 구현은 **S1 컨셉 → S2 정본 → S5 데이터**와 **`kiln.bake` 학습(이름 테스트·이어 학습 포함)**, 이를 차례로 접수하는 **`pipeline.run`**이다. 사용자(UI)와 Muse(API)를 포함한 agent가 같은 팩을 진행한다.
S3 선정(`factory.screen`)·S4 LoKr 학습(`factory.train_identity`)은 6절이다. 2단 judge 감사와 동일인 시각 판정은 **(예정)**이다.
캐릭터 도달은 지금 팩 버전·레지스트리에서 S5 `확정`이고 재실행 필요 원본이 없는 학습 전 상태다. 팩 확정 작업·기록·단계는 없으며, 이름 테스트 합격은 학습 런의 판정이다.
미구현 항목은 **(예정)**, 정하지 않은 것은 맨 끝 **미결**.

## 0. 결과

- 입력: 컨셉 시드 (이름 + 한 줄 정체성 + 세계에서의 자리 + 성격의 씨앗 2~3개). 자동 모드에서는 장르·세계 슬롯만 줘도 된다.
- 산출: 캐릭터 팩 하나.
- `pipeline.run`의 완료 판정: `through: character`는 지금 팩 버전·레지스트리에서 1단 감사가 `ok`인 S5 `확정`이고 재실행 필요 원본이 없는 상태다. `through: bake`는 이어서 지금 팩 버전의 마지막 학습 런이 합격인 상태다. 실행 하나에 캐릭터 하나이며, 장르·세계 슬롯에서 새로 시작하거나 기존 팩을 이어 간다. 확인 대기 없이 전부 자동으로 진행한다.
- **이름 테스트** (`kiln.bake`): 유형(재현·적용·경계)마다 어댑터의 v2 평균이 기준선(학습 전 모델 + 정본 시스템 프롬프트) 이상이고,
  문항이 1개 이상이며 전 유형이 통과하면 합격이다. 어댑터 평가는 정본 system 없이 한다. 없는 유형의 평균은 0이다.
  채점 규칙은 `server/world_maker/kiln/scoring.py` 한 벌을 PC와 런타임이 함께 쓴다. judge 판정은 없다.
  이름 테스트 불합격은 작업 성공(`pass: false`)이고, 점수 재계산 무결성에 문제가 있어도 런을 남기고 작업 성공(`verified: false`, `pass: null`)이다.
  파일 회수의 SHA-256·바이트 수 불일치는 별개로 작업 실패이며 런을 등록하지 않는다.
- 장기 목표의 완료 판정 **(예정 — 시각 판정·이야기 연동 뒤)**:
  1. 이름 테스트 합격.
  2. **시각 테스트**: 실현된 작풍마다, 고정 검증 세트에서 동일인으로 판정된다.
  3. 팩만으로 이야기 작업을 시작할 수 있다.
- **팩이 원본이다.** 데이터셋 빌드·어댑터·LoKr·검증 런은 팩에서 만든 파생물이고, 어느 팩 버전에서 나왔는지를 기록한다.
- **작풍은 캐릭터의 속성이 아니다.** 정본은 작풍 중립으로 쓰고, 시각 실현과 검증은 작풍별로 한다.
- 데이터 물량·시각 선정 기준의 수치는 시작값이다. 1호 캐릭터를 만들며 보정한다. 이어 학습 한 회차의 `resume_epochs: 4`도 측정 근거 없는 시작값이며 `colab/kiln.json`이 정본이다.
- 생성물은 3번 안에 고치고, 학습은 불합격이면 자동으로 2번까지 더 학습한다는 한도는 사람의 결정이다. 생성 3번의 구체적인 세기 규칙과 학습 회차 한도는 아래 실행 절을 따른다. 세션의 GPU 할당 다시 요청 간격은 학습 회차 한도와 별개다.

## 1. 팩 구조

팩 루트는 설정값이다: `$WORLD_MAKER_PACKS` (기본 `.world-maker/packs`). 팩 하나는 `<루트>/<id>/` 다. id 는 트리거 토큰에서 `ch_` 를 뺀 부분이다 (예: `ch_haneul` → `haneul`).

```
<id>/
  pack.json                   팩 매니페스트 — 원본 SHA-256·출처·based_on, 팩 버전 (단계는 계산)
  concept.json                [원본] 컨셉
  canon.md                    [원본] 정본 — 사람이 읽는 단일 진실 원본 (kiln 계약)
  canon.json                  [원본] 정본의 기계 판독 부분 — 감사가 읽는다
  dataset/items.jsonl         [원본] 학습 항목 (kiln 계약)
  dataset/eval.jsonl          [원본] 고정 평가 문항 (kiln 계약)
  dataset/coverage.json       [원본] 커버리지 맵 배정
  dataset/scoring-groups.json [원본] 이름 테스트 동의 표현 그룹
  refs/refs.json              [원본] 선정된 레퍼런스 — 생성 결과의 (작업 id, 이름, SHA-256)와 역할
  identity/<style>/selection.json [원본] 체크포인트 선택
  identity/<style>/runs/<작업 id>/ [파생물] 학습 회차의 체크포인트(ckpt-<step>.safetensors)·샘플·results.json
  dataset-build/<데이터셋 버전>/ [파생물] kiln 빌드 (train.jsonl, manifest.json)
  runs/<작업 id>/              [파생물] kiln 런 (job_<14자리>_<6자리 hex>)
    results.json              원격 실행 헤더와 문항별 답변·점수
    scoring-groups.json       그때 쓴 채점 그룹
    integrity.json            점수 재계산 검증의 문제·경고
    report.md                 이름 테스트 리포트
    adapter.tar               SHA-256·바이트 수를 대조한 어댑터
    meta.json                 실행 정보·무결성·판정·어댑터 해시·회차(round)·이어받은 런(resumed_from)·CU 기록
```

- **팩 버전** = 원본 파일 목록 `{경로: SHA-256}` 을 `json.dumps(…, sort_keys=True, ensure_ascii=False)`(기본 구분자)로
  직렬화한 UTF-8 바이트의 SHA-256 앞 12자리. kiln 의 데이터셋 버전처럼 내용 해시라, 내용이 같으면 버전도 같다
  (해시 대상은 다르다 — kiln 은 빌드한 `train.jsonl`, 팩 버전은 원본 목록).
- 원본별 `based_on`과 현재 윗단계의 SHA-256을 비교해 **재실행 필요**를 계산한다(3절). 단계를 pack.json에 저장하지 않는다.
- 팩 저장소 `Packs`가 팩·레지스트리 잠금을 소유한다. 원본 쓰기는 잠금 안에서 원본 파일 → pack.json → `pack{id}` 이벤트 순이다.
  각 파일은 임시 파일 → 이름 바꾸기로 쓴다. 자동 생성의 여러 원본은 파일들을 먼저 쓴 뒤 pack.json을 한 번 쓴다.
  레지스트리는 바이트가 달라질 때만 쓰고 `registry{name}` 이벤트를 보낸다.
- 빌드와 런을 포함한 **팩 폴더의 모든 쓰기는 `Packs.lock` 안에서 `Packs`가 한다**. 학습은 원본과 `pack.json`의 `files`·`version` 및 단계 계산을 바꾸지 않는다.
  빌드는 접수한 팩 버전과 지금 버전이 같아야 쓰며, 런은 어댑터와 다른 파일 뒤에 `meta.json`을 마지막으로 게시하고 `pack` 이벤트를 보낸다.
  같은 작업 id의 런 등록은 중복되지 않는다. `meta.json`이 없는 미완성 폴더는 런 목록에 나오지 않는다.
- 기존 형식 팩을 읽거나 변환하는 호환 코드는 없다. 기존 형식 팩은 백업하고 지운 다음 공장에서 새로 만든다.
  개발 작업은 운영 데이터(`.world-maker/`)를 바꾸지 않는다.

## 2. 스키마

### pack.json
```json
{
  "id": "teto", "token": "ch_teto", "name": "테토", "version": "<12자리 내용 해시>",
  "files": {
    "canon.md": {
      "sha256": "…", "bytes": 123, "mode": "semi", "from_job": "job_…", "edited": true,
      "based_on": {"concept.json": "…"}, "by": "agent", "at": "<ISO 8601 시각>"
    }
  }
}
```
위 예시는 필드 모양이며, 실제 `files`에는 생성 시 첫 원본 `concept.json`부터 기록한다.
- `mode`: 그 파일을 만든 창작 모드 — `auto` | `semi` | `manual` (3절).
- `from_job`: 출발점이 된 생성 작업. `manual`이면 `null`이고 지정할 수 없다.
- `edited`: `semi` 원본 바이트가 같은 이름의 생성 초안과 다른가. 수동·자동 쓰기는 `false`다.
  semi로 새 팩을 만들 때는 JSON 객체를 후보들의 `concept`과 비교한다(3절).
- `based_on`: 이 원본을 만든 쪽이 근거로 삼은 윗단계 `{경로: sha256}`. `by`는 쓴 토큰 역할(`user`·`agent`), `at`은 쓴 시각이다.
- 단계·마지막 감사 요약은 저장하지 않고 조회 때 계산한다.
- `dataset/items.jsonl`은 생성된 새 항목에 `origin`도 단다(아래). 파일 편집 API가 항목의 `origin`을 자동 재작성하지는 않는다.

### concept.json
`{name, identity, place, seeds: [2~3개], slots?: {genre, world, lore}}` — 이름, 한 줄 정체성, 세계에서의 자리, 성격의 씨앗.
slots의 `lore`는 그 세계의 세계관 본문이다. 컨셉에 남아 canon 생성의 입력이 된다.

### canon.md
- 절: 기본(이름, 트리거 토큰, 한 줄 정체성, 세계에서의 자리, 나이·성별) / 외형 / 성격 / 말투 / 동작·연기 노트 / 배경 단서.
- **외형**: 구조화 필드(키·체형·얼굴형·눈·헤어·특징점·기본 의상) + 자연문 200~400자. 작풍 중립 — 골격·비율·특징점 중심으로,
  채색·묘사 기법의 언어 없이 쓴다.
- **성격**: 축 3개 내외 + 행동 원칙 5~8개("~한 상황에서는 반드시/절대 ~" 형식). 평범한 캐릭터일수록 원칙을 작고 구체적으로 쓴다.
- **말투**: 규칙 5개 내외 — 어미, 말버릇, 금기 표현, 상대별 호칭.
- **동작·연기 노트**: 움직일 때만 드러나는 특성. 이미지가 못 전하는 것을 글로 남기는 자리다.
- **트리거 토큰**: `ch_` + 이름에서 도출한 3~6자(영문 소문자·숫자·언더스코어). 전 팩에서 유일하고, 한 번 정하면 바꾸지 않는다.

### canon.json
canon.md 에서 기계로 검사할 수 있는 부분만 옮긴 것. 두 파일이 같은 사실을 말하는지 보는 감사 2단(judge)은 **(예정)**이다.
`token`은 `pack.json.token`과 같아야 한다. 다르면 1단 감사 오류이며 자동 정본도 쓰지 않는다.

```json
{
  "name": "테토",
  "token": "ch_teto",
  "speech": {
    "register": "존댓말",
    "banned": ["ㅋㅋ", "ㅎㅎ", "대박"],
    "banned_patterns": ["(?<![가-힣])헐(?![가-힣])"],
    "scripts_banned": ["latin", "han"]
  },
  "elements": {
    "A1": {"label": "이름·정체성", "keys": ["물방울"]},
    "A2": {"label": "비 오는 날만 영업", "keys": ["비 오는 날만"]}
  }
}
```

- `speech.register`: `존댓말` | `반말`, 또는 상대에 따라 다르면 `{"default": "존댓말", "by_situation": {"아이": "반말"}}`.
  캐릭터 목소리 항목의 문장 끝을 이 기준으로 검사한다 — 항목의 `situation` 에 `by_situation` 의 태그가 있으면 그 값, 없으면 `default`.
  한 장면에 상대가 둘 이상이라 기준이 갈리는 항목은 경고로만 남긴다.
- `elements`: 정본 요소(필드·원칙)의 코드 → 이름과 핵심 사실 키워드. 코드는 항목의 `source_fields` 와 커버리지 맵이 쓴다.
  `keys` 의 키워드는 전체 항목에서 최소 3번 나와야 한다 (패러프레이즈 하한).

### dataset/items.jsonl
한 줄에 항목 하나. kiln 계약의 필드를 전부 가진다.

```json
{"id": "teto-f2-001", "character": "ch_teto", "format": "시연", "voice": "char",
 "source_fields": ["A1", "A11"], "situation": ["가게", "손님"], "prompt": "…", "response": "…",
 "origin": {"mode": "semi", "from_job": "job_…", "edited": false}}
```

- `format`: `1인칭 진술` | `시연` | `서술 문서` | `경계`.
- `voice`: `char`(캐릭터 발화) | `narr`(3인칭 서술). 없으면 형식의 기본값 — `서술 문서`는 `narr`, 나머지는 `char`.
  서술형 질문("~하면 어떻게 할까")에 3인칭으로 답하는 시연 항목은 `narr` 를 단다.
- `character`: 팩의 트리거 토큰 하나로 고정.
- `source_fields`: `canon.json` 의 `elements` 코드. 셀 집계·항목 판정에 쓴다.
  현재 재실행 필요는 항목별이 아니라 원본 파일 단위다. 정본이 바뀌면 items 파일을 재검수·재생성해 써야 한다.
- `situation`: 태그 레지스트리(`$WORLD_MAKER_PACKS/_tags.json`, 축 → 값 목록)에 있는 값만.
- `origin`: 항목의 창작 모드와 출발 생성 작업. 없으면 `manual` 로 본다 (파일럿 항목 포함).
  파일 편집 API는 이 표시를 고쳐 쓰지 않으므로 `mode: auto`만으로 사람이 고치지 않았다고 판단하지 않는다.
  감사 수정의 `generate.untouched_auto`는 같은 팩의 성공한 자동 items 작업과 그 초안 `dataset/items.jsonl`을 찾아,
  같은 id의 항목이 지금 항목과 JSON 값 전체로 같을 때만 참이다. 초안·출처가 없거나 본문·origin 등 어떤 값이라도 다르면 보호한다.

### dataset/eval.jsonl
kiln 계약 그대로: `{id, type, question, checklist}`, `type` 은 `재현` | `적용` | `경계`.
고정 30개 — 재현 15, 적용 10, 경계 5. 평가 문항은 학습 항목 생성의 입력으로 쓰지 않는다.

### dataset/coverage.json
```json
{
  "format_totals": {"1인칭 진술": 50, "시연": 102, "서술 문서": 50, "경계": 30},
  "cells": {"A1": {"1인칭 진술": 6, "시연": 5, "서술 문서": 6, "경계": 0}},
  "pairs": {"A8+A9": {"시연": 8}},
  "voices": {"시연": {"char": 72, "narr": 30}},
  "shared_boundary": 8
}
```
- `cells`: 정본 요소 × 형식의 배정 수. 칸 하나가 **셀**이다. 배정이 빈 셀은 생성되지 않은 것이다.
  항목은 `source_fields` 의 요소마다 한 번씩 센다 — 출처가 둘인 항목은 두 셀에 다 들어간다.
- `pairs`: 원칙의 경계 셀 — 두 요소가 맞닿는 상황의 배정 수. `source_fields` 에 두 요소가 다 있는 항목을 센다 (`cells` 에도 들어간다).
- `voices`: 형식 안의 목소리 배분. 서술형 질문에 3인칭으로 답하는 시연(`narr`)의 몫을 여기서 정한다.
- `shared_boundary`: 전 캐릭터 공통 경계 질문 뼈대(`$WORLD_MAKER_PACKS/_boundary.json`)에서 온 항목 수.
  그런 항목은 `skeleton` 필드에 뼈대 id 를 단다. 요소 셀에도 들어간다.
- 사람용 표는 이 파일에서 만든다. 표를 손으로 고치지 않는다.

### dataset/scoring-groups.json
체크리스트 키워드 → 동의 표현 목록 (`{키워드: [동의 표현]}`). 이름 테스트에서 이 팩의 그룹으로 v2 점수를 계산한다.
공백을 지운 답변에 키워드의 동의 표현(공백 제거) 중 하나라도 들어 있으면 적중이다. 자동 eval 생성은 평가 문항과 이 파일을 짝으로 판정·저장한다.
파일은 감사와 학습 모두 필수다. **감사는 체크리스트 키워드의 그룹 누락을 경고로만 보지만, 학습은 접수 400 오류로 본다.**
따라서 감사 ok여도 학습 계약 오류가 날 수 있다. 학습은 문항 id·키워드를 짚어 알려 주며, 빈 표현 목록이나 공백뿐인 표현도 거부한다.

### refs/refs.json
```json
{"refs": [{"job": "job_…", "name": "0000.png", "sha256": "…", "role": "anchor"}]}
```
`job`은 결과 작업 id, `name`은 그 작업의 `outputs[].name`, `sha256`은 결과 파일의 해시, `role`은 역할 문자열이다.
`refs/refs.json`은 원본으로 남고 감사는 원본의 기록 해시와 실제 바이트를 대조한다. 레퍼런스 이미지 사본을 팩 폴더로 복사하는 기능은 없다. 사본 복사의 새 자리는 시각 단위를 만드는 별도 Goal에서 정한다.

### 공통 레지스트리 (팩 루트)
- `_tags.json`: `{axes: {축: [문자열]}}`.
- `_boundary.json`: `{skeletons: [{id: 문자열, ...}]}`.
- `_worlds.json`: `{worlds: [{id, name, genre, lore, cast: {팩 id: "home"|"cameo"}}]}` — 세계관 목록과 출연진.
  id는 영문 소문자·숫자·`_`·`-` 1~32자(첫 글자는 영숫자)로 바뀌지 않는 식별자이고, name은 비지 않는다. id와 name은 각각 겹치지 않는다.
  `cast`는 있는 팩만 가리킨다. `home`(소속)은 팩마다 한 세계뿐이고 `cameo`(까메오)는 여러 세계에 둘 수 있다.
  생성·감사의 입력이 아니다. 세계의 값은 접수 때 `slots`로 고정되므로, 뒤에 고치거나 지워도 이미 접수한 실행과 만든 팩은 그대로다.
  세계를 지정해 만든 팩은 생성 직후 그 세계의 `home`이 된다(그사이 세계가 지워졌으면 팩만 남는다).
- `user`·`agent` 모두 같은 API로 읽고 쓴다. 레지스트리는 팩 버전 밖이지만 S5 감사의 최신성 판정에 포함한다.

## 3. 단계와 작업

사람과 Muse를 포함한 agent는 같은 작업으로 단계를 움직인다 (api.md 작업 모델). 현재 게이트가 달린 kind는 없다. 확인 대기·확인·거절의 게이트 장치는 남아 있다.

### 창작 3모드
컨셉·정본·커버리지 맵·학습 항목·평가/동의 표현은 원본마다 세 모드 중 하나로 만든다.
레퍼런스·체크포인트 선정 원본의 수동 편집은 가능하지만, S3·S4의 자동·반자동 선정기는 아직 없다.
모드는 원본을 만들 때 고르고, 만든 모드는 `pack.json`(생성 항목은 `origin`도)에 남는다. 원본마다 다른 모드를 써도 된다.

| 모드 | 흐름 | 사람이 하는 일 |
| --- | --- | --- |
| **자동** (`auto`) | `factory.generate`가 만든다 → 항목·구조 등 자동 판정 통과분을 원본에 쓴다 → 전체 팩 감사 | 개별 접수 또는 `pipeline.run`에 맡김 |
| **반자동** (`semi`, 기본값) | `factory.generate` 가 초안을 결과 파일로 낸다 → 운전자가 고쳐 원본에 쓴다 → 감사 | 초안 수정·확정 |
| **수동** (`manual`) | 운전자가 원본에 직접 쓴다 → 감사 | 전부 작성 |

- 어느 모드든 원본은 같은 전체 팩 감사를 지난다. 자동 저장 전 판정은 아래 작업 kind 절의 규칙이며 전체 감사와 구분한다.
- 운전자는 사용자 또는 Muse를 포함한 agent다. 접수·취소의 권한은 같고 별도 주체로 나누지 않는다. 반자동의 수정·확정과 레퍼런스·체크포인트 선택은 게이트가 아니다.
- 평범함은 결함이 아니다. 자동 모드는 세계의 인구를 채우는 데 쓴다. 주연에는 반자동 이상을 쓴다 —
  감사는 모순은 잡아도 평범함은 못 잡는다.

| 단계 | 원본 | 자동·반자동의 생성 | 감사·판정 |
| --- | --- | --- | --- |
| S1 컨셉 | `concept.json` | `factory.generate` (target `concept`) — 후보 여러 장 | 형식 검사 |
| S2 정본 | `canon.md` + `canon.json` | `factory.generate` (target `canon`) | 2단 정본 내부 정합 (예정) — `factory.audit` 은 데이터까지 갖춘 S5 감사다 |
| S3 시각화 | `refs/refs.json` | `factory.screen` — 대량 생성 → 얼굴 임베딩 → 선정 (auto) | 앵커 감시 |
| S4 고정 | `identity/<style>/selection.json` | `factory.train_identity` — 학습 → 체크포인트 점수 → 선택·LoKr 설치 (auto) | 시각 판정 (예정) |
| S5 데이터 | `dataset/`의 `coverage.json`, `items.jsonl`, `eval.jsonl`, `scoring-groups.json` | `factory.generate` (target `coverage` / `items` / `eval`) | `factory.audit` |
| 학습·판정 | 원본 변경 없음 | `kiln.bake` — 빌드·Colab 학습·이름 테스트·회수, `resume`으로 이어 학습 | S5 확정 필요, 게이트 없음 |

S3·S4의 예정 설계는 선정안(최대 군집에서 앵커 유사도 순 / 유사도 정점 직전 체크포인트)을 자동으로 쓰거나 반자동으로 고치는 것이다.
현재 S3·S4는 수동 원본만 기록하며, 캐릭터 도달과 학습에 두 단계 원본이 필수인 것은 아니다.

### based_on과 단계 상태

윗단계는 아래 표 하나로 정한다. 수동 쓰기는 쓰는 순간 기록된 윗단계 SHA-256을,
생성 작업에서 온 쓰기는 그 작업의 `conditions.inputs`와 함께 생성한 윗단계 초안의 SHA-256을 `based_on`에 남긴다.
따라서 오래된 입력으로 만든 초안을 채택해도 최신 원본으로 만든 것처럼 취급하지 않는다.

| 원본 | 윗단계 |
| --- | --- |
| `concept.json` | 없음 |
| `canon.md`, `canon.json` | `concept.json` |
| `refs/refs.json`, `dataset/coverage.json`, `dataset/eval.jsonl` | `canon.md` + `canon.json` |
| `dataset/items.jsonl` | `canon.md` + `canon.json` + `dataset/coverage.json` |
| `dataset/scoring-groups.json` | `dataset/eval.jsonl` |
| `identity/<style>/selection.json` | `refs/refs.json` |

- 재실행 필요: `based_on`이 지금 기록된 윗단계 해시 집합과 다르거나, 윗단계가 재실행 필요인 원본.
  쓴 뒤에 윗단계가 새로 생긴 경우도 집합이 달라진다. 같은 바이트의 해시는 같으므로 출처·시각만 바뀌어서는 아래가 무효화되지 않는다.
- 단계의 원본이 하나도 없으면 `미시작`, 있는 원본 중 하나라도 재실행 필요면 `재실행 필요`, 필요한 원본이 다 있으면 `확정`, 일부만 있으면 `진행 중`이다.
  S4는 기록된 작풍별 selection 원본들을 대상으로 하며 하나도 없으면 미시작이다.
- S5는 네 원본이 다 있고 낡지 않아도, 마지막으로 **성공한 작업** `factory.audit`이 지금 팩 버전에서 `ok`여야 확정이다.
  마지막 감사는 성공한 감사 작업 중 `created_at`(접수 시각)이 가장 최근인 것으로, 보관한 작업도 포함한다.
  그 작업 매니페스트 `inputs`의 `_tags.json (팩 루트)`·`_boundary.json (팩 루트)` 해시도 현재 레지스트리(없으면 `null`)와 같아야 한다.
  조건이 안 맞으면 S5는 `진행 중`이다(원본이 낡으면 `재실행 필요`가 우선). 감사 작업 성공과 감사 `ok`는 다르다.
- 레지스트리 변경은 S5의 감사 최신성을 바꾸지만 그 자체로 팩 버전을 바꾸지 않는다.

### 엔드포인트
아래 API는 `user`·`agent`가 함께 쓰며 `runtime`은 403이다. 쓰기는 비용 없는 기록이라 즉시 처리한다.

- `POST /packs` — `{concept, token, mode?, from_job?}` → 201 + 팩 상세. 기본 `mode=manual`.
  `concept`의 name·identity·place는 비어 있지 않은 문자열, seeds는 비어 있지 않은 문자열 2~3개, slots는 선택 문자열 객체다.
  토큰은 `ch_` + `[a-z0-9_]{3,6}`이며 이름에서 도출한다. 형식·토큰 규약 오류는 400, 토큰 디렉터리가 이미 있으면 409다.
  `concept.json`을 첫 원본으로 만든다. `manual`은 `from_job`을 받지 않는다. `auto`는 이 API에서 거부하며 생성 작업만 내부 저장소로 만든다.
  `semi`는 성공한 target `concept` 생성 작업의 `from_job`이 필수다. 후보 `concepts.json`의 어떤 `concept`과도 객체가 같지 않으면 `edited=true`다.
- `GET /packs` — `[{id, name, token, version, stages, stale}]`. `stages`는 S1~S5 → `미시작 | 진행 중 | 확정 | 재실행 필요`.
  `stale`은 재실행 필요 원본 경로 목록이다.
- `GET /packs/:id` — pack.json 필드 + `stages`, `stale`, `last_audit`, `runs`, `last_run`.
  `last_audit`은 마지막으로 성공한 감사 작업의 `{job, pack_version, ok, errors, warnings}`(뒤 둘은 개수), 없으면 `null`.
  `runs`는 `meta.json`이 게시된 런을 `at` 오름차순으로 나열한다. 항목은 `{run, job, at, pack_version, dataset_version, model, gpu, verified, pass, round, resumed_from}`다. `round`는 처음 학습 1, 이어 학습은 앞 런 + 1이며 `resumed_from`은 앞 런 id 또는 `null`이다.
  `last_run`은 그 마지막 항목 또는 `null`이다. `GET /packs` 목록에는 런을 더하지 않는다.
- `GET /packs/:id/files/<path>` — 원본 바이트 + 응답 헤더 `X-Sha256`.
- `PUT /packs/:id/files/<path>?mode=&from_job=` → 200 + 팩 상세.
  경로는 `concept.json`, `canon.md`, `canon.json`, `refs/refs.json`, `dataset/{coverage.json,items.jsonl,eval.jsonl,scoring-groups.json}`,
  `identity/<style>/selection.json`뿐이며 style은 `[a-z0-9][a-z0-9_-]*`다. 다른 경로는 400이다.
- `GET /pack-registry/_tags.json|_boundary.json|_worlds.json` — JSON 바이트 + `X-Sha256`.
- `PUT /pack-registry/_tags.json|_boundary.json|_worlds.json` → 200 + `{name, sha256, bytes}`. 2절의 레지스트리 모양이 틀리면 400이다.

**PUT 공통 헤더와 덮어쓰기 방지**
- `X-Sha256`: 보낼 본문 **바이트**의 SHA-256이 필수다. 본문과 다르면 422이고 쓰지 않는다.
- `X-Base-Sha256`: 편집을 시작한 기존 내용의 SHA-256이 필수다. 새 파일이면 빈 문자열 헤더를 보낸다.
  지금 기록(레지스트리는 현재 바이트)과 다르면 409이고 쓰지 않는다. 헤더 누락은 400이다.
  UI와 Muse가 같은 파일을 편집할 때 나중 쓰기가 앞 쓰기를 덮지 않게 한다. 409 뒤 최신 GET을 읽고 작성값과 합쳐 다시 판단한다.
- 원본 PUT은 `manual`(기본)·`semi`만 받는다. `auto`는 400이고 `factory.generate`만 쓴다.
- `semi`는 같은 팩에 대한 성공한 `factory.generate`의 `from_job`과 같은 경로 이름의 초안 결과가 있어야 한다.
  그 경로가 작업의 `conditions.inputs`에도 있으면 현재 기록 해시가 그 입력 해시와 같아야 한다. 아니면 409다.
  이는 생성 도중 고친 기존 items가 초안 채택으로 지워지는 것을 막는다. 윗단계만 바뀌었다면 채택은 가능하되 based_on에 따라 낡음이 드러난다.
- 수동의 `from_job`은 거부한다. semi의 `edited`는 초안 바이트와 다른지로 정하며 원본은 `outputs/<job>/files/<원본 경로>`와 대조한다.

### 작업 kind
- `factory.generate` — params `{target, mode?, pack?, cells?, slots?, world?, count?, fix?}`. 세션 불필요, **줄 `factory-gen`**.
  - `world`(세계 id)는 concept·world 단계에만 준다. 그 세계의 지금 genre·name·lore를 접수 때 `conditions.slots`로 고정하고
    (함께 준 비지 않은 `slots`가 그 위를 덮는다) `conditions.world`에 id를 남긴다. 없는 세계는 400이다.
    concept에서는 만든 팩이 그 세계의 `home`이 된다(auto는 생성 때, semi는 그 작업으로 `POST /packs` 할 때).
  - target `world`는 세계관 하나를 쓴다. pack·cells·fix 없이 `slots`(씨앗)와 선택 `world`만 받고, 초안은 `world.json`
    (`{name, genre, lore}`)이다. semi는 초안만 남긴다. auto는 `world`가 없으면 새 id(`w_` + 6자)의 세계를 넣고,
    있으면 그 세계의 genre·lore만 바꾼다(name·cast는 그대로). lore가 비었거나 이름이 겹치면 `rejected`로 남기고 쓰지 않는다.
  `target`: `concept` | `canon` | `coverage` | `items` | `eval`. `mode`: `auto` | `semi`(기본).
  `count`는 양의 정수(기본 1), `slots`는 `{genre?: 문자열, world?: 문자열, lore?: 문자열}`이다. 생성 명령 미설정은 접수 400이다.
  concept에서 비지 않은 채로 준 슬롯은 응답이 적은 값 대신 접수 값 그대로 각 후보의 `concept.slots`에 남는다.
  concept에는 pack·cells를 주지 않고, 나머지는 pack이 필요하다. cells는 items의 `[{element, format}]` 선택 목록이다.
  - 입력: canon ← concept, coverage ← canon.md+canon.json, items ← canon 두 파일+coverage+기존 items+두 레지스트리,
    eval ← canon 두 파일. items에서 기존 items는 없어도 되고 `_tags.json`은 필수, `_boundary.json`은 선택이다.
    concept은 slots만 받는다. 학습 항목과 평가 문항은 서로의 입력이 아니다.
  - items는 지금 빈 셀(배정 − 실제)을 계획한다. 두 요소 경계 셀의 남은 몫은 단일 요소 몫에서 먼저 예약한다.
    cells를 주면 그중 선택한 셀만 계획하며 이미 찼거나 배정 없는 셀은 400이다. 새 항목에 `origin`을 단다.
  - 접수 시 `conditions`에 `{target, mode, backend: {argv, model}, template_sha256, inputs: {경로: sha256},
    registry: {이름: sha256|null}, expect: {입력·대상 경로: sha256|null}, count, cells?, slots?, fix?}`를 고정한다.
    내부 `plan`에는 템플릿 본문 스냅샷을 둔다. 실행 전 입력·레지스트리·대상이 달라지면 실패한다.
    백엔드 호출 전 체크포인트를 남겨, 호출 이후 중단·재개한 작업은 명령을 다시 부르지 않고 실패한다(새 작업을 접수한다).
  - 반자동: 원본과 pack.json을 건드리지 않고 `result={drafts: [초안 경로]}`. 채택은 원본 PUT 또는 concept의 POST /packs로 한다.
  - 자동: 아래 판정의 통과분만 저장하고 `result={written: [경로 또는 새 팩 id], rejected: [{id, reasons}]}`.
    모두 탈락해도 작업은 성공이고 written은 빈 목록이다. 탈락이 있으면 `rejected.json`도 남긴다.
    JSON 해석 실패·객체가 아닌 답·concepts/eval/items 목록 모양 오류도 자동에서는 `written: []`, `rejected: [{id: target, reasons: [사유]}]`로 성공이다. 이때 초안·questions는 없고 `prompt.md`·`response.txt`·`rejected.json`·매니페스트만 남는다. 반자동의 읽을 수 없는 답은 작업 실패다. 생성 명령의 실행 불가·비정상 종료·기한 초과는 두 모드 모두 작업 실패다.
    concept은 후보 순서대로 형식·토큰 규약·중복을 검사해 거절 사유를 남기고, 첫 성공 후보로 **팩 하나**만 만든다.
    나머지는 저장 잠금 안에서 입력·대상 원본의 실제/기록 해시와 레지스트리를 다시 대조해 바뀌었으면 원본을 쓰지 않고 실패한다.
    사용자 편집을 생성 결과로 덮지 않기 위한 대조다.
  - 자동 판정: canon은 canon.json 구조·팩 토큰 일치·비어 있지 않은 canon.md, coverage는 감사와 같은 구조 검사.
    items는 감사의 단일 항목 판정에 id/본문 중복과 계획한 셀 몫을 더해 통과분만 기존 items 뒤에 붙인다.
    eval은 필드·id 중복·유형별 개수(15/10/5)와 모든 체크리스트의 동의 표현 그룹을 함께 보며 두 파일을 짝으로만 쓴다.
    자동 쓰기가 전체 팩 감사 `ok`를 대신하지는 않는다. S5 확정에는 별도 `factory.audit`이 필요하다.
  - 결과: `prompt.md`, `response.txt`, 원본과 같은 이름의 초안, `questions.json`, SHA-256 매니페스트.
    items 초안은 접수 때 기존 파일 + 모든 새 항목인 **전체 파일**이고, 자동 통과분만 쓴 원본과 다를 수 있다.
    concept 초안은 `concepts.json = [{concept, token}]`이다. 생성기는 이름에서 도출한 토큰을 후보마다 함께 낸다.
  - 정본 질의는 응답 `questions`를 `questions.json`으로 남긴다(없으면 `[]`). 템플릿이 요구하는 모양은
    `[{element, kind: 모순|공백|도메인 지식, note, items}]`이다. 운전자가 S2 재검수에 쓰는 목록이며, 이 질의 목록을 자동으로 해결하는 기능은 없다(아래 감사 오류의 items 교체와 별개다).
  - 생성 백엔드·응답 형식은 아래 설정 절을 따른다.
- `factory.audit` — params `{pack}`. 세션 불필요, 줄 `factory`. 4절의 감사를 돌려 결과 파일 `audit.json` 과 셀 표 `cells.md` 를 낸다
  (결과 매니페스트에 SHA-256). `result` 에 `{pack_version, ok, errors, warnings}` — 오류·경고는 개수, 목록은 `audit.json`.
- `kiln.bake` — params `{pack, model?, gpu?, resume?, session_id?}`. 맞는 세션 필요, **줄 `gen`**, 게이트 없음. user·agent 모두 접수·취소한다.
  - 지금 팩 버전·지금 레지스트리에서 감사 ok인 **S5 확정** 팩만 받는다. 열린(`queued`·`running`) 학습은 하나다.
    모르는 모델·GPU, 학습 계약 오류(그룹 누락 포함)는 Colab 호출 없이 접수 400이다.
  - 모델 목록·기본 모델/GPU·학습 설정의 정본은 `colab/kiln.json`이며 허용 GPU 목록은 `colabcli.GPUS`다. 기본은 `Qwen/Qwen3-8B`·`A100`이며,
    `Qwen/Qwen2.5-7B-Instruct`와 `Qwen/Qwen3-14B`도 허용한다. 선택 목록은 `GET /kiln/profile`에서 읽는다.
  - 접수 때 `conditions`에 팩 버전·데이터셋 버전·모델·GPU·학습 설정과 네 입력의 SHA-256을 고정한다.
    실행 전 원본이 달라지면 실패한다. 세션 선택·필요하면 열기 → 빌드·이어 학습 어댑터의 크기·SHA-256 대조 → GPU를 학습으로 넘기기 → 사이드카로 자료 올리기 → 기준선 평가·학습·어댑터 평가 → 회수 → 재계산 검증·런 등록 순이다.
  - `resume`은 지금 팩 버전·같은 모델의 마지막 런 id이며, `verified: true`, `pass: false`여야 한다. 아니면 Colab 호출 없이 접수 400이다.
     `conditions.round`는 처음 1, 이어 학습은 앞 런 + 1이다. `conditions.resume`은 `{run, adapter: {sha256, bytes}}` 또는 `null`이며 `train`에는 이어 학습일 때 `epochs=resume_epochs`를 넣고 `resume_epochs` 키는 넣지 않는다.
     새 런의 `meta.json`과 팩 상세의 런 요약에 `round`·`resumed_from`을 남기고 앞 런 폴더는 바꾸지 않는다.
     PC 어댑터가 메타의 크기·해시와 다르면 학습 실행 전에 실패한다. 사이드카로 `/content/kiln/<작업 id>/`에 올리며 SHA-256을 대조한다. 실패하면 작업 프로세스 종료를 요청하고 런은 등록하지 않는다.
     원격 스크립트는 GPU 확인 → 어댑터 확인·풀기 → 설치 → 모델 로드 → 기준선 평가 → 이어 학습 → 어댑터 평가 → 저장 순이다.
     tar는 `adapter/` 아래의 파일·디렉터리만 허용하며 어긋나면 `error.json {phase: resume}`으로 끝나고 설치·모델 로드를 하지 않는다. 이 오류는 재시도하지 않는다.
     기준선은 매 회차 다시 평가한다. `results.json` 헤더의 `resume_sha256`은 앞 어댑터 해시 또는 `null`이다.
  - 사이드카가 기본 Python으로 학습 프로세스를 띄운다. unsloth를 import할 수 없으면 설치하고 기반 모델을 받는다.
     별도 학습 런타임·환경·colab 명령·GPU 재시도는 없다. 세션 선택·자동 시작은 spec/api.md의 세션 공통 계약을 따른다.
     다른 GPU 프로세스의 종료 확인 뒤 학습하고, 완료 뒤 세션은 활성으로 남는다. 실패·취소 때는 해당 학습 프로세스만 종료 요청한다.
  - 60초(kiln_poll)마다 이 작업의 종료·done/error/결과 없음을 읽는다. 종료 뒤 결과 없음은 종료 코드로 실패한다.
     상태를 GONE_AFTER(3)번 연속 못 읽으면 실패하고, 내려받기 실패도 그 횟수 안에서 다시 시도한다. 앞 회차 폴더는 읽지 않는다.
  - 결과는 `{pack, run, pack_version, dataset_version, model, gpu, gpu_name, verified, pass, by_type, train_seconds, cu_used}`다.
     cu_start·cu_end는 학습 시작 전·회수 뒤 계정 잔액(실패하면 null)이며 CU 차이는 다른 런타임 사용분이 섞인다.
     메타·결과에 attempts·billing_verified·요금 확인 필드는 없다. 끝에 런타임 해제·0/hr 확인을 하지 않는다.
     결과 파일은 report.md·results.json·integrity.json·run.json과 매니페스트다. 어댑터 서빙 API는 없다.
  - 재개 train·collect는 기록한 세션에 종료를 요청하고(닿지 않으면 로그만) 다시 접수 안내로 실패한다.
     collected는 세션 없이 PC 자료로 마친다. 자세한 실패·재개 계약은 spec/api.md를 따른다.
- `factory.screen` — params `{pack, style?, session_id?}`. S2 확정 필요, 팩마다 열린 시각 작업 하나. 6절.
- `factory.train_identity` — params `{pack, style?, pick?, download?, fetch?, session_id?}`. S3 확정·같은 작풍의 refs 필요. `pick`(정수 step)은 학습 없이·세션 없이 기록된 회차의 받은 체크포인트를 설치한다. `download`(스텝 목록)는 끝나면 자동 선택과 함께 받을 체크포인트, `fetch`(스텝 목록)는 학습한 세션이 살아 있는 동안 런타임에 남은 체크포인트를 더 받는다(spec/api.md `dataset.train`과 같다). 6절.

### 생성물 수정 (`factory.generate`의 `fix`)

`fix`는 앞 작업 id 문자열이며 `mode: auto`에서만 받는다. 프롬프트의 `fix` 키는 지정했을 때만 있다.

- **탈락한 생성물**: 같은 target·pack의 성공한 자동 `factory.generate`이며 `result.rejected`가 비어 있지 않아야 한다. concept은 양쪽 모두 pack이 없어야 한다. 없는 작업·다른 kind·실패·반자동 작업 등은 400이다.
  `conditions.fix = {job, kind: rejected, sha256}`로 앞 `rejected.json` 해시를 고정한다. 실행 때 달라지면 백엔드를 부르지 않고 실패한다.
  프롬프트에는 `fix.rejected`(사유와 탈락물)가 들어간다. items의 `rejected.json`에는 `{id, reasons, item}`으로 탈락 항목 본문도 남지만 `result.rejected`에는 `{id, reasons}`만 있다.
  items 외에는 앞 초안의 이름과 본문을 `fix.drafts`로 준다(concept은 `concepts.json`). items는 초안을 주지 않는다. 읽을 수 없는 응답으로 초안이 없으면 `drafts` 대신 `fix.response`에 앞 `response.txt` 본문을 준다.
  판정·저장은 일반 자동 생성과 같고, items는 `generate.empty_cells`가 계산한 남은 빈 셀만 계획해 통과분을 덧붙인다.
- **저장 후 감사 오류**: 같은 팩의 지금 버전을 감사한 성공한 `factory.audit`이고 `result.ok: false`여야 한다. target은 items, `cells`는 지정하지 않아야 하며 `generate.untouched_auto`가 참인 현재 항목이 하나 이상이어야 한다. 아니면 400이다.
  `conditions.fix = {job, kind: audit, sha256}`로 `audit.json` 해시를 고정하고 `conditions.cells = []`다. 실행 때 해시가 달라지면 백엔드 호출 전에 실패한다. 프롬프트의 `fix.audit_errors`는 그 감사의 오류 목록이고 현재 항목 전체도 기존 입력으로 준다.
  응답 items는 새로 붙일 항목이 아니라 교체 목록이다. 현재 id이고 고치지 않은 자동 항목이어야 하며, `format`·목소리·`source_fields` 집합·`skeleton` 값을 유지하고 `check_item`을 통과해야 한다. 응답 id 중복과 교체 후 전체의 정규화한 prompt/response 중복도 탈락이다.
  사람이 썼거나 반자동으로 채택했거나 자동 생성 뒤 고친 항목은 교체하지 않는다. 항목 수·순서·형식/셀/목소리/공통 뼈대 집계는 변하지 않는다.
  초안은 응답의 교체를 적용한 전체 파일이며, 원본은 통과한 교체만 적용한 전체 파일이다. 교체하지 않은 줄은 공백·줄바꿈까지 보존한다. 통과가 없으면 원본·pack.json을 쓰지 않는다.
  교체 항목의 초안·원본에는 `{mode: auto, from_job: 이 작업 id, edited: false}`의 origin을 같게 달아 다음에도 내용 대조할 수 있다. 쓰기는 `Packs.write_auto`의 입력·대상·레지스트리 대조를 그대로 거친다.

### 무인 실행 (`pipeline.run`)

- `POST /jobs {"kind": "pipeline.run", "params": {"slots": {"genre": "판타지", "world": "비 오는 항구"}, "through": "character"}}`로 접수한다. params는 `{pack?, slots?, world?, through, model?, gpu?}`이며 pack·slots·world 가운데 정확히 하나를 준다. world는 `_worlds.json`의 세계 id로, 컨셉 생성에 그대로 넘겨 만든 팩을 그 세계 소속으로 둔다. slots는 `{genre?: 문자열, world?: 문자열, lore?: 문자열}`이고 생성 명령 설정이 필요하다. pack은 있는 팩이어야 한다.
- `through`는 `kinds/pipeline.py`의 `STOPS = ("character", "bake")` 중 하나다. character에는 model·gpu를 주면 400이다. bake의 model·gpu는 학습과 같은 `profile.resolve`로 확인하며, 생략하면 `colab/kiln.json`의 기본값을 쓴다. 같은 팩의 열린 pipeline.run도 400이다.
- 세션 불필요, 게이트 없음, 줄 `pipeline`에서 한 번에 하나씩 돈다. user·agent 모두 접수·취소하며 자식도 실행의 `created_by`로 `World.submit`한다.
- `conditions = {through, model, gpu, tries, bake_rounds}`다. character의 model·gpu는 null, tries는 `World.pipeline_tries`(3), bake_rounds는 `1 + World.bake_more`(기본 3)다.
- 실행은 팩 파일을 직접 읽거나 쓰지 않는다. `Packs.get`과 자식 결과로 다음 일을 고르며 생성·감사·학습 판정은 각 kind가 한다. 자식 완료는 변경 허브의 `wait`로 기다리고 타이머 조회하지 않는다.

팩의 지금 상태를 위에서부터 보고 처음 맞는 일을 한다. 자식이 끝나면 처음부터 다시 본다.

| 지금 상태 | 단계와 자식 |
| --- | --- |
| 슬롯 시작이고 팩이 없음 | concept: 자동 생성, written의 첫 팩 id를 runtime.pack에 기록 |
| 재실행 필요 원본이 있음 | 그 경로와 함께 멈춤 |
| 정본 두 파일이 없음 | canon: 자동 생성 (한 파일만 없으면 멈춤) |
| coverage가 없음 | coverage: 자동 생성 |
| `generate.empty_cells`가 남음 | items: 자동 생성 |
| eval·scoring-groups가 없음 | eval: 자동 생성 (한 파일만 없으면 멈춤) |
| S5가 확정이 아님 | audit: 전체 감사. 이 실행이 지금 버전을 감사해 오류였다면 repair: 그 감사 id를 fix로 자동 items 수정 후 재감사 |
| S5 확정 | 캐릭터 도달 |

이미 있는 원본은 다시 생성하지 않고 재실행 필요 원본·사람이 쓴/고친 자료를 덮지 않는다. 감사 ok 뒤에도 S5가 확정이 아니면(레지스트리 변경 등) 멈춘다.

- concept·canon·coverage·eval은 written이 빈 호출을 세어 tries(기본 3)번이면 멈춘다. items는 written이 비면 세고 하나라도 쓰면 0으로 돌리므로 3번 연속 진전이 없으면 멈춘다. 따라서 items는 진전이 있으면 3번보다 많이 호출할 수 있다. 읽을 수 없는 응답도 저장 못 한 호출에 든다.
- 같은 단계 재접수 때 직전 생성 자식에 rejected가 있으면 그 작업을 fix로 준다(items에서 일부 통과했어도 같다). repair는 접수할 때마다 세며 3번 수정 뒤의 감사도 오류면 멈춘다. 3이라는 한도는 사람 결정이고 이 세기 방식은 현재 구현 규칙이다.
- 자식 접수 거부·failed·cancelled는 실행 실패로 멈추며 그 오류를 다시 시도하지 않는다. 생성 명령 실패는 여기에 들고 GPU 할당 다시 요청은 session.start 안에서 한다.
- 멈춤은 `runtime.stop = {at: 단계, reason: 사유, job: 근거 작업 id 또는 null}`과 작업 오류에 남는다. 저장된 원본은 그대로다. 성공 결과는 `{pack, through, reached, steps: [{step, job, outcome}], run}`이며 character의 run은 null, bake의 run은 합격 런 id다.
- 실행 취소는 열린 자식에도 `World.cancel`을 요청한다. 서버 종료는 서버 종료 사유로 실패하되 자식은 건드리지 않는다. 강제 종료 뒤 runtime.child가 남은 실행이 다시 돌면 그 자식부터 기다려 같은 단계를 중복 접수하지 않는다.

캐릭터 도달 뒤 through가 bake면 마지막 런을 아래 순서로 본다.

| 마지막 런 상태 | 다음 일 |
| --- | --- |
| 런 없음 또는 옛 팩 버전 | 처음 학습 |
| 지금 팩 버전이고 합격 | 성공 (모델을 바꿔 요청했어도 합격을 먼저 봄) |
| 지금 팩 버전이고 verified가 거짓 | 판정 없음으로 멈춤 |
| 지금 팩 버전의 불합격이나 모델이 다름 | resume 없이 처음 학습 |
| 같은 모델의 불합격이고 round가 bake_rounds 이상 | 불합격 (N회차)으로 멈춤 |
| 그 밖의 불합격 | 마지막 런을 resume으로 이어 학습 |

열린 kiln.bake가 다른 팩에라도 있으면 `bake-wait`로 기다린다. 처음 포함 3회차까지 불합격이면 멈추며, 같은 팩으로 실행을 다시 접수해도 이 한도는 초기화되지 않는다. 학습 실행 실패 등으로 이어 학습이 중단되면 새 실행은 생성 자식 없이 마지막 불합격 런에서 다시 잇는다. 수동으로 더 학습하는 kiln.bake 한 회차는 이 자동 실행 한도와 별개다.

학습 자식은 같은 세션을 이어 쓴다. 자식 실행 중에는 자식 기록이, 종료 뒤 소비 전까지는 부모 runtime.child가 세션을 묶는다.
소비하는 같은 기록 갱신에서 자식 session_id를 부모에 남기고 다음 명령에 활성 세션이면 전달하므로 유휴 종료 사이에도 묶임이 이어진다.

### 진행 상황 (`GET /pipeline`)

user·agent는 읽을 수 있고 runtime은 403이다. `pipeline.status` 한 곳에서 팩마다 한 줄을 계산해 UI와 API가 공유한다.
각 줄은 `{pack, name, token, version, character, stale, bake, open_bake, run}`이다.
`character`는 S5 확정이고 stale이 없으면 ready, 그 밖은 partial, 팩이 없으면 none이다.
`bake`는 지금 팩 버전의 last_run일 때만 `{run, job, at, round, model, gpu, verified, pass}`이고 아니면 null이다.
`open_bake`는 이 팩의 열린 학습 작업 id 또는 null이다.
`run`은 가장 최근 미보관 실행의 `{job, state, through, slots, world, model, gpu, step, stop, created_at}` 또는 null이다.
팩 연결은 runtime.pack으로 찾고 아직 queued면 params.pack도 본다.
팩이 없는 queued/running 실행도 각각 줄을 만들며, 팩 없이 failed인 실행은 같은 출발점(slots 또는 world)으로 나중 접수된 실행이 없을 때만 보인다.
보관된 작업은 표시 후보가 아니지만 나중 접수 사실은 남아 이전 실패 줄을 다시 나타나게 하지 않는다.

### 로컬 생성 백엔드 설정·응답 계약

서버를 시작할 때 다음 환경 변수를 읽는다. 생성 명령은 사용자가 정한 로컬 명령이며, 모델·키 인증은 그 명령이 관리한다.

| 환경 변수 | 의미 |
| --- | --- |
| `WORLD_MAKER_GEN_CMD` | 문자열 argv의 JSON 배열. 예: `["claude", "-p"]`. 셸 명령 문자열이 아니다. 없으면 generate 접수 400 |
| `WORLD_MAKER_GEN_MODEL` | 선택 모델 식별자. `conditions.backend.model`에 기록만 하며 명령에 인자를 자동 추가하지 않는다. 실제 모델 선택은 명령 argv/설정에서 한다 |
| `WORLD_MAKER_GEN_TIMEOUT` | 유한한 양수 초, 기본 `1800`. 실행 때 서버 설정을 사용한다 |

- 템플릿은 `prompts/factory/{concept,canon,coverage,items,eval}.md` (`Config.prompts_dir`)다.
  접수 때 본문을 스냅샷하고, 실행 프롬프트는 템플릿 + target·token·slots·count·계획 cells·입력 파일 내용·지정했을 때 fix의 JSON이다.
- `argv[0]`은 PATH에서 찾는다. Windows의 `.cmd`·`.bat` 진입점도 실행한다.
  프롬프트 UTF-8 바이트를 표준 입력으로 주고, 표준 출력·오류는 작업 폴더의 `files/response.txt`·`files/stderr.txt`로 받는다.
  stderr는 진단 파일이며 결과 outputs 매니페스트에 자동 등록하지 않는다. 0이 아닌 종료 코드면 실패하고 로그에 stderr 마지막 4096바이트를 남긴다.
- 답은 **JSON 객체 하나**여야 하며 전체를 감싼 `json` 표시의 코드 블록도 받는다. 객체 밖 설명은 받지 않는다.

| target | 응답 키 → 초안 결과 |
| --- | --- |
| `concept` | `concepts: [{concept, token}]` → `concepts.json` |
| `canon` | `"canon.md": 문자열`, `"canon.json": 객체` → 같은 이름 두 파일 |
| `coverage` | `coverage: 객체` → `dataset/coverage.json` |
| `items` | `items: [새 항목]` → 기존 항목까지 합친 `dataset/items.jsonl` |
| `eval` | `eval: [문항]`, `"scoring-groups": 객체` → `dataset/eval.jsonl` + `dataset/scoring-groups.json` |

모든 target에서 선택 `questions`를 함께 받는다. 세부 작성 지시는 각 템플릿에 있다.

- 종료·기한·취소 중 먼저 오는 것으로 깨어나며 프로세스를 주기적으로 확인하지 않는다.
  기한·취소에 살아 있는 명령 트리는 Windows의 `taskkill /T /F /PID`, POSIX의 새 세션 + `killpg`로 끝낸다.
  POSIX는 정상 종료 뒤에도 같은 프로세스 그룹의 남은 자손을 정리한다.
  Windows에서 정상 종료한 부모가 남긴 자손 정리는 범위 밖이다. 출력은 파이프가 아닌 파일이므로 그 자손의 출력 핸들이 줄을 붙잡지 않는다.
  생성 줄 `factory-gen`은 감사의 `factory` 줄과 독립이므로 명령이 멈춰도 감사는 계속 돈다.
- 테스트는 가짜 백엔드와 `sys.executable` Python 스크립트를 쓰며 `sh`에 기대지 않는다.

## 4. 감사 (`factory.audit`)

**1단 — 결정적 검사.** 팩 원본과 팩 루트의 `_tags.json`·`_boundary.json` 만 보고 판정한다. 캐릭터마다 다른 값은 코드에 두지 않는다.
감사한 파일은 전부 SHA-256 과 함께 작업 매니페스트의 `inputs` 에 남는다 — 팩 버전 밖에 있는 팩 루트 파일까지 포함해,
"이 팩 버전에서 ok" 를 같은 입력으로 재현할 수 있다. 깨진 팩(JSON 오류, 타입 오류, 잘못된 정규식, UTF-8 이 아닌 파일)은
작업을 실패시키지 않고 오류로 보고한다.

- 스키마: kiln 필드 전부, `id` 유일, `character` = 팩 토큰, `format`·`voice`·`situation` 값이 허용 목록 안.
- 형식 총량: `format_totals` 와 일치.
- 원본 무결성: 감사가 읽는 원본(`concept.json`, `canon.md`, `canon.json`, `dataset/` 의 네 파일)이 전부 `pack.json` 에
  기록돼 있고, `pack.json` 에 기록된 원본은 (감사가 내용을 보지 않는 `refs.json`·`selection.json` 까지) 전부 SHA-256 이 같다. 팩 버전은 감사가 기록에서 다시 계산하고, `pack.json` 의 `version` 과 다르면 오류다.
- 구조: canon.json(토큰·요소·말투 규칙, 아래 금기 정규식 제한), coverage.json(정본에 있는 요소, 아는 형식, 0 이상의 정수).
  `canon.json.token`은 `pack.json.token`과 같아야 한다.
- 셀: 요소 × 형식마다 실제 항목 수 = 배정 수. 경계 셀(`pairs`), 목소리 배분(`voices`), 공통 뼈대 항목 수(`shared_boundary`)도 배정과 같다.
- 말투 (`voice: char` 항목의 `response`, 괄호 안 지문 제외): 금기 표현·패턴 없음, 문장 끝이 `register` 를 따름.
- 금지 문자(라틴·한자, 전각 포함): 전 항목의 `prompt`·`response` 에 없음. 트리거 토큰은 지칭 수단이라 검사에서 뺀다.
- 상대가 둘 이상이라 말투 기준이 갈리는 항목(같은 상대 축에 `by_situation` 태그와 다른 태그가 함께 있음)은 경고.
- 지칭: 항목마다 이름 또는 트리거 토큰이 나온다 (장면으로 앵커하는 시연은 경고).
- 중복: 공백을 정규화한 `prompt`·`response` 가 다른 항목과 겹치지 않음.
- 패러프레이즈 하한: `elements[*].keys` 가 각각 최소 3개 항목에 나옴.
- 평가 문항: kiln 계약, 유형별 개수(15/10/5 — 빈 파일도 오류), 학습 항목과 질문이 겹치지 않음.

### 금기 정규식 문법과 한도

팩의 `speech.banned_patterns`는 agent도 쓸 수 있다. 감사 줄이 ReDoS로 멈추지 않도록 길이 **200자 이하**에 더해
실제 `re` 파서의 패턴 트리를 검사한다(Python 3.10은 `sre_parse`, 이후는 `re._parser`).
- 허용: 리터럴·문자 집합·점·위치/경계 앵커·일반 그룹·선택·전후방 탐색 등, 아래 금지 문법이 없는 패턴.
  예: `(?<![가-힣])헐(?![가-힣])`.
- 거부: 모든 수량자(`*`, `+`, `?`, `{m,n}` 등), 역참조, 인라인 플래그(전역·부분 모두), 원자 그룹, 조건부 그룹.
  선택 `|`은 전체 **8개까지**다(이스케이프된 문자, 문자 집합·주석 내부의 `|`은 선택으로 세지 않는다).
  파서가 문자 집합으로 합치는 선택도 토큰 검사로 세고, 파서가 지우는 전역 플래그도 거부한다.
  `(?x)` 주석으로 수량자를 숨긴 패턴도 실행하지 않는다. 거부나 컴파일 오류는 감사 오류다.
- 한도 근거: 수량자가 없으면 한 시작 위치에서 시도할 경로 수는 선택 분기 수의 곱 이하이다.
  `|` 8개의 최악은 `2^8 = 256`경로, 경로별 비교 길이는 200자 이하라 문장 길이에 비례하는 시간으로 묶인다.

항목 판정(`item_env`·`check_item`)과 셀/경계 셀 집계(`cell_counts`·`pair_counts`)를 자동 생성과 공유한다.
중복·총량·패러프레이즈 등 집합 규칙은 전체 감사에서 따로 본다. 결과·매니페스트 쓰기는 `emit`·`write_manifest`를 공유한다.

**2단 — judge 체크리스트** (예정): 정본 모순, 말투 일치, 상황 적합, canon.md ↔ canon.json 대조, **정본 내부 정합**
(나이·시기·장소가 서로 맞는가 — 예: 어떤 장소에서 겪은 일이 그곳에 간 시기보다 앞서지 않는가). 정본 내부 정합은 S2 확정 전에 돈다. 판정 실행은 교체 가능한 판단 백엔드가 하고,
공장은 루브릭만 가진다. 탈락 항목은 사유와 함께 다음 라운드의 작업 목록이 된다.

## 5. 데이터 규칙 (S5)

생성 순서는 **커버리지 맵 → 셀 채우기 → 시험 문항·동의 표현 그룹 → 감사 → S5 확정**. 물량 시작값 400~800, 비율 1인칭 진술 25 / 시연 40 / 서술 문서 25 / 경계 10.

- **이름 표기 고정**: 지칭은 이름 또는 트리거 토큰. 별명·대명사는 시연의 지문 안에서만.
- **패러프레이즈**: 같은 사실을 최소 3가지 표현으로. 문장 시작과 어미가 획일하면 다시 쓴다.
- **질문 형태 ↔ 답 목소리**: 직접 질문에는 캐릭터 발화(`char`), 서술형 질문에는 3인칭 서술(`narr`)로 답하는 항목을 함께 만든다.
- **1인칭 진술**: 1~3문장, 캐릭터 본인의 목소리와 정본의 말투로. 정본에 있는 사실만.
- **시연**: 상황 → 대사·행동으로 장면 하나를 완결한다. 상황 축(장소·상대·감정·일상/갈등)을 조합하고, 말투를 가장 강하게 검사한다.
  원칙은 "어길 뻔한 상황 → 원칙대로"로도 시연한다. 지문(행동 묘사)은 괄호 `( )` 안에 쓴다.
- **원칙의 경계 시연**: 원칙마다 적용되는 상황과 적용되지 않는 상황을 함께 시연하고, 두 원칙이 맞닿는 상황을 따로 배정한다
  (예: "모르면 모른다"와 전문 영역의 상세 설명). 조건이 붙은 원칙은 답에 조건을 함께 말한다 (예: "비가 오면 열어요").
- **서술 문서**: 질의응답형 + 3인칭 소개문. 정본 요소마다 최소 3개. 관계 서술은 상대의 이름·토큰을 정본 그대로 인용한다.
- **경계**: 세계 밖 지식, 시대·장소 착오, 다른 캐릭터와 혼동, 메타 질문, 정본에 없는 사실·인물·관계의 유도. 전부 그 인물의 지식과 말투로 답한다.
  질문 뼈대는 전 캐릭터 공통이고 답만 캐릭터별로 만든다.

## 6. 시각 (S3·S4)

**구현 (2026-11-26).** 작풍·학습 설정은 `colab/visual.json` 하나다. 학습 설정은 세 층으로 나눠 그때그때 만든다(파일 복사 없음):
1. `trainers.<도구>.common` — 모든 모델이 같은 부분(지금 `ai-toolkit`: extension·sd_trainer·캡션 dropout 0.05·cache_latents·1024·batch 1·
   gradient_checkpointing·flowmatch·lr 1e-4·bf16·샘플 neg/크기·체크포인트 모두 보관).
2. `profiles.<모델>` — 모델당 하나의 레시피(arch·베이스·network·optimizer·save dtype·양자화·샘플 guidance/steps). 지금 `krea2`(lokr 32/32 factor 8
   full rank·automagic3·sigmoid·balanced·differential guidance 3·qfloat8 low_vram·bf16·guidance 4/30)와 `moss`(lora 16/16·adamw8bit·
   float16·양자화 없음·guidance 3/25). 섞지 않는다 — 공통 위에 덮어쓴다(`visual.merge`).
3. 실행 변수 — name·trigger·dataset·steps·save_every·seed·샘플 프롬프트만.
`visual.trainer_config`가 셋을 합치며, 잘못된 실행 변수와 **트리거·앵커가 빠진 샘플 프롬프트**를 학습 전에 거절한다(ValueError → 접수 400).
`world-maker gen-config --profile <모델> --name … --trigger … --dataset … --steps … --sample … --anchor …`가 같은 생성기로 설정 1회분(JSON, YAML로도 읽힘)을 낸다.
`styles.<작풍>` = 워크플로·LoKr 파라미터 이름·GPU·학습 도구·`profile`·`steps`·`save_every`·`seed`·샘플 틀(`{trigger}`·`{look}`=정본 외형).
`factory.train_identity`는 샘플 틀을 트리거·정본 외형으로 채우고 외형 전체를 앵커로 검사한다. `profile`이 없거나 `lora_param`이 없으면 학습은 접수 400이다
(레퍼런스는 된다). MOSS는 프로필만 있고 ComfyUI 워크플로가 없어 아직 작풍이 아니다 — `gen-config`로만 쓴다.
`screen`(선정 수치)·`panels`(패널별 장수·틀·바꿀 것)도 같은 파일이다.

- `factory.screen`: 정본의 `외형` 절로 패널(face 24·medium 20·full 16)별 프롬프트를 만들어 한 작업에서 생성한다(gen과 같은 회수·SHA-256 대조).
  사이드카 작업 칸에서 `colab/visual_screen.py`(insightface buffalo_l)가 그림마다 가장 큰 얼굴의 임베딩을 적고, PC(`visual.py`)가 고른다:
  검출 점수 하한 → 앵커(앞 선정이 같은 작풍이면 그 앵커, 없으면 얼굴 패널의 메도이드)와 코사인 하한 → 구성 비율대로 높은 순.
  앞 선정이 있으면 평균 유사도가 직전보다 `drift_drop` 넘게 떨어진 배치는 거절한다. 모자라거나 표류면 실패하고 refs는 그대로다 —
  다시 접수하면 batch가 올라 새 시드로 뽑는다. 성공하면 `refs/refs.json`(auto)에 `{style, batch, mean_similarity, refs: [{job, name,
  sha256, role, panel, caption, similarity}]}`를 쓴다. 캡션은 변하는 것(틀·포즈·배경·표정)뿐이고 학습 때 트리거 토큰을 앞에 붙인다.
- `factory.train_identity`: refs의 그림과 캡션을 올려 `colab/visual_train.py`가 학습 도구로 학습하고, `save_every`마다 남긴 체크포인트의
  샘플을 앵커와 비교해 점수를 낸다. 체크포인트·샘플·results.json을 `identity/<style>/runs/<작업 id>/`로 회수하고(SHA-256 대조),
  정점에서 0.01 안의 가장 이른 체크포인트를 골라 `loras/<토큰>-<작풍>-s<step>.safetensors`로 설치한 뒤
  `identity/<style>/selection.json`(auto)에 `{run, session_id, step, lokr, by, reason, checkpoints: [{step, score, sha256, bytes, local}]}`을 쓴다.
- 고치기: refs.json·selection.json은 원본이라 PUT으로 고칠 수 있다. 고친 refs로 학습을 다시 하거나, 다른 체크포인트는 `pick`으로 설치한다.
  refs가 바뀌면 selection은 재실행 필요가 된다. refs·selection은 팩 버전에 들어가므로 쓰면 S5 감사를 다시 해야 한다(파이프라인은 다시 감사한다).
- 캐릭터로 생성: `gen.image`·`gen.ab`에 `character`(팩 id)와 `style?`를 주면 그 작풍의 selection이 가리키는 LoKr을 LoKr 자리에, 트리거를
  프롬프트 앞에 넣는다(이미 있으면 그대로). workflow는 생략하면 작풍의 것이다. selection이 없거나 낡았거나, LoKr 자리에 다른 값을 넣었거나,
  LoKr을 축으로 비교하면 400이다. `conditions.character`에 {pack, style, token, lokr, run, step}이 남는다.
- `pipeline.run`의 `style`: 캐릭터 단계 뒤 S3(같은 작풍 refs가 확정이 아니면)·S4(selection이 없거나 낡으면)를 차례로 접수하고
  S5를 다시 감사한 뒤 through까지 간다. 선정 거절은 tries 안에서 새 시드로 다시 접수한다. 제어판 새 캐릭터의 "그림 단계"(학습까지 되는 작풍만)와
  이어 가기도 같은 style을 쓴다(`GET /pipeline`의 run.style).
- 아직 실제 Colab에서 돌려 보지 않았다: insightface 설치, 프로필의 ai-toolkit 키 이름(값은 MOSS v1~v5·Krea 2 실사용 정리에서 옮겼고 키 이름은 확인 전), ai-toolkit의
  체크포인트·샘플 파일 이름(스크립트는 `_<step>.safetensors`·`_<step>_<i>.<ext>`로 찾는다), 체크포인트 크기·회수 시간.
  spec의 체크포인트 비교 `gen.ab`(축 `lokr`) 대신 학습 도구의 샘플(고정 프롬프트·시드)을 쓴다 — 체크포인트를 다 내려받기 전에 점수를 낼 수 있어서다.

아래는 설계 원칙이다.


- **작풍 = 모델 묶음(`colab/models.json`) + 워크플로 템플릿(`workflows/`) + 정체성 LoKr.** 새 작풍은 S3부터 다시 돌려 실현을 추가한다.
- **레퍼런스 시트**: 얼굴 패널(정면·무표정·좋은 조명)과 몸 패널(전신 비율·의상)을 따로 만든다.
- **선정**: 20~40장, 얼굴 클로즈업 ~40% / 미디엄 ~35% / 전신 ~25%. 흐림·가림·극단 크롭은 장수가 모자라도 뺀다.
  크롭 프레이밍을 통일하고, 같은 세션(같은 조명·배경) 이미지는 15% 이하.
- **앵커**: 처음 확정한 대표 얼굴이 앵커다 (`refs.json` 의 `role: anchor`). 배치의 앵커 유사도(얼굴 임베딩 코사인) 평균이 직전 확정 배치보다
  0.05 이상 떨어지면 그 배치는 폐기하고 앵커에서 다시 샘플한다. 개인 하한 시작값 0.5. 동일인 최종 판정은 시각 판단 백엔드가 정본 특징점 체크리스트로 한다.
- **캡션**: 변하는 것만 (포즈·의상·배경·표정). 정체성은 트리거 토큰이 맡는다. 배경이 늘 같으면 배경 서술을 뺀다.
- **체크포인트 선택**: 본학습은 250스텝 간격으로 저장하고, 체크포인트 비교는 `gen.ab`(축 `lokr`, 고정 프롬프트·시드)로 한다 —
  LoKr 만 다른 비교라 조건이 한 변수로 고정된다. 검증 세트 유사도가 정점을 찍고 경직(표정·포즈 다양성 감소, 배경 복사)이 오기 직전을 고른다.
  선택은 `identity/<style>/selection.json` 에 (체크포인트 LoKr SHA-256, 비교 작업 id, 사유)로 남긴다.
- 작풍 사이의 동일인성은 임베딩이 아니라 정본 특징점 체크리스트로 판정한다.

## 7. UI

world-maker UI는 **그림·영상 / 결과 / 캐릭터 / 세계 / 세션** 순서의 메뉴 다섯 개로 나뉜다. 그림·영상은 생성 폼과 접수 버튼 근처의 진행·실패 개수 및 결과 링크 한 줄을 담고, 큐에 넣어도 화면은 그대로다. 결과에는 **작업물 / 휴지통**, 캐릭터에는 **파이프라인 / 공장** 보기가 있다. 작업물 맨 위에는 진행 중·확인 대기·실패한 그림·영상 작업 줄, 그 아래에는 결과 칸이 있다. 세션은 켜진 세션 패널과 세션 기록을 담는다. PC는 왼쪽 메뉴, 휴대폰은 아래 탭을 쓰며, 휴대폰용 메뉴가 5개 이하면 모두 탭으로 보이고 6개 이상이면 앞의 네 개와 **더보기**로 나눈다. 유효한 화면 경로가 없으면 PC는 그림·영상(`#/media/media`), 휴대폰은 결과 → 작업물(`#/results/outputs`)로 연다. 확인 대기 띠는 어느 메뉴에서나 보인다.

- 팩 목록: 이름·토큰, S1~S5 상태 배지와 재실행 필요 원본 목록.
- 새 팩: 컨셉 JSON+토큰 수동 입력, 또는 컨셉 생성 후 후보의 컨셉·토큰을 고쳐 선택.
- 원본 표: 파일별 모드·수정됨(`edited`)·저장됨/미시작/재실행 필요. 추가 `identity/<style>/selection.json` 경로도 열 수 있다.
- 원본·공통 레지스트리 편집기: GET → 작성 → 두 해시 헤더를 붙여 PUT. Web Crypto가 없는 LAN HTTP에서도 JS SHA-256을 쓴다.
  변경 이벤트는 미저장 작성값을 덮지 않고 서버 원본이 바뀌었음을 표시한다.
  409는 최신 원본을 읽어 비교 표시하되 기준 해시를 자동으로 올리지 않는다. 작성값을 보존하며 명시적인 ‘최신 원본 다시 읽기’로 기준을 갱신한다.
  초안에서 다시 읽기로 이동하면 초안은 보관하고 수동 편집기를 연다.
- 생성: target·자동/반자동·concept의 장르/세계/후보 수·items의 셀 JSON을 고른다. 수동 작성은 원본 편집기를 쓴다.
- 생성·감사·학습 기록: `factory.`·`kiln.` 작업을 대상으로 공장 보기 진입·보충 읽기 때 최근 미보관 작업 최대 1000개를 읽고,
  그중 선택 팩과 concept 생성 작업을 표시한다. 이후 `job` 이벤트로 개별 작업을 갱신한다.
  결과를 열어 초안·현재 원본을 나란히 보고 편집·채택한다(`mode=semi&from_job=`). 409면 ‘생성 뒤 원본이 바뀜’을 알린다.
- 감사: `audit.json`의 셀 표(실제/배정)·오류·경고를 표시한다. 생성·감사·학습 기록 카드마다 로그와 보관이 있다. 보관은 끝난 작업에 user·agent가 쓸 수 있고, 보관하면 기록에서 빠진다.
- 갱신은 `web/src/core/`의 인증된 `GET /events` 구독 하나를 공유한다. 공장 보기가 보일 때 `pack`·`registry`·`job` 변경에 필요한 자원만 읽고,
  보기 진입·`hello`·`resync`에는 한 번 보충 읽기 한다. 폼·작성값은 자원 갱신과 분리해 유지한다.
  Monitor probe·CU는 이벤트 값을 바로 표시하며, UI 전체에 주기적인 서버 요청 타이머는 없다.
  경과 분·45분 표시는 `created_at` 기반 로컬 타이머, 연결 단절 재시도는 1초에서 최대 30초의 지수 대기다.
  이벤트 종류·서버 종료 순서는 `spec/api.md`의 이벤트 절을 따른다.
- 학습 패널: `GET /kiln/profile`의 모델·GPU 선택(처음에는 기본값)과 **학습 접수** 버튼.
  안내는 “접수하면 확인 없이 바로 실행되고 CU가 나갑니다.”다. 프로필을 읽었고 S5가 확정일 때 버튼이 켜진다.
- 학습 런 표: 시각·모델·GPU·데이터셋 버전·무결성(통과/실패)·판정(합격/불합격/판정 없음)·**리포트 보기**.
  리포트는 `/jobs/<job>/outputs/report.md`를 읽어 보여 준다. 팩 제목 줄에는 `last_run`의 마지막 이름 테스트 판정 배지를 붙인다.
- 실패한 `kiln.bake` 카드의 **같은 조건으로 다시 학습**은 그 작업의 `params`로 새 작업을 접수한다(현재 팩의 접수 조건은 다시 검사한다).
  열린 학습은 user·agent 모두 취소할 수 있다. 학습·런도 기존 `pack`·`job` 이벤트로 갱신하며 서버 조회 타이머를 추가하지 않는다.
- 레퍼런스 구성 비율 게이지는 S3 연동과 함께 **(예정)**이다.

### 세계 메뉴

- 왼쪽은 세계 목록(이름·장르·세계관 앞부분·소속과 까메오 캐릭터), 오른쪽은 이름·장르·세계관 폼과 **출연** 목록이다. **저장**·**삭제**는 `_worlds.json` 전체를 해시 조건으로 다시 쓴다. 새 세계의 id는 화면이 `w_` + 6자로 만든다.
- **출연**: 팩마다 출연 안 함·소속·까메오를 고른다. 소속을 이 세계로 옮기면 저장할 때 예전 세계의 소속에서 뺀다. 다른 세계 소속인 캐릭터는 그 세계 이름을 함께 보인다.
- **초안 받기**(semi)는 폼의 값을 씨앗으로 `factory.generate {target: "world"}`를 접수하고, 끝나면 `world.json`의 세계관을 폼에 넣는다(빈 이름·장르만 채운다). 사람이 고쳐 **저장**한다.
  **자동으로 쓰기**(auto)는 저장된 세계를 고치는 중이면 `world`를 함께 보내 서버가 바로 쓰고, 화면은 쓴 세계를 다시 연다. 작업이 도는 동안 두 버튼은 꺼지고, 결과는 `job` 이벤트로 받아 메뉴·보기를 옮겨도 놓치지 않는다.
- 같은 이름은 저장하지 않는다. 409면 목록만 다시 읽고 작성 중인 폼은 둔다. `registry{_worlds.json}`·`pack` 이벤트와 메뉴 진입·hello·resync 때 목록을 읽는다.

### 캐릭터 → 파이프라인 보기

- **새로 시작**: 새 캐릭터(세계 메뉴에서 만든 세계 가운데 하나를 `world`로, 미지정이면 빈 `slots`로) 또는 이미 있는 캐릭터(팩), 어디까지(캐릭터까지·학습까지)를 고른다. 학습까지면 `GET /kiln/profile`의 모델·GPU 선택과 “학습까지는 확인 없이 학습까지 가고 CU가 나갑니다.” 안내를 보인다. **시작**은 확인 창 없이 pipeline.run을 접수한다.
- **캐릭터**: `GET /pipeline`의 줄로 생성 상태·현재 단계·지금 버전의 마지막 런 판정과 회차·열린 학습·재실행 필요 경로를 보인다.

| 줄 상태 | 표시·동작 |
| --- | --- |
| 열린 실행 | 차례 대기 / 컨셉 만드는 중 / 설정 문서 만드는 중 / 학습 계획표 만드는 중 / 질문·답 만드는 중 / 시험 문항 만드는 중 / 전체 검사 중 / 검사에 걸린 질문·답 고치는 중 / 학습 차례 대기 / 학습 중, 취소 |
| 열린 실행 없이 열린 학습 | 학습 중 |
| 합격 런 | 합격 (N회차), 리포트 |
| 검증된 불합격 런 | 불합격 (N회차), 리포트·이어서 더 학습 |
| 검증 실패 런 | 판정 없음 (N회차), 리포트·다시 학습 |
| 런 없이 ready | 생성 끝 · 학습 전, 학습까지 보내기 |
| 런 없이 partial/none | 생성 미완, 이어 가기 (팩이 있으면 학습까지 보내기도 가능) |

- 최신 실행이 failed이고 목표가 미달이면 “생성에서 멈춤 — 사유” 또는 “학습에서 멈춤 — 사유”와 **이유 보기**(근거 작업, 없으면 실행 자신의 로그)를 붙인다. 판정 줄이 아니면 **이어 가기**도 보인다.
- **이어 가기**는 같은 through·model·gpu로 pipeline.run을 접수한다(팩이 없으면 같은 world 또는 slots, 이전 실행이 없으면 character). **학습까지 보내기**는 폼의 모델·GPU로 pipeline.run을 접수한다.
- **이어서 더 학습**은 그 런의 model·gpu와 resume으로 kiln.bake 한 회차를 접수한다. **다시 학습**은 resume 없이 접수한다. 공장 보기에는 이어 학습 버튼을 두지 않는다.
- 열린 실행·학습이 있으면 접수 버튼을 끈다. 폼 작성값과 진행 줄 갱신을 분리하고, job·pack 이벤트로 갱신하며 보기 진입·hello·resync 때 보충 읽기 한다. 서버 조회 타이머는 없다.

## 미결

- **팩 버전 관리 방식**: git 으로 추적할지, 앱의 팩 매니페스트만으로 둘지. 팩 루트가 설정값이라 어느 쪽으로도 갈 수 있다.
- **첫 실제 파이프라인 관찰**: 착륙 뒤 사용자가 이 PC의 `world-maker serve`와 실제 생성 명령·Colab 계정으로 새 캐릭터 하나를 캐릭터 메뉴의 파이프라인 보기에서 **학습까지** 보낸다. 진행 줄·최종 판정·취소 뒤 이어 가기를 보고, 앞 단계가 다시 돌지 않는지 확인한다.
  자동 생성만으로 감사 ok까지 가는지, 한 호출의 질문·답 개수, 큰 어댑터 올리기, 실제 라이브러리의 이어 학습, 한 회차 시간·CU·어댑터 크기, 더 학습하면 합격에 가까워지는지, 사이드카 전송·지원 모델의 A100 적재·학습 프로세스 종료 보고·화면 동작을 관찰한다. 아직 측정한 시간·CU·크기 값은 없다.
  구현자·검토자는 실제 Colab·GPU·네트워크를 쓰지 않는다. 기록은 팩의 `runs/<작업 id>/meta.json`·`report.md`와 작업 로그에 남긴다.
  측정 전에는 학습 시간 상한·학습 설정 조정·기본 GPU 재검토를 정하지 않는다.
- **별도 범위**: 영상·시뮬레이션 정지점, 여러 실행 동시 진행, 실행 하나의 여러 캐릭터, 반자동 정지, 회차 안의 중간 저장·이어받기, 학습 시간 상한·접수 시 학습 설정 조정, 항목 교체로 못 고치는 감사 오류의 자동 수정, 질문·답 요청 묶음 나누기는 제공하지 않는다.
  게이트 장치 제거, 레퍼런스 사본 복사의 새 자리, 자식 접수와 기록 사이 강제 종료 때 자식 회수·서버 종료 때 queued 자식 취소, 불합격 원인 분석, 런·어댑터 디스크 정리, 공장 보기 이어 학습 버튼, 생성 명령 실행 실패의 자동 재시도, 파일 편집 API의 항목 origin 재작성도 하지 않는다.
  `docs/wiki` 편집, judge 판정, 과거 서사·흔들리는 지점 정본 필드, 시뮬레이터는 별도 범위다. 수동 학습 실행·수동 결과 넣기, 옛 kiln 자료 판독·이관, 다캐릭터 병합 어댑터, 어댑터 내려받기·서빙 API도 제공하지 않는다.
- 판단 백엔드(2단 감사·시각 판정) 채택 — 사람이 판정한 골든셋으로 정확도를 재고 정한다.
- 생성 모델 채택은 범위 밖이다. 로컬 명령 백엔드는 구현됐으며 인증·키 보관은 그 명령이 관리한다.
  향후 judge 모델은 생성자와 분리할지 함께 정한다.
- LoKr 학습 모델 묶음과 `factory.train_identity` 의 params.
- 1호 캐릭터 컨셉과 첫 작풍.
