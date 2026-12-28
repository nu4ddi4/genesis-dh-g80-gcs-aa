#!/bin/sh
# Genesis DH -> G80 2018 GCS Release v1.1 Persistent Boot Hook
# Executed from /etc/rc.d/rc.sysinit BEFORE init [5] / uxlaunch starts.
# Pure /bin/dash POSIX compatible. Zero writes to stock /app, /usr, /lib, /boot.

PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin
export PATH

OV="/usr_data/dh_gcs_v1"

klog() {
    echo "dh_gcs_v1: $1" > /dev/kmsg 2>/dev/null || true
}

# Helper: check marker file on /navi (handles Windows .txt / case variations on vfat)
has_navi_marker() {
    m="$1"
    ml="$2"
    [ -e "/navi/$m" ] || [ -e "/navi/${m}.txt" ] || [ -e "/navi/${m}.TXT" ] || \
    [ -e "/navi/$ml" ] || [ -e "/navi/${ml}.txt" ]
}

# Persist the watchdog counter without failing silently (e.g. /usr_data full or read-only).
# On write failure: klog warning + /tmp/dh_gcs_v1_counter_write_failed marker (B6).
write_fail_count() {
    _fc="$1"
    if echo "$_fc" > "$OV/.boot_fail_count" 2>/dev/null; then
        rm -f /tmp/dh_gcs_v1_counter_write_failed 2>/dev/null || true
        return 0
    fi
    klog "WARNING: failed to write $OV/.boot_fail_count (value=$_fc); /usr_data may be full or read-only!"
    echo "failed value=$_fc at=$(date 2>/dev/null)" > /tmp/dh_gcs_v1_counter_write_failed 2>/dev/null || true
    return 1
}

# 0. Atomic pending upgrade swap (if v1.x re-installed while /app was already mounted)
if [ -d "${OV}_new" ] && [ -f "${OV}_new/.ready_v1" ]; then
    klog "Applying pending atomic overlay swap..."
    rm -rf "${OV}_old" 2>/dev/null || true
    if mv "$OV" "${OV}_old" 2>/dev/null && mv "${OV}_new" "$OV" 2>/dev/null; then
        rm -rf "${OV}_old" 2>/dev/null || true
        sync
        if [ -x "$OV/boot_hook.sh" ]; then
            exec /bin/sh "$OV/boot_hook.sh"
        fi
    else
        klog "Atomic swap failed; keeping existing overlay"
        [ ! -d "$OV" ] && [ -d "${OV}_old" ] && mv "${OV}_old" "$OV" 2>/dev/null || true
    fi
fi

# 1. SAFETY LAYER 1: Emergency 1-Click Factory Uninstall via SD card marker
if has_navi_marker "UNINSTALL_GCS" "uninstall_gcs"; then
    klog "UNINSTALL_GCS detected! Restoring 100% factory stock DH..."
    mount -n -o remount,rw / 2>/dev/null || mount -o remount,rw / 2>/dev/null || true
    if [ -s /etc/rc.d/rc.sysinit.dh_orig ] && /bin/dash -n /etc/rc.d/rc.sysinit.dh_orig 2>/dev/null; then
        if cp -pf /etc/rc.d/rc.sysinit.dh_orig /etc/rc.d/rc.sysinit.tmp 2>/dev/null && \
           chmod 755 /etc/rc.d/rc.sysinit.tmp 2>/dev/null && \
           mv /etc/rc.d/rc.sysinit.tmp /etc/rc.d/rc.sysinit 2>/dev/null; then
            rm -f /etc/rc.d/rc.sysinit.dh_orig 2>/dev/null || true
            klog "Restored /etc/rc.d/rc.sysinit from .dh_orig successfully"
        fi
    else
        grep -v "dh_gcs_v1" /etc/rc.d/rc.sysinit > /tmp/rc.sysinit.clean 2>/dev/null || true
        if [ -s /tmp/rc.sysinit.clean ] && /bin/dash -n /tmp/rc.sysinit.clean 2>/dev/null; then
            cp -f /tmp/rc.sysinit.clean /etc/rc.d/rc.sysinit.tmp 2>/dev/null && \
            chmod 755 /etc/rc.d/rc.sysinit.tmp 2>/dev/null && \
            mv /etc/rc.d/rc.sysinit.tmp /etc/rc.d/rc.sysinit 2>/dev/null || true
        fi
        rm -f /tmp/rc.sysinit.clean 2>/dev/null || true
    fi
    sync
    mount -n -o remount,ro / 2>/dev/null || mount -o remount,ro / 2>/dev/null || true

    rm -rf "$OV" "${OV}_new" "${OV}_old" 2>/dev/null || true
    sync

    if mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null; then
        echo "DH G80 GCS Release v1.1 uninstalled cleanly at $(date)" > /navi/UNINSTALL_GCS_DONE.txt 2>/dev/null || true
        for uf in /navi/UNINSTALL_GCS /navi/UNINSTALL_GCS.txt /navi/UNINSTALL_GCS.TXT /navi/uninstall_gcs /navi/uninstall_gcs.txt; do
            [ -e "$uf" ] && mv "$uf" "${uf}.done" 2>/dev/null || true
        done
        sync
        mount -n -o remount,ro /navi 2>/dev/null || mount -o remount,ro /navi 2>/dev/null || true
    fi
    exit 0
fi

# 2. SAFETY LAYER 2: Temporary Disable Switch (boots 100% pure stock DH — ideal for sibling dev!)
if has_navi_marker "DISABLE_GCS" "disable_gcs"; then
    klog "DISABLE_GCS detected! Skipping overlay and booting pure stock DH."
    write_fail_count 0 || true
    echo "ok" > "$OV/.boot_phase" 2>/dev/null || true
    exit 0
fi

if has_navi_marker "RESET_GCS_WATCHDOG" "reset_gcs_watchdog"; then
    write_fail_count 0 || true
    echo "ok" > "$OV/.boot_phase" 2>/dev/null || true
    sync
    klog "RESET_GCS_WATCHDOG detected; watchdog counter reset to 0."

    # One-shot: retire the marker once it has been honoured so a file left on the SD card
    # cannot keep the 3-strike watchdog disabled on every later boot.
    # /navi (vfat SD) is normally mounted read-only: remount rw only for the rename, always restore ro.
    if mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null; then
        RST_TS=$(date +%Y%m%d_%H%M%S 2>/dev/null)
        [ -n "$RST_TS" ] || RST_TS="$$"
        for rf in /navi/RESET_GCS_WATCHDOG /navi/RESET_GCS_WATCHDOG.txt /navi/RESET_GCS_WATCHDOG.TXT /navi/reset_gcs_watchdog /navi/reset_gcs_watchdog.txt; do
            [ -e "$rf" ] || continue
            RF_DST="${rf}.done"
            if [ -e "$RF_DST" ]; then
                RF_DST="${RF_DST}.${RST_TS}"
            fi
            if [ -e "$RF_DST" ]; then
                RF_DST="${RF_DST}.$$"
            fi
            if ! mv "$rf" "$RF_DST" 2>/dev/null; then
                rm -f "$rf" 2>/dev/null || true
            fi
        done
        sync
        mount -n -o remount,ro /navi 2>/dev/null || mount -o remount,ro /navi 2>/dev/null || true
        klog "RESET_GCS_WATCHDOG retired (.done) and /navi remounted read-only."
    else
        klog "WARNING: /navi remount rw failed; RESET_GCS_WATCHDOG left in place (will reset again next boot)."
    fi
fi

# 3. SAFETY LAYER 3: 3-Strike Automatic Boot-Loop Watchdog
# .boot_phase records how far the previous boot got:
#   boot  = boot_hook ran but post_boot.sh never started
#   alive = post_boot.sh started (recorded by post_boot.sh) but the +35s health check never ran
#           (quick ignition off/on before +35s) -> NOT counted as a boot failure (B5)
#   ok    = +35s health check passed (counter reset to 0)
#   fail  = +35s health check ran and failed -> counted as a boot failure (strike)
PREV_PHASE=""
if [ -f "$OV/.boot_phase" ]; then
    PREV_PHASE=$(cat "$OV/.boot_phase" 2>/dev/null)
fi

FAIL_CNT=0
if [ -f "$OV/.boot_fail_count" ]; then
    FAIL_CNT=$(cat "$OV/.boot_fail_count" 2>/dev/null)
    case "$FAIL_CNT" in
        ''|*[!0-9]*) FAIL_CNT=0 ;;
    esac
fi

if [ "$FAIL_CNT" -ge 3 ]; then
    klog "WATCHDOG TRIPPED ($FAIL_CNT consecutive boot failures)! Booting pure stock DH."
    exit 0
fi

case "$PREV_PHASE" in
    ok)
        FAIL_CNT=0
        klog "Watchdog: previous boot healthy (phase=ok); counter reset to 0/3 (no strike)."
        ;;
    alive)
        klog "Watchdog: previous boot ended before +35s health check (phase=alive, quick power-off); strike NOT counted, counter stays $FAIL_CNT/3."
        ;;
    *)
        FAIL_CNT=$((FAIL_CNT + 1))
        klog "Watchdog: previous boot has no healthy +35s result (phase=${PREV_PHASE:-none}); counter incremented to $FAIL_CNT/3."
        ;;
esac

write_fail_count "$FAIL_CNT" || true
echo "boot" > "$OV/.boot_phase" 2>/dev/null || true
sync

# 4. Pre-mount integrity check
if [ ! -f "$OV/.ready_v1" ] || \
   [ ! -x "$OV/app/bin/UIStateManagerDaemon" ] || \
   [ ! -x "$OV/app/bin/AppProjection" ] || \
   [ ! -x "$OV/app/bin/.real/AppProjection" ] || \
   [ ! -f "$OV/app/lib/libaa_hud_bridge.so" ] || \
   [ ! -f "$OV/app/lib/libnavi_tbt_guard.so" ] || \
   [ ! -x "$OV/usr_sbin/dhavn_wm" ]; then
    klog "Overlay incomplete or missing critical binaries; booting pure stock DH."
    exit 0
fi

# 5. Reset RAM cross-process state files (/tmp) for librpmclient_v17.so & v46 HUD/iPod bridge
for sf in /tmp/.dh_pm /tmp/.dh_m0 /tmp/.dh_m1 /tmp/aa_hud_bridge.log /tmp/navi_tbt_guard.log /tmp/oem_compass; do
    : > "$sf" 2>/dev/null || true
    chmod 666 "$sf" 2>/dev/null || true
done
for ff in /tmp/aa_nav_active /tmp/oem_searching; do
    echo "0" > "$ff" 2>/dev/null || true
    chmod 666 "$ff" 2>/dev/null || true
done

# 6. Apply mount --bind overlays BEFORE uxlaunch / Xorg / UI starts!
if ! grep -q " /app " /proc/mounts 2>/dev/null; then
    mount --bind "$OV/app" /app 2>/dev/null || {
        klog "FATAL: mount --bind /app failed; aborting overlay!"
        exit 0
    }
fi

if [ -x "$OV/usr_sbin/dhavn_wm" ] && [ -f /usr/sbin/dhavn_wm ]; then
    grep -q " /usr/sbin/dhavn_wm " /proc/mounts 2>/dev/null || \
        mount --bind "$OV/usr_sbin/dhavn_wm" /usr/sbin/dhavn_wm 2>/dev/null || true
fi

if [ -d /usr/lib/alsa-lib ] && [ -d "$OV/g80_src/alsa_lib/alsa-lib" ]; then
    grep -q " /usr/lib/alsa-lib " /proc/mounts 2>/dev/null || \
        mount --bind "$OV/g80_src/alsa_lib/alsa-lib" /usr/lib/alsa-lib 2>/dev/null || true
fi

if [ -d /usr/lib/qt4/imports ] && [ -d "$OV/qt4_imports" ]; then
    grep -q " /usr/lib/qt4/imports " /proc/mounts 2>/dev/null || \
        mount --bind "$OV/qt4_imports" /usr/lib/qt4/imports 2>/dev/null || true
fi

if [ -f /usr/lib/libqmlstatusbarplugin.so ] && [ -f "$OV/extra_libs/libqmlstatusbarplugin.so" ]; then
    grep -q " /usr/lib/libqmlstatusbarplugin.so " /proc/mounts 2>/dev/null || \
        mount --bind "$OV/extra_libs/libqmlstatusbarplugin.so" /usr/lib/libqmlstatusbarplugin.so 2>/dev/null || true
fi

for ef in version.txt asound.conf nsswitch.conf .lge.upgrade.xml; do
    if [ -f "/etc/$ef" ] && [ -f "$OV/g80_src/etc/$ef" ]; then
        grep -q " /etc/$ef " /proc/mounts 2>/dev/null || \
            mount --bind "$OV/g80_src/etc/$ef" "/etc/$ef" 2>/dev/null || true
    fi
done

# Unfreeze BIOS framebuffer on Xorg start (FreezeFB=0) so AppStandBy immediately shows G80 2018 GCS boot logo!
if [ -s "$OV/g80_src/etc/xorg.conf.gcs" ] && [ -s "$OV/g80_src/etc/xorg.conf.path" ]; then
    XORG_DST=$(cat "$OV/g80_src/etc/xorg.conf.path" 2>/dev/null)
    if [ -n "$XORG_DST" ] && [ -f "$XORG_DST" ]; then
        grep -q " $XORG_DST " /proc/mounts 2>/dev/null || \
            mount --bind "$OV/g80_src/etc/xorg.conf.gcs" "$XORG_DST" 2>/dev/null || true
    fi
fi

# Build exact ld.so.cache ONCE after /app is bind-mounted (reused in 0ms on subsequent boots)
if [ ! -f "$OV/.ldcache_v1_ok" ] || [ ! -s "$OV/ld.so.cache" ]; then
    ldconfig -f "$OV/ld.so.conf.ov" -C "$OV/ld.so.cache" 2>/dev/null || true
    if [ -s "$OV/ld.so.cache" ]; then
        echo "ok" > "$OV/.ldcache_v1_ok" 2>/dev/null || true
        sync
    fi
fi
if [ -s "$OV/ld.so.cache" ]; then
    grep -q " /etc/ld.so.cache " /proc/mounts 2>/dev/null || \
        mount --bind "$OV/ld.so.cache" /etc/ld.so.cache 2>/dev/null || true
fi

# Bind-mount guarded AppNavi wrapper over /navi/Bin/AppNavi (fallback to direct APPNAVI if missing)
if [ -f /navi/Bin/AppNavi ]; then
    if ! grep -q " /navi/Bin/AppNavi " /proc/mounts 2>/dev/null && \
       ! grep -q " /navi/BIN/APPNAVI " /proc/mounts 2>/dev/null; then
        if [ -x "$OV/AppNavi.wrap" ] && [ -x "$OV/navi_real/AppNavi" ] && [ -f "$OV/app/lib/libnavi_tbt_guard.so" ]; then
            mount --bind "$OV/AppNavi.wrap" /navi/Bin/AppNavi 2>/dev/null || true
        elif [ -x "$OV/APPNAVI" ]; then
            mount --bind "$OV/APPNAVI" /navi/Bin/AppNavi 2>/dev/null || true
        fi
    fi
fi

mkdir -p /app/data/uish 2>/dev/null || true
chown meego:meego /app/data/uish 2>/dev/null || true
chmod 775 /app/data/uish 2>/dev/null || true

# 7. Launch completely detached post-boot helper
if [ -x "$OV/post_boot.sh" ]; then
    if command -v setsid >/dev/null 2>&1; then
        setsid /bin/sh "$OV/post_boot.sh" </dev/null >/dev/null 2>&1 &
    else
        /bin/sh "$OV/post_boot.sh" </dev/null >/dev/null 2>&1 &
    fi
fi

klog "Overlay v1.1 mounted cleanly (attempt $FAIL_CNT, phase=boot); handing off to uxlaunch."
exit 0
