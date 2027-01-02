#!/usr/bin/env python3
"""Fail when a change adds ruff findings or leaves files unformatted.

The repository has findings from before ruff ran in CI. They are allowed to
stay: this compares the working tree with --base and fails only when

  - a file has more findings of one rule than it had, or
  - a Python file that is new, or was formatted, is not formatted.

Both trees are judged by the working tree's ruff settings, so changing the
settings is not reported as a change in the code. Renamed files are compared
with the file they came from.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

# Named here, so that a change in ruff's defaults changes nothing
RULES = "E4,E7,E9,F"
CONFIG_FILES = ("ruff.toml", "**/ruff.toml", "pyproject.toml", "**/pyproject.toml")


class Finding(NamedTuple):
    file: str
    line: int
    rule: str
    message: str


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, stdout=subprocess.PIPE, text=True).stdout


def ruff(tree: Path, *args: str) -> list[Finding]:
    command = ["ruff", *args, "--no-cache", "--output-format", "json", "."]
    result = subprocess.run(command, cwd=tree, stdout=subprocess.PIPE, text=True)
    # 1 means that there are findings. `ruff format` says 2 for a file it cannot
    # parse, which the JSON holds as well; without JSON it is a real failure.
    try:
        entries = json.loads(result.stdout)
    except json.JSONDecodeError:
        sys.exit(f"`{' '.join(command)}` failed with exit code {result.returncode}")
    return [
        Finding(
            Path(entry["filename"]).resolve().relative_to(tree).as_posix(),
            entry["location"]["row"],
            entry["code"],
            entry["message"],
        )
        for entry in entries
    ]


def lint(tree: Path) -> dict[tuple[str, str], list[Finding]]:
    """The findings of each rule in each file."""
    found = defaultdict(list)
    for finding in ruff(tree, "check", "--select", RULES):
        found[finding.file, finding.rule].append(finding)
    return found


def unformatted(tree: Path) -> dict[str, Finding]:
    """The Python files to reformat. ruff also looks at code inside Markdown, which is left alone."""
    return {
        finding.file: finding
        for finding in ruff(tree, "format", "--check")
        if finding.rule == "unformatted" and finding.file.endswith((".py", ".pyi"))
    }


@contextlib.contextmanager
def checked_out(root: Path, commit: str) -> Iterator[Path]:
    """The commit in a temporary worktree, which is removed again whatever happens."""
    parent = Path(tempfile.mkdtemp(prefix="ruff-ratchet-")).resolve()
    tree = parent / "base"
    try:
        git(root, "worktree", "add", "--quiet", "--detach", str(tree), commit)
        yield tree
    finally:
        shutil.rmtree(parent, ignore_errors=True)
        git(root, "worktree", "prune")


def use_settings_of(root: Path, tree: Path) -> None:
    for file in git(tree, "ls-files", "-z", "--", *(f":(glob){name}" for name in CONFIG_FILES)).split("\0")[:-1]:
        (tree / file).unlink()
    listed = git(root, "ls-files", "-z", "-co", "--exclude-standard", "--", *(f":(glob){n}" for n in CONFIG_FILES))
    for file in set(listed.split("\0")) - {""}:
        if (root / file).is_file():
            (tree / file).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(root / file, tree / file)


def renames(root: Path, commit: str) -> dict[str, str]:
    """New name to old name."""
    fields = git(root, "diff", "-z", "--find-renames", "--diff-filter=R", "--name-status", commit).split("\0")[:-1]
    return dict(zip(fields[2::3], fields[1::3]))


def added(now: list[Finding], before: list[Finding]) -> list[Finding]:
    """The findings to point at: those whose message the base does not have, else the last ones."""
    known = Counter(finding.message for finding in before)
    new = []
    for finding in now:
        if known[finding.message]:
            known[finding.message] -= 1
        else:
            new.append(finding)
    return new


def compare(root: Path, base: str) -> list[Finding]:
    commit = git(root, "rev-parse", "--verify", f"{base}^{{commit}}").strip()
    old_name = renames(root, commit)
    with checked_out(root, commit) as tree:
        use_settings_of(root, tree)
        lint_before, unformatted_before = lint(tree), unformatted(tree)

    problems = []
    for (file, rule), now in lint(root).items():
        before = lint_before.get((old_name.get(file, file), rule), [])
        if len(now) > len(before):
            problems += [
                finding._replace(
                    message=f"{finding.message} ({rule} in this file: {len(before)} before, {len(now)} now)"
                )
                for finding in added(now, before)
            ]
    for file, finding in unformatted(root).items():
        if old_name.get(file, file) not in unformatted_before:
            problems.append(finding._replace(message="Not formatted. Run: ruff format " + file))
    return sorted(problems)


def escape(text: str, inside_property: bool = False) -> str:
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if inside_property else text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="commit to compare the working tree with")
    args = parser.parse_args()
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip()).resolve()
    problems = compare(root, args.base)
    for finding in problems:
        file = escape(finding.file, inside_property=True)
        print(f"::error file={file},line={finding.line},title=ruff {finding.rule}::{escape(finding.message)}")
    if problems:
        return 1
    print(f"No new ruff findings compared with {args.base}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
