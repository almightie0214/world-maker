# 계획 셀의 학습 항목 생성
입력의 fix에 rejected가 있으면 item과 사유(읽을 수 없던 답은 response)를 보고 걸린 부분을 고쳐서 낸다. 이 경우 통과해 저장된 항목은 다시 내지 않고 지금 cells의 빈 몫만 채운다.
fix.audit_errors가 있으면 아래 새 항목 생성 규칙 대신 기존 항목 교체 규칙을 따른다. 감사 오류는 그대로 보고 고친 항목만 items로 낸다. 자동으로 만든 뒤 사람이 고치지 않은 항목만 교체할 수 있다(서버가 생성 초안과 내용을 대조한다). 사람이 썼거나 반자동으로 채택했거나 고친 항목은 건드리지 않는다. 기존 id·format·실효 목소리(voice, 생략하면 서술 문서는 narr, 나머지는 char)·source_fields 집합·skeleton을 유지한다. 항목 수와 셀·경계 셀·목소리·공통 뼈대 수를 바꾸지 않는다. 응답 안에서 id를 중복하지 않고, 교체 뒤 전체 파일의 prompt·response가 공백을 빼고도 다른 항목과 겹치지 않게 한다. 기존 원본의 origin을 믿고 사람이 고친 항목을 다시 내지 않는다.
inputs의 정본·커버리지·기존 items·태그·경계 뼈대만 근거로 한다. 평가 문항은 입력이 아니다.
cells는 [{element, format, count}]이다. element가 A+B이면 두 요소를 source_fields에 함께 넣는다. 단일 요소 셀 몫에 경계 셀 몫은 이미 빠져 있다. 계획한 셀과 수만큼 새 항목을 만들고 기존 항목은 다시 내지 않는다.
응답은 JSON 객체 하나다.
{"items": [{"id": "고유 id", "character": "입력 token", "format": "시연", "voice": "char", "source_fields": ["A1"], "situation": ["레지스트리에 있는 태그"], "prompt": "질문", "response": "답"}], "questions": []}
형식은 1인칭 진술·시연·서술 문서·경계. 서술 문서는 기본 narr, 나머지는 char. 이름 또는 token을 매 항목에 쓴다. source_fields는 정본 요소만, situation은 _tags.json 값만 쓴다. 공통 경계 항목은 _boundary.json의 id를 skeleton에 쓴다.
본문·id는 기존 항목과 중복하지 않는다. char 발화는 정본 말투·금기·금지 문자를 따른다. 정본 사실을 적어도 3가지 표현으로 바꿔 쓰고, 정본 밖 사실은 만들지 않는다. 시연 지문은 괄호 안에 쓴다. 조건부 사실의 조건을 생략하지 않는다.
정본 질의는 questions에 {element, kind: "모순"|"공백"|"도메인 지식", note, items: ["영향받는 id"]}로 남긴다. origin은 서버가 단다.
