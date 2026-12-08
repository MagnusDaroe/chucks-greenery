# Shared helpers for setup.sh and update.sh. Sourced, not run directly.

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Everything runs as whoever owns the repo folder (e.g. escraftpi), never root.
RUN_USER="$(stat -c %U "$REPO")"
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
LOCK="$REPO/data/greenery.lock"
UNITS=(greenery.service greenery.timer greenery-update.service greenery-update.timer)
TIMERS=(greenery.timer greenery-update.timer)

log() { echo "[$(basename "$0")] $*"; }
die() { echo "[$(basename "$0")] ERROR: $*" >&2; exit 1; }

# Run a command as the repo owner. BatchMode makes git fail instead of hanging
# on a password/passphrase prompt when run from systemd.
as_user() {
    if [[ $EUID -eq 0 ]]; then
        runuser -u "$RUN_USER" -- env HOME="$RUN_HOME" \
            GIT_SSH_COMMAND="ssh -o BatchMode=yes" "$@"
    else
        GIT_SSH_COMMAND="ssh -o BatchMode=yes" "$@"
    fi
}

# Fill in the unit templates and (re)install them. Needs root.
install_units() {
    [[ $EUID -eq 0 ]] || die "installing systemd units needs root: sudo bash $REPO/deploy/setup.sh --units-only"
    local unit
    for unit in "${UNITS[@]}"; do
        sed -e "s#@USER@#$RUN_USER#g" -e "s#@REPO@#$REPO#g" \
            "$REPO/deploy/$unit" > "/etc/systemd/system/$unit"
    done
    systemctl daemon-reload
    systemctl enable --now "${TIMERS[@]}" >/dev/null 2>&1
    log "systemd units installed for user $RUN_USER, repo $REPO"
}

# The python side opens the lock file for writing, so it must belong to the user.
ensure_data_dir() {
    as_user mkdir -p "$REPO/data"
    [[ -e $LOCK ]] || as_user touch "$LOCK"
}
