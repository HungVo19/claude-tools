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
    env = {**os.environ, "USERPROFILE": str(home), "HOME": str(home), "CLAUDE_CONFIG_DIR": "", "CT_SKIP_REGISTRY": "1",
           "CT_SKIP_PLUGIN_CLI": "1"}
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


PLUGIN_ID = "tg-bridge@ct-local"


class FakeCli:
    """Stands in for subprocess.run: records every call, never runs the real claude CLI."""

    def __init__(self, plugins=(), marketplaces=(), fail=()):
        self.calls, self.plugins, self.marketplaces, self.fail = [], list(plugins), list(marketplaces), set(fail)

    def __call__(self, argv, **kw):
        argv = list(argv)
        self.calls.append((argv, kw))
        words = tuple(argv[1:])
        out = ""
        if words[:2] == ("plugin", "list"):
            out = json.dumps(self.plugins)
        elif words[:3] == ("plugin", "marketplace", "list"):
            out = json.dumps(self.marketplaces)
        rc = 1 if any(f in words for f in self.fail) else 0
        return subprocess.CompletedProcess(argv, rc, stdout=out, stderr="boom" if rc else "")

    def verbs(self):
        """Each call as its subcommand words, e.g. 'plugin marketplace add'."""
        out = []
        for argv, _ in self.calls:
            words = [w for i, w in enumerate(argv[1:], 1)
                     if not w.startswith("-") and argv[i - 1] not in ("--scope", "-s")]
            n = 3 if words[1:2] == ["marketplace"] else 2
            out.append(" ".join(words[:n]))
        return out


class PluginTest(unittest.TestCase):
    def setUp(self):
        import install
        from unittest import mock
        self.install, self.mock = install, mock
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name)
        self.claude = self.home / ".claude"
        self.claude.mkdir()
        self.swap = self.home / ".claude-swap-backup" / "sessions" / "acct1"
        self.swap.mkdir(parents=True)
        dest = self.home / ".claude-tools"
        env = {k: v for k, v in os.environ.items() if k != "CT_SKIP_PLUGIN_CLI"}
        env.update({"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CONFIG_DIR": str(self.swap)})
        for p in (mock.patch.object(install, "HOME", self.home), mock.patch.object(install, "DEST", dest),
                  mock.patch.object(install, "DATA_DIR", dest / "telegram-data"),
                  mock.patch.object(install, "WIN_BIN", dest / "bin"),
                  mock.patch.object(install, "UNIX_BIN", self.home / ".local" / "bin"),
                  mock.patch.object(install, "_CLI_WARNED", False, create=True),
                  mock.patch.dict(os.environ, env, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def patched(self, cli, which="C:/bin/claude.exe"):
        m = self.mock
        stack = __import__("contextlib").ExitStack()
        stack.enter_context(m.patch.object(self.install.subprocess, "run", cli))
        stack.enter_context(m.patch.object(self.install.shutil, "which", lambda name: which))
        return stack

    def test_register_plugin_runs_cli_after_settings(self):
        cli, order = FakeCli(), []
        real_edit = self.install.edit_settings

        def edit(d, change):
            order.append(("settings", str(d)))
            real_edit(d, change)

        def run(argv, **kw):
            order.append(("cli", " ".join(a for a in argv[1:] if not a.startswith("-"))))
            return cli(argv, **kw)

        with self.patched(run), self.mock.patch.object(self.install, "edit_settings", edit), \
                self.mock.patch.object(self.install, "config_dirs", lambda: [self.claude]), \
                self.mock.patch.object(self.install, "ensure_data_dir", lambda: None):
            self.install.install_telegram(False)
        kinds = [o[0] if o[0] == "settings" else o[1] for o in order]
        self.assertIn("settings", kinds)
        add = next(i for i, k in enumerate(kinds) if k.startswith("plugin marketplace add"))
        inst = next(i for i, k in enumerate(kinds) if k.startswith("plugin install"))
        self.assertLess(kinds.index("settings"), add)
        self.assertLess(add, inst)
        argv = next(a for a, _ in cli.calls if a[1:3] == ["plugin", "install"])
        self.assertIn(PLUGIN_ID, argv)
        self.assertEqual(argv[argv.index("--scope") + 1] if "--scope" in argv else argv[argv.index("-s") + 1], "user")
        add_argv = next(a for a, _ in cli.calls if a[1:4] == ["plugin", "marketplace", "add"])
        self.assertEqual(Path(add_argv[-1]), self.home / ".claude-tools" / "telegram" / "marketplace")
        for _, kw in cli.calls:
            self.assertEqual(kw.get("timeout"), 60)

    def test_register_plugin_skips_when_installed(self):
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "scope": "user", "enabled": True}])
        with self.patched(cli):
            self.install.register_plugin(self.claude)
        self.assertEqual(cli.verbs(), ["plugin list"])

    def test_register_plugin_reinstalls_when_disabled(self):
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "scope": "user", "enabled": False}])
        with self.patched(cli):
            self.install.register_plugin(self.claude)
        self.assertIn("plugin install", cli.verbs())

    def test_register_plugin_env_per_config_dir(self):
        cli = FakeCli()
        with self.patched(cli):
            self.install.register_plugin(self.claude)
            self.install.register_plugin(self.swap)
        n = len(cli.calls) // 2
        home_envs = [kw["env"] for _, kw in cli.calls[:n]]
        swap_envs = [kw["env"] for _, kw in cli.calls[n:]]
        for env in home_envs:
            self.assertNotIn("CLAUDE_CONFIG_DIR", env)
        for env in swap_envs:
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], str(self.swap))
        for env in home_envs + swap_envs:
            self.assertNotIn("CLAUDECODE", env)
            self.assertFalse([k for k in env if k.startswith("CLAUDE_CODE_")])
            self.assertIn("PATH", {k.upper() for k in env})

    def test_register_plugin_readds_moved_marketplace(self):
        cli = FakeCli(marketplaces=[{"name": "ct-local", "source": "directory", "path": "D:/old/marketplace"}])
        with self.patched(cli):
            self.install.register_plugin(self.claude)
        v = cli.verbs()
        self.assertLess(v.index("plugin marketplace remove"), v.index("plugin marketplace add"))

    def test_register_plugin_missing_cli_warns_once(self):
        cli = FakeCli()
        out = __import__("io").StringIO()
        with self.patched(cli, which=None), __import__("contextlib").redirect_stdout(out):
            self.install.register_plugin(self.claude)
            self.install.register_plugin(self.swap)
            self.install.unregister_plugin(self.claude)
        self.assertEqual(cli.calls, [])
        self.assertEqual(out.getvalue().count("!"), 1)
        self.assertIn("claude", out.getvalue())

    def test_register_plugin_failure_only_warns(self):
        out = __import__("io").StringIO()
        with __import__("contextlib").redirect_stdout(out):
            with self.patched(FakeCli(fail={"install"})):
                self.install.register_plugin(self.claude)

            def timeout(argv, **kw):
                raise subprocess.TimeoutExpired(argv, 60)
            with self.patched(timeout):
                self.install.register_plugin(self.claude)
                self.install.unregister_plugin(self.claude)
        self.assertIn("!", out.getvalue())
        self.assertNotIn("+ plugin", out.getvalue())

    def test_register_plugin_prints_one_line(self):
        out = __import__("io").StringIO()
        with self.patched(FakeCli()), __import__("contextlib").redirect_stdout(out):
            self.install.register_plugin(self.swap)
        self.assertEqual(out.getvalue(), f"  + plugin tg-bridge in {self.swap}\n")

    def test_skip_env_makes_cli_noop(self):
        cli = FakeCli()
        out = __import__("io").StringIO()
        with self.patched(cli), self.mock.patch.dict(os.environ, {"CT_SKIP_PLUGIN_CLI": "1"}), \
                __import__("contextlib").redirect_stdout(out):
            self.install.register_plugin(self.claude)
            self.install.unregister_plugin(self.claude)
        self.assertEqual((cli.calls, out.getvalue()), ([], ""))

    def test_unregister_plugin_after_settings(self):
        cli, order = FakeCli(), []
        real_edit = self.install.edit_settings

        def edit(d, change):
            order.append("settings")
            real_edit(d, change)

        def run(argv, **kw):
            order.append("cli")
            return cli(argv, **kw)

        with self.patched(run), self.mock.patch.object(self.install, "edit_settings", edit), \
                self.mock.patch.object(self.install, "config_dirs", lambda: [self.claude]):
            self.install.uninstall_telegram(False, False)
        self.assertEqual(order, ["settings", "cli", "cli"])
        self.assertEqual(cli.verbs(), ["plugin uninstall", "plugin marketplace remove"])
        argvs = [a for a, _ in cli.calls]
        self.assertIn(PLUGIN_ID, argvs[0])
        self.assertIn("ct-local", argvs[1])

    def test_unregister_quiet_when_already_gone(self):
        def run(argv, **kw):
            return subprocess.CompletedProcess(argv, 1, stdout='Failed: Plugin "tg-bridge@ct-local" not found', stderr="")
        out = __import__("io").StringIO()
        with self.patched(run), __import__("contextlib").redirect_stdout(out):
            self.install.unregister_plugin(self.claude)
        self.assertEqual(out.getvalue(), "")
        out = __import__("io").StringIO()
        with self.patched(FakeCli(fail={"uninstall"})), __import__("contextlib").redirect_stdout(out):
            self.install.unregister_plugin(self.claude)
        self.assertIn("! plugin uninstall", out.getvalue())

    def test_monitor_template_filled(self):
        r = run_install(self.home, "telegram")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("plugin", r.stdout)  # CT_SKIP_PLUGIN_CLI: no CLI, no message
        mp = self.home / ".claude-tools" / "telegram" / "marketplace"
        text = (mp / "tg-bridge" / "monitors" / "monitors.json").read_text(encoding="utf-8")
        self.assertNotIn("{{", text)
        [mon] = json.loads(text)
        self.assertEqual(mon["name"], "telegram")
        monitor = (self.home / ".claude-tools" / "telegram" / "monitor.py").as_posix()
        self.assertIn(f'"{monitor}"', mon["command"])
        self.assertTrue(mon["command"].startswith(self.install.real_python()))
        self.assertNotIn("\\", mon["command"])
        self.assertTrue((mp / ".claude-plugin" / "marketplace.json").exists())
        self.assertTrue((mp / "tg-bridge" / ".claude-plugin" / "plugin.json").exists())
        repo = (REPO / "telegram" / "marketplace" / "tg-bridge" / "monitors" / "monitors.json").read_text(encoding="utf-8")
        self.assertIn("{{PYTHON}}", repo)
        self.assertIn("{{MONITOR}}", repo)

    @unittest.skipUnless(os.environ.get("CT_RUN_CLI_TESTS") == "1", "runs the real claude CLI (validate only)")
    def test_installed_marketplace_validates(self):
        import shutil as sh
        r = run_install(self.home, "telegram")
        self.assertEqual(r.returncode, 0, r.stderr)
        mp = self.home / ".claude-tools" / "telegram" / "marketplace"
        for d in (mp, mp / "tg-bridge"):
            v = subprocess.run([sh.which("claude"), "plugin", "validate", str(d)], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(v.returncode, 0, v.stdout + v.stderr)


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
