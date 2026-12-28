#!/bin/sh
# Genesis DH -> G80 2018 GCS (DH18MY) Release v1.2.2 Reusable Persistent Installer
# - Reusable on BOTH bench unit & real car (does NOT rename/delete INSTALL_GCS_V1!)
# - Installs into isolated /usr_data/dh_gcs_v1 (does NOT touch sibling /usr_data/dh_proj_overlay!)
# - Unifies ALL boot/standby/camera logo PNGs + FreezeFB=0 xorg.conf overlay for G80 2018 GCS boot logo
# - Adds ONLY 1 reversible hook line to /etc/rc.d/rc.sysinit (backs up to .dh_orig first).
# - NEVER touches /boot, BIOS, MICOM, I-BOX, stock /app, /usr, /lib, or SD stock BIN/APPNAVI.

trap '' HUP TERM INT

PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin
export PATH

# Build-specific MD5s (auto-updated by tools/build_sd_package.py for each PC build)
MD5_G80_OVERLAY_TAR="c79c71c410eb22e74cb41603116583f0"
MD5_G80_PATCH_V3_TAR="baa83f3df74adcf612cfe86bf2481e5a"
MD5_G80_MANUAL_TAR="f35ebfcf0c4de6a1627734961a5948a7"
MD5_AA_HUD_BRIDGE_SO="ecbf04ec95c837979660c92bbaf15e18"
MD5_NAVI_TBT_GUARD_SO="f615395a31650fa0a19efb5e92ea64a1"
MD5_BOOT_HOOK_SH="a3fc8ccc4d6b3c436536fda65261826e"
MD5_POST_BOOT_SH="30d6e5ed92dc5fb9112c900b99162a6c"

LOCK_DIR="/tmp/dh_gcs_v1_install.lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
    echo "Another install_gcs_v1 instance is already running; exiting."
    exit 0
fi
# Lock acquired: release it on EVERY exit path from here on (never touch a lock owned by another instance)
trap 'rmdir "$LOCK_DIR" 2>/dev/null || true' 0

OUTBASE="$1"
[ -z "$OUTBASE" ] && OUTBASE="/navi"

mount -n -o remount,rw "$OUTBASE" 2>/dev/null || mount -o remount,rw "$OUTBASE" 2>/dev/null || true

LOGDIR="$OUTBASE/proj_logs"
mkdir -p "$LOGDIR" 2>/dev/null || true
REPORT="$LOGDIR/install_v1_report.txt"

log() {
    echo "$1"
    echo "$1" >> "$REPORT" 2>/dev/null || true
}

: > "$REPORT" 2>/dev/null || true
log "=========================================="
log "DH -> G80 2018 GCS Release v1.2.2 INSTALLER"
log "Time: $(date)"
log "PID: $$ OUTBASE: $OUTBASE"
log "=========================================="

# Step 0: Check /usr_data free space (need at least 1200 MB effective; account for reclaimable overlay on cold reinstall)
ALREADY_MOUNTED=0
if grep -q " /app " /proc/mounts 2>/dev/null; then
    ALREADY_MOUNTED=1
fi
AVAIL_KB=$(df -k /usr_data 2>/dev/null | awk 'NR==2 {print $4}')
RECLAIM_KB=0
if [ "$ALREADY_MOUNTED" -eq 0 ]; then
    RECLAIM_KB=$(du -sk /usr_data/dh_gcs_v1 /usr_data/dh_gcs_v1_new /usr_data/dh_gcs_v1_old 2>/dev/null | awk '{s+=$1} END {print s+0}')
fi
EFF_AVAIL_KB=$(( ${AVAIL_KB:-0} + ${RECLAIM_KB:-0} ))
log "Step 0: /usr_data available=${AVAIL_KB:-unknown} KB reclaimable=${RECLAIM_KB:-0} KB effective=${EFF_AVAIL_KB} KB (mounted=$ALREADY_MOUNTED)"
if [ -n "$AVAIL_KB" ] && [ "$EFF_AVAIL_KB" -lt 1200000 ] 2>/dev/null; then
    log "FATAL: Insufficient space on /usr_data (<1.2GB effective). Aborting with ZERO changes."
    sync
    exit 1
fi

# Step 1: Strict MD5 Integrity Check of ALL 22 payload files BEFORE modifying anything
log "Step 1: Verifying MD5 integrity of all 22 v1.2.2 payload files on $OUTBASE..."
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
verify_md5 "$OUTBASE/UIStateManagerDaemon_v28" "f663b2f20b7b9cd1309d459e58469df1" || FAIL=1
verify_md5 "$OUTBASE/AppProjection_v28" "2a61bce14aac410c39f15613db618553" || FAIL=1
verify_md5 "$OUTBASE/APPNAVI_v24" "f346209069c989cb18074f8ab30faaa6" || FAIL=1
verify_md5 "$OUTBASE/dhavn_wm_v18" "7d93af85176189736851bfcac8a7af7a" || FAIL=1
verify_md5 "$OUTBASE/AppSettings_v11" "78dd89d65b1bd67bc5bb28b70ecb48d3" || FAIL=1
verify_md5 "$OUTBASE/AppHomeMenu_v11" "7c0777dfa50725bdf30846574918b866" || FAIL=1
verify_md5 "$OUTBASE/AppBtPhone_v11" "76030e02be83b9a3dbc32c0fac62c6b2" || FAIL=1
verify_md5 "$OUTBASE/AppStandBy_v11" "843e3562b38ef187c4120ef57c6401c9" || FAIL=1
verify_md5 "$OUTBASE/libqmlstatusbarplugin_v13.so" "9b985995dc368083332c05eae58efde0" || FAIL=1
verify_md5 "$OUTBASE/liblinux-head-unit_v21.so" "472f05d099cbf61c70d4513d596cbf49" || FAIL=1
verify_md5 "$OUTBASE/libAAPMediaFramework_v21.so" "39557e489e5bffa344d69e2378910364" || FAIL=1
verify_md5 "$OUTBASE/libiPodController_v6.so" "c0e1a1d757be549b776a83a2f260971b" || FAIL=1
verify_md5 "$OUTBASE/librpmclient_v17.so" "b6dc874e65ff01ffb5cd8efa24885625" || FAIL=1
verify_md5 "$OUTBASE/asound_v26.conf" "1e3ca2e73d31e4b52d2ad242e5e5ec03" || FAIL=1
verify_md5 "$OUTBASE/libaa_hud_bridge.so" "$MD5_AA_HUD_BRIDGE_SO" || FAIL=1
verify_md5 "$OUTBASE/libnavi_tbt_guard.so" "$MD5_NAVI_TBT_GUARD_SO" || FAIL=1
verify_md5 "$OUTBASE/boot_hook_v1.sh" "$MD5_BOOT_HOOK_SH" || FAIL=1
verify_md5 "$OUTBASE/post_boot_v1.sh" "$MD5_POST_BOOT_SH" || FAIL=1

if [ "$FAIL" -ne 0 ]; then
    log "FATAL: Payload verification FAILED! Aborting with ZERO system changes."
    sync
    exit 1
fi
log "Step 1: ALL 22 payload files passed MD5 verification!"

# Step 2: Determine staging target (isolated /usr_data/dh_gcs_v1, or _new for atomic swap if v1.0 already mounted)
OV="/usr_data/dh_gcs_v1"
ALREADY_MOUNTED=0
if grep -q " /app " /proc/mounts 2>/dev/null; then
    ALREADY_MOUNTED=1
fi

if [ "$ALREADY_MOUNTED" -eq 1 ]; then
    if [ -d "$OV/app" ]; then
        TARGET="${OV}_new"
        log "Step 2: Existing v1.x overlay is active; staging into $TARGET for atomic next-boot swap..."
        rm -rf "$TARGET"
        mkdir -p "$TARGET"
        cp -a "$OV/app" "$TARGET/app" 2>&1
        mkdir -p "$TARGET/g80_src" "$TARGET/qt4_imports" "$TARGET/extra_libs" "$TARGET/usr_sbin"
        [ -d "$OV/qt4_imports" ] && cp -a "$OV/qt4_imports/." "$TARGET/qt4_imports/" 2>&1
        [ -d "$OV/g80_src" ] && cp -a "$OV/g80_src/." "$TARGET/g80_src/" 2>&1
        [ -d "$OV/extra_libs" ] && cp -a "$OV/extra_libs/." "$TARGET/extra_libs/" 2>&1
    else
        log "FATAL: /app is currently bind-mounted from a live test session (not $OV)."
        log "Please power-cycle (cut B+ or reset) to stock DH first, then press Update to install v1.0.1."
        sync
        exit 1
    fi
else
    TARGET="$OV"
    log "Step 2: Clean cold staging into $TARGET (stock /app untouched)..."
    rm -rf "$TARGET" "${OV}_new" "${OV}_old"
    mkdir -p "$TARGET/app" "$TARGET/g80_src" "$TARGET/qt4_imports" "$TARGET/extra_libs" "$TARGET/usr_sbin"

    log "  2a: Copying pristine stock DH /app -> $TARGET/app ..."
    cp -a /app/. "$TARGET/app/" 2>&1 || { log "FATAL: cp /app failed"; sync; exit 1; }

    log "  2b: Extracting g80_overlay.tar -> $TARGET/g80_src ..."
    tar -xmf "$OUTBASE/g80_overlay.tar" -C "$TARGET/g80_src" 2>&1 | head -n 20

    log "  2c: Merging G80 Projection apps, libs & resources (keeping stock DH UcsDaemon & micommanager)..."
    cp -af "$TARGET/g80_src/app/." "$TARGET/app/" 2>&1
    cp -af "$TARGET/g80_src/extra_libs/." "$TARGET/extra_libs/" 2>&1
    cp -af "$TARGET/g80_src/extra_libs/." "$TARGET/app/lib/" 2>&1

    if [ -d /usr/lib/qt4/imports ]; then
        cp -a /usr/lib/qt4/imports/. "$TARGET/qt4_imports/" 2>&1
    fi
    cp -af "$TARGET/g80_src/qml_imports/." "$TARGET/qt4_imports/" 2>&1

    log "  2d: Extracting g80_patch_v3.tar -> $TARGET/app ..."
    mkdir -p "$TARGET/g80_v3"
    tar -xmf "$OUTBASE/g80_patch_v3.tar" -C "$TARGET/g80_v3" 2>&1 | head -n 20
    cp -af "$TARGET/g80_v3/app/." "$TARGET/app/" 2>&1
    rm -rf "$TARGET/g80_v3"
fi

# Step 2e: Install G80 2018 E-Manual
log "  2e: Installing G80 2018 E-Manual..."
mkdir -p "$TARGET/g80_manual"
tar -xmf "$OUTBASE/g80_manual_v16.tar" -C "$TARGET/g80_manual" 2>&1 | head -n 20
cp -af "$TARGET/g80_manual/app/." "$TARGET/app/" 2>&1
ln -sf E_Manual_KR_KO_DH18MY.pdf "$TARGET/app/share/AppUserManual/E_Manual_KR_KO.pdf"
chmod 755 "$TARGET/app/bin/AppUserManual" 2>/dev/null || true
chmod -R a+rX "$TARGET/app/share/AppUserManual" 2>/dev/null || true
rm -rf "$TARGET/g80_manual"

# Step 2f: Install ALL verified v28 + v46 patched binaries, wrappers, libraries & configs
log "  2f: Installing verified v28 + v46 binaries, wrappers, libraries & configs..."
mkdir -p "$TARGET/app/bin/.real" "$TARGET/navi_real"
cp -f "$OUTBASE/UIStateManagerDaemon_v28"     "$TARGET/app/bin/UIStateManagerDaemon"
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
cp -f "$OUTBASE/APPNAVI_v24"                  "$TARGET/navi_real/AppNavi"
cp -f "$OUTBASE/APPNAVI_v24"                  "$TARGET/APPNAVI"
cat > "$TARGET/AppNavi.wrap" << 'EOF_NAVW'
#!/bin/sh
export LD_PRELOAD=/app/lib/libnavi_tbt_guard.so
exec /usr_data/dh_gcs_v1/navi_real/AppNavi "$@"
EOF_NAVW
cp -f "$OUTBASE/libaa_hud_bridge.so"          "$TARGET/app/lib/libaa_hud_bridge.so"
cp -f "$OUTBASE/libnavi_tbt_guard.so"         "$TARGET/app/lib/libnavi_tbt_guard.so"
cp -f "$OUTBASE/liblinux-head-unit_v21.so"    "$TARGET/app/lib/liblinux-head-unit.so"
cp -f "$OUTBASE/libAAPMediaFramework_v21.so"  "$TARGET/app/lib/libAAPMediaFramework.so"
cp -f "$OUTBASE/libiPodController_v6.so"      "$TARGET/app/lib/libiPodController.so.1.0.0"
cp -f "$OUTBASE/librpmclient_v17.so"          "$TARGET/app/lib/librpmclient.so.1.0.0"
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
cp -f "$OUTBASE/asound_v26.conf"              "$TARGET/g80_src/etc/asound.conf"
cp -f "$OUTBASE/g80_18_upgrade.xml"           "$TARGET/g80_src/etc/.lge.upgrade.xml"

# Optional persisted Android Auto DPI config (overridden dynamically by /navi/AA_DPI.txt if present)
DPI_COPIED=0
for dpif in "$OUTBASE/AA_DPI.txt" "$OUTBASE/aa_dpi.txt" "$OUTBASE/AA_DPI.TXT" "$OUTBASE/AA_DPI"; do
    if [ -f "$dpif" ]; then
        cp -f "$dpif" "$TARGET/aa_dpi.conf"
        chmod 644 "$TARGET/aa_dpi.conf" 2>/dev/null || true
        log "  Copied optional AA DPI config from $dpif -> $TARGET/aa_dpi.conf ($(cat "$dpif" 2>/dev/null))"
        DPI_COPIED=1
        break
    fi
done
# Live upgrade: if the SD card has no AA_DPI.txt, keep the DPI setting persisted in the active overlay
if [ "$DPI_COPIED" -eq 0 ] && [ "$ALREADY_MOUNTED" -eq 1 ] && [ "$TARGET" != "$OV" ] && [ -f "$OV/aa_dpi.conf" ]; then
    if cp -f "$OV/aa_dpi.conf" "$TARGET/aa_dpi.conf" 2>/dev/null; then
        chmod 644 "$TARGET/aa_dpi.conf" 2>/dev/null || true
        log "  No AA_DPI.txt on $OUTBASE; preserved existing $OV/aa_dpi.conf -> $TARGET/aa_dpi.conf ($(cat "$TARGET/aa_dpi.conf" 2>/dev/null))"
    else
        log "  WARNING: Failed to preserve existing $OV/aa_dpi.conf into $TARGET"
    fi
fi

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
chmod 755 "$TARGET" "$TARGET/app/bin/.real" "$TARGET/navi_real" "$TARGET/app/bin/"* "$TARGET/app/bin/.real/AppProjection" "$TARGET/navi_real/AppNavi" "$TARGET/usr_sbin/"* "$TARGET/g80_src/usr_sbin/"* "$TARGET/APPNAVI" "$TARGET/AppNavi.wrap" 2>/dev/null || true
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
log "Step 3: Verifying staged files inside $TARGET..."
PFAIL=0
verify_md5 "$TARGET/app/bin/UIStateManagerDaemon"      "f663b2f20b7b9cd1309d459e58469df1" || PFAIL=1
verify_md5 "$TARGET/app/bin/.real/AppProjection"       "2a61bce14aac410c39f15613db618553" || PFAIL=1
verify_md5 "$TARGET/navi_real/AppNavi"                 "f346209069c989cb18074f8ab30faaa6" || PFAIL=1
verify_md5 "$TARGET/APPNAVI"                           "f346209069c989cb18074f8ab30faaa6" || PFAIL=1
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
verify_md5 "$TARGET/app/lib/libiPodController.so.1.0.0" "c0e1a1d757be549b776a83a2f260971b" || PFAIL=1
verify_md5 "$TARGET/app/lib/librpmclient.so.1.0.0"     "b6dc874e65ff01ffb5cd8efa24885625" || PFAIL=1
verify_md5 "$TARGET/g80_src/etc/asound.conf"           "1e3ca2e73d31e4b52d2ad242e5e5ec03" || PFAIL=1

if [ "$PFAIL" -ne 0 ]; then
    log "FATAL: Post-stage verification FAILED! Cleaning up $TARGET and aborting BEFORE touching rc.sysinit."
    rm -rf "$TARGET"
    sync
    exit 1
fi
log "Step 3: All staged binaries & configs verified!"

# Step 4: Install boot_hook.sh & post_boot.sh and syntax-check with /bin/dash -n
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
   ! /bin/dash -n "$TARGET/AppNavi.wrap" 2>&1; then
    log "FATAL: /bin/dash -n syntax check FAILED on boot/wrapper scripts! Aborting."
    rm -rf "$TARGET"
    sync
    exit 1
fi

echo "0" > "$TARGET/.boot_fail_count"
echo "v1.1_v48_$(date +%Y%m%d_%H%M%S)" > "$TARGET/.ready_v1"
sync
log "Step 4: boot_hook.sh, post_boot.sh & wrappers syntax-checked and ready!"

# Step 5: Safely install 1-line hook into /etc/rc.d/rc.sysinit (backup + dash -n + atomic mv + immediate ro)
log "Step 5: Installing 1-line persistent boot hook into /etc/rc.d/rc.sysinit..."
RC="/etc/rc.d/rc.sysinit"
RC_ORIG="/etc/rc.d/rc.sysinit.dh_orig"
HOOK_LINE='[ -x /usr_data/dh_gcs_v1/boot_hook.sh ] && /usr_data/dh_gcs_v1/boot_hook.sh'

# Warn (never block) when rc.sysinit carries non-stock hook traces from OTHER DH patches.
# Other patches can conflict with dh_gcs_v1 (known side-effect: stock navigation can end up disabled).
# To avoid false positives this only inspects hook-like lines referencing overlay/user-data paths,
# ignores our own dh_gcs_v1 line and stock lines present in the .dh_orig backup, and never aborts.
warn_other_patch_traces() {
    _rc="$1"
    _base="$2"
    _warn=0
    _n=0
    [ -f "$_rc" ] || return 0
    while IFS= read -r _line; do
        _n=$((_n + 1))
        case "$_line" in
            ''|*dh_gcs_v1*) continue ;;
        esac
        printf '%s\n' "$_line" | grep -qE '^[[:space:]]*#' && continue
        printf '%s\n' "$_line" | grep -qE '(/usr_data/|/rw_data/|/navi/|/mnt/|/media/|/tmp/)[^[:space:];&|]+\.(sh|bin|so)([[:space:];&|]|$)|mount[[:space:]]+--bind|LD_PRELOAD|insmod|proj_overlay|boot_hook|overlay' || continue
        if [ -n "$_base" ] && [ -f "$_base" ] && grep -Fqx -e "$_line" "$_base" 2>/dev/null; then
            continue
        fi
        _warn=$((_warn + 1))
        log "  WARNING: other-patch hook trace in $RC line $_n: $_line"
    done < "$_rc"
    if [ "$_warn" -gt 0 ]; then
        log "  WARNING: $RC contains non-stock hook trace(s) not belonging to dh_gcs_v1 ($_warn line(s))."
        log "  WARNING: Other DH patches can conflict with this installer. Recommended: restore stock (UNINSTALL_GCS / official stock firmware), then install on a clean unit."
    else
        log "  Other-patch hook trace check: no non-stock hook traces besides dh_gcs_v1 found in $RC."
    fi
}
warn_other_patch_traces "$RC" "$RC_ORIG"

if grep -Fq "/usr_data/dh_gcs_v1/boot_hook.sh" "$RC" 2>/dev/null; then
    log "  Hook line already present in $RC (no rootfs write needed)."
else
    if [ ! -s "$RC" ]; then
        log "FATAL: $RC missing or empty! Aborting."
        sync
        exit 1
    fi

    cp -f "$RC" /tmp/rc.sysinit.new
    printf '
# DH->G80 2018 GCS Release v1.0 Hook (Zero-Brick, Reversible)
%s
' "$HOOK_LINE" >> /tmp/rc.sysinit.new

    if ! /bin/dash -n /tmp/rc.sysinit.new 2>&1; then
        log "FATAL: /bin/dash -n FAILED on candidate rc.sysinit! Aborting with ZERO rootfs writes."
        rm -f /tmp/rc.sysinit.new
        sync
        exit 1
    fi

    ORIG_MD5=$(md5sum "$RC" | awk '{print $1}')
    mount -n -o remount,rw / 2>/dev/null || mount -o remount,rw / 2>/dev/null || {
        log "FATAL: Could not remount / read-write! Aborting."
        rm -f /tmp/rc.sysinit.new
        sync
        exit 1
    }

    if [ ! -f "$RC_ORIG" ]; then
        cp -pf "$RC" "$RC_ORIG"
        BAK_MD5=$(md5sum "$RC_ORIG" | awk '{print $1}')
        if [ "$BAK_MD5" != "$ORIG_MD5" ]; then
            log "FATAL: Backup $RC_ORIG MD5 mismatch! Remounting ro and aborting."
            rm -f "$RC_ORIG" /tmp/rc.sysinit.new
            sync
            mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null || true
            exit 1
        fi
        log "  Saved pristine factory backup: $RC_ORIG (md5=$BAK_MD5)"
    fi

    cp -f /tmp/rc.sysinit.new "${RC}.tmp"
    chmod 755 "${RC}.tmp"
    if /bin/dash -n "${RC}.tmp" 2>/dev/null; then
        if ! mv "${RC}.tmp" "$RC"; then
            log "FATAL: mv ${RC}.tmp -> $RC FAILED! Original $RC is untouched; aborting before reboot."
            rm -f "${RC}.tmp" /tmp/rc.sysinit.new 2>/dev/null || true
            if sync; then
                log "  sync OK after mv failure"
            else
                log "  WARNING: sync returned non-zero after mv failure!"
            fi
            if mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null; then
                log "  Root filesystem remounted read-only after mv failure."
            else
                log "  WARNING: remount,ro on / FAILED after mv failure!"
            fi
            exit 1
        fi
        log "  Atomically installed 1-line hook into $RC!"
    else
        log "FATAL: Final dash -n check failed! Leaving original $RC untouched."
        rm -f "${RC}.tmp"
        sync
        mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null || true
        exit 1
    fi
    rm -f /tmp/rc.sysinit.new

    if sync; then
        log "  sync completed OK after rc.sysinit update."
    else
        log "  WARNING: sync returned non-zero after rc.sysinit update!"
    fi
    if mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null; then
        log "  Root filesystem remounted read-only:"
    else
        log "  WARNING: remount,ro on / FAILED! Root may still be read-write."
    fi
    grep " / " /proc/mounts >> "$REPORT" 2>&1 || true
fi

# NOTE: INSTALL_GCS_V1 marker is intentionally KEPT intact so this SD card can install on multiple units (bench + real car)!
log "  Reusable installer mode: INSTALL_GCS_V1 kept intact for multi-unit installs."

# Auto-clear any DISABLE_GCS marker so post-install reboot boots directly into permanent v1.2.2!
for df in "$OUTBASE/DISABLE_GCS" "$OUTBASE/DISABLE_GCS.txt" "$OUTBASE/DISABLE_GCS.TXT" "$OUTBASE/disable_gcs" "$OUTBASE/disable_gcs.txt"; do
    if [ -e "$df" ]; then
        mv "$df" "${df}.done" 2>/dev/null || rm -f "$df" 2>/dev/null || true
        log "  Cleared $df so next reboot boots directly into permanent v1.2.2!"
    fi
done

log "=========================================="
log "SUCCESS! DH -> G80 2018 GCS Release v1.2.2 INSTALLED!"
log "Gracefully stopping AppNavi and rebooting into G80 2018 GCS..."
log "=========================================="
sync

NAVI_PID=$(pidof AppNavi 2>/dev/null || pidof APPNAVI 2>/dev/null)
if [ -n "$NAVI_PID" ]; then
    kill -TERM $NAVI_PID 2>/dev/null || true
    w=0
    while [ "$w" -lt 10 ]; do
        if ! pidof AppNavi >/dev/null 2>&1 && ! pidof APPNAVI >/dev/null 2>&1; then
            break
        fi
        sleep 1
        w=$((w + 1))
    done
fi

sync
sleep 2
/sbin/reboot 2>/dev/null || reboot 2>/dev/null || true
exit 0
