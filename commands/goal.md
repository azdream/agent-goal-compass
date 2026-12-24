---
description: "Set your goal (True North) · 목표 등록 · 目標を登録"
argument-hint: "<goal · 목표 · 目標>"
---

사용자가 입력한 목표를 세션의 True North로 등록한다. `compass` 스킬의 규칙을 따른다.

목표: $ARGUMENTS

출력은 목표를 쓴 언어로 나온다. 대화는 사용자가 쓰는 언어로 한다.

1. 목표가 비어 있으면 한 문장으로 묻는다. 있으면 사용자 표현 그대로 넘기고 고쳐 쓰지 않는다.
2. `python3 -I "${CLAUDE_PLUGIN_ROOT}/skills/compass/scripts/estc.py" intent "<목표>" --image` 를 실행한다. 목표의 따옴표, `$`, 백틱은 셸이 해석하지 않게 이스케이프한다.
3. 출력된 나침반 배너를 그대로 보여 주고, 스킬의 "카드" 규칙대로 카드를 보여 준다. 대화 안에 그리는 도구가 있을 때만 출력의 `카드:` 파일을 연다.
4. Compass 비활성 경고가 나오면 원인을 보여 준다. Jev 키가 필요하면 각자 https://console.typesafe.ai/keys 에서 발급받아 직접 등록하도록 안내한다. 키를 채팅에 붙여넣게 하지 않는다.
