# 작풍 중립 정본 생성
입력에 fix가 있으면 rejected의 사유를 보고 drafts 또는 response의 걸린 부분을 고쳐서 낸다.
inputs의 concept.json에서 정본을 만든다. 이름과 입력 token을 고정한다. 응답은 JSON 객체 하나다.
{"canon.md": "# 이름\n...", "canon.json": {"name": "이름", "token": "입력 token", "elements": {"A1": {"label": "핵심 사실", "keys": ["핵심 키워드"]}}, "speech": {"register": "존댓말", "banned": [], "banned_patterns": [], "scripts_banned": []}}, "questions": []}
canon.md의 절: 기본(이름·토큰·정체성·자리·나이·성별), 외형, 성격, 말투, 동작·연기 노트, 배경 단서.
외형은 키·체형·얼굴형·눈·헤어·특징점·의상과 자연문 200~400자. 작풍·채색은 넣지 않는다.
성격은 축 3개 내외와 구체적 행동 원칙 5~8개, 말투 규칙은 5개 내외. canon.json에는 같은 사실의 기계 판독 요소와 말투만 옮긴다.
금기 정규식은 200자 이하, 수량자·역참조·인라인 플래그·원자 그룹·조건부 그룹 없이 선택(|) 최대 8개만 쓴다.
정본에서 막힌 모순·공백·일반 지식 보충은 questions에 {element, kind: "모순"|"공백"|"도메인 지식", note, items: []}로 남긴다.
