"""build.sh --prod leaves the service directories as it found them (#341).

Runs the real script on a throwaway project, with a stand-in for docker.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "build.sh"
WHEEL = "kugel_common-1.0.0-py3-none-any.whl"

# Records what the build context held, and fails for the service named in FAIL_FOR
DOCKER = """#!/bin/bash
if [ "$1" = build ]; then
    context="${@: -1}"
    echo "$(basename "$context"): $(ls "$context/commons/dist")" >> "$DOCKER_LOG"
    [ "$(basename "$context")" != "$FAIL_FOR" ]
else
    echo "kugelpos-stand-in:prod"
fi
"""


class ProdBuildKeepsCommonsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "scripts").mkdir()
        shutil.copy(SCRIPT, self.root / "scripts")
        self.write("services/commons/dist/" + WHEEL)
        for service in ("cart", "report"):
            self.write(f"services/{service}/Dockerfile.prod")
        self.write("bin/docker", DOCKER).chmod(0o755)

    def write(self, path: str, text: str = "") -> Path:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        return file

    def build(self, fail_for: str = "") -> subprocess.CompletedProcess:
        env = {
            **os.environ,
            "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
            "DOCKER_LOG": str(self.root / "docker.log"),
            "FAIL_FOR": fail_for,
        }
        script = str(self.root / "scripts" / "build.sh")
        return subprocess.run(
            ["bash", script, "--prod", "cart", "report"], env=env, capture_output=True, text=True, check=False
        )

    def files(self, service: str) -> set[str]:
        base = self.root / "services" / service
        return {str(p.relative_to(base)) for p in base.rglob("*")}

    def built(self) -> list[str]:
        return (self.root / "docker.log").read_text().splitlines()

    def test_a_dist_that_was_there_is_still_there(self):
        self.write(f"services/cart/commons/dist/{WHEEL}")
        before = self.files("cart")

        result = self.build()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.files("cart"), before)
        self.assertIn(f"commons/dist/{WHEEL}", before)

    def test_a_dist_the_script_copied_is_removed(self):
        result = self.build()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.built(), [f"cart: {WHEEL}", f"report: {WHEEL}"])
        self.assertEqual(self.files("cart"), {"Dockerfile.prod"})
        self.assertEqual(self.files("report"), {"Dockerfile.prod"})

    def test_other_files_in_commons_are_kept(self):
        self.write("services/cart/commons/notes.txt")

        self.build()

        self.assertEqual(self.files("cart"), {"Dockerfile.prod", "commons", "commons/notes.txt"})

    def test_a_failed_build_leaves_nothing_behind_and_stops(self):
        result = self.build(fail_for="cart")

        self.assertEqual(result.returncode, 1)
        self.assertIn("Failed to build cart", result.stdout)
        self.assertEqual(self.files("cart"), {"Dockerfile.prod"})
        self.assertEqual(len(self.built()), 1)


if __name__ == "__main__":
    unittest.main()
