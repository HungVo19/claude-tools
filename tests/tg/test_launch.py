import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import launch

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
            "CLAUDE_PROJECT_DIR_X": "keep"}

    def test_clean_env_strips_and_sets(self):
        env = launch.clean_env(dict(self.BASE), "D:/acct2")
        self.assertEqual(env["CLAUDE_CONFIG_DIR"], "D:/acct2")
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SSE_PORT"):
            self.assertNotIn(k, env)
        self.assertEqual(env["PATH"], "x")
        self.assertEqual(env["CLAUDE_PROJECT_DIR_X"], "keep")

    def test_clean_env_home_claude_removes_variable(self):
        for cfg in (None, HOME_CLAUDE, HOME_CLAUDE.replace("\\", "/") + "/"):
            env = launch.clean_env(dict(self.BASE), cfg)
            self.assertNotIn("CLAUDE_CONFIG_DIR", env, cfg)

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
        with mock.patch("shutil.which", return_value=None):
            self.assertEqual(launch.command_for({"mode": "new", "prompt": ""}), ["claude"])
            self.assertEqual(launch.command_for({"mode": "resume", "session_id": "abc"}),
                             ["claude", "--resume", "abc"])

    def test_command_for_rejects_bad_job(self):
        for job in ({"mode": "zap"}, {"mode": "resume", "session_id": None},
                    {"mode": "new", "prompt": 5}):
            with self.assertRaises(ValueError):
                launch.command_for(job)


class MainTests(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.tmp = tempfile.mkdtemp(prefix="ct-launch-")
        self.pause = mock.patch.object(launch, "_pause").start()
        mock.patch("sys.stdout", new_callable=io.StringIO).start()
        self.addCleanup(mock.patch.stopall)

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


if __name__ == "__main__":
    unittest.main()
