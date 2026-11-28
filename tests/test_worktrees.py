"""Tests for skills/cleanup/cleanup.py and skills/phase/trustcheck.py: repositories made in a temporary folder,
with a made-up Claude Code folder beside them.

    python3 -m unittest discover -s tests -p 'test_*.py'
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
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


@unittest.skipUnless(sys.platform == "linux" and shutil.which("ss"), "needs /proc and ss")
class ClaudeProcesses(Repos):
    """Real processes, with the names and records that Claude Code's have."""

    def start(self, *args, cwd=None, **how):
        p = subprocess.Popen(args, cwd=cwd or self.tree, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **how)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        threading.Thread(target=p.wait, daemon=True).start()     # else a stopped one stays in /proc, as this one's child
        return p

    def server(self, name, cwd=None):
        """A process that listens, under a command name of its own."""
        code = "import socket, time; s = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(); time.sleep(60)"
        p = self.start(name, "-c", code, cwd=cwd, executable=sys.executable)
        for _ in range(50):
            if f"pid={p.pid}," in subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True).stdout:
                return p
            time.sleep(0.1)
        self.fail("the server did not start")

    def clean(self, *args):
        return self.run_script("cleanup/cleanup.py", "--apply", *args, "wt").stdout

    def assertKept(self, p, said):
        self.assertIsNone(p.poll(), said)
        self.assertTrue(self.tree.exists(), said)
        self.assertIn(f"Claude Code is at work in it: pid {p.pid}", said)

    def test_a_session_that_listens_is_neither_stopped_nor_its_worktree_removed(self):
        p = self.server("claude")
        said = self.clean()
        self.assertKept(p, said)
        self.assertIn("it is Claude Code, not a server of the phase", said)

    def test_a_session_in_the_main_checkout_is_not_stopped(self):
        p = self.server("claude", cwd=self.repo)
        said = self.clean()
        self.assertIsNone(p.poll(), said)
        self.assertIn("removed wt", said)

    def test_a_background_session_is_known_by_its_program(self):
        program = self.ws.parent / "share" / "claude" / "versions" / "9.9.9"
        program.parent.mkdir(parents=True)
        shutil.copy(os.path.realpath(shutil.which("bash")), program)
        p = self.start("anything", "-c", "read x; :", executable=str(program), stdin=subprocess.PIPE)
        self.addCleanup(p.stdin.close)
        self.assertKept(p, self.clean("--keep-servers"))
        program.unlink()         # an update takes the running version away
        self.assertKept(p, self.clean("--keep-servers"))

    def test_a_session_run_by_node_is_known_by_its_script(self):
        p = self.start("node", "-c", "import time; time.sleep(60)  # ", executable=sys.executable)
        p2 = self.start("node", str(self.script("@anthropic-ai/claude-code/cli.js")), executable=sys.executable)
        said = self.clean("--keep-servers")
        self.assertIsNone(p2.poll(), said)
        self.assertIn(f"pid {p2.pid}", said)
        self.assertNotIn(f"pid {p.pid} ", said)

    def script(self, path):
        file = self.ws.parent / "node_modules" / path
        file.parent.mkdir(parents=True)
        file.write_text("import time; time.sleep(60)")
        return file

    def test_a_recorded_session_is_kept_and_a_record_of_an_earlier_process_is_not_believed(self):
        p = self.start("sleep", "60")
        stat = Path(f"/proc/{p.pid}/stat").read_text().rpartition(")")[2].split()
        (self.config / "sessions").mkdir()
        record = self.config / "sessions" / f"{p.pid}.json"
        record.write_text(json.dumps({"pid": p.pid, "procStart": stat[19]}))
        self.assertKept(p, self.clean())
        record.write_text(json.dumps({"pid": p.pid, "procStart": "1"}))
        self.assertIn("removed wt", self.clean())
        self.assertIsNotNone(p.wait(5))

    def test_the_phases_own_server_is_still_stopped(self):
        p = self.server("page-server")
        said = self.clean()
        self.assertIsNotNone(p.wait(5))
        self.assertIn("stopped the server", said)
        self.assertIn("removed wt", said)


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
