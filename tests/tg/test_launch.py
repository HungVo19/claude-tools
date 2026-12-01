import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import launch
from tests.tg.fakes import temp_data_dir

HOME_CLAUDE = str(Path.home() / ".claude")
TRICKY = 'a & b "c" ; %PATH%'


def write_job(d, **over):
    job = {"mode": "new", "project_dir": d, "config_dir": None, "prompt": "hi",
           "session_id": None, "created": time.time()}
    job.update(over)
    p = Path(d) / "job.json"
    p.write_text(json.dumps(job), encoding="utf-8")
    return p


class CleanEnvTests(unittest.TestCase):
    BASE = {"PATH": "x", "CLAUDE_CONFIG_DIR": "C:/old", "CLAUDECODE": "1",
            "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_SSE_PORT": "1",
            "CLAUDE_PROJECT_DIR": "D:/other", "CLAUDE_PROJECT_DIR_X": "keep"}

    def test_clean_env_strips_and_sets(self):
        env = launch.clean_env(dict(self.BASE), "D:/acct2")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "D:/acct2")
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT", "CLAUDE_PROJECT_DIR"):
            self.assertNotIn(k, env)
        self.assertEqual(env["PATH"], "x")
        self.assertEqual(env["CLAUDE_PROJECT_DIR_X"], "keep")

    def test_clean_env_home_claude_removes_variable(self):
        for cfg in (None, HOME_CLAUDE, HOME_CLAUDE.replace("\\", "/") + "/"):
            env = launch.clean_env(dict(self.BASE), cfg)
            self.assertNotIn("CLAUDE_CONFIG_DIR", env, cfg)

    def test_user_set_claude_code_variables_kept(self):
        base = dict(self.BASE, CLAUDE_CODE_GIT_BASH_PATH="D:/git/bash.exe", CLAUDE_PID="7")
        env = launch.clean_env(base, None,
                               persistent={"CLAUDE_CODE_GIT_BASH_PATH": "D:/git/bash.exe",
                                           "CLAUDE_CODE_ENTRYPOINT": "other"})
        self.assertEqual(env["CLAUDE_CODE_GIT_BASH_PATH"], "D:/git/bash.exe")
        for k in ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_PID", "CLAUDECODE"):
            self.assertNotIn(k, env)

    def test_clean_env_does_not_mutate_base(self):
        base = dict(self.BASE)
        launch.clean_env(base, None)
        self.assertEqual(base, self.BASE)


class CommandTests(unittest.TestCase):
    def test_command_for_never_shell_parses(self):
        with mock.patch("shutil.which", return_value="C:/bin/claude.exe"):
            cmd = launch.command_for({"mode": "new", "prompt": TRICKY})
        self.assertEqual(cmd, ["C:/bin/claude.exe", TRICKY])

    def test_command_for_without_prompt_and_resume(self):
        with mock.patch("shutil.which", return_value="C:/bin/claude.exe"):
            self.assertEqual(launch.command_for({"mode": "new", "prompt": ""}), ["C:/bin/claude.exe"])
            self.assertEqual(launch.command_for({"mode": "resume", "session_id": "abc"}),
                             ["C:/bin/claude.exe", "--resume", "abc"])

    def test_command_for_never_runs_a_bare_or_project_claude(self):
        with mock.patch("shutil.which", return_value=None):
            with self.assertRaises(ValueError):
                launch.command_for({"mode": "new", "prompt": ""})
        here = str(Path.cwd() / "claude.cmd")
        with mock.patch("shutil.which", return_value=here):
            with self.assertRaises(ValueError):
                launch.command_for({"mode": "new", "prompt": ""})

    def test_command_for_rejects_bad_job(self):
        for job in ({"mode": "zap"}, {"mode": "resume", "session_id": None},
                    {"mode": "new", "prompt": 5}):
            with self.assertRaises(ValueError):
                launch.command_for(job)

    def test_command_for_refuses_bad_session_id(self):
        for sid in ("", "a b", "a&calc", "../x", "x" * 101, "-flag", "--help", 'a"b', "a%PATH%",
                    "a\nb", 5, None):
            with self.assertRaises(ValueError, msg=repr(sid)):
                launch.command_for({"mode": "resume", "session_id": sid})
        with mock.patch("shutil.which", return_value="C:/npm/claude.cmd"):
            self.assertEqual(launch.command_for({"mode": "resume", "session_id": "ab-12_CD"}),
                             ["C:/npm/claude.cmd", "--resume", "ab-12_CD"])


class MainTests(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.tmp = tempfile.mkdtemp(prefix="ct-launch-")
        self.pause = mock.patch.object(launch, "_pause").start()
        mock.patch("sys.stdout", new_callable=io.StringIO).start()
        self.sig = mock.patch("signal.signal").start()  # never change the test process's handler
        self.addCleanup(mock.patch.stopall)
        self.data = self.enterContext(temp_data_dir())

    def tearDown(self):
        os.chdir(self.cwd)

    def test_launch_deletes_job_file(self):
        job = write_job(self.tmp, prompt=TRICKY, config_dir="D:/acct2")
        with mock.patch("subprocess.call", return_value=0) as call, \
                mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CONFIG_DIR": "C:/old"}):
            rc = launch.main(["--run", str(job)])
        self.assertEqual(rc, 0)
        self.assertFalse(job.exists())
        args, kwargs = call.call_args
        self.assertEqual(args[0][1:], [TRICKY])
        self.assertEqual(kwargs["env"]["CLAUDE_CONFIG_DIR"], "D:/acct2")
        self.assertNotIn("CLAUDECODE", kwargs["env"])
        self.assertNotIn("shell", kwargs)
        self.assertEqual(os.path.normcase(os.getcwd()), os.path.normcase(self.tmp))
        self.pause.assert_not_called()

    def test_stale_job_refused(self):
        job = write_job(self.tmp, created=time.time() - 601)
        with mock.patch("subprocess.call") as call:
            rc = launch.main(["--run", str(job)])
        self.assertNotEqual(rc, 0)
        call.assert_not_called()
        self.assertFalse(job.exists())
        self.pause.assert_called_once()

    def test_job_without_created_refused(self):
        job = write_job(self.tmp)
        data = json.loads(job.read_text(encoding="utf-8"))
        del data["created"]
        job.write_text(json.dumps(data), encoding="utf-8")
        with mock.patch("subprocess.call") as call:
            self.assertNotEqual(launch.main(["--run", str(job)]), 0)
        call.assert_not_called()

    def test_failed_claude_waits_for_enter(self):
        job = write_job(self.tmp)
        with mock.patch("subprocess.call", return_value=3):
            self.assertEqual(launch.main(["--run", str(job)]), 3)
        self.pause.assert_called_once()

    def test_missing_claude_waits_for_enter(self):
        job = write_job(self.tmp)
        with mock.patch("subprocess.call", side_effect=FileNotFoundError()):
            self.assertNotEqual(launch.main(["--run", str(job)]), 0)
        self.pause.assert_called_once()

    def test_bad_arguments(self):
        with mock.patch("subprocess.call") as call:
            self.assertNotEqual(launch.main([]), 0)
            self.assertNotEqual(launch.main(["--run", str(Path(self.tmp) / "none.json")]), 0)
        call.assert_not_called()

    def test_sigint_ignored_before_claude_runs(self):
        import signal
        job = write_job(self.tmp)
        order = []
        self.sig.side_effect = lambda *a: order.append(("signal",) + a)
        with mock.patch("subprocess.call", side_effect=lambda *a, **k: order.append("call") or 0):
            launch.main(["--run", str(job)])
        self.assertEqual(order, [("signal", signal.SIGINT, signal.SIG_IGN), "call"])

    def run_with_claude(self, exe, **over):
        over.setdefault("project_id", "0123456789ab")
        job = write_job(self.tmp, prompt=TRICKY, **over)
        with mock.patch("shutil.which", return_value=exe), \
                mock.patch("subprocess.call", return_value=0) as call, \
                mock.patch.dict(os.environ, {"CT_PENDING_PROMPT_FILE": "C:/stray.txt"}):
            self.assertEqual(launch.main(["--run", str(job)]), 0)
        return call.call_args

    def test_batch_claude_gets_prompt_through_pending_file(self):
        args, kwargs = self.run_with_claude("C:/npm/claude.CMD")
        self.assertEqual(args[0], ["C:/npm/claude.CMD"])
        pending = Path(kwargs["env"]["CT_PENDING_PROMPT_FILE"])
        self.assertEqual(pending.read_text(encoding="utf-8"), TRICKY)
        self.assertEqual(pending.parent, self.data / "0123456789ab" / "pending")
        self.assertEqual(pending.stem, "job")

    def test_bat_claude_too(self):
        args, kwargs = self.run_with_claude("C:/x/claude.bat")
        self.assertEqual(args[0], ["C:/x/claude.bat"])
        self.assertIn("CT_PENDING_PROMPT_FILE", kwargs["env"])

    def test_exe_claude_gets_prompt_as_argument(self):
        args, kwargs = self.run_with_claude("C:/bin/claude.exe")
        self.assertEqual(args[0], ["C:/bin/claude.exe", TRICKY])
        self.assertNotIn("CT_PENDING_PROMPT_FILE", kwargs["env"])  # a stray inherited one is dropped
        self.assertFalse((self.data / "0123456789ab" / "pending").exists())

    def test_dash_prompt_never_becomes_a_flag(self):
        for prompt in ("--dangerously-skip-permissions", "  -p hi", "-"):
            job = write_job(self.tmp, prompt=prompt, project_id="0123456789ab")
            with mock.patch("shutil.which", return_value="C:/bin/claude.exe"), \
                    mock.patch("subprocess.call", return_value=0) as call:
                self.assertEqual(launch.main(["--run", str(job)]), 0)
            args, kwargs = call.call_args
            self.assertEqual(args[0], ["C:/bin/claude.exe"], prompt)
            pending = Path(kwargs["env"]["CT_PENDING_PROMPT_FILE"])
            self.assertEqual(pending.read_text(encoding="utf-8"), prompt)
            pending.unlink()

    def test_batch_claude_without_prompt_writes_nothing(self):
        job = write_job(self.tmp, prompt="", project_id="0123456789ab")
        with mock.patch("shutil.which", return_value="C:/npm/claude.cmd"), \
                mock.patch("subprocess.call", return_value=0) as call:
            launch.main(["--run", str(job)])
        self.assertEqual(call.call_args[0][0], ["C:/npm/claude.cmd"])
        self.assertNotIn("CT_PENDING_PROMPT_FILE", call.call_args[1]["env"])

    def test_batch_claude_computes_project_id_when_missing(self):
        from bridge import paths
        args, kwargs = self.run_with_claude("C:/npm/claude.cmd", project_id=None)
        want = paths.project_id(paths.project_root(self.tmp))
        self.assertEqual(Path(kwargs["env"]["CT_PENDING_PROMPT_FILE"]).parent.parent.name, want)


if __name__ == "__main__":
    unittest.main()
