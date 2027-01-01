# Copyright 2027 masa@kugel
"""The service takes the origins it allows from CORS_ALLOW_ORIGINS (issue #199)."""
import json
import os
import subprocess
import sys

import pytest

# The middleware is built while app.main is imported, so each case imports it in
# a process of its own.
PROBE = """
import json
from fastapi.middleware.cors import CORSMiddleware
from app.main import app
cors = [m.kwargs for m in app.user_middleware if m.cls is CORSMiddleware]
print("CORS=" + json.dumps([[c["allow_origins"], c["allow_credentials"]] for c in cors]))
"""


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        (None, ["*"]),
        (
            "https://pos.example.com, https://admin.example.com:8443",
            ["https://pos.example.com", "https://admin.example.com:8443"],
        ),
    ],
    ids=["unset", "named"],
)
def test_the_allowed_origins_follow_the_setting(configured, expected):
    env = {name: value for name, value in os.environ.items() if name != "CORS_ALLOW_ORIGINS"}
    env |= {"ALLOW_INSECURE_DEV_SECRETS": "true", "DEBUG": "false"}
    env["TENANT_PROVISIONING_KEY"] = "dev-tenant-provisioning-key-for-development-only"
    if configured is not None:
        env["CORS_ALLOW_ORIGINS"] = configured
    result = subprocess.run([sys.executable, "-c", PROBE], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-2000:]
    line = next(line for line in result.stdout.splitlines() if line.startswith("CORS="))
    assert json.loads(line.removeprefix("CORS=")) == [[expected, False]]
