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
retire_once() {
    # Consume the one-shot marker before booting stock so the NEXT boot returns
    # to G80. Unlike DISABLE_GCS (persistent, never auto-deleted), this marker
    # is renamed out of the way and synced. Never hide a failed retirement.
    if [ -z "$ROOT" ]; then
        mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null || return 1
    fi
    ok=1
    for f in "$SD/DISABLE_GCS_ONCE" "$SD/DISABLE_GCS_ONCE.txt" "$SD/DISABLE_GCS_ONCE.TXT" "$SD/disable_gcs_once" "$SD/disable_gcs_once.txt"; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        n=0
        d="$f.done.$$"
        while [ -e "$d" ] || [ -L "$d" ]; do
            n=$((n + 1))
            [ "$n" -le 20 ] || { ok=0; d=; break; }
            d="$f.done.$$.$n"
        done
        [ -n "$d" ] && move "$f" "$d" || ok=0
    done
    if [ -z "$ROOT" ]; then
        mount -n -o remount,ro /navi 2>/dev/null || mount -o remount,ro /navi 2>/dev/null || ok=0
    fi
    [ "$ok" = 1 ] && ! marker DISABLE_GCS_ONCE disable_gcs_once
}

# Only the internal staging manifest may authorize SD artifact quarantine.
# Never infer ownership from filenames alone; all names are relative basenames
# from this fixed allowlist, and every moved file must match its recorded MD5.
sd_cleanup_manifest_valid() {
    [ -f "$1" ] && [ ! -L "$1" ] && awk '
        BEGIN {
            n=split("g80_overlay.tar g80_patch_v3.tar g80_manual_v16.tar g80_18_upgrade.xml UIStateManagerDaemon_v30 AppProjection_v28 APPNAVI_v25 dhavn_wm_v18 AppSettings_v11 AppHomeMenu_v11 AppBtPhone_v11 AppStandBy_v11 libqmlstatusbarplugin_v13.so liblinux-head-unit_v21.so libAAPMediaFramework_v21.so libiPodController_v6.so librpmclient_v18.so asound_v27.conf libaa_hud_bridge.so libnavi_tbt_guard.so boot_hook_v1.sh post_boot_v1.sh recovery_guard_v1.sh", names, " ")
            for (i=1; i<=n; i++) required[names[i]]=1
            optional["AppUpgrade"]=1
            optional["install_gcs_v1.sh"]=1
            optional["INSTALL_GCS_V1"]=1
            optional["HOW_TO_INSTALL.txt"]=1
            optional["AA_DPI.txt"]=1
        }
        NR>28 { bad=1; exit }
        NF!=2 || length($1)!=32 || $1 !~ /^[0-9a-f]+$/ { bad=1; next }
        {
            if (!($2 in required) && !($2 in optional)) bad=1
            if (seen[$2]++) bad=1
            if ($2 in required) count++
        }
        END { exit (bad || count!=23) }
    ' "$1"
}
sd_cleanup_match() {
    [ -f "$1" ] && [ ! -L "$1" ] &&
        [ "$(md5sum < "$1" 2>/dev/null | awk '{print $1}')" = "$2" ]
}
sd_cleanup_stock_match() {
    [ -f "$1" ] && [ ! -L "$1" ] && command -v sha256sum >/dev/null 2>&1 &&
        [ "$(sha256sum < "$1" 2>/dev/null | awk '{print $1}')" = ebe569cf954df306c37380ae8e7c1f79e64b9b2f67906abcd70519e878899246 ]
}
sd_cleanup_mount_mode() {
    SD_MOUNT_PATH="$SD" awk '
        $2 == ENVIRON["SD_MOUNT_PATH"] {
            found++
            n=split($4, opts, ",")
            for (i=1; i<=n; i++) {
                if (opts[i]=="ro" || opts[i]=="rw") {
                    if (mode!="") bad=1
                    mode=opts[i]
                }
            }
        }
        END {
            if (found==1 && !bad && (mode=="ro" || mode=="rw")) print mode
            else exit 1
        }
    ' /proc/mounts
}
sd_cleanup_remount() {
    (mount -n -o "remount,$1" "$SD" 2>/dev/null ||
        mount -o "remount,$1" "$SD" 2>/dev/null) &&
        [ "$(sd_cleanup_mount_mode)" = "$1" ]
}
sd_cleanup_restore_ro() {
    [ "$cleanup_owned_ro" = 1 ] || return 0
    cleanup_sync_ok=0
    sync || cleanup_sync_ok=1
    cleanup_mode=$(sd_cleanup_mount_mode) || return 1
    if [ "$cleanup_mode" = rw ]; then
        sd_cleanup_remount ro || return 1
    fi
    [ "$cleanup_sync_ok" = 0 ]
}
sd_cleanup_move() {
    # mv -i may return success after declining a collision on EOF. Check the
    # source disappeared and the actual destination retained the expected bytes.
    sd_cleanup_match "$1" "$3" &&
        [ ! -e "$2" ] && [ ! -L "$2" ] || return 1
    cleanup_mv_rc=0
    mv -i "$1" "$2" </dev/null || cleanup_mv_rc=$?
    sync || return 1
    [ "$cleanup_mv_rc" = 0 ] && [ ! -e "$1" ] && [ ! -L "$1" ] &&
        sd_cleanup_match "$2" "$3"
}
cleanup_sd_artifacts() {
    # Only after the internal factory restore and its durable receipt succeed.
    [ -d "$SD" ] && [ ! -L "$SD" ] || return 0
    if [ -e "$SD/KEEP_INSTALLER" ] || [ -L "$SD/KEEP_INSTALLER" ]; then
        log "KEEP_INSTALLER: SD files preserved"
        return 0
    fi
    if ! { [ -d "$SD/MAP" ] && [ ! -L "$SD/MAP" ]; } &&
       ! { [ -d "$SD/DATA" ] && [ ! -L "$SD/DATA" ]; }; then
        log "update-only SD: installer files preserved"
        return 0
    fi
    cleanup_manifest="$G/sd_artifacts.v1"
    if ! sd_cleanup_manifest_valid "$cleanup_manifest"; then
        log "no valid internal SD artifact manifest; SD files preserved"
        return 0
    fi
    cleanup_plan=
    # Preflight the entire plan before touching the card. A changed core file
    # may belong to a different package, so leave all files in that case.
    while IFS=' ' read -r cleanup_hash cleanup_canonical cleanup_extra; do
        case "$cleanup_canonical" in
            AppUpgrade) cleanup_names="AppUpgrade AppUpgrade.installed"; cleanup_optional=1 ;;
            INSTALL_GCS_V1) cleanup_names="INSTALL_GCS_V1 INSTALL_GCS_V1.done"; cleanup_optional=1 ;;
            install_gcs_v1.sh|HOW_TO_INSTALL.txt|AA_DPI.txt) cleanup_names="$cleanup_canonical"; cleanup_optional=1 ;;
            *) cleanup_names="$cleanup_canonical"; cleanup_optional=0 ;;
        esac
        for cleanup_name in $cleanup_names; do
            cleanup_path="$SD/$cleanup_name"
            [ -e "$cleanup_path" ] || [ -L "$cleanup_path" ] || continue
            if ! sd_cleanup_match "$cleanup_path" "$cleanup_hash"; then
                log "SD artifact not verified; preserving $cleanup_name"
                [ "$cleanup_optional" = 1 ] || return 1
                continue
            fi
            cleanup_plan="$cleanup_plan $cleanup_name:$cleanup_hash"
        done
    done < "$cleanup_manifest"
    cleanup_restore_stock=0
    if [ -e "$SD/AppUpgrade.stock.bak" ] || [ -L "$SD/AppUpgrade.stock.bak" ]; then
        if sd_cleanup_stock_match "$SD/AppUpgrade.stock.bak"; then
            if [ ! -e "$SD/AppUpgrade" ] && [ ! -L "$SD/AppUpgrade" ]; then
                cleanup_restore_stock=1
            else
                case "$cleanup_plan" in *" AppUpgrade:"*) cleanup_restore_stock=1 ;; esac
            fi
        else
            log "stock AppUpgrade backup unverified; retained, not restored"
        fi
    fi
    if [ -z "$cleanup_plan" ] && [ "$cleanup_restore_stock" = 0 ]; then
        log "no verified SD patch files to quarantine"
        return 0
    fi
    cleanup_dir="$SD/.dh_gcs_uninstalled.$$"
    [ ! -e "$cleanup_dir" ] && [ ! -L "$cleanup_dir" ] || return 1
    cleanup_owned_ro=0
    if [ -z "$ROOT" ]; then
        cleanup_initial=$(sd_cleanup_mount_mode) || return 1
        if [ "$cleanup_initial" = ro ]; then
            cleanup_owned_ro=1
            sd_cleanup_remount rw || {
                sd_cleanup_restore_ro || log "SD read-only restoration failed"
                return 1
            }
        fi
    fi
    cleanup_ok=1
    cleanup_moved=
    if ! mkdir "$cleanup_dir"; then
        cleanup_ok=0
    else
        # Move patched AppUpgrade first when it is present, so a partial
        # interruption cannot leave the old update launcher active.
        cleanup_order=
        for cleanup_item in $cleanup_plan; do
            cleanup_name=$(printf '%s' "$cleanup_item" | cut -d: -f1)
            case "$cleanup_name" in AppUpgrade) cleanup_order="$cleanup_item $cleanup_order" ;; *) cleanup_order="$cleanup_order $cleanup_item" ;; esac
        done
        for cleanup_item in $cleanup_order; do
            cleanup_name=$(printf '%s' "$cleanup_item" | cut -d: -f1)
            cleanup_hash=$(printf '%s' "$cleanup_item" | cut -d: -f2)
            if sd_cleanup_move "$SD/$cleanup_name" "$cleanup_dir/$cleanup_name" "$cleanup_hash"; then
                cleanup_moved="$cleanup_item $cleanup_moved"
            else
                # A failed sync may have followed a successful rename.
                if [ ! -e "$SD/$cleanup_name" ] && [ ! -L "$SD/$cleanup_name" ] &&
                    sd_cleanup_match "$cleanup_dir/$cleanup_name" "$cleanup_hash"; then
                    cleanup_moved="$cleanup_item $cleanup_moved"
                fi
                cleanup_ok=0
                break
            fi
        done
        if [ "$cleanup_ok" = 1 ] && [ "$cleanup_restore_stock" = 1 ]; then
            # Restore only the known DH stock file and never overwrite an
            # existing active entry. Keep the original backup in place.
            cleanup_stock_temp="$cleanup_dir/AppUpgrade.stock.restore.tmp"
            if [ ! -e "$SD/AppUpgrade" ] && [ ! -L "$SD/AppUpgrade" ] &&
                [ ! -e "$cleanup_stock_temp" ] && [ ! -L "$cleanup_stock_temp" ] &&
                sd_cleanup_stock_match "$SD/AppUpgrade.stock.bak" &&
                cp -p "$SD/AppUpgrade.stock.bak" "$cleanup_stock_temp" && sync &&
                sd_cleanup_stock_match "$cleanup_stock_temp"; then
                cleanup_stock_md5=$(md5sum < "$cleanup_stock_temp" | awk '{print $1}')
                if sd_cleanup_move "$cleanup_stock_temp" "$SD/AppUpgrade" "$cleanup_stock_md5" &&
                    sd_cleanup_stock_match "$SD/AppUpgrade"; then
                    log "verified DH stock AppUpgrade restored; original backup retained"
                else
                    cleanup_ok=0
                fi
            else
                cleanup_ok=0
            fi
        elif [ "$cleanup_ok" = 1 ] && [ ! -e "$SD/AppUpgrade" ] && [ ! -L "$SD/AppUpgrade" ]; then
            log "no verified DH stock AppUpgrade backup available; cannot reconstruct original"
        fi
    fi
    if [ "$cleanup_ok" != 1 ]; then
        log "SD quarantine incomplete; attempting no-overwrite rollback; all data retained"
        for cleanup_item in $cleanup_moved; do
            cleanup_name=$(printf '%s' "$cleanup_item" | cut -d: -f1)
            cleanup_hash=$(printf '%s' "$cleanup_item" | cut -d: -f2)
            sd_cleanup_move "$cleanup_dir/$cleanup_name" "$SD/$cleanup_name" "$cleanup_hash" ||
                log "SD rollback incomplete: inspect $cleanup_dir/$cleanup_name"
        done
    fi
    sync || cleanup_ok=0
    sd_cleanup_restore_ro || { log "SD read-only restoration failed"; cleanup_ok=0; }
    if [ "$cleanup_ok" = 1 ]; then
        log "verified patch files preserved in $cleanup_dir"
        if sd_cleanup_stock_match "$SD/AppUpgrade"; then
            cleanup_entry_status="known DH stock AppUpgrade present"
        elif [ -e "$SD/AppUpgrade" ] || [ -L "$SD/AppUpgrade" ]; then
            cleanup_entry_status="existing unverified AppUpgrade preserved; not a full SD restore"
        else
            cleanup_entry_status="AppUpgrade absent; cannot reconstruct original without verified backup"
        fi
        log "$cleanup_entry_status"
        durable "$G/sd_cleanup_result" "verified patch quarantine: $cleanup_dir; $cleanup_entry_status" || log "SD cleanup receipt not persisted"
        return 0
    fi
    return 1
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
    cleanup_sd_artifacts || log "internal uninstall succeeded; SD cleanup incomplete, files retained"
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
if marker DISABLE_GCS_ONCE disable_gcs_once; then
    if retire_once; then
        log "one-shot stock boot (marker consumed)"
    else
        log "WARNING: one-shot marker could not be retired; staying on stock boot"
    fi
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
