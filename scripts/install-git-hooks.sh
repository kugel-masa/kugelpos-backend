#!/bin/sh
# Install the repository's git hooks into this clone (shared by its worktrees).
set -e
top="$(git rev-parse --show-toplevel)"
hooks="$(git rev-parse --git-common-dir)/hooks"
mkdir -p "$hooks"
if [ -e "$hooks/pre-push" ] && [ ! -L "$hooks/pre-push" ]; then
    echo "An existing pre-push hook is in $hooks; move it away first." >&2
    exit 1
fi
ln -sf "$top/scripts/git-hooks/pre-push" "$hooks/pre-push"
chmod +x "$top/scripts/git-hooks/pre-push"
echo "Installed pre-push hook into $hooks"
