# Shared helpers for setup.sh and update.sh. Sourced, not run directly.
#
# Unit files live in deploy/<role>/ (pi or server).

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Everything runs as whoever owns the repo folder (e.g. escraftpi), never root.
RUN_USER="$(stat -c %U "$REPO")"
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
LOCK="$REPO/data/greenery.lock"
ROLE_FILE="$REPO/data/role"     # "pi" or "server", written by setup.sh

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

# Machines set up before roles existed were all Pis.
read_role() {
    if [[ -f $ROLE_FILE ]]; then cat "$ROLE_FILE"; else echo pi; fi
}

# Fill in the unit templates in deploy/<role>/ and (re)install them. Needs root.
# Units with an [Install] section (timers, the website) are enabled and
# (re)started. Units named greenery* that are no longer in the repo are removed.
install_units() {
    local role="$1" dir="$REPO/deploy/$1" unit name
    [[ $EUID -eq 0 ]] || die "installing systemd units needs root: sudo bash $REPO/deploy/setup.sh --units-only"
    [[ -d $dir ]] || die "no systemd units for role '$role' (expected $dir)"

    local -a installed=() enable=()
    for unit in "$dir"/*.service "$dir"/*.timer; do
        [[ -e $unit ]] || continue
        name="$(basename "$unit")"
        sed -e "s#@USER@#$RUN_USER#g" -e "s#@REPO@#$REPO#g" "$unit" > "/etc/systemd/system/$name"
        installed+=("$name")
        grep -q '^\[Install\]' "$unit" && enable+=("$name")
    done

    for unit in /etc/systemd/system/greenery*.service /etc/systemd/system/greenery*.timer; do
        [[ -e $unit ]] || continue
        name="$(basename "$unit")"
        if ! printf '%s\n' "${installed[@]}" | grep -qxF "$name"; then
            systemctl disable --now "$name" >/dev/null 2>&1 || true
            rm -f "$unit"
            log "removed old unit $name"
        fi
    done

    systemctl daemon-reload
    systemctl enable "${enable[@]}" >/dev/null 2>&1
    systemctl restart "${enable[@]}"   # so changed schedules / code take effect now
    log "installed ${#installed[@]} systemd units (role $role, user $RUN_USER, repo $REPO)"
}

# Long-running services (those with Restart=) keep old code in memory after a
# pull; restart them. Needs root; does nothing for services that aren't running.
restart_daemons() {
    local role="$1" unit
    [[ $EUID -eq 0 ]] || return 0
    for unit in "$REPO/deploy/$role"/*.service; do
        [[ -e $unit ]] && grep -q '^Restart=' "$unit" || continue
        systemctl try-restart "$(basename "$unit")" && log "restarted $(basename "$unit")"
    done
}

# The python side opens the lock files for writing, so they must belong to the user.
ensure_data_dir() {
    as_user mkdir -p "$REPO/data"
    [[ -e $LOCK ]] || as_user touch "$LOCK"
}
