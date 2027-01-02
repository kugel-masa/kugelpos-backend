"""The lock check accepts only the wheel that was just built."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "ci/check_common_lock.py"
WHEEL = "kugel_common-1.0.0-py3-none-any.whl"
HASH = "sha256:" + hashlib.sha256(b"wheel").hexdigest()


class CheckCommonLockTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.dist = self.root / "services/commons/dist"
        self.dist.mkdir(parents=True)
        (self.dist / WHEEL).write_bytes(b"wheel")
        (self.root / "services/commons/Pipfile.lock").write_text('{"default": {}}')
        self.lock("cart")
        self.lock("stock")

    def lock(self, service: str, file: str = f"commons/dist/{WHEEL}", hashes: tuple[str, ...] = (HASH,)) -> None:
        self.write_lock(service, {"default": {"kugel-common": {"file": file, "hashes": list(hashes)}}})

    def write_lock(self, service: str, content: dict) -> None:
        path = self.root / "services" / service / "Pipfile.lock"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(content))

    def check(self) -> tuple[int, list[str]]:
        command = [sys.executable, str(SCRIPT), "--root", str(self.root)]
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.stderr, "")
        return result.returncode, [line for line in result.stdout.splitlines() if line.startswith("::error ")]

    def assert_refused(self, *where: str) -> None:
        code, errors = self.check()
        self.assertEqual(code, 1)
        self.assertEqual([error.split("file=")[1].split(",")[0] for error in errors], list(where))

    def test_matching_locks_pass(self):
        self.assertEqual(self.check(), (0, []))

    def test_another_hash_fails(self):
        self.lock("stock", hashes=("sha256:" + "0" * 64,))
        self.assert_refused("services/stock/Pipfile.lock")

    def test_an_additional_hash_fails(self):
        self.lock("stock", hashes=(HASH, "sha256:" + "0" * 64))
        self.assert_refused("services/stock/Pipfile.lock")

    def test_another_version_fails(self):
        self.lock("cart", file="commons/dist/kugel_common-0.9.0-py3-none-any.whl")
        self.assert_refused("services/cart/Pipfile.lock")

    def test_a_service_without_the_package_fails(self):
        self.write_lock("cart", {"default": {}})
        self.assert_refused("services/cart/Pipfile.lock")

    def test_no_service_lock_fails(self):
        for service in ("cart", "stock"):
            (self.root / "services" / service / "Pipfile.lock").unlink()
        self.assert_refused("services")

    def test_no_wheel_fails(self):
        (self.dist / WHEEL).unlink()
        self.assert_refused("services/commons/dist")

    def test_two_wheels_fail(self):
        (self.dist / "kugel_common-0.9.0-py3-none-any.whl").write_bytes(b"old")
        self.assert_refused("services/commons/dist")


if __name__ == "__main__":
    unittest.main()
