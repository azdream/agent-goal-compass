"""Offline tests for skills/compass/scripts/estc.py. http_request is stubbed; no network, no real key."""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shlex
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "skills" / "compass" / "scripts" / "estc.py"
spec = importlib.util.spec_from_file_location("estc", SCRIPT)
estc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(estc)

KEY = "sk-test-SECRET-1234567890"
LEVELS = {"0": "a", "1": "b", "2": "c", "3": "d", "4": "e"}
GOAL = "guide-maker: 작업 내용에서 대본을 생성하는 도구를 만든다"


def answers(direction, score, reason):
    return json.dumps({"model": "jev-1", "answers": {
        "on_course": {"type": "noul", "noul": direction},
        "alignment": {"type": "score", "score": score, "confidence": 0.9, "legend": LEVELS, "probabilities": {}},
        "reason": {"type": "choice", "choice": reason, "confidence": 0.8, "probabilities": {}},
    }})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.project = pathlib.Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"JEV_API_KEY": KEY, "COMPASS_LANG": "ko"}, clear=False)
        self.env.start()
        self.home = mock.patch.object(estc, "DEFAULT_KEY_FILE", self.project / "no-key")
        self.home.start()
        self.shared = mock.patch.object(estc, "GLOBAL_CONFIG", self.project / "home" / ".config" / "estc" / "config.json")
        self.shared.start()
        self.claude = mock.patch.object(estc, "find_claude", return_value=None)  # 실제 claude를 부르지 않는다
        self.claude.start()
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)  # 테스트를 돌리는 세션의 ID가 섞이지 않게 한다
        for k in ("COMPASS_JUDGE", "COMPASS_CLAUDE_MODEL", "COMPASS_KEY_FILE", "COMPASS_DIRECTION_MIN", "COMPASS_SCORE_MIN", "JEV_MODEL"):
            os.environ.pop(k, None)
            os.environ.pop(k.replace("COMPASS_", "ESTC_"), None)
        self.sent = {}

    def tearDown(self):
        self.claude.stop()
        self.shared.stop()
        self.home.stop()
        self.env.stop()
        self.tmp.cleanup()

    def stub(self, resp):
        def fake(method, url, key, body=None, timeout=10):
            self.sent.update(method=method, url=url, key=key, body=body, timeout=timeout)
            if isinstance(resp, Exception):
                raise resp
            return resp
        return mock.patch.object(estc, "http_request", fake)

    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = estc.main(["--project", str(self.project), *argv])
        return code, out.getvalue()

    def intent(self):
        return self.run_cli("intent", GOAL)

    def gate(self, resp, *extra, prompt="script.md 장면 형식 검증기를 만들어줘"):
        self.intent()
        with self.stub(resp):
            return self.run_cli("gate", "--prompt", prompt, *extra)


class TestDecision(Base):
    def test_pass(self):
        code, out = self.gate((200, answers(0.9, 3.8, "on_track")))
        self.assertEqual(code, 0)
        self.assertIn("✅ 방향 맞음", out)
        self.assertIn("방향 0.90", out)
        self.assertIn("부합도 0.95", out)  # 3.8 / 4

    def test_drift(self):
        code, out = self.gate((200, answers(0.05, 0.1, "off_goal")))
        self.assertEqual(code, 2)
        self.assertIn("🚨 방향 이탈(목표 무관)", out)
        self.assertIn("보완:", out)

    def test_clarify_on_ambiguous_even_if_numbers_high(self):
        code, out = self.gate((200, answers(0.8, 3.2, "ambiguous")))
        self.assertEqual(code, 3)
        self.assertIn("❓ 방향 확인 필요(요청 모호)", out)

    def test_clarify_on_scope_creep(self):
        code, out = self.gate((200, answers(0.7, 3.0, "scope_creep")))
        self.assertEqual(code, 3)

    def test_clarify_when_signals_conflict(self):
        # 수치는 실패인데 choice는 on_track -> 경계, 되묻는다
        code, out = self.gate((200, answers(0.2, 1.0, "on_track")))
        self.assertEqual(code, 3)
        self.assertIn("경계", out)

    def test_clarify_when_fail_reason_but_numbers_ok(self):
        code, out = self.gate((200, answers(0.9, 3.8, "off_goal")))
        self.assertEqual(code, 3)

    def test_threshold_override_via_env(self):
        os.environ["COMPASS_DIRECTION_MIN"] = "0.95"
        code, _ = self.gate((200, answers(0.9, 3.8, "on_track")))
        self.assertEqual(code, 3)

    def test_score_clamped(self):
        _, out = self.gate((200, answers(1.4, 9.0, "on_track")))
        self.assertIn("방향 1.00", out)


class TestRequest(Base):
    def test_request_shape(self):
        self.gate((200, answers(0.9, 3.8, "on_track")), "--context", "ingest.py 작성 완료")
        body = self.sent["body"]
        self.assertEqual(sorted(body["questions"]), ["alignment", "on_course", "reason"])
        self.assertEqual(body["questions"]["on_course"]["type"], "noul")
        self.assertEqual(body["questions"]["alignment"]["type"], "score")
        self.assertEqual(len(body["questions"]["alignment"]["criteria"]), 5)
        self.assertEqual(body["questions"]["reason"]["type"], "choice")
        self.assertEqual(body["state"]["session_intent"], GOAL)
        self.assertIn("ingest.py 작성 완료", body["state"]["work_context"])
        self.assertEqual(self.sent["key"], KEY)
        self.assertNotIn(KEY, json.dumps(body))

    def test_context_uses_only_passed_history(self):
        self.gate((200, answers(0.9, 3.8, "on_track")), prompt="첫번째 통과 요청")
        with self.stub((200, answers(0.05, 0.1, "off_goal"))):
            self.run_cli("gate", "--prompt", "점심 추천해줘")
        with self.stub((200, answers(0.9, 3.8, "on_track"))):
            self.run_cli("gate", "--prompt", "세번째 요청")
        ctx = self.sent["body"]["state"]["work_context"]
        self.assertIn("첫번째 통과 요청", ctx)
        self.assertNotIn("점심", ctx)

    def test_context_file_and_stdin(self):
        f = self.project / "ctx.txt"
        f.write_text("추출된 작업 스크립트 요약", encoding="utf-8")
        self.intent()
        with self.stub((200, answers(0.9, 3.8, "on_track"))), mock.patch("sys.stdin", io.StringIO("stdin 요청")):
            self.run_cli("gate", "--prompt", "-", "--context-file", str(f))
        self.assertIn("추출된 작업 스크립트 요약", self.sent["body"]["state"]["work_context"])
        self.assertEqual(self.sent["body"]["state"]["user_prompt"], "stdin 요청")


class TestUnverified(Base):
    def test_no_key_is_disabled_and_makes_no_call(self):
        os.environ.pop("JEV_API_KEY")
        with mock.patch.object(estc, "load_key", return_value=(None, None)):
            code, out = self.gate((200, "{}"))
        self.assertEqual(code, 4)
        self.assertIn("⚠ Compass 비활성", out)
        self.assertIn("키 없음", out)
        self.assertEqual(self.sent, {})

    def test_no_goal(self):
        with self.stub((200, "{}")):
            code, out = self.run_cli("gate", "--prompt", "아무거나")
        self.assertEqual(code, 4)
        self.assertIn("True North 미설정", out)
        self.assertEqual(self.sent, {})

    def test_http_422(self):
        body = json.dumps({"detail": [{"loc": ["body", "questions"], "msg": "Field required"}]})
        code, out = self.gate((422, body), "--json")
        r = json.loads(out)
        self.assertEqual(code, 4)
        self.assertFalse(r["verified"])
        self.assertIn("422", r["warning"])
        self.assertIn("Field required", r["warning"])
        self.assertEqual(r["next_action"], "ask_user")

    def test_old_format_is_not_defaulted(self):
        old = json.dumps({"answers": {"on_course": {"probability": 0.9}}})
        code, out = self.gate((200, old))
        self.assertEqual(code, 4)
        self.assertIn("응답 형식 불일치", out)

    def test_unknown_choice_value(self):
        code, out = self.gate((200, answers(0.9, 3.8, "something_else")))
        self.assertEqual(code, 4)

    def test_transport_error(self):
        code, out = self.gate(estc.TransportError("curl 종료 코드 60: SSL certificate problem"))
        self.assertEqual(code, 4)
        self.assertIn("Jev 연결 실패", out)

    def test_no_key_next_action_is_warning_only(self):
        with mock.patch.object(estc, "load_key", return_value=(None, None)):
            _, out = self.gate((200, "{}"), "--json")
        self.assertEqual(json.loads(out)["next_action"], "proceed_with_warning")


class TestClaudeJudge(Base):
    def setUp(self):
        super().setUp()
        self.log = self.project / "call.json"
        self.fake = self.project / "claude"
        self.reply({"result": "on_track"})
        self.found = mock.patch.object(estc, "find_claude", return_value=str(self.fake))
        self.found.start()

    def tearDown(self):
        self.found.stop()
        super().tearDown()

    def reply(self, body, code=0):
        self.fake.write_text("#!/usr/bin/env python3\nimport json,os,sys\n"
                             f"json.dump({{'argv': sys.argv[1:], 'stdin': sys.stdin.read(), 'hook': os.getenv('COMPASS_HOOK'), 'cwd': os.listdir('.')}}, open({str(self.log)!r}, 'w'))\n"
                             f"print({json.dumps(body)!r})\nsys.exit({code})\n", encoding="utf-8")
        self.fake.chmod(0o755)

    def no_key(self):
        return mock.patch.object(estc, "load_key", return_value=(None, None))

    def call(self):
        return json.loads(self.log.read_text())

    def test_no_key_uses_haiku_without_jev(self):
        with self.no_key():
            code, out = self.gate((200, "{}"))
        self.assertEqual(code, 0)
        self.assertIn("✅ 방향 맞음 | 판정 Claude haiku", out)
        self.assertEqual(self.sent, {})
        c = self.call()
        self.assertEqual(c["argv"][c["argv"].index("--model") + 1], "haiku")
        self.assertEqual(c["argv"][c["argv"].index("--tools") + 1], "")
        self.assertIn("--safe-mode", c["argv"])
        self.assertEqual((c["hook"], c["cwd"]), ("off", []))
        self.assertIn("script.md", c["stdin"])
        self.assertNotIn("script.md 장면", " ".join(c["argv"]))

    def test_reason_maps_to_exit_code(self):
        for reason, want in (("ambiguous", 3), ("scope_creep", 3), ("off_goal", 2), ("conflicts_goal", 2)):
            self.reply({"result": f"`{reason}`\n"})
            with self.no_key():
                code, out = self.gate((200, "{}"), "--image")
            self.assertEqual(code, want, reason)
            self.assertIn("보완:", out)

    def test_key_uses_jev_and_failure_does_not_fall_back(self):
        code, _ = self.gate((200, answers(0.9, 3.8, "on_track")))
        self.assertEqual(code, 0)
        code, out = self.gate((500, "{}"))
        self.assertEqual(code, 4)
        self.assertIn("Jev API HTTP 500", out)
        self.assertFalse(self.log.exists())

    def test_judge_claude_overrides_key(self):
        os.environ["COMPASS_JUDGE"] = "claude"
        code, out = self.gate((200, "{}"))
        self.assertEqual((code, self.sent), (0, {}))

    def test_model_precedence(self):
        self.run_cli("config", "set", "claude_model", "sonnet", "--global")
        self.assertEqual(estc.load_config(self.project)["claude_model"], "sonnet")
        self.run_cli("config", "set", "claude_model", "claude-opus-5-6")
        self.assertEqual(estc.load_config(self.project)["claude_model"], "claude-opus-5-6")
        os.environ["COMPASS_CLAUDE_MODEL"] = "haiku"
        self.assertEqual(estc.load_config(self.project)["claude_model"], "haiku")
        os.environ.pop("COMPASS_CLAUDE_MODEL")
        self.run_cli("config", "reset", "claude_model")
        self.assertEqual(estc.load_config(self.project)["claude_model"], "sonnet")
        self.assertTrue(estc.load_config(self.project)["calibrated"])

    def test_bad_values_are_rejected(self):
        for argv in (("judge", "gpt"), ("claude_model", "--dangerously-skip-permissions"), ("claude_model", "a b"), ("judge",)):
            code, _ = self.run_cli("config", "set", *(argv if argv[-1] != "--dangerously-skip-permissions" else (argv[0], "--", argv[1])))
            self.assertEqual(code, 1, argv)
        os.environ["COMPASS_CLAUDE_MODEL"] = "--dangerously-skip-permissions"
        code, out = self.gate((200, "{}"))
        self.assertEqual(code, 1)
        self.assertFalse(self.log.exists())
        os.environ.pop("COMPASS_CLAUDE_MODEL")
        self.assertEqual(self.run_cli("config", "set", "direction", "0.7", "--global")[0], 1)

    def test_failures_are_unverified(self):
        for body, code in (({"result": "잘 모르겠습니다"}, 0), ({"result": "on_track", "is_error": True}, 0), ({"result": "on_track"}, 1), ("x", 0)):
            self.reply(body, code)
            with self.no_key():
                got, out = self.gate((200, "{}"), "--json")
            self.assertEqual(got, 4, body)
            self.assertEqual(json.loads(out)["next_action"], "ask_user")
            self.assertEqual(estc.load_session(self.project)["history"][-1]["judge"], "claude")

    def test_timeout_is_unverified(self):
        with self.no_key(), mock.patch.object(estc.subprocess, "run", side_effect=subprocess.TimeoutExpired("claude", 1)):
            code, out = self.gate((200, "{}"))
        self.assertEqual(code, 4)
        self.assertIn("응답하지 않음", out)

    def test_status_doctor_label_after_claude(self):
        with self.no_key():
            self.gate((200, "{}"))
            self.assertIn("Claude haiku", self.run_cli("status")[1])
            code, out = self.run_cli("doctor")
            self.assertEqual(code, 0)
            self.assertIn("사용 가능", out)
            for argv in (("label", "ok"), ("label", "list"), ("label", "stats"), ("label", "suggest"), ("setup",)):
                self.assertEqual(self.run_cli(*argv)[0], 0, argv)


class TestKeyHandling(Base):
    def test_key_never_printed(self):
        for resp in ((200, answers(0.9, 3.8, "on_track")), (422, "{}"), (200, "garbage")):
            _, out = self.gate(resp, "--json", "--image")
            self.assertNotIn(KEY, out)
        self.assertNotIn(KEY, (self.project / ".compass" / "session.json").read_text(encoding="utf-8"))
        self.assertNotIn(KEY, (self.project / ".compass" / "rudder.svg").read_text(encoding="utf-8"))

    def test_key_from_env_file_with_perms(self):
        os.environ.pop("JEV_API_KEY")
        f = self.project / ".env.jev"
        f.write_text(KEY + "\n", encoding="utf-8")
        f.chmod(0o600)
        key, source = estc.load_key(self.project)
        self.assertEqual(key, KEY)
        self.assertEqual(pathlib.Path(source).resolve(), f.resolve())

    def test_key_file_prefixed_and_placeholder(self):
        os.environ.pop("JEV_API_KEY")
        f = self.project / ".env.jev"
        f.write_text(f"JEV_API_KEY={KEY}\n", encoding="utf-8")
        self.assertEqual(estc.load_key(self.project)[0], KEY)
        f.write_text("JEV_API_KEY=your_actual_jev_api_key\n", encoding="utf-8")
        os.environ["COMPASS_KEY_FILE"] = str(f)
        self.assertIsNone(estc.load_key(self.project)[0])

    def test_curl_receives_key_via_0600_header_file_only(self):
        seen = {}

        def fake_run(cmd, input=None, capture_output=None, text=None):
            hdr = cmd[cmd.index("-H") + 1].lstrip("@")
            seen["cmd"] = cmd
            seen["hdr"] = hdr
            seen["mode"] = stat.S_IMODE(os.stat(hdr).st_mode)
            seen["content"] = pathlib.Path(hdr).read_text()
            return subprocess.CompletedProcess(cmd, 0, stdout='{"ok":1}\n200', stderr="")

        with mock.patch.object(estc.subprocess, "run", fake_run):
            code, text = estc.http_request("POST", "https://x/y", KEY, {"a": 1}, 5)
        self.assertEqual((code, text), (200, '{"ok":1}'))
        self.assertNotIn(KEY, " ".join(seen["cmd"]))
        self.assertEqual(seen["mode"], 0o600)
        self.assertIn(KEY, seen["content"])
        self.assertFalse(os.path.exists(seen["hdr"]), "헤더 파일이 삭제되지 않음")

    def test_curl_failure_redacts_key_and_cleans_up(self):
        seen = {}

        def fake_run(cmd, input=None, capture_output=None, text=None):
            seen["hdr"] = cmd[cmd.index("-H") + 1].lstrip("@")
            return subprocess.CompletedProcess(cmd, 60, stdout="", stderr=f"SSL problem near {KEY}")

        with mock.patch.object(estc.subprocess, "run", fake_run):
            with self.assertRaises(estc.TransportError) as cm:
                estc.http_request("GET", "https://x/y", KEY)
        self.assertNotIn(KEY, str(cm.exception))
        self.assertFalse(os.path.exists(seen["hdr"]))

    def test_no_tls_weakening_flags(self):
        src = SCRIPT.read_text(encoding="utf-8")
        for bad in ("--insecure", '"-k"', "verify=False", "CERT_NONE", "_create_unverified_context"):
            self.assertNotIn(bad, src)


class TestSession(Base):
    def test_intent_persists_and_status(self):
        code, out = self.intent()
        self.assertEqual(code, 0)
        data = json.loads((self.project / ".compass" / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(data["true_north"], GOAL)
        mode = stat.S_IMODE(os.stat(self.project / ".compass" / "session.json").st_mode)
        self.assertEqual(mode, 0o600)
        self.assertEqual((self.project / ".compass" / ".gitignore").read_text(), "# Compass\n*\n")
        _, out = self.run_cli("status")
        self.assertIn(GOAL, out)
        self.assertIn("보정됨", out)
        self.assertNotIn("미보정", out)

    def test_history_capped(self):
        self.intent()
        with self.stub((200, answers(0.9, 3.8, "on_track"))):
            for i in range(25):
                self.run_cli("gate", "--prompt", f"요청 {i}")
        data = json.loads((self.project / ".compass" / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(len(data["history"]), 20)

    def test_setup_prints_guidance_without_key_value(self):
        os.environ.pop("JEV_API_KEY")
        with mock.patch.object(estc, "load_key", return_value=(None, None)):
            code, out = self.run_cli("setup")
        self.assertEqual(code, 0)
        self.assertIn(".env.jev", out)
        self.assertIn("채팅에 붙여넣지", out)


class TestParentGoal(Base):
    def setUp(self):
        super().setUp()
        self.intent()
        self.root, self.sub = self.project.resolve(), self.project.resolve() / "repo"
        self.sub.mkdir()

    def run_in(self, *argv):
        out = io.StringIO()
        with mock.patch.object(estc.os, "getcwd", return_value=str(self.sub)), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            code = estc.main(list(argv))
        return code, out.getvalue()

    def test_gate_and_status_use_the_parent(self):
        (self.sub / "script.md").write_text("# 대본\n", encoding="utf-8")
        with self.stub((200, answers(0.9, 4, "none"))):
            _, out = self.run_in("gate", "--prompt", "장면 형식 검증기를 만들어줘", "--context-from", "script.md")
        self.assertIn(f"목표 위치: 상위 폴더 {self.root}", out)
        self.assertIn("repo/script.md", out)
        self.assertEqual(len(estc.load_session(self.root)["history"]), 1)
        self.assertFalse((self.sub / ".compass").exists())
        self.assertIn(GOAL, self.run_in("status")[1])

    def test_intent_stays_here_and_says_so(self):
        _, out = self.run_in("intent", "하위 목표")
        self.assertIn(f"상위 폴더({self.root})의 목표는 그대로", out)
        self.assertEqual((estc.load_session(self.root)["true_north"], estc.load_session(self.sub)["true_north"]), (GOAL, "하위 목표"))
        self.assertNotIn("상위 폴더", self.run_in("status")[1])

    def test_explicit_project_is_exact(self):
        self.assertIn("(미설정)", self.run_in("--project", str(self.sub), "status")[1])

    def test_hook_finds_the_same_folder(self):
        spec = importlib.util.spec_from_file_location("estc_hook", SCRIPT.with_name("estc_hook.py"))
        hook = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hook)
        for d in (self.root, self.sub, self.root.parent):
            self.assertEqual(hook.find_root(d, ""), estc.find_root(d))


class TestDoctor(Base):
    def test_doctor_ok(self):
        body = json.dumps({"models": [{"name": "jev-latest"}, {"name": "jev-preview"}]})
        with self.stub((200, body)):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 0)
        self.assertIn("jev-latest", out)
        self.assertNotIn("목록에 없습니다", out)
        self.assertEqual(self.sent["method"], "GET")
        self.assertTrue(self.sent["url"].endswith("/v1/models"))
        self.assertIn("키 유효", out)
        self.assertNotIn(KEY, out)

    def test_doctor_invalid_key(self):
        with self.stub((401, "{}")):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 4)
        self.assertIn("키 검증 실패", out)
        self.assertIn("Compass 비활성", out)
        self.assertNotIn(KEY, out)

    def test_doctor_unexpected_models_shape_is_not_ok(self):
        with self.stub((200, json.dumps({"data": []}))):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 4)
        self.assertIn("키 검증 실패", out)

    def test_doctor_no_key_makes_no_call(self):
        with mock.patch.object(estc, "load_key", return_value=(None, None)), self.stub((200, "{}")):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 4)
        self.assertEqual(self.sent, {})
        self.assertIn("Compass 비활성", out)


class TestConfig(Base):
    def cfg_file(self):
        return self.project / ".compass" / "config.json"

    def test_show_defaults(self):
        code, out = self.run_cli("config")
        self.assertEqual(code, 0)
        self.assertIn("0.75", out)
        self.assertIn("0.6", out)
        self.assertIn("기본값", out)
        self.assertIn("보정됨", out)
        self.assertFalse(self.cfg_file().exists())

    def test_set_persists_with_private_mode_and_changes_decision(self):
        # 방향 0.72는 기본값(0.75)에서는 CLARIFY, 0.7로 낮추면 PASS
        resp = (200, answers(0.72, 3.8, "on_track"))
        code, _ = self.gate(resp)
        self.assertEqual(code, 3)
        code, out = self.run_cli("config", "set", "direction_min", "0.7")
        self.assertEqual(code, 0)
        self.assertIn("프로젝트 설정", out)
        self.assertIn("사용자 조정", out)
        self.assertEqual(json.loads(self.cfg_file().read_text())["direction_min"], 0.7)
        self.assertEqual(stat.S_IMODE(os.stat(self.cfg_file()).st_mode), 0o600)
        with self.stub(resp):
            code, out = self.run_cli("gate", "--prompt", "아무 요청", "--json")
        self.assertEqual(code, 0)
        r = json.loads(out)
        self.assertFalse(r["thresholds"]["calibrated"])
        self.assertEqual(r["thresholds"]["direction_min"], 0.7)

    def test_status_and_doctor_show_adjusted_note(self):
        self.run_cli("config", "set", "score", "0.5")
        _, out = self.run_cli("status")
        self.assertIn("사용자 조정", out)
        self.assertNotIn("보정됨", out)

    def test_alias_and_other_keys_preserved(self):
        self.cfg_file().parent.mkdir(mode=0o700)
        self.cfg_file().write_text(json.dumps({"timeout": 5}), encoding="utf-8")
        self.run_cli("config", "set", "score", "0.55")
        data = json.loads(self.cfg_file().read_text())
        self.assertEqual(data, {"timeout": 5, "score_min": 0.55})

    def test_set_rejects_bad_values_and_keys(self):
        for value in ("abc", "1.5", "-0.1", "nan", "inf", ""):
            code, out = self.run_cli("config", "set", "direction_min", value)
            self.assertEqual(code, 1, value)
            self.assertFalse(self.cfg_file().exists(), value)
        code, out = self.run_cli("config", "set", "timeout", "0.5")  # 설정에 있어도 조정 대상이 아닌 항목
        self.assertEqual(code, 1)
        self.assertIn("조정할 수 있는 항목", out)
        code, _ = self.run_cli("config", "set", "direction_min")
        self.assertEqual(code, 1)

    def test_env_overrides_project_and_warns_on_set(self):
        self.run_cli("config", "set", "direction_min", "0.6")
        os.environ["COMPASS_DIRECTION_MIN"] = "0.9"
        _, out = self.run_cli("config")
        self.assertIn("환경변수 COMPASS_DIRECTION_MIN", out)
        self.assertIn("0.9", out)
        code, out = self.run_cli("config", "set", "direction_min", "0.65")
        self.assertIn("우선합니다", out)

    def test_invalid_env_value_is_an_error(self):
        os.environ["COMPASS_SCORE_MIN"] = "high"
        code, out = self.run_cli("config")
        self.assertEqual(code, 1)
        self.assertIn("설정 오류", out)

    def test_reset_restores_defaults_and_keeps_other_keys(self):
        self.cfg_file().parent.mkdir(mode=0o700)
        self.cfg_file().write_text(json.dumps({"timeout": 5, "direction_min": 0.5, "score_min": 0.4}), encoding="utf-8")
        code, out = self.run_cli("config", "reset", "score")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(self.cfg_file().read_text()), {"timeout": 5, "direction_min": 0.5})
        code, out = self.run_cli("config", "reset")
        self.assertEqual(json.loads(self.cfg_file().read_text()), {"timeout": 5})
        self.assertIn("보정됨", out)

    def test_reset_removes_empty_file(self):
        self.run_cli("config", "set", "direction", "0.6")
        self.run_cli("config", "reset")
        self.assertFalse(self.cfg_file().exists())

    def test_broken_config_stops_gate_without_calling_jev(self):
        self.intent()
        self.cfg_file().write_text("{not json", encoding="utf-8")
        with self.stub((200, answers(0.9, 3.8, "on_track"))):
            code, out = self.run_cli("gate", "--prompt", "요청")
        self.assertEqual(code, 1)
        self.assertIn("설정 오류", out)
        self.assertEqual(self.sent, {})

    def test_out_of_range_value_in_file_is_an_error(self):
        self.cfg_file().parent.mkdir(mode=0o700)
        self.cfg_file().write_text(json.dumps({"direction_min": 5}), encoding="utf-8")
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("0~1", out)

    def test_stored_calibrated_flag_is_ignored(self):
        self.cfg_file().parent.mkdir(mode=0o700)
        self.cfg_file().write_text(json.dumps({"calibrated": False}), encoding="utf-8")
        _, out = self.run_cli("config")
        self.assertIn("보정됨", out)


SAMPLE_SCRIPT = """# DemoDraw로 첫 다이어그램 만들기

<!--
사실 확인 (2026-10-25 example.com): 테마 7가지.
Link는 코드를 주소에 담아 복사하고 아무것도 저장하지 않습니다.
-->

## [intro]
이 가이드는 DemoDraw로 첫 다이어그램을 만드는 방법을 안내합니다. 2분이면 충분합니다.
**(screen ▶ 타이틀 카드)**

## [write]
편집기를 엽니다. 코드는 왼쪽에 씁니다. 미리보기는 바로 다시 그려집니다.
> 에이전트 메모: 이 줄은 낭독하지 않음
**(screen ▶ write.webp: 코드 창 강조 / 미리보기)**

## [theme]
Theme 메뉴를 엽니다. 테마는 7가지입니다.
**(screen ▶ 커서가 Theme 클릭)**
"""


class ScriptBase(Base):
    def put(self, rel, text):
        p = self.project / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def gate_ctx(self, *extra, prompt="theme 장면에 Paper 테마 예시도 넣어줘", resp=None):
        with self.stub(resp or (200, answers(0.9, 3.8, "on_track"))):
            code, out = self.run_cli("gate", "--prompt", prompt, "--json", *extra)
        return code, json.loads(out)

    def sent_context(self):
        return self.sent["body"]["state"].get("work_context", "")


class TestScriptParsing(unittest.TestCase):
    def test_parse_script_format(self):
        p = estc.parse_script(SAMPLE_SCRIPT)
        self.assertEqual(p["title"], "DemoDraw로 첫 다이어그램 만들기")
        self.assertIn("테마 7가지", p["brief"])
        self.assertEqual([s["id"] for s in p["scenes"]], ["intro", "write", "theme"])
        write = p["scenes"][1]
        self.assertIn("코드는 왼쪽에 씁니다", write["narration"])
        self.assertNotIn("에이전트 메모", write["narration"])  # '>' 줄은 낭독하지 않는다
        self.assertNotIn("screen", write["narration"])
        self.assertIn("write.webp", write["direction"])

    def test_first_sentences(self):
        self.assertEqual(estc.first_sentences("가나다입니다. 라마바입니다. 사아자입니다.", 2), "가나다입니다. 라마바입니다.")

    def test_mask_secrets(self):
        text = "api_key = sk-ABCDEFGHIJKLMNOPQRSTUV\npassword: hunter2hunter2\n비밀번호: abc12345\nAuthorization: Bearer abcdefghijklmnop12345\n" + "a" * 5 + " " + "f" * 40
        masked, n = estc.mask_secrets(text)
        for leak in ("ABCDEFGHIJKLMNOPQRSTUV", "hunter2hunter2", "abc12345", "abcdefghijklmnop12345", "f" * 40):
            self.assertNotIn(leak, masked)
        self.assertGreaterEqual(n, 5)
        self.assertEqual(estc.mask_secrets("평범한 문장입니다.")[1], 0)


class TestDigest(ScriptBase):
    def setUp(self):
        super().setUp()
        self.script = self.put("guides/first/script.md", SAMPLE_SCRIPT)
        self.intent()

    def test_auto_source_sent_as_context_and_first_seen_is_processed(self):
        code, r = self.gate_ctx()
        self.assertEqual(code, 0)
        ctx = self.sent_context()
        self.assertIn("[작업 스크립트] guides/first/script.md · 3장면 · 진행 중 0", ctx)
        self.assertIn("제목: DemoDraw로 첫 다이어그램 만들기", ctx)
        self.assertIn("브리프:", ctx)
        self.assertIn("처리됨: intro:", ctx)
        self.assertNotIn("진행 중(최근 변경)", ctx)
        self.assertEqual(r["context"]["origin"], "자동 탐색")
        self.assertEqual(r["context"]["sources"][0]["scenes"], 3)
        self.assertEqual(stat.S_IMODE(os.stat(self.project / ".compass" / "digest.json").st_mode), 0o600)

    def test_changed_scene_becomes_in_progress_then_processed_again(self):
        self.gate_ctx()
        self.script.write_text(SAMPLE_SCRIPT.replace("테마는 7가지입니다.", "테마는 7가지입니다. Paper는 종이 질감입니다."), encoding="utf-8")
        _, r = self.gate_ctx()
        ctx = self.sent_context()
        self.assertIn("진행 중 1", ctx)
        self.assertIn("진행 중(최근 변경):\n- theme:", ctx)
        self.assertIn("Paper는 종이 질감", ctx)
        self.assertIn("▶ 커서가 Theme 클릭", ctx)
        self.assertEqual(r["context"]["sources"][0]["in_progress"], 1)
        # 변경이 반영된 gate부터 세어 RECENT_GATES회 동안 진행 중이고, 그다음 gate에서 처리됨으로 돌아간다
        for _ in range(estc.RECENT_GATES):
            self.assertIn("진행 중 1", self.sent_context())
            self.gate_ctx()
        self.assertIn("진행 중 0", self.sent_context())
        self.assertIn("처리됨: intro:", self.sent_context())

    def test_new_scene_is_in_progress(self):
        self.gate_ctx()
        self.script.write_text(SAMPLE_SCRIPT + "\n## [export]\n그림으로 내보냅니다. SVG와 PNG를 씁니다.\n**(screen ▶ 내보내기 메뉴)**\n", encoding="utf-8")
        self.gate_ctx()
        ctx = self.sent_context()
        self.assertIn("4장면 · 진행 중 1", ctx)
        self.assertIn("- export: 그림으로 내보냅니다.", ctx)

    def test_budget_is_respected_for_large_script(self):
        scenes = "".join(f"\n## [scene-{i}]\n" + ("이 장면은 아주 긴 설명을 담고 있습니다. " * 30) + "\n**(screen ▶ " + "지시문 " * 40 + ")**\n"
                         for i in range(60))
        self.script.write_text("# 큰 가이드\n\n<!-- " + "브리프 내용 " * 200 + " -->\n" + scenes, encoding="utf-8")
        _, r = self.gate_ctx()
        digest = self.sent_context()
        self.assertLessEqual(len(digest), estc.DIGEST_BUDGET)
        self.assertIn("60장면", digest)
        self.assertLessEqual(r["context"]["chars"], estc.DIGEST_BUDGET)

    def test_secrets_in_script_are_masked_before_sending(self):
        self.script.write_text(SAMPLE_SCRIPT.replace("테마 7가지.", "테마 7가지. api_key = sk-ABCDEFGHIJKLMNOPQRSTUV password: hunter2hunter2"), encoding="utf-8")
        _, r = self.gate_ctx()
        sent = json.dumps(self.sent["body"], ensure_ascii=False)
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUV", sent)
        self.assertNotIn("hunter2hunter2", sent)
        self.assertGreaterEqual(r["context"]["masked"], 2)

    def test_secrets_in_manual_context_are_masked_too(self):
        _, r = self.gate_ctx("--context", "토큰: abcdef123456 로 호출했음")
        self.assertNotIn("abcdef123456", json.dumps(self.sent["body"], ensure_ascii=False))
        self.assertGreaterEqual(r["context"]["masked"], 1)

    def test_digest_ahead_of_manual_context_and_history(self):
        self.gate_ctx(prompt="첫 요청은 통과")
        self.gate_ctx("--context", "수동 요약입니다", prompt="둘째 요청")
        ctx = self.sent_context()
        self.assertLess(ctx.index("[작업 스크립트]"), ctx.index("[작업 요약]"))
        self.assertLess(ctx.index("[작업 요약]"), ctx.index("[방향이 맞았던 직전 요청]"))

    def test_generic_document_fallback(self):
        self.script.unlink()
        self.put("notes.md", "# 작업 메모\n\n## 할 일\n- 파서 작성\n\n## 결정\n임계값은 0.75로 한다.\n")
        _, r = self.gate_ctx("--context-from", "notes.md")
        ctx = self.sent_context()
        self.assertIn("[작업 문서] notes.md", ctx)
        self.assertIn("목차: 할 일; 결정", ctx)
        self.assertIn("임계값은 0.75로 한다", ctx)
        self.assertEqual(r["context"]["sources"][0]["kind"], "document")

    def test_no_script_means_no_context_and_still_works(self):
        self.script.unlink()
        code, r = self.gate_ctx()
        self.assertEqual(code, 0)
        self.assertNotIn("work_context", self.sent["body"]["state"])
        self.assertEqual(r["context"]["sources"], [])

    def test_text_output_shows_which_file_is_used(self):
        with self.stub((200, answers(0.9, 3.8, "on_track"))):
            code, out = self.run_cli("gate", "--prompt", "theme 장면 수정")
        self.assertIn("맥락: guides/first/script.md (3장면, 진행 중 0)", out)

    def test_digest_not_written_without_a_source(self):
        self.script.unlink()
        self.gate_ctx()
        self.assertFalse((self.project / ".compass" / "digest.json").exists())

    def test_project_path_through_symlink_works(self):
        # 회귀: 링크가 낀 프로젝트 경로로 build_digest를 직접 부르면 relative_to가 실패했다
        link = pathlib.Path(self.tmp.name).parent / (pathlib.Path(self.tmp.name).name + "-link")
        link.symlink_to(self.project)
        self.addCleanup(link.unlink)
        digest, info = estc.build_digest(link, None, estc.load_config(link), persist=False)
        self.assertIn("[작업 스크립트] guides/first/script.md", digest)
        self.assertEqual(info["sources"][0]["path"], "guides/first/script.md")

    def test_latest_modified_script_wins_auto(self):
        other = self.put("guides/second/script.md", SAMPLE_SCRIPT.replace("DemoDraw로 첫", "두 번째"))
        os.utime(self.script, (1_000_000, 1_000_000))
        os.utime(other, (2_000_000, 2_000_000))
        _, r = self.gate_ctx()
        self.assertEqual(r["context"]["sources"][0]["path"], "guides/second/script.md")


class TestSourceSafety(ScriptBase):
    def setUp(self):
        super().setUp()
        self.intent()

    def refused(self, raw):
        with self.stub((200, answers(0.9, 3.8, "on_track"))):
            code, out = self.run_cli("gate", "--prompt", "요청", "--context-from", raw)
        self.assertEqual(code, 1, raw)
        self.assertIn("설정 오류", out)
        self.assertEqual(self.sent, {}, "거부된 소스로 Jev를 호출했다")

    def test_outside_project_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write("# 바깥 파일")
        self.addCleanup(os.unlink, f.name)
        self.refused(f.name)
        self.refused("../" + pathlib.Path(f.name).name)

    def test_secret_and_state_files_are_refused(self):
        self.put(".env.jev", KEY + "\n")
        self.put("deploy.pem", "x")
        self.put("id_rsa", "x")
        self.put(".compass/session.json", "{}")
        for raw in (".env.jev", "deploy.pem", "id_rsa", ".compass/session.json"):
            self.refused(raw)

    def test_symlink_escape_is_refused(self):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
            f.write("# 바깥")
        self.addCleanup(os.unlink, f.name)
        (self.project / "link.md").symlink_to(f.name)
        self.refused("link.md")

    def test_missing_and_too_large_are_refused(self):
        self.refused("nope.md")
        self.put("big.md", "가" * estc.MAX_SOURCE_BYTES)
        self.refused("big.md")

    def test_configured_source_that_disappears_only_warns(self):
        p = self.put("guides/a/script.md", SAMPLE_SCRIPT)
        self.assertEqual(self.run_cli("source", "add", "guides/a/script.md")[0], 0)
        p.unlink()
        code, r = self.gate_ctx()
        self.assertEqual(code, 0)
        self.assertTrue(r["context"]["warnings"])
        self.assertEqual(r["context"]["sources"], [])


class TestSourceCommand(ScriptBase):
    def cfg(self):
        return json.loads((self.project / ".compass" / "config.json").read_text())

    def test_add_list_remove(self):
        self.put("guides/a/script.md", SAMPLE_SCRIPT)
        self.put("notes.md", "# 메모")
        code, out = self.run_cli("source", "add", "guides/a/script.md")
        self.assertEqual(code, 0)
        self.assertEqual(self.cfg()["context_sources"], ["guides/a/script.md"])
        self.run_cli("source", "add", "guides/a/script.md")  # 중복 추가 무시
        self.run_cli("source", "add", str(self.project / "notes.md"))  # 절대 경로 -> 상대 경로로 저장
        self.assertEqual(self.cfg()["context_sources"], ["guides/a/script.md", "notes.md"])
        _, out = self.run_cli("source", "list")
        self.assertIn("모드: 프로젝트 설정", out)
        self.assertIn("지금 사용: guides/a/script.md, notes.md", out)
        self.run_cli("source", "remove", "notes.md")
        self.assertEqual(self.cfg()["context_sources"], ["guides/a/script.md"])
        code, out = self.run_cli("source", "remove", "notes.md")
        self.assertEqual(code, 1)

    def test_explicit_sources_override_auto(self):
        self.put("guides/a/script.md", SAMPLE_SCRIPT)
        self.put("notes.md", "# 메모\n내용")
        self.run_cli("source", "add", "notes.md")
        self.intent()
        _, r = self.gate_ctx()
        self.assertEqual([s["path"] for s in r["context"]["sources"]], ["notes.md"])
        self.assertEqual(r["context"]["origin"], "프로젝트 설정")

    def test_auto_off_and_on(self):
        self.put("guides/a/script.md", SAMPLE_SCRIPT)
        self.run_cli("source", "auto", "off")
        self.assertIs(self.cfg()["auto_context"], False)
        self.intent()
        _, r = self.gate_ctx()
        self.assertEqual(r["context"]["sources"], [])
        self.assertEqual(r["context"]["origin"], "끔")
        self.run_cli("source", "auto", "on")
        _, r = self.gate_ctx()
        self.assertEqual(len(r["context"]["sources"]), 1)
        self.assertEqual(self.run_cli("source", "auto", "maybe")[0], 1)

    def test_preview_has_no_side_effects_and_shows_masked(self):
        self.put("guides/a/script.md", SAMPLE_SCRIPT.replace("테마 7가지.", "테마 7가지. password: hunter2hunter2"))
        with self.stub((200, "{}")):
            code, out = self.run_cli("source", "preview")
        self.assertEqual(code, 0)
        self.assertIn("[작업 스크립트] guides/a/script.md", out)
        self.assertNotIn("hunter2hunter2", out)
        self.assertEqual(self.sent, {}, "미리보기가 Jev를 호출했다")
        self.assertFalse((self.project / ".compass" / "digest.json").exists(), "미리보기가 상태를 저장했다")

    def test_config_reset_keeps_sources(self):
        self.put("notes.md", "# 메모")
        self.run_cli("source", "add", "notes.md")
        self.run_cli("config", "set", "score", "0.5")
        self.run_cli("config", "reset")
        self.assertEqual(self.cfg(), {"context_sources": ["notes.md"]})

    def test_status_shows_source(self):
        self.put("guides/a/script.md", SAMPLE_SCRIPT)
        _, out = self.run_cli("status")
        self.assertIn("맥락 소스  : guides/a/script.md (모드: 자동 탐색)", out)

    def test_bad_types_in_config_are_errors(self):
        (self.project / ".compass").mkdir(mode=0o700)
        (self.project / ".compass" / "config.json").write_text(json.dumps({"context_sources": "notes.md"}), encoding="utf-8")
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("문자열 목록", out)


def answers_with_model(model, *args):
    body = json.loads(answers(*args))
    body["model"] = model
    body["answers"]["reason"]["probabilities"] = {"on_track": 0.9123, "ambiguous": 0.0877}
    return json.dumps(body)


class TestModelRecordAndPin(Base):
    def test_response_model_confidence_and_probabilities_are_recorded(self):
        _, out = self.gate((200, answers_with_model("jev-1.14.0", 0.9, 3.8, "on_track")), "--json")
        j = json.loads(out)["jev"]
        self.assertEqual(j["model"], "jev-1.14.0")
        self.assertEqual(j["calibration_model"], "jev-1.14.0")
        self.assertIsNone(j["model_warning"])
        self.assertEqual(j["reason_confidence"], 0.8)
        self.assertEqual(j["reason_probabilities"], {"on_track": 0.912, "ambiguous": 0.088})
        self.assertEqual(j["alignment_confidence"], 0.9)

    def test_decision_is_unchanged_by_the_extras(self):
        code, out = self.gate((200, answers_with_model("jev-1.14.0", 0.9, 3.8, "on_track")))
        self.assertEqual(code, 0)
        self.assertNotIn("모델 경고", out)

    def test_other_model_version_warns_but_still_judges(self):
        code, out = self.gate((200, answers_with_model("jev-1.15.0", 0.9, 3.8, "on_track")))
        self.assertEqual(code, 0)  # 판정은 그대로
        self.assertIn("모델 경고: 응답 모델 jev-1.15.0은 보정 기준 jev-1.14.0과 다릅니다", out)
        self.assertIn("config set model jev-1.14.0", out)

    def test_history_and_status_show_last_model(self):
        self.gate((200, answers_with_model("jev-1.15.0", 0.9, 3.8, "on_track")))
        data = json.loads((self.project / ".compass" / "session.json").read_text(encoding="utf-8"))
        self.assertEqual(data["history"][-1]["model"], "jev-1.15.0")
        _, out = self.run_cli("status")
        self.assertIn("마지막 응답 jev-1.15.0", out)
        self.assertIn("보정 기준 jev-1.14.0", out)
        self.assertIn("⚠", out)

    def test_extras_missing_fields_do_not_break_the_judgement(self):
        body = json.loads(answers(0.9, 3.8, "on_track"))
        body.pop("model")
        del body["answers"]["reason"]["confidence"], body["answers"]["reason"]["probabilities"]
        code, out = self.gate((200, json.dumps(body)), "--json")
        j = json.loads(out)
        self.assertEqual(code, 0)
        self.assertIsNone(j["jev"]["model"])
        self.assertIsNone(j["jev"]["reason_confidence"])
        self.assertIsNone(j["jev"]["reason_probabilities"])

    def test_config_set_model_pins_the_request(self):
        code, out = self.run_cli("config", "set", "model", "jev-1.14.0")
        self.assertEqual(code, 0)
        self.assertIn("jev-1.14.0 ← 프로젝트 설정", out)
        self.gate((200, answers_with_model("jev-1.14.0", 0.9, 3.8, "on_track")))
        self.assertEqual(self.sent["body"]["model"], "jev-1.14.0")
        # 임계값 보정 표시는 모델 고정과 무관하다
        self.assertIn("보정됨", out)

    def test_config_set_model_rejects_bad_names(self):
        for bad in ("gpt-4", "jev-", "jev-1.14.0; rm -rf", "0.5", "jev latest", ""):
            code, _ = self.run_cli("config", "set", "model", bad)
            self.assertEqual(code, 1, bad)
        self.assertFalse((self.project / ".compass" / "config.json").exists())

    def test_env_model_wins_and_warns(self):
        self.run_cli("config", "set", "model", "jev-1.14.0")
        os.environ["JEV_MODEL"] = "jev-1.13.0"
        code, out = self.run_cli("config", "set", "model", "jev-1.14.0")
        self.assertIn("환경변수 JEV_MODEL", out)
        self.assertIn("jev-1.13.0 ← 환경변수 JEV_MODEL", out)
        self.gate((200, answers_with_model("jev-1.13.0", 0.9, 3.8, "on_track")))
        self.assertEqual(self.sent["body"]["model"], "jev-1.13.0")

    def test_bad_model_in_config_file_is_an_error(self):
        (self.project / ".compass").mkdir(mode=0o700)
        (self.project / ".compass" / "config.json").write_text(json.dumps({"model": "gpt-4"}), encoding="utf-8")
        code, out = self.run_cli("status")
        self.assertEqual(code, 1)
        self.assertIn("모델 이름 형식", out)

    def test_reset_model_and_reset_all(self):
        self.run_cli("config", "set", "model", "jev-1.14.0")
        self.run_cli("config", "set", "score", "0.5")
        self.run_cli("config", "reset", "model")
        self.assertEqual(json.loads((self.project / ".compass" / "config.json").read_text()), {"score_min": 0.5})
        self.run_cli("config", "set", "model", "jev-1.14.0")
        self.run_cli("config", "reset")
        self.assertFalse((self.project / ".compass" / "config.json").exists())

    def test_doctor_accepts_pinned_version_id_without_false_warning(self):
        self.run_cli("config", "set", "model", "jev-1.14.0")
        body = json.dumps({"models": [{"name": "jev-latest"}, {"name": "jev-preview"}]})
        with self.stub((200, body)):
            code, out = self.run_cli("doctor")
        self.assertEqual(code, 0)
        self.assertIn("버전 고정 ID", out)
        self.assertNotIn("목록에 없습니다", out)

    def test_doctor_warns_for_unknown_alias(self):
        self.run_cli("config", "set", "model", "jev-nightly")
        body = json.dumps({"models": [{"name": "jev-latest"}, {"name": "jev-preview"}]})
        with self.stub((200, body)):
            _, out = self.run_cli("doctor")
        self.assertIn("목록에 없습니다", out)

    def test_doctor_mentions_alias_can_move(self):
        body = json.dumps({"models": [{"name": "jev-latest"}]})
        with self.stub((200, body)):
            _, out = self.run_cli("doctor")
        self.assertIn("별칭은 새 버전으로 움직일 수 있음", out)


class TestCalibratedModel(Base):
    def test_warning_tells_how_to_accept_or_pin(self):
        _, out = self.gate((200, answers_with_model("jev-1.15.0", 0.9, 3.8, "on_track")))
        self.assertIn("모델 경고: 응답 모델 jev-1.15.0은 보정 기준 jev-1.14.0과 다릅니다", out)
        self.assertIn("판정이 유지되는지 확인", out)
        self.assertIn("config set calibrated_model jev-1.15.0", out)
        self.assertIn("config set model jev-1.14.0", out)

    def test_accepting_the_new_version_silences_the_warning(self):
        code, out = self.run_cli("config", "set", "calibrated_model", "jev-1.15.0")
        self.assertEqual(code, 0)
        self.assertIn("기준  calibrated_model jev-1.15.0 ← 프로젝트 설정", out)
        _, out = self.gate((200, answers_with_model("jev-1.15.0", 0.9, 3.8, "on_track")), "--json")
        j = json.loads(out)["jev"]
        self.assertEqual(j["calibration_model"], "jev-1.15.0")
        self.assertIsNone(j["model_warning"])
        _, out = self.run_cli("status")
        self.assertIn("보정 기준 jev-1.15.0", out)
        self.assertNotIn("⚠", out)

    def test_other_versions_still_warn_after_accepting_one(self):
        self.run_cli("config", "set", "calibrated_model", "jev-1.15.0")
        _, out = self.gate((200, answers_with_model("jev-1.16.0", 0.9, 3.8, "on_track")))
        self.assertIn("응답 모델 jev-1.16.0은 보정 기준 jev-1.15.0과 다릅니다", out)

    def test_bad_names_rejected_and_reset(self):
        for bad in ("gpt-4", "jev-", "jev-1; rm", ""):
            self.assertEqual(self.run_cli("config", "set", "calibrated_model", bad)[0], 1, bad)
        self.assertFalse((self.project / ".compass" / "config.json").exists())
        self.run_cli("config", "set", "calibrated_model", "jev-1.15.0")
        self.run_cli("config", "reset", "calibrated_model")
        self.assertFalse((self.project / ".compass" / "config.json").exists())
        _, out = self.run_cli("config")
        self.assertIn("calibrated_model jev-1.14.0 ← 기본값", out)

    def test_decision_does_not_depend_on_calibrated_model(self):
        self.run_cli("config", "set", "calibrated_model", "jev-9.9.9")
        code, _ = self.gate((200, answers_with_model("jev-1.14.0", 0.9, 3.8, "on_track")))
        self.assertEqual(code, 0)


class TestLabel(Base):
    def setUp(self):
        super().setUp()
        self.intent()

    def g(self, status, prompt="요청 문장"):
        resp = {"PASS": answers(0.9, 3.8, "on_track"), "CLARIFY": answers(0.9, 3.8, "ambiguous"),
                "DRIFT": answers(0.05, 0.1, "off_goal")}[status]
        with self.stub((200, resp)):
            self.run_cli("gate", "--prompt", prompt)

    def lab(self, *argv):
        return self.run_cli("label", *argv)

    def records(self):
        path = self.project / ".compass" / "labels.jsonl"
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]

    def test_history_entries_get_increasing_ids_that_survive_intent(self):
        self.g("PASS"); self.g("PASS")
        self.intent()
        self.g("PASS")
        data = json.loads((self.project / ".compass" / "session.json").read_text(encoding="utf-8"))
        self.assertEqual([h["n"] for h in data["history"]], [3])
        self.assertEqual(data["history"][0]["thresholds"], {"direction_min": 0.75, "score_min": 0.6})
        self.assertEqual(data["history"][0]["reason_confidence"], 0.8)

    def test_expected_class_matrix(self):
        self.assertEqual(estc.expected_class("PASS", "ok"), "PASS")
        self.assertEqual(estc.expected_class("PASS", "wrong"), "NOT_PASS")
        self.assertEqual(estc.expected_class("CLARIFY", "ok"), "NOT_PASS")
        self.assertEqual(estc.expected_class("CLARIFY", "wrong"), "PASS")
        self.assertEqual(estc.expected_class("DRIFT", "wrong"), "PASS")

    def test_label_last_records_derived_expectation_and_kind(self):
        self.g("CLARIFY", "정상 요청인데 되물었음")
        code, out = self.lab("wrong", "--note", "대상이 문장에 있었음")
        self.assertEqual(code, 0)
        self.assertIn("오탐", out)
        rec = self.records()[0]
        self.assertEqual((rec["label"], rec["status"], rec["expect"], rec["kind"]), ("wrong", "CLARIFY", "PASS", "오탐(정상 요청을 막음)"))
        self.assertEqual((rec["direction"], rec["alignment"], rec["reason"]), (0.9, 0.95, "ambiguous"))
        self.assertEqual(rec["note"], "대상이 문장에 있었음")
        self.assertEqual(stat.S_IMODE(os.stat(self.project / ".compass" / "labels.jsonl").st_mode), 0o600)

    def test_missed_pass_and_correct_kinds(self):
        self.g("PASS")
        self.lab("wrong")
        self.g("PASS")
        self.lab("ok")
        self.g("DRIFT")
        self.lab("ok")
        kinds = [r["kind"] for r in sorted(self.records(), key=lambda r: r["n"])]
        self.assertEqual(kinds, ["잘못된 통과(놓침)", "정상 통과", "올바른 되묻기·중단"])

    def test_label_by_number_and_relabel_latest_wins(self):
        self.g("PASS"); self.g("DRIFT")
        self.lab("ok", "1")
        self.lab("wrong", "1")
        self.assertEqual(len(estc.read_labels(self.project)), 1)
        self.assertEqual(estc.read_labels(self.project)[1]["label"], "wrong")
        self.assertEqual(len(self.records()), 2)  # 추가 전용

    def test_unverified_and_unknown_cannot_be_labeled(self):
        with self.stub((500, "{}")):
            self.run_cli("gate", "--prompt", "실패하는 호출")
        code, out = self.lab("ok")
        self.assertEqual(code, 1)
        self.assertIn("UNVERIFIED", out)
        self.assertEqual(self.lab("ok", "1")[0], 1)
        self.assertEqual(self.lab("ok", "99")[0], 1)
        self.assertEqual(self.lab("ok", "abc")[0], 1)
        self.assertFalse((self.project / ".compass" / "labels.jsonl").exists())

    def test_last_skips_unverified(self):
        self.g("PASS")
        with self.stub((500, "{}")):
            self.run_cli("gate", "--prompt", "실패하는 호출")
        code, _ = self.lab("ok")
        self.assertEqual(code, 0)
        self.assertEqual(self.records()[0]["n"], 1)

    def test_list_and_status_show_labels(self):
        self.g("PASS"); self.g("CLARIFY")
        self.lab("ok", "1")
        _, out = self.lab("list")
        self.assertIn("#1", out)
        self.assertIn("[맞음]", out)
        self.assertIn("#2", out)
        _, out = self.run_cli("status")
        self.assertIn("라벨       : 1건 (맞음 1 · 틀림 0)", out)

    def test_secrets_in_prompt_are_masked_before_sending_and_storing(self):
        self.g("PASS", "api_key = sk-ABCDEFGHIJKLMNOPQRSTUV 로 호출하는 코드를 만들어줘")
        sent = json.dumps(self.sent["body"], ensure_ascii=False)
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUV", sent)
        self.lab("ok", "--note", "토큰: abcdef123456 포함")
        stored = (self.project / ".compass" / "session.json").read_text(encoding="utf-8") + \
                 (self.project / ".compass" / "labels.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUV", stored)
        self.assertNotIn("abcdef123456", stored)

    def test_prompt_masking_count_is_shown(self):
        with self.stub((200, answers(0.9, 3.8, "on_track"))):
            _, out = self.run_cli("gate", "--prompt", "password: hunter2hunter2 를 쓰는 로그인 코드를 만들어줘")
        self.assertIn("비밀값 마스킹 1건", out)

    def test_suggest_needs_enough_labels_and_changes_nothing(self):
        self.g("PASS"); self.lab("ok")
        code, out = self.lab("suggest")
        self.assertEqual(code, 0)
        self.assertIn("근거가 부족합니다", out)
        self.assertFalse((self.project / ".compass" / "config.json").exists())

    def _seed_labels(self, rows):
        for i, (d, a, reason, expect) in enumerate(rows, start=1):
            estc.append_label(self.project, {"n": i, "ts": "t", "labeled_at": "t", "label": "ok", "note": "", "prompt": f"p{i}",
                                             "status": "PASS" if expect == "PASS" else "DRIFT", "direction": d, "alignment": a,
                                             "reason": reason, "reason_confidence": 0.5, "model": "jev-1.14.0",
                                             "thresholds": None, "expect": expect, "kind": "x"})

    def test_suggest_recommends_only_when_it_is_clearly_better(self):
        # 정상 요청의 방향이 0.62~0.73인데 기준이 0.75라 놓치는 상황: 낮추면 더 맞는다
        good = [(0.62 + 0.01 * i, 0.9, "on_track", "PASS") for i in range(12)]
        bad = [(0.05 + 0.01 * i, 0.1, "off_goal", "NOT_PASS") for i in range(12)]
        other = [(0.95, 0.95, "ambiguous", "NOT_PASS") for _ in range(8)]
        self._seed_labels(good + bad + other)
        code, out = self.lab("suggest")
        self.assertIn("현재 방향 ≥ 0.75", out)
        self.assertIn("더 맞습니다", out)
        self.assertIn("config set direction", out)
        self.assertIn("낙관적", out)
        self.assertFalse((self.project / ".compass" / "config.json").exists(), "자동으로 기준을 바꿨다")

    def test_suggest_keeps_current_when_difference_is_small(self):
        good = [(0.9, 0.9, "on_track", "PASS") for _ in range(12)]
        bad = [(0.05, 0.1, "off_goal", "NOT_PASS") for _ in range(12)]
        other = [(0.95, 0.95, "ambiguous", "NOT_PASS") for _ in range(8)]
        self._seed_labels(good + bad + other)
        _, out = self.lab("suggest")
        self.assertIn("현재 기준을 유지하세요", out)

    def test_stats_summarises_distributions(self):
        self._seed_labels([(0.8, 0.9, "on_track", "PASS")] * 3 + [(0.1, 0.2, "off_goal", "NOT_PASS")] * 2)
        _, out = self.lab("stats")
        self.assertIn("라벨 5건", out)
        self.assertIn("방향 최소 0.80", out)
        self.assertIn("방향 최대 0.10", out)
        self.assertIn("더 필요합니다", out)

    def test_export_is_calibration_compatible(self):
        self.g("CLARIFY", "api_key = sk-ABCDEFGHIJKLMNOPQRSTUV 정상 요청")
        self.lab("wrong")
        out_file = self.project / "u.json"
        code, _ = self.lab("export", "--out", str(out_file))
        self.assertEqual(code, 0)
        data = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertEqual(data["true_north"], GOAL)
        self.assertEqual(data["work_context"], "")
        self.assertEqual(data["cases"][0]["label"], "U")
        self.assertEqual(data["cases"][0]["expect"], "PASS")
        self.assertNotIn("ABCDEFGHIJKLMNOPQRSTUV", out_file.read_text(encoding="utf-8"))
        for k in ("id", "label", "expect", "prompt"):  # run_calibration.py가 읽는 필드
            self.assertIn(k, data["cases"][0])

    def test_clear_requires_confirmation(self):
        self.g("PASS"); self.lab("ok")
        self.assertEqual(self.lab("clear")[0], 1)
        self.assertTrue((self.project / ".compass" / "labels.jsonl").exists())
        self.assertEqual(self.lab("clear", "--yes")[0], 0)
        self.assertFalse((self.project / ".compass" / "labels.jsonl").exists())

    def test_corrupt_label_line_is_skipped(self):
        self.g("PASS"); self.lab("ok")
        with open(self.project / ".compass" / "labels.jsonl", "a", encoding="utf-8") as f:
            f.write("{깨진 줄\n")
        self.assertEqual(len(estc.read_labels(self.project)), 1)

    def test_label_does_not_change_decisions(self):
        self.g("CLARIFY"); self.lab("wrong")
        with self.stub((200, answers(0.9, 3.8, "ambiguous"))):
            code, _ = self.run_cli("gate", "--prompt", "같은 요청")
        self.assertEqual(code, 3)  # 라벨은 판정에 영향 없음, 기준 변경은 사용자가 config로만


class TestSessions(Base):
    """목표는 세션마다 따로다."""

    def run_as(self, session, *argv, project=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = estc.main(["--project", str(project or self.project), "--session", session, *argv])
        return code, out.getvalue()

    def check(self, session, prompt="장면 형식 검증기를 만들어줘", score=(0.9, 3.8, "on_track")):
        with self.stub((200, answers(*score))):
            return self.run_as(session, "gate", "--prompt", prompt, "--image")

    def saved(self, session, name="session.json"):
        return json.loads((self.project / ".compass" / "sessions" / session / name).read_text(encoding="utf-8"))

    def test_two_sessions_do_not_mix(self):
        self.run_as("a", "intent", "목표 가", "--image")
        self.run_as("b", "intent", "목표 나", "--image")
        _, out = self.check("a")
        self.check("b"); self.check("b")
        self.assertEqual((self.saved("a")["true_north"], self.saved("b")["true_north"]), ("목표 가", "목표 나"))
        self.assertEqual((len(self.saved("a")["history"]), len(self.saved("b")["history"])), (1, 2))
        self.assertIn("sessions/a/rudder.html", out)
        self.assertIn("목표 가", (self.project / ".compass/sessions/a/rudder.html").read_text(encoding="utf-8"))
        self.assertFalse((self.project / ".compass" / "session.json").exists())

    def test_files_are_private_and_ignored(self):
        self.run_as("a", "intent", "목표 가")
        base = self.project / ".compass"
        self.assertEqual((base / ".gitignore").read_text(), "# Compass\n*\n")
        for path, mode in ((base, 0o700), (base / "sessions", 0o700), (base / "sessions/a", 0o700), (base / "sessions/a/session.json", 0o600)):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), mode, path)
        self.assertEqual(self.run_cli("source", "add", ".compass/sessions/a/session.json")[0], 1)

    def test_new_session_is_not_judged_by_another_goal(self):
        self.intent()
        code, out = self.check("a")
        self.assertEqual(code, 4)
        self.assertEqual(self.sent, {})
        self.assertIn("미설정", out)
        _, out = self.run_as("a", "status")
        self.assertRegex(out, "True North +: \\(미설정\\)")
        self.assertIn(f"{GOAL} (이어가기", out)

    def test_continue_copies_history_and_summary_and_keeps_the_original(self):
        for old in ("", "a"):
            with self.subTest(old):
                new = f"n{old}"
                self.run_as(old, "intent", GOAL)
                self.check(old)
                folder = estc.names.goal_dir(self.project, old)
                (folder / "work.json").write_text(json.dumps({"goal": GOAL, "summary": "- 된 일: 가"}), encoding="utf-8")
                before = (folder / "session.json").read_bytes()
                code, out = self.run_as(new, "intent", "--continue", old or "folder", "--image")
                self.assertEqual(code, 0, out)
                self.assertIn(GOAL, out)
                self.check(new)
                self.assertEqual([h["n"] for h in self.saved(new)["history"]], [1, 2])
                self.assertEqual(self.saved(new, "work.json")["summary"], "- 된 일: 가")
                self.assertEqual((folder / "session.json").read_bytes(), before)

    def shown(self, session):
        """status가 안내한 이어가기 값."""
        return re.search(r"--continue (\S+)`", self.run_as(session, "status")[1]).group(1)

    def test_continue_takes_exactly_the_goal_that_was_shown(self):
        self.run_as("a", "intent", "목표 가")
        self.run_as("b", "intent", "목표 나")
        os.utime(self.project / ".compass/sessions/a/session.json", (1, 1))
        shown = self.shown("n")
        self.check("a")  # 보여 준 뒤에 다른 세션이 더 최근이 되어도 고른 목표가 온다
        self.assertEqual(self.run_as("n", "intent", "--continue", shown)[0], 0)
        self.assertEqual(self.saved("n")["true_north"], "목표 나")
        shown = self.shown("m")
        self.run_as(shown.partition("@")[0], "intent", "그사이 바뀐 목표")
        code, out = self.run_as("m", "intent", "--continue", shown)
        self.assertEqual(code, 1)
        self.assertIn("바뀌었습니다", out)
        self.assertFalse((self.project / ".compass/sessions/m").exists())

    def test_continue_refuses_bad_use(self):
        self.run_as("a", "intent", "목표 가")
        for bad in ("없는것", "../a", "zzz", "folder", "x;y"):
            self.assertEqual(self.run_as("n", "intent", "--continue", bad)[0], 1, bad)
        self.assertEqual(self.run_as("n", "intent", "새 목표", "--continue", "a")[0], 1)
        self.assertEqual(self.run_as("n", "intent")[0], 1)
        self.run_as("n", "intent", "새 목표")
        self.assertEqual(self.run_as("n", "intent", "--continue", "a")[0], 1)  # 이미 정한 목표를 덮지 않는다
        self.assertEqual(self.saved("n")["true_north"], "새 목표")

    def test_continue_speaks_the_language_of_the_goal(self):
        with mock.patch.dict(os.environ, {"COMPASS_LANG": "", "LANG": "ko_KR.UTF-8"}):
            self.run_as("a", "intent", "Build the onboarding flow")
            self.assertIn("COURSE SET", self.run_as("n", "intent", "--continue", "a")[1])

    def test_damaged_goal_file_is_reported_and_kept(self):
        for i, bad in enumerate(("{", "", "[]", '{"true_north": 3}', '{"true_north": "x", "history": [1]}', '{"history": null}',
                                 '{"true_north": "x", "history": [{}]}', '{"true_north": "x", "history": [{"ts": "t", "prompt": "p", "status": "PASS", "metrics": {}}]}',
                                 "[" * 200000, '{"true_north": "x", "history": [{"ts": "t", "prompt": "p", "status": "PASS", "n": [1]}]}', '{"true_north": "x", "history": [{"ts": "t", "prompt": "p", "status": "PASS", "n": "1"}]}', '{"true_north": "x", "history": [{"ts": "t", "prompt": "p", "status": "PASS", "n": 1.5}]}', '{"true_north": "x", "history": [{"ts": "t", "prompt": "p", "status": "PASS", "n": 1, "session": ["a"]}]}', '{"true_north": "x", "history": [{"ts": "t", "prompt": "p", "status": "PASS", "metrics": {"direction": 1' + '0' * 400 + ', "alignment": 1}}]}', '{"true_north": "\\ud800"}')):
            for session in ("", f"s{i}"):
                with self.subTest(bad=bad, session=session):
                    self.run_as(session, "intent", GOAL)
                    self.check(session)
                    n = estc.names.read_session(estc.names.goal_dir(self.project, session))["next_id"] - 1
                    self.run_as(session, "label", "ok")
                    folder = estc.names.goal_dir(self.project, session)
                    (folder / "session.json").write_text(bad, encoding="utf-8")
                    self.sent.clear()
                    for argv in (("status",), ("gate", "--prompt", "버튼을 추가해줘"), ("label", "list"), ("doctor",)):
                        code, out = self.run_as(session, *argv)
                        self.assertEqual(code, 1)
                        self.assertIn("목표 파일이 깨져", out)
                    self.assertIn("목표 파일이 깨져", self.run_as(session, "config")[1])
                    self.assertEqual(self.sent, {})
                    self.assertEqual((folder / "session.json").read_text(encoding="utf-8"), bad)  # 읽기만 한 명령은 파일을 건드리지 않는다
                    code, out = self.run_as(session, "intent", "다시 정한 목표")
                    self.assertEqual(code, 0, out)
                    self.assertIn("보관했습니다", out)
                    self.assertIn(bad, [p.read_text(encoding="utf-8") for p in folder.glob("session.json.broken-*")])
                    self.check(session)
                    history = estc.names.read_session(folder)["history"]
                    self.assertGreater(history[0]["n"], n)  # 옛 라벨이 새 판정에 붙지 않는다
                    for p in folder.glob("session.json.broken-*"):
                        p.unlink()

    def test_damaged_parent_goal_is_repaired_in_place(self):
        sub = self.project / "sub"
        sub.mkdir()
        for session in ("", "a"):
            self.run_as(session, "intent", GOAL)
            folder = estc.names.goal_dir(self.project, session)
            (folder / "session.json").write_text("{", encoding="utf-8")
            r = subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", session, "intent", "새 목표"], cwd=sub, capture_output=True, text=True,
                               env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f"목표 위치: 상위 폴더 {self.project.resolve()}", r.stdout)
            self.assertEqual(estc.names.read_goal(folder), "새 목표")
            self.assertFalse((sub / ".compass").exists())

    def test_repair_never_switches_to_the_old_state_folder(self):
        for session in ("", "a"):
            for argv in (("intent", "새 목표"), ("intent", "--continue", "b")):
                with self.subTest(session=session, argv=argv):
                    project = self.project / f"p{session}{len(argv)}"
                    project.mkdir()
                    self.run_as(session, "intent", GOAL, project=project)
                    (project / ".compass").rename(project / ".estc")
                    new = project / ".compass"
                    (new / "sessions/a").mkdir(parents=True)
                    (new / ".gitignore").write_text("*\n")  # 0.6 폴더의 이름만 바꾸면 표시 줄이 없다
                    broken = new / ("sessions/a/session.json" if session else "session.json")
                    broken.write_text("{")
                    if "b" in argv:
                        (new / "sessions/b").mkdir()
                        (new / "sessions/b/session.json").write_text(json.dumps({"true_north": "새 목표", "history": []}))
                    old = {p: p.read_bytes() for p in (project / ".estc").rglob("*") if p.is_file()}
                    code, out = self.run_as(session, *argv, project=project)
                    self.assertEqual(code, 0, out)
                    self.assertEqual(json.loads(broken.read_text(encoding="utf-8"))["true_north"], "새 목표")
                    self.assertEqual([p.read_text() for p in broken.parent.glob("*.broken-*")], ["{"])
                    self.assertEqual(old, {p: p.read_bytes() for p in (project / ".estc").rglob("*") if p.is_file()})

    def test_every_damaged_copy_is_kept_even_with_unreadable_labels(self):
        self.run_as("a", "intent", GOAL)
        folder = estc.names.goal_dir(self.project, "a")
        self.check("a")
        self.run_as("a", "label", "ok")
        with (self.project / ".compass/labels.jsonl").open("ab") as f:
            f.write(b"\xff\xfe\n")
        for i in range(4):
            (folder / "session.json").write_text("{" * (i + 1), encoding="utf-8")
            self.assertEqual(self.run_as("a", "intent", GOAL)[0], 0)
        self.assertEqual(sorted(p.read_text(encoding="utf-8") for p in folder.glob("*.broken-*")), ["{", "{{", "{{{", "{{{{"])
        self.assertEqual(estc.names.read_session(folder)["next_id"], 2)

    @unittest.skipIf(os.geteuid() == 0, "root는 권한을 무시한다")
    def test_goal_without_permission_is_not_moved(self):
        self.run_as("a", "intent", GOAL)
        path = self.project / ".compass/sessions/a/session.json"
        path.chmod(0)
        for argv in (("status",), ("intent", "새 목표")):
            code, out = self.run_as("a", *argv)
            self.assertEqual(code, 1)
            self.assertIn("권한을 확인하세요", out)
        sub = self.project / "sub"
        sub.mkdir()
        run = lambda *argv, cwd: subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", "a", *argv], cwd=cwd, capture_output=True, text=True,
                                                env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
        r = run("intent", "하위 목표", cwd=sub)  # 열 수 없는 상위 목표가 하위 폴더의 등록을 막지 않는다
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("권한을 확인하세요", r.stderr)
        self.assertTrue((sub / ".compass/sessions/a/session.json").exists())
        path.chmod(0o600)
        self.assertEqual(self.saved("a")["true_north"], GOAL)
        (self.project / ".compass").chmod(0)
        r = run("doctor", cwd=self.project)
        (self.project / ".compass").chmod(0o700)
        self.assertEqual(r.returncode, 1)
        self.assertIn("권한을 확인하세요", r.stderr)

    def test_continuing_in_a_subfolder_mentions_the_damaged_parent(self):
        sub = self.project / "sub"
        sub.mkdir()
        self.run_as("a", "intent", GOAL)
        self.run_as("b", "intent", "하위 목표", project=sub)
        (self.project / ".compass/sessions/a/session.json").write_text("{")
        r = subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", "a", "intent", "--continue", "b"], cwd=sub, capture_output=True, text=True,
                           env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("상위 폴더의 목표 파일이 깨져", r.stderr)
        self.assertNotIn("/compass:goal", r.stderr)  # 하위 폴더에 목표가 생겨 그 명령으로는 상위 목표를 고칠 수 없다
        shown = shlex.split(re.search(r"`estc\.py (.+?)`", r.stderr).group(1))
        r = subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", "a", *shown], cwd=sub, capture_output=True, text=True,
                           env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.saved("a")["true_north"], "<목표>")
        self.assertEqual(len(list((self.project / ".compass/sessions/a").glob("*.broken-*"))), 1)

    def test_continuing_from_above_says_how_to_repair_this_folder(self):
        sub = self.project / "sub"
        sub.mkdir()
        self.run_as("b", "intent", GOAL)
        self.run_as("a", "intent", "하위 목표", project=sub)
        (sub / ".compass/sessions/a/session.json").write_text("{")
        r = subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", "a", "intent", "--continue", "b"], cwd=sub, capture_output=True, text=True,
                           env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
        self.assertIn("/compass:goal", r.stderr)
        self.assertNotIn("상위 폴더의 목표 파일", r.stderr)

    @unittest.skipIf(os.geteuid() == 0, "root는 권한을 무시한다")
    def test_folder_without_write_permission_is_reported(self):
        self.run_as("a", "intent", GOAL)
        state = self.project / ".compass"
        folders = (state / "sessions/a", state)
        before = (folders[0] / "session.json").read_bytes()
        for f in folders:
            f.chmod(0o500)
        try:
            for argv in (("intent", "새 목표"), ("config", "set", "lang", "ko"), ("config", "set", "score_min", "0.5"), ("source", "auto", "on")):
                code, out = self.run_as("a", *argv)
                self.assertEqual(code, 1, argv)
                self.assertIn("파일을 읽거나 쓰지 못했습니다", out)
                self.assertIn("권한", out)
                self.assertNotIn(".tmp", out)
                self.assertNotIn("저장:", out)  # 저장하지 못했는데 저장했다고 하지 않는다
                self.assertNotIn("등록:", out)
            code, out = self.check("a")
            self.assertEqual(code, 1)
            self.assertIn("파일을 읽거나 쓰지 못했습니다", out)
            self.assertEqual(self.run_as("a", "status")[0], 0)  # 읽기만 하는 명령은 그대로 된다
        finally:
            for f in reversed(folders):
                f.chmod(0o700)
        self.assertEqual((folders[0] / "session.json").read_bytes(), before)
        locked = self.project / "locked"
        locked.mkdir(mode=0o500)
        for argv in (("setup",), ("intent", "새 목표")):
            code, out = self.run_as("a", *argv, project=locked)
            self.assertEqual(code, 1)
            self.assertIn("파일을 읽거나 쓰지 못했습니다", out)

    @unittest.skipIf(os.geteuid() == 0, "root는 권한을 무시한다")
    def test_state_folder_that_cannot_be_opened_is_reported(self):
        self.run_as("a", "intent", GOAL)
        state = self.project / ".compass"
        pythons = [p for p in dict.fromkeys((estc.sys.executable, "/usr/bin/python3")) if os.path.exists(p)]  # 옛 Python은 열 수 없는 폴더에서 다르게 동작한다
        try:
            for mode in (0o400, 0):
                state.chmod(mode)
                for python in pythons:
                    for argv in (("setup",), ("config", "set", "lang", "ko"), ("config", "reset"), ("source", "auto", "on"), ("label", "ok"),
                                 ("gate", "--prompt", "장면 형식 검증기를 만들어줘"), ("status",), ("doctor",), ("intent", "새 목표"), ("intent", "--continue", "b")):
                        r = subprocess.run([python, "-I", str(SCRIPT), "--project", str(self.project), "--session", "a", *argv], capture_output=True, text=True,
                                           env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
                        self.assertNotIn("Traceback", r.stderr, (oct(mode), python, argv))
                        self.assertEqual(r.returncode, 1, (oct(mode), python, argv))
                        self.assertIn("Permission denied", r.stderr, (oct(mode), python, argv))
        finally:
            state.chmod(0o700)
        self.assertEqual(self.saved("a")["true_north"], GOAL)

    @unittest.skipIf(os.geteuid() == 0, "root는 권한을 무시한다")
    def test_home_config_that_cannot_be_opened_is_reported(self):
        config = self.project / "home2/.config"
        config.mkdir(parents=True)
        pythons = [p for p in dict.fromkeys((estc.sys.executable, "/usr/bin/python3")) if os.path.exists(p)]
        config.chmod(0)
        try:
            for python in pythons:
                for argv in (("status",), ("config", "set", "lang", "ko", "--global"), ("gate", "--prompt", "장면 형식 검증기를 만들어줘")):
                    r = subprocess.run([python, "-I", str(SCRIPT), "--project", str(self.project), "--session", "a", *argv], capture_output=True, text=True,
                                       env={"HOME": str(config.parent), "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
                    self.assertEqual(r.returncode, 1, (python, argv))
                    self.assertNotIn("Traceback", r.stderr, (python, argv))
                    self.assertIn(".config/compass/config.json (Permission denied)", r.stderr, (python, argv))
        finally:
            config.chmod(0o700)

    def test_ignore_file_is_never_left_empty(self):
        ignore = self.project / ".compass/.gitignore"
        real = pathlib.Path.write_text

        def full(path, text, *args, **kwargs):  # 파일은 만들어지지만 내용을 쓰지 못한다
            real(path, "", *args, **kwargs)
            raise OSError(28, "No space left on device")
        with mock.patch.object(pathlib.Path, "write_text", full):
            code, out = self.run_as("a", "setup")
        self.assertEqual(code, 1)
        self.assertIn("No space left on device", out)
        self.assertFalse(ignore.exists())
        ignore.write_text("")  # 0.8.4까지 남았을 수 있는 빈 파일
        self.assertEqual(self.run_as("a", "setup")[0], 0)
        self.assertEqual(ignore.read_text(encoding="utf-8"), estc.names.IGNORE)
        ignore.write_text("mine\n")
        self.run_as("a", "setup")
        self.assertEqual(ignore.read_text(), "mine\n")  # 내용이 있으면 건드리지 않는다

    def test_error_without_a_file_name_is_reported(self):
        with mock.patch.object(estc, "cmd_setup", side_effect=OSError(28, "No space left on device")):
            code, out = self.run_as("a", "setup")
        self.assertEqual(code, 1)
        self.assertIn(".compass (No space left on device)", out)

    def test_failed_save_leaves_no_temporary_file(self):
        self.run_as("a", "intent", GOAL)
        with mock.patch.object(estc.os, "replace", side_effect=OSError(28, "No space left on device")):
            code, out = self.run_as("a", "intent", "새 목표")
        self.assertEqual(code, 1)
        self.assertIn("No space left on device", out)
        self.assertEqual(self.saved("a")["true_north"], GOAL)
        self.assertEqual(list((self.project / ".compass/sessions/a").glob("*.tmp")), [])

    @unittest.skipIf(os.geteuid() == 0, "root는 권한을 무시한다")
    def test_folder_that_cannot_be_opened_is_not_damaged(self):
        state, sub = self.project / ".compass", self.project / "sub"
        state.mkdir(exist_ok=True); sub.mkdir()
        state.chmod(0)
        try:
            r = subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", "n", "status"], cwd=sub, capture_output=True, text=True,
                               env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
        finally:
            state.chmod(0o700)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("미설정", r.stdout)

    def test_damaged_goal_can_be_replaced_by_continuing(self):
        self.run_as("a", "intent", GOAL)
        self.run_as("n", "intent", "x")
        (self.project / ".compass/sessions/n/session.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.run_as("n", "intent", "--continue", "a")[0], 0)
        self.assertEqual(self.saved("n")["true_north"], GOAL)
        (self.project / ".compass/sessions/a/session.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.run_as("m", "intent", "--continue", "a")[0], 1)  # 깨진 목표는 이어올 수 없다

    def test_shown_command_works_from_another_folder(self):
        project, other = self.project.resolve() / "my app", self.project.resolve() / "other"
        project.mkdir(); other.mkdir()
        self.run_as("a", "intent", GOAL, project=project)
        run = lambda *argv, cwd=other: subprocess.run([estc.sys.executable, "-I", str(SCRIPT), "--session", "n", *argv], cwd=cwd, capture_output=True,
                                                      text=True, env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"})
        self.assertIn("`estc.py intent --continue", run("status", cwd=project).stdout)  # 그 폴더에 있으면 짧게 보여 준다
        command = re.search(r"`estc\.py (.+)`", run("--project", str(project), "status").stdout).group(1)
        r = run(*shlex.split(command))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((project / ".compass/sessions/n/session.json").exists())
        self.assertFalse((other / ".compass").exists())

    def test_status_without_a_goal_speaks_the_language_of_the_previous_goal(self):
        for goal, system, word in (("온보딩을 만든다", "en_US.UTF-8", "이전 목표"), ("Build the onboarding flow", "ko_KR.UTF-8", "Previous goal")):
            with mock.patch.dict(os.environ, {"COMPASS_LANG": "", "LC_ALL": system, "LANG": system}):
                self.run_as("a", "intent", goal)
                self.assertIn(word, self.run_as("n", "status")[1])

    def test_labels_of_two_sessions_do_not_overwrite_each_other(self):
        for session, label in (("", "ok"), ("a", "wrong"), ("b", "ok")):
            self.run_as(session, "intent", f"목표 {session}")
            self.check(session)
            self.assertEqual(self.run_as(session, "label", label)[0], 0)
        self.assertEqual({k: r["label"] for k, r in estc.read_labels(self.project).items()}, {1: "ok", ("a", 1): "wrong", ("b", 1): "ok"})
        self.assertIn("[틀림]", self.run_as("a", "label", "list")[1])
        self.run_as("c", "intent", "--continue", "a")
        self.assertIn("[틀림]", self.run_as("c", "label", "list")[1])  # 이어온 판정의 라벨도 그대로 보인다
        self.run_as("a", "label", "export")
        cases = json.loads((self.project / ".compass/labels_export.json").read_text(encoding="utf-8"))["cases"]
        self.assertEqual(len({c["id"] for c in cases}), 3)
        self.assertEqual({c["true_north"] for c in cases}, {"목표", "목표 a", "목표 b"})

    def test_session_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "e"}):
            self.intent()
            self.assertEqual(self.saved("e")["true_north"], GOAL)
            self.run_as("", "intent", "폴더 목표")  # 빈 값이면 환경변수보다 먼저 폴더 목표를 쓴다
        self.assertEqual(json.loads((self.project / ".compass/session.json").read_text(encoding="utf-8"))["true_north"], "폴더 목표")

    def test_bad_session_ids_are_refused(self):
        for bad in ("../x", "a/b", "a b", ".", "_a", "x" * 101):
            self.assertEqual(self.run_as(bad, "intent", "목표")[0], 1, bad)
        self.assertFalse((self.project / ".compass").exists())

    def test_subfolder_finds_this_session_and_shares_settings(self):
        sub = self.project.resolve() / "repo"
        sub.mkdir()
        self.run_as("a", "intent", GOAL)
        self.run_as("b", "intent", "하위의 다른 세션 목표", project=sub)
        run = lambda *argv: subprocess.run([estc.sys.executable, "-I", str(SCRIPT), *argv], cwd=sub, capture_output=True, text=True,
                                           env={"HOME": "/nonexistent", "PATH": "/usr/bin:/bin", "COMPASS_LANG": "ko"}).stdout
        self.assertIn(GOAL, run("--session", "a", "status"))
        (sub / ".compass" / "sessions" / "b" / "session.json").unlink()
        run("--session", "n", "config", "set", "score_min", "0.7")
        self.assertTrue((self.project / ".compass" / "config.json").exists())  # 목표를 정하기 전에도 같은 폴더의 설정을 쓴다
        self.run_as("c", "intent", "하위 목표", project=sub)  # 더 가까운 목표가 있어도 고른 세션의 목표를 찾는다
        out = run("--session", "n", "intent", "--continue", "a")
        self.assertIn(f"목표 위치: 상위 폴더 {self.project.resolve()}", out)
        self.assertNotIn("이 폴더에만", out)
        self.assertEqual(self.saved("n")["true_north"], GOAL)
        run("--session", "n", "intent", "--continue", "c")  # 이 세션의 목표가 상위 폴더에 있어도 거부한다
        self.assertFalse((sub / ".compass/sessions/n").exists())


class TestSkillDocs(unittest.TestCase):
    """SKILL.md는 호출마다 읽히므로 짧게 두고 상세는 references/로 뺐다. 줄이는 과정에서 규칙이 빠지거나 링크가 깨지지 않게 고정한다."""
    ROOT = pathlib.Path(__file__).resolve().parent.parent / "skills" / "compass"

    @classmethod
    def setUpClass(cls):
        cls.core = (cls.ROOT / "SKILL.md").read_text(encoding="utf-8")
        cls.refs = {p.name: p.read_text(encoding="utf-8") for p in sorted((cls.ROOT / "references").glob("*.md"))}
        cls.everything = cls.core + "".join(cls.refs.values())

    def test_core_stays_short(self):
        self.assertLessEqual(len(self.core.splitlines()), 80)
        self.assertLessEqual(len(self.core.encode("utf-8")), 8000)

    def test_frontmatter(self):
        m = re.match(r"---\nname: (\S+)\ndescription: (.+)\n---\n", self.core)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1), "compass")
        self.assertLessEqual(len(m.group(2)), 1024)
        for trigger in ("goal", "check", "status", "Compass", "방향타"):
            self.assertIn(trigger, m.group(2))

    def test_links_resolve_and_every_reference_is_linked(self):
        links = re.findall(r"\]\((references/[^)]+)\)", self.core)
        self.assertEqual(sorted({pathlib.Path(l).name for l in links}), sorted(self.refs))
        for l in links:
            self.assertTrue((self.ROOT / l).is_file(), l)

    def test_rules_the_agent_must_follow_without_reading_references(self):
        must = ["고쳐 쓰지 않고 그대로", "종료 코드", "조용히 통과시키지 않는다", "채팅에 붙여넣", "TLS 검증을 끄거나 완화하지 않는다",
                "작은따옴표 here-doc", "풀어 쓴 문장", "source preview", "`--context-from`에 프로젝트 밖 파일", "사용자가 요청할 때만",
                "명시적으로 말할 때만", "모델 경고", "보안 장치가 아니다", "사용자 표현 그대로", "--context-file",
                "`intent`", "UNVERIFIED", "DRIFT", "CLARIFY", "PASS"]
        for phrase in must:
            self.assertIn(phrase, self.core, phrase)

    def test_every_subcommand_is_documented(self):
        src = (self.ROOT / "scripts" / "estc.py").read_text(encoding="utf-8")
        for name in re.findall(r'sub\.add_parser\("(\w+)"', src):
            self.assertIn(f"estc.py {name}", self.everything, name)

    def test_documented_label_and_config_forms_exist_in_the_cli(self):
        for form in ("label list", "label ok", "label wrong", "label stats", "label suggest", "label export", "label clear --yes",
                     "config set direction", "config set score", "config reset", "config set model", "config set calibrated_model",
                     "source preview", "source add", "source remove", "source auto on|off"):
            self.assertIn(form, self.everything, form)

    def test_stale_confidence_claim_is_corrected(self):
        self.assertIn("신뢰성을 가르는 신호로는 쓸 수 없었다", self.refs["model.md"])

    def test_commands_use_existing_subcommands(self):
        drafts = pathlib.Path(__file__).resolve().parent.parent / "commands"
        text = "".join(p.read_text(encoding="utf-8") for p in drafts.glob("*.md"))
        for name in ("intent", "gate", "status"):
            self.assertIn(f'estc.py" {name}', text)
        self.assertNotIn("mcp__", text)
        self.assertEqual({p.stem for p in drafts.glob("*.md")}, {"goal", "check", "status"})


class TestRetry(Base):
    def run_gate(self, side_effect):
        self.intent()
        with mock.patch.object(estc, "http_request", side_effect=side_effect) as m, \
                mock.patch.object(estc.time, "sleep") as sleep:
            code, out = self.run_cli("gate", "--prompt", "script.md 장면 형식 검증기를 만들어줘", "--json")
        return code, json.loads(out), m.call_count, [c.args[0] for c in sleep.call_args_list]

    def test_429_then_success_retries_with_backoff(self):
        ok = (200, answers_with_model("jev-1.14.0", 0.9, 3.8, "on_track"))
        code, r, calls, sleeps = self.run_gate([(429, "{}"), ok])
        self.assertEqual((code, r["status"], calls, sleeps), (0, "PASS", 2, [0.5]))

    def test_529_twice_then_success(self):
        ok = (200, answers_with_model("jev-1.14.0", 0.9, 3.8, "on_track"))
        code, r, calls, sleeps = self.run_gate([(529, "{}"), (529, "{}"), ok])
        self.assertEqual((r["status"], calls, sleeps), ("PASS", 3, [0.5, 1.5]))

    def test_persistent_429_gives_up_visibly(self):
        code, r, calls, sleeps = self.run_gate([(429, "{}")] * 5)
        self.assertEqual(code, 4)
        self.assertEqual(r["status"], "UNVERIFIED")
        self.assertIn("HTTP 429", r["warning"])
        self.assertIn("재시도 2회 후", r["warning"])
        self.assertEqual((calls, sleeps), (3, [0.5, 1.5]))

    def test_client_errors_are_not_retried(self):
        for status in (400, 401, 413, 422):
            code, r, calls, sleeps = self.run_gate([(status, "{}")] * 3)
            self.assertEqual((r["status"], calls, sleeps), ("UNVERIFIED", 1, []), status)

    def test_transport_error_is_not_retried(self):
        code, r, calls, sleeps = self.run_gate([estc.TransportError("curl 종료 코드 28")] * 3)
        self.assertEqual((r["status"], calls, sleeps), ("UNVERIFIED", 1, []))


class TestExtraHeaders(unittest.TestCase):
    def fake_run(self, seen):
        def run(cmd, input=None, capture_output=None, text=None):
            hdr = cmd[cmd.index("-H") + 1].lstrip("@")
            seen.update(cmd=cmd, content=pathlib.Path(hdr).read_text(), mode=stat.S_IMODE(os.stat(hdr).st_mode), hdr=hdr)
            return subprocess.CompletedProcess(cmd, 0, stdout="{}\n200", stderr="")
        return run

    def test_extra_header_goes_through_the_private_header_file_only(self):
        seen = {}
        with mock.patch.object(estc.subprocess, "run", self.fake_run(seen)):
            estc.http_request("POST", "https://x/y", KEY, {"a": 1}, 5, extra_headers={"TypeSafe-Danger-Zone-Images": "true"})
        self.assertIn("TypeSafe-Danger-Zone-Images: true", seen["content"])
        self.assertIn(KEY, seen["content"])
        self.assertNotIn("Danger-Zone", " ".join(seen["cmd"]))
        self.assertNotIn(KEY, " ".join(seen["cmd"]))
        self.assertEqual(seen["mode"], 0o600)
        self.assertFalse(os.path.exists(seen["hdr"]))

    def test_header_injection_is_rejected(self):
        for name, value in (("X-A\nX-B", "1"), ("X-A", "1\r\nX-B: 2"), ("X:A", "1")):
            with self.assertRaises(estc.TransportError):
                estc.http_request("GET", "https://x/y", KEY, None, 5, extra_headers={name: value})


class TestWork(Base):
    """지난 작업 정리(.compass/work.json)는 같은 목표일 때만 판정에 붙는다."""

    def judge(self, goal, *args):
        self.intent()
        (self.project / ".compass" / "work.json").write_text(json.dumps(
            {"goal": goal or GOAL, "started": 1, "saved": "2026-12-22T17:00:00", "summary": "- 대상: 가입 화면"}), encoding="utf-8")
        with self.stub((200, answers(0.95, 3.8, "on_track"))):
            out = self.run_cli("gate", "--prompt", "이어서 해줘", *args)[1]
        return "가입 화면" in self.sent["body"]["state"].get("work_context", ""), out

    def test_attached_only_for_the_same_goal(self):
        used, out = self.judge(None)
        self.assertTrue(used)
        self.assertIn("지난 작업 정리(12-22 17:00)", out)
        self.assertFalse(self.judge("다른 목표")[0])
        self.assertFalse(self.judge(None, "--no-work")[0])

    def test_clear_direction_but_vague_is_not_pass(self):
        code, out = self.gate((200, answers(0.96, 3.8, "ambiguous")))
        self.assertEqual(code, 3)
        self.assertIn("방향은 맞고 표현만 모호합니다", out)
        self.assertIn("방향은 맞고", self.gate((200, answers(0.8, 3.0, "ambiguous")))[1])  # 기준(0.75, 0.6) 이상
        for direction, score, reason in ((0.7, 3.8, "ambiguous"), (0.96, 1.2, "ambiguous"), (0.96, 3.8, "scope_creep"), (0.96, 3.8, "conflicts_goal")):
            code, out = self.gate((200, answers(direction, score, reason)))
            self.assertEqual(code, 3)
            self.assertNotIn("방향은 맞고", out)

    def test_goal_card_uses_the_plugin_command(self):
        card = estc.render_goal_card('a"<b>')
        self.assertIn('"/compass:goal "', card)
        self.assertIn('value="a&quot;&lt;b&gt;"', card)
        self.assertIn("width:104px;height:104px", card)  # 화면 쪽 스타일이 나침반을 늘리지 못하게 고정
        self.assertNotIn("<rect", card)  # 바탕 없이 대화 화면의 박스를 그대로 쓴다
        self.assertNotIn("<b>", card)


class TestImage(Base):
    def test_svg_pass_and_unverified(self):
        _, out = self.gate((200, answers(0.9, 3.8, "on_track")), "--image")
        svg = (self.project / ".compass" / "rudder.svg").read_text(encoding="utf-8")
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("방향 맞음", svg)
        self.assertIn("이미지:", out)
        self.assertIn("카드:", out)
        self.assertIn("방향 맞음", (self.project / ".compass" / "rudder.html").read_text(encoding="utf-8"))
        self.gate((500, "{}"), "--image")
        self.assertIn("Compass 비활성", (self.project / ".compass" / "rudder.svg").read_text(encoding="utf-8"))

    def test_scores_are_text_only(self):
        svg = estc.render_svg({"status": "PASS", "verified": True, "metrics": {"direction": .9, "alignment": .95},
                               "reason": "on_track", "reason_label": estc.REASON_LABEL["on_track"]}, "목표")
        self.assertIn("방향 0.90 · 부합도 0.95", svg)
        self.assertEqual(svg.count("<rect"), 1)  # 바탕 하나뿐, 주사위 없음

    def test_check_card_matches_text_line(self):
        r = {"status": "CLARIFY", "verified": True, "metrics": {"direction": .7, "alignment": .53}, "reason": "ambiguous",
             "reason_label": estc.REASON_LABEL["ambiguous"], "guide": "<b>대상</b>을 알려 주세요"}
        card = estc.render_check_card(r, "<i>목표</i>")
        for text in ("방향 확인 필요 · 요청 모호", "방향 0.70 · 부합도 0.53", "&lt;b&gt;대상", "목표: &lt;i&gt;목표", "rotate(54 110 110)"):
            self.assertIn(text, card)
        self.assertNotIn("<b>", card)
        off = estc.render_check_card({"status": "UNVERIFIED", "verified": False, "warning": "키 없음"}, None)
        self.assertIn("키 없음", off)
        self.assertNotIn('class="n"', off)

    def test_svg_escapes_goal(self):
        r = {"status": "UNVERIFIED", "verified": False, "warning": "<x>&"}
        svg = estc.render_svg(r, "<script>alert(1)</script>")
        self.assertNotIn("<script>", svg)


class TestGoalCard(Base):
    def test_intent_image_writes_animated_card(self):
        code, out = self.run_cli("intent", "<b>안전한</b> 목표", "--image")
        svg = (self.project / ".compass" / "goal.svg").read_text(encoding="utf-8")
        self.assertEqual(code, 0)
        self.assertIn("🧭 True North 등록: <b>안전한</b> 목표", out)
        self.assertNotIn("<b>", svg)
        self.assertIn("prefers-reduced-motion", svg)
        import xml.etree.ElementTree as ET
        ET.fromstring(svg)
        ET.fromstring(estc.render_goal_svg("가" * 500))

    def test_goal_card_is_half_height_and_text_fits(self):
        import re
        svg = estc.render_goal_svg("가" * 500)
        self.assertIn('viewBox="0 0 420 110"', svg)
        self.assertLessEqual(max(float(y) for y in re.findall(r'<text x="112" y="([\d.]+)"', svg)), 100)

    def test_wrap_breaks_at_spaces(self):
        self.assertEqual(estc._wrap("가나 10분 안에", 9, 3), ["가나 10분", "안에"])
        self.assertEqual(estc._wrap("가나다라마", 4, 2), ["가나", "다…"])

    def test_no_image_by_default(self):
        self.run_cli("intent", "목표")
        self.assertFalse((self.project / ".compass" / "goal.svg").exists())

    def test_default_key_file_is_used_last(self):
        os.environ.pop("JEV_API_KEY")
        self.assertEqual(estc.load_key(self.project), (None, None))
        estc.DEFAULT_KEY_FILE.write_text("sk-home\n")
        self.assertEqual(estc.load_key(self.project)[0], "sk-home")


if __name__ == "__main__":
    unittest.main(verbosity=2)
