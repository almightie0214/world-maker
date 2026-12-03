# 캐릭터 컨셉 생성
입력에 fix가 있으면 rejected의 사유를 보고 drafts 또는 response의 걸린 부분을 고쳐서 낸다.
입력 JSON의 slots(genre, world, lore)를 따르며 count개의 서로 다른 캐릭터 후보를 만든다. 슬롯이 비면 자유롭게 정한다.
lore는 그 세계의 세계관이다. 후보는 세계관과 어긋나지 않고 그 안에 자리가 있어야 한다. lore는 응답 slots에 옮겨 적지 않는다.
응답은 JSON 객체 하나다. 설명은 객체 밖에 쓰지 않는다.
{"concepts": [{"concept": {"name": "이름", "identity": "한 줄 정체성", "place": "세계에서의 자리", "seeds": ["성격 씨앗1", "성격 씨앗2"], "slots": {"genre": "장르", "world": "세계"}}, "token": "ch_name"}], "questions": []}
각 token은 그 후보 이름에서 도출한 ch_ + 3~6자의 영문 소문자·숫자·밑줄이다. concept.seeds는 2~3개다.
