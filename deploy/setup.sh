#!/usr/bin/env bash
# Set up Chuck's Greenery on this machine. Safe to run again at any time.
#
#   sudo bash deploy/setup.sh pi              full setup of the Pi
#   sudo bash deploy/setup.sh server          full setup of the server (not built yet)
#   sudo bash deploy/setup.sh --units-only    only (re)install this machine's systemd units
#
# The role is remembered in data/role, so later runs and update.sh know it.
#
# Afterwards:
#   systemctl list-timers 'greenery*'         when the next runs are
#   journalctl -u greenery.service -f         watering log
#   journalctl -u greenery-capture.service    photo log
#   journalctl -u greenery-update.service     update log
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

usage="usage: sudo bash $0 pi|server   or   sudo bash $0 --units-only"
role="" units_only=false
for arg in "$@"; do
    case $arg in
        pi|server) role=$arg ;;
        --units-only) units_only=true ;;
        *) die "$usage" ;;
    esac
done

[[ $EUID -eq 0 ]] || die "run with sudo. $usage"
[[ $RUN_USER != root ]] || die "the repo is owned by root; clone it as your normal user instead"

if $units_only; then
    install_units "${role:-$(read_role)}"
    exit 0
fi
[[ -n $role ]] || die "say which machine this is. $usage"
[[ $role == pi ]] || die "server setup isn't built yet"

log "repo: $REPO   user: $RUN_USER   role: $role"

# 1. Python 3.11+ (tomllib), gpiozero for the pumps, picamera2 for the camera
as_user python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "python3 is older than 3.11; tomllib is missing"
missing=()
as_user python3 -c 'import gpiozero' 2>/dev/null || missing+=(python3-gpiozero)
as_user python3 -c 'import picamera2' 2>/dev/null || missing+=(python3-picamera2)
if (( ${#missing[@]} )); then
    log "installing ${missing[*]}"
    apt-get update -q && apt-get install -y -q "${missing[@]}"
fi

# 2. Hardware access without root: gpio for the pumps, video for the camera
for group in gpio video; do
    if ! id -nG "$RUN_USER" | grep -qw "$group"; then
        usermod -aG "$group" "$RUN_USER"
        log "added $RUN_USER to the $group group (takes effect for new logins)"
    fi
done

# 3. Is a camera connected? (informational; via picamera2, so it works on
#    Raspberry Pi OS and Ubuntu alike)
cameras="$(as_user python3 -c '
from picamera2 import Picamera2
for c in Picamera2.global_camera_info():
    print(c.get("Model", "?"), c.get("Id", ""))' 2>/dev/null || true)"
if [[ -n $cameras ]]; then
    log "camera detected: $cameras"
else
    log "WARNING: no camera detected. Check the ribbon cable (power off first)"
    log "         and that /boot/firmware/config.txt has camera_auto_detect=1."
fi

# 4. Data folder, lock file and role, owned by the user
ensure_data_dir
echo "$role" | as_user tee "$ROLE_FILE" >/dev/null

# 5. Can this machine pull without a password prompt? (needed for auto-update)
if as_user git -C "$REPO" ls-remote --exit-code origin HEAD >/dev/null 2>&1; then
    log "git: can reach origin without a prompt"
else
    log "WARNING: 'git fetch' needs a password/passphrase or can't reach origin;"
    log "         auto-update will fail until $RUN_USER has a passphrase-less SSH key on GitHub"
fi

# 6. Config sanity check before anything starts
as_user python3 "$REPO/src/main.py" --check-config || die "fix config/config.toml first"

# 7. Timers
install_units "$role"

log "watering status:"
as_user python3 "$REPO/src/main.py" --status || true
log "photo status:"
as_user python3 "$REPO/src/capture.py" --status || true
log "done. Next runs:"
systemctl list-timers 'greenery*' --no-pager
