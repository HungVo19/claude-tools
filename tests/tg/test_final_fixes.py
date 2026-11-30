"""Final-review fixes: one state dir per project, replace retries, SessionStart secret."""
import json
import os
import re
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import hook
from bridge import config, fsutil, leader, paths, state
from tests.tg.fakes import FakeApi, make_payload, temp_data_dir

PROC = (4242, 1000)
_REAL_REPLACE = os.replace


def _not_git(d):
    try:
        r = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=d,
                           capture_output=True, text=True, timeout=10)
    except Exception:
        return False
    return r.returncode != 0 and "not a git repository" in (r.stderr or "").lower()


def _run(payload, proc=PROC):
    return hook.main(json.dumps(payload), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                     api_factory=lambda token: FakeApi(), proc_info=proc)


class StateForTests(unittest.TestCase):
    def test_state_for_uses_project_root(self):
        with temp_data_dir():
            p = config.Project("D:/x/root", "r", "1:T", 7)
            st = state.state_for(p)
            self.assertIsInstance(st, state.ProjectState)
            self.assertEqual(st.dir, paths.state_dir(paths.project_id("D:/x/root")))

    def test_nongit_subfolder_session_uses_leader_state_dir(self):
        with temp_data_dir(), tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            sub = os.path.join(root, "sub")
            os.makedirs(sub)
            if not _not_git(root):
                self.skipTest("temp dir is inside a git repo")
            key = paths.project_root(root)
            project = config.Project(key, "p", "123:TOK", 77)
            config.save(config.Config(5, {key: project}))
            env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
            seen = {}

            def waiter_stub(p, proj, st, s, api, **kw):
                seen["dir"] = st.dir
                return ""

            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(hook.waiter, "handle_permission", waiter_stub):
                start = make_payload("SessionStart", source="startup", cwd=sub)
                out = _run(start)
                self.assertTrue(out)
                perm = make_payload("PermissionRequest", session_id=start["session_id"], cwd=sub,
                                    tool_name="Bash", tool_input={"command": "ls"})
                _run(perm)
            lead = leader.BotWorker(project, config.load, threading.Event())
            self.assertIsNotNone(lead.st.get_session(start["session_id"]))
            self.assertEqual(seen.get("dir"), lead.st.dir)
            self.assertEqual(lead.st.dir, state.state_for(project).dir)


class ClaudeProjectDirTests(unittest.TestCase):
    def test_project_dir_fallback_when_not_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.realpath(tmp)
            sub = os.path.join(root, "a", "b")
            os.makedirs(sub)
            if not _not_git(root):
                self.skipTest("temp dir is inside a git repo")
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": root}):
                self.assertEqual(os.path.normcase(paths.project_root(sub)),
                                 os.path.normcase(root.replace("\\", "/")))
                self.assertEqual(paths.project_root_checked(sub)[1], True)
            other = os.path.join(root, "a")
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": sub}):  # cwd outside it
                self.assertEqual(os.path.normcase(paths.project_root(other)),
                                 os.path.normcase(other.replace("\\", "/")))
            with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": root + "x"}):  # a prefix, not a parent
                self.assertEqual(os.path.normcase(paths.project_root(sub)),
                                 os.path.normcase(sub.replace("\\", "/")))


def _flaky(n_fail, calls):
    def rep(src, dst):
        calls.append((str(src), str(dst)))
        if len(calls) <= n_fail:
            raise PermissionError(5, "Access is denied")
        return _REAL_REPLACE(src, dst)
    return rep


class ReplaceRetryTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.enterContext(mock.patch.object(fsutil, "time", mock.Mock(sleep=self.sleeps.append), create=True))

    def test_atomic_write_retries_permission_error(self):
        with temp_data_dir() as d:
            calls = []
            with mock.patch("os.replace", _flaky(2, calls)):
                fsutil.atomic_write_json(d / "a.json", {"x": 1})
            self.assertEqual(fsutil.read_json(d / "a.json"), {"x": 1})
            self.assertEqual(len(calls), 3)
            self.assertEqual(len(self.sleeps), 2)
            for s in self.sleeps:
                self.assertTrue(0.01 <= s <= 0.05, s)
            self.assertEqual(list(d.glob("*.tmp*")), [])

    def test_atomic_write_gives_up(self):
        with temp_data_dir() as d:
            calls = []
            with mock.patch("os.replace", _flaky(10 ** 6, calls)):
                with self.assertRaises(PermissionError):
                    fsutil.atomic_write_json(d / "a.json", {"x": 1})
            self.assertEqual(len(calls), fsutil.REPLACE_TRIES)
            self.assertGreaterEqual(fsutil.REPLACE_TRIES, 10)
            self.assertFalse((d / "a.json").exists())
            self.assertEqual(list(d.glob("*.tmp*")), [])

    def test_put_resume_text_retries(self):
        with temp_data_dir():
            st = state.ProjectState("p")
            calls = []
            with mock.patch("os.replace", _flaky(2, calls)):
                self.assertTrue(st.put_resume_text("s1", "hello"))
            self.assertEqual(len(calls), 3)
            self.assertEqual(st.take_resume_text("s1"), "hello")

    def test_temp_names_unique_per_write(self):
        with temp_data_dir() as d:
            calls = []
            with mock.patch("os.replace", _flaky(0, calls)):
                fsutil.atomic_write_json(d / "a.json", 1)
                fsutil.atomic_write_json(d / "a.json", 2)
                state.ProjectState("p").put_resume_text("s1", "a")
                state.ProjectState("p").put_resume_text("s1", "b")
            self.assertNotEqual(calls[0][0], calls[1][0])
            self.assertNotEqual(calls[2][0], calls[3][0])


class SessionStartSecretTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(fsutil, "time", mock.Mock(sleep=lambda s: None), create=True))

    def _setup(self):
        root = paths.project_root(os.getcwd())
        config.save(config.Config(5, {root: config.Project(root, "p", "123:TOK", 77)}))
        return state.ProjectState(paths.project_id(root))

    def test_secret_in_first_session_write(self):
        with temp_data_dir():
            st = self._setup()
            writes, updates = [], []
            real_put, real_upd = state.ProjectState.put_session, state.ProjectState.update_session

            def put(self_, info):
                writes.append(dict(info))
                return real_put(self_, info)

            def upd(self_, sid, **f):
                updates.append(f)
                return real_upd(self_, sid, **f)

            with mock.patch.object(state.ProjectState, "put_session", put), \
                    mock.patch.object(state.ProjectState, "update_session", upd):
                p = make_payload("SessionStart", source="startup")
                out = _run(p)
            secret = st.get_session(p["session_id"])["secret"]
            self.assertTrue(re.fullmatch(r"[0-9a-f]{16}", secret))
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0]["secret"], secret)
            self.assertFalse([u for u in updates if "secret" in u])
            self.assertIn("[%s]" % secret, json.loads(out)["hookSpecificOutput"]["additionalContext"])

    def test_resume_keeps_stored_secret(self):
        with temp_data_dir():
            st = self._setup()
            p = make_payload("SessionStart", source="startup")
            _run(p)
            first = st.get_session(p["session_id"])["secret"]
            out = _run(dict(p, source="resume"))
            self.assertEqual(st.get_session(p["session_id"])["secret"], first)
            self.assertIn("[%s]" % first, out)

    def test_failed_write_still_prints_context(self):
        with temp_data_dir():
            self._setup()
            tried = []

            def put(self_, info):
                tried.append(info.get("secret"))
                raise PermissionError(5, "Access is denied")

            with mock.patch.object(state.ProjectState, "put_session", put):
                out = _run(make_payload("SessionStart", source="startup"))
            self.assertTrue(out)
            ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            m = re.search(r"\[([0-9a-f]{16})\]", ctx)
            self.assertTrue(m)
            self.assertEqual(tried, [m.group(1)])  # the secret we tried to store


if __name__ == "__main__":
    unittest.main()
