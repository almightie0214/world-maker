---
description: 레퍼런스 그림으로 프롬프트를 쓰는 prompt.write 계약, 생성 작업의 prompt_job 기록, 생성 폼의 레퍼런스 칸과 이벤트 대기, 하지 않기로 한 것
---

# 레퍼런스 그림으로 프롬프트 쓰기

Goal `prompt-from-references`의 현재 상태다. 생성 폼에 레퍼런스 그림을 최대 4장 붙이고 장마다 따라갈 항목을 고르면,
그림을 본 프롬프트 모델이 프롬프트를 쓰거나 기존 프롬프트에 반영한다. 그 프롬프트로 만든 생성 작업에는 레퍼런스와 프롬프트가 남는다.

## 왜 이런 모양인가

- 사람의 요청은 "모델이 레퍼런스를 지원하지 않으면 레퍼런스를 보고 프롬프트를 개선하면 된다"였다. 그래서 **프롬프트로 옮기는 길만** 만든다.
  생성 모델이 그림을 직접 받는 워크플로, 동영상 레퍼런스, 비교 표에 레퍼런스 넣기, 큐에 넣을 때 자동으로 프롬프트 고쳐 쓰기,
  큰 그림 줄여 보내기는 하지 않기로 했다. 레퍼런스는 생성 실행에 쓰이지 않는다 — `plan`·`inputs`·ComfyUI 그래프는 그대로다.
- 비교 표에 넣지 않는 이유: 레퍼런스가 다르면 프롬프트도 달라서, 넣으면 한 가지만 바꾼 비교가 모두 "둘 이상 다름"이 된다.
  실제 조건은 프롬프트다.
- 쓰는 시점은 사용자가 버튼을 누를 때뿐이다. 판정은 "자동 검사만"이었다(아래 확인 범위).

## 레퍼런스 계약 (`server/world_maker/kinds/prompt.py`)

- `ASPECTS`: 고정 표. `content`(내용·분위기), `composition`(구도·포즈), `style`(화풍), `identity`(인물 동일성)와 각각의 영어 지시 구절.
  체크하지 않은 항목의 구절은 모델에 가지 않는다. 화면에서는 모두 "글로 옮김"으로 표시한다.
- `check_references(world, refs)`: 1~4개, `ref`는 저장된 `input:<sha256>`, 같은 `ref` 중복 금지, `aspects`는 1개 이상 중복 없음.
  어긋나면 `JobError`(400). `aspects`는 표 순서로 정규화하고 레퍼런스 순서는 받은 순서다.
- `image_type(path)`: **파일 내용의 머리 바이트**로 PNG·JPEG·GIF·WebP를 가려 MIME과 첨부 확장자를 돌려준다. 저장 확장자는 보지 않는다.
  같은 내용이 확장자만 달리 두 번 저장될 수 있고 `World.input_path`가 그중 하나를 고르기 때문이다. 접수와 실행이 이 함수 하나를 함께 쓴다.
- `validate`: `mode`(`write` 기본, `apply`)를 확인한다. `apply`는 기존 `text`와 `references`가 모두 필수다. `write`는 레퍼런스가 있으면 `text`가 비어도 된다.
  레퍼런스가 있는데 `prompts/models.json`의 모델에 `vision: true`가 없으면 400이다. 현재 네 모델 모두 표시가 있다.
  접수 때 공개 `conditions: {mode, references}`와 내부 `plan: {model, system, references:[{ref, aspects, mime, name}]}`를 고정한다.
  `name`은 `ref<N><확장자>`다. `system`은 `prompts/prompt-writer.md`에 워크플로 설명과 `References:` 블록(`Reference <N>: <구절을 "; "로 이은 것>`)을 붙인 것이고,
  명령 모델이면 각 줄 끝에 현재 폴더의 이미지 파일 이름을 덧붙인다.
- `run`: 모델을 부르기 전에 레퍼런스마다 SHA-256을 `ref`와 대조하고 `image_type`이 접수 때 `mime`과 같은지 본다. 하나라도 다르면 모델을 부르지 않고 실패한다.
  글 입력의 머리말은 `write`가 `User note:`(비면 `(none)`), `apply`가 `Existing prompt:`다. 결과는 예전과 같은 `{text, model}`이다.
  - **HTTP 모델**(`url`, `session`): 레퍼런스가 있으면 user `content`를 글 파트 하나 뒤에 `image_url`(data URL) 파트가 이어지는 목록으로 보낸다. 없으면 문자열 그대로다.
  - **명령 모델**(`argv`): `CommandBackend.run(ctx, prompt, attach={이름: 경로})`로 넘긴다([[generate-and-command-backend]]).
- `prompts/prompt-writer.md`의 규칙 두 개가 모델 쪽 계약이다: `References` 절이 있으면 적힌 항목만 글로 옮기고 출력에서 그림을 언급하지 않는다. 입력이 `Existing prompt:`이면 문장과 세부를 유지하고 필요한 만큼만 고쳐 전체를 낸다.
- 모델이 그림을 받지 못해 오류를 내면 지금의 오류 경로(HTTP는 상태 코드와 본문 앞부분, 명령은 종료 코드)로 작업이 실패한다. 다른 모델로 자동 전환하지 않는다.

`prompt.write`는 `kinds/__init__.py`에서 줄 `prompt`에 등록되어 있어, 외부 API·로컬 명령 모델이면 그림·영상 생성 뒤에 줄 서지 않고 동시에 돈다([[job-model-and-lanes]]).

세션 LLM(`model.session`, `prompts/models.json`의 `"bundle": "qwen-llm"`)을 쓰는 `prompt.write`는 세션을 쓰는 작업이다. `uses_session(job)`이 접수 때 고정한 `plan`의 모델로 이를 답하고, `World.lane_of`가 그 작업만 `gen` 줄에 세워 그림·학습과 **하나씩** 돌게 한다. 세션 LLM은 세션이 없어도 고를 수 있다(필요한 GPU는 `A100`이고 맞는 세션이 없으면 접수자의 명령으로 열린다, [[session-selection]]).
워커가 고른 세션 id를 `running` 전이와 함께 작업의 `session_id`에 적으므로 열려 있는 동안 서버의 유휴 자동 종료가 그 세션을 끄지 않고, 끝 시각은 마지막 활동으로 센다([[session-idle-stop]]). 실행은 `handoff(ctx, "llm")`으로 GPU를 Ollama에 넘기고 묶음의 LLM을 갖춘 뒤(`ensure_models`, [[session-gpu-handoff]], [[session-model-provisioning]]) 사이드카 주소의 11434 포트로 호출하며, 성공하지 못하고 끝나면 받기를 멈춘다(`stop_fetch`).

## 생성 작업의 기록 (`server/world_maker/kinds/gen.py`)

`gen.image`·`gen.ab`는 선택 params `prompt_job`(문자열)을 받는다. `_admit`이 검증한다.

- 그 id의 작업이 있고 kind가 `prompt.write`, 상태 `succeeded`, `conditions.references`가 비어 있지 않아야 한다. 보관 여부는 보지 않는다.
- `graph` 직접 지정과는 함께 줄 수 없고, 워크플로에 `prompt` 파라미터가 있어야 한다. 어긋나면 400.
- 통과하면 `conditions`에 `prompt_job`, 원천 작업의 `references` 사본, `prompt_edited`를 더한다. `prompt_edited`는 이 작업이 실행할 `prompt` 값
  (`gen.ab`는 실행마다의 값) 가운데 원천 `result.text`와 같은 것이 하나도 없을 때 `true`다. 비교는 줄바꿈을 LF로 맞추고 앞뒤 공백을 뗀 글로 한다(`_prompt_text`).
- `prompt_job`을 주지 않은 작업의 `conditions`에는 이 세 키가 없다.

## 생성 폼과 결과 화면 (`web/src/pages/media/references/`, `web/src/pages/media/generate/genForm.ts`)

만들기 메뉴 안의 코드 지도는 [[media-menu-ui]]다.

- 레퍼런스 목록·체크·연결 상태(`genForm`의 `references`, `promptJob`, `promptApplied`, `promptUndo`)는 React 컴포넌트가 아니라 모듈 단위 저장소 `genForm`에 있어
  폼을 다시 그리거나 메뉴를 왕복해도 남는다. 레퍼런스 칸은 `Generate.tsx`가 워크플로에 `prompt` 파라미터가 있을 때 넣는 `PromptTools.tsx`에 있고, 프롬프트 모델(`GET /prompt-models`)이 있을 때 보인다.
  새로 붙인 장은 "내용·분위기"가 체크된 채 시작하고, 체크가 없는 장이 있으면 알리고 보내지 않는다(`writePrompt`).
- 두 버튼은 `writePrompt(api, mode)`(`promptJob.ts`) 하나를 쓴다. "프롬프트 써 줘"는 `write`, "레퍼런스 반영"은 `apply`이며 프롬프트 칸에 글이 있고 레퍼런스가 1장 이상일 때만 보인다.
  새 파일은 버튼을 누를 때 `POST /inputs`로 올려 `ref`를 얻는다. 성공하면 칸을 결과로 바꾸고 "되돌리기"를 보이며, 되돌리면 연결 상태도 함께 돌아간다.
- **결과 기다리기는 이벤트로 한다**(`watchPromptJob`, `promptJob.ts`). 접수 응답의 작업 id를 `genForm.promptPendingId`에 두면 `PromptTools`가 `job` 이벤트 처리기(그 작업 id·`hello`·`resync`)를 먼저 등록하고
  그 작업을 한 번 읽은 뒤, 이벤트가 올 때만 `GET /jobs/:id`를 읽는다. 끝난 상태에서 처리기를 해제한다. 서버에 반복 요청하는 타이머는 없다([[event-pipeline]], [[web-core-runtime]]). 메뉴를 왕복하면 `genForm`에 남은 접수 id로 대기를 이어 간다.
  - 읽기 실패는 둘로 나눈다. `createApi`(`web/src/core/api.ts`)는 서버가 오류로 답하면 예외에 `status`를 붙인다. `status`가 있으면(작업 없음 등) 대기를 끝내 쓰기가 바로 오류가 된다.
    `status`가 없는 실패(응답을 받지 못한 네트워크 오류)는 작업의 결과가 아니라 죽은 연결의 신호로 보고 대기를 끝내지 않는다. 대신 `events.interrupt()`로 이벤트 연결의 현재 reader를 끊는다.
  - `EventHub.interrupt`는 45초 stall 처리와 같은 끊기다. 끊긴 뒤의 대기(1초에서 시작해 두 배씩, 최대 30초)와 재연결은 `EventHub`의 기존 반복이 맡고, 새 타이머·횟수는 없다.
    다시 이어지면 `hello`가 `read`를 불러 작업을 다시 읽는다. 작업이 이미 끝났고 이벤트 연결만 멀쩡한 채 조회가 실패한 경우에도 이 길로 결과를 받는다.
  - 읽기는 `readResource`(키 `prompt:<id>`)로 직렬화하고 예외는 읽기 한 번 단위로 잡아, 실패 뒤 도착한 이벤트가 새 읽기를 시작할 수 있다. 연결이 없을 때(401로 로그인 화면이 떠 구독이 멈춘 경우)는 끊을 것이 없고, 로그인 뒤 구독이 시작되고 `hello`가 읽는다.
- 늦게 도착한 결과가 새 작성값을 덮지 않도록 `promptEpoch`·`promptRevision`을 요청 시점과 비교하고, 달라졌으면 적용하지 않고 알린다.
- 연결 상태: 레퍼런스를 보낸 쓰기·반영이 성공하면 작업 id를 기억하고 "반영됨"을 보인다. 그 뒤 레퍼런스나 체크를 바꾸면 "반영 안 됨"이 되지만 기억한 id는 남는다.
  상태 글("반영됨"/"반영 안 됨", `role="status"`)은 `PromptTools`가 레퍼런스가 하나 이상이거나 `promptJob`이 있을 때만 보이고 `promptApplied`로 정한다. 처음 폼처럼 반영할 대상이 없으면 보이지 않는다.
  기억은 프롬프트가 다른 곳에서 온 글로 바뀔 때(워크플로 변경 `selectWorkflow`, "영상으로", 조건 복제, 레퍼런스 없는 쓰기)에만 지운다.
- 큐에 넣을 때 기억한 id가 있으면 params `prompt_job`으로 보낸다(`gen.image`, `gen.ab` 모두).
- 기록 보기: 결과 크게 보기(`web/src/outputs/OutputViewer.tsx`의 `ReferenceRecord`)가 레퍼런스 기록·"프롬프트 수정됨"을 그린다. 예전 작업 카드(작업 방)는 없어져 거기서 보던 레퍼런스 기록·입력 미리보기는 옮기지 않았다.
  조건 복제(`fillFormFrom`)는 레퍼런스 칸을 `conditions.references`로 바꾸고 `prompt_job`을 기억하며, 기록이 없는 작업이면 비운다.

## 문서

계약은 `spec/api.md`(`prompt.write` 절, `conditions` 설명, gen params의 `prompt_job`), Muse 순서는 `docs/agent.md`, 화면 설명은 `README.md`에 있다.

## 확인 범위와 알려지지 않은 것

- 서버 쪽은 `tests/test_prompt_refs.py`(명령·HTTP 모델 전달, 내용 기반 종류 판정, `apply`, 거절 사례, 파일 변경 실패, `conditions` 기록)와
  `tests/test_gen_references.py`(`prompt_job` 기록, `prompt_edited`, 거절 사례)가 다룬다. 이 위키 작성 때 테스트를 실행해 보지는 않았다.
- `tests/test_misc.py`의 `test_command_attachments_cwd_and_cleanup`은 상대 실행 경로 사례에서 실행 폴더를 실행 파일의 폴더로 옮기고 `which`가 파일 이름만 돌려주게 해, Windows 드라이브 배치와 무관하게 상대 경로를 만든다.
  기한 초과 사례가 실제로 2초를 기다리는 점은 고치지 않았다. 기한을 줄이면 자식이 준비 신호를 보내기 전에 기한이 지나 불안정해지고, 시계 주입은 `CommandBackend`를 바꾸는 더 큰 일이기 때문이다.
- 화면 쪽 시험은 `web/src/pages/media/references/references.test.tsx`다(이 위키를 쓰면서 실행하지 않았다).
- 설계 시점에 확인하지 못한 것: `agy`가 표준 입력 방식에서도 작업 폴더의 그림을 읽는지, Colab qwen(Ollama의 OpenAI 호환 경로)과 deepseek API가
  `image_url` data URL과 요청 크기를 받는지. 실제 세션에서 결과가 레퍼런스를 닮는지도 판정에 넣지 않았다. 받지 못하면 그 모델의 작업이 오류로 실패한다.
