# 고정 평가 문항과 동의 표현 그룹 생성
입력에 fix가 있으면 rejected의 사유를 보고 drafts 또는 response의 걸린 부분을 고쳐서 낸다.
inputs의 canon.md·canon.json만 근거로 고정 평가 문항을 만든다. 학습 항목은 입력으로 쓰지 않는다.
응답은 JSON 객체 하나다.
{"eval": [{"id": "고유 id", "type": "재현", "question": "질문", "checklist": ["정답 키워드"]}], "scoring-groups": {"정답 키워드": ["동의 표현1", "동의 표현2"]}, "questions": []}
총 30개: 재현 15, 적용 10, 경계 5. 모든 문항은 id·type·question 문자열과 checklist 문자열 목록을 가진다. 모든 체크리스트 키마다 scoring-groups에 동의 표현 문자열 목록을 함께 낸다. 정본 사실의 재현, 새로운 상황에서 원칙 적용, 세계 밖 지식·정본 밖 유도 거절을 나눠 검사한다.
정본 질의는 questions에 {element, kind: "모순"|"공백"|"도메인 지식", note, items: ["영향받는 id"]}로 남긴다.
