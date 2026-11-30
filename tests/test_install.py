import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def run_install(home, *args):
    env = {**os.environ, "USERPROFILE": str(home), "HOME": str(home), "CLAUDE_CONFIG_DIR": "", "CT_SKIP_REGISTRY": "1"}
    return subprocess.run([sys.executable, str(REPO / "install.py"), *args, "--no-path"],
                          env=env, capture_output=True, text=True, timeout=120)


class InstallTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.home = Path(self._td.name)
        (self.home / ".claude").mkdir()
        self.settings = self.home / ".claude" / "settings.json"

    def hooks(self):
        return json.loads(self.settings.read_text(encoding="utf-8")).get("hooks", {})

    def test_install_twice_reports_no_change(self):
        r1 = run_install(self.home, "telegram")
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = run_install(self.home, "telegram")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        lines = [l for l in r2.stdout.splitlines() if "settings.json" in l]
        self.assertTrue(lines)
        for l in lines:
            self.assertIn("(no change)", l)
        h = self.hooks()
        for ev in ("SessionStart", "SessionEnd", "Stop", "Notification", "UserPromptSubmit",
                   "PostToolUse", "PostToolUseFailure", "PermissionRequest"):
            self.assertEqual(len(h[ev]), 1, ev)
        e = h["PermissionRequest"][0]["hooks"][0]
        self.assertEqual(e["timeout"], 86400)
        self.assertEqual(e["onFailure"], "continue")
        self.assertNotIn("onFailure", h["Stop"][0]["hooks"][0])
        self.assertEqual(h["Stop"][0]["hooks"][0]["timeout"], 15)
        self.assertNotIn("\\", e["command"])
        self.assertTrue(e["args"][0].endswith("/.claude-tools/telegram/hook.py"))
        self.assertTrue((self.home / ".claude-tools" / "telegram" / "hook.py").exists())
        self.assertTrue((self.home / ".claude-tools" / "telegram-data").is_dir())

    def test_all_twice_reports_no_change(self):
        run_install(self.home, "--all")
        r = run_install(self.home, "--all")
        lines = [l for l in r.stdout.splitlines() if "settings.json" in l]
        self.assertTrue(lines)
        for l in lines:
            self.assertIn("(no change)", l)

    def test_unrelated_hooks_survive(self):
        foreign = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo foreign"}]}]}}
        self.settings.write_text(json.dumps(foreign), encoding="utf-8")
        run_install(self.home, "telegram")
        self.assertIn({"hooks": [{"type": "command", "command": "echo foreign"}]}, self.hooks()["Stop"])
        self.assertEqual(len(self.hooks()["Stop"]), 2)
        run_install(self.home, "--uninstall", "telegram")
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), foreign)

    def test_bak_holds_original_after_all(self):
        original = json.dumps({"theme": "dark", "hooks": {}}, indent=1).encode()
        self.settings.write_bytes(original)
        r = run_install(self.home, "--all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.home / ".claude" / "settings.json.bak").read_bytes(), original)

    def test_uninstall_keeps_data_unless_purge(self):
        run_install(self.home, "telegram")
        data = self.home / ".claude-tools" / "telegram-data"
        (data / "projects.json").write_text("{}")
        run_install(self.home, "--uninstall", "telegram")
        self.assertTrue((data / "projects.json").exists())
        self.assertFalse((self.home / ".claude-tools" / "telegram").exists())
        run_install(self.home, "telegram")
        run_install(self.home, "--uninstall", "--purge", "telegram")
        self.assertFalse(data.exists())

    @unittest.skipUnless(os.name == "nt", "bin/*.cmd shims are Windows-only")
    def test_switch_uninstall_keeps_tg_shim(self):
        run_install(self.home, "telegram", "switch")
        bin_dir = self.home / ".claude-tools" / "bin"
        self.assertTrue((bin_dir / "tg.cmd").exists())
        self.assertTrue((bin_dir / "switch.cmd").exists())
        self.assertIn(r"..\telegram\tg.py", (bin_dir / "tg.cmd").read_text())
        run_install(self.home, "--uninstall", "switch")
        self.assertTrue((bin_dir / "tg.cmd").exists())
        self.assertFalse((bin_dir / "switch.cmd").exists())
        run_install(self.home, "--uninstall", "telegram")
        self.assertFalse(bin_dir.exists())

    def test_is_ours_matches_args(self):
        import install
        m = install.TELEGRAM_MARKERS
        self.assertTrue(install.is_ours({"command": "C:/Py/python.exe",
                                         "args": ["C:/Users/x/.claude-tools/telegram/hook.py"]}, m))
        self.assertTrue(install.is_ours(r"C:\Users\x\.claude-tools\telegram\hook.py", m))
        self.assertFalse(install.is_ours({"command": "echo", "args": ["hi"]}, m))
        self.assertFalse(install.is_ours({"command": "echo"}, m))

    def _notify(self, payload):
        env = {**os.environ, "CT_NOTIFY_DRY": "1"}
        return subprocess.run([sys.executable, str(REPO / "notify" / "notify.py")],
                              input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=30)

    def test_notify_stop_filter_matches_telegram(self):
        for typ in ("subagent", "workflow", "teammate"):
            r = self._notify({"hook_event_name": "Stop", "background_tasks": [{"type": typ, "status": "running"}]})
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "skip"), typ)
        r = self._notify({"hook_event_name": "Stop", "background_tasks": [{"type": "workflow", "status": "done"}]})
        self.assertEqual(r.stdout.strip(), "notify")
        r = self._notify({"hook_event_name": "Stop", "background_tasks": [{"type": "shell", "status": "running"}]})
        self.assertEqual(r.stdout.strip(), "notify")
        ps = (REPO / "notify" / "notify.ps1").read_text(encoding="utf-8")
        for typ in ("subagent", "workflow", "teammate"):
            self.assertIn(typ, ps)


class SidAndZipTest(unittest.TestCase):
    def test_non_ascii_whoami_does_not_crash_and_no_marker(self):
        import install
        from unittest import mock
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "telegram-data"
            fake = subprocess.CompletedProcess([], 0, stdout=b"\xe9\xff\x81 not csv", stderr=b"")
            with mock.patch.object(install, "DATA_DIR", data), mock.patch.object(install, "WINDOWS", True), \
                    mock.patch.object(install.subprocess, "run", return_value=fake) as run:
                install.ensure_data_dir()
            self.assertTrue(data.is_dir())
            self.assertFalse((data / ".acl-ok").exists())
            self.assertEqual(run.call_count, 1)  # whoami only, icacls never reached

    def test_acl_marker_written_only_after_icacls_ok(self):
        import install
        from unittest import mock
        ok = subprocess.CompletedProcess([], 0, stdout=b'"u","S-1-5-21-1"\r\n', stderr=b"")
        bad = subprocess.CompletedProcess([], 5, stdout=b"", stderr=b"")
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "telegram-data"
            with mock.patch.object(install, "DATA_DIR", data), mock.patch.object(install, "WINDOWS", True):
                with mock.patch.object(install.subprocess, "run", side_effect=[ok, bad]):
                    install.ensure_data_dir()
                self.assertFalse((data / ".acl-ok").exists())
                with mock.patch.object(install.subprocess, "run", side_effect=[ok, ok]):
                    install.ensure_data_dir()
                self.assertTrue((data / ".acl-ok").exists())
                with mock.patch.object(install.subprocess, "run") as run:
                    install.ensure_data_dir()
                run.assert_not_called()

    def test_zip_skips_plain_dotenv(self):
        import zipfile
        env_file = REPO / "telegram" / ".env"
        self.assertFalse(env_file.exists())
        env_file.write_text("X=1")
        try:
            subprocess.run([sys.executable, str(REPO / "build_zip.py")], capture_output=True, check=True, timeout=60)
            names = zipfile.ZipFile(REPO / "dist" / "claude-tools.zip").namelist()
        finally:
            env_file.unlink()
        self.assertFalse([n for n in names if n.endswith(".env")])
        self.assertTrue([n for n in names if n.endswith("install.py")])


if __name__ == "__main__":
    unittest.main()
