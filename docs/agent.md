# 에이전트(Muse) 운영 가이드

Muse 가 world-maker 를 움직일 때 지키는 규칙과 절차. API 상세는 `spec/api.md`.
이 문서만 읽고 일을 끝낼 수 있어야 한다 — 빠진 것이 있으면 그 자체가 결함이다.

## 0. Muse는 MCP 도구로만 움직인다

- 연결: MCP 서버 `http://<PC tailnet 주소>:8765/mcp` (Streamable HTTP, JSON 응답),
  헤더 `Authorization: Bearer <world-maker token muse 출력값>`.
- muse 토큰은 읽기(GET), 레퍼런스 올리기(`POST /inputs`), `/mcp` 만 쓸 수 있다. 그 밖의 쓰기는 403이다.
  호출 스크립트를 쓰지 않는다. 할 수 있는 일은 아래 도구가 전부다.

| 도구 | 쓰는 때 |
|---|---|
| `status` | 일을 시작할 때, 막혔을 때. 세션·돌고 있는 작업·요금·최근 실패 5건 |
| `catalog` | 워크플로·파라미터·프롬프트 모델·LoKr·팩 이름을 고를 때 |
| `generate` | 그림·영상. `seeds`면 seed마다 한 작업, `axis`+`arms`면 변수 하나 비교. `character`(팩 id)면 그 캐릭터의 정체성 LoKr·트리거가 들어간다 |
| `write_prompt` | 메모·레퍼런스로 프롬프트 쓰기. 결과 글을 `generate`의 `values.prompt`, 작업 id를 `prompt_job`으로 |
| `make_character` | 캐릭터를 `through`(character·bake)까지 무인 진행. `style`을 주면 레퍼런스 선정·정체성 LoRA까지 |
| `video_storyboard` | 키프레임 영상 0단계: 아이디어로 장면 목록(유지할 것·키프레임·구간)을 LLM이 쓴다. 프롬프트 검수 통과분만 나온다 |
| `video_stills` | 키프레임 영상 1단계: 장면 목록(`storyboard` id 또는 `keyframes`+`constants`)의 스틸 후보 생성·자동 검수. 접수 전에 프롬프트 검수. `judge`(catalog prompt_models의 judge: true)를 주면 유지할 것이 그림에 보이는지도 판정. `segments`가 있으면 통과 시 영상화까지 |
| `video_render` | 키프레임 영상 2단계: 고른 스틸 쌍 사이를 영상으로 잇기. 검수 필요면 `picks`로 고른다 |
| `wait` | 접수한 작업이 끝날 때까지(작업 변경 알림에 깬다, 시간마다 들여다보지 않는다). `done: false`면 그대로 다시 부른다. 실패 갈래는 `error_code`로 본다 |
| `cancel` | 작업 취소 |

- 세션 열기(GPU H100→G4→A100 경주)·모델 받기·GPU 넘기기·유휴 종료는 서버가 작업 차례에 한다. Muse는 하지 않는다.
- 결과는 `wait`이 주는 파일 `url`(muse 토큰으로 GET)·`sha256`·`verified`로 보고한다.
- 거절(`isError`)·실패(`error`, `last_log`)는 그대로 사용자에게 보고하고, 같은 인자로 되풀이 접수하지 않는다.
- 아래 1절부터는 서버가 지키는 규칙의 참고 설명이다. 도구 인자의 뜻이 궁금할 때만 읽는다.

## 1. 연결

- 베이스 URL: `http://<사용자 PC 의 tailnet 주소>:<포트>` (기본 8765, `--port` 로 바뀔 수 있음 — 사용자에게 받는다).
  사용자가 `world-maker serve --bind tailnet` 으로 띄운다.
- 토큰: 사용자가 `world-maker token agent` 로 뽑아 준 값. 모든 요청에 `Authorization: Bearer <토큰>`.
- 시작 확인: `GET /health`의 `ok: true`, `GET /me` → `{"role": "agent"}`. 다르면 일을 시작하지 말고 사용자에게 알린다.
- 상태 갱신은 `GET /events` SSE를 구독한다 (아래 4절). 주기적으로 GET을 반복하지 않는다.

## 2. 에이전트가 할 수 있는 것 / 없는 것

| 할 수 있음 | 할 수 없음 (사용자에게 넘김) |
|---|---|
| 상태·세션·요금·설정(GET /settings) 읽기, 작업 접수(gen.image, gen.ab, prompt.write, factory.generate/audit, kiln.bake, pipeline.run), 진행 상황 읽기(GET /pipeline), 세션 시작(session.start), 모델 바꾸기(session.change_models), 작업 취소(게이트가 아닌 것), 입력 이미지 업로드, 결과·매니페스트·로그 받기, 끝난 gen.image·gen.ab 결과의 휴지통 보내기·복원·비우기, 팩 생성·원본/공통 레지스트리 쓰기, 직접 사용 표시가 없는 세션 종료(session.stop) | 게이트 확인·거절·취소(현재 게이트 kind 없음), 세션 등록, 설정 쓰기(PUT /settings), 직접 사용 표시 변경·직접 사용 중인 세션의 종료 접수, 작업·세션 목록 정리(보관·보관 해제), 그래프 직접 지정 |

할 수 없는 것을 우회하려 하지 않는다. 막히면 무엇을 왜 사용자가 해야 하는지 말한다.

## 3. 운영 규칙 (에이전트가 지킬 것)

1. **비교 실험은 한 번에 변수 하나.** 조건을 바꿔 비교할 때는 `gen.ab` 를 쓴다 (축 하나 + 값 목록). 같은 조건을
   여러 번 돌릴 때도 seed 를 명시한다.
2. **배치 패턴.** 한 세션에서 할 일을 큐에 모아 순서대로 돌린다. 더 쓸 일이 없으면 직접 사용 표시가 없는
   세션의 종료를 요청하고 결과를 보고한다. `direct_use_at`이 있으면 종료를 요청하지 않고 사용자에게 알린다.
   곧 이어 쓸 세션은 켜 둬도 서버가 유휴 기한(기본 10분, 직접 사용 중 60분) 뒤 끈다 (5절).
   관찰 기록의 준비 시간 중앙값은 312초이고, 작업 없이 켜 둔 세션도 0.24~0.57 CU를 썼다.
   묶음마다 껐다 켜서 준비를 반복하지 않는다.
3. **결과는 파일 + SHA-256 으로만.** 결과를 말할 때는 내려받은 파일의 SHA-256 을 직접 다시 계산해 기록과 대조한
   것만 쓴다. 화면이나 다른 에이전트가 옮겨 적은 값은 결과가 아니다.
4. **입력 대체는 최악의 실패.** 입력 이미지는 `POST /inputs` 로 올린 `input:<sha256>` 참조로만 주고, 그 sha 가
   의도한 파일의 sha 인지 올리기 전에 확인한다.
5. **세션 나이 45분부터 상태 보고를 먼저 한다.** 처음 읽은 `/state`의 `report_due`와 세션 `created_at`으로
   45분 시점을 계산한다 (시간 경과만으로 이벤트가 오지는 않는다). 사용자가 묻기 전에 지금 무엇이 돌고 있고
   남은 일이 무엇인지, 세션을 계속 둘지 알린다. 긴 침묵 금지. 보고 시점을 확인하려고 주기 GET을 하지 않는다.
6. **지금 게이트가 달린 kind는 없다.** 게이트 장치는 남아 있고, 에이전트도 확인·거절·취소한다.
   팩 확정 작업은 없고 파이프라인·학습·세션 시작·종료는 확인 없이 실행된다.
7. **필요한 세션은 작업 차례에 연다.** session_id를 생략하면 GPU가 맞는 최근 활성 세션을 고른다.
   사이드카 없음·열린 종료·직접 사용 중은 자동 선택하지 않는다. 맞는 세션이 없으면 서버가 작업의 명령자로 session.start를 접수한다.
   같은 GPU의 열린 시작에는 합류하고 다른 GPU 시작은 끝날 때까지 기다린다. 시작 실패·취소는 기다리던 작업도 실패시킨다.
   직접 시작은 `POST /jobs {"kind":"session.start","params":{"gpu":"A100"}}`다. GPU 기본은 A100이며 GET /models의 gpus를 쓴다.
   열린 시작은 하나다. 세션은 시작 작업마다 wm-<작업 id의 소문자·숫자·-> 이름을 갖고 host가 그 이름인 등록만 자기 것이다.
   세션 수 상한은 없다. 다른 GPU가 필요한 작업은 세션을 하나 더 열고, 쓰지 않는 세션은 유휴 자동 종료로 닫힌다.
   H100·G4·A100 가운데 하나를 요청하면 셋을 동시에 요청한다(경주, 우선순위 H100 > G4 > A100). 처음 잡힌 뒤 15초 안에 함께 잡힌 것 중 우선순위가 높은 하나만 남기고 나머지는 해제한다. 진행 중인 colab new는 죽이지 않고 끝나는 대로 해제한다. 런타임 이름은 wm-<작업 id>-<gpu 소문자>다. 앞 세트의 colab new가 끝나기 전이라도 설정 간격마다 새 세트를 겹쳐 보내며(동시 3세트까지, 이름 wm-<작업 id>-<k>-<gpu 소문자>), 잡히면 새 세트를 멈추고 다른 세트는 끝나는 대로 해제한다. 횟수 한도는 없다.
   확보 뒤 업로드·준비·등록 실패는 해제를 시도하고 실패한다. 같은 런타임 최대 3번 재전달·표식 확인은 spec/api.md를 따른다.
   실패 로그를 읽고 사용자에게 알리며 같은 실패를 되풀이 접수하지 않는다.
8. **세션 일은 한 줄이다.** 그림·영상·세션 LLM·학습·모델 바꾸기는 gen 줄에서 세션 수와 무관하게 하나씩 돈다.
   외부 prompt.write는 prompt 줄에서 동시에 돌 수 있다. GPU는 ComfyUI·Ollama·학습 중 한 프로세스만 쓰며
   넘기기는 앞 프로세스 종료를 확인하고 새 서버 응답을 확인한다. 120초 실패는 작업 오류다. /free·메모리·/api/ps로 완료를 추정하지 않는다.
   작업마다 필요한 전체 항목을 요청한다. 있는 것은 안 받고 진행 중은 이어 받으며 목록 밖은 멈춘다.
   그래프의 목록 파일 이름만 모으고 lora 값은 PC 파일로 올린다. 목록 loras 이름과 겹치는 lora 값은 접수 거절한다.
   항목 오류·1시간 기한이면 실패하고, 성공하지 못하고 끝나면 빈 목록을 보내 받기를 멈춘다.
   `session.change_models {session_id, bundles}`는 게이트 없이 고른 묶음 전체를 갖춘다. GET /models에서 묶음을 고른다.
   자리가 부족할 때만 요청 밖 받은 모델 파일을 오래 안 쓴 순서로 지운다. PC LoKr·LLM·학습 자료는 지우지 않는다.
   학습은 별도 런타임·GPU 재시도·끝 해제가 없다. 실패·취소는 그 학습 프로세스를 종료 요청하며 세션은 남긴다.
9. **멈춘 실행을 같은 사유로 되풀이 접수하지 않는다.** `GET /pipeline`의 `run.stop`과 근거 작업의
   `/jobs/:id`·`/jobs/:id/logs`, 팩 `stale`·S5·마지막 런을 읽고 원인을 먼저 보고한다. 자동 학습 한도를 쓴 팩은
   같은 모델로 다시 접수해도 멈춘다. 사람이 더 학습을 정한 경우에만 직접 한 회차를 접수한다(7절).

설정 GET /settings는 user·agent가 읽고 PUT은 사용자만 쓴다(runtime 403).
응답은 gpu_retry_wait(초, 기본 300)·gpu_race·race_grace·idle_stop_after다(범위는 spec/api.md). PUT은 담은 키만 바꾸며
gpu_retry_wait는 불리언 아닌 수 60~3600만 받는다. 모르는 키·잘못된 값은 400이다.
파일에 없는 키는 기본값이다. settings.json을 admit 안에서 원자적으로 저장한 뒤 실행 값을 바꾸고 실패면 그대로다.
잘못된 파일은 경로·이유를 담아 서버 시작을 막는다. 사용자는 제어판 세션 추가의 분 단위 간격 칸을 바꾼다.
간격은 session.start에만 적용하고 변경은 다음 대기부터 쓴다. 에이전트는 설정 변경을 사용자에게 요청한다.

## 4. 생성 작업

### 무엇을 넣을 수 있나
- `GET /workflows`: 템플릿과 파라미터 정의 (`type`, `default`, `min`/`max`, `choices`, `optional`).
- 값 형식: `text`·`choice` 는 문자열, `int`·`float` 는 숫자(범위 안), `lora` 는 `GET /loras` 의 `name`
  (확장자 포함 파일 이름, 없음이면 생략·`null`), `image` 는 `POST /inputs` 가 준 `ref` (`input:<sha256>`).
- 빠진 값은 템플릿 기본값으로 채워져 `conditions` 에 남는다. 사용자가 말한 조건과 `conditions` 를 대조한다.

### 레퍼런스로 프롬프트 쓰기

그림을 생성 모델에 직접 보내는 대신, 프롬프트 모델이 체크한 항목을 글로 옮긴다. UI와 Muse 모두 같은
`prompt.write` params를 쓴다. 실제 모델이 그림을 받는지는 확인하지 않았고, 받지 못하면 그 작업이 오류로 실패한다.

1. 그림의 SHA-256을 확인한 뒤 `POST /inputs`(multipart `file`)로 올리고 반환된 `ref`와 대조한다.
   1~4장의 서로 다른 `input:<sha256>`을 쓴다. 파일 이름의 확장자가 아니라 내용의 머리 바이트로
   PNG·JPEG·GIF·WebP인지 판정한다. 같은 내용이 다른 확장자로 저장돼도 같은 MIME으로 전달된다.
2. `GET /prompt-models`의 `{name, note}`에서 사용할 모델을 고른다 (`note: null`이면 사용 가능).
   레퍼런스를 보내려면 서버 `prompts/models.json`의 해당 모델에 `vision: true`가 있어야 한다.
   현재 네 모델은 모두 켜져 있다. 목록 응답에 `vision`은 없으며, 표시 없는 모델로 접수하면
   400(`이 모델은 그림을 받지 않습니다`)이다. 다른 모델로 자동 전환하지 않는다.
3. 장마다 `aspects`를 1개 이상, 중복 없이 고른다. 아래 표 순서로 정규화되어 기록되며,
   레퍼런스 자체의 순서는 보낸 순서대로다. 모두 **글로 옮김**이고 체크하지 않은 항목은 가져오지 않는다.

   | id | 따라갈 항목 |
   |---|---|
   | `content` | 내용·분위기 |
   | `composition` | 구도·포즈 |
   | `style` | 화풍 |
   | `identity` | 인물 동일성 |

4. 접수 예: `POST /jobs {"kind":"prompt.write", "params":{"model":"<모델 이름>", "mode":"write", "references":[{"ref":"input:<sha256>", "aspects":["content","style"]}]}}`.
   params는 `{model, text?, workflow?, references?, mode?, session_id?}`다. `mode: "write"`는 기본이며
   레퍼런스가 있으면 `text` 없이도 쓴다. 메모가 있으면 `text`에 함께 넣는다 (최대 8000자).
   메모와 레퍼런스가 모두 없으면 400이다. `workflow`를 넣으면 그 템플릿의 설명도 지시문에 더한다.
   기존 프롬프트에 반영하려면 `mode: "apply"`와 기존 글인 `text`, `references`를 모두 준다.
   기존 문장과 세부를 유지하고 체크한 항목에 필요한 만큼만 고쳐 전체 프롬프트를 낸다.
   모르는 mode·항목, 장수 초과, 빈 aspects·중복 항목·중복 ref, 없는 입력·그림 아닌 내용은 400이다.
5. 접수 응답의 `conditions: {mode, references}`를 확인한다. 레퍼런스를 생략한 쓰기는 `references: []`다.
   모델·지시문·파일 MIME과 첨부 이름을 고정한 내부 `plan`은 공개하지 않는다. 실행 직전 파일의 SHA-256과
   MIME을 다시 대조하며 바뀌면 모델을 부르지 않고 실패한다. 큰 그림도 줄여 보내지 않는다.
   세션 LLM은 세션이 없어도 고를 수 있고 차례에 A100 세션을 선택·열어 LLM으로 GPU를 넘긴 뒤 bundle의 LLM을 갖춘다.
   선택한 session_id가 기록되면 그 세션을 묶고 세션별 작업 목록·작업 수에도 포함된다.
   아래 이벤트 구독 절차로 기다리고 `GET /jobs/:id`에서 성공 결과 `{text, model}`을 읽는다.
   HTTP·명령 오류는 작업의 `error`로 전한다. 실패한 작업의 글을 생성 프롬프트로 쓰지 않는다.
6. 성공한 `result.text`를 `values.prompt`에 넣고, 그 쓰기 작업 id를 문자열 `prompt_job`으로 주어
   아래 `gen.image`(또는 `gen.ab`)로 접수한다. 프롬프트를 축으로 비교한다면 글은 `arms`에 넣는다.
   원천 작업은 `prompt.write`·`succeeded`이고 `conditions.references`가 비어 있지 않아야 한다
   (보관 여부는 무관). 워크플로에 `prompt` 파라미터가 있어야 하며 `graph` 직접 지정과 병용할 수 없다.
   어긋나면 400이다. 생성 작업의 `conditions.prompt_job`·`references`가 원천과 같은지 확인한다.
   `prompt_edited`는 실제 실행할 프롬프트 중 하나라도 원천 `result.text`와 같으면 `false`, 전부 다르면
   `true`다. 양쪽 줄바꿈을 LF로 맞추고 앞뒤 공백을 제거해 비교한다. 레퍼런스는 기록 전용이며
   생성의 `plan`·`inputs`·ComfyUI 그래프에 추가하지 않고, 생성 모델에 직접 전달하지 않는다.

### 세션 고르기
- `GET /state` 의 `sessions` 가 활성 세션이다. `session_id`를 생략하면 필요한 GPU가 맞는 최근 세션을 고르고 없으면 작업이 연다.
- 여럿이면 사용자가 정한 세션의 `session_id` 를 params 에 넣어 고정한다. 모르면 묻는다.
- 종료할 세션은 그날 작업이 돈 세션이다 — 작업의 `session_id` 를 쓴다. 그 세션의 `direct_use_at`이 있으면
  직접 사용 중이므로 종료를 요청하지 않고 사용자에게 알린다 (5절).

### 접수
- 단일: `POST /jobs {"kind": "gen.image", "params": {"workflow": "…", "values": {…}}}`
- 비교: `POST /jobs {"kind": "gen.ab", "params": {"workflow": "…", "values": {…공통…}, "axis": "<파라미터>", "arms": [값…]}}`
  — 축 파라미터는 `values` 에 넣지 않는다. 값은 2~16개.
- 레퍼런스로 쓴 프롬프트의 기록 연결: `POST /jobs {"kind":"gen.image", "params":{"workflow":"…", "values":{"prompt":"<성공 결과 글>"}, "prompt_job":"<prompt.write 작업 id>"}}`.
  `gen.ab`에도 같은 `prompt_job`을 줄 수 있다. 생략하면 `conditions`에 `prompt_job`·`references`·`prompt_edited`는 없다.
- 202 응답의 작업에서 `id` 와 `conditions` 를 확인한다. `prompt_job`을 줬다면 프롬프트 값과
  `prompt_job`·원천 `references` 사본·`prompt_edited`도 대조한다. 400 이면 `detail` 을 그대로 읽고 고친다.
- 접수 시점에 조건이 고정된다. 큐에 있는 동안 템플릿이 바뀌어도 기록된 조건으로 돌고, LoKr 파일이 바뀌면
  작업이 실패한다 ("접수 뒤 바뀌었습니다") — 그때는 사용자에게 알리고 다시 접수한다.

### 기다리기: 이벤트 구독
- Bearer 헤더를 붙여 `GET /events`를 열고 `text/event-stream`을 읽는다. 빈 줄로 끝나는 메시지의
  `data:`를 JSON으로 파싱한다. 첫 메시지는 `{"type":"hello","seq":N}`이다.
- 먼저 구독하고 `hello`에서 관심 자원을 한 번 읽는다: `/state`, `/sessions?probe=true`, `/billing`,
  `/jobs` (또는 이미 아는 작업 `/jobs/:id`), `/jobs?state=awaiting_confirm`과 작업 중인 팩·레지스트리·`/pipeline`.
  읽는 동안 들어온 이벤트도 처리하여 변경을 놓치지 않는다.
- 이벤트마다 바뀐 자원만 읽는다:
  - `job{id, state}` → 해당 `/jobs/:id`·확인 대기 목록·`/state`·관심 있는 `/pipeline`. 상태는 `queued` → `running` → `succeeded|failed|cancelled`.
  - `job.log{id, offset}` → 필요한 로그만 `/jobs/:id/logs?offset=<이전 X-Log-Offset>`.
    이벤트의 offset은 로그 끝이다. 그 값부터 읽으면 새 로그를 건너뛰므로 이전 응답 offset을 사용한다.
  - `session{id}` → 세션·요약. 작업이 필요한 세션은 서버가 선택·시작한다(3절 7). 작업이 `succeeded` 면 `result.session_id` 가 새 세션이다 (보통 5~15분).
  - `session.probe{id, probe}`·`billing{billing}` → 담긴 값 그대로 사용한다. 다시 GET하지 않는다.
  - `pack{id}` → 해당 팩·팩 목록·관심 있는 `/pipeline`. `registry{name}` → 해당 공통 파일과 감사 현재성에 영향받는 팩 상태.
- 모든 이벤트에는 `seq`가 있으나 과거 재생·SSE `Last-Event-ID` 재개는 없다. 재연결의 `hello` 또는
  느린 구독자의 `resync`를 받으면 관심 자원을 전체 한 번 다시 읽는다. 연결이 끊기면 1초부터 최대 30초까지
  간격을 늘려 재연결한다. `: ping`은 15초 유휴 주석이며 재읽기 신호가 아니다.
- Monitor는 `checked_at`을 뺀 값이 달라야 알린다. 변화 없음은 오류가 아니며 요금·probe를 주기 GET하지 않는다.
  서버의 외부 확인(ComfyUI·사이드카·`colab usage`)은 서버가 맡는다.
- 실패면 `error`를 그대로 전한다. 같은 조건으로 무작정 다시 넣지 않는다.

### 검증 (보고 전에 반드시)
1. `GET /jobs/:id/manifest` 를 받는다 (조건·입력·결과 SHA-256 이 다 있다).
2. 공개 작업의 현재 `outputs`에 있는 결과마다 `GET /jobs/:id/outputs/<name>` (`name` 의 `/` 는 그대로) 으로 내려받아 SHA-256 을 계산하고
   `outputs[].sha256` 과 대조한다. 하나라도 다르면 결과로 쓰지 않고 보고한다.
3. LoKr 를 썼으면 `GET /loras/<name>` (목록 `GET /loras` 의 `sha256` 은 아직 계산 전이면 `null` 이라 쓰지 않는다)의
   `sha256` 이 `conditions.files[<name>]` 와 같은지 본다. 템플릿은 `GET /workflows` 의 `template_sha256` 이
   `conditions.template_sha256` 과 같은지 본다 (다르면 그 뒤 템플릿이 바뀐 것 — 작업은 접수 때 템플릿으로 돌았다).
   LoKr 도 마찬가지로, 작업이 성공했다면 실행 때 앱이 접수 기록의 SHA-256 과 대조했다 (다르면 실패했을 것).
   지금 `GET /loras/<name>` 이 다르면 **그 뒤에 파일이 바뀐 것**이다 — 결과는 기록된 sha 의 파일로 만든 것이니
   결과를 무효로 하지 말고, 같은 이름의 파일이 지금은 다르다는 사실을 함께 전한다.
4. 생성 작업의 원격 대조(`verified`, `remote_sha256`, 입력의 `remote_verified`)는 **앱이 Colab 사이드카와 대조한 결과**다.
   에이전트는 사이드카에 직접 닿지 않으므로 이 부분은 앱의 기록으로 전하고, 직접 확인한 것(2·3)과 구분해 말한다.
   `verified: false` 면 원격 대조가 없었다는 뜻이니 그렇게 전한다.

### 결과 휴지통·복원·영구 삭제

`user`·`agent` 모두 끝난(`succeeded`·`failed`·`cancelled`) `gen.image`·`gen.ab` 결과를 휴지통으로 보내고 복원·비우기 할 수 있다.
보관된 작업의 결과도 포함한다. 열린 작업·공장·굽기 결과·입력 파일·작업 기록 자체는 대상이 아니다.
작업·세션 목록의 보관·보관 해제는 여전히 사용자 전용이다. `runtime`은 아래 쓰기 세 가지 모두 403이며 읽기 두 가지는 모든 역할에 허용된다.

1. 공개 작업의 `outputs`에는 살아 있는 항목만 나온다. 휴지통으로 보낸 결과는 일반 결과 파일 주소
   `GET /jobs/:id/outputs/:name`에서도 404이며 작업 칸·작업물·비교함에 나타나지 않는다.
   파일은 `outputs/<작업 id>/files/<이름>` 그대로 두고 기록의 항목에 `trashed_at`을 쓴다.
2. 보내기: `POST /outputs/trash {"items":[{"job":"<작업 id>","name":"<결과 이름>"}]}` → `{trashed: n}`.
   한 장 또는 여러 장을 보내며 `items`는 1~1000개다. 없는 작업·열린 작업·대상 아닌 kind·살아 있는 결과에 없는 이름·이미 휴지통인 결과·같은 짝 중복·빈 목록·상한 초과는 400이다.
   전체를 먼저 검증하므로 하나라도 틀리면 아무 기록도 바뀌지 않는다.
3. 읽기: `GET /trash` → `[{job: <공개 작업>, output: <휴지통 항목>}]`, `trashed_at` 최신순이다.
   `output.trashed_at`과 있으면 `output.purging`을 확인한다. `job.outputs`에는 살아 있는 결과만 있다.
   휴지통 파일은 `GET /jobs/:id/trash/:name`으로 받는다. 휴지통에 없거나 파일이 없으면 404다.
   `name`에 `/`가 있으면 경로 구분 그대로 쓴다. 기존 결과 제공과 같은 기록·경로 확인을 거친다.
4. 복원: `POST /outputs/restore`에 같은 `{items}` 형식·개수 제한으로 보내면 `{restored: n}`이다.
   휴지통 상태·`purging` 아님·디스크 파일 있음 조건을 모두 만족해야 한다. 하나라도 아니면 400이고 아무 기록도 바꾸지 않는다.
   성공하면 `trashed_at`을 지워 공개 `outputs`의 원래 순서 자리로 돌아온다. 파일이 없는 결과는 복원하지 않는다.
5. 비우기: `POST /trash/empty` → `{deleted: n}`. 휴지통 전체를 영구 삭제하며 일부만 영구 삭제하는 API는 없다.
   항목마다 ① `purging: true`를 작업 기록에 저장 ② 이름의 날·번호를 `outputs/serial.json` 대장에 남김
   ③ 파일 삭제(이미 없으면 넘어감) ④ `manifest.json`이 있으면 `outputs`에서 이름을 빼고 원자적으로 저장
   ⑤ 작업 기록의 `outputs`·`result.outputs`·`result.arms[].outputs`에서 이름 제거 순서다.
   작업 로그(`job.log`)와 다른 결과는 그대로이며, 영구 삭제 뒤에도 그날 일련번호를 재사용하지 않는다(서버 재시작 포함).
6. 기록 쓰기·디스크 오류로 중간 실패하면 500이다. ①이 실패한 항목은 파일과 휴지통 표시가 그대로라 복원할 수 있다.
   ① 뒤 실패·서버 종료로 중단되면 `purging: true`로 남아 복원이 400이다. 재시작해도 복원하지 말고 다시 비우기로 마친다.
   이미 끝낸 항목은 되돌리지 않는다. `GET /trash`로 남은 항목을 확인하고 실패 이유를 보고한다.

### 보고 형식 (권장)
작업 id, 고정 조건(`conditions` 요약 + 템플릿·LoKr sha 앞 12자리), 결과마다 이름·SHA-256·직접 대조 결과·원격 대조 여부,
세션·요금 상태(마지막 `billing` 이벤트 또는 초기 `GET /billing` 값), 사용자가 할 일.

## 5. 세션 종료 (게이트 없음, 2026-11-10부터)

더 쓸 일이 없으면 세션 보기의 `direct_use_at`을 먼저 읽는다. 시각이 있으면 사용자가 직접 쓰는 중이므로
종료를 요청하지 않고 사용자에게 알린다. 표시된 세션의 `agent` 종료 접수는 `POST /sessions/:id/stop`과
`POST /jobs` 모두 400이며 이유는 `사용자에게 요청`이다. 표시는 `user`만
`POST /sessions/:id/direct-use[?on=false]`로 넣고 빼며 `agent`·`runtime`은 403이다. 에이전트가 표시를 빼서
종료하지 않는다. 표시가 없는 세션의 에이전트 종료와 표시된 세션의 사용자 종료·서버 유휴 종료는 그대로다.
이 거절은 `session.stop` 접수에만 적용하며 `session.start` 취소·실패에 따른 런타임 정리는 바꾸지 않는다.

곧 이어 쓸 세션은 켜 둬도 서버가 유휴 기한 뒤 `created_by: "server"`인 `session.stop`을 접수한다.
세션 보기의 `idle_stop_after`는 초 단위 기한으로, 표시가 없으면 기본 600초(10분), 있으면 3600초(60분)다.
사용자 화면의 **ComfyUI 열기**는 직접 사용 표시·ComfyUI 넘기기가 응답한 뒤 새 탭 주소를 열며, 다시 누를 때마다 시각을 갱신해 활동으로 센다.
**직접 사용 끝**으로 표시를 빼면 그 시각부터 10분 규칙이다. 주소를 붙여 넣어 연 것만으로는 표시되지 않고,
탭을 열어 둬도 종료를 막지 않는다.
자동 종료는 그 세션에 묶인 작업만 보호한다. 묶임은 끝나지 않은 작업의 기록·명령 session_id,
그리고 끝나지 않은 부모 runtime.child가 가리키는 자식의 session_id다. 세션 미정 대기·다른 세션 작업은 보호하지 않는다.
모델 준비 상태로 별도 보호하지 않으며 사이드카 없는 세션은 대상이 아니다. 마지막 활동은 세션·끝난 작업 updated_at,
GPU 사용률 10% 이상을 읽은 시각·감시자 생성 시각 중 가장 늦은 것이다. 직접 사용 표시도 활동이며 재등록·서버 재시작에 보존된다.
직접 사용은 활성·열린 종료 없음·running 작업 없음일 때만 켜고, 표시 동안 해당 세션은 사용자 차례다.
자동 선택에서 빠지며 명시 지정 작업은 기다린다. 실패는 카드에 보인다.
자동 종료도 아래와 같은 종료·요금 확인 작업이며 로그에 마지막 활동 시각과 지난 분이 남는다.
자동 종료에 맡겼어도 실패·요금 미확인을 사용자에게 알리는 책임은 그대로다.

1. 더 쓸 일이 없고 `direct_use_at`이 없으면 `POST /sessions/<id>/stop` → 202, 작업은 `queued` 로 들어가 바로 돈다 (사용자 확인 없음 —
   확인을 기다리는 동안에도 과금이 계속되기 때문). 되돌릴 수 없으니 큐에 남은 일이 없는지 먼저 본다.
   (세션당 열린 종료 작업은 하나 — 이미 있으면 400 과 그 작업 id 가 온다.)
2. 사용자에게 종료를 요청했다고 알린다.
3. 해당 `job` 이벤트 때만 `GET /jobs/<id>`로 상태를 읽는다 (보통 몇 분 안에 끝난다.
   런타임이 내려가기를 최대 3~10분, 요금 0/hr을 최대 5분 기다리는 것은 서버 작업이다).
   - `succeeded` + `result.billing_verified: true` → 종료와 요금 0/hr 이 확인됐다고 보고.
   - `succeeded` + `result.billing_verified: false` → `result.note`·`result.billing.error`를 읽는다.
     다른 응답 세션이나 런타임을 쥔 실행 중 작업(준비 중인 세션 시작)이 있으면 0/hr은 확인할 수 없다.
     기한 뒤 활성 런타임 수가 알려진 다른 소유자 수 이하면 실패 대신 이 상태와 메모로 끝나며
     `other_active_sessions`·`other_runtime_jobs`가 남는다. 학습은 별도 소유 런타임이 아니라 세션을 쓴다.
     0/hr을 확인했다고 보고하지 말고, 사용자에게 Colab 리소스 화면에서 직접 확인해 달라고 한다.
   - `failed` → 그대로 전한다 (예: 요금이 0/hr 이 되지 않음 — 런타임이 남아 있을 수 있다).
4. 오래 확인되지 않으면 기다리는 동안 요금이 나간다는 것을 한 번 더 알린다. 다시 요청하지 않는다.

## 6. 요금

- `GET /billing`: `{ok, balance(CU), rate_per_hr(CU/시간), active_assignments, checked_at}` — 앱이 1분마다 읽어 둔
  값이다. `ok: false` 면 Colab CLI 를 읽지 못한 것이고, 그 값으로 아무것도 판단하지 않는다.
- 계정 단위 값이다 (이 앱이 띄운 세션만의 값이 아니다). 종료 요금 판정은 응답하는 활성 세션과
  `runtime.colab_runtime`이 참인 `running` 작업을 함께 센다(자기 작업 제외).
  `session.stop`이 이 판정을 쓰며, 끝난 작업에 표시가 남아 있어도 세지 않는다.
  해제 실패로 남은 미소유 런타임까지 정상 소유자로 간주하지 않는다.
- 잔액(`balance`)은 Colab 이 늦게·반올림해 갱신할 수 있어 몇 분간 그대로일 수 있다. 과금 여부는
  `rate_per_hr` 와 `active_assignments` 로 판단한다.

## 7. 캐릭터 공장

UI의 공장 탭과 같은 팩을 다룬다. 공장 작업에는 Colab 세션이 필요 없다.
`factory.generate`는 `factory-gen` 줄, 감사는 `factory` 줄이므로 생성 명령이 멈춰도 감사는 따로 돈다.
학습 `kiln.bake`는 세션을 쓰는 `gen` 줄, 실행 `pipeline.run`은 `pipeline` 줄에서 돈다. `factory.screen`·`factory.train_identity`는 아직 없다.
상세 파일 형식은 `spec/factory.md`.

### 새 팩과 원본 편집
1. 수동 팩: `POST /packs {"concept": {"name":"…", "identity":"…", "place":"…", "seeds":["…","…"]}, "token":"ch_abc"}`.
   선택 `concept.slots`는 문자열 값 객체다. 토큰은 이름에서 도출한 `ch_` + 영문 소문자·숫자·밑줄 3~6자이며
   id는 `ch_` 뒤 부분이다. 201 + 상세 팩, 중복 409. 기존 팩을 덮어쓰지 않는다.
2. `GET /packs`로 목록, `/packs/:id`로 파일 출처·단계·`stale`·마지막 감사·런을 읽는다.
3. 원본은 `GET /packs/:id/files/<path>`로 바이트와 `X-Sha256`을 함께 읽는다.
   PUT에는 고친 바이트의 `X-Sha256`과 읽어 둔 `X-Base-Sha256`을 붙인다. 새 원본이면 base는 빈 값이다.
   기본 `mode=manual`은 `from_job`을 붙이지 않는다. `auto`로 직접 PUT할 수는 없다.
4. 409이면 최신 원본을 다시 읽고 변경을 합친 뒤 다시 쓴다. base만 갈아 끼워 자동 재시도하면 안 된다.
   허용 원본은 `concept.json`, `canon.md`, `canon.json`, `refs/refs.json`,
   `dataset/{coverage.json,items.jsonl,eval.jsonl,scoring-groups.json}`, `identity/<작풍>/selection.json`이다.
   작풍은 `[a-z0-9][a-z0-9_-]*`이다.
5. 공통 레지스트리 `/pack-registry/_tags.json`·`_boundary.json`도 같은 GET/PUT 해시 규칙이다.
   세계관 목록 `/pack-registry/_worlds.json`(`{worlds: [{id, name, genre, lore, cast: {팩 id: "home"|"cameo"}}]}`)도 같다. 없으면 GET 404이고 첫 PUT의 `X-Base-Sha256`은 빈 값이다.
   `home`(소속)은 팩마다 한 세계뿐이고 `cameo`(까메오)는 여러 세계에 둘 수 있다. 까메오를 넣고 빼려면 이 파일의 `cast`를 고쳐 PUT 한다.
   세계관을 LLM으로 쓰려면 `factory.generate {target: "world", mode: "semi"|"auto", slots?, world?}`를 접수한다(semi는 초안 `world.json`, auto는 바로 저장).
   Muse도 쓸 수 있다. 모양은 각각 `{axes: {축: [문자열]}}`, `{skeletons: [{id: 문자열, ...}]}`.

### 반자동 초안과 자동 생성
- 예: `POST /jobs {"kind":"factory.generate", "params":{"target":"canon", "mode":"semi", "pack":"abc"}}`.
  target은 `concept|canon|coverage|items|eval|world`, mode 기본 semi 또는 auto, 선택 count는 양의 정수(기본 1).
  concept은 pack 없이 `slots: {genre?, world?, lore?}`를 준다. items는 `cells: [{element, format}]` 선택;
  생략하면 빈 셀 전체를 계획하며 경계 셀 몫을 먼저 예약한다.
- `conditions`에서 백엔드 argv·model, 템플릿 SHA-256, 입력·대상·레지스트리 해시와 셀 계획을 확인한다.
  `WORLD_MAKER_GEN_CMD` 미설정이면 400이므로 사용자에게 설정을 부탁한다. 명령은 사용자 PC에서 실행되며
  기한은 `WORLD_MAKER_GEN_TIMEOUT`(기본 1800초). 실패 원문을 읽고, 중단된 백엔드 호출을 무작정 반복하지 않는다.
- semi 성공은 원본을 바꾸지 않는다. `result.drafts`에 적힌 이름을 `/jobs/:id/outputs/<name>`으로 받는다.
  `prompt.md`·`response.txt`·`questions.json`도 결과다. concept은 `concepts.json = [{concept, token}]`이고,
  나머지 초안은 원본과 같은 이름이다. items는 기존+새 항목 전체 파일이다.
- 컨셉 후보 채택은 `POST /packs {concept, token, mode:"semi", from_job:"<작업 id>"}`.
  그 작업의 후보 concept과 다르면 수정됨으로 기록된다.
- 다른 초안 채택은 고친 바이트와 두 해시 헤더로
  `PUT /packs/:id/files/<path>?mode=semi&from_job=<작업 id>`.
  성공한 같은 팩 generate 작업의 같은 이름 초안이 필요하다. 초안과 바이트가 다르면 `edited: true`다.
  대상이 접수 입력에 있었고 생성 뒤 바뀌었으면 409다. 최신 base로도 이 조건을 우회하지 않는다.
  낡은 윗단계 입력으로 만든 초안은 써도 `based_on` 때문에 재실행 필요로 남는다.
- auto는 통과한 것만 쓴다. `result.written`은 쓴 원본 이름 (concept이면 만든 팩 id),
  `result.rejected`는 `[{id, reasons}]`이며 있으면 `rejected.json`도 읽는다. 모두 탈락해도 작업은 성공할 수 있다.
  concept은 중복 후보를 사유와 함께 넘기고 첫 성공 팩 하나만 만든다. eval·scoring-groups는 함께 쓴다.
  생성 중 입력·대상·레지스트리가 바뀌면 자동 쓰기는 실패한다. 사용자가 고친 원본을 보존한 뒤 새 작업으로 접수한다.

### 탈락·감사 오류 수정 (`fix`, auto 전용)

- 탈락이 있는 성공한 자동 생성의 작업 id를 같은 target·pack의 새 `factory.generate`에 `fix`로 준다.
  `conditions.fix`는 원천 작업·종류·`rejected.json` SHA-256을 고정하며 실행 때 바뀌면 모델을 부르지 않고 실패한다.
  프롬프트의 `fix.rejected`와 `fix.drafts`에 사유·앞 초안을 싣는다. items는 초안 대신 탈락 항목 본문이
  `rejected.json`의 `{id, reasons, item}`에 있다(`result.rejected`는 `{id, reasons}`뿐).
  읽을 수 없는 응답으로 초안이 없으면 `fix.response`에 앞 응답을 싣는다.
- 자동 모드에서 JSON 해석·목록 모양 오류는 실패 대신 `written: []`·탈락으로 끝난다.
  `response.txt`·`rejected.json`·매니페스트가 남고 초안·원본은 쓰지 않는다.
  반자동에서는 같은 답도 실패이며 명령의 비정상 종료·기한 초과·실행 불가는 자동 모드에서도 실패다.
- 같은 팩의 성공한 현재 버전 오류 감사 id를 주면 `target: "items"`, `mode: "auto"`, `cells` 없음만 받는다.
  고치지 않은 자동 항목이 하나 이상 있어야 하며 `audit.json` 해시도 고정·재대조한다.
  `fix.audit_errors`로 오류를 돌려주고 성공한 자동 생성 초안과 JSON 내용이 같은 항목만 바꾼다.
  `origin.mode: auto` 표시만 믿지 않으며 사람이 수정한 본문·수동·반자동 항목은 보호한다.
  같은 팩의 성공한 auto items 작업과 그 초안의 같은 id·JSON 값이 근거여야 하며 초안이 없으면 보호한다.
  id·format·목소리·source_fields 집합·skeleton을 유지해야 하고 단일 판정·중복 검사를 통과해야 한다.
  초안은 응답 교체를 적용한 전체 파일, 원본은 통과 교체만 적용한 전체 파일이다. 개수·순서·셀은 유지된다.
  항목 교체로 고칠 수 없는 정본·계획표·시험 문항 오류는 사람이 해결해야 한다.

### 실행 접수와 진행 상황 읽기

1. 새 캐릭터는 `POST /jobs {"kind":"pipeline.run","params":{"slots":{"genre":"판타지","world":"항구"},"through":"character"}}`.
   세계관 목록의 세계에 만들려면 `slots` 대신 `world: "<세계 id>"`를 준다. 만든 캐릭터는 그 세계 소속(`home`)이 된다.
   기존 팩은 `pack: "abc"`를 준다(pack·slots·world 중 정확히 하나). `slots` 시작에는 생성 명령 설정이 필요하다.
   `through`는 `character|bake`이며 `model`·`gpu`는 `bake`에만 선택할 수 있다. 모르는 값·같은 팩의 열린 실행은 400이다.
   user·agent 모두 접수·취소하고 세션·게이트는 없다. 학습까지는 확인 없이 CU가 나간다.
2. 실행 하나에 캐릭터 하나다. `pipeline` 줄에서 한 번에 하나씩 돌고 기존 kind를 같은 접수 주체로 자식 접수한다.
   `conditions`의 `through`, `model`·`gpu`, `tries`(기본 3), `bake_rounds`(기본 3)를 확인한다.
   컨셉 → 설정 문서 → 학습 계획표 → 질문·답 → 시험 문항 → 감사·수정으로 S5 확정에 도달하면 캐릭터까지 성공이다.
   기존 원본은 다시 만들지 않고 재실행 필요·짝 없는 원본은 멈춘다. 사람이 쓴·고친 항목을 자동 수정하지 않는다.
3. 탈락·읽을 수 없는 답은 이유를 실어 고쳐 받는다. 컨셉·정본·계획표·시험 문항은 저장 못 한 호출 3번,
   질문·답은 저장 0개가 3번 연속이면 멈춘다(진전이 있으면 초기화). 감사 항목 수정은 실행당 3번이다.
   3번 제한은 사람 결정이며 위 계산법은 구현 규칙이다(`World.pipeline_tries`).
   생성 명령 실패·기한 초과와 자식 실패·취소는 재시도하지 않는다.
4. 학습까지는 현재 팩 버전의 마지막 런이 합격이어야 성공한다. 불합격이면 앞 어댑터에서 자동으로 2번 더,
   처음 포함 3회차까지 학습한다(사람 결정). 판정 없음은 멈춘다. 다른 모델의 불합격 런이나 옛 팩 버전 런 뒤에는
   처음 학습한다. 지금 버전의 합격 런이면 모델 선택과 무관하게 도달이고, 판정 없음은 모델 변경보다 먼저 멈춘다.
   한도를 쓴 같은 모델의 팩은 재접수해도 같은 이유로 멈춘다. 다른 열린 학습이 있으면 `bake-wait`로 기다린다.
   학습 자식 실행 중에는 자식 기록, 종료 뒤 소비 전까지는 부모 runtime.child가 세션을 묶는다.
   소비하는 같은 기록 갱신에서 자식 session_id를 부모에 남기고 다음 회차에 활성이면 전달하므로 같은 세션을 끊김 없이 쓴다.
5. `GET /pipeline`은 user·agent에게 캐릭터별 줄을 준다(runtime은 403).
   `character`는 `none|partial|ready`, `bake`는 지금 팩 버전의 마지막 런(`round`·판정 포함) 또는 null,
   `open_bake`는 열린 학습 id, `run`은 최근 실행의 id·상태·목표·모델·GPU·단계·멈춤 기록이다.
   팩 없는 열린 실행과 같은 slots로 대체되지 않은 실패 실행도 줄이 있다. 보관된 작업은 표시 후보에서 빠진다.
   `job`·`pack` 이벤트 후 다시 읽고, `hello`·`resync`에도 보충한다. 주기 조회는 하지 않는다.
6. 작업 성공 결과는 `{pack, through, reached, steps: [{step, job, outcome}], run}`이다.
   멈추면 작업은 failed이며 진행 줄의 `run.stop = {at, reason, job}`에서 근거 자식을 찾아 로그·결과를 읽는다.
   일반 작업 API에는 내부 runtime이 없으므로 공개 `GET /pipeline`을 쓴다.
   취소는 `/jobs/:id/cancel`이고 열린 자식도 취소한다. 서버 종료는 실패로 남으며 새 실행으로 이어 간다.
   강제 종료 뒤 재진입하면 기록된 자식을 먼저 기다리지만 접수·기록 사이에 남은 자식 회수는 하지 않는다.
7. 이어 가기는 같은 `through`·`model`·`gpu`, 같은 팩(아직 없으면 world 또는 slots)으로 새 실행을 접수하는 것이다.
   현재 팩에서 남은 일만 하므로 학습에서 멈췄으면 생성 없이 학습부터 간다. **같은 사유를 해결하지 않고 반복하지 않는다.**
   파이프라인 탭의 **이어 가기**도 같다. 기록이 없으면 character이고 **학습까지 보내기**는 폼 모델·GPU로 bake다.
   **취소**, **이유 보기**, **리포트**도 이 API의 상태·로그·리포트를 쓴다. 판정 줄의 **이어서 더 학습**은
   아래 직접 학습 한 회차이며, **다시 학습**은 resume 없는 학습이다. 열린 실행·학습이 있으면 접수 버튼은 꺼진다.
   영상·시뮬레이션 정지점, 여러 실행 동시 진행, 반자동 정지는 지원하지 않는다.

### 감사와 학습 전 상태
1. `/packs/:id`의 단계는 `미시작·진행 중·확정·재실행 필요`다. 윗단계를 다시 쓰면 영향받는 아랫단계만
   `stale`에 잡힌다. 수동 원본은 쓸 때의 윗단계, 생성 원본은 작업이 사용한 윗단계 해시를 `based_on`에 기록한다.
2. `POST /jobs {"kind":"factory.audit", "params":{"pack":"abc"}}` 후 job 이벤트를 기다린다.
   성공 상태만 보지 말고 `result.ok`를 확인한다. `errors`·`warnings`는 개수이고,
   `audit.json`에는 오류·경고 본문과 셀 표(`cells`), `cells.md`에는 읽기 쉬운 셀 표가 있다. 파일 SHA-256도 대조한다.
3. S5 확정에는 dataset 네 원본이 현재이고 마지막 성공 감사가 지금 팩 버전에서 ok여야 한다.
   감사 입력의 `_tags.json (팩 루트)`·`_boundary.json (팩 루트)` 해시도 지금 레지스트리와 같아야 한다. 원본/레지스트리를 바꿨으면 다시 감사한다.
4. 단계는 S1~S5뿐이다. 팩 확정 kind·기록·버튼은 없고 S5 확정이면 학습 전 상태다.
   `refs/refs.json`은 원본이며 감사에서 해시 대조를 하지만 레퍼런스 사본을 팩으로 복사하지 않는다.

### 학습 접수·취소·결과 읽기

1. `GET /packs/:id`의 `stages.S5`가 `확정`인지 확인한다. 지금 팩 버전·지금 레지스트리에서 감사 ok여야 한다.
   감사는 체크리스트 키워드의 그룹 누락을 경고하지만 학습은 계약 오류(400)로 거부한다.
2. `GET /kiln/profile`은 `{default_model, default_gpu, models, gpus}`다. 기본은
   `Qwen/Qwen3-8B`·`A100`이고 Qwen2.5-7B-Instruct와 Qwen3-14B도 허용된다. 기본값·모델별 학습 설정은
   `colab/kiln.json` 한 곳에서 정한다. 모르는 모델·GPU는 400이다.
3. `POST /jobs {"kind":"kiln.bake", "params":{"pack":"abc"}}` → 202·`queued`·`gate: null`.
   선택 model·gpu·session_id로 바꿀 수 있다. **user와 agent 모두 접수·취소하며 확인 없이 바로 CU를 쓴다.**
   열린(`queued`·`running`) 학습은 전체에서 하나다. `conditions`의 팩·데이터셋 버전, 모델·GPU·학습 설정,
   네 입력 파일 해시를 확인한다. 실행 전 팩이 바뀌면 Colab을 부르지 않고 실패하므로 다시 감사하고 접수한다.
4. 취소: `POST /jobs/<작업 id>/cancel`. 실행 중이면 취소 요청 뒤 `cancelled`가 될 때까지 job 이벤트로 기다린다.
   실패·취소 때는 해당 학습 프로세스의 종료를 사이드카에 요청한다. 세션 런타임은 해제하지 않는다.
5. 서버가 맞는 세션 선택·필요하면 열기 → 빌드·자료 SHA-256 대조 → GPU 넘기기 → 사이드카 올리기 →
   사이드카 학습 프로세스 → 종료·작업별 done/error 보고 → 크기·SHA-256 대조 회수 → 점수 재계산·런 등록을 한다.
   작업 폴더는 /content/kiln/<작업 id>/다. 60초마다 상태를 읽고 연속 3번 실패하면 끝낸다.
   종료 뒤 결과 없음은 종료 코드로 실패한다. 내려받기 실패는 3번 kiln_poll 안에서 다시 시도한다.
   collected 재개는 세션 없이 PC 자료로 마치고 train·collect는 기록한 세션에 종료 요청 뒤 다시 접수 안내로 실패한다.
6. job 이벤트 뒤 `GET /jobs/:id`를 읽는다. **`state`와 이름 테스트 판정은 별개**다.
   - `succeeded`·`result.verified: true`·`result.pass: true/false`: 무결성 통과, 이름 테스트 합격/불합격.
     이름 테스트 불합격은 작업 실패가 아니다.
   - `succeeded`·`result.verified: false`·`result.pass: null`: 점수 무결성 불일치. 런은 남지만 판정 근거로 쓰지 않는다.
     이 `verified`는 생성 작업의 사이드카 원격 대조가 아니라 회수한 점수의 재계산 검증이다.
   - `failed`: `error`와 로그를 읽는다. 회수 파일 SHA-256 불일치면 런을 등록하지 않는다.

7. result에서 모델·GPU·gpu_name·데이터셋 버전·by_type·train_seconds·cu_used를 읽는다.
   런 메타의 cu_start·cu_end는 학습 시작 전·회수 뒤 계정 잔액(못 읽으면 null)이며 다른 런타임 사용분이 섞일 수 있다.
   attempts·billing_verified·요금 확인 필드는 없다. 학습 끝에 해제·0/hr을 확인하지 않고 세션은 활성으로 남는다.
8. `report.md`·`results.json`·`integrity.json`·`run.json`과 매니페스트를 4절 방식으로 받아 해시를 대조한다.
   `run.json`은 팩 런의 `meta.json`과 같다. `GET /packs/:id`의 `runs`·`last_run`에서 모델·GPU·데이터셋 버전·
   `verified`·`pass`·`round`·`resumed_from`을 읽고, `/jobs/<job>/outputs/report.md`로 리포트를 읽는다.
   빌드는 `<팩>/dataset-build/<버전>/`, 런과 `adapter.tar`는 `<팩>/runs/<작업 id>/`에 남는다.
   팩 원본·`pack.json`의 `files`·`version`은 바꾸지 않는다. 어댑터 다운로드·서빙 API는 없다.
9. 학습이 실패해도 팩·고정 conditions는 남고 이미 만든 데이터셋 빌드도 보존한다. 사유를 보고한 뒤 다시 시도하기로 했다면 같은 `params`로
   새 작업을 접수한다. 공장 탭의 실패 카드 **같은 조건으로 다시 학습**도 같은 params를 쓴다.
   기본값이나 원본이 달라졌을 수 있으므로 새 `conditions`를 이전 것과 대조한다. 중단된 학습에 다시 붙지는 않는다.

### 완료된 불합격 런에서 직접 이어 학습

- `POST /jobs {"kind":"kiln.bake","params":{"pack":"abc","model":"<앞 런 모델>","gpu":"A100","resume":"<last_run.run>"}}`.
  마지막 런이 지금 팩 버전·같은 모델이며 `verified: true`, `pass: false`여야 한다. 아니면 400이다.
  이 접수는 한 회차이며 파이프라인의 자동 3회차 한도를 적용하지 않는다. 더 학습은 사람의 결정 뒤에 한다.
- `conditions.round`는 앞 런 + 1, `conditions.resume`은 `{run, adapter: {sha256, bytes}}`다.
  처음 학습은 round 1·resume null이다. 이어 학습의 `train.epochs`는 `colab/kiln.json`의 `resume_epochs: 4`이며
  이 4 epoch는 측정 근거 없는 시작값이지 사람 결정인 자동 2회 추가와 같은 종류의 한도가 아니다.
- 서버는 실행 전에 로컬 어댑터의 크기·SHA-256을 대조하고 사이드카로 `/content/kiln/<작업 id>/`에 올린다.
   업로드·원격 resume 확인 실패는 자동 재접수하지 않고 작업 프로세스 종료를 요청한다.
- 기준선 평가는 회차마다 다시 한다. 새 런 메타·팩 상세 런 요약에 `round`·`resumed_from`이 남고 앞 런은 바꾸지 않는다.
  중단된 회차 안의 학습을 이어받는 것이 아니라 완료된 불합격 런에서 새 회차를 학습하는 기능이다.
  학습 설정·시간 상한 조정, 불합격 원인 분석·자동 제안, 런·어댑터 정리는 지원하지 않는다.

첫 실제 파이프라인의 자동 생성·감사 통과, 한 호출의 질문·답 수, 큰 어댑터 올리기·회수,
실제 이어 학습·지원 모델 A100 적재·회차 시간/CU·사이드카 전송·종료 보고·화면·취소 뒤 이어 가기는 아직 미검증이다.
착륙 뒤 사용자가 이 PC·실제 생성 명령·Colab 계정에서 새 캐릭터 하나를 학습까지 보내 확인한다(`docs/colab.md`).
구현자·검토자는 비용 실행을 하지 않는다. 확인 전 수치를 추정해 보고하지 않는다.

## 8. 오류

- 본문은 `{"detail": "…"}`. `401` 토큰, `403` 역할 금지(에이전트가 할 수 없는 일), `400` 값/필수 헤더가 틀림, `404` 없음.
- `409`는 팩 토큰 중복 또는 원본/레지스트리 충돌, `422`는 요청 모양 또는 본문 SHA-256 불일치다.
- 503·연결 오류는 앱이 꺼져 있거나 tailnet이 끊긴 것 — 사용자에게 알리고 이벤트 연결을 재시도한다.
