"""화면 문구 번역: 빠진 번역은 조용히 한국어로 나오므로 여기서 막는다. 네트워크와 키를 쓰지 않는다."""
import ast
import contextlib
import io
import json
import os
import pathlib
import re
import string
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "skills" / "compass" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import estc  # noqa: E402
import estc_text as T  # noqa: E402

HANGUL = re.compile(r"[가-힣]")
GOALS = {"en": "Build onboarding that gets new users to a first result within ten minutes",
         "ja": "新規ユーザーが10分以内に最初の成果を得られるオンボーディングを作る"}


def used_sources():
    """t(...)에 넘기는 문구. t("a" if x else "b")처럼 고르는 경우도 모두 모은다."""
    found = set()
    for name in ("estc.py", "estc_hook.py", "estc_stop.py"):
        for node in ast.walk(ast.parse((SCRIPTS / name).read_text(encoding="utf-8"))):
            fn = getattr(node, "func", None)
            if isinstance(node, ast.Call) and node.args and "t" in (getattr(fn, "id", ""), getattr(fn, "attr", "")):
                arg = node.args[0]
                for part in (arg.body, arg.orelse) if isinstance(arg, ast.IfExp) else (arg,):
                    if isinstance(part, ast.Constant) and isinstance(part.value, str):
                        found.add(part.value)
            if isinstance(node, ast.Call) and getattr(fn, "id", "") in ("row", "js") and isinstance(node.args[0], ast.Constant):
                found.add(node.args[0].value)
    return {s for s in found if HANGUL.search(s)}


class TestText(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, T, "LANG", T.LANG)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPASS_", "ESTC_", "JEV_", "LC_")) and k != "LANG"}
        for patch in (mock.patch.dict(os.environ, env, clear=True), mock.patch.object(estc, "DEFAULT_KEY_FILE", self.dir / "no-key"),
                      mock.patch.object(estc, "GLOBAL_CONFIG", self.dir / "no-config")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_every_source_is_translated(self):
        tables = {*estc.TITLES.values(), *estc.REASON_LABEL.values(), *estc.REASON_GUIDE.values(), estc.CLEAR_GUIDE,
                  estc.CALIBRATED_NOTE, estc.ADJUSTED_NOTE}
        self.assertGreater(len(used_sources()), 80)
        self.assertEqual(sorted((used_sources() | tables) - set(T.TEXT)), [])

    def test_translations_keep_placeholders_and_have_no_hangul(self):
        fields = lambda s: sorted((f, spec) for _, f, spec, _ in string.Formatter().parse(s) if f)
        for source, translated in T.TEXT.items():
            self.assertEqual(len(translated), 2, source)
            for text in translated:
                self.assertEqual(fields(text), fields(source), source)
                self.assertNotRegex(text, HANGUL)

    def test_hook_recognises_the_continue_guide_in_every_language(self):
        for lang, mark in zip(T.LANGS, T.CLEAR_MARKS):
            T.LANG = lang
            self.assertTrue(T.t(estc.CLEAR_GUIDE).startswith(mark), lang)

    def test_language_choice(self):
        for sample, lang in (("로그인 기능 추가", "ko"), ("ログイン機能を追加", "ja"), ("add login", "en"), ("API 문서", "ko")):
            self.assertEqual(T.use(self.dir, sample, self.dir / "x"), lang)
        self.assertEqual(T.use(self.dir, "開発計画", self.dir / "x"), "en")  # 한자만 있으면 시스템 언어, 없으면 영어
        with mock.patch.dict(os.environ, {"LANG": "ja_JP.UTF-8"}):
            self.assertEqual(T.use(self.dir, "開発計画", self.dir / "x"), "ja")
        (self.dir / ".compass").mkdir()
        (self.dir / ".compass" / "config.json").write_text('{"lang": "ja"}')
        self.assertEqual(T.use(self.dir, "로그인", self.dir / "x"), "ja")
        with mock.patch.dict(os.environ, {"COMPASS_LANG": "en"}):
            self.assertEqual(T.use(self.dir, "로그인", self.dir / "x"), "en")

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = estc.main(["--project", str(self.dir), *args])
        return code, out.getvalue()

    def test_no_korean_reaches_other_languages(self):
        for lang, goal in GOALS.items():
            for reason in estc.CHOICES:
                with self.subTest(lang=lang, reason=reason), mock.patch.object(estc, "ask_claude", return_value=reason), \
                        mock.patch.object(estc, "find_claude", return_value="/bin/claude"):
                    text = self.run_cli("intent", goal, "--image")[1] + self.run_cli("gate", "--prompt", goal, "--image")[1]
                    text += self.run_cli("status")[1] + self.run_cli("setup")[1] + self.run_cli("doctor")[1]
                    text += "".join(p.read_text(encoding="utf-8") for p in (self.dir / ".compass").glob("*.[sh][vt]*"))
                    self.assertNotRegex(text, HANGUL)
                    self.assertIn(T.TEXT["방향 맞음" if reason == "on_track" else "보완"][T.LANGS.index(lang) - 1], text)
            answers = {"on_course": {"noul": .97}, "alignment": {"score": 3.9}, "reason": {"choice": "ambiguous"}}
            with mock.patch.dict(os.environ, {"JEV_API_KEY": "test-key-value"}), \
                    mock.patch.object(estc, "http_request", return_value=(200, json.dumps({"answers": answers, "model": "jev-9"}))):
                text = self.run_cli("gate", "--prompt", goal, "--image")[1] + self.run_cli("status")[1]
                self.assertNotRegex(text, HANGUL)
                self.assertTrue(any(m in text for m in T.CLEAR_MARKS))
            with mock.patch.object(estc, "find_claude", return_value=None):
                self.assertNotRegex(self.run_cli("gate", "--prompt", goal)[1], HANGUL)

    def test_prompt_from_stdin_sets_the_language_without_a_goal(self):
        for prompt, lang in (("로그인 화면을 고쳐줘", "ko"), ("ログイン画面を直して", "ja"), ("fix the login screen", "en")):
            with mock.patch.object(sys, "stdin", io.StringIO(prompt)):
                self.run_cli("gate", "--prompt", "-")
            self.assertEqual(T.LANG, lang)

    def test_hook_names_lines_and_reply_language(self):
        home = self.dir / "home"
        (self.dir / ".compass").mkdir()
        (self.dir / ".compass" / "session.json").write_text(json.dumps({"true_north": GOALS["en"]}))
        stub = self.dir / "s"
        stub.mkdir()
        for name in ("estc_hook.py", "estc_text.py", "estc_names.py"):
            (stub / name).write_text((SCRIPTS / name).read_text(encoding="utf-8"), encoding="utf-8")
        (stub / "estc.py").write_text("import sys\nprint('STUB')\nsys.exit(2)\n")
        r = subprocess.run([sys.executable, "-I", str(stub / "estc_hook.py")], capture_output=True, text=True,
                           input=json.dumps({"prompt": "add retries to the refund API", "cwd": str(self.dir)}),
                           env={**os.environ, "HOME": str(home), "COMPASS_HOOK": "on"})
        text = json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]
        for part in ("`Card:`", "`Fix:`", "English", "사용자가 이번 요청에 쓴 언어"):
            self.assertIn(part, text)

    def test_japanese_git_requests_skip_the_check(self):
        import estc_hook as hook
        for p in ("変更をコミットしてプッシュしてください", "現在のブランチをコミットしてPRを作成してください", "マージ済みのブランチを整理してください",
                  "修正した内容をコミットしてください", "修正点をコミットしてプッシュして", "feature/login ブランチをプッシュしてPRを作って",
                  "「ログイン修正」というメッセージでコミットして", "PAY-123 の変更をコミットしてください", "不要なブランチとワークツリーを削除してください"):
            self.assertTrue(hook.is_git_only(p), p)
        for p in ("ログイン機能を実装してコミットしてください", "プッシュ通知の機能を追加してください", "src/pay.pyを修正してコミットしてください",
                  "「ログイン機能を実装」してコミットしてください", "このプロジェクトを修正してコミットしてください", "mainを修正してPRを作って",
                  "「決済API」を作ってコミットして", "この内容を変更してプッシュしてください", "修正お願いします、その後コミットして",
                  "プロジェクトを作成してコミットしてください", "今の作業を整理してコミットしてください", "`pay.py` を削除してコミットして",
                  "このプロジェクトの修正とコミットをお願いします", "修正、コミット、プッシュまでお願いします", "修正もしてからコミットしてください",
                  "修正作業をしてコミットしてください", "この作業をしてからコミットしてください", "#45の作業をしてPRを出してください",
                  "src/error.py のメッセージを削除してコミットして", "「ログイン失敗」のメッセージを作ってコミットして",
                  "リポジトリをすべてコミットしてプッシュしてください", "プロジェクトを全部コミットしてください", "リポジトリの全部のブランチを整理してください",
                  "変更をお願いします。コミットもして", "この修正をしてください、コミットも", "ブランチを作って修正してコミットして"):
            self.assertFalse(hook.is_git_only(p), p)
        for p in ("すべてのリポジトリのブランチを整理してください", "全部のリポジトリのブランチを整理してください", "リポジトリ全部のブランチを整理してください",
                  "各リポジトリの変更をコミットして", "複数リポジトリの変更をコミットして", "2つのプロジェクトをコミットして", "両方のリポジトリをコミットして",
                  "リポジトリをすべてコミットしてプッシュしてください", "プロジェクトを全部コミットしてください"):
            self.assertTrue(hook.is_multi_scope(p), p)

    def test_japanese_git_check_is_fast(self):
        import estc_hook as hook
        for p in ("変更をコミットしました。プッシュしてください。ブランチを整理しました。" * 10 + "ログイン", "コミット" + "して" * 28 + "漢",
                  "変更をコミットして" * 13 + "漢", "コミットとプッシュ" * 13 + "漢", "すべての" * 28 + "漢", "PRを作って" * 19 + "漢字", "コミット" * 29 + "漢"):
            start = time.perf_counter()
            self.assertFalse(hook.is_git_only(p))
            self.assertLess(time.perf_counter() - start, .5, p[:30])

    def test_warnings_are_translated(self):
        (self.dir / ".compass").mkdir()
        config = self.dir / ".compass" / "config.json"
        for lang, goal in GOALS.items():
            config.write_text("{}")
            self.run_cli("intent", goal)
            config.write_text('{"context_sources": ["gone.md"]}')
            with mock.patch.object(estc, "ask_claude", return_value="on_track"), mock.patch.object(estc, "find_claude", return_value="/bin/claude"):
                text = self.run_cli("gate", "--prompt", goal)[1]
                self.assertIn("gone.md", text)
                config.write_text("{broken")
                text += self.run_cli("gate", "--prompt", goal)[1]
            self.assertNotRegex(text, HANGUL)


if __name__ == "__main__":
    unittest.main()
