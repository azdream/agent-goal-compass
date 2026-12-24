"""옛 이름(ESTC_*, .estc, ~/.config/estc)을 쓰던 설정이 그대로 동작하고, 기록이 두 폴더로 나뉘지 않는지 본다. 네트워크를 쓰지 않는다."""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "skills" / "compass" / "scripts"
KEY = "test-key-value"


class TestNames(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name).resolve() / "home"
        self.project = self.home / "p"
        self.project.mkdir(parents=True)
        self.new, self.old = self.project / ".compass", self.project / ".estc"

    def run_cli(self, *args, script="estc.py", stdin="", cwd=None, **env):
        base = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "ko_KR.UTF-8"}
        head = [sys.executable, "-I", str(SCRIPTS / script)] + (["--project", str(self.project)] if script == "estc.py" else [])
        r = subprocess.run([*head, *args], input=stdin, capture_output=True, text=True, env={**base, **env}, cwd=cwd or self.project)
        self.assertNotIn("Traceback", r.stderr)
        return r.returncode, r.stdout + r.stderr

    def put(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def goal(self, folder):
        return json.loads((folder / "session.json").read_text(encoding="utf-8"))["true_north"]

    def test_new_project_uses_the_new_folder(self):
        self.run_cli("config", "set", "lang", "ko")
        self.run_cli("intent", "새 목표", "--image")
        self.assertEqual(self.goal(self.new), "새 목표")
        self.assertTrue((self.new / "config.json").is_file() and (self.new / "goal.html").is_file())
        self.assertFalse(self.old.exists())

    def test_old_project_stays_in_one_folder(self):
        self.put(self.old / "session.json", {"true_north": "옛 목표", "history": []})
        self.put(self.old / "config.json", {"direction_min": 0.9})
        out = self.run_cli("status")[1]
        self.assertIn("옛 목표", out)
        self.assertIn("0.9", out)
        for args in (("setup",), ("config", "set", "score_min", "0.7"), ("intent", "바꾼 목표", "--image")):
            self.run_cli(*args)
        self.assertEqual(self.goal(self.old), "바꾼 목표")
        self.assertEqual(json.loads((self.old / "config.json").read_text()), {"direction_min": 0.9, "score_min": 0.7})
        self.assertFalse(self.new.exists(), "기록이 두 폴더로 나뉘었다")

    def test_foreign_compass_folder_does_not_hide_the_old_goal(self):
        self.put(self.old / "session.json", {"true_north": "옛 목표", "history": []})
        self.put(self.new / "config.json", {"other": "tool"})
        self.put(self.new / ".gitignore", "*\n")
        self.assertIn("옛 목표", self.run_cli("status")[1])

    def test_new_goal_wins_when_an_old_version_adds_a_folder(self):
        self.run_cli("intent", "새 목표")
        self.put(self.old / "session.json", {"true_north": "옛 버전이 쓴 목표", "history": []})
        out = self.run_cli("status")[1]
        self.assertIn("새 목표", out)
        self.assertNotIn("옛 버전이 쓴 목표", out)

    def test_empty_old_folder_does_not_hide_new_settings(self):
        self.run_cli("config", "set", "score_min", "0.7")
        self.put(self.new / ".gitignore", "# Compass\n*\n!config.json\n")  # 사용자가 고쳐도 알아본다
        self.put(self.old / ".gitignore", "*\n")  # 열려 있던 옛 버전이 setup만 실행한 상태
        self.assertIn("0.7", self.run_cli("status")[1])
        self.put(self.old / "session.json", {"true_north": "옛 버전이 쓴 목표", "history": []})
        self.run_cli("intent", "새 목표")
        self.assertEqual(self.goal(self.new), "새 목표")
        self.assertIn("0.7", self.run_cli("status")[1])

    def test_first_check_without_a_goal_does_not_crash(self):
        code, out = self.run_cli("gate", "--prompt", "버튼을 추가해줘", "--image")
        self.assertEqual(code, 4)
        self.assertIn("True North", out)
        self.assertTrue((self.new / "rudder.html").is_file())

    def test_renaming_the_folder_is_enough_to_move(self):
        self.put(self.old / "session.json", {"true_north": "옛 목표", "history": []})
        self.old.rename(self.new)
        self.assertIn("옛 목표", self.run_cli("status")[1])

    def test_goal_in_a_parent_is_found_across_names(self):
        self.put(self.home / "p" / ".estc" / "session.json", {"true_north": "상위 목표", "history": []})
        sub = self.project / "sub"
        sub.mkdir()
        r = subprocess.run([sys.executable, "-I", str(SCRIPTS / "estc.py"), "status"], capture_output=True, text=True, cwd=sub,
                           env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"})
        self.assertIn("상위 목표", r.stdout)

    def test_env_new_name_first_then_old(self):
        self.assertIn("환경변수 ESTC_JUDGE", self.run_cli("status", ESTC_JUDGE="wrong")[1])
        self.assertIn("환경변수 COMPASS_JUDGE", self.run_cli("status", COMPASS_JUDGE="wrong", ESTC_JUDGE="claude")[1])
        self.assertNotIn("wrong", self.run_cli("status", COMPASS_JUDGE="claude", ESTC_JUDGE="wrong")[1])
        self.assertIn("Judge", self.run_cli("status", COMPASS_LANG="", ESTC_LANG="en")[1])

    def test_config_shows_the_name_in_use(self):
        out = self.run_cli("config", "show", ESTC_SCORE_MIN="0.2")[1]
        self.assertIn("환경변수 ESTC_SCORE_MIN", out)
        self.assertNotIn("COMPASS_SCORE_MIN", out)

    def test_key_file_old_env_and_shared_files(self):
        key = self.home / "k"
        self.put(key, KEY)
        out = self.run_cli("status", ESTC_KEY_FILE=str(key))[1]
        self.assertIn(str(key), out)
        self.assertNotIn(KEY, out)
        old, new = self.home / ".config" / "estc", self.home / ".config" / "compass"
        self.put(old / "key", KEY)
        self.put(old / "config.json", {"lang": "en"})
        self.assertIn(str(old / "key"), self.run_cli("status")[1])
        self.put(new / "key", KEY)  # 키만 새 위치에 두어도 옛 공용 설정을 잃지 않는다
        out = self.run_cli("status")[1]
        self.assertIn(str(new / "key"), out)
        self.assertIn("Judge", out)
        self.run_cli("config", "set", "judge", "jev", "--global")
        self.assertEqual(json.loads((old / "config.json").read_text()), {"lang": "en", "judge": "jev"})
        self.assertFalse((new / "config.json").exists())

    def test_both_state_folders_are_refused_as_context(self):
        for folder in (".estc", ".compass", "sub/.compass", ".Estc", ".COMPASS"):
            self.put(self.project / folder / "session.json", {"true_north": "목표", "history": []})
            self.assertEqual(self.run_cli("source", "add", f"{folder}/session.json")[0], 1)

    def test_hook_switch_reads_both_names(self):
        data = json.dumps({"prompt": "이 화면에 필터를 추가해줘 부탁해", "cwd": str(self.project), "session_id": "s1"})
        run = lambda sid, **env: self.run_cli(script="estc_hook.py", stdin=data.replace("s1", sid), **env)[1]
        self.assertIn("True North", run("a", ESTC_HOOK="on"))
        self.assertIn("True North", run("b", COMPASS_HOOK="on"))
        self.assertEqual(run("c", COMPASS_HOOK="off", ESTC_HOOK="on"), "")
        self.assertEqual(run("d", ESTC_HOOK="off", CLAUDE_PLUGIN_OPTION_AUTO_CHECK="true"), "")

    def test_judge_child_turns_hooks_off_under_both_names(self):
        self.run_cli("intent", "목표")
        exe = self.home / "bin" / "claude"
        self.put(exe, f"#!{sys.executable}\nimport os,sys\nopen({str(self.home / 'seen')!r},'w').write(os.getenv('COMPASS_HOOK','')+os.getenv('ESTC_HOOK',''))\nsys.exit(1)\n")
        exe.chmod(0o755)
        self.run_cli("gate", "--prompt", "버튼을 추가해줘", PATH=f"{exe.parent}:/usr/bin:/bin", COMPASS_HOOK="on")
        self.assertEqual((self.home / "seen").read_text(), "offoff")


if __name__ == "__main__":
    unittest.main()
