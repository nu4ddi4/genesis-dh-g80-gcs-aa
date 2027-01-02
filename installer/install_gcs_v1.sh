#!/bin/sh
# Genesis DH -> G80 2018 GCS (DH18MY) Release v1.2.3 Reusable Persistent Installer
# - AppUpgrade retires canonical SD triggers only after confirmed stage success; KEEP_INSTALLER opts out.
# - Installs into isolated /usr_data/dh_gcs_v1 (does NOT touch sibling /usr_data/dh_proj_overlay!)
# - Unifies ALL boot/standby/camera logo PNGs + FreezeFB=0 xorg.conf overlay for G80 2018 GCS boot logo
# - Adds ONLY 1 reversible hook line to /etc/rc.d/rc.sysinit (backs up to .dh_orig first).
# - NEVER touches /boot, BIOS, MICOM, I-BOX, stock /app, /usr, /lib, or SD stock BIN/APPNAVI.

trap '' HUP TERM INT

PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin
export PATH

# Epoch marker for the completion line written to install_v1_report.txt.
START_TS=$(date +%s 2>/dev/null || echo 0)

# Build-specific MD5s (auto-updated by tools/build_sd_package.py for each PC build)
MD5_G80_OVERLAY_TAR="c79c71c410eb22e74cb41603116583f0"
MD5_G80_PATCH_V3_TAR="baa83f3df74adcf612cfe86bf2481e5a"
MD5_G80_MANUAL_TAR="f35ebfcf0c4de6a1627734961a5948a7"
MD5_AA_HUD_BRIDGE_SO="ecbf04ec95c837979660c92bbaf15e18"
MD5_NAVI_TBT_GUARD_SO="f615395a31650fa0a19efb5e92ea64a1"
MD5_BOOT_HOOK_SH="beffc1704e41bc9fb04a34c06dd7ebd5"
MD5_POST_BOOT_SH="0996019045d1b0fcf8bfea6fd052d2ee"
MD5_APPUPGRADE_SH="0bff7e60d6e38353badc8287e427749c"
MD5_RECOVERY_GUARD_SH="760e26c420809f44e43de2681824e946"

LOCK_DIR="/tmp/dh_gcs_v1_install.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "Another install_gcs_v1 instance is already running; no staging receipt."
    exit 2
fi
# Lock acquired: release it on EVERY exit path from here on (never touch a lock owned by another instance)
SD_RESTORE_RO=0
OUTBASE="$1"
[ -z "$OUTBASE" ] && OUTBASE="/navi"

# SD mount ownership: never remount an already-writable or unknown path.
# Match the exact mountpoint, not a similarly named device or parent FS.
sd_mount_mode() {
    SD_MOUNT_PATH="$OUTBASE" awk '
        {
            mp=$2
            gsub(/\\040/, " ", mp)
            if (mp != ENVIRON["SD_MOUNT_PATH"]) next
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

sd_remount() {
    ( mount -n -o "remount,$1" "$OUTBASE" 2>/dev/null ||
      mount -o "remount,$1" "$OUTBASE" 2>/dev/null ) &&
        [ "$(sd_mount_mode)" = "$1" ]
}

sd_restore_ro() {
    [ "$SD_RESTORE_RO" = 1 ] || return 0
    sd_sync_ok=0
    sync || sd_sync_ok=1
    sd_current_mode=$(sd_mount_mode) || {
        echo "WARNING: SD mountpoint no longer verified: $OUTBASE" >&2
        return 1
    }
    if [ "$sd_current_mode" = rw ]; then
        sd_remount ro || {
            echo "WARNING: SD read-only remount not verified: $OUTBASE" >&2
            return 1
        }
    fi
    [ "$sd_sync_ok" = 0 ] || return 1
    SD_RESTORE_RO=0
}

install_cleanup() {
    install_rc=$?
    sd_restore_ro || install_rc=1
    rmdir "$LOCK_DIR" 2>/dev/null || true
    trap - 0
    exit "$install_rc"
}
trap install_cleanup 0
# AppUpgrade already owns any SD remount. A direct bench/QEMU invocation
# may use a writable ordinary directory: do not remount an unknown parent.
SD_INITIAL_MODE=$(sd_mount_mode) || SD_INITIAL_MODE=unknown
if [ "$SD_INITIAL_MODE" = ro ]; then
    SD_RESTORE_RO=1
    sd_remount rw || { echo "FATAL: cannot make SD writable: $OUTBASE" >&2; exit 1; }
fi

LOGDIR="$OUTBASE/proj_logs"
mkdir -p "$LOGDIR" 2>/dev/null || true
REPORT="$LOGDIR/install_v1_report.txt"

log() {
    echo "$1"
    echo "$1" >> "$REPORT" 2>/dev/null || true
}

: > "$REPORT" 2>/dev/null || true
log "=========================================="
log "DH -> G80 2018 GCS Release v1.2.3 INSTALLER"
log "Time: $(date)"
log "PID: $$ OUTBASE: $OUTBASE"
log "=========================================="

# Step 0: Never reclaim the active generation to make room for a candidate.
OV="/usr_data/dh_gcs_v1"
REC="/usr_data/dh_gcs_recovery"
if grep -Eq '(/rw_data/(aahu|dhcp|imirror)/|>>> aahu|>>> dhcp)' /home/meego/myip.sh 2>/dev/null; then
    log "FATAL: another projection patch is installed; restore stock first"
    exit 1
fi
TARGET="${OV}_new"
if grep -q " /app " /proc/mounts 2>/dev/null; then
    log "FATAL: /app already mounted; boot stock with DISABLE_GCS before staging"
    exit 1
fi
[ ! -L "$OV" ] && [ ! -L "$REC" ] && [ ! -L "$TARGET" ] &&
    [ ! -L "${OV}_old" ] || { log "FATAL: unexpected symlink"; exit 1; }
[ ! -e "$REC/pending" ] && [ ! -e "$TARGET/.ready_v1" ] ||
    { log "FATAL: an update is pending; resolve it before installing"; exit 1; }
[ ! -e "${OV}_failed" ] && [ ! -e "${OV}_failed_stage" ] ||
    { log "FATAL: failed generation retained; review/clean it before another install"; exit 1; }
awk -v data="/usr_data" '$2 == data { found=1 } END { exit !found }' /proc/mounts ||
    { log "FATAL: /usr_data not mounted; refusing to stage on root"; exit 1; }
AVAIL_KB=$(df -k /usr_data 2>/dev/null | awk 'NR==2 {print $4}')
case "$AVAIL_KB" in ''|*[!0-9]*) log "FATAL: could not verify free space"; exit 1 ;; esac
RECLAIM_KB=0
# Explicit new installation may reclaim the *older* rollback generation only
# after the active generation was acknowledged and still matches its manifest.
if [ -d "${OV}_old" ]; then
    pin=$(awk 'NF==2 {print $2}' "$OV/.ready_v1" 2>/dev/null)
    if [ -n "$pin" ] && [ "$(md5sum "$OV/.recovery.md5" 2>/dev/null | awk '{print $1}')" = "$pin" ] &&
        [ "$(cat "$OV/.boot_fail_count" 2>/dev/null)" = 0 ] &&
        [ -s "$OV/.healthy_v1" ] && [ "$(cat "$OV/.healthy_v1")" = "$(cat "$OV/.ready_v1" 2>/dev/null)" ] &&
        (cd "$OV" && md5sum -c .recovery.md5 >/dev/null 2>&1); then
        RECLAIM_KB=$(du -sk "${OV}_old" 2>/dev/null | awk '{print $1}')
        case "$RECLAIM_KB" in ''|*[!0-9]*) exit 1 ;; esac
    else
        log "FATAL: cannot reclaim rollback generation before healthy confirmation"; exit 1
    fi
fi
EFF_AVAIL_KB=$((AVAIL_KB + RECLAIM_KB))
log "Step 0: free=$AVAIL_KB KB older-backup reclaimable=$RECLAIM_KB KB"
[ "$EFF_AVAIL_KB" -ge 1200000 ] ||
    { log "FATAL: insufficient free space for a staged update; active generation retained"; exit 1; }

# Progress is best-effort, scoped to this entry's existing lock. Write to
# a private temporary file and publish by rename (no partial reads).
progress_write() {
    [ "$DH_GCS_PROGRESS_DIR" = /tmp/dh_proj_entry.lock ] || return 0
    ( umask 077; printf '%s\n' "$1" > "$DH_GCS_PROGRESS_DIR/progress.$$" &&
      [ ! -d /tmp/dh_gcs_progress ] &&
      mv -f "$DH_GCS_PROGRESS_DIR/progress.$$" /tmp/dh_gcs_progress ) 2>/dev/null ||
        rm -f "$DH_GCS_PROGRESS_DIR/progress.$$" 2>/dev/null || true
}

# Step 1: Strict MD5 Integrity Check of ALL 23 payload files BEFORE modifying anything
progress_write '10|1/4 File check|Verifying 23 payload files...|run' || true
log "Step 1: Verifying MD5 integrity of all 23 v1.1 payload files on $OUTBASE..."
verify_md5() {
    f="$1"
    want="$2"
    if [ ! -f "$f" ]; then
        log "  FAIL MISSING: $f"
        return 1
    fi
    got=$(md5sum "$f" 2>/dev/null | awk '{print $1}')
    if [ "$got" != "$want" ]; then
        log "  FAIL MD5 MISMATCH: $f (got=$got want=$want)"
        return 1
    fi
    return 0
}

FAIL=0
verify_md5 "$OUTBASE/g80_overlay.tar" "$MD5_G80_OVERLAY_TAR" || FAIL=1
verify_md5 "$OUTBASE/g80_patch_v3.tar" "$MD5_G80_PATCH_V3_TAR" || FAIL=1
verify_md5 "$OUTBASE/g80_manual_v16.tar" "$MD5_G80_MANUAL_TAR" || FAIL=1
verify_md5 "$OUTBASE/g80_18_upgrade.xml" "a2d1f949c34a4f6dda7fd38ad277fcc5" || FAIL=1
verify_md5 "$OUTBASE/UIStateManagerDaemon_v30" "6c49c3291ef54c2b90faf5bda43fee4c" || FAIL=1
verify_md5 "$OUTBASE/AppProjection_v28" "2a61bce14aac410c39f15613db618553" || FAIL=1
verify_md5 "$OUTBASE/APPNAVI_v25" "8ba762748e8555956bbe26e59bf5f062" || FAIL=1
verify_md5 "$OUTBASE/dhavn_wm_v18" "7d93af85176189736851bfcac8a7af7a" || FAIL=1
verify_md5 "$OUTBASE/AppSettings_v11" "78dd89d65b1bd67bc5bb28b70ecb48d3" || FAIL=1
verify_md5 "$OUTBASE/AppHomeMenu_v11" "7c0777dfa50725bdf30846574918b866" || FAIL=1
verify_md5 "$OUTBASE/AppBtPhone_v11" "76030e02be83b9a3dbc32c0fac62c6b2" || FAIL=1
verify_md5 "$OUTBASE/AppStandBy_v11" "843e3562b38ef187c4120ef57c6401c9" || FAIL=1
verify_md5 "$OUTBASE/libqmlstatusbarplugin_v13.so" "9b985995dc368083332c05eae58efde0" || FAIL=1
verify_md5 "$OUTBASE/liblinux-head-unit_v21.so" "472f05d099cbf61c70d4513d596cbf49" || FAIL=1
verify_md5 "$OUTBASE/libAAPMediaFramework_v21.so" "39557e489e5bffa344d69e2378910364" || FAIL=1
verify_md5 "$OUTBASE/libiPodController_v6.so" "c0e1a1d757be549b776a83a2f260971b" || FAIL=1
verify_md5 "$OUTBASE/librpmclient_v18.so" "dcfb9eff6aebd645076c22f3f6664609" || FAIL=1
verify_md5 "$OUTBASE/asound_v27.conf" "ce18a5e061447588917aeaf47051ee42" || FAIL=1
verify_md5 "$OUTBASE/libaa_hud_bridge.so" "$MD5_AA_HUD_BRIDGE_SO" || FAIL=1
verify_md5 "$OUTBASE/libnavi_tbt_guard.so" "$MD5_NAVI_TBT_GUARD_SO" || FAIL=1
verify_md5 "$OUTBASE/boot_hook_v1.sh" "$MD5_BOOT_HOOK_SH" || FAIL=1
verify_md5 "$OUTBASE/post_boot_v1.sh" "$MD5_POST_BOOT_SH" || FAIL=1
verify_md5 "$OUTBASE/recovery_guard_v1.sh" "$MD5_RECOVERY_GUARD_SH" || FAIL=1

if [ "$FAIL" -ne 0 ]; then
    log "FATAL: Payload verification FAILED! Aborting with ZERO system changes."
    sync
    exit 1
fi
log "Step 1: ALL 23 payload files passed MD5 verification!"

progress_write '35|2/4 Copying|Installing G80 overlay & libs...|run' || true
# Step 2: The current generation is never deleted or modified here.
retire_old() {
    rm -rf "${OV}_old" && sync || { log "FATAL: old backup cleanup failed"; exit 1; }
}
# Keep the rollback copy through staging whenever it fits alongside the candidate.
if [ "$AVAIL_KB" -lt 1200000 ] && [ -d "${OV}_old" ]; then retire_old; fi
rm -rf "$TARGET" && mkdir -p "$TARGET/app" "$TARGET/g80_src" "$TARGET/qt4_imports" "$TARGET/extra_libs" "$TARGET/usr_sbin" ||
    { log "FATAL: cannot create staging directory"; exit 1; }
stage_or_fail() { "$@" || { log "FATAL: staging command failed: $1"; exit 1; }; }
stage_or_fail cp -a /app/. "$TARGET/app/"
stage_or_fail tar -xmf "$OUTBASE/g80_overlay.tar" -C "$TARGET/g80_src"
stage_or_fail cp -af "$TARGET/g80_src/app/." "$TARGET/app/"
stage_or_fail cp -af "$TARGET/g80_src/extra_libs/." "$TARGET/extra_libs/"
stage_or_fail cp -af "$TARGET/g80_src/extra_libs/." "$TARGET/app/lib/"
if [ -d /usr/lib/qt4/imports ]; then stage_or_fail cp -a /usr/lib/qt4/imports/. "$TARGET/qt4_imports/"; fi
stage_or_fail cp -af "$TARGET/g80_src/qml_imports/." "$TARGET/qt4_imports/"
stage_or_fail mkdir -p "$TARGET/g80_v3"
stage_or_fail tar -xmf "$OUTBASE/g80_patch_v3.tar" -C "$TARGET/g80_v3"
stage_or_fail cp -af "$TARGET/g80_v3/app/." "$TARGET/app/"
rm -rf "$TARGET/g80_v3"
for cfg in aa_vol.conf aa_dpi.conf; do
    if [ -f "$OV/$cfg" ]; then stage_or_fail cp -pf "$OV/$cfg" "$TARGET/$cfg"; fi
done

# Step 2e: Install G80 2018 E-Manual
log "  2e: Installing G80 2018 E-Manual..."
mkdir -p "$TARGET/g80_manual"
stage_or_fail tar -xmf "$OUTBASE/g80_manual_v16.tar" -C "$TARGET/g80_manual"
stage_or_fail cp -af "$TARGET/g80_manual/app/." "$TARGET/app/"
ln -sf E_Manual_KR_KO_DH18MY.pdf "$TARGET/app/share/AppUserManual/E_Manual_KR_KO.pdf"
chmod 755 "$TARGET/app/bin/AppUserManual" 2>/dev/null || true
chmod -R a+rX "$TARGET/app/share/AppUserManual" 2>/dev/null || true
rm -rf "$TARGET/g80_manual"

# Step 2f: Install ALL verified v30 + v50 patched binaries, wrappers, libraries & configs
log "  2f: Installing verified v30 + v50 binaries, wrappers, libraries & configs..."
mkdir -p "$TARGET/app/bin/.real" "$TARGET/navi_real"
cp -f "$OUTBASE/UIStateManagerDaemon_v30"     "$TARGET/app/bin/UIStateManagerDaemon"
cp -f "$OUTBASE/AppProjection_v28"            "$TARGET/app/bin/.real/AppProjection"
rm -f "$TARGET/app/bin/AppProjection"
cat > "$TARGET/app/bin/AppProjection" << 'EOF_APW'
#!/bin/sh
export LD_PRELOAD=/app/lib/libaa_hud_bridge.so
exec /app/bin/.real/AppProjection "$@"
EOF_APW
cp -f "$OUTBASE/AppSettings_v11"              "$TARGET/app/bin/AppSettings"
cp -f "$OUTBASE/AppHomeMenu_v11"              "$TARGET/app/bin/AppHomeMenu"
cp -f "$OUTBASE/AppBtPhone_v11"               "$TARGET/app/bin/AppBtPhone"
cp -f "$OUTBASE/AppStandBy_v11"               "$TARGET/app/bin/AppStandBy"
cp -f "$OUTBASE/dhavn_wm_v18"                 "$TARGET/usr_sbin/dhavn_wm"
cp -f "$OUTBASE/APPNAVI_v25"                  "$TARGET/navi_real/AppNavi"
cp -f "$OUTBASE/APPNAVI_v25"                  "$TARGET/APPNAVI"
rm -f "$TARGET/app/bin/AppNavi"
cat > "$TARGET/app/bin/AppNavi" << 'EOF_NAVW'
#!/bin/sh
export LD_PRELOAD=/app/lib/libnavi_tbt_guard.so
exec /usr_data/dh_gcs_v1/navi_real/AppNavi "$@"
EOF_NAVW
rm -f "$TARGET/AppNavi.wrap"
# Remove any stale /app/bin/mdnsd (post_boot.sh launches mdnsd once; /app/bin/mdnsd triggers UISH 30ms respawn loop)
rm -f "$TARGET/app/bin/mdnsd"
cp -f "$OUTBASE/libaa_hud_bridge.so"          "$TARGET/app/lib/libaa_hud_bridge.so"
cp -f "$OUTBASE/libnavi_tbt_guard.so"         "$TARGET/app/lib/libnavi_tbt_guard.so"
cp -f "$OUTBASE/liblinux-head-unit_v21.so"    "$TARGET/app/lib/liblinux-head-unit.so"
cp -f "$OUTBASE/libAAPMediaFramework_v21.so"  "$TARGET/app/lib/libAAPMediaFramework.so"
HW_VER=$(dmesg 2>/dev/null | sed -n 's/.*DH-AVN HW version : 0x\([0-9a-fA-F]*\).*/\1/p' | tail -n 1)
USE_STOCK_IPOD=0
case "$HW_VER" in
    0b|0B|0c|0C|0d|0D|0e|0E|0f|0F|[1-9a-fA-F][0-9a-fA-F]) USE_STOCK_IPOD=1 ;;
esac
WANT_IPOD_MD5="c0e1a1d757be549b776a83a2f260971b"
if [ "$USE_STOCK_IPOD" -eq 1 ]; then
    rm -rf "$TARGET/.ipod_tmp"
    mkdir -p "$TARGET/.ipod_tmp"
    tar -xmf "$OUTBASE/g80_overlay.tar" -C "$TARGET/.ipod_tmp" app/lib/libiPodController.so.1.0.0 2>/dev/null || true
    if [ -f "$TARGET/.ipod_tmp/app/lib/libiPodController.so.1.0.0" ]; then
        cp -f "$TARGET/.ipod_tmp/app/lib/libiPodController.so.1.0.0" "$TARGET/app/lib/libiPodController.so.1.0.0"
        WANT_IPOD_MD5="91eef39b38e0b51b8431aaf6f93c1ebb"
        log "  2015+ DH (HW 0x$HW_VER): using stock G80 libiPodController.so.1.0.0 for native CarPlay/iPod"
    else
        cp -f "$OUTBASE/libiPodController_v6.so" "$TARGET/app/lib/libiPodController.so.1.0.0"
        log "  WARNING: failed to extract stock libiPodController.so.1.0.0; falling back to v6"
    fi
    rm -rf "$TARGET/.ipod_tmp"
else
    cp -f "$OUTBASE/libiPodController_v6.so" "$TARGET/app/lib/libiPodController.so.1.0.0"
    log "  2014 DH (HW 0x${HW_VER:-unknown}): using libiPodController_v6.so"
fi
cp -f "$OUTBASE/librpmclient_v18.so"          "$TARGET/app/lib/librpmclient.so.1.0.0"
ln -sf librpmclient.so.1.0.0                  "$TARGET/app/lib/librpmclient.so.1.0"
ln -sf librpmclient.so.1.0.0                  "$TARGET/app/lib/librpmclient.so.1"

if [ -f "$TARGET/g80_src/app/lib/libLogAssistance.so" ]; then
    cp -f "$TARGET/g80_src/app/lib/libLogAssistance.so" "$TARGET/app/lib/libLogAssistance.so"
fi

mkdir -p "$TARGET/extra_libs" "$TARGET/app/lib" "$TARGET/qt4_imports/QmlStatusBar"
cp -f "$OUTBASE/libqmlstatusbarplugin_v13.so" "$TARGET/extra_libs/libqmlstatusbarplugin.so"
cp -f "$OUTBASE/libqmlstatusbarplugin_v13.so" "$TARGET/app/lib/libqmlstatusbarplugin.so"
cp -f "$OUTBASE/libqmlstatusbarplugin_v13.so" "$TARGET/qt4_imports/QmlStatusBar/libqmlstatusbarplugin.so"

mkdir -p "$TARGET/g80_src/etc"
cp -f "$OUTBASE/asound_v27.conf"              "$TARGET/g80_src/etc/asound.conf"
cp -f "$OUTBASE/g80_18_upgrade.xml"           "$TARGET/g80_src/etc/.lge.upgrade.xml"

# Optional persisted Android Auto DPI config (overridden dynamically by /navi/AA_DPI.txt if present)
for dpif in "$OUTBASE/AA_DPI.txt" "$OUTBASE/aa_dpi.txt" "$OUTBASE/AA_DPI.TXT" "$OUTBASE/AA_DPI"; do
    if [ -f "$dpif" ]; then
        stage_or_fail cp -f "$dpif" "$TARGET/aa_dpi.conf"
        stage_or_fail cmp -s "$dpif" "$TARGET/aa_dpi.conf"
        chmod 644 "$TARGET/aa_dpi.conf" 2>/dev/null || true
        log "  Copied optional AA DPI config from $dpif -> $TARGET/aa_dpi.conf ($(cat "$dpif" 2>/dev/null))"
        break
    fi
done

# Step 2g: Unify ALL boot/standby/camera/general BlueLink logo PNGs inside overlay to G80 2018 GCS logo
GCS_LOGO="$TARGET/app/share/images/AppStandBy/dh18my_logo_connected.png"
if [ -f "$GCS_LOGO" ]; then
    log "  2g: Unifying ALL AppStandBy, AppCamera, general & AppSettings boot logos to G80 2018 GCS..."
    for dst in         "$TARGET/app/share/images/AppStandBy/Logo_bluelink_On.png"         "$TARGET/app/share/images/AppStandBy/Logo_bluelink_On1.png"         "$TARGET/app/share/images/AppStandBy/Logo_bluelink_Off.png"         "$TARGET/app/share/images/AppStandBy/Logo_bluelink_Off1.png"         "$TARGET/app/share/images/AppStandBy/DH_PE_GENESIS_1280x720_bluelink.png"         "$TARGET/app/share/images/AppStandBy/DH_PE_GENESIS_1280x720.png"         "$TARGET/app/share/images/AppStandBy/dh18my_logo.png"         "$TARGET/app/share/images/AppCamera/logo/DH_PE_GENESIS_1280x720_bluelink.png"         "$TARGET/app/share/images/AppCamera/logo/DH_PE_GENESIS_1280x720.png"         "$TARGET/app/share/images/AppCamera/logo/dh18my_logo.png"         "$TARGET/app/share/images/AppCamera/logo/dh18my_logo_connected.png"         "$TARGET/app/share/images/general/booting.png"         "$TARGET/app/share/images/AppSettings/settings/Logo_bluelink_On.png"         "$TARGET/app/share/images/AppSettings/settings/Logo_bluelink_On1.png"         "$TARGET/app/share/images/AppSettings/settings/Logo_bluelink_Off.png"         "$TARGET/app/share/images/AppSettings/settings/Logo_bluelink_Off1.png"; do
        dstdir=$(dirname "$dst")
        [ -d "$dstdir" ] && cp -f "$GCS_LOGO" "$dst"
    done
else
    log "  WARNING: $GCS_LOGO not found!"
fi

# Step 2h: Prepare FreezeFB=0 xorg.conf overlay (unfreezes 2014 BIOS logo immediately when Xorg starts at ~2.4s)
XORG_SRC=""
for xc in /etc/X11/xorg.conf.d/xorg.conf /etc/X11/xorg.conf; do
    if [ -f "$xc" ]; then
        XORG_SRC="$xc"
        break
    fi
done
if [ -n "$XORG_SRC" ]; then
    sed 's/\("All\/1\/General\/FreezeFB"[[:space:]]*\)"1"/\1"0"/g; s/\("ALL\/1\/General\/FreezeFB"[[:space:]]*\)"1"/\1"0"/g' "$XORG_SRC" > "$TARGET/g80_src/etc/xorg.conf.gcs"
    echo "$XORG_SRC" > "$TARGET/g80_src/etc/xorg.conf.path"
    chmod 644 "$TARGET/g80_src/etc/xorg.conf.gcs" "$TARGET/g80_src/etc/xorg.conf.path"
    log "  2h: Prepared FreezeFB=0 overlay for $XORG_SRC:"
    grep -i "FreezeFB" "$TARGET/g80_src/etc/xorg.conf.gcs" >> "$REPORT" 2>&1 || true
else
    log "  2h: Notice: xorg.conf not found in standard paths (skipping FreezeFB overlay)."
fi

# Permissions
chmod 755 "$TARGET" "$TARGET/app/bin/.real" "$TARGET/navi_real" "$TARGET/app/bin/"* "$TARGET/app/bin/.real/AppProjection" "$TARGET/navi_real/AppNavi" "$TARGET/usr_sbin/"* "$TARGET/g80_src/usr_sbin/"* "$TARGET/APPNAVI" 2>/dev/null || true
chmod 755 "$TARGET/app/lib/"*.so* "$TARGET/extra_libs/"*.so* "$TARGET/qt4_imports/QmlStatusBar/"*.so* 2>/dev/null || true
chmod 755 "$TARGET/app/lib/libaa_hud_bridge.so" "$TARGET/app/lib/libnavi_tbt_guard.so" 2>/dev/null || true
chmod 644 "$TARGET/g80_src/etc/"* 2>/dev/null || true
chmod -R a+rX "$TARGET/app/bin" "$TARGET/app/lib" "$TARGET/app/share" "$TARGET/extra_libs" "$TARGET/qt4_imports" "$TARGET/g80_src/alsa_lib" "$TARGET/g80_src/etc" 2>/dev/null || true

cat > "$TARGET/ld.so.conf.ov" << 'EOF_LD'
/app/lib
/usr_data/dh_gcs_v1/extra_libs
/usr/lib
/lib
EOF_LD
rm -f "$TARGET/.ldcache_v1_ok" "$TARGET/ld.so.cache"

rm -rf "$TARGET/g80_src/app/share" "$TARGET/g80_src/app/bin" "$TARGET/g80_src/qml_imports" "$TARGET/g80_src/extra_libs" 2>/dev/null || true

# Step 3: Post-stage MD5 verification inside $TARGET
progress_write '70|3/4 Verifying|Checking staged binaries...|run' || true
log "Step 3: Verifying staged files inside $TARGET..."
PFAIL=0
verify_md5 "$TARGET/app/bin/UIStateManagerDaemon"      "6c49c3291ef54c2b90faf5bda43fee4c" || PFAIL=1
verify_md5 "$TARGET/app/bin/.real/AppProjection"       "2a61bce14aac410c39f15613db618553" || PFAIL=1
verify_md5 "$TARGET/navi_real/AppNavi"                 "8ba762748e8555956bbe26e59bf5f062" || PFAIL=1
verify_md5 "$TARGET/APPNAVI"                           "8ba762748e8555956bbe26e59bf5f062" || PFAIL=1
verify_md5 "$TARGET/app/lib/libaa_hud_bridge.so"       "$MD5_AA_HUD_BRIDGE_SO" || PFAIL=1
verify_md5 "$TARGET/app/lib/libnavi_tbt_guard.so"      "$MD5_NAVI_TBT_GUARD_SO" || PFAIL=1
verify_md5 "$TARGET/usr_sbin/dhavn_wm"                 "7d93af85176189736851bfcac8a7af7a" || PFAIL=1
verify_md5 "$TARGET/app/bin/AppSettings"               "78dd89d65b1bd67bc5bb28b70ecb48d3" || PFAIL=1
verify_md5 "$TARGET/app/bin/AppHomeMenu"               "7c0777dfa50725bdf30846574918b866" || PFAIL=1
verify_md5 "$TARGET/app/bin/AppBtPhone"                "76030e02be83b9a3dbc32c0fac62c6b2" || PFAIL=1
verify_md5 "$TARGET/app/bin/AppStandBy"                "843e3562b38ef187c4120ef57c6401c9" || PFAIL=1
verify_md5 "$TARGET/extra_libs/libqmlstatusbarplugin.so" "9b985995dc368083332c05eae58efde0" || PFAIL=1
verify_md5 "$TARGET/app/lib/liblinux-head-unit.so"     "472f05d099cbf61c70d4513d596cbf49" || PFAIL=1
verify_md5 "$TARGET/app/lib/libAAPMediaFramework.so"   "39557e489e5bffa344d69e2378910364" || PFAIL=1
verify_md5 "$TARGET/app/lib/libiPodController.so.1.0.0" "$WANT_IPOD_MD5" || PFAIL=1
verify_md5 "$TARGET/app/lib/librpmclient.so.1.0.0"     "dcfb9eff6aebd645076c22f3f6664609" || PFAIL=1
verify_md5 "$TARGET/g80_src/etc/asound.conf"           "ce18a5e061447588917aeaf47051ee42" || PFAIL=1

if [ "$PFAIL" -ne 0 ]; then
    log "FATAL: Post-stage verification FAILED! Cleaning up $TARGET and aborting BEFORE touching rc.sysinit."
    rm -rf "$TARGET"
    sync
    exit 1
fi
log "Step 3: All staged binaries & configs verified!"

# Step 4: Install boot_hook.sh & post_boot.sh and syntax-check with /bin/dash -n
progress_write '90|4/4 Finishing|Updating startup guard & sync...|run' || true
log "Step 4: Installing boot_hook.sh & post_boot.sh..."
if [ ! -f "$OUTBASE/boot_hook_v1.sh" ] || [ ! -f "$OUTBASE/post_boot_v1.sh" ]; then
    log "FATAL: Missing boot_hook_v1.sh or post_boot_v1.sh on $OUTBASE! Aborting."
    rm -rf "$TARGET"
    sync
    exit 1
fi
cp -f "$OUTBASE/boot_hook_v1.sh" "$TARGET/boot_hook.sh"
cp -f "$OUTBASE/post_boot_v1.sh" "$TARGET/post_boot.sh"
chmod 755 "$TARGET/boot_hook.sh" "$TARGET/post_boot.sh"

if ! verify_md5 "$TARGET/boot_hook.sh" "$MD5_BOOT_HOOK_SH" || \
   ! verify_md5 "$TARGET/post_boot.sh" "$MD5_POST_BOOT_SH"; then
    log "FATAL: Staged boot_hook.sh / post_boot.sh MD5 mismatch! Aborting."
    rm -rf "$TARGET"
    sync
    exit 1
fi

if ! /bin/dash -n "$TARGET/boot_hook.sh" 2>&1 || \
   ! /bin/dash -n "$TARGET/post_boot.sh" 2>&1 || \
   ! /bin/dash -n "$TARGET/app/bin/AppProjection" 2>&1 || \
   ! /bin/dash -n "$TARGET/app/bin/AppNavi" 2>&1; then
    log "FATAL: /bin/dash -n syntax check FAILED on boot/wrapper scripts! Aborting."
    rm -rf "$TARGET"
    sync
    exit 1
fi

# Build manifest over the staged immutable critical binaries and scripts.
# Do not trust a prior generation's manifest or mutable app settings.
stage_or_fail sh -c 'cd "$1" && md5sum boot_hook.sh post_boot.sh app/bin/UIStateManagerDaemon app/bin/.real/AppProjection app/bin/AppProjection app/bin/AppNavi navi_real/AppNavi app/lib/libaa_hud_bridge.so app/lib/libnavi_tbt_guard.so usr_sbin/dhavn_wm app/bin/AppSettings app/bin/AppHomeMenu app/bin/AppBtPhone app/bin/AppStandBy extra_libs/libqmlstatusbarplugin.so app/lib/liblinux-head-unit.so app/lib/libAAPMediaFramework.so app/lib/libiPodController.so.1.0.0 app/lib/librpmclient.so.1.0.0 g80_src/etc/asound.conf ld.so.conf.ov > .recovery.md5 && md5sum -c .recovery.md5 >/dev/null' sh "$TARGET"
printf '%s\n' 0 > "$TARGET/.boot_fail_count" && sync || exit 1

# Step 5: Provision a stable independent recovery script before changing RC.
# Ordinary updates are not allowed to replace it. A new guard needs its
# own explicitly reviewed migration, never an in-place silent overwrite.
RC="/etc/rc.d/rc.sysinit"
RC_ORIG="$RC.dh_orig"
OLD_LINE='[ -x /usr_data/dh_gcs_v1/boot_hook.sh ] && /usr_data/dh_gcs_v1/boot_hook.sh'
HOOK_LINE='[ ! -x /usr_data/dh_gcs_recovery/boot_recovery.sh ] || /usr_data/dh_gcs_recovery/boot_recovery.sh || true'
GUARD="$REC/boot_recovery.sh"
VERIFIED_EXISTING_GUARD=0
REINSTALL_AFTER_RESTORE=0
PREVIOUS_STARTUP="$RC.dh_pre_uninstall"
[ -f "$RC" ] && [ ! -L "$RC" ] && [ -s "$RC" ] && /bin/dash -n "$RC" || { log "FATAL: invalid factory startup file"; exit 1; }
mkdir -p "$REC" && chmod 700 "$REC" || exit 1
if [ -e "$GUARD" ]; then
    [ -x "$GUARD" ] && [ ! -L "$GUARD" ] && verify_md5 "$GUARD" "$MD5_RECOVERY_GUARD_SH" ||
        { log "FATAL: recovery guard differs; dedicated migration required"; exit 1; }
    VERIFIED_EXISTING_GUARD=1
else
    stage_or_fail cp -f "$OUTBASE/recovery_guard_v1.sh" "$GUARD.tmp"
    stage_or_fail chmod 755 "$GUARD.tmp"
    verify_md5 "$GUARD.tmp" "$MD5_RECOVERY_GUARD_SH" && /bin/dash -n "$GUARD.tmp" &&
        sync && mv -f "$GUARD.tmp" "$GUARD" && sync || exit 1
fi
# A foreign patch in rc.sysinit must be removed first; only exact known
# legacy line can be replaced. Never append a second competing hook.
awk -v old="$OLD_LINE" -v new="$HOOK_LINE" '
    $0 == old || $0 == new { known++; next }
    /dh_gcs_v1|dh_gcs_recovery|dh_proj_overlay|\/rw_data\/(aahu|dhcp|imirror)/ { foreign=1 }
    END { if (foreign || known > 1) exit 1 }
' "$RC" || { log "FATAL: competing or duplicate startup hook"; exit 1; }
if grep -Fqx "$HOOK_LINE" "$RC"; then
    [ -s "$RC_ORIG" ] && [ -s "$REC/rc.sysinit.orig.md5" ] &&
        verify_md5 "$RC_ORIG" "$(cat "$REC/rc.sysinit.orig.md5")" ||
        { log "FATAL: missing/invalid factory backup"; exit 1; }
else
    if grep -Fqx "$OLD_LINE" "$RC"; then
        [ -s "$RC_ORIG" ] && /bin/dash -n "$RC_ORIG" &&
            ! grep -Eq 'dh_gcs_v1|dh_gcs_recovery|dh_proj_overlay' "$RC_ORIG" ||
            { log "FATAL: unverified legacy factory backup"; exit 1; }
        awk -v old="$OLD_LINE" -v new="$HOOK_LINE" '
          $0 == old { print new; n++; next } { print }
          END { if (n != 1) exit 1 }
        ' "$RC" > /tmp/rc.sysinit.recovery || exit 1
    else
        if [ -e "$RC_ORIG" ] || [ -L "$RC_ORIG" ]; then
            # UNINSTALL retains the exact factory backup and independent guard.
            # Do not adopt an unrelated backup or refresh its recorded digest.
            [ "$VERIFIED_EXISTING_GUARD" = 1 ] &&
                [ -f "$RC_ORIG" ] && [ ! -L "$RC_ORIG" ] &&
                [ -f "$REC/rc.sysinit.orig.md5" ] && [ ! -L "$REC/rc.sysinit.orig.md5" ] &&
                [ -f "$REC/last_result" ] && [ ! -L "$REC/last_result" ] &&
                grep -Fxq "factory rc.sysinit restored and verified; recovery files retained" "$REC/last_result" &&
                verify_md5 "$RC_ORIG" "$(cat "$REC/rc.sysinit.orig.md5")" &&
                /bin/dash -n "$RC_ORIG" && cmp -s "$RC" "$RC_ORIG" ||
                { log "FATAL: unexpected old backup; preserve it for review"; exit 1; }
            REINSTALL_AFTER_RESTORE=1
        fi
        cp -f "$RC" /tmp/rc.sysinit.recovery &&
            printf '\n# DH GCS recovery dispatcher\n%s\n' "$HOOK_LINE" >> /tmp/rc.sysinit.recovery || exit 1
    fi
    /bin/dash -n /tmp/rc.sysinit.recovery || exit 1
    # The guard needs a fresh hardlink to the current startup inode on the
    # next uninstall. Archive, never overwrite, the previous known link.
    # An unfamiliar file, directory or symlink is preserved and blocks re-arm.
    if [ "$REINSTALL_AFTER_RESTORE" = 1 ] &&
        { [ -e "$PREVIOUS_STARTUP" ] || [ -L "$PREVIOUS_STARTUP" ]; }; then
        [ -f "$PREVIOUS_STARTUP" ] && [ ! -L "$PREVIOUS_STARTUP" ] &&
            cmp -s "$PREVIOUS_STARTUP" /tmp/rc.sysinit.recovery ||
            { log "FATAL: unverified pre-uninstall startup; evidence preserved"; exit 1; }
    fi
    mount -n -o remount,rw / 2>/dev/null || mount -o remount,rw / 2>/dev/null || exit 1
    rc_ok=0
    if [ "$REINSTALL_AFTER_RESTORE" = 1 ] &&
        { [ -e "$PREVIOUS_STARTUP" ] || [ -L "$PREVIOUS_STARTUP" ]; }; then
        archive_dir="$RC.dh_pre_uninstall.archive.$(date +%s).$$"
        # mkdir is exclusive; never overwrite an older archive. A cut after
        # the rename still leaves stock and the old verified evidence intact.
        if ! { [ -f "$PREVIOUS_STARTUP" ] && [ ! -L "$PREVIOUS_STARTUP" ] &&
            cmp -s "$PREVIOUS_STARTUP" /tmp/rc.sysinit.recovery &&
            mkdir "$archive_dir" && mv -i "$PREVIOUS_STARTUP" "$archive_dir/rc.sysinit" </dev/null &&
            [ ! -e "$PREVIOUS_STARTUP" ] && [ ! -L "$PREVIOUS_STARTUP" ] &&
            cmp -s "$archive_dir/rc.sysinit" /tmp/rc.sysinit.recovery && sync; }; then
            mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null || true
            log "FATAL: previous startup archive not verified; no hook installed"
            exit 1
        fi
        log "Previous verified startup retained in $archive_dir"
    fi
    if [ "$REINSTALL_AFTER_RESTORE" = 0 ] && [ ! -e "$RC_ORIG" ] && [ ! -L "$RC_ORIG" ]; then
        cp -pf "$RC" "$RC_ORIG.tmp" && cmp -s "$RC" "$RC_ORIG.tmp" &&
            sync && mv -f "$RC_ORIG.tmp" "$RC_ORIG" && sync || {
            mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null || true
            exit 1
        }
    fi
    orig_md5=$(md5sum "$RC_ORIG" | awk '{print $1}')
    if [ -n "$orig_md5" ] && [ -f "$RC_ORIG" ] && [ ! -L "$RC_ORIG" ] &&
        /bin/dash -n "$RC_ORIG" &&
        { if [ "$REINSTALL_AFTER_RESTORE" = 1 ]; then
              # Recheck original pin and stock bytes; never replace the pin.
              [ -f "$REC/rc.sysinit.orig.md5" ] && [ ! -L "$REC/rc.sysinit.orig.md5" ] &&
                  [ "$orig_md5" = "$(cat "$REC/rc.sysinit.orig.md5")" ] &&
                  cmp -s "$RC" "$RC_ORIG"
          else
              printf '%s\n' "$orig_md5" > "$REC/rc.sysinit.orig.md5.tmp" && sync &&
                  mv -f "$REC/rc.sysinit.orig.md5.tmp" "$REC/rc.sysinit.orig.md5" && sync
          fi; } &&
        [ ! -L "$RC.tmp" ] && [ ! -d "$RC.tmp" ] &&
        cp -pf /tmp/rc.sysinit.recovery "$RC.tmp" && chmod 755 "$RC.tmp" &&
        cmp -s /tmp/rc.sysinit.recovery "$RC.tmp" && /bin/dash -n "$RC.tmp" && sync &&
        mv -f "$RC.tmp" "$RC" && sync && cmp -s /tmp/rc.sysinit.recovery "$RC"; then
        rc_ok=1
    fi
    mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null || rc_ok=0
    rm -f /tmp/rc.sysinit.recovery
    [ "$rc_ok" = 1 ] || { log "FATAL: startup guard installation not verified; candidate not armed"; exit 1; }
fi

# Arm candidate only after backup, guard and root hook are verified.
if [ "$RECLAIM_KB" -gt 0 ] && [ -d "${OV}_old" ]; then retire_old; fi
manifest_md5=$(md5sum "$TARGET/.recovery.md5" | awk '{print $1}')
[ -n "$manifest_md5" ] && printf '%s %s\n' "v1.2.3_recovery_$(date +%Y%m%d_%H%M%S)_$$" "$manifest_md5" > "$TARGET/.ready_v1.tmp" &&
    sync && mv -f "$TARGET/.ready_v1.tmp" "$TARGET/.ready_v1" && sync ||
    { log "FATAL: could not arm candidate"; exit 1; }

# Capture the exact package's allowlisted artifacts after successful staging.
# The expected hashes below are the same 23 checks already verified at Step 1.
# Optional triggers are recorded only when their exact packaged bytes match.
# The independent guard uses this internal (not SD-supplied) record on uninstall.
capture_sd_artifacts() {
    SD_APPUPGRADE_MD5=
    [ -f "$OUTBASE/AppUpgrade" ] && [ ! -L "$OUTBASE/AppUpgrade" ] &&
        [ "$(md5sum < "$OUTBASE/AppUpgrade" | awk '{print $1}')" = "$MD5_APPUPGRADE_SH" ] &&
        SD_APPUPGRADE_MD5=$MD5_APPUPGRADE_SH
    # A dedicated update card cannot replace the last verified map-card
    # manifest. KEEP_INSTALLER also preserves the prior cleanup record.
    if [ -e "$OUTBASE/KEEP_INSTALLER" ] || [ -L "$OUTBASE/KEEP_INSTALLER" ]; then
        return 0
    fi
    if ! { [ -d "$OUTBASE/MAP" ] && [ ! -L "$OUTBASE/MAP" ]; } &&
       ! { [ -d "$OUTBASE/DATA" ] && [ ! -L "$OUTBASE/DATA" ]; }; then
        return 0
    fi
    sd_manifest="$REC/sd_artifacts.v1"
    [ ! -L "$sd_manifest" ] && [ ! -d "$sd_manifest" ] &&
        [ ! -e "$sd_manifest.tmp" ] && [ ! -L "$sd_manifest.tmp" ] || return 1
    (
        umask 077
        set -C
        {
            cat <<EOF_SD_ARTIFACTS || exit 1
$MD5_G80_OVERLAY_TAR g80_overlay.tar
$MD5_G80_PATCH_V3_TAR g80_patch_v3.tar
$MD5_G80_MANUAL_TAR g80_manual_v16.tar
a2d1f949c34a4f6dda7fd38ad277fcc5 g80_18_upgrade.xml
6c49c3291ef54c2b90faf5bda43fee4c UIStateManagerDaemon_v30
2a61bce14aac410c39f15613db618553 AppProjection_v28
8ba762748e8555956bbe26e59bf5f062 APPNAVI_v25
7d93af85176189736851bfcac8a7af7a dhavn_wm_v18
78dd89d65b1bd67bc5bb28b70ecb48d3 AppSettings_v11
7c0777dfa50725bdf30846574918b866 AppHomeMenu_v11
76030e02be83b9a3dbc32c0fac62c6b2 AppBtPhone_v11
843e3562b38ef187c4120ef57c6401c9 AppStandBy_v11
9b985995dc368083332c05eae58efde0 libqmlstatusbarplugin_v13.so
472f05d099cbf61c70d4513d596cbf49 liblinux-head-unit_v21.so
39557e489e5bffa344d69e2378910364 libAAPMediaFramework_v21.so
c0e1a1d757be549b776a83a2f260971b libiPodController_v6.so
dcfb9eff6aebd645076c22f3f6664609 librpmclient_v18.so
ce18a5e061447588917aeaf47051ee42 asound_v27.conf
$MD5_AA_HUD_BRIDGE_SO libaa_hud_bridge.so
$MD5_NAVI_TBT_GUARD_SO libnavi_tbt_guard.so
$MD5_BOOT_HOOK_SH boot_hook_v1.sh
$MD5_POST_BOOT_SH post_boot_v1.sh
$MD5_RECOVERY_GUARD_SH recovery_guard_v1.sh
EOF_SD_ARTIFACTS
            if [ -n "$SD_APPUPGRADE_MD5" ]; then
                printf '%s %s\n' "$SD_APPUPGRADE_MD5" AppUpgrade || exit 1
            fi
            if [ -f "$OUTBASE/install_gcs_v1.sh" ] && [ ! -L "$OUTBASE/install_gcs_v1.sh" ] &&
                [ -f "$0" ] && cmp -s "$OUTBASE/install_gcs_v1.sh" "$0"; then
                sd_install_md5=$(md5sum < "$0" | awk '{print $1}')
                [ -n "$sd_install_md5" ] &&
                    printf '%s %s\n' "$sd_install_md5" install_gcs_v1.sh || exit 1
            fi
            if [ -f "$OUTBASE/INSTALL_GCS_V1" ] && [ ! -L "$OUTBASE/INSTALL_GCS_V1" ]; then
                sd_expected_marker=$(printf 'INSTALL_V1\n' | md5sum | awk '{print $1}')
                sd_marker_hash=$(md5sum < "$OUTBASE/INSTALL_GCS_V1" | awk '{print $1}')
                if [ "$sd_marker_hash" = "$sd_expected_marker" ] ||
                   [ "$sd_marker_hash" = d41d8cd98f00b204e9800998ecf8427e ]; then
                    printf '%s %s\n' "$sd_marker_hash" INSTALL_GCS_V1 || exit 1
                fi
            fi
            # Optional package guide/DPI are preserved only if recognizable
            # now and still byte-identical at uninstall. Leave logs and any
            # modified/unrecognized user files alone.
            if [ -f "$OUTBASE/HOW_TO_INSTALL.txt" ] && [ ! -L "$OUTBASE/HOW_TO_INSTALL.txt" ] &&
                [ "$(wc -c < "$OUTBASE/HOW_TO_INSTALL.txt")" -le 65536 ]; then
                case "$(head -n 1 "$OUTBASE/HOW_TO_INSTALL.txt")" in
                    "Genesis DH (DIS 2.0) -> G80 2018 GCS + Android Auto ("*)
                        sd_guide_md5=$(md5sum < "$OUTBASE/HOW_TO_INSTALL.txt" | awk '{print $1}')
                        [ -n "$sd_guide_md5" ] && printf '%s %s\n' "$sd_guide_md5" HOW_TO_INSTALL.txt || exit 1 ;;
                esac
            fi
            if [ -f "$OUTBASE/AA_DPI.txt" ] && [ ! -L "$OUTBASE/AA_DPI.txt" ] &&
                [ "$(wc -c < "$OUTBASE/AA_DPI.txt")" -le 8 ]; then
                sd_dpi=$(cat "$OUTBASE/AA_DPI.txt")
                case "$sd_dpi" in
                    1[0-9][0-9]|2[0-5][0-9]|260)
                        sd_dpi_md5=$(md5sum < "$OUTBASE/AA_DPI.txt" | awk '{print $1}')
                        [ -n "$sd_dpi_md5" ] && printf '%s %s\n' "$sd_dpi_md5" AA_DPI.txt || exit 1 ;;
                esac
            fi
        } > "$sd_manifest.tmp"
    ) && sync && mv -f "$sd_manifest.tmp" "$sd_manifest" && sync
}

# AppUpgrade alone handles SD trigger retirement after waiting for this
# installer's exit status and current-run staging receipt. Direct bench
# staging leaves the SD triggers alone; KEEP_INSTALLER retains them too.

# Manual stock request always takes precedence. A caller may remove the
# DISABLE_GCS marker while parked after inspecting the staged update.
log "DISABLE_GCS is intentionally not removed by this installer."

log "=========================================="
log "STAGED: DH -> G80 2018 GCS v1.2.3; trial pending on next eligible boot."
log "Restart manually while parked, after checking staging result. No forced reboot."
log "=========================================="
sync || exit 1
capture_sd_artifacts || {
    SD_APPUPGRADE_MD5=
    log "WARNING: SD cleanup manifest not committed; preserving installer trigger"
}
sync || exit 1
# Machine-readable receipt emitted only after the candidate has been armed
# and the final sync succeeded. AppUpgrade's runner log is fresh for this run.
[ -z "$SD_APPUPGRADE_MD5" ] || printf 'STAGING_APPUPGRADE_MD5=%s\n' "$SD_APPUPGRADE_MD5" || exit 1
printf '%s\n' "STAGING_VERIFIED=1" || exit 1
# Completion line: end timestamp plus elapsed seconds since START_TS, so the
# real install duration can be read from install_v1_report.txt alone.
END_DATE=$(date)
END_TS=$(date +%s 2>/dev/null || echo 0)
case "$START_TS" in ''|*[!0-9]*) START_TS=0 ;; esac
case "$END_TS" in ''|*[!0-9]*) END_TS=0 ;; esac
if [ "$START_TS" -gt 0 ] && [ "$END_TS" -ge "$START_TS" ]; then
    ELAPSED=$((END_TS - START_TS))
    log "End: ${END_DATE} (elapsed=${ELAPSED}s)"
else
    log "End: ${END_DATE} (elapsed=unknown)"
fi
sync || exit 1
exit 0
