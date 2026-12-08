#!/usr/bin/env bash
# Set up Chuck's Greenery on this Pi. Safe to run again at any time.
#
#   sudo bash deploy/setup.sh               full setup
#   sudo bash deploy/setup.sh --units-only  only (re)install the systemd units
#
# Afterwards:
#   systemctl list-timers 'greenery*'       when the next runs are
#   journalctl -u greenery.service -f       watering log
#   journalctl -u greenery-update.service   update log
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

[[ $EUID -eq 0 ]] || die "run with sudo: sudo bash $0"
[[ $RUN_USER != root ]] || die "the repo is owned by root; clone it as your normal user instead"

if [[ ${1:-} == --units-only ]]; then
    install_units
    exit 0
fi

log "repo: $REPO   user: $RUN_USER"

# 1. Python 3.11+ (tomllib) and gpiozero
as_user python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "python3 is older than 3.11; tomllib is missing"
if ! as_user python3 -c 'import gpiozero' 2>/dev/null; then
    log "installing python3-gpiozero"
    apt-get update -q && apt-get install -y -q python3-gpiozero
fi

# 2. GPIO access without root
if ! id -nG "$RUN_USER" | grep -qw gpio; then
    usermod -aG gpio "$RUN_USER"
    log "added $RUN_USER to the gpio group (takes effect for new logins)"
fi

# 3. Data folder and lock file, owned by the user
ensure_data_dir

# 4. Can the Pi pull without a password prompt? (needed for auto-update)
if as_user git -C "$REPO" ls-remote --exit-code origin HEAD >/dev/null 2>&1; then
    log "git: can reach origin without a prompt"
else
    log "WARNING: 'git fetch' needs a password/passphrase or can't reach origin;"
    log "         auto-update will fail until $RUN_USER has a passphrase-less SSH key on GitHub"
fi

# 5. Config sanity check before anything starts watering
as_user python3 "$REPO/src/main.py" --check-config || die "fix config/config.toml first"

# 6. Timers
install_units

log "what the first watering check will do:"
as_user python3 "$REPO/src/main.py" --dry-run || true
log "done. Next runs:"
systemctl list-timers "${TIMERS[@]}" --no-pager
