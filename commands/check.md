---
description: "Check a task against your goal · 요청이 목표에 맞는지 검증 · 目標に合うか確認"
argument-hint: "<task · 작업 · 作業>"
---

다음 작업이 True North에 맞는지 검증한다. `compass` 스킬의 규칙을 따른다.

작업: $ARGUMENTS

출력은 목표를 쓴 언어로 나온다. 아래 줄 이름은 영어면 `Card:`, `Fix:`, `Cause:`, `Context:`, `Model warning:`, 일본어면 `カード:`, `補足:`, `原因:`, `文脈:`, `モデル警告:`이다. 대화는 사용자가 쓰는 언어로 한다.

1. 작업 내용을 작은따옴표 here-doc으로 넘겨 `python3 -I "${CLAUDE_PLUGIN_ROOT}/skills/compass/scripts/estc.py" gate --prompt - --image` 를 실행한다.
2. 대화 안에 그리는 도구가 있으면 스킬의 "카드" 규칙대로 출력의 `카드:` 파일을 띄우고, 카드에 있는 내용은 글자로 반복하지 않는다. `모델 경고:` 줄은 글자로 보여 준다.
3. 도구가 없거나 띄우지 못하면 출력의 첫 줄(🧭 Compass …)과 `보완:`, `원인:`, `맥락:`, `모델 경고:` 줄을 고쳐 쓰지 않고 보여 준다.
4. PASS면 이어서 진행한다. CLARIFY와 DRIFT는 멈추고 묻는다. 다만 `보완:`이 "방향은 맞고 표현만 모호합니다"(영어 "The direction is right; only the wording is unclear", 일본어 "方向は合っていて、表現だけがあいまいです")이고 대화에서 대상과 동작이 분명하면 이해한 내용을 한 줄로 밝히고 진행한다. UNVERIFIED는 조용히 통과시키지 않는다.
