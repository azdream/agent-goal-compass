# 판정 모델 고르기

| `judge` | 동작 |
|---|---|
| `auto` (기본) | 키가 있으면 Jev, 없으면 Claude |
| `jev` | 항상 Jev. 키가 없으면 비활성 |
| `claude` | 키가 있어도 Claude |

Claude 판정의 기본 모델은 `haiku`다. **사용자가 요청할 때만** 바꾸고, 바꾼 값과 이전 값을 알린다.

```
estc.py config set claude_model sonnet --global   # 모든 프로젝트
estc.py config set claude_model opus              # 이 프로젝트만
estc.py config set judge claude --global          # 키가 있어도 Claude로 판정
estc.py config reset claude_model --global
```

- 모델은 `haiku`, `sonnet`, `opus` 같은 별칭이나 `claude-haiku-5-5` 같은 전체 ID를 쓴다. 이름이 틀리면 첫 판정에서 비활성으로 드러난다.
- 우선순위: 환경변수(`COMPASS_JUDGE`, `COMPASS_CLAUDE_MODEL`) > 프로젝트 설정 > 공용 설정(`~/.config/compass/config.json`) > 기본값.
- 키가 있는데 Jev가 실패하면 Claude로 바꿔 판정하지 않고 비활성으로 알린다.
- Claude 판정은 `claude` 명령을 도구, 훅, 사용자 설정 없이 한 번 부른다. 사용자의 Claude 사용량을 쓴다.
- 점수가 없다. 판정 줄에 `방향 · 부합도` 대신 `판정 Claude <모델>`이 나오고, 임계값과 `label suggest`는 적용되지 않는다.

## 비교 결과

같은 한국어 요청 27건을 두 번씩 판정했다(정답이 있는 것은 23건, 목표 하나, 직접 만든 표본).

| | Jev | Claude Haiku 5.5 |
|---|---|---|
| 정답, 작업 맥락 있음 | 22/23 | 20/23, 22/23 |
| 정답, 작업 맥락 없음 | 18/23 | 20/23, 20/23 |
| 걸러야 할 요청을 거름 | 11/11 | 네 번 모두 11/11 |
| 다시 돌렸을 때 판정이 바뀜 (맥락 있음) | 0/27 | 3/27 |
| 한 번 걸리는 시간 | 약 0.3초 | 중앙값 6초 |

Haiku는 한 번에 약 3,700토큰을 썼다. 더 높은 모델의 정확도는 측정하지 않았다.
