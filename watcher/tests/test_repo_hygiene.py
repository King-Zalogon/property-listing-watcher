"""The repository checks out the same on the owner's Windows machine (Issue #225 follow-up).

A tracked symlink (git mode 120000) becomes a plain text file on a Windows checkout without
symlink support. A `.tools` symlink once slipped in that way, which turned the folder
`setup-local-stack.ps1` installs PostgREST into into a file."""
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("git") is None or not (REPO / ".git").exists(), reason="not a git checkout")
def test_no_symlinks_are_tracked():
    out = subprocess.run(["git", "ls-files", "-s"], cwd=REPO, capture_output=True, text=True, check=True)
    links = [line.split("\t", 1)[1] for line in out.stdout.splitlines() if line.startswith("120000 ")]
    assert links == []
