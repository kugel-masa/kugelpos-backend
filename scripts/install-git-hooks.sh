#!/bin/sh
# Install the repository's git hooks into this clone (shared by its worktrees).
# The hook is copied, not linked, so removing a worktree cannot leave a broken
# link that git would silently skip. Run this again after the hook changes.
set -e
top="$(git rev-parse --show-toplevel)"
hooks="$(git rev-parse --git-common-dir)/hooks"
src="$top/scripts/git-hooks/pre-push"
dest="$hooks/pre-push"
marker="blocked-terms pre-push hook"
mkdir -p "$hooks"
if [ -L "$dest" ]; then
    rm -f "$dest"
elif [ -e "$dest" ] && ! grep -q "$marker" "$dest"; then
    echo "An existing pre-push hook is in $hooks; move it away first." >&2
    exit 1
fi
cp "$src" "$dest.tmp"
chmod +x "$dest.tmp"
mv -f "$dest.tmp" "$dest"
echo "Installed pre-push hook into $hooks"
