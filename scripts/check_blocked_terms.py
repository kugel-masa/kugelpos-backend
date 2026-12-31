#!/usr/bin/env python3
"""Refuse changes that contain a blocked term.

The list of blocked terms is never stored in this repository. It is read from
a file (--terms-file) or from the BLOCKED_TERMS environment variable. A run
without a usable list fails, so a missing list never passes silently.

List format: one term per line. Blank lines and lines starting with '#' are
ignored. A term matches regardless of letter case and of full-width or
half-width forms. A space, '-', '_' or '.' inside a term matches any of those
characters, or none.

Where a term begins or ends with a letter or digit, that edge must sit at a
word boundary: next to a character that is not a letter or digit, or at a
change of letter case or between letters and digits, as in "MyTermClient" or
"TERMClient". So a term is found inside camelCase names, but not in the middle
of a lower-case word.

Prefixes, which can be combined (for example 'case:word:'):
  case:  match the letter case exactly.
  word:  ignore case changes; the term must stand apart from any letter or
         digit. Use this for short abbreviations.

Findings name only where a term was found (file and line, commit, ref or
pull request field), never the term or the text around it. A file or ref
whose own name contains a term is shown by its position, not by its name.

Modes:
  push   Read git's pre-push input on stdin and check everything being pushed.
  range  Check the commits from the merge base of --base and --head up to
         --head. --base ROOT checks every commit reachable from --head.
  tree   Check every tracked file and file name at --rev.

Exit status: 0 nothing found, 1 something found, 2 the check could not run.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass

ZERO_SHA = "0" * 40
SEPARATORS = " -_."


@dataclass(frozen=True)
class Term:
    pattern: re.Pattern[str]
    case_sensitive: bool
    word_only: bool
    check_start: bool
    check_end: bool


class SetupError(Exception):
    """The check cannot run, for example because the list is missing."""


def normalize(text: str, case_sensitive: bool) -> str:
    text = unicodedata.normalize("NFKC", text)
    return text if case_sensitive else text.casefold()


def _is_word_char(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


def _start_ok(text: str, i: int, word_only: bool) -> bool:
    if i == 0 or not _is_word_char(text[i - 1]):
        return True
    if word_only:
        return False
    prev, cur = text[i - 1], text[i]
    return (cur.isupper() and (prev.islower() or prev.isdigit())) or (
        cur.isalpha() and prev.isdigit()
    )


def _end_ok(text: str, j: int, word_only: bool) -> bool:
    if j == len(text) or not _is_word_char(text[j]):
        return True
    if word_only:
        return False
    prev, cur = text[j - 1], text[j]
    if cur.isupper() and (prev.islower() or prev.isdigit()):
        return True
    if cur.isdigit() and prev.isalpha():
        return True
    return (
        cur.isupper() and prev.isupper() and j + 1 < len(text) and text[j + 1].islower()
    )


def compile_term(raw: str) -> Term | None:
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return None
    case_sensitive = word_only = False
    while True:
        if raw.startswith("case:"):
            case_sensitive, raw = True, raw[len("case:") :].strip()
        elif raw.startswith("word:"):
            word_only, raw = True, raw[len("word:") :].strip()
        else:
            break
    text = normalize(raw, case_sensitive).strip(SEPARATORS)
    if not text:
        return None
    parts: list[str] = []
    for ch in text:
        if ch in SEPARATORS:
            if parts[-1] != "[ \\-_.]?":
                parts.append("[ \\-_.]?")
        else:
            parts.append(re.escape(ch))
    pattern = re.compile("(?=(" + "".join(parts) + "))")
    return Term(
        pattern,
        case_sensitive,
        word_only,
        _is_word_char(text[0]),
        _is_word_char(text[-1]),
    )


def load_terms(terms_file: str | None) -> list[Term]:
    if terms_file:
        try:
            with open(terms_file, encoding="utf-8") as f:
                content = f.read()
        except OSError as e:
            raise SetupError(f"cannot read the blocked-terms list: {e.strerror}") from e
    else:
        content = os.environ.get("BLOCKED_TERMS", "")
    terms = [t for t in (compile_term(line) for line in content.split("\n")) if t]
    if not terms:
        raise SetupError("the blocked-terms list is missing or empty")
    return terms


def contains_term(text: str, terms: list[Term]) -> bool:
    exact = unicodedata.normalize("NFKC", text)
    folded = exact.casefold()
    for t in terms:
        target = exact if t.case_sensitive else folded
        # Case changes are read from the original text; when folding changed
        # the length, only plain word boundaries can be judged.
        edges = exact if len(folded) == len(exact) else target
        word_only = t.word_only or edges is not exact
        for m in t.pattern.finditer(target):
            i, j = m.start(1), m.end(1)
            if t.check_start and not _start_ok(edges, i, word_only):
                continue
            if t.check_end and not _end_ok(edges, j, word_only):
                continue
            return True
    return False


def matching_lines(text: str, terms: list[Term]) -> list[int]:
    return [
        n for n, line in enumerate(text.split("\n"), 1) if contains_term(line, terms)
    ]


def git(*args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise SetupError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _lines(text: str) -> list[str]:
    """Split on newline only, so form feeds and similar stay inside a line."""
    return text.split("\n")


def check_commit(sha: str, terms: list[Term]) -> list[str]:
    findings: list[str] = []
    short = sha[:12]
    for n in matching_lines(git("log", "-1", "--format=%B", sha), terms):
        findings.append(f"commit {short}: message line {n}")
    parents = git("rev-list", "--parents", "-n", "1", sha).split()[1:]
    base = (
        parents[0]
        if parents
        else git("hash-object", "-t", "tree", "--stdin", input_text="").strip()
    )
    # File names come from a NUL-separated list, in the same order as the
    # sections of the patch below, so binary and empty files, and names git
    # would quote, are all seen as they are.
    entries = git("diff", "--no-renames", "--name-status", "-z", base, sha, "--").split(
        "\0"
    )
    changed: list[tuple[str, str]] = []
    for i in range(0, len(entries) - 1, 2):
        status, path = entries[i], entries[i + 1]
        changed.append((status, path))
    shown: list[str] = []
    for file_no, (status, path) in enumerate(changed, 1):
        if not status.startswith("D") and contains_term(path, terms):
            shown.append(f"(changed file {file_no})")
            findings.append(f"commit {short}: the name of changed file {file_no}")
        else:
            shown.append(path)
    diff = git(
        "-c",
        "core.quotePath=false",
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-renames",
        "-U0",
        base,
        sha,
        "--",
    )
    index = -1
    line_no = 0
    in_header = False
    for line in _lines(diff):
        if line.startswith("diff --git "):
            index += 1
            in_header = True
            continue
        if in_header:
            m = _HUNK.match(line)
            if m:
                in_header = False
                line_no = int(m.group(1))
            continue
        m = _HUNK.match(line)
        if m:
            line_no = int(m.group(1))
            continue
        if line.startswith("+"):
            if 0 <= index < len(shown) and contains_term(line[1:], terms):
                findings.append(f"commit {short}: {shown[index]}:{line_no}")
            line_no += 1
    return findings


def check_commits(shas: list[str], terms: list[Term]) -> list[str]:
    findings: list[str] = []
    for sha in shas:
        findings.extend(check_commit(sha, terms))
    return findings


def check_ref_name(
    ref: str, terms: list[Term], label: str = "the ref name"
) -> list[str]:
    return [label] if contains_term(ref, terms) else []


def check_tag(label: str, sha: str, terms: list[Term]) -> list[str]:
    if git("cat-file", "-t", sha).strip() != "tag":
        return []
    return [
        f"{label}: message line {n}"
        for n in matching_lines(git("cat-file", "tag", sha), terms)
    ]


def run_push(remote: str, stdin_text: str, terms: list[Term]) -> list[str]:
    findings: list[str] = []
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts
        if local_sha == ZERO_SHA:
            continue
        label = (
            remote_ref
            if not contains_term(remote_ref, terms)
            else "(a ref being pushed)"
        )
        findings.extend(check_ref_name(remote_ref, terms, f"the name of {label}"))
        if remote_ref.startswith("refs/tags/"):
            findings.extend(check_tag(label, local_sha, terms))
        commit = git("rev-parse", f"{local_sha}^{{commit}}").strip()
        if remote_sha == ZERO_SHA:
            revs = git("rev-list", commit, "--not", f"--remotes={remote}")
        else:
            revs = git("rev-list", f"{remote_sha}..{commit}")
        findings.extend(check_commits(revs.split(), terms))
    return findings


def run_range(base: str, head: str, terms: list[Term]) -> list[str]:
    if base == "ROOT":
        revs = git("rev-list", head)
    else:
        merge_base = git("merge-base", base, head).strip()
        revs = git("rev-list", f"{merge_base}..{head}")
    return check_commits(revs.split(), terms)


def run_tree(rev: str, terms: list[Term]) -> list[str]:
    findings: list[str] = []
    for file_no, path in enumerate(
        git("ls-tree", "-r", "--name-only", "-z", rev).split("\0"), 1
    ):
        if not path:
            continue
        shown = path
        if contains_term(path, terms):
            shown = f"(tracked file {file_no})"
            findings.append(f"{rev}: the name of tracked file {file_no}")
        blob = subprocess.run(["git", "show", f"{rev}:{path}"], capture_output=True)
        if blob.returncode != 0 or b"\0" in blob.stdout[:8000]:
            continue
        text = blob.stdout.decode("utf-8", errors="replace")
        findings.extend(f"{rev}: {shown}:{n}" for n in matching_lines(text, terms))
    return findings


def run_text_fields(names: list[str], terms: list[Term]) -> list[str]:
    findings: list[str] = []
    for name in names:
        value = os.environ.get(name, "")
        findings.extend(f"{name} line {n}" for n in matching_lines(value, terms))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Refuse changes that contain a blocked term."
    )
    parser.add_argument(
        "--terms-file", help="file with the list; default: the BLOCKED_TERMS variable"
    )
    sub = parser.add_subparsers(dest="mode", required=True)
    p_push = sub.add_parser(
        "push", help="check what a git push sends (pre-push hook input on stdin)"
    )
    p_push.add_argument("remote", nargs="?", default="origin")
    p_push.add_argument("url", nargs="?")
    p_range = sub.add_parser(
        "range", help="check a range of commits, ref names and text fields"
    )
    p_range.add_argument("--base", required=True)
    p_range.add_argument("--head", required=True)
    p_range.add_argument(
        "--ref", action="append", default=[], help="ref name to check; may repeat"
    )
    p_range.add_argument(
        "--text-env",
        action="append",
        default=[],
        help="environment variable holding text to check; may repeat",
    )
    p_tree = sub.add_parser("tree", help="check every tracked file at a revision")
    p_tree.add_argument("--rev", default="HEAD")
    args = parser.parse_args(argv)

    try:
        terms = load_terms(args.terms_file)
        if args.mode == "push":
            findings = run_push(args.remote, sys.stdin.read(), terms)
        elif args.mode == "range":
            findings = run_range(args.base, args.head, terms)
            for ref in args.ref:
                findings.extend(check_ref_name(ref, terms, "the branch name"))
            findings.extend(run_text_fields(args.text_env, terms))
        else:
            findings = run_tree(args.rev, terms)
    except SetupError as e:
        print(f"blocked-terms check could not run: {e}", file=sys.stderr)
        return 2

    if findings:
        print(
            f"blocked-terms check: {len(findings)} finding(s). Remove the term and try again.",
            file=sys.stderr,
        )
        for f in findings:
            print(f"  {f}", file=sys.stderr)
        return 1
    print("blocked-terms check: nothing found", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
