#!/usr/bin/env python3
"""Check that every service locks the kugel_common wheel built from this commit.

Run it after run_build_common.sh. The build is reproducible, so a different
hash means commons changed and the services' Pipfile.lock did not follow.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PACKAGE = "kugel-common"


def check(root: Path) -> list[tuple[str, str]]:
    """Return (file, message) for everything that is wrong."""
    dist = root / "services/commons/dist"
    wheels = sorted(dist.glob("kugel_common-*.whl"))
    if len(wheels) != 1:
        found = ", ".join(wheel.name for wheel in wheels) or "none"
        return [("services/commons/dist", f"expected exactly one kugel_common wheel, found: {found}")]
    wheel = wheels[0]
    expected_file = f"commons/dist/{wheel.name}"
    expected_hash = "sha256:" + hashlib.sha256(wheel.read_bytes()).hexdigest()

    # commons itself is the one project that does not install the wheel
    locks = [lock for lock in sorted(root.glob("services/*/Pipfile.lock")) if lock.parent.name != "commons"]
    if not locks:
        return [("services", "no service has a Pipfile.lock, so nothing was checked")]

    problems = []
    for lock in locks:
        name = lock.relative_to(root).as_posix()
        entry = json.loads(lock.read_text(encoding="utf-8")).get("default", {}).get(PACKAGE)
        if entry is None:
            problems.append((name, f"{PACKAGE} is not locked"))
            continue
        locked_file = entry.get("file", "").removeprefix("./")
        if locked_file != expected_file:
            problems.append(
                (name, f"{PACKAGE} is locked to {locked_file or 'no file'}, but the build made {expected_file}")
            )
        if entry.get("hashes") != [expected_hash]:
            locked = ", ".join(entry.get("hashes", [])) or "no hash"
            problems.append((name, f"{PACKAGE} is locked with {locked}, but the built wheel is {expected_hash}"))
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=REPO, help="repository to check (default: this one)")
    problems = check(parser.parse_args().root)
    for file, message in problems:
        print(f"::error file={file},title=kugel_common lock::{message}")
    if problems:
        print("If commons changed, run scripts/update_common_and_rebuild.sh and commit the locks.")
        return 1
    print("Every service locks the kugel_common wheel that this commit builds.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
