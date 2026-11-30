import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from bridge import paths


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=cwd, check=True, capture_output=True)


class ProjectRootTests(unittest.TestCase):
    def test_project_root_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            repo = os.path.join(tmp, "repo")
            os.makedirs(os.path.join(repo, "sub"))
            git(repo, "init", "-q")
            git(repo, "commit", "-q", "--allow-empty", "-m", "init")
            wt = os.path.join(tmp, "wt")
            git(repo, "worktree", "add", "-q", wt, "-b", "wt")
            want = paths.project_id(paths.project_root(repo))
            variants = [os.path.join(repo, "sub"), wt]
            if os.name == "nt":
                variants += [repo.upper().replace("/", "\\"), repo.replace("\\", "/").upper()]
            for variant in variants:
                self.assertEqual(paths.project_id(paths.project_root(variant)), want, variant)
            plain = os.path.join(tmp, "plain")
            os.makedirs(plain)
            root = paths.project_root(plain)
            self.assertEqual(os.path.normcase(root), os.path.normcase(plain.replace("\\", "/")))
            self.assertNotIn("\\", root)

    def test_project_id_shape(self):
        pid = paths.project_id("C:/x")
        self.assertEqual(len(pid), 12)
        int(pid, 16)

    def test_data_dir_env(self):
        old = os.environ.get("CT_TELEGRAM_DATA")
        os.environ["CT_TELEGRAM_DATA"] = "/tmp/zz"
        try:
            self.assertEqual(paths.data_dir(), Path("/tmp/zz"))
            self.assertEqual(paths.state_dir("abc"), Path("/tmp/zz") / "abc")
        finally:
            if old is None:
                os.environ.pop("CT_TELEGRAM_DATA")
            else:
                os.environ["CT_TELEGRAM_DATA"] = old


if __name__ == "__main__":
    unittest.main()
