# world-maker 제어 API 명세 (v0.2)

v0.2는 캐릭터 공장·팩 API, 변경 이벤트 구독, `kiln.bake` 학습·이어 학습과 `pipeline.run` 무인 실행을 포함한다. **[v0.1]**은 앞선 버전에서 정한 계약이고, 미구현 항목만 **(예정)**으로 표시한다.

## 신뢰 모델과 구조 원칙 **[v0.1]**

새 기능도 아래를 지킨다. 개별 공격을 막는 특수 처리보다 이 원칙을 먼저 적용한다.

1. **누가 무엇을 믿게 하나.** 세션은 입력을 보내는 곳이자 결과 검증·요금 판정의 근거다.
   그래서 세션 등록은 `user` 와 `runtime`(사용자의 Colab 노트북)만 한다. `agent` 는 등록된 세션을
   쓰고 작업을 접수할 뿐이다. 게이트 작업(비용·비가역)은 `user` 만 확인·거절·취소한다.
   작업·세션 목록 정리(보관·보관 해제)는 `user` 만 한다. 끝난 그림·영상 생성 결과의 휴지통 보내기·복원·비우기는 `user`·`agent` 모두 한다.
   확인을 기다리는 게이트는 어떤 목록 보기·필터·보관과도
   상관없이 늘 보인다 (UI 는 게이트 띠와 요약 숫자를 목록과 따로 `/jobs?state=awaiting_confirm`·`/state` 에서 받는다).
   `runtime` 토큰 보유자는 사용자의 런타임으로 간주한다 — 노트북 밖으로 내보내지 않는다.
2. **원격은 신뢰 경계 밖이다.** 원격(ComfyUI·사이드카)과의 HTTP 는 `remote.py` 한 곳을 지난다.
   전체 시간·응답 크기 상한은 없고, 정해진 시간 동안 한 바이트도 오가지 않을 때만 끊긴 것(disconnected)으로 본다.
   모든 응답 문자열은 기록 가능한 문자로
   정리되며, 응답은 경계에서 정해진 모양(PromptState, 큐 id 목록 …)으로 바뀐다 — 모양이 틀리면 RemoteError. 원격 값은 로컬 경로·파일 이름이 되지 않는다 — 결과 파일 이름은 앱이 만들고 원격 이름은
   메타데이터로만 남긴다.
3. **조회 API는 원격 I/O를 하지 않는다.** 세션 상태·요금은 감시자(Monitor)가 백그라운드에서 읽어 두고,
   API는 마지막 값만 돌려준다. 직접 사용 켜기는 예외로 ComfyUI 넘기기 응답을 기다리되, 원격 대기는 `admit` 밖에서 한다(아래 세션 절).
4. **제어는 생성 뒤에 줄 서지 않는다.** 작업은 줄(lane)별 워커가 돈다 — `gen`(그림·영상, 세션 LLM, 학습, 모델 바꾸기), `control`(세션 종료), `provision`(세션 시작), `factory`(팩 감사), `factory-gen`(로컬 명령 생성), `prompt`(외부 프롬프트 쓰기), `pipeline`(단위를 차례로 접수하는 실행).
   생성이 원격이나 로컬 명령에 묶여도 세션 종료와 팩 감사는 별도 줄에서 돈다.
5. **검증·기록은 원자적이다.** 접수(검증+생성)·세션 등록·입력 저장은 한 잠금 안에서 한다.
   저장소는 파일을 먼저 쓰고 성공해야 메모리에 반영한다. 앱이 게시하는 기록·입력·결과·매니페스트는
   임시 파일 → 이름 바꾸기로 쓴다. 단, 로컬 생성 명령의 표준 입출력 파일(`prompt.md`·`response.txt`·`stderr.txt`)은
   실행 중 직접 읽고 쓰므로, 파일 존재만으로 완료를 판단하지 않는다. 작업 상태(취소 요청 포함)는 전부 작업 기록에 산다.
   params 는 kind 가 선언한 스키마(키 → 타입)·엄격한 JSON·크기 한도로만 받는다.

## 공통 규약

- 베이스: `http://<PC의 tailnet 주소>:<포트>` — tailnet 인터페이스(또는 루프백)에만 바인딩.
  **[v0.1]** 기본 포트 8765. `world-maker serve --bind tailnet|local|<IP>`, `0.0.0.0` 거부.
- 인증: `Authorization: Bearer <token>` (앱이 발급, 로컬에만 보관). **[v0.1]** 토큰 역할:
  - `user` — UI. 게이트 확인은 이 역할만 가능.
  - `muse` — Muse. GET 읽기, `POST /inputs`, `POST /mcp`(도구 7개, `docs/agent.md` 0절)만. 그 밖의 쓰기는 403이다.
    도구로 접수한 작업의 created_by는 `agent`이고 agent 규칙을 그대로 따른다.
  - `agent` — 전체 API를 쓰는 스크립트·시험. 게이트 확인·거절·취소, 세션 등록, 직접 사용 표시 변경, 설정 쓰기, 작업·세션 보관·보관 해제, 그래프 직접 지정을 제외한 작업. 끝난 생성 결과의 휴지통 보내기·복원·비우기는 가능하다. 팩 원본·공통 레지스트리 쓰기도 가능하다.
    직접 사용 중인 세션의 `session.stop` 접수는 400으로 거절한다.
  - `runtime` — 쓰기는 Colab 노트북의 세션 자동 등록(`POST /sessions`)만. 결과 휴지통 쓰기는 403이다.
    휴지통 읽기(`GET /trash`, `GET /jobs/:id/trash/:name`)와 화면 빌드 상태(`GET /ui-build`)는 모든 토큰 역할에 허용한다.
  - 세션 등록(`POST /sessions`)은 `user`·`runtime` 만. `agent` 는 403.
  - API로 접수한 작업의 `created_by`는 토큰 역할에서 정해진다. 유휴 자동 종료는 서버 내부 접수라 `server`로 남는다.
    `server`는 토큰 역할이 아니다.
- 형식: JSON (파일·로그와 `/events` 스트림은 예외). 시각은 ISO 8601 + 타임존. 오류는 `{"detail": "<사람이 읽는 이유>"}`.
- 응답 코드: `200` 읽기·상태 변경, `201` 생성(세션 등록·입력 업로드·팩 생성·폼 프리셋), `204` 폼 프리셋 삭제, `202` 작업 접수
  (`POST /jobs`, `POST /sessions/:id/stop` — 아직 실행 전), `400` 검증 실패·필수 해시 헤더 누락,
  `401` 토큰 없음·틀림, `403` 역할로 금지, `404` 없음, `409` 토큰 중복·팩 원본/레지스트리 충돌·폼 프리셋 이름/판본 충돌,
  `413` 입력 파일 64 MiB 초과, `422` 요청 형식(쿼리 범위 등)·본문 SHA-256 불일치, `503` 폼 프리셋 파일 읽기·쓰기 실패, `507` 입력 폴더 한도.
- 요금 단위: `balance` 는 Colab compute unit(CU), `rate_per_hr` 는 CU/시간 (`colab usage` 가 준 값 그대로).
- 에이전트(Muse)용 운영 가이드: `docs/agent.md`.
- 모든 변경 동작은 **작업(job)** 으로 접수된다. 즉시 실행 API는 만들지 않는다.
  (예외: 세션 등록·설정 쓰기·폼 프리셋 쓰기·입력 파일 업로드·팩 생성·원본/레지스트리 쓰기·결과 휴지통 보내기·복원·비우기는 로컬 기록으로 즉시 처리한다.
  직접 사용 표시 변경도 별도 작업 없이 처리하되, 켜기는 사이드카의 ComfyUI 넘기기 응답을 기다린다.)

## 작업 모델

```json
{
  "id": "job_...",
  "kind": "gen.ab",
  "state": "queued | awaiting_confirm | running | succeeded | failed | cancelled",
  "params": { "workflow": "krea-txt2img", "values": {"prompt": "…", "seed": 42, "lokr": "hero.safetensors"},
              "axis": "lokr_strength", "arms": [0.6, 0.8] },
  "conditions": { "workflow": "krea-txt2img", "fixed": {"prompt": "…", "seed": 42, "steps": 16, "…": "…"},
                  "axis": "lokr_strength", "arms": [0.6, 0.8],
                  "template_sha256": "…", "files": {"hero.safetensors": "<sha256>"}, "file_params": ["lokr"] },
  "created_by": "user | agent | server",
  "gate": null,
  "session_id": "ses_...",
  "archived": false,
  "cancel_requested": false,
  "inputs":  [ { "key": "lokr:<sha256>", "param": "lokr", "name": "hero.safetensors", "sha256": "…",
                 "bytes": 0, "remote_verified": true } ],
  "outputs": [ { "name": "arm0-0.6/1114-001.png", "sha256": "…", "bytes": 0, "node": "11",
                 "remote": "wm/krea_00001_.png", "remote_sha256": "…", "verified": true,
                 "arm": 0, "axis": "lokr_strength", "value": 0.6 } ],
  "result": { },
  "error": null,
  "error_code": null,
  "created_at": "…", "updated_at": "…"
}
```

- `error`는 사람용 문구라 바뀔 수 있다. 기계가 실패 종류로 갈래를 나눌 때는 `error_code`만 본다
  (지금 쓰는 값: `screen_rejected` — 레퍼런스 선정이 표류·부족으로 거절됨, pipeline.run이 새 시드로 다시 샘플한다;
  `disconnected` — 런타임(ComfyUI·사이드카)에 닿지 못해 끝남(연결·읽기 끊김, 원격 요청이 제한 시간 안에 끝나지 않음, 모델 받는 중 상태를 120초 동안 못 읽음). 작업 탓이 아니라 Colab 연결이 끊긴 것이라 화면은 실패 대신 "Colab 연결 해제"로 센다). 그 밖의 실패는 `null`.

- 위 공통 필드는 작업이 처음부터 가진다 (정해지지 않은 값은 `null`, `archived`·`cancel_requested`는 `false`).
  이 필드들을 도입하기 전 버전에서 저장한 작업 기록에는 일부 필드가 없을 수 있다 (과거 기록에 관한 설명).
- `session_id`: 세션을 쓰는 작업은 차례에 `World.admit` 안에서 세션 고르기와 `running` 기록을 함께 한다.
  명령에 지정하면 그 세션만 쓰며, 활성 아님·열린 종료는 접수 때 거절하고 차례에는 실패한다. 직접 사용 중이면 기다린다.
  자동 선택은 활성·사이드카 있음·열린 종료 없음·직접 사용 아님·필요 GPU를 실제 `gpu`에 대소문자 무시로 포함하는 세션 중 가장 최근 것이다.
  그림·영상의 GPU는 워크플로 `gpu`(기본 A100, smoke는 L4), 세션 LLM은 A100, 학습은 고정 조건의 GPU다.
  없으면 작업 명령자의 `session.start {gpu}`를 접수하고 기다린다. 같은 GPU의 열린 시작에는 합류하고 다른 GPU의 시작은 끝날 때까지 기다린다.
  시작 id는 내부 `runtime`에 남기고 양쪽 로그에 서로를 기록한다. 시작 실패·취소면 기다리던 작업도 그 이유로 실패한다.
  재개 `running`은 상태·열린 종료와 무관하게 기록된 세션을 핸들러에 넘긴다. 새 세션을 고르거나 열지 않는다.
  `session.stop`은 종료 대상, `session.start`는 등록된 자기 세션이다. `pipeline.run`은 소비한 학습 자식의 세션을 기록한다.
  공장 작업·외부 프롬프트 쓰기는 세션 불필요다. 세션별 작업 목록은 이 필드로 묶는다.
- `start_stage`: `session.start`가 실행되면서 남기는 선택 공개 필드다. `queued`에는 없고, 실패·취소 뒤에도 마지막 값을 유지한다.
  ```json
  {"step": "gpu | deliver | register", "since": "<ISO 8601 시각>", "gpu_retries": 0, "resends": 0, "gpus": ["A100"]}
  ```
  `gpu`는 첫 `colab new` 직전, `deliver`는 GPU 확보 뒤 업로드 **전**,
  `register`는 스크립트 도착 확인 뒤다. `phase: "waiting"` 재개도 바로 `register`를 남긴다.
  `since`는 그 단계에 진입한 시각이고, 같은 단계의 GPU 재요청·재전달로 바뀌지 않는다.
  GPU 할당 실패마다 `gpu_retries`, 다시 보내기마다 `resends`가 1 오른다. GPU 재요청 대기도 `gpu`에 머문다.
  `gpus`는 화면 표시용으로, 경주면 순위 전체, 이기면 이긴 하나다.
  단계·횟수 변경은 작업 저장 뒤 `job` 이벤트로 알린다. 표시용 기록이며 기존 판정·기한·소유 규칙을 바꾸지 않는다.
  옛 작업 기록은 이관하지 않는다. 필드가 없는 기록은 화면에서 `queued`와 같은 '아직 단계 기록 없음' 경로로 그린다.
  내부 `runtime`·`plan`은 계속 공개하지 않는다.
- `inputs`: 실행 중에 기록된다 (입력 이미지는 `ref`·`remote_name`, LoKr 는 `name`). 실행 전에는 빈 목록.
- `outputs[].arm·axis·value`: gen.ab 결과에만. 결과 이름의 일련번호는 arm·작업·세션과 무관하게 그날 전체에서 오른다.
- 저장된 `outputs` 항목은 살아 있음(표시 없음) → 휴지통(`trashed_at`: ISO 8601 시각) → 비우는 중(`trashed_at`과 `purging: true`) → 기록에서 빠짐 순이다.
  공개 작업의 `outputs`는 `_public_job` 한 곳에서 `trashed_at`이 없는 항목만 내보낸다. 휴지통 항목은 `GET /trash`에서 읽는다.
  휴지통 보내기·복원은 파일을 옮기지 않고 `outputs/<작업 id>/files/<이름>`에 그대로 둔다.

- `conditions`: **[v0.1]** 접수할 때 정해진 고정 조건 (템플릿 기본값까지 채운 값). 작업이 성공하든 실패하든
  같아서 비교·조건 복제의 유일한 근거다. gen.image `{workflow, values}`, gen.ab `{workflow, fixed, axis, arms}`,
  둘 다 `template_sha256`(파라미터 정의 + 그래프, 이름·설명 제외)·`files`(LoKr 이름 → SHA-256)를 함께 가진다.
  `file_params` 는 파일을 가리키는 파라미터 이름(템플릿 타입으로 정해짐)이고, 비교에서 그 파라미터의 값은 하나(`이름 @sha`)로 다룬다 — 이름이 같아도 내용이 다르면 다른 값이고,
  LoKr 만 바꾼 비교는 `lokr` 하나만 다르다.
  그래프 직접 지정은 `null`(앱이 조건을 알 수 없음). `prompt.write`는 `{mode, references}`를 기록한다 (아래 참조).
  `gen.image`·`gen.ab`에 `prompt_job`을 주면 `conditions`에 그 작업 id인 `prompt_job`, 원천 작업의
  `conditions.references` 사본인 `references`, `prompt_edited`도 함께 고정한다. 프롬프트 자체는 각각
  `values.prompt` 또는 `fixed.prompt`·프롬프트 축의 `arms`에 남는다. `prompt_edited`는 실제 실행할
  프롬프트들 중 원천의 `result.text`와 같은 것이 하나도 없으면 `true`, 하나라도 같으면 `false`다.
  비교는 양쪽 글의 줄바꿈을 LF로 맞추고 앞뒤 공백을 제거한 뒤 한다. `prompt_job`을 생략하면 이 세 키는 없다.
  레퍼런스는 기록 전용이며 생성의 내부 `plan`·`inputs`·ComfyUI 그래프에는 추가하지 않는다.
- **개별 생성·학습은 접수 시점의 계획(템플릿 스냅샷 + 실행마다의 값 + 파일 SHA-256)을 따른다.** 접수 뒤 템플릿이 디스크에서
  바뀌어도 기록된 조건으로 돌고, LoKr 파일이 바뀌었으면 작업이 실패한다 (조건 복제로 다시 접수). 계획은 내부 필드라
  API 로 내보내지 않는다. `pipeline.run`은 정지점·횟수·모델·GPU만 고정하고, 다음 일은 그때의 팩 상태에서 정해 자식으로 접수한다.
- `awaiting_confirm`: 게이트가 걸린 작업. 사용자 확인 전에는 진행 불가.
  `gate = {"reason", "confirmed_by", "confirmed_at"}`.
- ComfyUI 생성 `outputs`의 sha256 매니페스트가 회수 검증의 기준이다. **[v0.1]** `outputs[].verified`는 로컬 SHA-256 과
  Colab 사이드카가 계산한 원격 SHA-256 이 일치했다는 뜻. 불일치면 작업이 `failed`.
  사이드카 없는 세션이면 `verified: false` 로 남는다. 매니페스트는 `GET /jobs/:id/manifest`.
  결과 파일 `name` 은 앱이 만든 이름(`MMDD-NNN.png`, A/B 는 `arm<i>-<값>/MMDD-NNN.png`)이고, ComfyUI 쪽
  `subfolder/filename` 은 `remote` 에 남는다.
  학습의 `result.verified`·런의 `verified`는 이 전송 검증과 달리 점수 재계산 등 결과 무결성 판정이다.
  학습은 결과·어댑터의 크기·SHA-256 대조에 실패하면 런 자체를 등록하지 않는다.
- **[v0.1]** 로그는 객체에서 빼서 `GET /jobs/:id/logs` 로만 읽는다.
- 큐는 줄마다 워커 하나가 돈다: `gen`(gen.image, gen.ab, 세션 모델 prompt.write, kiln.bake, session.change_models),
  `control`(session.stop), `provision`(session.start), `factory`(factory.audit), `factory-gen`(factory.generate),
  `prompt`(외부 모델 prompt.write), `pipeline`(pipeline.run). `World.lane_of`는 작업 기록으로 줄을 고르므로 재개 `running`도 같다.
  세션이 둘 이상이어도 세션 일은 하나씩 돈다. 외부 프롬프트 쓰기는 그림과 동시에 돈다.
  줄 안에서는 재개 running → 오래된 queued 순서다. 실패는 그 작업만 끝내며 상태 저장 실패는 5초 뒤 다시 시도한다.
- ComfyUI 실행을 기다릴 때는 `/ws?clientId=<작업 id>` 알림(끝남·오류·중단·큐 변화)을 듣고, 알림이 오면 `/history`를 다시 본다.
  끝났는지는 언제나 `/history`가 정한다(알림은 다시 볼 때를 앞당길 뿐). 놓친 알림에 대비해 듣는 동안에도 30초마다 직접 보고,
  연결이 안 되거나 끊기면 예전처럼 1초 간격으로 본다. 웹소켓 클라이언트는 표준 라이브러리(`remote.WebSocket`)다.
  세션 선택·열기는 차례 사이에 `admit` 안에서 한다. 유휴 워커·취소 대기는 변경 허브로 깨어난다.
  `JobContext.sleep`과 `sleep_interval`은 취소가 요청돼 있으면 `Cancelled`를 낸다.
  앱 재시작 뒤 그림은 기록한 ComfyUI prompt를 기다리고 `factory.generate`는 호출 체크포인트 뒤 명령을 다시 부르지 않는다.
  학습은 `collected`면 세션 없이 PC 자료로 마치고 `train`·`collect`면 기록한 세션의 학습 종료를 요청한 뒤 다시 접수 안내로 실패한다.
  닿지 않으면 종료 요청 실패를 로그에 남긴다. 파이프라인은 기록한 자식을 먼저 기다려 소비한다.

## 엔드포인트

### 상태
- `GET /health` — 앱 생존 + 버전 (인증 없음)
- `GET /ui-build` — 토큰 필요(`user`·`agent`·`runtime` 모두 가능, 없거나 틀리면 401).
  서버 시작 시 화면 빌드 결과 `{ok: boolean, built: boolean, error: string | null, log: string | null}`.
  `ok`는 빌드 성공 또는 소스가 같아 건너뜀, `built`는 이번 시작에 새 빌드를 게시했는지다.
  `error`는 실패 이유, `log`는 서버 로컬 `web/build.log` 경로다(파일 내용이 아니다).
  실패해도 API는 켜진다. `builds/current`가 가리키는 마지막 성공 화면을 `/`·`/ui`로 내보내며,
  성공한 빌드가 없으면 `/`는 오류·기록 경로·수동 빌드 명령을 담은 안내 HTML(200)을 준다.
  화면은 로그인 뒤 한 번 읽어 실패 띠에 쓰며, 조회 타이머는 두지 않는다.
- `GET /me` — **[v0.1]** 토큰 역할
- `GET /state` — 활성 세션(경과 분, 45분 보고 시점 `report_due`), 작업 수 요약, 확인 대기 목록, `billing`.
- `GET /billing[?refresh=true]` — **[v0.1]** CU 잔액·요금. 감시자가 1분마다 로컬 PC 의 공식 Colab CLI
  `colab usage` 를 실행해 파싱해 둔 마지막 값이다 (`refresh` 는 다음 감시를 당길 뿐). 계정 단위 값이다.
  `{ok: true, balance, rate_per_hr, active_assignments, checked_at}` 또는 `{ok: false, error, raw?}`.
  CLI 미설치·미인증·출력 형식 변경은 `ok: false` 이고, 그 값은 어떤 판정에도 쓰지 않는다.

### 설정 (settings)

- `GET /settings` — user·agent 읽기(runtime 403),
  `{"gpu_retry_wait": 300, "gpu_race": ["H100", "G4", "A100"], "race_grace": 15, "idle_stop_after": 600}`.
  `gpu_retry_wait`는 불리언이 아닌 수 60~3600초다.
  `gpu_race`는 GPU 동시 요청 순위(앞이 높음, 겹침 없이 `GET /models`의 `gpus` 중에서, 빈 목록이면 요청한 GPU 하나만)다.
  세션 시작의 GPU가 이 목록에 있으면 목록 전부를 동시에 요청하고 잡힌 것 중 가장 높은 순위 하나만 남긴다.
  위 순위가 모두 못 잡음으로 끝난 GPU가 잡히면 바로 정하고(1순위는 즉시), 아래 순위가 먼저 잡히면
  위 순위를 `race_grace`초(0~600)까지 더 기다린다. `idle_stop_after`는 유휴 자동 종료까지의 초(60~86400)다.
- `PUT /settings` — user·agent가 쓴다(runtime 403). 담은 키만 바꾸며 모르는 키(없앤 `session_limit` 포함)·잘못된 값은 400이다.
- `World.admit` 안에서 `<데이터 디렉터리>/settings.json`을 원자적으로 저장한 뒤 실행 중 값을 바꾼다. 쓰기 실패면 값은 그대로다.
  파일에 없는 키는 기본값(300초·H100→G4→A100·15초·600초)이다. 예전 파일의 `session_limit`은 읽을 때 버리고 다음 저장에서 빠진다. 잘못된 JSON·값은 경로·이유를 담은 `ValueError`로 시작을 막는다.
- GPU 할당 다시 요청 간격은 세션 시작에만 적용하고, 바뀐 값은 다음 대기부터 쓴다.
  제어판 **세션 추가** 아래에 분 단위 간격(1~60) 칸이 있다. user만 바꾼다.

### 변경 구독 (events)

- `GET /events` — `user`·`agent`용 SSE (`text/event-stream`), `runtime`은 403. Bearer 헤더를 붙인다.
  UI는 헤더를 못 붙이는 `EventSource` 대신 `fetch` 응답 스트림을 읽는다.
- 첫 메시지: `data: {"type":"hello","seq":N}` + 빈 줄. 다음 메시지도 `data:` 안의 JSON 객체이고,
  공통 필드는 `type`·단조 증가 `seq`, 자원별로 `id` 등이 붙는다. SSE `id:`나 과거 이벤트 재생은 제공하지 않는다.
  `seq`는 프로세스 안의 순서이며 내부 깨우기도 증가시킬 수 있어 연속 번호를 보장하지 않는다.
- 변경 이벤트 (아래 필드는 공통 `type`·`seq` 이외):

  | type | 필드 | 구독자가 할 일 |
  |---|---|---|
  | `job` | `id, state` | 해당 `GET /jobs/:id`, 확인 대기 목록, `/state` 재읽기 |
  | `job.log` | `id, offset` | 로그가 필요하면 마지막 `X-Log-Offset` 뒤부터 읽기 (이벤트 offset은 로그 끝) |
  | `session` | `id` | 세션과 `/state` 재읽기 |
  | `session.probe` | `id, probe` | 담긴 probe를 그대로 반영 (추가 GET 없음) |
  | `billing` | `billing` | 담긴 요금 값을 그대로 반영 (추가 GET 없음) |
  | `pack` | `id` | 팩 목록·해당 팩 등 필요한 팩 자원 재읽기 |
  | `registry` | `name` | 해당 레지스트리·감사 현재성 등 영향받는 팩 상태 재읽기 |
  | `preset` | `id` | `/form-presets` 목록 재읽기 (생성·수정·삭제 모두) |
  | `resync` | 없음 | 관심 자원 전체를 한 번 재읽기 |

- 작업·세션 저장은 `updated_at`만 바뀐 경우 알리지 않는다. Monitor는 probe·요금에서 `checked_at`을 뺀
  내용이 직전과 다를 때만 보내며 이벤트에는 `checked_at`도 포함한 전체 값을 담는다. 레지스트리 본문이 같으면 알리지 않는다.
  원본 쓰기는 내용 해시가 같아도 출처·작성 시각 등 팩 기록을 갱신하여 `pack`을 보낸다.
- 구독자별 큐는 256개. 꽉 차면 그 구독자의 큐만 비우고 `resync`를 넣으며 쓰는 쪽을 기다리게 하지 않는다.
  15초 동안 이벤트가 없으면 `: ping` 주석을 보낸다 (자원 변경이 아니며 재읽을 필요 없음).
- 먼저 구독하고 `hello`를 받으면 관심 자원을 한 번 읽는다. 재연결의 `hello`·`resync`에서도 전체를 보충해서 읽는다.
  연결이 끊기면 UI는 1초부터 최대 30초까지 간격을 늘려 재연결한다. 정상 연결 중 주기 GET은 없다.
  UI의 세션 경과 분·45분 표시는 `created_at`으로 계산하고 요청 없는 로컬 타이머로 갱신한다.
- 서버 외부를 확인하는 Monitor(활성 세션 probe 15초·계정 요금 60초), ComfyUI 결과·세션 종료 대기는 유지한다.
  외부의 같은 값을 반복 읽었다고 UI/Muse에 이벤트를 보내지는 않는다.
- 종료 신호는 `AppServer.handle_exit`에서 변경 허브를 먼저 닫는다. SSE가 끝나 열린 연결이 정리된 뒤
  lifespan 종료가 Monitor·워커를 멈춘다. lifespan까지 허브 닫기를 미뤄 스트림과 종료가 서로 기다리지 않는다.

### 세션 (sessions)
- `POST /sessions` — 세션 등록. body: `{name, comfy_url, sidecar_url?, sidecar_token?, gpu}`.
  `gpu`는 런타임이 `nvidia-smi`로 읽은 실제 이름이다. 모델·LLM 준비 상태는 등록이 아닌 사이드카 상태다.
  URL은 http + tailnet(100.64.0.0/10, fd7a:115c:a1e0::/48) 또는 루프백만 받는다. 호스트를 풀어 모든 주소를 검사하고 IP로 고정한다.
  같은 주소 + 같은 토큰의 재등록은 기록을 갱신하고 직접 사용 표시는 보존한다. 다른 세션의 상태는 바꾸지 않는다.
  수동 실행은 `world-maker notebook`으로 `colab/world_maker_runtime.ipynb` 하나를 만들어 업로드한다. `--build`는 없다.
  바탕은 ComfyUI 최신·인자 없음·VideoHelperSuite다. 시작 때 모델·LLM은 받지 않는다.
- `GET /models` — `{"gpus": [GPU 이름…], "bundles": {묶음 이름: {files: [{dest, url, sha256?, auth?, drive?}], llm?}}}`.
  `colab/models.json` 한 곳의 묶음은 krea, h3-image, h3-video, wan-video, smoke, qwen-llm이다. 같은 dest는 같은 파일이다.
- `GET /sessions[?probe=true]` — probe 면 감시자가 15초마다 읽어 둔 ComfyUI `/system_stats`(GPU·VRAM)와
  사이드카 상태 (`checked_at` 포함, 첫 확인 전에는 `comfy: null`).
- `GET /sessions/:id` — probe 포함. `GET /sessions?archived=true` 로 보관한 세션.
- 세션 보기(`GET /sessions`, `GET /sessions/:id`, `GET /state`의 세션 및 등록·표시 변경 응답)는
  `direct_use_at`(직접 사용 버튼을 마지막으로 누른 시각, 없으면 `null`)과 `idle_stop_after`(그 세션의 유휴 기한, 초)를 포함한다.
  새 세션의 `direct_use_at`은 `null`이다. `idle_stop_after`는 `World.idle_limit(session)`이 고르는 값으로,
  표시가 없으면 `World.idle_stop_after`(기본 600초), 있으면 `World.direct_use_stop_after`(기본 3600초)다.
- `POST /sessions/:id/direct-use[?on=false]` — `user`만 직접 사용 표시를 넣고 뺀다. `on`은 기본 `true`다.
  활성 세션만 변경할 수 있고, 넣을 때 그 세션의 열린 `session.stop` 또는 `running` 작업이 있으면 거절한다. 표시 중인 세션은 사용자 차례라 자동 선택·바꾸기에서 빠진다.
  열린 종료 작업이 있어도 빼기는 가능하다. 성공은 200 + 세션 보기, 없는 세션은 404,
  `agent`·`runtime`은 403이다. 비활성 세션의 넣기·빼기와 열린 종료 작업이 있는 세션의 넣기는 400이다.
  표시 넣기·유휴 판정·작업 접수·세션 선택과 running 기록은 같은 `World.admit` 잠금 안에서 한다. 넣기는 사이드카에 ComfyUI로 GPU 넘기기를 요청하고 응답한 뒤 화면을 연다. 실패는 세션 카드에 표시한다.
  넣을 때마다 지금 시각을 `direct_use_at`에 저장하므로 다시 눌러도 활동이 된다.
  빼면 `direct_use_at`이 `null`이 되고, 표시 해제로 갱신된 시각부터 10분 규칙을 쓴다.
  표시는 서버 재시작에도 세션 기록에 남는다. 표시를 먼저 기록해 세션을 예약하고 GPU 응답은 `admit` 밖에서 기다린다.
  그동안 다른 세션의 종료 접수·control 실행·입력 업로드는 진행한다. 응답 전에 표시를 끄거나 다시 요청하거나 종료를 접수하면
  이전 응답으로 현재 표시·오류를 덮거나 화면을 열지 않는다.
- `POST /sessions/:id/archive[?archived=false]` — **[v0.1]** 종료된(`stopped`) 세션만 보관, `user` 만. 활성 세션은 숨길 수 없다.
- `POST /sessions/:id/stop` — `session.stop` 작업을 만든다 → 202 + 작업. **게이트 없음 (2026-11-10)**: 종료 대기가 곧 과금이라 접수 즉시 실행한다.
  `POST /jobs {"kind": "session.stop", "params": {"session_id": …}}` 와 같은 동작이며, 이 경로를 쓰는 것을 권한다.
  두 경로 모두 `agent`가 `direct_use_at`이 있는 세션의 종료를 요청하면 400이고, 이유에 `사용자에게 요청`이 담긴다.
  표시가 없는 세션의 `agent` 종료, 표시된 세션의 `user` 종료와 서버 유휴 종료는 그대로 접수한다.
  이 거절은 `session.stop` 접수에만 적용하며, `session.start` 취소·실패 시 런타임 정리 경로는 바꾸지 않는다.
  실행: 사이드카에 해제 요청 → `google.colab.runtime.unassign()` → 사이드카 무응답 확인(없는 세션만 ComfyUI) → `stopped`
  → `colab usage` 폴링.
  - 사용률 0/hr · 활성 런타임 0 → `succeeded`, `billing_verified: true`, `result.billing` 에 마지막 값.
  - `colab usage` 를 못 읽음 → `succeeded`, `billing_verified: false`, 이유 기록 (사람이 확인).
  - 제한 시간(기본 300초) 안에 0/hr 이 안 됨 → `failed` (세션은 런타임이 응답하지 않으므로 `stopped`).
    단, 응답하는 다른 활성 세션 수 + 런타임을 쥔 실행 중 작업 수가 1 이상이고, 계정의 활성 런타임 수가
    그 합 이하면 `succeeded` + `billing_verified: false` + `note` + `other_active_sessions` + `other_runtime_jobs`.
    메모에는 세션과 작업 수를 적는다. 계정 단위 값이므로 이때는 0/hr을 확정하지 않는다.
  - 성공 결과에는 `shutdown_requested`·`comfy_unreachable: true`(이름과 달리 사이드카 우선 무응답 판정)와 `billing_verified`·`billing`, 필요하면 `note`가 있다.
    `billing`은 마지막 스냅샷이다. 사이드카의 종료 요청 성공이나 ComfyUI 무응답만으로 요금 해제를 단정하지 않는다.
  - 살아 있는 다른 세션은 사이드카 응답(없는 세션만 ComfyUI)으로 센다. ComfyUI가 꺼져 있어도 사이드카가 응답하면 살아 있다.
     준비 중 시작의 런타임 소유도 함께 세되, 학습은 등록된 세션을 쓰므로 별도 소유자가 아니다.
     내부 runtime·plan은 작업 API에 노출하지 않는다.

#### 유휴 자동 종료

- Monitor는 활성 세션 probe 뒤 감시 주기(기본 15초)마다 유휴를 판정한다. 사이드카가 있는 활성 세션의
  마지막 활동부터 그 세션의 기한(`World.idle_limit(session)`)이 지났고 아래 조건을 모두 만족하면
  `session.stop`을 `created_by: "server"`로 접수한다. 종료 절차·요금 확인은 수동 종료와 같다.
  로그에는 `유휴 자동 종료`라는 이유와 마지막 활동 시각·지난 분이 남는다.
  기한은 직접 사용 표시가 없으면 기본 10분, 있으면 기본 60분이며 유휴 조건·마지막 활동 규칙은 같다.
  - 해당 세션에 묶인 작업이 없다. 묶임은 끝나지 않은 작업의 기록 또는 명령 `session_id`,
     그리고 끝나지 않은 부모의 `runtime.child`가 가리키는 자식의 `session_id`로 정한다.
     다른 세션의 작업·세션 미정 대기는 보호하지 않는다. 모델 준비 상태로 별도 보호하지 않는다.
- 마지막 활동은 세션 기록의 `updated_at`(등록·직접 사용 표시 변경), 그 세션의 끝난 작업의 `updated_at`,
  감시자가 GPU 사용률을 10% 이상으로 읽은 마지막 시각, 감시자가 만들어진 시각 중 가장 늦은 것이다.
  끝난 작업의 보관·복원도 기록 갱신 시각부터 다시 센다. 서버 재시작 직후에는 그 전 GPU 사용을 모르므로
  감시자 생성 시각부터 그 세션의 기한(기본 10분 또는 직접 사용 중 60분)을 기다린다. 브라우저 탭 열림은 사용 신호가 아니다.
  주소를 붙여 넣어 연 것만으로는 표시가 생기지 않아 10분 규칙과 GPU 사용 신호가 적용된다.
- 세션당 열린 종료 작업은 하나다. 종료 실패 후 세션이 활성으로 남으면 실패 작업의 `updated_at`부터
  그 세션의 기한 뒤 다시 시도한다. 자동 종료 접수 뒤 새 작업이 들어오는 경우는 수동 종료와 같다.
   사이드카가 없는 세션은 자동 종료 대상이 아니다.
- 착륙 뒤 사용자가 실제 Colab에서 직접 사용 표시와 작업이 없는 세션의 등록 10분 뒤 `server` 종료 작업과 요금 0/hr을 확인한다.
  유휴 A100이 GPU 사용률 10% 미만으로 읽히는지도 확인한다. 10%는 측정 없이 고른 시작값이며,
  실제 확인은 아직 하지 않았다. 자료는 종료 작업 로그와 세션 카드다.
  직접 사용 기능의 새 탭·배지·10분 뒤 유지·표시 해제 뒤 10분 종료 및 휴대폰 폭 확인은
  `docs/colab.md`의 사용자 착륙 뒤 확인 항목을 따른다. 이 실제 세션·화면 검증도 아직 하지 않았다.

### 작업 (jobs)
- `POST /jobs` — `{kind, params}`. 접수 시점에 params 를 검증하고, 틀리면 400.
  kind 마다 받는 키가 정해져 있고 그 밖의 키는 거부한다. params 는 256 KiB 까지.
  `session.stop` 은 세션당 열린 작업 하나만. `session_id` 를 주면 그 세션이 지금 활성이어야 접수된다.
- `GET /jobs[?state=&limit=&archived=&session_id=&kind=]`, `GET /jobs/:id` — 기본은 보관하지 않은 작업만.
  `session_id` 를 주면 그 세션에 속한 작업(시작·생성·세션 LLM을 쓴 프롬프트 쓰기·학습·모델 바꾸기·종료)만 고른다.
  목록의 `kind`·`state`는 같은 이름을 여러 번 줄 수 있다(예: `?kind=gen.image&kind=gen.ab&state=queued&state=failed`).
  각 필터는 준 값 가운데 하나와 맞으면 고르고, 두 필터를 함께 주면 둘 다 맞아야 한다.
  생략한 필터는 거르지 않고, 하나만 주면 그 값만 고른다. 없는 값은 아무 작업과도 맞지 않으며 쉼표로 묶는 형식은 없다.
  `archived`(기본 `false`)·`session_id`를 포함한 필터를 먼저 적용한 뒤 최신 `limit`개를 최신순으로 돌려준다(`limit` 기본 100, 범위 1~1000).
- `POST /jobs/:id/archive[?archived=false]` — **[v0.1]** 목록 정리(보관·보관 해제), `user` 만. **끝난 작업(완료·실패·취소)만** —
  확인을 기다리는 게이트나 돌고 있는 작업은 목록에서 숨길 수 없다. 상태는 바뀌지 않는다.
- `POST /jobs/archive-finished` — 끝난 작업을 한 번에 보관 → `{archived: n}`. `user` 만.
- `POST /jobs/:id/cancel` — queued/awaiting_confirm 은 즉시, running 은 작업 기록에 취소 요청을 남기고
  (재시작해도 유지) 핸들러가 멈추면 `cancelled` 로 끝낸다. 취소가 요청된 작업은 어떤 예외로 끝나든
  (원격 실패, 세션 사라짐 포함) 결과가 취소다.
  ComfyUI 생성 작업이 성공 외의 방식(실패·취소)으로 끝나면, 작업 기록에 남은 모든 prompt 를 ComfyUI 큐에서
  지운다(실행 중이면 interrupt). 원격에 일을 남기지 않는다.
  게이트 작업도 user·agent 모두 취소·거절한다. 지금 게이트가 달린 kind는 없다.
  `pipeline.run` 취소는 열린 자식에도 취소를 요청한다.
- `POST /jobs/:id/confirm` — **[v0.1]** 게이트 확인. user·agent.
- `GET /jobs/:id/logs[?offset=]` — 텍스트. 응답 헤더 `X-Log-Offset`을 보관하고, 그 작업의 `job.log` 이벤트가 오면 다음 읽기의 offset으로 쓴다 (바이트 위치).
- `GET /jobs/:id/outputs/:name` — 살아 있는 결과 파일. 휴지통·비우는 중 결과는 404다.
  `name` 의 `/` 는 경로 구분 그대로 쓴다 (`…/outputs/arm0-0.6/MMDD-NNN.png`).
- `GET /jobs/:id/manifest` — 매니페스트 — 작업이 성공하면 생긴다. `{job, kind, created_by, session_id, params,
  conditions, inputs, outputs, inputs_verified}` — 이것만으로 무엇을 어떤 조건(템플릿·파일 SHA-256)으로 돌려
  무엇이 나왔는지 감사할 수 있다. 학습도 런 등록 뒤 매니페스트를 남긴다.
- `GET /kinds` — **[v0.1]** kind 목록: `{kind, gate, needs_session, lane, params}` (`params` 는 키 → JSON 타입).
  타입은 `string`·`object`·`array`·`integer`이며, 생성의 `count`는 `integer`다 (불리언은 정수로 받지 않는다).

#### 생성 결과 휴지통

쓰기 세 가지는 `user`·`agent`만 가능하며 `runtime`은 403이다. 읽기 두 가지는 모든 토큰 역할에 허용한다.
대상은 끝난(`succeeded`·`failed`·`cancelled`) `gen.image`·`gen.ab` 작업 결과이며 보관된 작업도 포함한다.
열린 작업·공장·굽기 결과·입력 파일·작업 기록 자체는 삭제 대상이 아니다. 작업·세션 보관·보관 해제는 기존대로 `user` 전용이다.

- `POST /outputs/trash` — `{items: [{job: "job_…", name: "MMDD-NNN.png"}]}` → `{trashed: n}`.
  `items`는 1~1000개다. 없는 작업, 끝나지 않은 작업, 대상 아닌 kind, 살아 있는 결과에 없는 이름,
  같은 `(job, name)` 중복, 빈 목록·상한 초과는 400이다. 이미 휴지통인 결과도 거절한다.
  전체 항목을 먼저 검증하고 하나라도 틀리면 아무 기록도 바꾸지 않는다. 성공하면 `trashed_at`을 기록하고 파일은 그대로 둔다.
- `POST /outputs/restore` — 같은 `{items}` 형식·개수 제한 → `{restored: n}`.
  휴지통 상태이고 `purging`이 아니며 파일이 디스크에 있는 항목만 받는다. 하나라도 아니면 400이고 아무것도 바꾸지 않는다.
  성공하면 `trashed_at`을 지워 원래 순서 자리로 되돌린다.
- `GET /trash` — `[{job: <공개 작업>, output: <휴지통 항목>}]`, `trashed_at` 최신순.
  `output`에는 `trashed_at`과 있으면 `purging`이 포함된다. `job.outputs`에는 살아 있는 결과만 있다.
- `GET /jobs/:id/trash/:name` — 휴지통 결과 파일. 휴지통에 없거나 파일이 없으면 404다.
  기존 결과 제공과 같이 이름을 기록에서 확인하고, 실제 경로가 그 작업의 `files` 안에 있는 일반 파일인지 확인한다.
- `POST /trash/empty` — `{deleted: n}`. 휴지통·비우는 중 항목 전체를 항목마다 다음 순서로 영구 삭제한다.
  1. 작업 기록에 `purging: true`를 먼저 저장한다.
  2. 이름의 날·번호를 일련번호 대장에 남긴다.
  3. 파일을 지운다. 이미 없으면 넘어간다.
  4. `manifest.json`이 있으면 `outputs`에서 그 이름을 빼고 `atomic_write`한다.
  5. 작업 기록의 `outputs` 항목과 `result.outputs`·`result.arms[].outputs`의 그 이름을 뺀다.
  작업 로그(`job.log`)는 수정하지 않으며 다른 결과와 작업 기록 자체도 남긴다.
  1의 기록 쓰기가 실패하면 그 항목·파일은 휴지통 상태 그대로라 복원할 수 있다.
  1 뒤 쓰기 실패·서버 종료로 중단된 항목은 `purging: true`로 남아 복원이 400이며, 서버 재시작 뒤에도 다시 비우기로 남은 단계를 끝낸다.
  중간 실패는 500이고, 그때까지 끝낸 항목은 되돌리지 않는다.

판정·변경은 `World.trash_outputs(items, role)`·`restore_outputs(items, role)`·`empty_trash(role)`·`trash()`가 맡는다.
쓰기는 공통 역할 검사 뒤 `self.jobs.lock` 안에서 검증·기록한다. 검증 실패는 전부 거절하고,
기록 쓰기 실패(`RecordError`·디스크 오류)는 `Store.put` 규칙대로 실패한 작업의 메모리 기록을 바꾸지 않는다.

`outputs/serial.json`은 날(`MMDD`)마다 쓴 최대 일련번호를 남긴다(예: `{"1114": 13, "1116": 2}`).
`gen.next_serial(outputs_dir, day)`는 대장 값과 디스크의 그날 최대값 중 큰 값 + 1을 파일 쓰기 전에 대장에 저장한다.
`gen.remember_serial(outputs_dir, name)`은 비우기의 파일 삭제 전에 그 번호 이상으로 대장을 올린다.
두 함수만 같은 module lock 안에서 대장을 읽고 `atomic_write`하며 값을 줄이지 않는다. 대장·그날 키가 없으면 0으로 본다.
아직 남은 파일은 디스크 스캔으로 세고, 번호 없는 이름은 대장을 바꾸지 않는다. 별도 자료 이관은 없다.
그러므로 그날 마지막 결과를 영구 삭제하거나 서버를 재시작해도 썼던 번호를 재사용하지 않는다.

### 입력·자원 **[v0.1]**
- `POST /inputs` (multipart `file`) — 입력 이미지 저장 → `{ref: "input:<sha256>", sha256, bytes}`.
  파일당 64 MiB, 입력 폴더 전체 `$WORLD_MAKER_INPUTS_QUOTA`(기본 4 GiB) — 넘으면 507.
  작업 params 의 image 값은 이 `ref` 로만 준다 (로컬 경로 불가).
- `GET /inputs/:sha256`
- `POST /inputs/from-output` — `{job, name}` 결과 그림을 입력 저장소로 복사해 `POST /inputs`와 같은 답을 낸다.
  결과의 기록 SHA-256과 파일이 다르면 409, 결과가 없으면 404. 데이터셋·레퍼런스에 결과를 쓰는 길이다.
- `GET /workflows` — 워크플로 템플릿과 파라미터 정의, `template_sha256` (작업의 `conditions.template_sha256` 과 같은 함수).
  `ui`는 템플릿의 화면 메타(`menu`: image·video·hidden, `title`)를 그대로 낸다.
  `models`는 그래프·파라미터 기본값·선택지가 가리키는 `colab/models.json` 파일의 `{file, label}`다.
  `label`이 없으면 `null`이다. `repeat: true` 파라미터는 한 칸만 나오며 개수 상한 없이 늘릴 수 있다:
  작업 `values`에 `lokr_2`·`lokr_3_strength`처럼 번호 붙은 키를 주면 그 번호까지 노드를 늘린 템플릿으로 접수하고
  (복제본에 `repeat_of`, 빈 칸은 그래프에서 빠짐) 그 템플릿이 계획과 `template_sha256`에 고정된다. 폼 프리셋도 같다.
- `GET /prompt-models` — 프롬프트 모델 목록 `[{name, note, judge}]`. `note`는 지금 사용할 수 없는 이유이며 사용 가능하면 `null`이다.
  `judge`는 스틸 내용 검수(video.stills judge)에 쓸 수 있는지(그림을 받는지)다.
  이 응답에는 `vision` 표시가 없다. 레퍼런스를 받을 수 있는지는 접수 시 검증한다.
- `GET /kiln/profile` — 학습 선택지 `{default_model, default_gpu, models: [모델 id…], gpus: [GPU…]}`.
  `gpus`는 `colabcli.GPUS`의 정렬된 목록이다. `user`·`agent`가 읽으며 `runtime`은 403.
  기본 모델·GPU와 모델별 학습 설정은 `colab/kiln.json` 한 곳에서 읽는다 (아래 `kiln.bake` 참조).
- `GET /loras` — 로컬 LoKr 폴더(`.world-maker/loras` 또는 `$WORLD_MAKER_LORAS`)의 파일
  `[{name, bytes, sha256}]`. `sha256` 은 이미 계산된 것만 (없으면 `null`). 작업 params 의 lora 값은 이 `name`
  (확장자 포함 파일 이름) 그대로다.
- `GET /loras/:name` — 파일 하나의 `{name, bytes, sha256}` (필요하면 계산). `conditions.files` 와 대조하는 데 쓴다.

### 생성 폼 프리셋 (form-presets)

모두 `user`·`agent`가 읽고 쓰며 `runtime`은 403이다. 저장소의 `presets/` 자료와는 별개다.

- `GET /form-presets` → 이름순 목록 `[{id, name, workflow, values, revision, updated_at, updated_by}]`.
  파일이 없으면 빈 목록이다. 템플릿이 바뀌거나 없어져도 저장된 프리셋을 목록에서 지우지 않는다.
- `POST /form-presets` — `{name, workflow, values}` → 201 + 새 프리셋. 서버가 새 `id`를 만들며 `revision`은 1이다.
- `PUT /form-presets/:id` — `{name?, values?, base_revision}` → 200 + 수정한 프리셋.
  준 필드만 바꾸며 `values`는 그 객체 전체를 교체한다. 성공마다 `revision`이 1 오른다.
  `workflow`는 수정하지 않는다. `updated_at`은 저장 시각이고 `updated_by`는 요청한 토큰 역할이다.
- `DELETE /form-presets/:id?base_revision=n` → 204 (본문 없음).
- PUT·DELETE 대상이 없으면 404다. `base_revision`은 필수인 1 이상 정수이며 현재 `revision`과 다르면 409이고 저장하지 않는다.
  충돌 시 작성값을 유지하고 목록을 다시 읽어 변경을 합친 뒤 새 판본으로 요청한다. 자동 덮어쓰기는 하지 않는다.
- `name`은 앞뒤 공백을 잘라 1~80자다. 같은 워크플로에 같은 이름이 있으면 409이며 다른 워크플로면 허용한다.
- 생성 또는 `values` 수정 시 `workflow`는 현재 템플릿에 있어야 한다. `values`는 해당 템플릿 파라미터의 객체이며,
  `prompt`와 `type: "image"` 키는 담을 수 없다. 값은 워크플로의 `_coerce` 타입·범위·선택지 규칙으로 검사한다.
  optional 파라미터의 `null`·빈 문자열은 미사용(`null`)으로 저장한다. 빠진 파라미터는 채우지 않는다.
  잘못된 요청 객체·이름·워크플로·키·값·판본 형식은 400이며 어떤 항목도 저장하지 않는다.
- `<데이터 디렉터리>/form-presets.json`의 모양은 `{"presets": [<위 프리셋>…]}`이다.
  `World.admit` 안에서 읽기·검사·원자 저장을 하고 저장이 성공한 뒤 `preset{id}` 이벤트를 보낸다.
  목록 캐시는 없으며 저장 실패 시 다음 읽기도 원래 파일을 따른다. `hello`·`resync`에서도 목록을 다시 읽는다.
- 읽을 수 없는 파일·잘못된 JSON/필드 모양은 서버 시작을 막지 않는다. 해당 요청에서 경로와 이유를 담은 503을 낸다.
  파일 저장 실패도 503이고 변경 이벤트를 보내지 않는다.

### 학습 데이터셋 (datasets)

캐릭터 팩과 상관없이 LoRA를 학습할 재료(그림 + 캡션). `user`·`agent`가 읽고 쓰며 `runtime`은 403이다.
정본은 `<데이터 디렉터리>/datasets/<id>.json`, 학습 결과는 `datasets/<id>/runs/<작업 id>/`다.

- `GET /datasets` → 최근 수정순 요약 `[{id, name, purpose, style, trigger, runs, revision, version, captioned, count, …}]`.
- `POST /datasets` — `{name, purpose, style, trigger, items?}` → 201. `purpose`: identity·style·concept,
  `style`: `colab/visual.json` styles의 이름(학습 프로필과 LoRA를 꽂을 워크플로), `trigger`: 공백·쉼표 없는 2~40자.
- `GET /datasets/:id` → 전체 `{…, items: [{ref, caption, anchor?, weight?, source?}], runs: [...], version, captioned}`.
- `PUT /datasets/:id` — `{base_revision, name?, purpose?, style?, trigger?, items?}`. `items`는 목록 전체를 교체한다.
  항목의 `ref`는 PNG·JPEG·GIF·WebP 입력이어야 하고 겹치지 않으며 최대 400개, `caption`은 2000자 이하,
  `anchor`(기준 얼굴)는 하나까지다. `weight`(강도)는 0.1~1, 기본 1 — 학습 손실에 곱해 그 그림을 덜 따라 배운다
  (1이면 저장하지 않는다). 판본이 다르면 409.
- 학습은 그림마다 짧은 변을 넘지 않는 가장 큰 해상도(512·768·1024 중, 더 작으면 512)로만 쓴다 — 작은 조각을 키우면
  피부결이 뭉개진 채로 배운다.
- `DELETE /datasets/:id?base_revision=n` → 204. 이 데이터셋의 열린 `dataset.*` 작업이 있으면 409.
- `version`은 항목(ref·caption·anchor·weight) 내용 해시 앞 12자리다. 저장마다 `dataset{id}` 이벤트를 보낸다.
- `runs[]`: `{job, version, trigger, style, steps, step, lora, by: auto|pick, reason, session_id, checkpoints: [{step, score, sha256, bytes, local, samples}]}`.
  `local: false`는 아직 학습한 런타임에만 있는 체크포인트다(기록에 `local`이 없으면 받은 것).

### 캐릭터 팩·공통 레지스트리

모두 `user`·`agent`가 읽고 쓴다 (`runtime` 403). 저장 위치는 `$WORLD_MAKER_PACKS/<id>/`,
팩 id는 토큰 `ch_` 뒤의 영문 소문자·숫자·밑줄 3~6자다. 파일 모양과 단계별 상세는 `spec/factory.md`.

- `POST /packs` — `{concept, token, mode?, from_job?}` → 201 + 상세 팩.
  `mode` 기본 `manual` (이때 `from_job` 없음), `auto` 직접 요청은 400.
  `semi`는 성공한 target `concept`의 `factory.generate` 작업 id가 필요하다.
  `concepts.json`은 `[{concept, token}]`이고, 컨셉이 어느 후보의 concept과도 같지 않으면 `edited: true`.
  컨셉 형식·토큰 규약 오류 400, 이미 있는 토큰 409.
- `GET /packs` → `[{id, name, token, version, stages, stale}]`.
- `GET /packs/:id` → `{id, token, name, version, files, stages, stale, last_audit, runs, last_run}`.
  `files`는 `{경로: {sha256, bytes, mode, from_job, edited, based_on, by, at}}`,
  `last_audit`는 마지막으로 성공한 감사 작업의 `{job, pack_version, ok, errors, warnings}`
  (errors/warnings는 개수)이며 없으면 `null`이다.
  마지막 감사는 성공한 감사 작업 중 접수 시각(`created_at`)이 가장 최근인 것이며 보관 여부와 무관하다.
  `runs`는 `runs/<작업 id>/meta.json`이 게시된 런만 `at` 오름차순으로 나열한다. 각 항목은
  `{run, job, at, pack_version, dataset_version, model, gpu, verified, pass, round, resumed_from}`이고 `last_run`은 마지막 항목(없으면 `null`)이다.
  학습은 원본·`pack.json`의 `files`·`version`·단계를 바꾸지 않는다. `GET /packs` 목록에는 런 필드를 더하지 않는다.
  `stages`는 S1~S5의 `미시작 | 진행 중 | 확정 | 재실행 필요`, `stale`은 재실행할 원본 경로 목록이다.
  단계는 저장하지 않고 `based_on`·현재 원본·감사로 계산한다. 별도의 팩 확정 작업·기록·단계는 없다.
- `GET /packs/:id/files/<path>` → 원본 바이트 + `X-Sha256`. 원본이 없으면 404.
- `PUT /packs/:id/files/<path>?mode=manual|semi&from_job=<id>` → 200 + 상세 팩.
  허용 경로는 `concept.json`, `canon.md`, `canon.json`, `refs/refs.json`,
  `dataset/{coverage.json,items.jsonl,eval.jsonl,scoring-groups.json}`, `identity/<작풍>/selection.json`.
  작풍은 `[a-z0-9][a-z0-9_-]*`. 그 밖의 경로·`mode=auto`는 400.
  `semi`는 같은 팩에 대한 성공한 `factory.generate`와 같은 이름의 초안이 필요하며 `edited`는 바이트 차이다.
  대상이 작업 `conditions.inputs`에 있으면 현재 SHA-256이 그 접수 입력과 같아야 한다 (아니면 409).
  `based_on`은 수동이면 쓰는 순간의 윗단계 해시, 생성 초안이면 작업의 접수 입력과 함께 만든 윗단계 초안 해시다.
- `GET /pack-registry/_tags.json|_boundary.json|_worlds.json` → JSON 바이트 + `X-Sha256` (없으면 404).
- `PUT /pack-registry/_tags.json|_boundary.json|_worlds.json` → `{name, sha256, bytes}`.
  `_worlds.json`은 세계관 목록 `{worlds: [{id, name, genre, lore, cast: {팩 id: "home"|"cameo"}}]}`다. id·name은 각각 겹치지 않고,
  `cast`는 있는 팩만 가리키며 `home`(소속)은 팩마다 한 세계뿐, `cameo`(까메오)는 여러 세계에 둘 수 있다. 어기면 400이다.
  생성·감사 입력이 아니다. 접수에 `world: <id>`를 주면 서버가 그 값을 `slots: {genre, world: name, lore}`로 고정하고 만든 팩을 `home`으로 넣는다.
  모양은 각각 `{axes: {축: [문자열]}}`, `{skeletons: [{id: 문자열, ...}]}`; 모양 오류 400.
- 두 PUT 모두 본문 바이트의 `X-Sha256`과 편집을 시작한 버전의 `X-Base-Sha256`이 필수다.
  새 파일이면 base 헤더는 빈 값. 누락 400, 본문 해시 불일치 422, 현재 기록/레지스트리와 base 불일치 409이며 쓰지 않는다.
  409에서는 최신 내용을 다시 읽고 사용자/Muse의 변경을 합친 뒤 새 base로 쓴다. 자동 재시도로 덮어쓰지 않는다.
- S5 확정에는 dataset 네 원본이 현재이고, 마지막 성공 `factory.audit`가 지금 팩 버전에서 `ok: true`이며,
  감사 매니페스트 `inputs`의 `_tags.json (팩 루트)`·`_boundary.json (팩 루트)` 해시가 지금 레지스트리와 같아야 한다.
  레지스트리만 바뀌면 S5 감사의 현재성은 달라지지만 팩 버전은 바뀌지 않는다.
  레퍼런스 원본 `refs/refs.json`과 감사의 해시 대조는 남지만 팩 안에 그림 사본을 복사하는 단계는 없다.
  옛 팩 확정 기록이나 회차 없는 런을 읽는 호환 분기·자동 이관은 제공하지 않는다.

### 파이프라인 진행 상황

`GET /pipeline` — `user`·`agent`는 200, `runtime`은 403. `pipeline.status(world)` 한 곳에서 계산한 목록을 돌려준다.
작업 API는 내부 `runtime`을 노출하지 않으며 이 응답에는 표시용 `step`·`stop`만 투영한다.

```json
[{"pack":"teto", "name":"테토", "token":"ch_teto", "version":"…",
  "character":"ready", "stale":[],
  "bake":{"run":"job_…", "job":"job_…", "at":"…", "round":2,
          "model":"…", "gpu":"A100", "verified":true, "pass":false},
  "open_bake":null,
  "run":{"job":"job_…", "state":"failed", "through":"bake", "slots":null,
         "model":"…", "gpu":"A100", "step":"bake",
         "stop":{"at":"bake", "reason":"…", "job":"job_…"}, "created_at":"…"}}]
```

- 팩마다 한 줄이다. `character`는 S5가 `확정`이고 stale이 비면 `ready`, 그 밖에는 `partial`이다.
- `bake`는 지금 팩 버전의 마지막 런만 위 필드로 투영하며 없거나 옛 버전이면 `null`이다.
  팩 상세의 `last_run`과 달리 이 투영에는 `pack_version`·`dataset_version`·`resumed_from`이 없다.
- `open_bake`는 이 팩의 열린(`queued`·`running`) 학습 id 또는 `null`이다.
- `run`은 이 팩의 가장 최근 보관되지 않은 `pipeline.run` 또는 `null`이다.
  팩 연결은 내부 `runtime.pack`, 아직 돌지 않은 queued 실행은 `params.pack`으로 찾는다.
  `slots`는 접수 값(팩 시작이면 `null`), `model`·`gpu`는 conditions, `step`·`stop`은 runtime에서 온다.
- 팩이 아직 없는 queued/running 실행은 각각 한 줄 더한다. 이때 `pack`·`name`·`token`·`version`·`bake`·`open_bake`는
  모두 `null`, `character: "none"`, `stale: []`이며 `run`에 실행이 들어간다.
- `run.world`는 세계를 골라 시작한 실행의 세계 id(아니면 `null`)다.
- 팩 없이 failed로 끝난 실행도 같은 출발점(slots 또는 world)으로 뒤에 접수한 실행이 없으면 한 줄 남는다.
  후속 실행은 보관돼도 앞 실패 줄을 대체한다. 다른 slots의 실행은 대체하지 않는다.
  보관된 작업 자체는 줄을 만들지 않으며 팩의 `run` 후보도 아니다. 팩 없는 cancelled/succeeded 실행은 줄을 만들지 않는다.
- UI는 `job`·`pack` 이벤트로 이 목록을 다시 읽고, 초기 진입·`hello`·`resync`에서도 보충한다. 서버 조회 타이머는 없다.

### 작업 kind
- `gen.image` — 단일 생성.
  params: `{workflow, values, session_id?, prompt_job?}` 또는 `{graph, session_id?}` (ComfyUI API 그래프 직접).
  `values` 는 템플릿 파라미터(prompt, seed, steps, lokr, lokr_strength, 포즈 image …).
  `graph` 직접 지정은 user·agent 모두 쓸 수 있다.
  그래프 직접 지정은 앱이 입력을 알 수 없으므로 결과와 매니페스트에 `inputs_verified: false` 를 남긴다
  (입력 SHA-256 대조는 템플릿의 image 파라미터 `input:<sha256>` 로만 된다).
  숫자 파라미터는 템플릿의 `min`/`max` 범위를 지킨다.
  빠진 값은 기본값으로 채우고, 채운 **고정 조건 전체**를 `result.values` 에 남긴다.
  LoKr 는 원격 SHA-256 이 다르면 사이드카로 업로드한다.
  선택 문자열 `prompt_job`은 레퍼런스를 보고 쓴 `prompt.write` 작업 id다. 그 작업이 존재하고 kind가
  `prompt.write`, 상태가 `succeeded`이며 `conditions.references`가 비어 있지 않아야 한다. 보관 여부는
  보지 않는다. 워크플로에 `prompt` 파라미터가 있어야 하며 `graph` 직접 지정과 함께 줄 수 없다.
  어긋나면 400이고 작업을 만들지 않는다. 이 값은 위 `conditions` 기록을 위한 것이며 생성 모델에
  레퍼런스를 직접 전달하거나 접수 때 프롬프트를 자동으로 고쳐 쓰지 않는다.
- `gen.ab` — 같은 조건에서 축 하나만 바꾼 생성 묶음.
  params: `{workflow, values, axis, arms: [값…], session_id?, prompt_job?}` (graph 직접 지정은 축으로 쓸 파라미터가 없어 받지 않음).
  `prompt_job`은 `gen.image`와 같은 선택 문자열·검증 규칙·기록 규칙을 따른다. 축이 `prompt`이면
  각 arm의 프롬프트를, 다른 축이면 고정 프롬프트를 원천 `result.text`와 비교한다.
  `axis` 를 `values` 에 넣으면 거부.
  결과: `{axis, fixed, arms: [{index, value, outputs}]}`, 결과 파일 이름은 `arm<i>-<값>/…`.
- `gen.pose` — **[v0.1]** 별도 kind 대신 `image` 파라미터(포즈 입력)를 가진 템플릿 + `gen.image`/`gen.ab`
  로 표현한다. 어댑터 strength 축은 `gen.ab` 의 axis.
- `prompt.write` — 메모와 레퍼런스 그림을 글 프롬프트로 옮긴다. 게이트 없음. 외부 모델은 `prompt`, 세션 모델은 `gen` 줄이다.
  세션 모델은 세션이 없어도 고를 수 있고 차례에 A100 세션 선택·열기 → LLM으로 넘기기 → 모델 설정의 bundle(qwen-llm) 갖추기 → 호출 순이다.
  기록한 session_id로 그 세션을 묶고, 끝난 기록 updated_at은 마지막 활동이다.
  - params: `{model, text?, workflow?, references?, mode?, session_id?}`. `model`은 `prompts/models.json`의 이름,
    `workflow`는 선택한 템플릿의 설명을 지시문에 더하는 용도다. `text`는 최대 8000자다.
  - `mode`는 `write`(기본) 또는 `apply`다. `write`는 메모를 새 프롬프트로 쓰며 레퍼런스가 있으면
    `text`를 생략하거나 비워도 된다. 메모와 레퍼런스가 모두 없으면 400이다.
    `apply`는 비어 있지 않은 `text`(기존 프롬프트)와 레퍼런스가 모두 필수다.
    기존 문장과 세부를 유지하고 체크한 항목을 반영하는 데 필요한 만큼만 고쳐 전체 프롬프트를 낸다.
    모르는 `mode`는 400이다.
  - `references`를 주면 `[{ref: "input:<sha256>", aspects: [항목 id…]}]` 형태로 1~4개다.
    각 `ref`는 `POST /inputs`로 저장된 입력이어야 하며 같은 `ref`를 두 번 줄 수 없다.
    `aspects`는 아래 표에서 1개 이상, 중복 없이 고른다. 레퍼런스 순서는 받은 순서를 유지하고
    `aspects`는 표 순서(`content` → `composition` → `style` → `identity`)로 정규화한다.

    | id | 화면 이름 (모두 글로 옮김) | 모델에 전달하는 범위 |
    |---|---|---|
    | `content` | 내용·분위기 | subject matter, clothing, props, setting, lighting, color palette and mood |
    | `composition` | 구도·포즈 | framing, camera angle and distance, pose and placement of the subjects |
    | `style` | 화풍 | rendering style, medium, texture, line work and coloring technique |
    | `identity` | 인물 동일성 | the person's visible appearance: face shape, hair, skin tone, build and apparent age |

  - 그림 종류는 저장 확장자가 아니라 파일의 머리 바이트로 정한다. 같은 내용이 다른 확장자로
    저장되어 있어도 MIME과 모델에 전달할 첨부 이름은 같다. 다음 네 종류만 받는다.

    | 머리 바이트 | MIME | 첨부 확장자 |
    |---|---|---|
    | `89 50 4E 47 0D 0A 1A 0A` | `image/png` | `.png` |
    | `FF D8 FF` | `image/jpeg` | `.jpg` |
    | `GIF87a` 또는 `GIF89a` | `image/gif` | `.gif` |
    | `RIFF` + 4바이트 + `WEBP` | `image/webp` | `.webp` |

  - 위 계약 위반은 모두 400이다. 레퍼런스가 있으면 모델 설정의 `vision: true`가 필수이며,
    표시가 없으면 400(`이 모델은 그림을 받지 않습니다`)이다. 현재 네 모델에는 모두 표시가 있다.
  - 접수 때 공개 `conditions: {mode, references}`를 고정한다. 레퍼런스가 없으면 `references: []`다.
    내부 `plan`에는 모델·지시문과 각 레퍼런스의 `{ref, aspects, mime, name}`을 고정하며 API에는 내보내지 않는다.
    `name`은 받은 순서대로 `ref1.png` 같은 `ref<N><첨부 확장자>`다. 실행 전에 각 파일의 SHA-256을
    `ref`와 대조하고, 접수와 같은 종류 판정으로 MIME도 확인한다. 달라지면 모델 호출 없이 실패한다.
  - 지시문 끝의 `References:`에는 `Reference <N>: <체크한 항목의 범위>`만 들어간다.
    모델은 체크하지 않은 항목은 가져오지 않고 출력에 레퍼런스 그림을 언급하지 않는다.
    글 입력 머리말은 `write`가 `User note:`(메모가 비면 `(none)`), `apply`가 `Existing prompt:`다.
  - HTTP(`url`·`session`) 모델은 레퍼런스가 있으면 user `content`에 글 파트 하나와 받은 순서의
    `image_url` 파트(`data:<mime>;base64,…`)를 보낸다. 없으면 문자열로 보낸다.
    명령(`argv`) 모델은 작업 파일 폴더에 위 이름으로 그림을 복사하고 그 폴더에서 실행한다.
    지시문에 해당 파일 이름을 알려 주며, 성공·실패·취소 뒤 복사본을 지운다. 큰 그림도 줄이지 않는다.
  - 성공 결과: `{text, model}`. 생성 모델에 레퍼런스를 직접 전달하는 기능은 아니다.
    HTTP 오류는 상태 코드와 본문 앞부분, 명령 오류는 종료 코드와 stderr 끝부분을 기존 오류 경로로 남기고
    작업이 실패한다. 다른 모델로 자동 전환하지 않는다. 실제 모델이 그림을 받는지는 확인하지 않았으며,
    모델이 받지 못하면 그 호출 오류로 실패한다.
- `session.start` — 이 PC 의 Colab CLI 로 런타임을 띄운다. params `{gpu?}` (기본 `A100`, `colabcli.GPUS`), 세션 불필요,
  **게이트 없음**(`agent` 도 혼자 접수·실행), 줄 `provision`. Tailscale 키·Colab 로그인은 서버에만 있고 응답·로그에 나오지 않는다.
  세션 등록은 그대로 런타임이 `runtime` 토큰으로 한다 — 작업은 그 등록을 기다릴 뿐이다.
  접수 거부(400): 서버가 루프백에만 열림, GPU 이름 오류, 인증 키 없음, **열린 `session.start` 가 이미 있음**.
  실행: 취소·서버 종료를 확인하고 런타임 생성 → 런타임 코드·비밀값 업로드 → 커널에 준비 스크립트 전달 → 실행 시작 확인 → 새 세션 등록 대기.
  - GPU를 못 받으면 설정한 간격(`World.gpu_retry_wait`, 기본 300초)으로 횟수 한도 없이 다시 요청한다.
    경주면 간격은 세트 시작 사이다: 앞 세트가 끝나기 전이라도 다음 세트를 겹쳐 보내고(동시 `RACE_SETS`=3개까지),
    시작한 세트 수를 `runtime.race_sets`, 이긴 런타임 이름을 `runtime.won_name`에 남겨 재개 해제가 모든 세트 이름을 안다.
    아래 RuntimeError·로그 줄은 경주 없는 GPU 하나 요청의 규칙이다.
    `colabcli.create`의 `RuntimeError`일 때만 `colab stop`을 시도하고(실패해도 다시 요청함), 지역 소유(`owns`)와 기록의
    `colab_runtime`을 함께 내린 뒤 `GPU를 받지 못했습니다 — N분 뒤 다시 요청합니다(k번째)` 한 줄을 작업 로그에 남기고 기다린다.
    대기 뒤 취소·서버 종료 확인을 다시 한다. 대기 중 취소·서버 종료나
    다음 확인에서의 실패에는 `new`·`stop`을 더 하지 않는다. 다음 `new` 직전에 두 소유 표시를 함께 올린다.
    다음 요청을 기다리는 동안에도 시작 작업은 열려 있으므로 다른 시작은 접수할 수 없다. 다른 GPU로 띄우려면 먼저 취소한다.
    인증 키 검사 등의 `ValueError`와 확보한 뒤의 업로드·전달·등록 실패는 이 재확보 대상이 아니다.
  - 런타임 이름은 `wm-` + 시작 작업 id를 소문자·숫자·`-`로 바꾼 것이다(`_`는 `-`). CLI·로그·tailnet 호스트가 같은 이름이다.
     활성 세션의 `host`가 이 이름일 때만 자기 등록이다. 재개 waiting도 같다. 다른 먼저 등록된 세션은 잡지 않는다.
     `cu_start`는 키가 없을 때만 첫 `colab new` 직전에 `colab usage`를 한 번 새로 읽어 적고(못 읽으면 null) 재시도·재개 때 바꾸지 않는다.
  - 세션 수 상한은 없다(2026-11-28에 없앴다). 생성 의도와 소유 기록만 `admit` 안에서 처리하고,
     `colab new` 응답 대기는 밖에서 하므로 별도 제어 줄을 막지 않는다.
  - 전달마다 새 이름을 만들고 스크립트 맨 앞에서 `/content/wm_delivered/<이름>` 파일을 만든다
    (`WM_ROOT`가 있으면 `/content` 대신 그 루트). 앱은 닿기 전에 `colab ls -s <런타임> /content/wm_delivered`로
    5초(`World.deliver_poll`) 간격, 조회 한 번 최대 15초(`World.deliver_query_timeout`)로 확인한다. 조회 로그는 작업 로그에 남기지 않는다.
    종료 코드 0인 출력의 한 줄이 이 작업이 보낸 이름 중 하나와 같아야 닿은 것이다. 앞선 전달이 늦게 닿아도 인정한다.
    조회 실패·다른 이름·표식 없음은 런타임이 내려갔다는 신호가 아니다.
  - exec마다 45초(`World.deliver_timeout`) 안에 닿지 않거나 닿기 전에 exec가 끝나면 앞의 exec를 끝내고
    **같은 런타임에** 새 이름으로 다시 보낸다. 이 재전달에서는 런타임 생성·업로드를 반복하지 않으며 다시 보낼 때마다 작업 로그에 한 줄 남긴다.
    최대 3번(`World.start_resends`), 첫 전달 포함 4번이다. 다 닿지 않으면 해제를 시도하고
    `준비 스크립트가 런타임에서 돌기 시작한 것을 확인하지 못했습니다`와 보낸 횟수를 오류로 남겨 실패한다.
  - 닿은 뒤에는 다시 보내지 않고 그때부터 기본 1800초(`World.start_timeout`) 동안 등록을 기다린다.
    host가 자기 런타임 이름인 활성 세션이 등록되면 성공이다. **어느 전달의 exec든 종료만으로 실패하지 않는다.**
  - 런타임의 준비 실패는 해제 전에 `[wm-failed <전달 이름>]` 한 줄을 남긴다. 런타임 로그에 이 작업이 보낸 이름의
    실패 줄이 있으면 닿기 전·뒤 모두 다시 보내지 않고 해제를 시도하고 실패한다. 이름 없는 준비 실패 안내·CLI 오류 글은
    이 신호가 아니며, 실패 줄이 없다는 것도 성공·런타임 생존의 근거가 아니다. 닿은 뒤에는 등록·실패 줄·등록 기한·취소·서버 종료로만 끝난다.
  - 한 번의 확인 순서는 (닿기 전이면) 조회 → 취소 → 등록 → 서버 종료 → 실패 줄 → 다시 보내기·기한 판정이다.
    조회 중 들어온 취소·등록을 실패·다시 보내기보다 먼저 본다. 취소·서버 종료 확인은 조회 한 번(최대 15초)만큼 늦을 수 있다.
  - 서버 재시작 뒤 `phase: "creating"`이면 `colab_runtime`이 거짓이어도 남았을 수 있는 런타임의 해제를 먼저 시도한다.
    복구 해제는 취소·서버 종료 확인보다 먼저 하고 두 소유 표시를 내린다. 취소·종료 상태라면 새 `new` 없이 끝내며,
    그 밖에는 대기 없이 GPU 확보부터 한다. 남은 재시도 대기는 잇지 않는다. `phase: "waiting"` 재개는 같은 런타임 host의 등록만 기다린다.
    이때 새 런타임·업로드·exec·조회는 하지 않는다.
  결과 `{session_id, gpu, colab_session}`. 런타임을 쥐고 있는 동안 세션 등록 전에 끝나면
  (실패·취소·시간 초과·서버 종료, 예상 못 한 오류 포함) `colab stop`을 시도하고 그 결과를 작업 로그에 남긴다
  (stop이 실패하면 그렇게 적는다. 요금 0/hr 확인은 하지 않는다 — `/billing`으로 본다).
  확보한 뒤의 실패(업로드 실패·재전달 소진·준비 실패 줄·등록 기한)는 해제를 시도하고 실패하며 새 런타임을 요청하지 않는다.
  실패 작업을 자동 재접수하지 않는다. 런타임 로그는 서버의
  `<데이터 디렉터리>/colab-cli/<런타임 이름>.log`. CLI 실행 환경에는 커널 연결 대기용 `REQUEST_TIMEOUT=30`을 준다.
- `session.change_models` — `{session_id, bundles: [묶음 이름…]}` 필수. user·agent, 게이트 없음, `gen` 줄.
  모르는 묶음·세션 없음은 접수 거절한다. 파일과 LLM의 전체 목록을 갖추며, LLM 묶음이 있으면 먼저 LLM으로 GPU를 넘긴다.
  ComfyUI 모델 인식 재확인·30초 대기는 없다.
- 갖추기 공통: 그림·A/B는 렌더한 모든 그래프의 문자열 중 목록 파일 이름과 같은 항목 전체를 보낸다.
  lora 값은 PC 파일로 올리고 목록 loras 이름과 겹치면 접수를 거절한다. PC LoKr는 목록에 넣지 않는다.
  GPU 넘기기 → 갖추기 → 실행 순이며 파일 받기만 하는 요청에는 넘기기가 없다.
  사이드카 최종 파일·Ollama 목록을 기다리고 항목 오류면 실패, 둘 다 없이 1시간이면 남은 목록과 함께 실패한다.
  성공하지 못하고 끝나면 빈 목록을 보내 받기를 멈춘다. 모델 바꾸기의 재개 직후 취소·GPU 넘기기 실패처럼 갖추기 진입 전에도 같다.
  같은 배치도 전체 목록을 요청하되 이미 있는 것은 다시 받지 않는다.
- `session.stop` — 게이트 없음. 직접 사용 중인 세션의 `agent` 접수는 400(사용자에게 요청), 위 참조.
- `factory.audit` — 캐릭터 팩 1단 감사. params `{pack}` (팩 id), 세션 불필요, 줄 `factory`.
  결과 파일 `audit.json`·`cells.md`, `result`는 `{pack_version, ok, errors, warnings}` (오류·경고 개수).
  감사 오류가 있어도 작업은 성공할 수 있으므로 `state`와 `result.ok`를 구분한다. 감사한 원본은 매니페스트 `inputs`.
- `factory.generate` — 세션 불필요, 게이트 없음, 줄 `factory-gen`.
  params `{target, mode?, pack?, cells?, slots?, world?, count?, fix?}`; target은 `concept|canon|coverage|items|eval|world`,
  mode 기본 `semi` 또는 `auto`, count는 양의 정수(기본 1). concept은 pack 없이 `slots: {genre?, world?, lore?}`를 쓴다.
  비지 않은 채로 준 슬롯은 응답 값 대신 접수 값 그대로 후보의 `concept.slots`에 남는다.
  `world: <세계 id>`는 concept·world에만 준다(없는 세계 400). 그 세계의 값이 slots의 바탕이 되고 `conditions.world`에 남으며,
  concept으로 만든 팩은 그 세계의 `home`이 된다. target `world`는 pack·cells·fix 없이 세계관 초안 `world.json`(`{name, genre, lore}`)을 낸다.
  auto면 새 세계를 넣거나(`world` 없음) 그 세계의 genre·lore를 바꾸고(`world` 있음, name·cast 유지) `written: [세계 id]`를 돌려준다.
  나머지는 pack 필요. items의 `cells: [{element, format}]`를 생략하면 빈 셀 전부를 계획한다 (경계 셀 몫 먼저 예약).
  `conditions`는 `{target, mode, backend: {argv, model}, template_sha256, inputs, registry, expect, count}`와
  concept의 `slots` 또는 items의 계획된 `cells`를 고정한다. `expect`는 입력·대상 원본 해시(없음은 null),
  `registry`는 items가 쓸 공통 파일 해시(없음은 null)다. 템플릿 스냅샷은 내부 `plan`에 둔다.
  백엔드 미설정은 400. 실행 전에 입력·대상이 바뀌면 실패하며 자동 쓰기 때도 입력·대상·레지스트리를 재확인한다.
  `semi`는 원본을 건드리지 않고 `result: {drafts: [결과 이름]}`을 돌려준다. 채택은 위 팩 API로 한다.
  `auto`는 판정을 통과한 원본만 쓰고 `result: {written, rejected: [{id, reasons}]}`를 남긴다.
  written은 원본 경로 목록 (concept만 만든 팩 id 목록). concept은 중복 등으로 탈락한 후보를 건너뛰고 첫 성공 하나만 만든다.
  탈락이 있으면 `rejected.json`. items의 탈락은 `{id, reasons, item}`으로 응답 항목 본문도 남기되 `result.rejected`에는 본문을 넣지 않는다.
  다른 target의 탈락은 `{id, reasons}`다. 모두 탈락해 written이 비어도 작업은 성공할 수 있다.
  자동 모드에서 JSON 앞뒤의 글·객체 아닌 JSON·`concepts`/`eval`/`items` 목록 모양 오류 등 읽을 수 없는 응답도
  `succeeded` + `{written: [], rejected: [{id: <target>, reasons: [사유]}]}`로 끝낸다. 원본은 쓰지 않고
  `prompt.md`·`response.txt`·`rejected.json`·매니페스트만 남긴다(초안·`questions.json` 없음).
  같은 응답의 반자동 작업은 실패한다. 명령 실행 불가·종료 코드 오류·기한 초과는 자동 모드에서도 실패하며 자동 재시도하지 않는다.
  정상 해석한 결과 파일은 `prompt.md`·`response.txt`·`questions.json`과 초안이며, concept은 `concepts.json = [{concept, token}]`,
  나머지는 원본과 같은 이름이다. 일반 items 초안은 기존+새 항목 전체, eval은 문항·scoring-groups를 짝으로 쓴다.
  - `fix`는 앞 작업 id 문자열이며 `mode: auto`에서만 받는다. 조건 위반은 400이다.
    - **탈락 생성물 수정**: 같은 target·pack의 성공한 자동 `factory.generate`이며 `result.rejected`가 비지 않아야 한다
      (concept은 양쪽 모두 pack 없음). `conditions.fix = {job, kind: "rejected", sha256}`에 그 작업 `rejected.json` 해시를 고정한다.
      프롬프트 JSON의 `fix.rejected`에 그 파일의 내용·사유를 싣고, items 외에는 `fix.drafts`에 초안 파일명 → 본문을 싣는다.
      초안이 없던 읽을 수 없는 응답은 `drafts` 대신 `fix.response`에 `response.txt`를 싣는다.
      items는 탈락 항목 본문이 `rejected` 안에 있어 `drafts`를 넣지 않고, 남은 빈 셀만 계획해 통과분을 붙인다.
    - **감사 오류 수정**: 같은 팩·지금 버전의 성공한 `factory.audit`이고 `result.ok: false`여야 한다.
      target은 `items`, `cells`는 지정하지 않아야 하며 고치지 않은 자동 항목이 하나 이상 있어야 한다.
      `conditions.fix = {job, kind: "audit", sha256}`에 `audit.json` 해시를 고정하고 `conditions.cells = []`다.
      프롬프트의 `fix.audit_errors`에 감사 오류 목록을 싣는다. 현재 항목 전체는 기존 `inputs`로 간다.
      응답 items는 새로 붙일 항목이 아니라 교체다. 기존 id의 **고치지 않은 자동 항목**만 대상으로 하고,
      `format`·목소리·`source_fields` 집합·`skeleton`을 유지해야 한다. 단일 항목 판정, 응답 id 중복,
      교체 뒤 전체의 정규화한 prompt/response 중복도 검사한다. 통과분만 적용한 전체 파일을 쓰고 순서·수·셀을 유지한다.
      교체하지 않는 줄은 바이트 그대로 보존한다. 통과분이 없으면 원본·팩 기록을 쓰지 않는다.
      초안은 응답의 교체를 모두 적용한 전체 파일이고 원본은 통과한 교체만 적용한 전체 파일이다.
      교체의 `origin = {mode: "auto", from_job: <이번 작업>, edited: false}`는 초안과 원본에 동일하게 단다.
    - 실행 전에 고정한 근거 파일 해시가 달라지면 백엔드를 부르지 않고 실패한다. 원본 쓰기는 기존 `Packs.write_auto` 대조를 거친다.
  - 자동 항목 보호 판정은 `generate.untouched_auto` 한 곳에 둔다. `origin.mode: auto`이고 `from_job`이 같은 팩의
    성공한 자동 items 생성이며, 그 작업의 `dataset/items.jsonl` 초안에 지금 항목과 JSON 값이 같은 항목이 있어야 참이다.
    출처·초안이 없거나 사람이 본문을 고쳤다면 거짓이다. 파일 편집 API는 줄의 `origin`을 고쳐 쓰지 않으므로 표시만 믿지 않는다.
  - 빈 셀 계산은 접수와 파이프라인이 공유하는 `generate.empty_cells(world, pack)` 한 곳이다.
    정본·학습 계획표를 읽거나 검사할 수 없으면 `JobError`로 끝난다.
  생성 백엔드는 `WORLD_MAKER_GEN_CMD` argv JSON 배열, 선택 기록 `WORLD_MAKER_GEN_MODEL`,
  기한 `WORLD_MAKER_GEN_TIMEOUT`(기본 1800초). stdout·stderr는 파일로 받아 자식이 파이프를 잡아 줄을 멈추지 않는다.
  기한·취소에는 살아 있는 명령 트리를 끝낸다 (POSIX 프로세스 그룹, Windows `taskkill /T /F /PID`).
  정상 종료 뒤 POSIX는 남은 같은 그룹 자손을 정리하지만 Windows는 남은 자손을 쫓지 않는다.
- `video.storyboard` — 키프레임 영상 0단계, 장면 목록 쓰기. params `{model, idea, keyframes? 2~16(기본 4), seconds? 정수(기본 5), character?, session_id?}`.
  model은 prompt.write와 같은 목록·같은 호출 길(로컬 명령·HTTP·세션 LLM, 세션 LLM이면 gen 줄)이다. 지시는 `prompts/storyboard.md`, character면
  정본 외형 절을 함께 준다. 답(JSON)을 아래 프롬프트 검수에 넣고, 걸리면 걸린 이유를 붙여 한 번 더 쓰게 한다(최대 2번, 넘으면 실패).
  결과 `{constants, keyframes, segments, character, attempts, model}`, 결과 파일은 attempt-N.txt·storyboard.json.
- **프롬프트 검수**(`video.review_prompts`): 얼굴은 스틸로 검수하지만 옷·장소·빛의 연속은 프롬프트에 달려 있어 기계로 검수한다.
  `constants`(장면 내내 유지할 것, 0~8개, 빈 목록은 일부러 없음)가 모든 키프레임에 그대로(대소문자 무시) 있어야 하고,
  segments는 수(키프레임-1)·길이를 본다. 사람이 쓴 것이든 LLM이 쓴 것이든 video.stills 접수 때 같은 검수를 지난다. 글자 포함 검사뿐이다.
  `POST /video/review {constants, keyframes, segments?}` → `{problems: [...]}`는 접수 없이 검수만 한다. 화면은 규칙을 따로 갖지 않고 이것을 부른다.
- `video.stills` — 키프레임 영상 1단계. params `{keyframes: [장면 2~16], constants, character?, style?, workflow?, values?, candidates? 1~4(기본 2),
  segments?, judge?, session_id?}` 또는 `{storyboard: 성공한 video.storyboard id, …}`(이때 keyframes·constants·segments는 주지 않는다 — 고치려면 직접 준다).
  constants는 필수다(프롬프트 검수에 걸리면 400). 키프레임마다 후보를 생성한다(character면 그 정체성 LoKr·트리거, 없으면 workflow 필수). character의 S3 대표 얼굴이
  있으면 사이드카 작업 칸에서 얼굴 임베딩을 재 키프레임마다 유사도 하한(visual.json screen.min_similarity) 이상 중 가장 닮은 후보를 고른다.
  **내용 검수**: judge(그림을 받는 프롬프트 모델, 아니면 400)를 주고 constants가 있으면, 스틸 생성·얼굴 비교가 끝난 뒤
  키프레임마다 후보를 한꺼번에 보내 constants 각각이 그림에 보이는지 판정한다. 세션 LLM이면 판정용 세션을 따로 열지 않고
  같은 세션의 GPU를 LLM에 넘긴다(영상화는 시작할 때 ComfyUI로 되돌린다). 지시 `prompts/still-review.md`, 답은
  `{images: [{name, visible: {<constant>: bool}}]}` — 이름·키가 정확히 맞아야 한다. 모양이 틀리면 이유를 붙여 한 번 더, 또 틀리면 그 키프레임은
  판정 없음(missing null, 통과 아님). 답 원문은 결과 파일 `judge-kNN-<시도>.txt`, 키프레임 단위로 체크포인트한다.
  후보 통과 = (얼굴 비교가 있으면 하한 이상) 그리고 (판정이 있으면 missing이 빈 목록). 통과한 것 중 가장 닮은 것(얼굴 비교 없으면 첫 것).
  결과 `{keyframes: [{index, prompt, pick|null, ok: true|false|null, candidates: [{name, similarity, missing?}]}], review: pass|needs_review|unchecked,
  face_review: on|off, content_review: on|off, render}`. 검사가 하나도 없으면 첫 후보·ok null(unchecked). segments를 주었고 review가 pass면 같은 명령자로 video.render를 바로 접수하고 그 id를 render에 둔다.
- `video.render` — 키프레임 영상 2단계. params `{stills, segments: [{prompt, seconds}], picks?: {키프레임 번호: 후보 이름}, workflow?(h3-fl2va), values?,
  session_id?}`. 수동 검수는 picks로 한다(자동 선택을 덮거나 ok false를 채움 — 후보가 아니면 400, 고른 게 없으면 400). segments는 키프레임 수-1개이고
  seconds는 3~5초와 워크플로 길이 범위가 겹치는 곳(h3-fl2va는 4~5초). 고른 스틸을 입력(`input:<sha256>`)으로 등록해 구간 i를 스틸 i(첫 프레임)·i+1(끝 프레임)로
  만들고, PC의 ffmpeg로 다시 인코딩 없이 이어 `video.<확장자>`(outputs의 final true)를 낸다. 결과 `{video, segments, seconds}`.
- `kiln.bake` — 감사한 팩의 계약 확인·빌드·학습·이름 테스트·회수·리포트를 한 단위로 실행한다.
  맞는 세션 필요, **게이트 없음**, 줄 `gen`. `user`·`agent` 모두 접수·취소하며 접수하면 바로 CU가 나간다.
  - params: `{pack, model?, gpu?, resume?, session_id?}`. 기본은 `Qwen/Qwen3-8B`·`A100`이다.
    허용 모델은 `Qwen/Qwen2.5-7B-Instruct`, `Qwen/Qwen3-8B`, `Qwen/Qwen3-14B`이고 GPU는 `GET /kiln/profile`에서 고른다.
    학습 설정(`epochs, rank, alpha, lr, batch, grad_accum, max_seq`)은 선택한 모델의 프로필 값이며 접수 params로 조정하지 않는다.
    이어 학습은 모델별 `resume_epochs`(현재 4 epoch)를 `train.epochs`로 사용하고 `train`에 `resume_epochs` 키는 없다.
    4 epoch는 측정 근거 없는 시작값이지, 사람이 정한 자동 추가 회수나 성능 보장이 아니다.
  - 접수 거부(400): S5가 `확정`이 아님, 모르는 모델·GPU, 열린(`queued`·`running`) 학습이 이미 있음,
    kiln 입력 계약 오류. Colab 호출 없이 거부한다. S5는 지금 팩 버전·지금 레지스트리에서 감사 `ok`여야 한다.
    `canon.md`·`dataset/items.jsonl`·`dataset/eval.jsonl`·`dataset/scoring-groups.json`이 필수다.
    평가 체크리스트의 모든 키워드에 그룹이 있어야 하고 표현은 공백 제거 뒤에도 비어 있지 않아야 한다.
    감사는 그룹 누락을 경고로만 보지만 학습은 문항 id·키워드를 짚은 계약 오류로 거부한다.
  - `resume`은 앞 런 id다. 그 런이 마지막 런이며 지금 팩 버전·같은 모델이고 `verified: true`, `pass: false`여야 한다.
    어긋나면 400이고 Colab을 부르지 않는다. GPU는 앞 런과 달라도 된다.
  - `conditions: {pack_version, dataset_version, model, gpu, train, inputs, round, resume}`를 접수 때 고정한다.
    처음 학습은 `round: 1, resume: null`, 이어 학습은 앞 런 `round + 1`과
    `resume: {run, adapter: {sha256, bytes}}`다. 직접 접수한 이어 학습은 한 번에 한 회차이고 자동 회차 한도를 적용하지 않는다.
    `inputs`는 위 네 원본 경로의 SHA-256이다. `dataset_version`은 빌드한 `train.jsonl` 바이트의 SHA-256 앞 12자리다.
    실행 시 팩 버전·데이터셋 버전·입력 해시를 재확인하고 바뀌었으면 Colab 호출 없이 실패한다.
  - 실행 순서:
    1. 팩 저장소 잠금 안에서 빌드하여 `<팩>/dataset-build/<dataset_version>/train.jsonl`·`manifest.json`을 남긴다.
    2. 이어 학습이면 로컬 adapter.tar 크기·SHA-256을 고정 메타와 대조한다. 다르면 실행 전에 실패한다.
    3. 기록한 세션에 GPU를 학습으로 넘긴다. 코드·채점 모듈·작업 JSON·앞 어댑터(있을 때)를 사이드카로
        `/content/kiln/<작업 id>/`에 올리고 SHA-256을 대조한다. 기본 Python으로 kiln_train.py를 작업 경로 인자와 함께 실행한다.
        unsloth가 import되지 않으면 기본 Python에 설치하고 기반 모델을 받는다. 별도 환경은 없다.
        GPU 확인 → 어댑터 확인·풀기 → 설치 → 로드 → 정본 system을 준 기준선 평가 → 학습 → system 없는 어댑터 평가 → 저장 순이다.
        어댑터 tar는 adapter/ 아래 일반 파일·디렉터리만 허용하며 실패면 phase resume 오류다. 기준선은 회차마다 평가한다.
        결과 kiln_run.resume_sha256은 앞 어댑터 해시 또는 null이다. 채점은 PC의 scoring.py 한 벌을 쓴다.
    4. 사이드카가 이 작업 프로세스 종료와 이 폴더의 done·error·결과 없음을 알릴 때까지 kiln_poll(60초)마다 기다린다.
        종료와 결과 없음이면 종료 코드를 담아 실패한다. 상태를 GONE_AFTER(3)번 연속 못 읽어도 실패한다. 학습 시간 상한은 없다.
    5. 사이드카로 results.json·adapter.tar를 내려받고 크기·SHA-256을 대조한다. 업로드 본문·응답 대기와 내려받기 중에도
        작업 취소·서버 종료를 확인하고 HTTP 요청을 취소·합류해 연결과 스트림을 닫는다. 취소·종료는 회수 재시도로 바꾸지 않는다.
        내려받기 실패는 다시 시도하되
        GONE_AFTER번의 kiln_poll 안에 안 되면 실패하고 런을 등록하지 않는다. 다른 회차 결과는 읽지 않는다.
    6. 점수·헤더를 재검증해 판정·리포트·런을 등록한다. 세션은 활성으로 남고 런타임 해제·요금 0/hr 확인은 하지 않는다.
  - 성공하지 못하고 끝나면 그 작업의 학습 프로세스 종료를 요청한다. 학습의 colab CLI·별도 런타임·GPU 재시도는 없다.
     재개 collected는 세션 없이 PC 자료로 마친다. train·collect는 세션 상태·열린 종료와 무관하게 핸들러가 종료를 요청한 뒤
     다시 접수 안내로 실패한다. 원격에 닿지 않으면 로그만 남긴다.
  - 팩의 모든 쓰기는 `Packs` 잠금 안에서 한다. `<팩>/runs/<작업 id>/`에 `results.json`·`scoring-groups.json`·
    `integrity.json`·`report.md`·`adapter.tar`를 놓고 **`meta.json`을 마지막에** 게시하여 `pack` 이벤트를 보낸다.
    같은 런 id로 등록을 반복해도 항목은 하나다. 작업 outputs에는 `report.md`·`results.json`·`integrity.json`·`run.json`(팩의 meta)이 있고 매니페스트도 남는다.
    어댑터는 팩의 런 폴더에만 남으며 어댑터 다운로드·서빙 API는 없다.
  - `meta.json`: `{run, job, at, pack, pack_version, dataset_version, model, gpu, gpu_name, train, kiln_run,
    round, resumed_from, verified, pass, by_type, scoring_groups_sha256, adapter: {name, sha256, bytes},
    cu_start, cu_end, cu_used, created_by}`.
    `round`는 처음 1, 이어 학습마다 1씩 늘고 `resumed_from`은 앞 런 id(처음이면 `null`)다. 앞 런 폴더는 바꾸지 않는다.
    `gpu`는 요청 값, `gpu_name`은 실제 이름이다. `kiln_run`은 원격 실행 정보(모델·설정·손실·학습 시간·라이브러리 버전 등)다.
    `cu_used`는 계정 잔액 차이이며 겹쳐 돈 다른 런타임 사용분이 섞일 수 있고 잔액이 없으면 `null`이다.
  - 성공 결과: `{pack, run, pack_version, dataset_version, model, gpu, gpu_name, verified, pass, by_type,
    train_seconds, cu_used}`.
    유형(재현·적용·경계)마다 `{base, adapter, pass}`이며 재계산한 어댑터 v2 평균 ≥ 기준선 평균이면 통과한다.
    전 유형 통과이고 문항이 하나 이상이면 합격이다. **이름 테스트 불합격은 작업 성공**(`pass: false`)이다.
    **점수 무결성 불일치도 작업 성공**이며 런을 남기되 `verified: false`·`pass: null`로 판정 근거에서 제외한다.
    다른 데이터셋 버전의 이전 런과 어댑터 답이 전부 같으면 오염 의심 경고를 남긴다. judge 판정은 하지 않는다.
  - cu_start·cu_end는 학습 시작 전·회수 뒤 계정 잔액이며 못 읽으면 null이다. 런 메타·결과에 attempts·billing_verified·요금 확인 필드는 없다.
- `pipeline.run` — 팩의 지금 상태에서 생성·감사·학습을 차례로 접수하고 기다리는 무인 실행.
  세션 불필요, **게이트 없음**, 줄 `pipeline`. `user`·`agent` 모두 접수·취소한다. 실행 하나에 캐릭터 하나이며 실행은 한 번에 하나씩 돈다.
  - params: `{pack?, slots?, world?, through, model?, gpu?}`. `through`는 `kinds/pipeline.py`의 `STOPS = ("character", "bake")` 중 하나다.
    `pack`·`slots`·`world` 중 정확히 하나를 준다. `world`는 있는 세계 id, `pack`은 있는 팩, `slots`는 `{genre?: 문자열, world?: 문자열, lore?: 문자열}` 객체다(빈 객체 허용).
    slots·world 시작은 `WORLD_MAKER_GEN_CMD` 설정이 필요하다. 같은 팩의 열린(`queued`·`running`) 실행이 있으면 400이다.
    `model`·`gpu`는 bake에서만 받고 `profile.resolve`로 확인한다. character에 키를 주거나 모르는 정지점·모델·GPU면 400이다.
    없는 팩도 작업 접수 검증 오류(400)다.
  - 예: `POST /jobs {"kind":"pipeline.run", "params":{"slots":{"genre":"판타지","world":"항구"},"through":"bake"}}`.
    기존 팩은 `{"pack":"teto","through":"character"}`로 접수한다. 응답은 202 + queued 작업이다.
  - `conditions = {through, model, gpu, tries, bake_rounds}`. character의 model/gpu는 `null`, bake는 프로필 기본값까지 고정한다.
    `tries`는 `World.pipeline_tries`(3), `bake_rounds`는 `1 + World.bake_more`(3)다.
    “3번 시도”와 “자동으로 2번 더 학습”은 사람 결정이고, 아래의 진전·연속 실패를 세는 방식은 그 결정을 구현한 현재 규칙이다.
  - 팩 폴더 쓰기는 `Packs`가 잠금 안에서 한다. 실행은 팩 파일을 직접 읽거나 쓰지 않고 `Packs.get`과 자식 결과만 본다.
    생성·감사·학습은 기존 kind를 `World.submit(kind, params, 실행의 created_by)`으로 접수하며 판정을 복제하지 않는다.
    다음 일은 자식이 끝날 때마다 현재 팩에서 다시 고른다. 이미 있는 원본은 다시 생성하지 않고 사람이 쓰거나 고친 항목은 고치지 않는다.
  - 캐릭터 구간은 위에서부터 처음 맞는 일을 한다. 생성 자식은 모두 `mode: auto`다.

    | 현재 상태 | step과 자식 / 결과 |
    |---|---|
    | slots·world 시작으로 아직 팩이 없음 | `concept`: `factory.generate {target: "concept", mode: "auto", slots 또는 world}`; `written[0]`을 runtime.pack으로 기록 |
    | stale이 비지 않음 | `character`에서 재실행 필요 경로를 사유로 멈춤 |
    | canon.md·canon.json이 둘 다 없음 | `canon` 생성; 하나만 있으면 없는 짝 경로를 알리고 멈춤 |
    | dataset/coverage.json 없음 | `coverage` 생성 |
    | generate.empty_cells가 비지 않음 | `items` 생성 |
    | dataset/eval.jsonl·dataset/scoring-groups.json이 둘 다 없음 | `eval` 생성; 하나만 있으면 멈춤 |
    | S5가 확정 아님 | `audit`: 지금 버전을 이 실행에서 감사하지 않았으면 `factory.audit {pack}` |
    | 이 실행의 지금 버전 감사가 오류 | `repair`: `factory.generate {target: "items", mode: "auto", pack, fix: 감사 id}` 뒤 재감사 |
    | 감사 ok인데 S5가 확정 아님 | 레지스트리 변경 등의 사유로 `audit`에서 멈춤 |
    | S5가 확정 | 캐릭터 도달; through character면 성공, bake면 학습 구간으로 |

  - 횟수는 실행의 내부 runtime에 남긴다.
    concept·canon·coverage·eval은 `written`이 빈 호출을 세어 tries번이면 멈춘다.
    items도 `written`이 비면 세되 하나라도 쓰면 0으로 되돌려 연속 tries번 진전이 없을 때만 멈춘다.
    읽을 수 없는 응답도 빈 written으로 센다. repair는 접수할 때마다 세며 tries번 수정 뒤 재감사도 오류면 멈춘다.
    같은 생성 단계의 직전 자식에 rejected가 있으면 다음 접수의 `fix`로 그 작업을 준다(items가 일부 통과했어도 같다).
  - 학습 구간은 현재 팩의 `last_run`을 다음 순서로 본다.

    | 현재 상태 | 하는 일 |
    |---|---|
    | last_run 없음 또는 옛 팩 버전 | `kiln.bake {pack, model, gpu}`로 처음 학습 |
    | 지금 버전의 last_run.pass 참 | 학습 도달, 합격 런 id로 성공 |
    | 지금 버전의 last_run.verified 거짓 | `판정 없음`으로 멈춤(모델 변경보다 먼저 판단) |
    | 불합격 런의 모델이 이번과 다름 | resume 없이 처음 학습 |
    | 같은 모델·불합격, last_run.round ≥ bake_rounds | `불합격 (N회차)`로 멈춤 |
    | 같은 모델·불합격, 한도 안 | `kiln.bake {pack, model, gpu, resume: last_run.run}`로 이어 학습 |

    다른 팩을 포함해 열린 kiln.bake가 있으면 `bake-wait`에서 끝날 때까지 기다린 뒤 접수한다.
    학습 자식은 같은 세션을 이어 쓴다. 불합격은 자식 작업 성공이므로 표를 다시 보고,
    기본 한도는 처음 포함 3회차다. 자동 한도를 넘은 팩은 새 실행을 접수해도 학습하지 않고 같은 사유로 멈춘다.
    지금 버전 합격 런은 요청 모델이 달라도 목표 도달이며, 팩 버전이 바뀐 런은 판정과 무관하게 처음 학습이다.
  - 자식이 도는 동안 자식 기록이, 끝난 뒤 소비 전까지 부모 runtime.child가 세션을 묶는다.
     소비하는 같은 기록 갱신에서 자식 session_id를 부모 session_id에 남기고 다음 학습 명령에 그 세션이 활성이면 넣는다.
     이 묶임은 재시작에도 유지된다.
  - 접수 뒤 `runtime.step`·`child`를 기록하고 변경 허브 `wait`로 자식 완료를 기다린다(타이머 조회 없음).
    자식 failed/cancelled 또는 접수 오류는 그 사유로 멈추며 자동 재접수하지 않는다. 명령 실행 실패도 여기에 속한다.
    실행 취소는 열린 자식에 `World.cancel`을 요청하고 실행은 cancelled로 끝난다.
    허브가 닫히면 `서버 종료`로 failed다. 그때 자식은 취소하지 않는다. queued 자식은 재시작 뒤 독립 실행할 수 있다.
    강제 종료 뒤 running 실행이 재진입하면 기록된 child를 먼저 기다리고 소비하여 중복 접수·횟수 집계를 막는다.
    자식 접수와 기록 사이 강제 종료로 남은 자식의 회수는 제공하지 않는다.
  - 멈춤은 내부 `runtime.stop = {at: step, reason, job: 근거 작업 id 또는 null}`과 error를 남겨 failed로 끝난다.
    `GET /pipeline`의 run.stop으로 읽는다. 그때까지 저장된 원본·작업 근거는 남는다.
    같은 팩으로 새 실행을 접수하는 것이 이어 가기다. 남은 일만 하므로 학습 실패 뒤엔 생성 자식 없이 학습부터,
    완료된 불합격 런이 있고 한도 안이면 그 어댑터에서 이어 간다.
  - 성공 결과: `{pack, through, reached, steps: [{step, job, outcome}], run}`.
    `reached`는 도달한 정지점, steps는 이 실행이 소비한 성공 자식의 결과, run은 bake의 합격 런 id(character면 null)다.
- `dataset.caption` — `{dataset, model, overwrite?}`. 그림을 받는 프롬프트 모델(세션 LLM 포함)로 캡션을 쓴다.
  기본은 빈 캡션만, `overwrite: true`면 전부다. 접수 때 대상과 그때의 캡션을 고정하고, 끝나면 그 캡션이
  그대로인 항목만 바꾼다(그 사이 사람이 고친 캡션은 둔다). 지시문은 `prompts/dataset-caption.md`이고
  학습 대상(얼굴·그림체·의상)은 적지 않는다. 결과 `{dataset, changed, kept}`.
- `dataset.train` — `{dataset, steps?, download?}`, `{dataset, run, pick}` 또는 `{dataset, run, fetch, session_id}`. 그림 5장 이상·캡션이 모두 있어야 하며
  데이터셋마다 열린 학습은 하나다. 접수 때 항목·학습 설정(`visual.trainer_config`, 이름 `lora`, 샘플은 처음
  세 캡션 앞에 트리거)을 고정하고, `factory.train_identity`와 같은 원격 길(`colab/visual_train.py`)로 학습한다.
  학습 캡션은 `<trigger>, <caption>`이다. 기준 얼굴이 있으면 체크포인트마다 얼굴 유사도로 고르고
  (`visual.pick_checkpoint`), 없으면 마지막 체크포인트를 쓴다. 고른 것을 LoKr 폴더에
  `<trigger>-<id 일부>-s<step>.safetensors`로 설치하고 데이터셋 `runs`에 기록한다. 샘플 그림은 작업 결과로 남는다.
  결과는 `results.json`을 먼저 받고, 샘플·자동 선택 스텝·`download`(미리 고른 스텝 목록)의 체크포인트만 동시에
  4개씩 받는다. 나머지는 런타임에 남아 `fetch`(스텝 목록)로 학습한 세션이 살아 있는 동안만 더 받을 수 있고,
  세션이 끝나면 폐기된다. `pick`은 학습 없이 그 run의 받은 체크포인트를 설치한다(세션을 쓰지 않는다). GPU는 작풍의 `gpu`다.
- `factory.screen`, `factory.train_identity` — **(예정)**.
  원본 계약·감사·공장 UI 상세는 `spec/factory.md`.

## 게이트

- 지금 게이트가 달린 kind는 없다. `Kind.gate`, `awaiting_confirm`과 UI 확인 대기 띠는 유지한다. 확인·거절·취소는 user·agent 모두 한다.
- (세션 종료 `session.stop` 은 2026-11-10에 게이트에서 제외 — 확인 대기 중에도 CU 과금이 계속돼 게이트의 보호 목적과 정반대로 작동했기 때문.)
- 세션 시작(`session.start`)도 CU 과금을 열지만 사용자 결정으로 게이트를 두지 않는다 (에이전트가 혼자 띄운다).
  대신 열린 시작 작업은 하나이고 쓰지 않는 세션은 유휴 자동 종료로 닫힌다. 실행 시작이 확인되지 않은 스크립트만
  같은 런타임에 최대 3번 다시 보낸다. GPU 확보 실패는 설정 간격으로 한도 없이 다시 요청하지만 확보한 뒤의 실패에는
  새 런타임을 요청하지 않고, 실패 작업도 자동 재접수하지 않는다 (위 `session.start` 절).
- 학습(`kiln.bake`)도 CU를 쓰지만 사용자 결정으로 게이트가 없다. `user`·`agent` 모두 접수·취소하고,
  대신 열린 학습은 하나만 받으며 S5 감사 ok가 필요하다. `pipeline.run`도 게이트 없이 user·agent가 접수·취소한다.
- 결과 휴지통 보내기·복원·비우기는 작업 게이트 없이 `user`·`agent`가 즉시 실행한다. UI의 보내기·비우기 확인 창은 작업 게이트와 별개다.
- 그 외 비용·비가역 동작이 추가될 때마다 여기에 등재한다. 구현은 `kinds/__init__.py` 에 `gate=` 사유.

## Colab 사이드카 (런타임 쪽, 앱이 호출) **[v0.1]**

`127.0.0.1:8189`, tailnet 으로만 접근, `Authorization: Bearer <sidecar_token>`.

- `GET /status` — gpu, models(최종 파일 dest), fetching(받는 항목의 dest 또는 llm/모델 이름), fetch_errors(항목 키 → 오류), llms(Ollama 모델 이름),
  gpu_proc(현재 GPU 프로세스·넘기기 상태·오류), kiln({job_id, running, exit_code, result}), 디스크·가동 시간.
  Ollama 서버를 종료해도 설치된 LLM은 남으므로, 응답으로 확인한 llms 목록을 서버가 꺼진 동안에도 유지한다.
- `POST /models/fetch {"models": [파일 항목 또는 {"llm": "모델"}…]}` — 런타임의 받을 목록을 교체한다. 409 없음.
  있는 것은 받지 않고 진행 중인 요청 항목은 이어 받으며 목록에서 빠진 것은 멈춘다. 빈 목록은 전부 멈춘다.
  dest는 ComfyUI models/ 아래만 허용하고 경계 밖은 400이다. 전체 요청 항목의 마지막 사용 시각을 지금으로 적는다.
  URL·Drive 복사 모두 .part에 쓰고 sha256(있을 때) 대조 뒤에만 최종 이름으로 바꾼다. Drive 해시 불일치는 버리고 URL로 받는다.
  크기를 알면 공간과 비교하고 부족할 때만 런타임이 받은 요청 밖 모델 파일을 오래 안 쓴 순서로 지운다.
  요청 파일·PC LoKr·LLM·학습 자료는 지우지 않는다. 그래도 부족하면 `디스크 부족: 필요 X GB, 남은 Y GB`로 해당 항목만 실패한다.
- `POST /gpu {"for": "comfy"|"llm"|"kiln"}` — 다른 GPU 프로세스를 끝내고 종료를 확인한 뒤 서버를 띄워 응답을 확인한다.
  학습은 /kiln/start가 띄운다. GPU는 한 번에 한 프로세스만 쓰고 120초 안에 안 되면 사유로 실패한다.
  Ollama runner 같은 자식이 남을 수 있으므로 부모 서버뿐 아니라 그 프로세스 그룹의 종료까지 확인한다.
  /free 200·예약 메모리·/api/ps는 넘기기 완료의 근거가 아니다. Ollama는 넘기기로만 뜨므로 LLM 받기도 그 뒤다.
- `GET /files/sha256?root=output|input|loras|kiln&name=…` — `{sha256, bytes}` / 404.
- `PUT /files/loras/:name`, `PUT /files/kiln/:job_id/:name`, `GET /files/kiln/:job_id/:name` —
  업로드에는 `X-Sha256`·`Content-Length` 필수, 불일치면 422이고 확정 파일을 남기지 않는다. 작업별 폴더 밖은 거절한다.
- `POST /kiln/start {"job_id": "…"}` — 사이드카가 이 작업 프로세스를 띄운다. 이미 돌면 409.
- `POST /kiln/stop {"job_id": "…"}` — 해당 작업 프로세스만 종료 요청한다.
- `POST /shutdown` — 202 후 커널의 사이드카 대기가 runtime.unassign()을 호출한다.

## 미결

- simulator 모듈의 kind 설계 (terrarium 입력 계약과 함께)
- 첫 실제 실행은 착륙 뒤 사용자가 이 PC의 `world-maker serve`·실제 생성 명령·실제 Colab 계정으로 확인한다.
  파이프라인 탭에서 새 캐릭터 하나를 **학습까지** 보내 진행·판정 줄을 보고, 일부러 취소한 뒤 **이어 가기**로 앞 단계가 다시 돌지 않는지 본다.
  자동 생성만으로 감사 ok에 도달하는지, 한 호출이 주는 질문·답 수, 큰 어댑터 올리기·회수,
  실제 라이브러리의 이어 학습, 지원 모델의 A100 적재, 사이드카를 통한 학습 프로세스·전송, 한 회차의 시간·CU·어댑터 크기와 판정 개선은 아직 미확인이다.
  측정값은 적지 않는다. 자료는 작업 로그·팩 `runs/<런>/meta.json`·`report.md`·파이프라인 화면이다.
  비용이 나가므로 구현자·검토자는 실행하지 않는다. 자동 테스트는 가짜 생성 백엔드·가짜 Colab만 사용하고 실제 모델·GPU·네트워크는 쓰지 않는다.
- 영상·시뮬레이션 정지점, 여러 실행 동시 진행·실행당 여러 캐릭터·반자동 정지, 회차 안 중간 저장·이어받기,
  학습 시간 상한·접수 시 설정 조정, 항목 교체로 고칠 수 없는 감사 오류의 자동 수정, 질문·답 요청 묶음 나누기,
  레퍼런스 사본 복사의 새 자리, 강제 종료의 자식 접수·기록 틈에서 남는 자식 회수와 서버 종료 때 queued 자식 취소,
  불합격 원인 분석·런/어댑터 정리, 공장 탭의 이어 학습 버튼, 생성 명령 실행 실패 자동 재시도,
  파일 편집 API의 항목 origin 수정, judge·시뮬레이터·과거 서사/흔들리는 지점 정본 필드는 범위 밖이다.
  수동 학습 실행·수동 결과 넣기·옛 kiln 자료 판독·이관·어댑터 서빙도 제공하지 않는다.
- `session.start`: 서버가 내려가 `colab exec` 연결이 끊긴 뒤 런타임이 장시간 유지되는지 (3분 반까지만 확인).
  같은 런타임 재전달의 실제 효과는 착륙 뒤 사용자가 다음 시작들의 작업 로그에서 "다시 보냄" 줄 수와
  CLI의 `colab.log` 연결 시간을 확인한다. 다시 보낸 exec도 닿지 않으면 그 연결 기록으로 후속을 정한다. 이 실제 확인은 아직 하지 않았다.
