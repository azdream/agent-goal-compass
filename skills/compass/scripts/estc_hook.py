#!/usr/bin/env python3
"""Compass UserPromptSubmit 훅: 목표 제안과 자동 방향 검증.

- True North 미설정: 세션당 1회, 목표 문장을 제안해 확인받은 뒤 등록하도록 안내한다(자동 등록 안 함).
- 새 세션의 첫 요청: 이전에 등록한 목표를 보여 주고 이어갈지 한 번 묻는다. 하위 폴더에서는 가까운 상위 폴더의 목표를 쓴다.
- True North 설정됨: 요청마다 `estc.py gate`를 호출하고 PASS는 조용히 통과, DRIFT/CLARIFY/비활성만 알린다.
- 현재 워크스페이스의 순수 Git 작업(커밋, 푸시, PR/MR, 브랜치·워크트리 정리)은 목표 제안과 gate를 건너뛴다.
- 여러 프로젝트·모듈에 걸친 변경은 Git 작업이어도 예외가 아니며, 목표가 없으면 매번 등록을 요구한다.
- 명령(`/…`)과 짧은 요청은 건너뛴다. 어떤 오류에서도 요청을 막지 않는다(exit 0).
- 기본은 꺼짐. 플러그인 설정 auto_check를 켜면 동작한다. 환경변수 COMPASS_HOOK=on|off가 설정보다 우선한다.
"""
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import estc_text as T  # noqa: E402
from estc_names import env, state_dir  # noqa: E402

ESTC = Path(__file__).resolve().parent / "estc.py"
INTENT = f'python3 -I {shlex.quote(str(ESTC))} intent "<문장>" --image'
STATE = Path.home() / ".cache" / "estc-hook" / "reminded.json"
MIN_LEN = 12
GATE_TIMEOUT = 50  # Claude 판정은 보통 6초 안팎, 높은 모델은 더 걸린다
# 사람이 쓴 요청이 아닌 메시지(서브에이전트 보고, 작업 알림 등). 검증하면 보고 내용이 외부로 나가고 이력도 오염된다.
AUTOMATED = re.compile(r"^\s*(?:<(?:agent-message|task-notification|side-sessions-event|ci-monitor-event)\b"
                       r"|\[SYSTEM NOTIFICATION|Another Claude session sent a message)")
SKIP = re.compile(r"^\s*/")
# 사용자가 직접 실행한 터미널 명령과 출력뿐인 메시지. 뒤에 사람이 덧붙인 말이 있으면 검증한다.
SHELL = re.compile(r"\s*<bash-(?:input|stdout|stderr)>.*</bash-(?:input|stdout|stderr)>\s*", re.DOTALL)
SET_GOAL = re.compile(r"^\s*(?:<command-(?:message|name)>)?/?compass:goal\b", re.IGNORECASE)


# 여러 프로젝트·모듈 범위의 변경: PAY-* 같은 와일드카드, "여러 프로젝트", "모듈 전체" 등
UNIT = (r"(?:프로젝트|저장소|레포지토리|레포|리포|모듈|서비스|워크스페이스|repositor(?:y|ies)|repos?|projects?|modules?"
        r"|プロジェクト|リポジトリ|モジュール|サービス)")
MULTI = re.compile(
    r"[A-Za-z0-9][-_]\*"
    rf"|(?:여러|모든|전체|각|다수의?|복수의?|(?:두|세|네|\d+)\s*개(?:의)?|複数の?|すべての|全ての|全部の|各|両方の|(?:\d+|[二三四五六七八九])[つ個]の|全|all|multiple|every)\s*{UNIT}"
    rf"|{UNIT}\s*(?:들|전체|전부|모두|마다|별로|(?:を|は)?(?:全体|全部|すべて|全て)|ごと)", re.IGNORECASE)
CHANGE = re.compile(
    r"병합|머지|정리|수정|변경|추가|삭제|제거|적용|배포|구현|개선|교체|전환|업데이트|업그레이드|리팩터|리팩토|커밋|푸시"
    r"|マージ|整理|修正|変更|追加|削除|適用|デプロイ|実装|改善|置き換え|更新|リファクタ|コミット|プッシュ"
    r"|merge|clean|fix|change|add|delete|remove|update|upgrade|refactor|deploy|commit|push", re.IGNORECASE)

# 순수 Git 요청: 모든 낱말이 아래 어휘일 때만 예외다. 모르는 낱말이 있으면 기존 검증을 탄다.
GIT_OP = re.compile(
    r"커밋|푸시|풀\s*리퀘스트|머지\s*리퀘스트|commit|push|pull\s*request|merge\s*request"
    r"|(?<![A-Za-z])(?:PR|MR)(?![A-Za-z])", re.IGNORECASE)
CLEANUP = re.compile(
    r"(?:브랜치|워크\s*트리|branch|worktree).*(?:정리|삭제|제거|지워|clean|delete|remove|prune)"
    r"|(?:정리|삭제|제거|clean|delete|remove|prune).*(?:브랜치|워크\s*트리|branch|worktree)",
    re.IGNORECASE | re.DOTALL)
NOISE = re.compile(r"`[^`]*`|\"[^\"]*\"|'[^']*'|“[^”]*”|https?://\S+|[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+"
                   r"|\b[A-Z][A-Z0-9]*-\d+\b|[#!]\d+")
VOCAB = (r"커밋|푸시|풀리퀘스트|머지리퀘스트|풀|머지|리퀘스트|병합|브랜치|워크트리|워크|트리|스쿼시|리베이스|태그|메시지|메세지"
         r"|원격|로컬|변경사항|변경|변경분|수정사항|사항|내용|작업|현재|지금|지금까지|이|그|모두|전부|전체|모든|다|남은|병합된|머지된|사용중인|사용|중인"
         r"|안|쓰는|않는|끝난|완료된|오래된|불필요한|워크스페이스|저장소|프로젝트|정리|삭제|제거|지워|생성|만들어|만들고|올려|올리고|열어|열고|닫아|닫고"
         r"|그리고|및|후|후에|다음|다음에|먼저|바로|좀|한번|진행|처리|부탁|해"
         r"|commits?|push|pull|merged?|requests?|pr|mr|branch(?:es)?|worktrees?|git|squash|rebase|origin|main|master|develop|dev"
         r"|clean|cleanup|up|delete|remove|prune|create|open|changes|all|the|this|and|then|to|a|please|current|my|local|remote")
ENDING = (r"을|를|은|는|이|가|도|만|의|에|에서|에만|으로|로|와|과|까지|부터|들"
          r"|하고|하며|하면서|해|해서|해줘|해주세요|해주시고|해주고|해라|하자|한|된|하기|할게|합니다|합시다|한다|줘|주세요|주고|드려요|드립니다|요")
GIT_WORD = re.compile(rf"(?:{VOCAB})+(?:{ENDING}){{0,3}}", re.IGNORECASE)
# 일본어는 띄어쓰기가 없어 낱말 대신 문장 모양을 본다. 아래 모양의 절로만 이뤄진 짧은 요청만 예외고, 그 밖에는 모두 검증을 탄다.
# 금지할 말을 늘리는 방식은 표현이 바뀌면 새므로 쓰지 않는다. 되짚기 시간은 JA_MAX가 막으므로 이 값을 올리면 시간을 다시 잰다.
JA_MAX = 120
_REF = r"(?:(?:現在|今|いま|この|その|ここまで|これまで|今回|ローカル|リモート|マージ済み|使用済み|不要|古い|使っていない|全部|すべて|〓)(?:の|な)?)*"
_PR = r"(?:プルリクエスト|プルリク|マージリクエスト|PR|MR)"
_TREE = r"(?:〓?ブランチ|ワークツリー)"
_CHANGE = r"(?:(?:変更|修正)した(?:内容|ファイル|もの|分)|(?:変更|修正)(?:内容|点|分)?|差分|作業内容)"
_OP = r"(?:コミット|プッシュ|マージ)"
_END = (r"(?:してください|して下さい|してから|してほしい|して|した後に?|したら|します|する|し"
        r"|(?:まで|を)?お願いします|(?:まで|を)?お願い)?(?:ください|下さい|ね)?")
_CLAUSE = (rf"(?:それから|そして|その後に?|次に|まず)?(?:"
           rf"(?:〓(?:という|の)?(?:コミット)?メッセージで)?(?:{_REF}{_CHANGE}(?:を|も|は|だけ))?"
           rf"(?:{_REF}(?:{_TREE}|{_PR}|main|master|develop)(?:を|に|へ|も))?(?:全部|すべて)?{_OP}(?:(?:と|や|・){_OP})*{_END}"
           rf"|{_REF}{_PR}(?:を|も|の)?(?:作成|作って|作り|出して|開いて){_END}"
           rf"|{_REF}{_TREE}(?:(?:と|や|・){_REF}{_TREE})*(?:を|も|の)(?:全部|すべて)?(?:整理|削除|片付け){_END})")
GIT_JA = re.compile(rf"{_CLAUSE}(?:[、。,.!！]?{_CLAUSE})*[。.!！]?", re.IGNORECASE)
# 따옴표 안의 말과 경로는 커밋 메시지나 브랜치 이름일 때만 이름(〓)으로 본다. 그 밖에는 작업 대상일 수 있어 남긴다.
GIT_JA_NAME = re.compile(r"(?:「[^」]*」|`[^`]*`|\"[^\"]*\"|[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+)(?=\s*(?:(?:という|の)?\s*(?:コミット)?メッセージで|ブランチ))"
                         r"|\b[A-Z][A-Z0-9]*-\d+(?!\d)|[#!]\d+")


def is_git_only_ja(prompt):
    if len(prompt) > JA_MAX:
        return False
    return bool(GIT_JA.fullmatch(re.sub(r"\s+", "", GIT_JA_NAME.sub("〓", prompt))))


def is_multi_scope(prompt):
    return bool(MULTI.search(prompt) and CHANGE.search(prompt))


def is_git_only(prompt):
    if T.detect(prompt) == "ja":
        return is_git_only_ja(prompt)
    text = NOISE.sub(" ", prompt)
    if not (GIT_OP.search(text) or CLEANUP.search(text)):
        return False
    words = re.findall(r"[^\W_]+", text)
    return all(GIT_WORD.fullmatch(w) for w in words)


def enabled():
    """켜면 요청마다 판정이 돌고, 키가 있으면 요청 원문이 외부 Jev API로 전송되므로 명시적으로 켠 경우에만 동작한다."""
    value = env("COMPASS_HOOK") or os.getenv("CLAUDE_PLUGIN_OPTION_AUTO_CHECK") or ""
    return value.strip().lower() in ("1", "true", "on", "yes")


def emit(context):
    """지침은 모델이 읽는 말이라 한국어로 두고, 줄 이름과 답할 언어만 알려 준다."""
    if T.LANG != "ko":
        for name in ("카드", "보완", "원인", "모델 경고"):
            context = context.replace(f"`{name}:`", f"`{T.t(name)}:`")
        context += f"\n언어: 판정 줄이나 카드를 보여 줄 때는 {T.NAMES[T.LANG]} 그대로 두고, 사용자에게 하는 말은 사용자가 이번 요청에 쓴 언어로 하세요."
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                             "additionalContext": context}}, ensure_ascii=False))


# 카드를 띄울 수 있는 화면에서는 글자 대신 카드로 보여 준다. 카드 파일은 gate가 `카드:` 줄로 알려 줄 때만 있다.
SHOW = ("`mcp__visualize__show_widget` 도구가 있으면(지연 로딩 목록에 있으면 불러와서) 위 `카드:` 파일을 읽어 내용을 고치지 말고 그대로 띄우고, "
        "카드에 있는 판정 줄과 `보완:`·`원인:`은 글자로 반복하지 마세요. `모델 경고:` 줄이 있으면 글자로 보여 주세요. "
        "도구나 `카드:` 줄이 없거나 띄우지 못하면 위 첫 줄(🧭 …)을 고쳐 쓰지 말고 `보완:`·`원인:` 줄과 함께 글자로 그대로 보여 주세요.")


CAREFUL = "삭제, 배포, 외부 전송처럼 되돌리기 어려운 작업은 평소처럼 먼저 확인받으세요."
WARN = "`모델 경고:` 줄이 있으면 글자로 보여 주세요."


def true_north(cwd):
    try:
        data = json.loads((state_dir(cwd) / "session.json").read_text(encoding="utf-8"))
        return (data.get("true_north") or "").strip()
    except (OSError, ValueError):
        return ""


def find_root(start):
    """목표가 등록된 가장 가까운 폴더(자신 포함 상위로). 없으면 start 그대로. 홈 폴더와 최상위의 목표는 하위에 적용하지 않는다."""
    here, home = Path(start).resolve(), Path.home().resolve()
    for d in (here, *here.parents):
        if d != here and d in (home, Path(d.anchor)):
            break
        if true_north(d):
            return d
    return here


def already_reminded(session_id):
    """처음이면 기록하고 False. 세션마다 한 번만 안내하거나 묻는 데 쓴다."""
    try:
        seen = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = []
    if session_id in seen:
        return True
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(seen[-200:] + [session_id]), encoding="utf-8")
    except OSError:
        pass
    return False


def vagueness(code, out):
    """사유가 모호함뿐이면 "vague", 점수까지 기준 이상이면 "clear", 그 밖에는 "".

    목표, 스크립트, 폴더 이름에도 같은 문구가 들어갈 수 있어 첫 줄의 판정 부분과 바로 다음 `보완:` 줄만 본다.
    """
    first, *rest = out.splitlines() or [""]
    if code != 3 or not any(mark in first.split("True North:")[0] for mark in T.VAGUE):
        return ""
    return "clear" if rest and rest[0].strip().startswith(T.CLEAR_LINES) else "vague"


def main():
    if not enabled():
        return
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return
    prompt = (data.get("prompt") or "").strip()
    cwd = data.get("cwd") or os.getcwd()
    session_id = data.get("session_id") or ""
    if SET_GOAL.match(prompt):  # 이 세션에서 목표를 직접 정했으면 이전 목표를 묻지 않는다
        already_reminded(f"{session_id}:goal")
        return
    if len(prompt) < MIN_LEN or SKIP.match(prompt) or AUTOMATED.match(prompt) or SHELL.fullmatch(prompt):
        return

    multi = is_multi_scope(prompt)
    if not multi and is_git_only(prompt):
        return

    root = find_root(cwd)
    goal = true_north(root)
    T.use(root, goal or prompt)
    if not goal:
        already_reminded(f"{session_id}:goal")  # 이제 등록하는 목표는 이 세션의 것이므로 다시 묻지 않는다
        if multi:
            emit("[Compass 자동] 여러 프로젝트·모듈에 걸친 변경 요청인데 True North가 없습니다. Git 작업 예외가 적용되지 않습니다. "
                 "작업을 시작하기 전에 대상 범위를 담은 목표 문장 한 줄을 제안해 사용자 확인을 받고, 확인되면 "
                 f"`{INTENT}`으로 등록한 뒤 진행하세요. "
                 "사용자 확인 전에는 등록하지 마세요.")
            return
        if session_id and already_reminded(session_id):
            return
        emit("[Compass 자동] 이 프로젝트에는 True North가 아직 없습니다. 사용자의 첫 요청을 바탕으로 목표 문장 한 줄을 "
             "제안해 사용자 확인을 받고, 확인되면 "
             f"`{INTENT}`으로 "
             "등록하세요. 사용자 확인 전에는 등록하지 말고, 사용자가 원치 않으면 넘어갑니다. 이 안내는 세션당 한 번만 나옵니다.")
        return

    try:
        r = subprocess.run([sys.executable, "-I", str(ESTC), "--project", str(root), "gate", "--prompt", "-", "--image"],
                           input=prompt, capture_output=True, text=True, timeout=GATE_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        emit(f"[Compass 자동] 방향 검증을 실행하지 못했습니다({type(e).__name__}). 검증 없이 진행하되 사용자에게 알리세요.")
        return
    out = (r.stdout or r.stderr or "").strip()
    vague = vagueness(r.returncode, out)
    if session_id and not already_reminded(f"{session_id}:goal"):
        where = "" if root == Path(cwd).resolve() else f" (상위 폴더 {root}에 등록됨)"
        verdict = ("이번 요청은 이 목표에 맞습니다." if r.returncode == 0 else
                   "이번 요청은 방향이 맞고 표현만 모호합니다(아래의 '확인 필요'에 해당하지 않습니다). 판정은 보여 주지 말고, 이어가면 뜻이 분명할 때 "
                   f"진행하고 아니면 물으세요. {CAREFUL}" + "".join(f"\n{line.strip()}\n{WARN}" for line in out.splitlines()
                                                                if line.strip().startswith(f"{T.t('모델 경고')}:"))
                   if vague == "clear" else
                   f"이번 요청의 판정(종료코드 {r.returncode}):\n{out}\n{SHOW}")
        emit(f"[Compass 자동] 새 세션의 첫 요청입니다. 이전에 등록한 목표가 남아 있습니다{where}.\n이전 목표: {goal}\n{verdict}\n"
             "지침: 작업을 시작하기 전에 이전 목표를 그대로 보여 주고, 이어갈지 새로 정할지 한 번만 물은 뒤 멈추세요. "
             "이어가면 다시 등록하지 말고(판정 이력이 지워집니다) 이번 요청을 진행하세요. 판정이 이탈이나 확인 필요였다면 그 점도 같은 질문에서 함께 확인받으세요. "
             f"새로 정하면 사용자가 확인한 문장만 `{INTENT.replace(' intent ', f' --project {shlex.quote(str(root))} intent ')}`으로 등록하세요. "
             "답할 사용자가 없는 실행(claude -p 등)이면 묻지 말고 이전 목표를 이어가되, 이번 요청의 판정이 이탈이나 확인 필요면 작업하지 말고 판정을 보고하세요. "
             "이 질문은 세션당 한 번만 나옵니다.")
        return
    if r.returncode == 0:
        return
    if r.returncode in (2, 3):
        # 판정 모델은 대화를 다 보지 못해 앞말에 기대는 요청을 모호하다고 본다. 모호함만으로는 멈추지 않고 대화를 아는 Claude가 정한다.
        if vague == "clear":
            out = "\n".join(line for line in out.splitlines() if not line.strip().startswith(T.IMAGE_LINES))
            emit(f"[Compass 자동 검증, 종료코드 {r.returncode}]\n{out}\n"
                 "지침: 방향은 맞습니다. 소감이나 질문이면 그냥 답하고, 작업 요청이면 지금까지의 대화에서 대상과 동작이 하나로 분명할 때 "
                 "바로 진행하세요. 이때 판정은 보여 주지 않습니다. 해석이 둘 이상이거나 대상을 모르면 짐작하지 말고 멈추고 물으세요. "
                 f"{CAREFUL} {WARN}")
            return
        if vague:
            emit(f"[Compass 자동 검증, 종료코드 {r.returncode}]\n{out}\n"
                 "지침: 이번 말이 소감, 질문, 앞 질문에 대한 답처럼 새 작업을 시키는 것이 아니면 판정을 보여 주지 말고 그냥 답하세요. "
                 f"새 작업을 시키는 요청이면 시작하기 전에 판정을 사용자에게 보여 주고 멈추세요. {SHOW} "
                 "사용자가 '맞다, 진행해'라고 하면 그대로 진행합니다.")
            return
        emit(f"[Compass 자동 검증, 종료코드 {r.returncode}]\n{out}\n"
             f"지침: 작업을 시작하기 전에 판정을 사용자에게 보여 주고 멈추세요. {SHOW} "
             "사용자가 '맞다, 진행해'라고 하면 그대로 진행합니다.")
    else:
        emit(f"[Compass 자동 검증, 종료코드 {r.returncode}]\n{out}\n"
             "지침: Compass가 동작하지 않았습니다. 조용히 통과시키지 말고 원인을 사용자에게 보여 준 뒤 진행 여부를 확인하세요. "
             + SHOW)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # 훅 오류가 사용자 요청을 막으면 안 된다
        pass
