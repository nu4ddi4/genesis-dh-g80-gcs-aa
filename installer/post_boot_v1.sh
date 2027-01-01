#!/bin/sh
# Genesis DH -> G80 2018 GCS Release v1.2.3 Detached Post-Boot Service
# Runs asynchronously after rc.sysinit hands off to init [5] / uxlaunch / rc.local.

trap '' HUP TERM INT

PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin
export PATH

OV="/usr_data/dh_gcs_v1"

klog() {
    echo "dh_gcs_v1_post: $1" > /dev/kmsg 2>/dev/null || true
}

# 1. Start mdnsd (loopback up first)
ifconfig lo 127.0.0.1 up 2>/dev/null || true
mkdir -p /var/run 2>/dev/null || true
if [ -x "$OV/g80_src/usr_sbin/mdnsd" ] && ! pidof mdnsd >/dev/null 2>&1; then
    "$OV/g80_src/usr_sbin/mdnsd" </dev/null >/dev/null 2>&1 &
fi

# 2. Wait until rc.local (amixer unmute) + uxlaunch + UI apps have settled (~20s)
#    (UIStateManagerDaemon_v30 launches /app/bin/AppNavi directly; zero /navi bind-mounts!)
sleep 20

# 3a. Warm up ALSA softvol controls (AA/CarPlay) and start UI slider volume sync watcher
if command -v aplay >/dev/null 2>&1; then
    dd if=/dev/zero bs=4800 count=1 2>/dev/null | aplay -q -D main_aa -t raw -f S16_LE -r 48000 -c 2 >/dev/null 2>&1 || true
    dd if=/dev/zero bs=4800 count=1 2>/dev/null | aplay -q -D aa_chan1 -t raw -f S16_LE -r 48000 -c 2 >/dev/null 2>&1 || true
    dd if=/dev/zero bs=4800 count=1 2>/dev/null | aplay -q -D main_cp -t raw -f S16_LE -r 48000 -c 2 >/dev/null 2>&1 || true
    dd if=/dev/zero bs=4800 count=1 2>/dev/null | aplay -q -D cp_chan1 -t raw -f S16_LE -r 48000 -c 2 >/dev/null 2>&1 || true
    dd if=/dev/zero bs=4800 count=1 2>/dev/null | aplay -q -D cp_chan2 -t raw -f S16_LE -r 48000 -c 2 >/dev/null 2>&1 || true
    dd if=/dev/zero bs=4800 count=1 2>/dev/null | aplay -q -D cp_chan3 -t raw -f S16_LE -r 48000 -c 2 >/dev/null 2>&1 || true
fi

AA_M=10
AA_G=10
CP_A=10
CP_N=10
CP_V=10
CP_P=10
if [ -f "$OV/aa_vol.conf" ]; then
    _m=$(sed -n 's/^MEDIA=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
    _g=$(sed -n 's/^GUIDANCE=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
    _ca=$(sed -n 's/^CP_AUDIO=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
    _cn=$(sed -n 's/^CP_NAVI=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
    _cv=$(sed -n 's/^CP_VOICE=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
    _cp=$(sed -n 's/^CP_PHONE=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
    [ -n "$_m" ] && [ "$_m" -le 45 ] 2>/dev/null && AA_M="$_m"
    [ -n "$_g" ] && [ "$_g" -le 45 ] 2>/dev/null && AA_G="$_g"
    [ -n "$_ca" ] && [ "$_ca" -le 45 ] 2>/dev/null && CP_A="$_ca"
    [ -n "$_cn" ] && [ "$_cn" -le 45 ] 2>/dev/null && CP_N="$_cn"
    [ -n "$_cv" ] && [ "$_cv" -le 45 ] 2>/dev/null && CP_V="$_cv"
    [ -n "$_cp" ] && [ "$_cp" -le 45 ] 2>/dev/null && CP_P="$_cp"
fi
if command -v amixer >/dev/null 2>&1; then
    amixer -q -c 0 cset "name=AA_Media" "${AA_M},${AA_M}" >/dev/null 2>&1 || true
    amixer -q -c 0 cset "name=AA_Guidance" "${AA_G},${AA_G}" >/dev/null 2>&1 || true
    amixer -q -c 0 cset "name=CP_Media" "${CP_A},${CP_A}" >/dev/null 2>&1 || true
    amixer -q -c 0 cset "name=CP_Navi" "${CP_N},${CP_N}" >/dev/null 2>&1 || true
    amixer -q -c 0 cset "name=CP_Voice" "${CP_V},${CP_V}" >/dev/null 2>&1 || true
    amixer -q -c 0 cset "name=CP_Phone" "${CP_P},${CP_P}" >/dev/null 2>&1 || true
fi

if command -v python >/dev/null 2>&1; then
    if [ ! -f /tmp/dh_aa_vol_sync.pid ] || ! kill -0 $(cat /tmp/dh_aa_vol_sync.pid 2>/dev/null) 2>/dev/null; then
        cat > /tmp/dh_aa_vol_sync.py << 'EOF_AA_VOL'
import os, re, subprocess, sys, time

CONF_PATH = "/usr_data/dh_gcs_v1/aa_vol.conf"
LOG_IN = "/log_data/log/log.log"
LOG_OUT = "/tmp/dh_aa_vol_sync.log"
SD_VOL = "/navi/AA_VOL.txt"

def log_msg(msg):
    try:
        if os.path.exists(LOG_OUT) and os.path.getsize(LOG_OUT) > 32768:
            f = open(LOG_OUT, "rb")
            tail = f.read()[-16384:]
            f.close()
            f = open(LOG_OUT, "wb")
            f.write(tail)
            f.close()
        f = open(LOG_OUT, "a")
        f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
        f.close()
    except Exception:
        pass

def clamp(v):
    try:
        iv = int(v)
        if iv < 0:
            return 0
        if iv > 45:
            return 45
        return iv
    except Exception:
        return None

def run_cmd(args):
    try:
        p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = p.communicate()
        return p.returncode, out, err
    except Exception:
        return -1, "", str(sys.exc_info()[1])

def warmup_pcm(dev):
    try:
        p = subprocess.Popen(
            ["aplay", "-q", "-D", dev, "-t", "raw", "-f", "S16_LE", "-r", "48000", "-c", "2"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )
        p.communicate(b"\x00" * 4800)
    except Exception:
        pass

def set_alsa_vol(ctrl_name, dev_name, val):
    v = clamp(val)
    if v is None:
        return False
    spec = "%d,%d" % (v, v)
    rc, out, err = run_cmd(["amixer", "-q", "-c", "0", "cset", "name=%s" % ctrl_name, spec])
    if rc != 0:
        warmup_pcm(dev_name)
        rc, out, err = run_cmd(["amixer", "-q", "-c", "0", "cset", "name=%s" % ctrl_name, spec])
    if not isinstance(err, str):
        err = err.decode("utf-8", "replace")
    log_msg("SET %s=%d rc=%d %s" % (ctrl_name, v, rc, err.strip()[:80]))
    return rc == 0

def load_kv_file(path):
    res = {}
    if not os.path.isfile(path):
        return res
    try:
        f = open(path, "r")
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^(MEDIA|GUIDANCE|CP_AUDIO|CP_NAVI|CP_VOICE|CP_PHONE|CP_RING)\s*=\s*(\d+)", line, re.I)
            if m:
                val = clamp(m.group(2))
                if val is not None:
                    res[m.group(1).upper()] = val
        f.close()
    except Exception:
        pass
    return res

def save_conf(vals):
    try:
        tmp = CONF_PATH + ".tmp"
        f = open(tmp, "w")
        for k in ("MEDIA", "GUIDANCE", "CP_AUDIO", "CP_NAVI", "CP_VOICE", "CP_PHONE", "CP_RING"):
            f.write("%s=%d\n" % (k, vals[k]))
        f.close()
        os.chmod(tmp, 420)
        os.rename(tmp, CONF_PATH)
    except Exception:
        log_msg("save_conf err: %s" % str(sys.exc_info()[1]))

def main():
    log_msg("AA/CP Volume Sync Watcher started (pid=%d)" % os.getpid())
    vals = {
        "MEDIA": 10, "GUIDANCE": 10,
        "CP_AUDIO": 10, "CP_NAVI": 10, "CP_VOICE": 10, "CP_PHONE": 10, "CP_RING": 10
    }
    ctrl_map = {
        "MEDIA": ("AA_Media", "main_aa"),
        "GUIDANCE": ("AA_Guidance", "aa_chan1"),
        "CP_AUDIO": ("CP_Media", "main_cp"),
        "CP_NAVI": ("CP_Navi", "cp_chan1"),
        "CP_VOICE": ("CP_Voice", "cp_chan2"),
        "CP_PHONE": ("CP_Phone", "cp_chan3"),
    }

    conf = load_kv_file(CONF_PATH)
    for k in vals:
        if k in conf:
            vals[k] = conf[k]

    sd_vals = load_kv_file(SD_VOL)
    if sd_vals:
        log_msg("Initial SD AA_VOL.txt: %s" % str(sd_vals))
        for k in vals:
            if k in sd_vals:
                vals[k] = sd_vals[k]

    for k, (cn, dn) in ctrl_map.items():
        set_alsa_vol(cn, dn, vals[k])
    save_conf(vals)

    re_scroll = re.compile(r"Set List Model Scroll Value ---> nIndex=(\d+),\s*nScrollValue=(\d+)")
    re_dbus = re.compile(r"sendDBusAudioVolumeControl \[Source = (\d+), AudioVolume = (\d+), isPhoneProjection = (true|1)\]", re.I)

    log_ino = None
    log_pos = 0
    if os.path.isfile(LOG_IN):
        try:
            st = os.stat(LOG_IN)
            log_ino = st.st_ino
            log_pos = st.st_size
        except Exception:
            pass

    last_sd_mtime = 0
    if os.path.isfile(SD_VOL):
        try:
            last_sd_mtime = os.stat(SD_VOL).st_mtime
        except Exception:
            pass

    tag_map = (
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_MEDIA", "MEDIA"),
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_GUIDANCE", "GUIDANCE"),
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_AUDIO", "CP_AUDIO"),
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_NAVIGATION", "CP_NAVI"),
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_VOICE", "CP_VOICE"),
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_PHONE", "CP_PHONE"),
        ("const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_RINGTONE", "CP_RING"),
    )

    pending_val = None
    pending_ts = 0.0
    tick = 0

    while True:
        time.sleep(0.5)
        tick += 1
        dirty = {}

        # 1. Tail /log_data/log/log.log for live AppSettings UI slider changes (AA & CarPlay)
        if os.path.isfile(LOG_IN):
            try:
                st = os.stat(LOG_IN)
                if log_ino != st.st_ino or st.st_size < log_pos:
                    log_ino = st.st_ino
                    log_pos = max(0, st.st_size - 4096)
                chunks = 0
                while st.st_size > log_pos and chunks < 4:
                    f = open(LOG_IN, "rb")
                    f.seek(log_pos)
                    raw = f.read(65536)
                    log_pos = f.tell()
                    f.close()
                    if not raw:
                        break
                    chunks += 1
                    data = raw if isinstance(raw, str) else raw.decode("utf-8", "replace")
                    now = time.time()
                    for line in data.splitlines():
                        m = re_scroll.search(line)
                        if m:
                            pending_val = clamp(m.group(2))
                            pending_ts = now
                            continue
                        matched_tag = False
                        for tag, key in tag_map:
                            if tag in line:
                                matched_tag = True
                                if pending_val is not None and (now - pending_ts) <= 3.0:
                                    if pending_val != vals[key]:
                                        vals[key] = pending_val
                                        dirty[key] = True
                                        log_msg("UI Slider %s -> %d" % (key, pending_val))
                                    pending_val = None
                                break
                        if matched_tag:
                            continue
                        if "resetVolumeAndroidAuto()" in line:
                            for k in ("MEDIA", "GUIDANCE"):
                                if vals[k] != 10:
                                    vals[k] = 10
                                    dirty[k] = True
                            log_msg("UI Reset AndroidAuto -> 10")
                            continue
                        if "resetVolumeAppleCarplay()" in line:
                            for k in ("CP_AUDIO", "CP_NAVI", "CP_VOICE", "CP_PHONE", "CP_RING"):
                                if vals[k] != 10:
                                    vals[k] = 10
                                    dirty[k] = True
                            log_msg("UI Reset AppleCarPlay -> 10")
                            continue
                        dm = re_dbus.search(line)
                        if dm:
                            log_msg("AppSettings DBusVol src=%s vol=%s" % (dm.group(1), dm.group(2)))
            except Exception:
                pass

        # 2. Check optional SD /navi/AA_VOL.txt every 5s
        if tick % 10 == 0 and os.path.isfile(SD_VOL):
            try:
                mt = os.stat(SD_VOL).st_mtime
                if mt != last_sd_mtime:
                    last_sd_mtime = mt
                    sv = load_kv_file(SD_VOL)
                    for k in vals:
                        if k in sv and sv[k] != vals[k]:
                            vals[k] = sv[k]
                            dirty[k] = True
                            log_msg("SD AA_VOL.txt %s -> %d" % (k, vals[k]))
            except Exception:
                pass

        if dirty:
            for k in dirty:
                if k in ctrl_map:
                    cn, dn = ctrl_map[k]
                    set_alsa_vol(cn, dn, vals[k])
            save_conf(vals)

if __name__ == "__main__":
    main()
EOF_AA_VOL
        (
            echo $$ > /tmp/dh_aa_vol_sync.pid
            exec nice -n 15 python /tmp/dh_aa_vol_sync.py
        ) </dev/null >/dev/null 2>&1 &
    fi
fi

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
    sync
    echo "OK $(date) UISH=$UISH_PID WM=$WM_PID AP=$AP_PID" > /tmp/dh_gcs_v1_boot_ok 2>/dev/null || true
    klog "Boot health OK (UISH=$UISH_PID WM=$WM_PID AP=$AP_PID); watchdog counter reset to 0."
else
    klog "WARNING: UISH=[$UISH_PID] WM=[$WM_PID] AP=[$AP_PID] not alive at +35s; watchdog counter kept."
fi

# 5. Optional Diagnostic Snapshot + Live Driving Backup ONLY when user explicitly places GCS_DIAG marker on SD card
has_diag_marker() {
    [ -e /navi/GCS_DIAG ] || [ -e /navi/GCS_DIAG.txt ] || [ -e /navi/gcs_diag ]
}

if has_diag_marker; then
    if mount -n -o remount,rw /navi 2>/dev/null || mount -o remount,rw /navi 2>/dev/null; then
        mkdir -p /navi/proj_logs 2>/dev/null || true
        {
            echo "=== DH->G80 2018 GCS Release v1.2.3 Cold Boot Diag ==="
            echo "Date: $(date)"
            echo "Watchdog count: $(cat "$OV/.boot_fail_count" 2>/dev/null)"
            echo "--- HW version ---"
            dmesg 2>/dev/null | grep -E "DH-AVN HW version" | tail -n 3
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
            md5sum /app/bin/.real/AppProjection /app/lib/libaa_hud_bridge.so /app/lib/libnavi_tbt_guard.so "$OV/navi_real/AppNavi" /app/lib/libiPodController.so.1.0.0 /app/bin/AppNavi /app/lib/librpmclient.so.1.0.0 2>&1
            echo "--- /tmp/aa_hud_bridge.log (head 25) ---"
            head -n 25 /tmp/aa_hud_bridge.log 2>&1
            echo "--- /tmp/navi_tbt_guard.log (head 25) ---"
            head -n 25 /tmp/navi_tbt_guard.log 2>&1
            echo "--- AA/CP softvol & volume sync ---"
            amixer -c 0 cget "name=AA_Media" 2>&1 || true
            amixer -c 0 cget "name=AA_Guidance" 2>&1 || true
            amixer -c 0 cget "name=CP_Media" 2>&1 || true
            amixer -c 0 cget "name=CP_Navi" 2>&1 || true
            amixer -c 0 cget "name=CP_Voice" 2>&1 || true
            amixer -c 0 cget "name=CP_Phone" 2>&1 || true
            cat "$OV/aa_vol.conf" 2>&1 || true
            tail -n 40 /tmp/dh_aa_vol_sync.log 2>&1 || true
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
                    tail -c 32768 /tmp/dh_aa_vol_sync.log > "$LD/aa_vol_sync.log" 2>/dev/null || true
                    dmesg 2>/dev/null | tail -n 150 > "$LD/dmesg_tail.txt" 2>/dev/null || true
                    dmesg 2>/dev/null | grep -E "DH-AVN|AppNavi|signal 11|mmcblk|usb|iAP2|FAT|EXT4" | tail -n 120 > "$LD/dmesg_key.txt" 2>/dev/null || true
                    grep -E "AppProjection|UIState|AppNavi|Audio|Projection|iAP2|dhavn_wm|ALSA|alsa|AA_DPI" /log_data/log/log.log 2>/dev/null | tail -n 300 > "$LD/system_filtered.log" 2>/dev/null || true
                    grep -E "AppProjection|UIStateManagerDaemon|iAP2Service|AppHomeMenu|AppSettings|dhavn_wm|ALSA|alsa|AA_DPI|CheckUpgrade" /log_data/log/log.log 2>/dev/null | grep -v "AppNavi\[" | tail -n 400 > "$LD/proj_uish.log" 2>/dev/null || true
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
