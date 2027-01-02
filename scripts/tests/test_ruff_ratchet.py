"""The ratchet lets old ruff findings stay and refuses new ones.

Runs the real script and the real ruff on a throwaway repository.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "ci/ruff_ratchet.py"
OLD = "import os\n\nx = {'a':1}\n"  # One unused import, and not formatted
CLEAN = 'x = {"a": 1}\n'


@unittest.skipUnless(shutil.which("ruff"), "ruff is not installed")
class RuffRatchetTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        # Where the script puts its worktree, to see that nothing is left
        self.temp = self.root / "temp"
        self.repo = self.root / "repo"
        self.temp.mkdir()
        self.repo.mkdir()
        self.git("init", "--quiet")
        self.write("old.py", OLD)
        self.write("clean.py", CLEAN)
        self.write("ruff.toml", "line-length = 120\n")
        self.commit()

    def git(self, *args: str) -> str:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false")
        command = ["git", *identity, "-c", "core.hooksPath=/dev/null", *args]
        return subprocess.run(command, cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def commit(self) -> None:
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", "x")

    def write(self, name: str, text: str) -> None:
        (self.repo / name).write_text(text)

    def ratchet(self, base: str = "HEAD") -> tuple[int, list[tuple[str, int, str]]]:
        """The exit code and the (file, line, rule) of each annotation."""
        env = {**os.environ, "TMPDIR": str(self.temp)}
        command = [sys.executable, str(SCRIPT), "--base", base]
        result = subprocess.run(command, cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(list(self.temp.iterdir()), [])
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        found = re.findall(r"^::error file=(.+),line=(\d+),title=ruff (\S+)::", result.stdout, re.MULTILINE)
        return result.returncode, [(file, int(line), rule) for file, line, rule in found]

    def test_old_findings_may_stay(self):
        self.write("old.py", OLD + "y = {'b':2}\n")
        self.assertEqual(self.ratchet(), (0, []))

    def test_one_more_finding_of_a_rule_fails_and_names_its_line(self):
        self.write("old.py", "import os\nimport sys\n\nx = {'a':1}\n")
        self.assertEqual(self.ratchet(), (1, [("old.py", 2, "F401")]))

    def test_a_finding_of_another_rule_fails_though_an_old_one_went(self):
        self.write("old.py", "x = {'a':1}\ny = f'b'\n")
        self.assertEqual(self.ratchet(), (1, [("old.py", 2, "F541")]))

    def test_a_finding_in_a_new_file_fails(self):
        self.write("new.py", "import os\n")
        self.assertEqual(self.ratchet(), (1, [("new.py", 1, "F401")]))

    def test_a_syntax_error_fails(self):
        self.write("clean.py", "x = (\n")
        code, found = self.ratchet()
        self.assertEqual((code, {(file, rule) for file, _, rule in found}), (1, {("clean.py", "invalid-syntax")}))

    def test_a_formatted_file_must_stay_formatted(self):
        self.write("clean.py", "x = {'a':1}\n")
        self.assertEqual(self.ratchet(), (1, [("clean.py", 1, "unformatted")]))

    def test_a_new_file_must_be_formatted(self):
        self.write("new.pyi", "x:int\n")
        self.assertEqual(self.ratchet(), (1, [("new.pyi", 1, "unformatted")]))

    def test_markdown_is_left_alone(self):
        self.write("new.md", "```python\nx = {'a':1}\n```\n")
        self.assertEqual(self.ratchet(), (0, []))

    def test_a_renamed_file_keeps_its_old_findings(self):
        self.git("mv", "old.py", "moved.py")
        self.assertEqual(self.ratchet(), (0, []))

    def test_both_sides_are_judged_by_the_new_settings(self):
        self.write("ruff.toml", "line-length = 10\n")
        self.write("clean.py", CLEAN)
        self.assertEqual(self.ratchet(), (0, []))

    def test_compares_with_the_given_commit(self):
        self.write("clean.py", "import os\n")
        self.commit()
        self.assertEqual(self.ratchet("HEAD"), (0, []))
        self.assertEqual(self.ratchet("HEAD^1"), (1, [("clean.py", 1, "F401")]))

    def test_an_unknown_base_fails(self):
        code, _ = self.ratchet("no-such-commit")
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
