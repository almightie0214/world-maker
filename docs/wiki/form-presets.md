---
description: 생성 폼 프리셋 — 서버 저장소 form-presets.json과 /form-presets API(revision 409, preset 이벤트), 만들기 화면 머리 줄의 프리셋 메뉴와 그 동작(선택·저장·고치기·이름 바꾸기·되돌리기·지우기)
---

# 생성 폼 프리셋

생성 폼([[media-menu-ui]])의 모델·LoRA·설정 값을 이름 붙여 서버에 보관하고, PC와 휴대폰이 같은 목록을 쓰게 한다. 프리셋은 **워크플로마다 따로**이고 `prompt`와 그림 입력은 담지 않는다(범위 밖: 프리셋 공유·내보내기, 저장소 `presets/` 자료를 앱이 읽는 일 — 그 폴더는 앱이 읽지 않는 별개 자료다). 제어 API 표는 `spec/api.md`의 "생성 폼 프리셋" 절이 기준이다.

## 서버 (`server/world_maker/presets.py`)

- 저장소: `<데이터 디렉터리>/form-presets.json` = `{"presets": [{id, name, workflow, values, revision, updated_at, updated_by}]}`. `FormPresets`(`World.form_presets`, `server/world_maker/core.py`가 만든다)가 모든 읽기·검사·저장을 `World.admit` 안에서 하고 `atomic_write`(`server/world_maker/files.py`)로 쓴 뒤 `preset{id}` 이벤트를 낸다([[event-pipeline]]). 목록 캐시는 없다. 저장이 실패하면 이벤트를 내지 않는다.
- 경로(`server/world_maker/app.py`): `GET /form-presets`(이름순), `POST`(201, `revision` 1), `PUT /form-presets/{pid}`(`{name?, values?, base_revision}`), `DELETE …?base_revision=n`(204). `user`·`agent`만이고 `runtime`은 403이다. `PresetError(message, status)`가 상태 코드를 들고 가는 예외다.
- **낙관적 잠금**: `base_revision`이 현재 `revision`과 다르면 409이며 바꾸지 않는다. 성공한 PUT은 `revision`을 1 올린다. 같은 워크플로의 같은 이름도 409다. 다른 워크플로에서는 같은 이름이 된다.
- **검증(400)**: `name`은 앞뒤 공백을 자른 1~80자. `workflow`는 지금 템플릿(`World.templates()`)에 있어야 하고, `values`의 키는 그 템플릿 파라미터이면서 `prompt`도 `type: image`도 아니어야 한다. 값은 워크플로 생성과 같은 검사 `_coerce`(`server/world_maker/workflows.py`)를 통과하며 optional의 `null`·빈 문자열은 `null`로 저장한다. 템플릿이 나중에 바뀌어도 이미 저장된 프리셋은 목록에 남는다.
- 파일이 없으면 빈 목록이다. 읽을 수 없거나 모양이 틀린 파일은 서버 시작을 막지 않고 그 요청이 경로와 이유를 담은 503을 낸다.
- 시험: `tests/test_generate.py`의 `test_form_presets_*`(정렬·재시작, 판본·404, 이름 충돌 범위, 잘못된 요청의 비저장, 권한·이벤트, 저장 실패, 템플릿 변경, 읽을 수 없는 저장소). 이 위키를 쓰면서 실행하지 않았다.

## 폼 (`web/src/pages/media/`)

- `generate/Presets.tsx`의 `useFormPresets()`가 `GET /form-presets`를 `useResource('generate:form-presets', …, ['preset'], events)`로 읽는다([[web-core-runtime]]). 이벤트 목록이 `preset`이므로 `hello`·`resync`에서도 다시 읽는다. 지금 워크플로의 것만 `list`로 거르고, 고른 프리셋(`genForm`의 `presetId`)과 지금 값이 다른 키(`changed`)를 `castValue` 양쪽 적용으로 계산한다. `prompt`·이미지 키는 비교하지 않는다.
- `PresetControls`는 머리 줄(워크플로·세션 선택 옆)에 있고 `key={form.workflow}`로 워크플로가 바뀌면 새로 시작한다. 하나의 `DropdownMenu`(버튼 글자 `프리셋: <이름> · N곳 바뀜`, 없으면 `없음`)에 라디오 목록('(없음)' 포함), **지금 값을 프리셋으로 저장**, 고른 것이 있으면 **프리셋 고치기**(PUT `values`), **이름 바꾸기**(PUT `name`), **되돌리기**(저장된 값을 다시 적용), **지우기**(`DangerConfirm`, [[danger-actions-ui]])가 들어 있다. 이름 입력은 `Dialog`(`PresetName`)이고 Enter는 프리셋만 저장하며 생성 작업을 접수하지 않는다. 저장 값은 `presetValues`가 만든다(`prompt`·그림을 빼고 `castValue`로 형 변환, 잘못된 값은 키 이름과 함께 오류).
- **고르기**(`genForm.ts`의 `applyPreset(id, source)`): 아는 키만 현재 작성값에 합치고 `stepsTouched`를 참으로 한다. 템플릿에 없는 키·`prompt`·이미지 키·선택지 목록에 없는 값은 건너뛰고 조건 복제와 같은 문구("조건을 채웠습니다 — 여기 없는 값: …")로 알린다. optional 파라미터의 `null`·빈 문자열은 선택지 검증 전에 "안 씀"(빈 문자열)으로 적용한다 — 이를 선택지 목록에서 찾던 초기 구현이 리뷰에서 깨졌다([[web-ui-review-lessons]]).
- **409**: `failure()`가 409이면 목록을 다시 읽고 "다른 곳에서 바뀌었습니다 — 목록을 다시 읽었습니다"를 담은 `Error`를 돌려준다. 폼의 수정·이름 바꾸기·지우기 모두 자기 오류 영역(폼 줄, 열린 `Dialog`, 삭제 확인)에 이 문구가 보이고 작성값은 유지된다. 처음에는 바깥 안내에만 보여 모달 안 실패가 재조회 사실을 모르는 문제가 있었다.
- 저장 응답은 목록과 고른 프리셋만 갱신한다. 그 사이 사용자가 고친 작성값을 서버 값으로 다시 덮지 않는다(워크플로가 바뀌지 않았을 때만 `presetId` 설정).
- 시험: `web/src/pages/media/generate/presets.test.tsx`(선택·저장·고치기·지우기·이름 오류·조회 실패·optional choice 표). 이 위키를 쓰면서 실행하지 않았다.

## 고급 접기와 붙는 제출 줄

프리셋에 담기는 모델·LoRA·설정 값 가운데 자주 바꾸는 것(LoRA 슬롯, `width`·`height`·`steps`·`seed`)은 한 줄 격자에, 나머지는 처음 닫힌 **고급** 접기에 있다. 접힌 동안은 내용을 그리지 않지만 작성값은 `genForm`이 갖고 있어 유지된다. 예전 접기 제목에 프리셋과 바뀐 키를 적던 `advancedTitle`은 없다 — 그 정보는 프리셋 메뉴 버튼의 `N곳 바뀜`이 맡는다. 제출 줄은 작성 칸 아래에 붙고(휴대폰에서는 아래 탭 위) 배치 규칙은 [[media-menu-ui]]에 있다.

실제 브라우저에서 PC에서 저장한 프리셋이 휴대폰에 나타나는지는 확인하지 못했다(착륙 뒤 사람 확인).
