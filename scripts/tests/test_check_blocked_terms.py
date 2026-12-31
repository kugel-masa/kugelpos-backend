"""Tests for scripts/check_blocked_terms.py. All terms here are made up."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "check_blocked_terms.py"
sys.path.insert(0, str(SCRIPT.parent))
import check_blocked_terms as cbt  # noqa: E402

TERMS = (
    "# made-up terms\nzorblax\nquux corp\ncase:FLIM\nグロッケ\n"
    "qepor\nword:ZQX\ncase:word:VRM\nフロボ ダンゴ\n\n"
)


def terms():
    return [t for t in (cbt.compile_term(line) for line in TERMS.splitlines()) if t]


class MatchingTest(unittest.TestCase):
    def hit(self, text: str) -> bool:
        return cbt.contains_term(text, terms())

    def test_letter_case_and_width_are_ignored(self):
        for text in (
            "zorblax",
            "Zorblax",
            "ZORBLAX",
            "ＺＯＲＢＬＡＸ",
            "see zorblax-tools",
        ):
            self.assertTrue(self.hit(text), text)

    def test_separators_are_optional(self):
        for text in ("quux corp", "Quux-Corp", "quux_corp", "QUUX.CORP", "quuxcorp"):
            self.assertTrue(self.hit(text), text)

    def test_not_inside_a_longer_word(self):
        for text in ("azorblax", "zorblaxed", "quuxcorporate"):
            self.assertFalse(self.hit(text), text)

    def test_case_sensitive_term(self):
        self.assertTrue(self.hit("the FLIM team"))
        self.assertTrue(self.hit("FLIM_CONFIG"))
        self.assertFalse(self.hit("a flim test"))
        self.assertFalse(self.hit("Flim"))

    def test_japanese_term_and_half_width_kana(self):
        self.assertTrue(self.hit("グロッケ様の件"))
        self.assertTrue(self.hit("ｸﾞﾛｯｹ"))
        self.assertFalse(self.hit("グロック"))

    def test_ordinary_text_passes(self):
        self.assertFalse(self.hit("A test run of the corp quux flow."))

    def test_found_inside_camel_case_names(self):
        for text in (
            "ZorblaxClient",
            "myZorblax",
            "isZorblaxEnabled",
            "ZORBLAXClient",
            "zorblax2",
            "QuuxCorpService",
            "QeporTool",
        ):
            self.assertTrue(self.hit(text), text)

    def test_letters_that_only_happen_to_line_up_pass(self):
        for text in (
            "unqeporting",
            "unQeporting",
            "theqepor",
            "zorblaxes",
            "lastqepor",
        ):
            self.assertFalse(self.hit(text), text)

    def test_word_only_abbreviation(self):
        for text in ("the ZQX team", "zqx-tool", "ZQX_CONFIG", "(zqx)"):
            self.assertTrue(self.hit(text), text)
        for text in ("ZQXClient", "myZqx", "AZQXB", "zqxa"):
            self.assertFalse(self.hit(text), text)

    def test_case_and_word_combined(self):
        self.assertTrue(self.hit("see VRM docs"))
        self.assertFalse(self.hit("see vrm docs"))
        self.assertFalse(self.hit("VRMClient"))

    def test_japanese_term_with_optional_space(self):
        self.assertTrue(self.hit("フロボダンゴの画面"))
        self.assertTrue(self.hit("フロボ ダンゴ"))
        self.assertTrue(self.hit("フロボ　ダンゴ"))
        self.assertFalse(self.hit("フロボの画面"))

    def test_empty_list_is_an_error(self):
        os.environ["BLOCKED_TERMS"] = "# only a comment\n\n"
        try:
            with self.assertRaises(cbt.SetupError):
                cbt.load_terms(None)
        finally:
            del os.environ["BLOCKED_TERMS"]


class GitRepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.remote = root / "remote.git"
        self.repo = root / "work"
        self.terms_file = root / "terms.txt"
        self.terms_file.write_text(TERMS, encoding="utf-8")
        self.git(root, "init", "-q", "--bare", str(self.remote))
        self.git(root, "init", "-q", "-b", "main", str(self.repo))
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        self.git(self.repo, "config", "user.name", "Test")
        self.git(self.repo, "remote", "add", "origin", str(self.remote))
        self.commit("README.md", "hello\n", "Initial commit")
        self.git(self.repo, "push", "-q", "origin", "main")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, cwd, *args):
        return subprocess.run(
            ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
        ).stdout

    def commit(self, path, content, message):
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        self.git(self.repo, "add", path)
        self.git(self.repo, "commit", "-q", "-m", message)
        return self.git(self.repo, "rev-parse", "HEAD").strip()

    def commit_bytes(self, path, data, message):
        p = self.repo / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        self.git(self.repo, "add", path)
        self.git(self.repo, "commit", "-q", "-m", message)

    def run_check(self, *args, stdin="", terms_file=None):
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--terms-file",
            str(terms_file or self.terms_file),
            *args,
        ]
        return subprocess.run(
            cmd, cwd=self.repo, input=stdin, capture_output=True, text=True
        )

    def push_input(self, local_ref="refs/heads/main", remote_ref="refs/heads/main"):
        local = self.git(self.repo, "rev-parse", local_ref).strip()
        remote = self.git(self.repo, "rev-parse", "origin/main").strip()
        return f"{local_ref} {local} {remote_ref} {remote}\n"

    def assert_blocked(self, result, *where):
        self.assertEqual(result.returncode, 1, result.stderr)
        for w in where:
            self.assertIn(w, result.stderr)
        for word in ("zorblax", "quux", "FLIM", "グロッケ"):
            self.assertNotIn(word.casefold(), result.stderr.casefold())

    def test_clean_push_passes(self):
        self.commit("docs/a.md", "plain text\n", "Add a note")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_added_line_is_found_with_file_and_line(self):
        self.commit("docs/a.md", "one\ntwo\nask Zorblax\n", "Add a note")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "docs/a.md:3")

    def test_term_added_then_removed_is_still_found(self):
        self.commit("docs/a.md", "quux-corp\n", "Add")
        self.commit("docs/a.md", "clean\n", "Clean up")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "docs/a.md:1")

    def test_commit_message_is_found(self):
        self.commit("docs/a.md", "x\n", "Fix\n\nReported by FLIM.")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "message line 3")

    def test_file_name_is_found(self):
        self.commit("docs/zorblax-notes.md", "x\n", "Add notes")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "the name of changed file 1")

    def test_new_branch_name_is_found(self):
        self.git(self.repo, "checkout", "-q", "-b", "feature/zorblax")
        sha = self.commit("docs/a.md", "x\n", "Add")
        stdin = (
            f"refs/heads/feature/zorblax {sha} refs/heads/feature/zorblax {'0' * 40}\n"
        )
        r = self.run_check("push", "origin", stdin=stdin)
        self.assert_blocked(r, "the name of (a ref being pushed)")

    def test_annotated_tag_message_is_found(self):
        self.git(self.repo, "tag", "-a", "v9.9.9", "-m", "Release for グロッケ")
        tag = self.git(self.repo, "rev-parse", "v9.9.9").strip()
        r = self.run_check(
            "push",
            "origin",
            stdin=f"refs/tags/v9.9.9 {tag} refs/tags/v9.9.9 {'0' * 40}\n",
        )
        self.assert_blocked(r, "refs/tags/v9.9.9: message line")

    def test_range_with_text_fields(self):
        base = self.git(self.repo, "rev-parse", "HEAD").strip()
        head = self.commit("docs/a.md", "x\n", "Add")
        env = dict(
            os.environ, PR_TITLE="Add a note", PR_BODY="Line one\nAsked by zorblax"
        )
        cmd = [
            sys.executable,
            str(SCRIPT),
            "--terms-file",
            str(self.terms_file),
            "range",
            "--base",
            base,
            "--head",
            head,
            "--ref",
            "docs/note",
            "--text-env",
            "PR_TITLE",
            "--text-env",
            "PR_BODY",
        ]
        r = subprocess.run(cmd, cwd=self.repo, env=env, capture_output=True, text=True)
        self.assert_blocked(r, "PR_BODY line 2")
        env["PR_BODY"] = "Line one\x0cand zorblax"
        r = subprocess.run(cmd, cwd=self.repo, env=env, capture_output=True, text=True)
        self.assert_blocked(r, "PR_BODY line 1")
        env["PR_BODY"] = "Line one"
        r = subprocess.run(cmd, cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_binary_file_name_is_found(self):
        self.commit_bytes("docs/zorblax.png", b"\x89PNG\x00\x01\x02", "Add image")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "the name of changed file 1")

    def test_empty_file_name_is_found(self):
        self.commit_bytes("docs/quux-corp.md", b"", "Add empty file")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "the name of changed file 1")

    def test_non_ascii_file_name_is_found(self):
        self.commit("docs/グロッケ.md", "plain\n", "Add note")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "the name of changed file 1")

    def test_non_ascii_file_name_is_shown_readably(self):
        self.commit("docs/メモ.md", "one\nzorblax\n", "Add note")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "docs/メモ.md:2")

    def test_text_after_a_form_feed_is_found(self):
        self.commit("docs/a.md", "one\nok\x0czorblax\n", "Add note")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "docs/a.md:2")

    def test_message_after_a_form_feed_is_found(self):
        self.commit("docs/a.md", "x\n", "Fix\x0cquux corp")
        r = self.run_check("push", "origin", stdin=self.push_input())
        self.assert_blocked(r, "message line 1")

    def test_tree_mode_reads_past_a_form_feed(self):
        self.commit("docs/a.md", "a\x0cb\nc\x0bzorblax\n", "Add note")
        r = self.run_check("tree", "--rev", "HEAD")
        self.assert_blocked(r, "docs/a.md:2")

    def test_installed_hook_survives_removing_the_checkout_files(self):
        src = SCRIPT.parent
        (self.repo / "scripts" / "git-hooks").mkdir(parents=True)
        for name in ("install-git-hooks.sh", "check_blocked_terms.py"):
            (self.repo / "scripts" / name).write_bytes((src / name).read_bytes())
        hook_src = src / "git-hooks" / "pre-push"
        (self.repo / "scripts" / "git-hooks" / "pre-push").write_bytes(
            hook_src.read_bytes()
        )
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        old = hooks / "pre-push"
        if old.exists() or old.is_symlink():
            old.unlink()
        old.symlink_to(self.repo / "scripts" / "git-hooks" / "pre-push")
        r = subprocess.run(
            ["sh", "scripts/install-git-hooks.sh"],
            cwd=self.repo,
            capture_output=True,
            text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(old.is_symlink())
        import shutil

        shutil.rmtree(self.repo / "scripts")
        self.assertTrue(old.is_file())
        env = dict(os.environ, BLOCKED_TERMS_FILE=str(self.terms_file))
        r = subprocess.run(
            ["sh", str(old), "origin", str(self.remote)],
            cwd=self.repo,
            env=env,
            input=self.push_input(),
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r.returncode, 0)

    def test_missing_list_stops(self):
        r = self.run_check(
            "push",
            "origin",
            stdin=self.push_input(),
            terms_file=Path(self.tmp.name) / "missing.txt",
        )
        self.assertEqual(r.returncode, 2)

    def test_hook_stops_without_list(self):
        hook = SCRIPT.parent / "git-hooks" / "pre-push"
        env = dict(
            os.environ, BLOCKED_TERMS_FILE=str(Path(self.tmp.name) / "missing.txt")
        )
        r = subprocess.run(
            ["sh", str(hook), "origin", str(self.remote)],
            cwd=self.repo,
            env=env,
            input=self.push_input(),
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
