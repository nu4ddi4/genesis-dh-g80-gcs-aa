#!/bin/sh
# Independent recovery guard, not part of either overlay generation.
# Invoked once by rc.sysinit, before any GCS mount. Normal updates never replace it.
# --test-root is a host-only filesystem fixture; it never mounts or runs payloads.
PATH=/sbin:/usr/sbin:/bin:/usr/bin
export PATH
ROOT=
MODE=boot
if [ "$#" -gt 0 ]; then
    case "$1" in
        confirm) MODE=confirm; shift ;;
        --test-root)
            [ "$#" -ge 2 ] && [ -n "$2" ] && [ "$2" != / ] && [ -d "$2" ] || exit 2
            ROOT=$2; shift 2; MODE=test
            if [ "${1:-}" = confirm ]; then MODE=confirm; shift; fi ;;
        *) exit 2 ;;
    esac
fi
[ "$#" -eq 0 ] || exit 2
OV="$ROOT/usr_data/dh_gcs_v1"
G="$ROOT/usr_data/dh_gcs_recovery"
SD="$ROOT/navi"
PENDING="$G/pending"
HOLD="$G/hold"
TOKEN="$ROOT/tmp/dh_gcs_recovery_trial"

log() {
    printf '%s\n' "gcs-recovery: $*" >&2
    [ -n "$ROOT" ] || printf '%s\n' "gcs-recovery: $*" > /dev/kmsg 2>/dev/null || true
}
durable() {
    # Flush before and after the same-filesystem rename; never acknowledge a failed write.
    # mv treats an existing directory as a destination container.
    [ ! -d "$1" ] && [ ! -L "$1" ] && [ ! -L "$1.tmp" ] &&
    (umask 077; printf '%s\n' "$2" > "$1.tmp") && sync &&
        mv -f "$1.tmp" "$1" && sync
}
clear() { rm -f "$1" && sync; }
hold() { log "$1; stock requested"; durable "$HOLD" "$1" || log "WARNING: cannot persist hold"; }
marker() {
    [ -e "$SD/$1" ] || [ -e "$SD/$1.txt" ] || [ -e "$SD/$1.TXT" ] ||
    [ -e "$SD/$2" ] || [ -e "$SD/$2.txt" ]
}
valid() {
    d=$1
    pin=$(awk 'NF==2 {print $2}' "$d/.ready_v1" 2>/dev/null)
    [ -d "$d" ] && [ ! -L "$d" ] && [ -s "$d/.ready_v1" ] &&
        [ -n "$pin" ] && [ "$(md5sum "$d/.recovery.md5" 2>/dev/null | awk '{print $1}')" = "$pin" ] &&
        [ -s "$d/.recovery.md5" ] && [ -x "$d/boot_hook.sh" ] &&
        [ -x "$d/post_boot.sh" ] &&
        (cd "$d" && md5sum -c .recovery.md5 >/dev/null 2>&1) &&
        /bin/dash -n "$d/boot_hook.sh" && /bin/dash -n "$d/post_boot.sh"
}
bootable() {
    valid "$1" || return 1
    count=$(cat "$1/.boot_fail_count" 2>/dev/null) || return 1
    case "$count" in 0|1|2) return 0 ;; *) return 1 ;; esac
}
move() { [ ! -e "$2" ] && [ ! -L "$2" ] && mv "$1" "$2" && sync; }
quarantine() {
    [ ! -e "$1" ] && [ ! -L "$1" ] && return 0
    move "$1" "$2"
}
restore_interrupted() {
    phase=$(cat "$PENDING" 2>/dev/null) || return 1
    case "$phase" in
        previous)
            # Before promotion, OV is the old version. After promotion, _old
            # is the old version. Since it is never removed in a trial, a
            # missing _old means either promotion did not start or rollback
            # already restored it (power loss before journal close).
            if [ -d "${OV}_old" ]; then
                quarantine "$OV" "${OV}_failed" || return 1
                move "${OV}_old" "$OV" || return 1
            fi
            quarantine "${OV}_new" "${OV}_failed_stage" || return 1
            valid "$OV" || return 1
            clear "$PENDING" || return 1
            log "interrupted or unconfirmed trial rolled back"
            ;;
        first)
            # No previous generation: leave the failed material for inspection,
            # but do not activate it again even if the SD remains inserted.
            quarantine "$OV" "${OV}_failed" || return 1
            quarantine "${OV}_new" "${OV}_failed_stage" || return 1
            durable "$HOLD" "first-generation trial failed" || return 1
            clear "$PENDING" || return 1
            ;;
        *) return 1 ;;
    esac
}
retire_reset() {
    # Refuse to clear the counter if the one-shot marker cannot be retired.
    # Test fixtures have no mount operations at all.
    if [ -z "$ROOT" ]; then
        mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null || return 1
    fi
    ok=1
    for f in "$SD/RESET_GCS_WATCHDOG" "$SD/RESET_GCS_WATCHDOG.txt" "$SD/RESET_GCS_WATCHDOG.TXT" "$SD/reset_gcs_watchdog" "$SD/reset_gcs_watchdog.txt"; do
        [ -e "$f" ] || continue
        d="$f.done.$$"
        move "$f" "$d" || ok=0
    done
    if [ -z "$ROOT" ]; then
        mount -n -o remount,ro /navi 2>/dev/null || mount -o remount,ro /navi 2>/dev/null || ok=0
    fi
    [ "$ok" = 1 ] && ! marker RESET_GCS_WATCHDOG reset_gcs_watchdog
}
# A successful copy alone does not mean the root filesystem is protected.
# Ignore the kernel's synthetic rootfs entry. Never block boot indefinitely.
restore_root_ro() {
    attempt=1
    while [ "$attempt" -le 4 ]; do
        if mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null; then
            if awk '$2 == "/" && $3 != "rootfs" { ro = ($4 ~ /(^|,)ro(,|$)/) }
                    END { exit !ro }' /proc/mounts; then
                return 0
            fi
        fi
        [ "$attempt" -lt 4 ] || break
        log "root read-only remount not confirmed; retry $attempt"
        sleep 1
        attempt=$((attempt + 1))
    done
    return 1
}
uninstall() {
    # Do not remove ANY overlay or recovery file until the exact factory
    # backup is restored and verified. Keep recovery files as evidence.
    rc="$ROOT/etc/rc.d/rc.sysinit"
    bak="$rc.dh_orig"
    want=$(cat "$G/rc.sysinit.orig.md5" 2>/dev/null) || return 1
    [ -s "$bak" ] && [ ! -L "$bak" ] &&
        [ "$(md5sum "$bak" | awk '{print $1}')" = "$want" ] &&
        /bin/dash -n "$bak" || return 1
    if [ -z "$ROOT" ]; then
        mount -n -o remount,rw / 2>/dev/null || mount -o remount,rw / 2>/dev/null || return 1
    fi
    ok=0
    # rc.sysinit is still open by the parent shell. Replacing its last
    # link can leave an orphan that prevents ext4 remount,ro until exit.
    # Preserve that inode without changing the verified factory backup.
    saved="$rc.dh_pre_uninstall"
    if [ -f "$rc" ] && [ ! -L "$rc" ] && [ ! -L "$saved" ] &&
        { [ "$rc" -ef "$saved" ] || { [ ! -e "$saved" ] && ln "$rc" "$saved"; }; } &&
        cp -pf "$bak" "$rc.recovery.tmp" && chmod 755 "$rc.recovery.tmp" &&
        /bin/dash -n "$rc.recovery.tmp" && sync &&
        mv -f "$rc.recovery.tmp" "$rc" && sync &&
        [ "$(md5sum "$rc" | awk '{print $1}')" = "$want" ]; then
        ok=1
    fi
    if [ -z "$ROOT" ] && ! restore_root_ro; then
        if [ "$ok" = 1 ]; then
            restore_error="factory startup verified but root read-only remount unconfirmed"
        else
            restore_error="factory restore and root read-only remount unconfirmed"
        fi
        return 1
    fi
    [ "$ok" = 1 ] || return 1
    durable "$G/last_result" "factory rc.sysinit restored and verified; recovery files retained" || return 1
    log "factory rc.sysinit restored and verified; recovery files retained"
    return 0
}
[ -d "$G" ] && [ ! -L "$G" ] || exit 0
if [ "$MODE" = confirm ]; then
    # Only a candidate started by this guard in THIS boot can acknowledge.
    [ -f "$TOKEN" ] && [ -f "$PENDING" ] && [ ! -e "$HOLD" ] &&
        [ "$(cat "$TOKEN" 2>/dev/null)" = "$(cat "$OV/.ready_v1" 2>/dev/null)" ] || exit 1
    valid "$OV" && durable "$OV/.healthy_v1" "$(cat "$OV/.ready_v1")" && clear "$PENDING" && clear "$TOKEN"
    exit $?
fi
rm -f "$TOKEN" || exit 0
if marker UNINSTALL_GCS uninstall_gcs; then
    restore_error="factory restore failed; backups preserved"
    uninstall || hold "$restore_error"
    exit 0
fi
if marker DISABLE_GCS disable_gcs; then
    log "manual stock boot (no changes)"
    exit 0
fi
if [ -e "$PENDING" ]; then
    restore_interrupted || { hold "interrupted update could not be recovered"; exit 0; }
fi
if marker RESET_GCS_WATCHDOG reset_gcs_watchdog; then
    if ! retire_reset; then hold "reset marker could not be retired"; exit 0; fi
    if valid "$OV"; then
        durable "$OV/.boot_fail_count" 0 || { hold "reset counter write failed"; exit 0; }
    elif ! bootable "${OV}_new"; then
        hold "no verified generation to reset"; exit 0
    fi
    clear "$HOLD" || { hold "reset failed"; exit 0; }
fi
[ ! -e "$HOLD" ] || { log "latched stock mode"; exit 0; }
# With no mounted map SD, do not attempt an aftermarket UI. The test-root
# fixture intentionally exercises the storage state without a real mount.
if [ -z "$ROOT" ] && ! awk '$2 == "/navi" { found=1 } END { exit !found }' /proc/mounts; then
    log "map SD not mounted; stock requested"; exit 0
fi

if [ -e "${OV}_new/.ready_v1" ]; then
    if ! bootable "${OV}_new"; then
        hold "candidate checksum or script verification failed"; exit 0
    fi
    [ ! -e "${OV}_old" ] && [ ! -L "${OV}_old" ] ||
        { hold "previous generation still present; refusing another swap"; exit 0; }
    if [ -e "$OV" ] || [ -L "$OV" ]; then
        # A legacy slot may lack the manifest; retain it, but do not run it
        # if rollback cannot verify it.
        durable "$PENDING" previous && move "$OV" "${OV}_old" ||
            { hold "could not preserve current generation"; exit 0; }
    else
        durable "$PENDING" first || { hold "could not journal first installation"; exit 0; }
    fi
    move "${OV}_new" "$OV" || { hold "candidate promotion failed"; exit 0; }
    durable "$TOKEN" "$(cat "$OV/.ready_v1")" || { hold "could not record trial boot"; exit 0; }
fi
# A corrupted or repeatedly unhealthy confirmed generation can fall back to
# a previous verified generation, without invoking the bad candidate.
# A first install interrupted before the ready marker is normal: stock.
if [ ! -e "$OV" ] && [ ! -L "$OV" ] && [ ! -e "$PENDING" ] && [ ! -e "${OV}_old" ]; then
    log "no armed generation; stock requested"; exit 0
fi
if ! bootable "$OV"; then
    if [ ! -e "$PENDING" ] && bootable "${OV}_old"; then
        durable "$PENDING" previous && restore_interrupted ||
            { hold "could not roll back invalid active generation"; exit 0; }
    elif [ -e "$PENDING" ]; then
        log "trial invalid; will recover on next boot"; exit 0
    else
        hold "no verified healthy overlay"; exit 0
    fi
fi
if [ "$MODE" = test ]; then
    printf '%s\n' ACTIVATE
    exit 0
fi
# Guard does not alter any factory file during ordinary boot. No forced reboot.
GCS_RECOVERY_ACTIVE=1 /bin/sh "$OV/boot_hook.sh"
activation_rc=$?
if [ "$activation_rc" -ne 0 ]; then
    if [ "$activation_rc" = 2 ]; then
        hold "mount rollback incomplete or hook error; mixed state possible"
    elif [ -f "$PENDING" ]; then
        log "trial activation failed; journal retained for next boot rollback"
    elif valid "${OV}_old"; then
        durable "$PENDING" previous || hold "cannot record previous-generation fallback"
    else
        hold "overlay activation failed"
    fi
fi
exit 0
