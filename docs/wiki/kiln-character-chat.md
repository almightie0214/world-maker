---
description: 학습 런 결과(어댑터·GGUF·Modelfile) 받기와 캐릭터 대화 테스트 — 서버 쪽 Ollama에 GGUF를 올리고 /api/chat으로 답을 받는 경로
---
# 학습 결과 받기와 캐릭터 대화 테스트

## 받기
- 학습 런 표의 검증된(`verified`) 런마다 **어댑터 받기**(`GET /packs/{pack}/runs/{run}/adapter`)와, 내보낸 양자화마다
  **GGUF 받기**·**Modelfile 받기**(`GET …/exports/{name}`)가 있다.
- API가 `Authorization` 헤더를 요구하므로 `<a href>`로 직접 걸 수 없다. `download.ts`의 `downloadFile`이 크로미움에서는
  `showSaveFilePicker`로 저장 위치를 먼저 고르고 응답 본문을 흘려 써서 수 GB GGUF도 메모리에 다 올리지 않는다. 그 밖의 브라우저는 Blob으로 받는다.
- GGUF는 `model-<quant>.gguf` 이름으로 저장한다. Modelfile의 `FROM ./model-<quant>.gguf`와 같아야 `ollama create -f Modelfile.<quant>`가 바로 된다.

## 대화 테스트
- 백엔드: `server/world_maker/kiln/chat.py`. 학습 GPU(Colab)를 쓰지 않고 **서버가 닿는 Ollama**를 쓴다
  (`WORLD_MAKER_OLLAMA_URL`, 기본 `http://127.0.0.1:11434`). GGUF가 이미 서버 디스크에 있으므로 수 GB를 다시 옮기지 않는다.
  작업 큐를 거치지 않는 동기 요청이다.
- `GET /character-chat`: Ollama 버전을 물어 `{url, ok, version | error}`를 준다.
- `POST /packs/{pack}/runs/{run}/chat` `{quant, messages[{role: user|assistant, content}], system?, temperature?}`:
  1. 입력 검사(최대 60개, 각 8000자, 마지막은 user). 그 양자화를 내보내지 않았으면 409.
  2. 모델 이름 `wm-<pack>-<run>-<quant>`(소문자·`._-`)가 `/api/tags`에 없으면 `HEAD /api/blobs/sha256:<export 메타의 gguf_sha256>` →
     없을 때 GGUF를 1 MiB 조각으로 `POST` → `/api/create`(`files`, Modelfile과 같은 `chat_template`·정지 토큰).
  3. `/api/chat`(stream 없음)으로 답을 받고 `<think>` 블록을 뺀다. 응답 `created`는 이번에 등록했는지.
  - Ollama 연결·응답 실패는 502로 돌려준다. muse·runtime 토큰은 쓸 수 없다(POST).
- 화면: `CharacterChat.tsx`. 대화 기록은 화면에만 있고 서버에 남지 않는다. 실패하면 마지막 질문을 대화에서 빼고 입력칸으로 돌려준다.
  런·양자화를 바꾸면 대화를 새로 시작한다.
