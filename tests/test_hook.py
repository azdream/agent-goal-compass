"""Offline tests for estc_hook.py. estc.py is replaced by a stub, so nothing is sent."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "skills" / "compass" / "scripts" / "estc_hook.py"
sys.path.insert(0, str(HOOK.parent))
import estc_text as T  # noqa: E402

GIT_ONLY = ["변경사항 커밋하고 푸시해줘",
    "PR올려줘 그리고 머지까지 해줘",
    "현재 브랜치 커밋 후 MR 생성해줘",
    "병합된 브랜치 정리하고 워크트리도 삭제해줘",
    "사용중인 워크스페이스 브랜치 및 워크트리 정리해줘",
    "feature/login-fix 브랜치 푸시하고 PR 만들어줘",
    "commit and push the changes",
    "전체 브랜치 정리해줘 부탁해요",'"로그인 기능 추가" 메시지로 커밋해줘',"PAY-123 브랜치 커밋하고 푸시해주세요"]
NORMAL = ["로그인 기능 구현하고 커밋해줘",
    "푸시 알림 기능 추가해줘 앱에",
    "커밋 로그 파서 만들어줘 파이썬",
    "PR 리뷰 지적사항 수정해줘 전부",
    "브랜치 전략 문서를 작성해줘",
    "모든 모듈 구조를 설명해줘 자세히",
    "Compass 설정에서\n* MR,PR, 커밋, 푸시는 Compass 예외로 목표 설정 하지 않고 작업"]
MULTI = ["결제 모듈 PAY-* 기준 전체 브랜치 병합하고 워크트리 정리해줘",
    "여러 프로젝트 변경사항 커밋하고 푸시해줘",
    "모든 저장소 브랜치 정리해줘 지금"]


class TestHook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        shutil.copy(HOOK, self.dir)
        for name in ("estc_text.py", "estc_names.py"):
            shutil.copy(HOOK.with_name(name), self.dir)
        (self.dir / "estc.py").write_text("import sys\nprint('STUB')\nsys.exit(2)\n")
        self.no_goal, self.goal = self.dir / "a", self.dir / "b"
        self.no_goal.mkdir()
        (self.goal / ".compass").mkdir(parents=True)
        (self.goal / ".compass" / "session.json").write_text('{"true_north": "x"}')

    def run_hook(self, prompt, cwd, session="", **env):
        env = {"COMPASS_LANG": "ko", **(env or {"CLAUDE_PLUGIN_OPTION_AUTO_CHECK": "true"})}
        base = {k: v for k, v in os.environ.items() if k not in ("COMPASS_HOOK", "ESTC_HOOK", "CLAUDE_PLUGIN_OPTION_AUTO_CHECK")}
        r = subprocess.run([sys.executable, "-I", str(self.dir / "estc_hook.py")], capture_output=True, text=True,
                           input=json.dumps({"prompt": prompt, "cwd": str(cwd), "session_id": session}),
                           env={**base, "HOME": str(self.dir), **env})
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        if not r.stdout:
            return "silent"
        return "required" if "여러 프로젝트" in r.stdout else "gate" if "STUB" in r.stdout else "remind"

    def test_off_by_default_and_env_override(self):
        p = NORMAL[0]
        self.assertEqual(self.run_hook(p, self.goal, CLAUDE_PLUGIN_OPTION_AUTO_CHECK="false"), "silent")
        self.assertEqual(self.run_hook(p, self.goal, X="1"), "silent")
        self.assertEqual(self.run_hook(p, self.goal, COMPASS_HOOK="on"), "gate")
        self.assertEqual(self.run_hook(p, self.goal, COMPASS_HOOK="off", CLAUDE_PLUGIN_OPTION_AUTO_CHECK="true"), "silent")

    def test_scopes(self):
        for prompts, without, with_goal in ((GIT_ONLY, "silent", "silent"), (NORMAL, "remind", "gate"), (MULTI, "required", "gate")):
            for p in prompts:
                with self.subTest(p):
                    self.assertEqual((self.run_hook(p, self.no_goal), self.run_hook(p, self.goal)), (without, with_goal))

    def verdict(self, code, reason, fix, lang="ko", goal="x", extra="", session=""):
        """gate와 같은 형식의 출력을 내는 가짜 estc.py로 훅이 주입하는 글을 얻는다."""
        i = ("ko", "en", "ja").index(lang)
        word = lambda source: (source, *T.TEXT[source])[i]
        out = (f"🧭 Compass | ❓ ({word(reason)}) | 0.64 | True North: {goal}\n   {word('보완')}: {fix}\n{extra}"
               f"   {word('이미지')}: /x.svg\n   {word('카드')}: /x.html")
        (self.dir / "estc.py").write_text(f"import sys\nassert '--image' in sys.argv\nprint({out!r})\nsys.exit({code})\n")
        r = subprocess.run([sys.executable, "-I", str(self.dir / "estc_hook.py")], capture_output=True, text=True,
                           input=json.dumps({"prompt": NORMAL[0], "cwd": str(self.goal), "session_id": session}),
                           env={**os.environ, "HOME": str(self.dir), "COMPASS_HOOK": "on", "COMPASS_LANG": lang})
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    def test_vague_requests_do_not_stop_by_themselves(self):
        for lang, clear in zip(("ko", "en", "ja"), T.CLEAR_MARKS):
            with self.subTest(lang):
                go, ask = self.verdict(3, "요청 모호", clear, lang), self.verdict(3, "요청 모호", "?", lang)
                self.assertIn("바로 진행하세요", go)
                self.assertNotIn("/x.html", go)
                self.assertNotIn("show_widget", go)
                self.assertIn("그냥 답하세요", ask)
                self.assertIn("멈추세요", ask)
                self.assertIn("/x.html", ask)
                for text in (go, ask):  # "보여 주지 말라"와 "그대로 보여 주라"가 함께 나오면 안 된다
                    self.assertNotIn("그대로 보여 주고", text)

    def test_other_reasons_stop_whatever_the_goal_or_paths_say(self):
        for lang, clear, vague in zip(("ko", "en", "ja"), T.CLEAR_MARKS, T.VAGUE):
            for code, reason in ((2, "목표 무관"), (3, "목표와 충돌"), (3, "범위 확장"), (3, "경계")):
                for goal, extra in (("x", ""), (clear, ""), (vague, ""), ("x", f"   맥락: guides/{clear}/script.md\n"), ("x", f"   목표 위치: /{clear}/{vague}\n")):
                    with self.subTest(lang=lang, reason=reason, goal=goal, extra=extra):
                        text = self.verdict(code, reason, "?", lang, goal, extra)
                        self.assertIn("보여 주고 멈추세요", text)
                        self.assertNotIn("바로 진행하세요", text)
                        self.assertNotIn("그냥 답하세요", text)
                        self.assertIn("/x.html", text)

    def test_new_session_question_hides_a_verdict_that_is_only_vague(self):
        for lang, clear in zip(("ko", "en", "ja"), T.CLEAR_MARKS):
            text = self.verdict(3, "요청 모호", clear, lang, session=f"V{lang}")
            self.assertIn("이전 목표", text)
            self.assertIn("판정은 보여 주지 말고", text)
            self.assertIn("되돌리기 어려운 작업은", text)
            warning = f"{(T.TEXT['모델 경고'][('en', 'ja').index(lang)] if lang != 'ko' else '모델 경고')}: jev-9"
            self.assertNotIn(warning, text)
            for session in (f"M{lang}", ""):  # 첫 요청이든 아니든 모델 경고는 남는다
                self.assertIn(warning, self.verdict(3, "요청 모호", clear, lang, extra=f"   {warning}\n", session=session))
            self.assertNotIn("/x.html", text)
            self.assertIn("/x.html", self.verdict(3, "범위 확장", "?", lang, session=f"W{lang}"))

    def test_automated_messages_are_not_sent(self):
        for p in ('<agent-message from="a1"> 로그인 기능 구현 완료 보고', "<task-notification> 작업이 끝났습니다",
                  "[SYSTEM NOTIFICATION - NOT USER INPUT] 작업 완료"):
            self.assertEqual(self.run_hook(p, self.goal), "silent", p)

    def test_terminal_commands_are_not_sent(self):
        shell = "<bash-input>open -R posts/card.png</bash-input>"
        result = "<bash-stdout>첫 줄\n둘째 줄</bash-stdout><bash-stderr></bash-stderr>"
        for p in (shell, result, shell + result, f"{shell}\n{result}\n"):
            self.assertEqual(self.run_hook(p, self.goal), "silent", p)
        for p in (f"{shell}{result} 이 오류를 고쳐 주세요", "<bash-input> 태그를 화면에서 숨겨 주세요"):  # 사람이 덧붙인 요청은 검증한다
            self.assertNotEqual(self.run_hook(p, self.goal), "silent", p)

    def test_git_request_does_not_use_up_the_reminder(self):
        got = [self.run_hook(p, self.no_goal, "S") for p in (GIT_ONLY[0], NORMAL[0], NORMAL[1], MULTI[0])]
        self.assertEqual(got, ["silent", "remind", "silent", "required"])

    def raw(self, prompt, cwd, session="S"):
        r = subprocess.run([sys.executable, "-I", str(self.dir / "estc_hook.py")], capture_output=True, text=True,
                           input=json.dumps({"prompt": prompt, "cwd": str(cwd), "session_id": session}),
                           env={**os.environ, "HOME": str(self.dir), "COMPASS_HOOK": "on"})
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"] if r.stdout else ""

    def test_new_session_asks_about_the_old_goal_once(self):
        for code in (0, 2):
            (self.dir / "estc.py").write_text(f"import sys\nprint('STUB')\nsys.exit({code})\n")
            first, second = (self.raw(NORMAL[0], self.goal, f"S{code}") for _ in range(2))
            self.assertIn("이전 목표: x\n", first)
            self.assertEqual("STUB" in first, code == 2)  # 맞지 않으면 판정도 같은 질문에 담는다
            self.assertNotIn("이전 목표", second)
            self.assertEqual("STUB" in second, code == 2)
        self.assertIn("이전 목표", self.raw(NORMAL[0], self.goal, "다른 세션"))

    def test_skipped_prompts_do_not_use_up_the_question(self):
        self.assertEqual([self.raw(p, self.goal) for p in ("안녕", "/help 도움말을 보여 주세요", GIT_ONLY[0])], ["", "", ""])
        self.assertIn("이전 목표", self.raw(NORMAL[0], self.goal))

    def test_goal_set_in_this_session_is_not_asked_about(self):
        for i, p in enumerate(("/compass:goal 온보딩을 새로 만든다", "<command-message>compass:goal</command-message> 온보딩을 새로 만든다")):
            self.assertEqual(self.raw(p, self.goal, f"C{i}"), "")
            self.assertNotIn("이전 목표", self.raw(NORMAL[0], self.goal, f"C{i}"))
        self.assertIn("아직 없습니다", self.raw(NORMAL[0], self.no_goal, "N"))  # 안내를 받고 이 세션에서 등록한 목표
        self.assertNotIn("이전 목표", self.raw(NORMAL[0], self.goal, "N"))

    def test_subfolder_uses_the_nearest_parent_goal(self):
        (self.dir / "estc.py").write_text("import sys\nprint('STUB', sys.argv[2])\nsys.exit(2)\n")
        sub = self.goal / "repo" / "src"
        sub.mkdir(parents=True)
        (self.goal / "repo" / ".compass").mkdir()
        (self.goal / "repo" / ".compass" / "session.json").write_text('{"true_north": null}')  # 목표가 비면 더 위를 본다
        text = self.raw(NORMAL[0], sub)
        self.assertIn(f"STUB {self.goal.resolve()}\n", text)
        self.assertIn("상위 폴더", text)
        self.assertIn(f"--project {self.goal.resolve()} intent", text)  # 새 목표도 원래 목표가 있던 곳에 등록한다
        (self.goal / "repo" / ".compass" / "session.json").write_text('{"true_north": "y"}')
        self.assertIn("이전 목표: y\n", self.raw(NORMAL[0], sub, "S2"))

    def test_goal_in_home_does_not_apply_below(self):
        (self.dir / ".compass").mkdir()
        (self.dir / ".compass" / "session.json").write_text('{"true_north": "home"}')
        self.assertEqual(self.run_hook(NORMAL[0], self.no_goal), "remind")


if __name__ == "__main__":
    unittest.main()
