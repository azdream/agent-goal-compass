"""Offline tests for estc_stop.py. The claude command is replaced by a stub, so nothing is sent."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STOP = Path(__file__).resolve().parent.parent / "skills" / "compass" / "scripts" / "estc_stop.py"
GOAL = "온보딩을 만든다"
EDIT = {"type": "tool_use", "name": "Edit", "input": {}}
GATE = {"type": "tool_use", "name": "Bash", "input": {"command": "python3 -I x/estc.py gate --prompt -"}}


class TestStop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.project = self.dir / "p"
        (self.project / ".compass").mkdir(parents=True)
        (self.project / ".compass" / "session.json").write_text(json.dumps({"true_north": GOAL}), encoding="utf-8")
        self.reply("- 대상: 가입 화면\n된 일: 빈 화면 수정")

    def reply(self, text, code=0):
        exe = self.dir / "claude"
        exe.write_text(f"#!{sys.executable}\nimport sys, pathlib, json\n"
                       f"pathlib.Path({str(self.dir / 'sent')!r}).write_text(sys.stdin.read(), encoding='utf-8')\n"
                       f"print(json.dumps({{'result': {text!r}, 'is_error': {bool(code)}}}))\nsys.exit({code})\n", encoding="utf-8")
        exe.chmod(0o755)

    def run_stop(self, request="가입 화면을 고쳐줘", tools=(EDIT,), answer="고쳤습니다", session="", **env):
        log = self.dir / "t.jsonl"
        log.write_text("\n".join(json.dumps(x) for x in (
            {"type": "user", "message": {"content": request}},
            {"type": "assistant", "message": {"content": list(tools) or [{"type": "text", "text": answer}]}})), encoding="utf-8")
        base = {k: v for k, v in os.environ.items() if not k.startswith(("COMPASS_", "ESTC_", "CLAUDE_"))}
        r = subprocess.run([sys.executable, "-I", str(STOP)], capture_output=True, text=True,
                           input=json.dumps({"cwd": str(self.project), "transcript_path": str(log), "last_assistant_message": answer, "session_id": session}),
                           env={**base, "HOME": str(self.dir), "PATH": f"{self.dir}:/usr/bin:/bin",
                                **(env or {"CLAUDE_PLUGIN_OPTION_WORK_SUMMARY": "true"})})
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        path = self.project / ".compass" / (f"sessions/{session}" if session else "") / "work.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def test_off_by_default(self):
        self.assertIsNone(self.run_stop(X="1"))
        self.assertIsNone(self.run_stop(CLAUDE_PLUGIN_OPTION_WORK_SUMMARY="true", COMPASS_HOOK="off"))
        self.assertIsNone(self.run_stop(CLAUDE_PLUGIN_OPTION_WORK_SUMMARY="true", COMPASS_WORK="off"))
        self.assertFalse((self.dir / "sent").exists())

    def test_saves_summary_and_masks_secrets(self):
        work = self.run_stop(answer="고쳤습니다 password=hunter2hunter2")
        self.assertEqual((work["goal"], work["summary"]), (GOAL, "- 대상: 가입 화면\n- 된 일: 빈 화면 수정"))
        self.assertNotIn("hunter2", (self.dir / "sent").read_text(encoding="utf-8"))

    def test_goal_commands_and_checks_are_not_work(self):
        tag = "<command-message>compass:{0}</command-message>\n<command-name>/compass:{0}</command-name>"
        for request in (tag.format("goal"), tag.format("status"), "/compass:goal 새 목표"):
            self.assertIsNone(self.run_stop(request), request)
        self.assertIsNone(self.run_stop(tag.format("check"), tools=(GATE,)))
        self.assertIsNotNone(self.run_stop(tag.format("check"), tools=(GATE, EDIT)))  # 검증을 통과해 이어서 한 작업
        self.assertIsNotNone(self.run_stop("status 화면의 빈 상태를 고쳐줘"))  # 명령이 아닌 평범한 요청

    def test_subfolder_saves_to_the_parent_goal(self):
        root, self.project = self.project, self.project / "repo"
        self.project.mkdir()
        self.assertIsNone(self.run_stop())
        self.assertTrue((root / ".compass" / "work.json").exists())

    def test_each_session_keeps_its_own_summary(self):
        self.assertIsNone(self.run_stop(session="a"))  # 다른 세션의 목표로 정리하지 않는다
        self.assertFalse((self.dir / "sent").exists())
        folder = self.project / ".compass" / "sessions" / "a"
        folder.mkdir(parents=True)
        (folder / "session.json").write_text(json.dumps({"true_north": "목표 가"}), encoding="utf-8")
        self.assertEqual(self.run_stop(session="a")["goal"], "목표 가")
        self.assertFalse((self.project / ".compass" / "work.json").exists())
        self.reply("사용 한도 초과", 1)
        self.run_stop(session="a")
        self.assertTrue((folder / "work_error.json").exists())

    def test_damaged_goal_is_left_alone(self):
        path = self.project / ".compass" / "session.json"
        path.write_text("{", encoding="utf-8")
        self.reply("{}")
        self.run_stop()
        self.assertFalse((self.dir / "sent").exists())
        self.assertEqual(path.read_text(encoding="utf-8"), "{")

    def test_small_talk_is_skipped(self):
        self.assertIsNone(self.run_stop("이건 왜 그래?", tools=()))

    def test_failure_keeps_old_summary_and_is_recorded(self):
        old = self.run_stop()
        self.reply("사용 한도 초과", 1)
        self.assertEqual(self.run_stop(), old)
        self.assertIn("한도", json.loads((self.project / ".compass" / "work_error.json").read_text(encoding="utf-8"))["cause"])


if __name__ == "__main__":
    unittest.main()
