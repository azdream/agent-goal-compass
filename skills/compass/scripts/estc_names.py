"""환경변수와 저장 위치의 이름. 0.6까지는 ESTC라는 이름을 썼으므로, 새 이름이 없으면 옛 이름을 계속 읽는다.

옛 폴더와 파일을 옮기거나 지우지 않는다. 한 프로젝트는 늘 폴더 하나만 쓴다(기록이 두 곳으로 나뉘지 않게).
"""
import os
from pathlib import Path

NEW, OLD = ".compass", ".estc"
MARK = "# Compass"
IGNORE = f"{MARK}\n*\n"  # 표시 줄로 우리가 만든 폴더를 알아본다. `*`만 든 파일은 다른 도구도 흔히 만든다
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
    return old if old.is_dir() and not _ours(new) else new


def _ours(folder):
    """Compass가 만든 폴더인지. 다른 도구의 .compass 때문에 옛 목표를 잃지 않게, 늘 함께 만드는 .gitignore의 표시 줄까지 본다."""
    try:
        return (folder / "session.json").is_file() or MARK in (folder / ".gitignore").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False


def prepare(folder):
    """상태 폴더를 0700으로 만들고, 안쪽 .gitignore로 커밋에서 뺀다."""
    folder.mkdir(mode=0o700, exist_ok=True)
    if not (folder / ".gitignore").exists():
        (folder / ".gitignore").write_text(IGNORE, encoding="utf-8")
    return folder


def shared_file(name):
    """모든 프로젝트가 함께 쓰는 파일(key, config.json). 새 위치에 없고 옛 위치에 있으면 옛 파일."""
    new, old = (Path.home() / ".config" / d / name for d in ("compass", "estc"))
    return old if old.is_file() and not new.is_file() else new
