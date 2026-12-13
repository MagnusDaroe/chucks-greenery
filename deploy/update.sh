#!/usr/bin/env bash
# Pull new commits from the remote and apply them, safely:
#   - never while a watering is running (waits for the shared lock)
#   - never over local edits on the Pi (skips and says so)
#   - only fast-forwards (never merges or rewrites anything)
#   - rolls back if the new config or tests fail, so the old version keeps watering
#
# Run hourly by greenery-update.timer (as root). Can also be run by hand:
#   sudo bash deploy/update.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

git_() { as_user git -C "$REPO" "$@"; }

ensure_data_dir
exec 9<"$LOCK"
flock -w 300 9 || die "a watering has held the lock for 5 min; trying again next time"

changed="$(git_ status --porcelain --untracked-files=no)"
if [[ -n $changed ]]; then
    log "local changes on the Pi:"
    echo "$changed"
    die "not updating over local edits. Inspect with 'git -C $REPO diff'; set them aside with 'git -C $REPO stash'"
fi

git_ fetch --quiet origin || die "git fetch failed (network or SSH key?)"

old="$(git_ rev-parse HEAD)"
new="$(git_ rev-parse '@{upstream}')"
if [[ $old == "$new" ]]; then
    log "up to date at $(git_ rev-parse --short HEAD)"
    exit 0
fi

git_ merge --ff-only --quiet '@{upstream}' \
    || die "can't fast-forward: the Pi has commits that aren't on the remote"
log "updated $(git_ rev-parse --short "$old") -> $(git_ rev-parse --short "$new"):"
git_ log --oneline "$old..$new"

# Validate the new version; if it's broken, go back to the one that worked.
if ! as_user python3 "$REPO/src/main.py" --check-config \
   || ! (cd "$REPO" && as_user python3 -m unittest discover -s tests -q); then
    git_ reset --hard --quiet "$old"   # safe: the tree was clean before the merge
    die "new version failed checks; rolled back to $(git_ rev-parse --short "$old")"
fi

# Re-apply systemd units only if they changed. Runs the *new* setup.sh in a
# fresh process, so changes to the deploy scripts themselves are picked up.
if ! git_ diff --quiet "$old" "$new" -- deploy/; then
    log "deploy/ changed, reinstalling systemd units"
    bash "$REPO/deploy/setup.sh" --units-only
fi

# Running services (the website) still have the old code loaded.
restart_daemons "$(read_role)"

log "update applied"
