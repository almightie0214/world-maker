# 예제 프리셋

산과 호수, 도서관을 그리는 SFW 예제입니다. 모델 가중치나 생성 결과는 포함하지 않습니다.

- `scenes.json`: 장면 ID, 한국어 이름, 프롬프트, 예제 상태.
- `stack.json`: `smoke-txt2img` 워크플로와 공통 생성 설정.
- `jobs/<scene-id>.json`: `gen.image`의 `values`로 전달할 완성된 설정.

인증된 API에 다음 형태로 제출합니다. `values`에는 해당 job JSON의 내용을 넣습니다.

```json
{
  "kind": "gen.image",
  "params": {
    "workflow": "smoke-txt2img",
    "values": {
      "prompt": "A peaceful mountain lake at sunrise, watercolor illustration",
      "width": 512,
      "height": 512,
      "steps": 20,
      "cfg": 7.0,
      "seed": 0
    }
  }
}
```

엔드포인트는 `POST /jobs`입니다. 세션에 `smoke` 모델 번들을 준비해야 하며,
실제 이미지 생성에는 GPU 런타임이 필요합니다. 같은 seed는 재현용이며, 변형을 원하면 값을 바꿉니다.
이 폴더는 API 제출 예제이고 UI의 저장 프리셋 목록에 자동으로 등록되지는 않습니다.
