#!/usr/bin/env python3
"""소개 페이지 그림을 다시 만든다(macOS, Chrome과 cwebp 필요). 카드는 플러그인의 실제 렌더러로 그린다.
이름이 -dark로 끝나는 것은 어두운 화면용이다. 카드는 대화 안의 카드처럼 바탕과 글자만 바꾸고 나침반은 그대로 둔다."""
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "compass" / "scripts"))
import estc  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
GOALS = {"ko": "할 일 관리 앱의 신규 사용자가 10분 안에 첫 결과를 얻게 하는 온보딩을 만든다",
         "en": "Build onboarding for our to-do app that gets new users to a first result within 10 minutes",
         "ja": "タスク管理アプリの新規ユーザーが10分以内に最初の成果を得られるオンボーディングを作る"}
DARK = (('fill="#faf9f5"', 'fill="#262624"'), ('stroke="#e3dfd3"', 'stroke="#4a4945"'), ('stroke="#dedacb"/><text', 'stroke="#4a4945"/><text'),
        ("fill:" + estc.INK, "fill:#faf9f5"), ("fill:" + estc.NOTE, "fill:#b0aea5"))


def save(path, svg):
    path.write_text(svg, encoding="utf-8")
    for old, new in DARK:
        svg = svg.replace(old, new)
    path.with_name(f"{path.stem}-dark.svg").write_text(svg, encoding="utf-8")


for lang, goal in GOALS.items():
    estc.T.LANG = lang
    out = ROOT / "assets" / lang
    out.mkdir(parents=True, exist_ok=True)
    save(out / "goal.svg", estc.render_goal_svg(goal))
    for name, status, reason in (("pass", "PASS", "on_track"), ("drift", "DRIFT", "off_goal")):
        result = {"status": status, "verified": True, "metrics": None, "reason": reason,
                  "reason_label": estc.t(estc.REASON_LABEL[reason]), "judge": {"by": "claude", "model": "haiku"}}
        save(out / f"{name}.svg", estc.render_svg(result, goal))
    for theme in ("", "-dark"):
        with tempfile.TemporaryDirectory() as tmp:
            png = pathlib.Path(tmp) / "hero.png"
            subprocess.run([CHROME, "--headless", "--disable-gpu", "--hide-scrollbars", "--default-background-color=00000000",
                            "--window-size=1600,860", f"--user-data-dir={tmp}/profile", f"--screenshot={png}",
                            f"{(ROOT / 'tools' / 'hero.html').as_uri()}#{lang}{theme}"], check=True, capture_output=True, timeout=60)
            subprocess.run(["cwebp", "-quiet", "-lossless", "-z", "9", str(png), "-o", str(out / f"hero{theme}.webp")], check=True)
    print(lang, *(f"{p.name} {p.stat().st_size // 1024}KB" for p in sorted(out.iterdir())))
