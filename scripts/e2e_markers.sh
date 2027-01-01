#!/bin/bash
# Copyright 2026 masa@kugel
#
# Which e2e tests to run against the stack that is up. Sourced by the test
# runners, which pass $E2E_MARKERS to pytest -m.
#
# Under CART_REQUEST_SNAPSHOT_MODE=REQUIRED cart refuses a request without its
# snapshot, so the tests marked `dual_only`, which check what it does with one,
# are left out (#156). Otherwise every e2e test runs.
#
# The mode is read from the running cart container and not from
# services/cart/.env, which a running container does not follow. Set
# E2E_SNAPSHOT_MODE to name it for a stack that cannot be asked, e.g. a remote
# one. It has a name of its own because the unit and integration tests read
# CART_REQUEST_SNAPSHOT_MODE as a setting.

_e2e_snapshot_mode() {
    if [ -n "${E2E_SNAPSHOT_MODE:-}" ]; then
        echo "$E2E_SNAPSHOT_MODE"
        return
    fi
    local compose="docker compose"
    if command -v docker-compose > /dev/null 2>&1; then
        compose="docker-compose"
    fi
    $compose -f "$(dirname "${BASH_SOURCE[0]}")/../services/docker-compose.yaml" exec -T cart \
        sh -c 'echo "${CART_REQUEST_SNAPSHOT_MODE:-DUAL}"' < /dev/null 2> /dev/null || echo "unknown"
}

E2E_MARKERS="e2e"
case "$(_e2e_snapshot_mode | tr -d '[:space:]' | tr '[:lower:]' '[:upper:]')" in
    REQUIRED)
        E2E_MARKERS="e2e and not dual_only"
        echo "cart runs in REQUIRED mode: leaving out the dual_only tests"
        ;;
    UNKNOWN)
        echo "⚠ Could not read cart's CART_REQUEST_SNAPSHOT_MODE: running every e2e test, as for DUAL"
        ;;
esac
