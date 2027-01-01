"""The runners leave the dual_only tests out when cart runs in REQUIRED (#156).

Runs the real scripts on a throwaway project, with stand-ins for docker and pipenv.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RUN_E2E = "scripts/run_e2e_tests.sh"
WITH_PROGRESS = "scripts/run_all_tests_with_progress.sh"
CART_ONLY = "services/cart/run_all_tests.sh"
SERVICES = ("account", "master-data", "terminal", "journal", "stock", "report", "cart")
EVERYTHING = "e2e"
WITHOUT_DUAL_ONLY = "e2e and not dual_only"

# Runs the command given to `exec` with the container's environment, or fails as a stopped stack does
DOCKER = """#!/bin/bash
[ "$CONTAINER" = stopped ] && exit 1
while [ $# -gt 0 ] && [ "$1" != cart ]; do shift; done
shift
unset CART_REQUEST_SNAPSHOT_MODE
[ -n "$CONTAINER" ] && export CART_REQUEST_SNAPSHOT_MODE="$CONTAINER"
exec "$@"
"""
# Records the folder of the suite and its -m expression
PIPENV = """#!/bin/bash
while [ $# -gt 0 ] && [ "$1" != -m ]; do shift; done
echo "${PWD#"$ROOT"/}: $2" >> "$PIPENV_LOG"
"""


class SnapshotModeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        for folder in ("scripts", "bin", "tests/e2e"):
            (self.root / folder).mkdir(parents=True)
        for script in (RUN_E2E, WITH_PROGRESS, "scripts/e2e_markers.sh"):
            shutil.copy(REPO / script, self.root / "scripts")
        for service in SERVICES:
            for tier in ("unit", "integration", "e2e"):
                (self.root / "services" / service / "tests" / tier).mkdir(parents=True)
            shutil.copy(REPO / "services" / service / "run_all_tests.sh", self.root / "services" / service)
        (self.root / ".env.test").write_text("TENANT_ID=T9999\n")
        (self.root / "tests/e2e/Pipfile").touch()
        (self.root / "tests/e2e/test_x.py").touch()
        for name, text in (("docker", DOCKER), ("docker-compose", DOCKER), ("pipenv", PIPENV)):
            command = self.root / "bin" / name
            command.write_text(text)
            command.chmod(0o755)

    def run_script(self, script: str, container: str = "", **env: str) -> dict[str, list[str]]:
        """Run a script as its users do; the -m expressions each suite got, in order."""
        log = self.root / "pipenv.log"
        log.unlink(missing_ok=True)
        base = {k: v for k, v in os.environ.items() if k not in ("CART_REQUEST_SNAPSHOT_MODE", "E2E_SNAPSHOT_MODE")}
        path = self.root / script
        result = subprocess.run(
            ["bash", f"./{path.name}"],
            cwd=path.parent,
            env={**base, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "ROOT": str(self.root),
                 "PIPENV_LOG": str(log), "CONTAINER": container, **env},
            # The progress bar is not valid UTF-8: its `tr` works on bytes
            capture_output=True, text=True, errors="replace", check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.output = result.stdout
        runs: dict[str, list[str]] = {}
        for line in log.read_text().splitlines():
            suite, markers = line.split(": ", 1)
            runs.setdefault(suite, []).append(markers)
        return runs

    def assert_runs(self, script: str, markers: str, **kwargs):
        runs = self.run_script(script, **kwargs)
        own = [f"services/{service}" for service in SERVICES]
        if script == RUN_E2E:
            self.assertEqual(runs, {suite: [markers] for suite in [*own, "tests/e2e"]})
            return
        # The other services have no dual_only tests, and their runners know nothing of it
        expected = {"services/cart": ["unit", "integration", markers]}
        if script == WITH_PROGRESS:
            expected = {**{suite: ["unit", "integration", "e2e"] for suite in own}, **expected, "tests/e2e": [markers]}
        self.assertEqual(runs, expected)

    def test_the_default_mode_runs_everything(self):
        for container in ("", "DUAL"):
            for script in (RUN_E2E, WITH_PROGRESS, CART_ONLY):
                with self.subTest(script=script, container=container):
                    self.assert_runs(script, EVERYTHING, container=container)
                    self.assertNotIn("dual_only", self.output)

    def test_required_leaves_dual_only_out(self):
        for container in ("REQUIRED", "required"):  # cart reads it in either case
            for script in (RUN_E2E, WITH_PROGRESS, CART_ONLY):
                with self.subTest(script=script, container=container):
                    self.assert_runs(script, WITHOUT_DUAL_ONLY, container=container)
                    self.assertIn("leaving out the dual_only tests", self.output)

    def test_the_mode_of_a_stack_that_cannot_be_asked_can_be_named(self):
        for script in (RUN_E2E, WITH_PROGRESS, CART_ONLY):
            with self.subTest(script=script):
                self.assert_runs(script, WITHOUT_DUAL_ONLY, container="stopped", E2E_SNAPSHOT_MODE="REQUIRED")

    def test_an_unknown_mode_runs_everything_and_says_so(self):
        for script in (RUN_E2E, WITH_PROGRESS, CART_ONLY):
            with self.subTest(script=script):
                self.assert_runs(script, EVERYTHING, container="stopped")
                self.assertIn("Could not read", self.output)


if __name__ == "__main__":
    unittest.main()
