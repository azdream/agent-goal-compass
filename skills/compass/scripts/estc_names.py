"""환경변수와 저장 위치의 이름. 0.6까지는 ESTC라는 이름을 썼으므로, 새 이름이 없으면 옛 이름을 계속 읽는다.

옛 폴더와 파일을 옮기거나 지우지 않는다. 한 프로젝트는 늘 폴더 하나만 쓴다(기록이 두 곳으로 나뉘지 않게).
목표는 세션마다 `sessions/<세션 ID>/`에 둔다. 세션 ID를 모르면 0.7까지처럼 폴더 바로 아래의 목표(폴더 목표)를 쓴다.
"""
import contextlib
import hashlib
import json
import os
import re
from pathlib import Path

NEW, OLD = ".compass", ".estc"
MARK = "# Compass"
IGNORE = f"{MARK}\n*\n"  # 표시 줄로 우리가 만든 폴더를 알아본다. `*`만 든 파일은 다른 도구도 흔히 만든다
SESSIONS = "sessions"
FOLDER = "folder"  # 이전 목표가 세션이 아니라 폴더 목표일 때 쓰는 이름
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}")  # 폴더 이름과 명령 인자로 쓰므로 경로, 셸 문자를 받지 않는다
HOOKS_OFF = {"COMPASS_HOOK": "off", "ESTC_HOOK": "off"}  # 판정·정리용 claude에 옛 버전 플러그인이 있어도 훅이 돌지 않게 한다


def env_name(name):
    """실제로 값이 있는 변수 이름. 새 이름(COMPASS_*)이 비어 있으면 옛 이름(ESTC_*), 둘 다 없으면 새 이름."""
    old = name.replace("COMPASS_", "ESTC_", 1)
    return old if not os.getenv(name) and os.getenv(old) else name


def env(name):
    return os.getenv(env_name(name)) or ""


def state_dir(project):
    """이미 쓰던 새 폴더 > 이미 있는 옛 폴더 > 새 폴더. 한번 새 폴더를 쓰면, 열려 있던 옛 버전이 .estc를 만들어도 바꾸지 않는다."""
    new, old = Path(project) / NEW, Path(project) / OLD
    return old if os.path.isdir(old) and not _ours(new) else new


def _ours(folder):
    """Compass가 만든 폴더인지. 다른 도구의 .compass 때문에 옛 목표를 잃지 않게, 늘 함께 만드는 .gitignore의 표시 줄까지 본다."""
    try:
        return (folder / "session.json").is_file() or any((folder / SESSIONS).glob("*/session.json")) or MARK in (folder / ".gitignore").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False


def valid_session(raw):
    """쓸 수 있는 세션 ID면 그대로, 아니면 빈 문자열."""
    return raw if isinstance(raw, str) and SESSION_ID.fullmatch(raw) else ""


def goal_dir(project, session):
    """목표, 이력, 작업 정리, 카드를 두는 폴더. 설정과 라벨은 세션과 상관없이 state_dir에 둔다."""
    return state_dir(project) / SESSIONS / session if session else state_dir(project)


class Unreadable(ValueError):
    """목표 파일이 깨진 것이 아니라 권한 등으로 열지 못함."""


def _number(v):
    return isinstance(v, (int, float)) and abs(v) < 1e6  # NaN과 화면에 쓸 수 없는 큰 수는 받지 않는다


def _entry_ok(h):
    """이력 한 건에 화면 표시와 라벨이 늘 쓰는 값이 있는지."""
    if not (isinstance(h, dict) and all(isinstance(h.get(k), str) for k in ("ts", "prompt", "status"))
            and isinstance(h.get("n"), (int, type(None))) and isinstance(h.get("session"), (str, type(None)))):
        return False
    metrics = h.get("metrics")
    return metrics is None or isinstance(metrics, dict) and all(_number(metrics.get(k)) for k in ("direction", "alignment"))


def read_session(folder):
    """folder/session.json의 내용. 없으면 빈 dict, 형식이 깨졌으면 ValueError, 열지 못하면 Unreadable."""
    try:
        data = json.loads((folder / "session.json").read_text(encoding="utf-8"))
        json.dumps(data, ensure_ascii=False).encode("utf-8")  # 화면과 파일에 쓸 수 없는 글자가 있으면 ValueError
    except (FileNotFoundError, NotADirectoryError):
        return {}
    except OSError as e:
        raise Unreadable(e.strerror or type(e).__name__) from e
    except RecursionError as e:
        raise ValueError("nested too deeply") from e
    if not (isinstance(data, dict) and isinstance(data.get("true_north"), (str, type(None)))
            and isinstance(data.get("next_id", 1), int) and isinstance(data.get("history", []), list)
            and all(_entry_ok(h) for h in data.get("history", []))):
        raise ValueError("unexpected format")
    return data


def is_broken(folder):
    """목표 파일이 있는데 읽을 수 없는지. 들여다볼 수 없는 폴더(다른 사용자의 것 등)는 목표가 없는 것으로 본다."""
    if not os.path.isfile(folder / "session.json"):
        return False
    try:
        read_session(folder)
        return False
    except ValueError:
        return True


def is_unreadable(folder):
    try:
        read_session(folder)
    except Unreadable:
        return True
    except ValueError:
        pass
    return False


def read_goal(folder):
    """folder/session.json의 목표. 없거나 깨졌으면 빈 문자열."""
    try:
        return (read_session(folder).get("true_north") or "").strip()
    except ValueError:
        return ""


def _upward(start):
    """자신과 상위 폴더들. 홈 폴더와 최상위의 목표는 하위에 적용하지 않는다."""
    here, home = Path(start).resolve(), Path.home().resolve()
    for d in (here, *here.parents):
        if d != here and d in (home, Path(d.anchor)):
            return
        yield d


def find_root(start, session):
    """이 세션의 목표가 등록된 가장 가까운 폴더(자신 포함 상위로). 없으면 start 그대로.

    목표 파일이 깨진 폴더에서도 멈춘다. 목표가 없는 것으로 보고 조용히 지나치지 않기 위해서다.
    """
    return next((d for d in _upward(start) if read_goal(goal_dir(d, session)) or is_broken(goal_dir(d, session))), Path(start).resolve())


def goal_mark(goal):
    """화면에 보여 준 목표와 실제로 이어오는 목표가 같은지 확인하는 짧은 값."""
    return hashlib.sha256(goal.encode("utf-8")).hexdigest()[:8]


def split_source(source):
    """이어가기 값 "<세션 ID 또는 folder>[@확인값]" -> (세션 ID 또는 "", 확인값). 형식이 틀리면 None."""
    name, _, mark = source.partition("@")
    return ("", mark) if name == FOLDER else (name, mark) if valid_session(name) else None


def latest_goal(project):
    """이 폴더에서 가장 최근에 쓴 목표 (목표, 이어가기 값). 없으면 None. 이어갈지 물을 때만 쓰고 판정에는 쓰지 않는다."""
    base = state_dir(project)
    files = []
    try:
        sessions = list((base / SESSIONS).glob("*/session.json"))
    except OSError:  # 열 수 없는 폴더. Python 3.12까지는 glob이 예외를 던진다
        sessions = []
    for path in (base / "session.json", *sessions):
        if path.parent != base and not valid_session(path.parent.name):  # 받은 저장소에 든 이상한 폴더 이름을 명령에 넣지 않는다
            continue
        try:
            files.append((path.stat().st_mtime, path))
        except OSError:
            continue
    for _, path in sorted(files, reverse=True):
        goal = read_goal(path.parent)
        if goal:
            return goal, f"{FOLDER if path.parent == base else path.parent.name}@{goal_mark(goal)}"
    return None


def previous_goal(start):
    """이전 목표가 있는 가장 가까운 폴더와 그 목표: (폴더, 목표, 이어가기 값). 없으면 None."""
    for d in _upward(start):
        found = latest_goal(d)
        if found:
            return (d, *found)
    return None


def prepare(folder):
    """상태 폴더를 0700으로 만들고, 안쪽 .gitignore로 커밋에서 뺀다. 세션 폴더는 바깥 상태 폴더부터 만든다."""
    if folder.parent.name == SESSIONS and folder.parent.parent.name in (NEW, OLD):
        prepare(folder.parent.parent)
        folder.parent.mkdir(mode=0o700, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        return folder
    folder.mkdir(mode=0o700, exist_ok=True)
    ignore = folder / ".gitignore"
    try:
        empty = ignore.stat().st_size == 0  # 전에 쓰다가 실패해 비어 있는 파일도 다시 채운다
    except FileNotFoundError:
        empty = True
    if empty:
        try:
            ignore.write_text(IGNORE, encoding="utf-8")
        except OSError:  # 디스크가 가득 찬 경우 등. 쓰다 만 파일이 남으면 상태 폴더가 커밋에 섞인다
            with contextlib.suppress(OSError):
                ignore.unlink()
            raise
    return folder


def shared_file(name):
    """모든 프로젝트가 함께 쓰는 파일(key, config.json). 새 위치에 없고 옛 위치에 있으면 옛 파일."""
    new, old = (Path.home() / ".config" / d / name for d in ("compass", "estc"))
    return old if os.path.isfile(old) and not os.path.isfile(new) else new  # Path.is_file은 Python 3.12까지 열 수 없는 폴더에서 예외를 던진다
