#!/bin/sh
# Genesis DH -> G80 2018 GCS Release v1.1 Detached Post-Boot Service
# Runs asynchronously after rc.sysinit hands off to init [5] / uxlaunch / rc.local.

trap '' HUP TERM INT

PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin
export PATH

OV="/usr_data/dh_gcs_v1"

klog() {
    echo "dh_gcs_v1_post: $1" > /dev/kmsg 2>/dev/null || true
}

# Record that post_boot actually started (B5). boot_hook treats a boot that was powered off after
# this point but before the +35s health check as a quick ignition cycle (phase=alive), not a failure.
echo "alive" > "$OV/.boot_phase" 2>/dev/null || true
sync

# 1. Start mdnsd (loopback up first)
ifconfig lo 127.0.0.1 up 2>/dev/null || true
mkdir -p /var/run 2>/dev/null || true
if [ -x "$OV/g80_src/usr_sbin/mdnsd" ] && ! pidof mdnsd >/dev/null 2>&1; then
    "$OV/g80_src/usr_sbin/mdnsd" </dev/null >/dev/null 2>&1 &
fi

# 2. If /navi wasn't ready during rc.sysinit, retry bind-mounting AppNavi wrapper for up to 15s
if [ -x "$OV/AppNavi.wrap" ] || [ -x "$OV/APPNAVI" ]; then
    t=0
    while [ "$t" -lt 15 ]; do
        if grep -q " /navi/Bin/AppNavi " /proc/mounts 2>/dev/null || \
           grep -q " /navi/BIN/APPNAVI " /proc/mounts 2>/dev/null; then
            break
        fi
        if [ -f /navi/Bin/AppNavi ]; then
            if [ -x "$OV/AppNavi.wrap" ] && [ -x "$OV/navi_real/AppNavi" ] && [ -f "$OV/app/lib/libnavi_tbt_guard.so" ]; then
                mount --bind "$OV/AppNavi.wrap" /navi/Bin/AppNavi 2>/dev/null && break
            elif [ -x "$OV/APPNAVI" ]; then
                mount --bind "$OV/APPNAVI" /navi/Bin/AppNavi 2>/dev/null && break
            fi
        fi
        sleep 1
        t=$((t + 1))
    done
fi

# 3. Wait until rc.local (amixer unmute) + uxlaunch + UI apps have settled (~20s)
sleep 20

# Start continuous low-CPU ALSA main_mixer (hw:0,1) silence keepalive (prevents AA spark noise)
if command -v aplay >/dev/null 2>&1; then
    if [ ! -f /tmp/dh_alsa_keepalive.pid ] || ! kill -0 $(cat /tmp/dh_alsa_keepalive.pid 2>/dev/null) 2>/dev/null; then
        (
            echo $$ > /tmp/dh_alsa_keepalive.pid
            while true; do
                nice -n 10 aplay -q -D main_mixer -t raw -f S16_LE -r 48000 -c 2 -B 320000 /dev/zero >/dev/null 2>&1
                sleep 2
            done
        ) </dev/null >/dev/null 2>&1 &
    fi
fi

# Pass 1: Equal foreground priority (-5) so AppProjection does NOT starve AppNavi or Xorg
boost_prio() {
    for p in $(pidof AppProjection 2>/dev/null) \
             $(pidof AppNavi 2>/dev/null) \
             $(pidof APPNAVI 2>/dev/null) \
             $(pidof Xorg 2>/dev/null) \
             $(pidof dhavn_wm 2>/dev/null) \
             $(pidof UIStateManagerDaemon 2>/dev/null); do
        renice -n -5 "$p" 2>/dev/null || renice -5 "$p" 2>/dev/null || true
    done
}
boost_prio

# 4. Wait until ~35s post-boot for Watchdog Health Check + Pass 2 renice
sleep 15
boost_prio

UISH_PID=$(pidof UIStateManagerDaemon 2>/dev/null)
WM_PID=$(pidof dhavn_wm 2>/dev/null)
# The /app/bin/AppProjection path is only a tiny /bin/sh wrapper that exec's .real/AppProjection.
# Confirm the pid's real executable is .real/AppProjection so a lingering wrapper shell can never
# satisfy this check by name alone; if readlink is unavailable, accept the pidof match as-is.
AP_PID=""
for p in $(pidof AppProjection 2>/dev/null); do
    ap_exe=$(readlink "/proc/$p/exe" 2>/dev/null || true)
    case "$ap_exe" in
        *.real/AppProjection) AP_PID="$p"; break ;;
        '') AP_PID="$p"; break ;;
    esac
done
if [ -n "$UISH_PID" ] && [ -n "$WM_PID" ] && [ -n "$AP_PID" ]; then
    echo "0" > "$OV/.boot_fail_count" 2>/dev/null || true
    echo "ok" > "$OV/.boot_phase" 2>/dev/null || true
    sync
    echo "OK $(date) UISH=$UISH_PID WM=$WM_PID AP=$AP_PID" > /tmp/dh_gcs_v1_boot_ok 2>/dev/null || true
    klog "Boot health OK (UISH=$UISH_PID WM=$WM_PID AP=$AP_PID); watchdog counter reset to 0 (phase=ok)."
else
    echo "fail" > "$OV/.boot_phase" 2>/dev/null || true
    sync
    klog "WARNING: UISH=[$UISH_PID] WM=[$WM_PID] AP=[$AP_PID] not alive at +35s; watchdog counter kept (phase=fail)."
fi

# 5. Optional Diagnostic Snapshot + Live Driving Backup ONLY when user explicitly places GCS_DIAG marker on SD card
has_diag_marker() {
    [ -e /navi/GCS_DIAG ] || [ -e /navi/GCS_DIAG.txt ] || [ -e /navi/gcs_diag ]
}

if has_diag_marker; then
    if mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null; then
        mkdir -p /navi/proj_logs 2>/dev/null || true
        {
            echo "=== DH->G80 2018 GCS Release v1.2.2 Cold Boot Diag ==="
            echo "Date: $(date)"
            echo "Watchdog count: $(cat "$OV/.boot_fail_count" 2>/dev/null)"
            echo "--- /etc/version.txt ---"
            cat /etc/version.txt 2>&1
            echo "--- Active AA DPI config ---"
            echo "SD /navi/AA_DPI.txt: $(cat /navi/AA_DPI.txt 2>/dev/null || echo '(none)')"
            echo "Persisted $OV/aa_dpi.conf: $(cat "$OV/aa_dpi.conf" 2>/dev/null || echo '(none)')"
            echo "--- /dev/fb* & /dev/dri/* & /etc/X11/xorg.conf* ---"
            ls -la /dev/fb* /dev/dri/* /etc/X11/xorg.conf* /etc/X11/xorg.conf.d/xorg.conf* 2>&1
            echo "--- FreezeFB setting active ---"
            grep -iE "FreezeFB|Quickboot|Seamless" /etc/X11/xorg.conf /etc/X11/xorg.conf.d/xorg.conf 2>&1
            echo "--- mounts (overlay) ---"
            grep -E "dh_gcs_v1| /app | /navi|xorg" /proc/mounts 2>&1
            echo "--- ps (UI & Projection) ---"
            ps -eo pid,ni,pcpu,pmem,comm | grep -E "UIState|AppNavi|Project|iAP2|dhavn_wm|AppHome|AppSet|AppStand|AppCam|micom|aplay|mdnsd" | grep -v grep
            echo "--- bridge/guard MD5 ---"
            md5sum /app/bin/.real/AppProjection /app/lib/libaa_hud_bridge.so /app/lib/libnavi_tbt_guard.so "$OV/navi_real/AppNavi" 2>&1
            echo "--- /tmp/aa_hud_bridge.log (head 25) ---"
            head -n 25 /tmp/aa_hud_bridge.log 2>&1
            echo "--- /tmp/navi_tbt_guard.log (head 25) ---"
            head -n 25 /tmp/navi_tbt_guard.log 2>&1
            echo "--- AppStandBy / AppCamera boot log tail ---"
            grep -E "AppStandBy|AppCamera|bDH18MY|DH18MY|Logo|logo|standbyLogo|FreezeFB" /log_data/log/log.log 2>/dev/null | tail -n 60
        } > /navi/proj_logs/v1_cold_boot_diag.txt 2>&1
        sync
        mount -n -o remount,ro /navi 2>/dev/null || mount -o remount,ro /navi 2>/dev/null || true
    fi

    # 5b. Background live driving log flush (every 30s, max 20 min, ONLY while GCS_DIAG exists; remounts ro after each flush)
    if [ ! -f /tmp/dh_live_diag.pid ] || ! kill -0 $(cat /tmp/dh_live_diag.pid 2>/dev/null) 2>/dev/null; then
        (
            echo $$ > /tmp/dh_live_diag.pid
            LAST_SIG=""
            ITER=0
            while [ "$ITER" -lt 40 ]; do
                sleep 30
                ITER=$((ITER + 1))
                has_diag_marker || break
                B_SZ=$(wc -c < /tmp/aa_hud_bridge.log 2>/dev/null || echo 0)
                G_SZ=$(wc -c < /tmp/navi_tbt_guard.log 2>/dev/null || echo 0)
                CUR_SIG="${B_SZ}:${G_SZ}"
                if [ "$CUR_SIG" = "$LAST_SIG" ] && [ $((ITER % 4)) -ne 0 ]; then
                    continue
                fi
                if mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null; then
                    LD="/navi/proj_logs/live_diag"
                    mkdir -p "$LD" 2>/dev/null || true
                    tail -c 262144 /tmp/aa_hud_bridge.log > "$LD/aa_hud_bridge.log" 2>/dev/null || true
                    tail -c 131072 /tmp/navi_tbt_guard.log > "$LD/navi_tbt_guard.log" 2>/dev/null || true
                    dmesg 2>/dev/null | tail -n 150 > "$LD/dmesg_tail.txt" 2>/dev/null || true
                    grep -E "AppProjection|UIState|AppNavi|Audio|Projection|iAP2|dhavn_wm|ALSA|alsa|AA_DPI" /log_data/log/log.log 2>/dev/null | tail -n 300 > "$LD/system_filtered.log" 2>/dev/null || true
                    {
                        echo "Date: $(date) (tick=$ITER/40)"
                        echo "aa_nav_active: $(cat /tmp/aa_nav_active 2>/dev/null)"
                        echo "oem_searching: $(cat /tmp/oem_searching 2>/dev/null)"
                        echo ".dh_pm: $(cat /tmp/.dh_pm 2>/dev/null)"
                        echo "SD /navi/AA_DPI.txt: $(cat /navi/AA_DPI.txt 2>/dev/null || echo '(none)')"
                        echo "Persisted $OV/aa_dpi.conf: $(cat "$OV/aa_dpi.conf" 2>/dev/null || echo '(none)')"
                        echo "--- ps ---"
                        ps -eo pid,ni,pcpu,pmem,comm | grep -E "UIState|AppNavi|Project|iAP2|dhavn_wm|AppHome|AppSet|AppStand|AppCam|micom|aplay|mdnsd" | grep -v grep
                    } > "$LD/state.txt" 2>/dev/null || true
                    sync
                    mount -n -o remount,ro /navi 2>/dev/null || mount -o remount,ro /navi 2>/dev/null || true
                    LAST_SIG="$CUR_SIG"
                fi
            done
            rm -f /tmp/dh_live_diag.pid 2>/dev/null || true
        ) </dev/null >/dev/null 2>&1 &
    fi
fi

exit 0
