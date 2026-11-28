"""Tests for skills/cleanup/cleanup.py and skills/phase/trustcheck.py: repositories made in a temporary folder,
with a made-up Claude Code folder beside them.

    python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"


class Repos(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name).resolve() / "ws"
        self.config = self.ws.parent / "config"
        self.repo = self.ws / "repo"
        self.repo.mkdir(parents=True)
        self.config.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        self.tree = self.repo / ".claude" / "worktrees" / "wt"
        self.git("worktree", "add", "-q", str(self.tree), "-b", "worktree-wt")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True)

    def run_script(self, script, *args, cwd=None):
        env = {**os.environ, "CLAUDE_CONFIG_DIR": str(self.config)}
        return subprocess.run([sys.executable, str(SKILLS / script), *args], cwd=cwd or self.repo, env=env, capture_output=True, text=True)

    def job(self, id, text):
        (self.config / "jobs" / id).mkdir(parents=True)
        (self.config / "jobs" / id / "state.json").write_text(text)


class Cleanup(Repos):
    def clean(self, *args):
        return self.run_script("cleanup/cleanup.py", "--keep-servers", *args, "wt").stdout

    def test_a_merged_worktree_with_no_session_goes(self):
        self.assertIn("would remove wt", self.clean())
        self.assertIn("removed wt", self.clean("--apply"))
        self.assertFalse(self.tree.exists())

    def test_a_worktree_a_background_session_starts_in_is_kept_and_the_session_named(self):
        for state in ("working", "done", "failed", "stopped"):
            with self.subTest(state=state):
                id = {"working": "aaaa1111", "done": "bbbb2222", "failed": "cccc3333", "stopped": "dddd4444"}[state]
                self.job(id, json.dumps({"state": state, "name": "docs · phase 2", "cwd": str(self.tree)}))
                said = self.clean("--apply")
                self.assertTrue(self.tree.exists())
                self.assertIn("kept wt", said)
                self.assertIn(f"{id} (docs · phase 2, {state})", said)
                self.assertIn(f"claude rm {id}", said)
                (self.config / "jobs" / id / "state.json").unlink()

    def test_a_folder_below_the_worktree_counts_and_one_beside_it_does_not(self):
        self.job("aaaa1111", json.dumps({"state": "done", "cwd": str(self.tree / "src")}))
        self.assertIn("kept wt", self.clean())
        (self.config / "jobs" / "aaaa1111" / "state.json").write_text(json.dumps({"state": "done", "cwd": str(self.tree) + "-2"}))
        self.assertIn("would remove wt", self.clean())

    def test_a_session_that_starts_elsewhere_and_only_worked_in_it_does_not_keep_it(self):
        self.job("aaaa1111", json.dumps({"state": "done", "cwd": str(self.ws), "worktreePath": str(self.tree)}))
        self.assertIn("would remove wt", self.clean())

    def test_records_that_cannot_be_read_are_passed_over(self):
        for n, text in enumerate(("{", "[]", "{}", '{"cwd": 3}', "null")):
            self.job(f"aaaa000{n}", text)
        self.assertIn("would remove wt", self.clean())


class TrustCheck(Repos):
    def check(self, trusted, folder):
        (self.config / ".claude.json").write_text(json.dumps({"projects": {str(p): {"hasTrustDialogAccepted": True} for p in trusted}}))
        return self.run_script("phase/trustcheck.py", str(folder))

    # What `claude --bg` does in the same places, as seen in 2.1.332.
    def test_trust_above_the_repo_does_not_reach_into_it(self):
        for folder in (self.repo, self.tree):
            done = self.check([self.ws], folder)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn(f"cd {self.repo} && claude", done.stdout)

    def test_trust_in_the_repo_covers_it_and_its_worktrees(self):
        for folder in (self.repo, self.tree):
            self.assertEqual(self.check([self.ws, self.repo], folder).returncode, 0)

    def test_a_declined_prompt_is_not_trust(self):
        self.check([], self.repo)
        (self.config / ".claude.json").write_text(json.dumps({"projects": {str(self.repo): {"hasTrustDialogAccepted": False}}}))
        self.assertEqual(self.run_script("phase/trustcheck.py", str(self.repo)).returncode, 1)

    def test_what_cannot_be_told_is_never_called_trusted(self):
        self.assertEqual(self.check([self.ws], self.ws).returncode, 2)       # no repository
        for text in ("{", "[]", "{}", '{"projects": 3}', '{"projects": {"/x": 3}}'):
            (self.config / ".claude.json").write_text(text)
            self.assertEqual(self.run_script("phase/trustcheck.py", str(self.repo)).returncode, 2, text)

    def test_it_changes_nothing(self):
        self.check([self.ws], self.repo)
        before = (self.config / ".claude.json").read_bytes()
        self.run_script("phase/trustcheck.py", str(self.tree))
        self.assertEqual((self.config / ".claude.json").read_bytes(), before)
        self.assertEqual([p.name for p in self.config.iterdir()], [".claude.json"])


if __name__ == "__main__":
    unittest.main()
