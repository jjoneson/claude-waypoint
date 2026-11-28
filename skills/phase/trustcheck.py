#!/usr/bin/env python3
"""Says whether the repository a folder is in is trusted by Claude Code. It reads; it never grants trust.

    python3 trustcheck.py [folder]

Exit status: 0 trusted, 1 not trusted, 2 it can't be told (no repository, or
no record that can be read).

Trust in a folder above a repository does not reach into it: the search for
trust goes up from the folder and stops at the repository's root. A worktree
counts as its main checkout. A session that works in a worktree of a
repository nobody trusted can't be sent to the background.

The record is Claude Code's own (`~/.claude.json`, or `.claude.json` in
CLAUDE_CONFIG_DIR) and its form is not a documented one, so what can't be
read is reported as not known, never as trusted. Only the folders' trust is
read from it.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


def git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), "rev-parse", "--path-format=absolute", *args], capture_output=True, text=True)
    return done.stdout.strip() if done.returncode == 0 else ""


def trusted_folders() -> set[Path] | None:
    """The folders trusted on this machine, or None where the record can't be read."""
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    file = Path(config) / ".claude.json" if config else Path.home() / ".claude.json"
    try:
        projects = json.loads(file.read_text())["projects"]
        return {Path(p) for p, said in projects.items() if said.get("hasTrustDialogAccepted") is True}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def main() -> int:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve()
    top, common = git(folder, "--show-toplevel"), git(folder, "--git-common-dir")
    if not top or not common:
        print(f"not known: {folder} is not in a git repository")
        return 2
    root = Path(common).parent if Path(common).name == ".git" else Path(top)
    trusted = trusted_folders()
    if trusted is None:
        print("not known: Claude Code's record of trusted folders can't be read")
        return 2
    above = [p for p in (folder, *folder.parents) if p == Path(top) or Path(top) in p.parents]
    if trusted.intersection([root, *above]):
        print(f"trusted: {root}")
        return 0
    print(f"not trusted: {root}\nto trust it, run this in a terminal and accept the prompt: cd {root} && claude")
    return 1


if __name__ == "__main__":
    sys.exit(main())
