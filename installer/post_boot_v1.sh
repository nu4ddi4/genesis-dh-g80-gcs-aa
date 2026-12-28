#!/bin/sh
# Genesis DH -> G80 2018 GCS Release v1.1 Detached Post-Boot Service
# Runs asynchronously after rc.sysinit hands off to init [5] / uxlaunch / rc.local.

trap '' HUP TERM INT

PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin
export PATH

OV="/usr_data/dh_gcs_v1"
PROC_ROOT="/proc"

klog() {
    echo "dh_gcs_v1_post: $1" > /dev/kmsg 2>/dev/null || true
}

# Read-only SD marker check (handles Windows .txt / case variations on vfat)
has_navi_marker() {
    m="$1"
    ml="$2"
    [ -e "/navi/$m" ] || [ -e "/navi/${m}.txt" ] || [ -e "/navi/${m}.TXT" ] || \
    [ -e "/navi/$ml" ] || [ -e "/navi/${ml}.txt" ] || [ -e "/navi/${ml}.TXT" ]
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

# Start continuous low-CPU ALSA main_mixer (hw:0,1) silence keepalive (prevents AA spark noise).
# B10 opt-out: setting DISABLE_KEEPALIVE (or NO_KEEPALIVE) on SD skips this loop for safe A/B
# comparison testing (music cut-out / overlapping prompt tones). Default without marker is unchanged.
KEEPALIVE_STATUS="on"
if has_navi_marker "DISABLE_KEEPALIVE" "disable_keepalive" || \
   has_navi_marker "NO_KEEPALIVE" "no_keepalive"; then
    KEEPALIVE_STATUS="disabled-by-marker"
    klog "DISABLE_KEEPALIVE/NO_KEEPALIVE marker detected; skipping aplay silence keepalive."
elif command -v aplay >/dev/null 2>&1; then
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
AP_MODE="none"
READLINK_AVAIL="unavailable"
if command -v readlink >/dev/null 2>&1; then
    READLINK_AVAIL="available"
fi
for p in $(pidof AppProjection 2>/dev/null); do
    ap_exe=$(readlink "/proc/$p/exe" 2>/dev/null || true)
    case "$ap_exe" in
        *.real/AppProjection) AP_PID="$p"; AP_MODE="real"; break ;;
        '') AP_PID="$p"; AP_MODE="fallback"; break ;;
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

# 4b. Optional real-car Self-Test Reporter (GCS_SELFTEST marker on SD card).
# Without the marker this block is skipped completely: zero SD writes, unchanged boot flow.
has_selftest_marker() {
    has_navi_marker "GCS_SELFTEST" "gcs_selftest"
}

write_gcs_selftest_report() {
    _ts=$(date 2>/dev/null)
    [ -n "$_ts" ] || _ts="unknown"
    _up=$(awk 'NR==1 {print $1}' "$PROC_ROOT/uptime" 2>/dev/null)
    [ -n "$_up" ] || _up="unknown"

    echo "=== GCS_SELFTEST report (post_boot +35s) ==="
    echo "Timestamp: $_ts"
    echo "Uptime: ${_up}s"

    # B2: +35s health check details
    if [ -n "$UISH_PID" ] && [ -n "$WM_PID" ] && [ -n "$AP_PID" ]; then
        _st="PASS"
    else
        _st="FAIL"
    fi
    echo "[$_st] B2 health: UISH_PID=${UISH_PID:-none} WM_PID=${WM_PID:-none} AP_PID=${AP_PID:-none} AP_MODE=${AP_MODE:-none} readlink=${READLINK_AVAIL:-unavailable}"

    # B5: watchdog phase/counter currently on disk
    _phase=$(cat "$OV/.boot_phase" 2>/dev/null)
    _cnt=$(cat "$OV/.boot_fail_count" 2>/dev/null)
    [ -n "$_phase" ] || _phase="missing"
    [ -n "$_cnt" ] || _cnt="missing"
    if [ "$_phase" = "ok" ] && [ "$_cnt" = "0" ]; then
        _st="PASS"
    else
        _st="FAIL"
    fi
    echo "[$_st] B5 watchdog: .boot_phase=$_phase .boot_fail_count=$_cnt"

    # B6: /usr_data free space + counter write failure marker
    _df=$(df -k /usr_data 2>/dev/null | awk 'NR==2 {print "total="$2"KB used="$3"KB avail="$4"KB use="$5}')
    [ -n "$_df" ] || _df="unavailable"
    if [ -e /tmp/dh_gcs_v1_counter_write_failed ]; then
        echo "[FAIL] B6 /usr_data: df -k => $_df ; /tmp/dh_gcs_v1_counter_write_failed=PRESENT"
    elif [ "$_df" = "unavailable" ]; then
        echo "[WARN] B6 /usr_data: df -k unavailable ; /tmp/dh_gcs_v1_counter_write_failed=absent"
    else
        echo "[PASS] B6 /usr_data: df -k => $_df ; /tmp/dh_gcs_v1_counter_write_failed=absent"
    fi

    # B11: navi_tbt_guard.log size cap (512 KiB)
    _glog="/tmp/navi_tbt_guard.log"
    _gsz=""
    if [ -f "$_glog" ]; then
        _gsz=$(wc -c < "$_glog" 2>/dev/null | tr -d ' \t')
    fi
    case "$_gsz" in
        ''|*[!0-9]*)
            echo "[INFO] B11 guard.log: $_glog not present (size=0 bytes; <= 524288 PASS)"
            ;;
        *)
            if [ "$_gsz" -le 524288 ]; then
                echo "[PASS] B11 guard.log: $_glog size=${_gsz} bytes (<= 524288 PASS)"
            else
                echo "[FAIL] B11 guard.log: $_glog size=${_gsz} bytes (> 524288 FAIL)"
            fi
            ;;
    esac

    # B13: read-only check whether AppNavi maps a range containing 0x08070240
    _navi_pid=""
    for _np in $(pidof AppNavi 2>/dev/null) $(pidof APPNAVI 2>/dev/null); do
        if [ -n "$_np" ]; then
            _navi_pid="$_np"
            break
        fi
    done
    if [ -z "$_navi_pid" ]; then
        echo "[INFO] B13 AppNavi maps: AppNavi PID not found (not running); /proc/<pid>/maps check skipped"
    else
        _maps="$PROC_ROOT/$_navi_pid/maps"
        if [ ! -r "$_maps" ]; then
            echo "[WARN] B13 AppNavi maps: PID=$_navi_pid $_maps unreadable"
        else
            _mapmatch=$(awk '
                function hex2dec(s,   i, c, v) {
                    v = 0
                    if (length(s) == 0) return -1
                    for (i = 1; i <= length(s); i++) {
                        c = substr(s, i, 1)
                        if (c >= "0" && c <= "9") v = v * 16 + (c - "0")
                        else if (c >= "a" && c <= "f") v = v * 16 + (c - "a") + 10
                        else if (c >= "A" && c <= "F") v = v * 16 + (c - "A") + 10
                        else return -1
                    }
                    return v
                }
                {
                    split($1, r, "-")
                    lo = hex2dec(r[1]); hi = hex2dec(r[2])
                    addr = 134677056  # 0x08070240
                    if (lo >= 0 && hi > lo && lo <= addr && addr < hi) {
                        print $2 "|" $0
                        exit
                    }
                }
            ' "$_maps" 2>/dev/null)
            if [ -z "$_mapmatch" ]; then
                echo "[FAIL] B13 AppNavi maps: PID=$_navi_pid no mapping covers 0x08070240"
            else
                _perm=${_mapmatch%%|*}
                _line=${_mapmatch#*|}
                case "$_perm" in
                    r*) echo "[PASS] B13 AppNavi maps: PID=$_navi_pid 0x08070240 mapped readable: $_line" ;;
                    *) echo "[FAIL] B13 AppNavi maps: PID=$_navi_pid 0x08070240 mapped without read permission: $_line" ;;
                esac
            fi
        fi
    fi

    # B10 + B1 notes
    echo "[INFO] B10 keepalive: ${KEEPALIVE_STATUS:-on}"
    echo "[INFO] B1 RESET_GCS_WATCHDOG: actual marker consumption needs a real-car boot; verify manually once (.done rename + /navi ro restore)."
}

if has_selftest_marker; then
    if mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null; then
        if write_gcs_selftest_report > /navi/gcs_selftest_report.txt 2>/dev/null; then
            sync
            klog "GCS_SELFTEST marker detected; wrote /navi/gcs_selftest_report.txt and restoring /navi ro."
        else
            klog "WARNING: GCS_SELFTEST report write failed; continuing normal boot."
        fi
        if ! mount -n -o remount,ro /navi 2>/dev/null && ! mount -o remount,ro /navi 2>/dev/null; then
            klog "WARNING: GCS_SELFTEST failed to remount /navi read-only."
        fi
    else
        klog "WARNING: GCS_SELFTEST skipped (/navi remount rw failed); continuing normal boot."
    fi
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
