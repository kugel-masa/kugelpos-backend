"""run_e2e_tests.sh leaves the dual_only tests out when cart runs in REQUIRED (#156).

Runs the real script on a throwaway project, with stand-ins for docker and pipenv.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "run_e2e_tests.sh"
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
# Records the suite it was run for and its -m expression
PIPENV = """#!/bin/bash
echo "$(basename "$PWD"): $4" >> "$PIPENV_LOG"
"""


class SnapshotModeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        for folder in ("scripts", "bin", "services/cart", "services/terminal", "tests/e2e"):
            (self.root / folder).mkdir(parents=True)
        shutil.copy(SCRIPT, self.root / "scripts")
        (self.root / ".env.test").write_text("TENANT_ID=T9999\n")
        (self.root / "tests/e2e/Pipfile").touch()
        (self.root / "tests/e2e/test_x.py").touch()
        for name, text in (("docker", DOCKER), ("docker-compose", DOCKER), ("pipenv", PIPENV)):
            command = self.root / "bin" / name
            command.write_text(text)
            command.chmod(0o755)

    def markers(self, container: str = "", **env: str) -> set[str]:
        """Run the script on two services and the cross-service suite; the -m expressions they got."""
        log = self.root / "pipenv.log"
        base = {k: v for k, v in os.environ.items() if k != "CART_REQUEST_SNAPSHOT_MODE"}
        result = subprocess.run(
            ["bash", str(self.root / "scripts" / SCRIPT.name), "terminal", "cart"],
            env={**base, "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", "PIPENV_LOG": str(log),
                 "CONTAINER": container, **env},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.output = result.stdout
        runs = dict(line.split(": ", 1) for line in log.read_text().splitlines())
        self.assertEqual(set(runs), {"terminal", "cart", "e2e"})
        return set(runs.values())

    def test_the_default_mode_runs_everything(self):
        self.assertEqual(self.markers(container=""), {EVERYTHING})
        self.assertNotIn("dual_only", self.output)

    def test_dual_runs_everything(self):
        self.assertEqual(self.markers(container="DUAL"), {EVERYTHING})

    def test_required_leaves_dual_only_out(self):
        self.assertEqual(self.markers(container="REQUIRED"), {WITHOUT_DUAL_ONLY})
        self.assertIn("leaving out the dual_only tests", self.output)

    def test_the_mode_is_read_as_cart_reads_it(self):
        self.assertEqual(self.markers(container="required"), {WITHOUT_DUAL_ONLY})

    def test_the_variable_names_the_mode_of_a_stack_that_cannot_be_asked(self):
        self.assertEqual(self.markers(container="stopped", CART_REQUEST_SNAPSHOT_MODE="REQUIRED"), {WITHOUT_DUAL_ONLY})

    def test_an_unknown_mode_runs_everything_and_says_so(self):
        self.assertEqual(self.markers(container="stopped"), {EVERYTHING})
        self.assertIn("Could not read", self.output)


if __name__ == "__main__":
    unittest.main()
