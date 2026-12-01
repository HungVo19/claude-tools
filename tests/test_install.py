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


class _StubCheck:
    def assert_only_stub_left(self):
        code = self.home / ".claude-tools" / "telegram"
        self.assertEqual([p.name for p in code.rglob("*")], ["hook.py"])  # for running sessions
        r = subprocess.run([sys.executable, str(code / "hook.py")], input="{}",
                           capture_output=True, text=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, ""))


class InstallTest(_StubCheck, unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.home = Path(self._td.name)
        (self.home / ".claude").mkdir()
        self.settings = self.home / ".claude" / "settings.json"

    def hooks(self):
        return json.loads(self.settings.read_text(encoding="utf-8")).get("hooks", {})

    RESTART_NOTE = "! telegram: restart open Claude Code sessions; until then replies wait in the outbox"

    def test_install_prints_restart_note_on_upgrade(self):
        r1 = run_install(self.home, "telegram")
        self.assertNotIn(self.RESTART_NOTE, r1.stdout)  # first install: nothing to restart
        r2 = run_install(self.home, "telegram")
        self.assertNotIn(self.RESTART_NOTE, r2.stdout)  # nothing changed
        hook = self.home / ".claude-tools" / "telegram" / "hook.py"
        hook.write_text(hook.read_text(encoding="utf-8") + " # old", encoding="utf-8")
        r3 = run_install(self.home, "telegram")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn(self.RESTART_NOTE, r3.stdout)

    def test_install_ignores_pycache_for_restart_note(self):
        run_install(self.home, "telegram")
        pyc = self.home / ".claude-tools" / "telegram" / "bridge" / "__pycache__" / "x.pyc"
        pyc.parent.mkdir(parents=True, exist_ok=True)
        pyc.write_bytes(b"junk")
        r = run_install(self.home, "telegram")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(self.RESTART_NOTE, r.stdout)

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

    def test_users_own_statusline_py_is_not_ours(self):
        mine = {"statusLine": {"type": "command", "command": "python D:/me/tools/statusline.py"}}
        self.settings.write_text(json.dumps(mine), encoding="utf-8")
        r = run_install(self.home, "statusline")
        self.assertIn("replacing existing statusLine: python D:/me/tools/statusline.py", r.stdout)
        run_install(self.home, "--uninstall", "statusline")
        self.assertNotIn("statusLine", json.loads(self.settings.read_text(encoding="utf-8")))
        self.settings.write_text(json.dumps(mine), encoding="utf-8")
        run_install(self.home, "--uninstall", "statusline")  # never ours: left alone
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), mine)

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
        self.assert_only_stub_left()
        run_install(self.home, "telegram")
        run_install(self.home, "--uninstall", "--purge", "telegram")
        self.assertFalse(data.exists())

    def test_full_install_cycle(self):
        foreign = {"theme": "dark",
                   "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo foreign"}]}]}}
        self.settings.write_text(json.dumps(foreign), encoding="utf-8")
        r = run_install(self.home, "--all")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("telegram/hook.py", self.settings.read_text(encoding="utf-8"))
        r = run_install(self.home, "--all")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in r.stdout.splitlines() if "settings.json" in l]
        self.assertTrue(lines)
        for l in lines:
            self.assertIn("(no change)", l)
        data = self.home / ".claude-tools" / "telegram-data"
        (data / "projects.json").write_text("{}", encoding="utf-8")
        r = run_install(self.home, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        after = json.loads(self.settings.read_text(encoding="utf-8"))
        text = json.dumps(after)
        for word in ("telegram", "tg-bridge", "ct-local", "claude-tools"):
            self.assertNotIn(word, text)
        for key in ("enabledPlugins", "extraKnownMarketplaces", "statusLine"):
            self.assertNotIn(key, after)
        self.assertEqual(after, foreign)
        self.assertNotIn("plugin", r.stdout)  # CT_SKIP_PLUGIN_CLI: no plugin CLI calls
        self.assertTrue((data / "projects.json").exists())
        self.assert_only_stub_left()
        r = run_install(self.home, "--uninstall", "--purge")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(data.exists())
        self.assertEqual(json.loads(self.settings.read_text(encoding="utf-8")), foreign)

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


_REAL_RUN = subprocess.run


class FakeCli:
    """Stands in for subprocess.run: records every call, never runs the real claude CLI.
    git (the installer's .gitignore check) still runs for real and is not recorded."""

    def __init__(self, plugins=(), marketplaces=(), fail=()):
        self.calls, self.plugins, self.marketplaces, self.fail = [], list(plugins), list(marketplaces), set(fail)

    def __call__(self, argv, **kw):
        argv = list(argv)
        if argv[:1] == ["git"]:
            return _REAL_RUN(argv, **kw)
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
            return real_edit(d, change)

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

    def test_register_plugin_reenables_when_disabled(self):
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "scope": "user", "enabled": False}])
        out = __import__("io").StringIO()
        with self.patched(cli), __import__("contextlib").redirect_stdout(out):
            self.install.register_plugin(self.swap)
        self.assertEqual(cli.verbs(), ["plugin list", "plugin enable"])
        self.assertIn(PLUGIN_ID, cli.calls[1][0])
        self.assertEqual(out.getvalue(), f"  + plugin tg-bridge re-enabled in {self.swap}\n")

    def test_project_scope_entry_is_not_installed(self):
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "scope": "project", "enabled": True}])
        with self.patched(cli):
            self.install.register_plugin(self.claude)
        self.assertEqual(cli.verbs(), ["plugin list", "plugin marketplace list", "plugin marketplace add",
                                       "plugin install"])
        for _, kw in cli.calls:
            self.assertEqual(Path(kw["cwd"]), self.home)  # never the current project's settings

    def test_absent_scope_counts_as_user(self):
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "enabled": True}])
        with self.patched(cli):
            self.install.register_plugin(self.claude)
        self.assertEqual(cli.verbs(), ["plugin list"])

    def test_json_list_tolerates_notice_lines(self):
        jl = self.install._json_list
        self.assertEqual(jl('[{"id": "a"}]'), [{"id": "a"}])
        self.assertEqual(jl('[warn] cache is stale\n[\n  {"id": "a"}\n]\n'), [{"id": "a"}])
        self.assertEqual(jl('\x1b[33m[warn] x\x1b[0m\n\x1b[32m[{"id": "b"}]\x1b[0m'), [{"id": "b"}])
        self.assertEqual(jl(""), [])
        with self.assertRaises(ValueError):
            jl("[warn] no json here")

    def test_invalid_settings_skips_cli(self):
        self.claude.joinpath("settings.json").write_text("{not json", encoding="utf-8")
        cli = FakeCli()
        with self.patched(cli), self.mock.patch.object(self.install, "config_dirs", lambda: [self.claude]),                 self.mock.patch.object(self.install, "ensure_data_dir", lambda: None):
            self.install.install_telegram(False)
            self.install.uninstall_telegram(False, False)
        self.assertEqual(cli.calls, [])

    def test_uninstall_prunes_empty_plugin_keys(self):
        settings = self.claude / "settings.json"
        hook = {"type": "command", "command": "py", "args": [str(self.home / ".claude-tools/telegram/hook.py")]}
        original = json.dumps({"theme": "dark", "hooks": {"Stop": [{"hooks": [hook]}]},
                               "enabledPlugins": {PLUGIN_ID: True},
                               "extraKnownMarketplaces": {"ct-local": {"source": {"source": "directory"}}}},
                              indent=1).encode()
        settings.write_bytes(original)

        def run(argv, **kw):  # the real CLI empties its own entries but leaves the keys
            data = json.loads(settings.read_text(encoding="utf-8"))
            if "uninstall" in argv:
                data["enabledPlugins"] = {}
            if "remove" in argv:
                data["extraKnownMarketplaces"] = {}
            settings.write_text(json.dumps(data), encoding="utf-8")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

        with self.patched(run), self.mock.patch.object(self.install, "config_dirs", lambda: [self.claude]),                 self.mock.patch.object(self.install, "_BACKED_UP", set()):
            self.install.uninstall_telegram(False, False)
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), {"theme": "dark"})
        self.assertEqual((self.claude / "settings.json.bak").read_bytes(), original)

    def test_prune_keeps_non_empty_plugin_keys(self):
        data = {"enabledPlugins": {"other@m": True}, "extraKnownMarketplaces": {}, "x": {}}
        self.install.prune_plugin_keys(data)
        self.assertEqual(data, {"enabledPlugins": {"other@m": True}, "x": {}})

    def test_monitor_command_escapes_shell_metacharacters(self):
        code = self.home / "we$ird`dir" / "telegram"
        mon_dir = code / "marketplace" / "tg-bridge" / "monitors"
        mon_dir.mkdir(parents=True)
        (mon_dir / "monitors.json").write_bytes(
            (REPO / "telegram" / "marketplace" / "tg-bridge" / "monitors" / "monitors.json").read_bytes())
        with self.mock.patch.object(self.install, "real_python", lambda: 'C:/Py "3"/$x/python.exe'), \
                __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
            self.install.write_monitor_launcher(code, None)
            self.install.fill_monitor_template(code)
        [mon] = json.loads((mon_dir / "monitors.json").read_text(encoding="utf-8"))
        esc = code.as_posix().replace("$", "\\$").replace("`", "\\`")
        self.assertEqual(mon["command"], f'bash "{esc}/run-monitor.sh"')
        self.assertIn(f'exec "C:/Py \\"3\\"/\\$x/python.exe" "{esc}/monitor.py"\n',
                      (code / "run-monitor.sh").read_text(encoding="utf-8"))
        # test_monitor_launcher_runs_under_bash runs it for real under Git Bash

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
            return real_edit(d, change)

        def run(argv, **kw):
            order.append("cli")
            return cli(argv, **kw)

        with self.patched(run), self.mock.patch.object(self.install, "edit_settings", edit), \
                self.mock.patch.object(self.install, "config_dirs", lambda: [self.claude]):
            self.install.uninstall_telegram(False, False)
        self.assertEqual(order, ["settings", "cli", "cli", "settings"])  # hooks, uninstall, remove, prune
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
        code = self.home / ".claude-tools" / "telegram"
        self.assertEqual(mon["command"], f'bash "{(code / "run-monitor.sh").as_posix()}"')
        self.assertNotIn("\\", mon["command"])
        launcher = (code / "run-monitor.sh").read_bytes().decode("utf-8")
        self.assertNotIn("\r", launcher)
        self.assertIn(f'exec "{self.install.real_python()}" "{(code / "monitor.py").as_posix()}"\n', launcher)
        self.assertTrue((mp / ".claude-plugin" / "marketplace.json").exists())
        self.assertTrue((mp / "tg-bridge" / ".claude-plugin" / "plugin.json").exists())
        repo = (REPO / "telegram" / "marketplace" / "tg-bridge" / "monitors" / "monitors.json").read_text(encoding="utf-8")
        self.assertIn("{{LAUNCHER}}", repo)
        self.assertNotIn("PYTHON", repo)

    def _install_tg(self, python, plugins=None):
        if plugins is None:
            plugins = [{"id": PLUGIN_ID, "scope": "user", "enabled": True}]
        cli = FakeCli(plugins=plugins)
        out = __import__("io").StringIO()
        with self.patched(cli), self.mock.patch.object(self.install, "config_dirs", lambda: [self.claude]), \
                self.mock.patch.object(self.install, "ensure_data_dir", lambda: None), \
                self.mock.patch.object(self.install, "real_python", lambda: python), \
                self.mock.patch.object(self.install, "_BACKED_UP", set()), \
                __import__("contextlib").redirect_stdout(out):
            self.install.install_telegram(False)
        return out.getvalue(), cli

    def test_monitor_launcher_rewritten_when_python_changes(self):
        code = self.home / ".claude-tools" / "telegram"
        launcher = code / "run-monitor.sh"
        out1, _ = self._install_tg("C:/Py A/python.exe")
        body = launcher.read_bytes()
        self.assertNotIn(b"\r", body)
        self.assertIn(f'exec "C:/Py A/python.exe" "{(code / "monitor.py").as_posix()}"'.encode(), body)
        self.assertIn("run-monitor.sh", out1)
        out2, _ = self._install_tg("C:/Py A/python.exe")
        self.assertNotIn("run-monitor", out2)  # unchanged: nothing printed for it
        for line in out2.splitlines():
            if "settings.json" in line:
                self.assertIn("(no change)", line)
        out3, _ = self._install_tg("D:/Py B/python.exe")
        self.assertIn('exec "D:/Py B/python.exe"', launcher.read_text(encoding="utf-8"))
        self.assertIn("run-monitor.sh", out3)
        [mon] = json.loads((code / "marketplace" / "tg-bridge" / "monitors" / "monitors.json")
                           .read_text(encoding="utf-8"))
        self.assertNotIn("Py A", mon["command"])
        self.assertNotIn("Py B", mon["command"])
        self.assertNotIn("python", mon["command"].lower())
        self.assertEqual(mon["command"], f'bash "{launcher.as_posix()}"')

    def test_monitor_launcher_runs_under_bash(self):
        bash = __import__("shutil").which("bash")
        if not bash or "system32" in bash.lower():
            self.skipTest("no Git Bash")
        code = self.home / "we$ird`dir" / "telegram"
        mon_dir = code / "marketplace" / "tg-bridge" / "monitors"
        mon_dir.mkdir(parents=True)
        (mon_dir / "monitors.json").write_bytes(
            (REPO / "telegram" / "marketplace" / "tg-bridge" / "monitors" / "monitors.json").read_bytes())
        marker = self.home / "ran.txt"
        (code / "monitor.py").write_text(
            f"import sys; open({str(marker)!r}, 'w').write(__file__)", encoding="utf-8")
        with self.mock.patch.object(self.install, "real_python", lambda: Path(sys.executable).as_posix()), \
                __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
            self.install.write_monitor_launcher(code, None)
            self.install.fill_monitor_template(code)
        [mon] = json.loads((mon_dir / "monitors.json").read_text(encoding="utf-8"))
        r = subprocess.run([bash, "-c", mon["command"]], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(Path(marker.read_text()), code / "monitor.py")

    def test_monitor_launcher_passes_shell_pid_that_reaches_claude(self):
        """Run the way Claude Code runs a monitor (bash -c "... bash launcher"), where
        Git Bash cuts the Windows parent chain: the hinted shell must still lead
        back to this test process."""
        bash = __import__("shutil").which("bash")
        if not bash or "system32" in bash.lower() or not sys.platform.startswith("win"):
            self.skipTest("no Git Bash")
        code = self.home / "telegram"
        code.mkdir(parents=True)
        out = self.home / "hint.txt"
        (code / "monitor.py").write_text(
            "import os, sys\n"
            f"sys.path.insert(0, {str(REPO / 'telegram')!r})\n"
            "from bridge import proc\n"
            "hint = int(os.environ['CT_MONITOR_SHELL_PID'])\n"
            "pids = [hint] + [p for p, _ in proc.ancestors(hint)]\n"
            f"open({str(out)!r}, 'w').write(' '.join(map(str, pids)))\n", encoding="utf-8")
        with self.mock.patch.object(self.install, "real_python", lambda: Path(sys.executable).as_posix()), \
                __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
            self.install.write_monitor_launcher(code, None)
        launcher = (code / "run-monitor.sh").as_posix()
        r = subprocess.run([bash, "-c", f"eval 'bash \"{launcher}\"' < /dev/null"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(os.getpid()), out.read_text().split())

    def test_register_plugin_updates_stale_cached_version(self):
        ver = json.loads((REPO / "telegram" / "marketplace" / "tg-bridge" / ".claude-plugin" / "plugin.json")
                         .read_text(encoding="utf-8"))["version"]
        self.assertNotEqual(ver, "1.0.0")  # bumped: 1.0.0 caches had the python path baked in
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "scope": "user", "enabled": True, "version": "1.0.0"}])
        out = __import__("io").StringIO()
        with self.patched(cli), __import__("contextlib").redirect_stdout(out):
            self.install.register_plugin(self.claude)
        self.assertEqual(cli.verbs(), ["plugin list", "plugin marketplace update", "plugin update"])
        self.assertIn(PLUGIN_ID, cli.calls[-1][0])
        self.assertIn("updated", out.getvalue())
        cli = FakeCli(plugins=[{"id": PLUGIN_ID, "scope": "user", "enabled": True, "version": ver}])
        with self.patched(cli):
            self.install.register_plugin(self.claude)
        self.assertEqual(cli.verbs(), ["plugin list"])

    def _main(self, *argv, windows=False):
        calls = []
        rec = {n: (lambda *a, _n=n, **k: calls.append(_n)) for n in (
            "install_notify", "install_statusline", "install_switch", "install_telegram",
            "uninstall_notify", "uninstall_statusline", "uninstall_switch", "uninstall_telegram")}
        out = __import__("io").StringIO()
        with self.mock.patch.multiple(self.install, WINDOWS=windows, MACOS=False, **rec), \
                self.mock.patch.object(sys, "argv", ["install.py", *argv]), \
                self.mock.patch.object(sys, "platform", "win32" if windows else "linux"), \
                __import__("contextlib").redirect_stdout(out):
            self.install.main()
        return calls, out.getvalue()

    def test_telegram_skipped_off_windows(self):
        line = "telegram: Windows only for now (see telegram/README.md); skipped"
        calls, out = self._main("--all")
        self.assertNotIn("install_telegram", calls)
        self.assertIn("install_notify", calls)
        self.assertEqual(out.count(line), 1)
        self.assertNotIn("Installing telegram", out)
        calls, out = self._main("telegram")
        self.assertEqual(calls, [])
        self.assertIn(line, out)
        calls, out = self._main("--uninstall", "telegram")
        self.assertEqual(calls, ["uninstall_telegram"])
        calls, out = self._main("--all", windows=True)
        self.assertIn("install_telegram", calls)
        self.assertNotIn("skipped", out)

    def test_unix_shim_never_replaces_foreign_file(self):
        bin_dir = self.home / ".local" / "bin"
        bin_dir.mkdir(parents=True)
        own = bin_dir / "tg"
        own.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
        target = self.home / ".claude-tools" / "telegram" / "tg.py"
        out = __import__("io").StringIO()
        with self.mock.patch.object(self.install, "WINDOWS", False), __import__("contextlib").redirect_stdout(out):
            self.install.add_shim("tg", str(target), False)
            self.install.remove_shim("tg", False)
        self.assertEqual(own.read_text(encoding="utf-8"), "#!/bin/sh\necho mine\n")
        self.assertIn("!", out.getvalue())
        self.assertIn(str(own), out.getvalue())
        own.unlink()
        try:
            own.symlink_to(self.home / "elsewhere" / "tg")
        except OSError:
            self.skipTest("no symlink rights")
        with self.mock.patch.object(self.install, "WINDOWS", False), \
                __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
            self.install.add_shim("tg", str(target), False)
            self.install.remove_shim("tg", False)
        self.assertEqual(Path(os.readlink(own)), self.home / "elsewhere" / "tg")
        own.unlink()
        own.symlink_to(self.home / ".claude-tools" / "old" / "tg.py")  # ours: replaced
        with self.mock.patch.object(self.install, "WINDOWS", False), \
                __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
            self.install.add_shim("tg", str(target), False)
        self.assertEqual(Path(os.readlink(own)), target)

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
        import importlib
        import zipfile
        src = (REPO / "build_zip.py").read_text(encoding="utf-8")
        if "__main__" not in src:  # importing it would build into the repo's dist/
            self.fail("build_zip.py builds on import; it needs build(out, root)")
        build_zip = importlib.import_module("build_zip")
        with tempfile.TemporaryDirectory() as td:
            root, out = Path(td) / "repo", Path(td) / "out" / "x.zip"
            (root / "telegram" / "__pycache__").mkdir(parents=True)
            (root / "install.py").write_text("# i", encoding="utf-8")
            (root / "telegram" / "tg.py").write_text("# t", encoding="utf-8")
            for name in (".env", "bot.env", "projects.json", "__pycache__/x.pyc"):
                (root / "telegram" / name).write_text("X=1", encoding="utf-8")
            with __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
                build_zip.build(out=out, root=root)
            names = zipfile.ZipFile(out).namelist()
        self.assertEqual(sorted(names), ["claude-tools/install.py", "claude-tools/telegram/tg.py"])

    def test_zip_in_a_git_checkout_leaves_out_ignored_files(self):
        import importlib
        import shutil
        import subprocess
        import zipfile
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        build_zip = importlib.import_module("build_zip")
        with tempfile.TemporaryDirectory() as td:
            root, out = Path(td) / "repo", Path(td) / "out" / "x.zip"
            (root / "telegram" / "reference").mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / ".gitignore").write_text("telegram/reference/\n", encoding="utf-8")
            (root / "install.py").write_text("# i", encoding="utf-8")
            (root / "gone.py").write_text("# g", encoding="utf-8")
            (root / "telegram" / "reference" / "private.py").write_text("# p", encoding="utf-8")
            (root / "telegram" / "bot.env").write_text("X=1", encoding="utf-8")
            subprocess.run(["git", "-C", str(root), "add", "-f", ".gitignore", "install.py",
                            "gone.py", "telegram/bot.env"], check=True)
            (root / "gone.py").unlink()  # tracked but deleted: skipped
            (root / "telegram" / "new.py").write_text("# n", encoding="utf-8")  # not yet added
            with __import__("contextlib").redirect_stdout(__import__("io").StringIO()):
                build_zip.build(out=out, root=root)
            names = zipfile.ZipFile(out).namelist()
        self.assertEqual(sorted(names), ["claude-tools/.gitignore", "claude-tools/install.py",
                                         "claude-tools/telegram/new.py"])

    def test_install_copy_leaves_out_gitignored_files(self):
        import shutil
        import install
        if not shutil.which("git"):
            self.skipTest("git is not installed")
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td) / "repo" / "telegram", Path(td) / "dst"
            (src / "reference" / "deep").mkdir(parents=True)
            (src / "bridge").mkdir()
            subprocess.run(["git", "init", "-q", str(src.parent)], check=True)
            (src.parent / ".gitignore").write_text("telegram/reference/\n*.log\n", encoding="utf-8")
            for rel in ("hook.py", "bridge/a.py", "bridge/x.log", "reference/p.py",
                        "reference/deep/q.py", "bot.env"):
                (src / rel).write_text("#", encoding="utf-8")
            install.copy_tree(src, dst)
            got = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
            self.assertEqual(got, ["bridge/a.py", "hook.py"])
            # outside a git checkout (an unzipped copy) only the fixed patterns apply
            plain, dst2 = Path(td) / "plain", Path(td) / "dst2"
            shutil.copytree(src, plain, ignore=shutil.ignore_patterns(".git"))
            install.copy_tree(plain, dst2)
            got = sorted(p.relative_to(dst2).as_posix() for p in dst2.rglob("*") if p.is_file())
            self.assertEqual(got, ["bridge/a.py", "bridge/x.log", "hook.py", "reference/deep/q.py",
                                   "reference/p.py"])


if __name__ == "__main__":
    unittest.main()
