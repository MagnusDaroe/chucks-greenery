#!/usr/bin/env bash
# Set up Chuck's Greenery on this machine. Safe to run again at any time.
#
#   sudo bash deploy/setup.sh pi              the Pi: watering + photos
#   sudo bash deploy/setup.sh server          the server: pull from the Pi + website
#   sudo bash deploy/setup.sh --units-only    only (re)install this machine's systemd units
#
# The role is remembered in data/role, so later runs and update.sh know it.
#
# Afterwards:
#   systemctl list-timers 'greenery*'         when the next runs are
#   journalctl -u greenery.service -f         Pi: watering log
#   journalctl -u greenery-capture.service    Pi: photo log
#   journalctl -u greenery-pull.service       server: pull log
#   journalctl -u greenery-update.service     both: update log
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

log "repo: $REPO   user: $RUN_USER   role: $role"

# Install missing apt packages (Raspberry Pi OS, Debian, Ubuntu). Elsewhere: say what's missing.
apt_install() {
    (( $# )) || return 0
    if command -v apt-get >/dev/null; then
        log "installing $*"
        apt-get update -q && apt-get install -y -q "$@"
    else
        die "please install these packages yourself, then run setup again: $*"
    fi
}

# ---------------------------------------------------------------------------
# Both: Python, data folder, role, git access
# ---------------------------------------------------------------------------
as_user python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
    || die "python3 is older than 3.11; tomllib is missing"
ensure_data_dir
echo "$role" | as_user tee "$ROLE_FILE" >/dev/null

if as_user git -C "$REPO" ls-remote --exit-code origin HEAD >/dev/null 2>&1; then
    log "git: can reach origin without a prompt"
else
    log "WARNING: 'git fetch' needs a password/passphrase or can't reach origin;"
    log "         auto-update will fail until $RUN_USER has a passphrase-less SSH key on GitHub"
fi

# ---------------------------------------------------------------------------
# Pi: pumps + camera
# ---------------------------------------------------------------------------
setup_pi() {
    local missing=()
    as_user python3 -c 'import gpiozero' 2>/dev/null || missing+=(python3-gpiozero)
    as_user python3 -c 'import picamera2' 2>/dev/null || missing+=(python3-picamera2)
    command -v rsync >/dev/null || missing+=(rsync)       # the server pulls with rsync
    apt_install "${missing[@]}"

    # Hardware access without root: gpio for the pumps, video for the camera
    local group
    for group in gpio video; do
        if ! id -nG "$RUN_USER" | grep -qw "$group"; then
            usermod -aG "$group" "$RUN_USER"
            log "added $RUN_USER to the $group group (takes effect for new logins)"
        fi
    done

    # Is a camera connected? (via picamera2: works on Raspberry Pi OS and Ubuntu)
    local cameras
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

    as_user python3 "$REPO/src/main.py" --check-config || die "fix config/config.toml first"
    install_units pi

    log "watering status:"
    as_user python3 "$REPO/src/main.py" --status || true
    log "photo status:"
    as_user python3 "$REPO/src/capture.py" --status || true
}

# ---------------------------------------------------------------------------
# Server: pull from the Pi + website
# ---------------------------------------------------------------------------
setup_server() {
    local missing=()
    command -v rsync >/dev/null || missing+=(rsync)
    command -v ssh >/dev/null || missing+=(openssh-client)
    apt_install "${missing[@]}"

    as_user python3 "$REPO/src/main.py" --check-config || die "fix config/config.toml first"
    as_user python3 "$REPO/src/pull.py" --check || die "fix config/server.toml first"

    # SSH key the server uses to log in to the Pi (no passphrase: it runs unattended)
    local key="$RUN_HOME/.ssh/id_ed25519" target
    if [[ ! -f $key ]]; then
        as_user mkdir -p "$RUN_HOME/.ssh"
        as_user ssh-keygen -q -t ed25519 -N "" -f "$key" -C "greenery-server@$(hostname)"
        log "created SSH key $key"
    fi
    target="$(as_user python3 "$REPO/src/pull.py" --print-target)"
    if [[ -n $target ]]; then
        if as_user ssh -o BatchMode=yes -o ConnectTimeout=10 \
                -o StrictHostKeyChecking=accept-new "$target" true 2>/dev/null; then
            log "ssh: can log in to the Pi ($target) without a password"
        else
            log "WARNING: can't log in to the Pi ($target) without a password yet. Run once,"
            log "         as $RUN_USER (not sudo), and enter the Pi's password:"
            log "             ssh-copy-id -i $key.pub $target"
            log "         Until then every pull fails (the website still runs)."
        fi
    fi

    install_units server

    log "first pull:"
    as_user python3 "$REPO/src/pull.py" || true
    local port
    port="$(as_user python3 -c 'import tomllib,sys; print(tomllib.load(open(sys.argv[1],"rb")).get("web",{}).get("port",8080))' "$REPO/config/server.toml")"
    log "website: http://$(hostname):$port"
}

case $role in
    pi) setup_pi ;;
    server) setup_server ;;
esac

log "done. Next runs:"
systemctl list-timers 'greenery*' --no-pager
