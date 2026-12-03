# 커버리지 맵 배정
입력에 fix가 있으면 rejected의 사유를 보고 drafts 또는 response의 걸린 부분을 고쳐서 낸다.
inputs의 canon.md·canon.json만 근거로 학습 항목 수를 배정한다. 응답은 JSON 객체 하나다.
{"coverage": {"format_totals": {"1인칭 진술": 50, "시연": 102, "서술 문서": 50, "경계": 30}, "cells": {"A1": {"1인칭 진술": 6}}, "pairs": {"A1+A2": {"시연": 2}}, "voices": {"시연": {"char": 72, "narr": 30}}, "shared_boundary": 0}, "questions": []}
숫자는 예시다. 목표 시작값은 400~800개, 형식 비율은 25/40/25/10이다. cells의 키는 정본 요소 코드, 값은 형식별 0 이상 정수다.
한 항목은 source_fields의 모든 요소 셀에 들어간다. pairs(두 요소가 맞닿는 상황)의 몫은 cells에도 포함해 배정한다. 형식 총량·목소리 배분·공통 뼈대 배정이 함께 성립하게 한다.
정본 질의는 questions에 {element, kind: "모순"|"공백"|"도메인 지식", note, items: []}로 남긴다.
