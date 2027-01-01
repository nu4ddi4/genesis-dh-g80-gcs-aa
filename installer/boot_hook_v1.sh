#!/bin/sh
# Genesis DH -> G80 2018 GCS Release v1.2.3 Persistent Boot Hook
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
    echo "0" > "$OV/.boot_fail_count" 2>/dev/null || true
    exit 0
fi

if has_navi_marker "RESET_GCS_WATCHDOG" "reset_gcs_watchdog"; then
    echo "0" > "$OV/.boot_fail_count" 2>/dev/null || true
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

FAIL_CNT=$((FAIL_CNT + 1))
echo "$FAIL_CNT" > "$OV/.boot_fail_count" 2>/dev/null || true
sync

# 4. Pre-mount integrity check
if [ ! -f "$OV/.ready_v1" ] || \
   [ ! -x "$OV/app/bin/UIStateManagerDaemon" ] || \
   [ ! -x "$OV/app/bin/AppProjection" ] || \
   [ ! -x "$OV/app/bin/.real/AppProjection" ] || \
   [ ! -x "$OV/app/bin/AppNavi" ] || \
   [ ! -x "$OV/navi_real/AppNavi" ] || \
   [ ! -f "$OV/app/lib/libaa_hud_bridge.so" ] || \
   [ ! -f "$OV/app/lib/libnavi_tbt_guard.so" ] || \
   [ ! -x "$OV/usr_sbin/dhavn_wm" ]; then
    klog "Overlay incomplete or missing critical binaries; booting pure stock DH."
    exit 0
fi

# 5. Reset RAM cross-process state files (/tmp) for librpmclient_v18.so & v46 HUD/iPod bridge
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

mkdir -p /app/data/uish 2>/dev/null || true
chown meego:meego /app/data/uish 2>/dev/null || true
chmod 775 /app/data/uish 2>/dev/null || true

# 6b. Ensure AA/CarPlay volume config is readable by meego and patch volume QMLs with saved values on every boot
if [ ! -f "$OV/aa_vol.conf" ]; then
    printf 'MEDIA=10\nGUIDANCE=10\nCP_AUDIO=10\nCP_NAVI=10\nCP_VOICE=10\nCP_PHONE=10\nCP_RING=10\n' > "$OV/aa_vol.conf" 2>/dev/null || true
fi
chmod 644 "$OV/aa_vol.conf" 2>/dev/null || true

DH_AA_M=10
DH_AA_G=10
_bm=$(sed -n 's/^MEDIA=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
_bg=$(sed -n 's/^GUIDANCE=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
[ -n "$_bm" ] && [ "$_bm" -le 45 ] 2>/dev/null && DH_AA_M="$_bm"
[ -n "$_bg" ] && [ "$_bg" -le 45 ] 2>/dev/null && DH_AA_G="$_bg"

AA_QML="$OV/app/share/AppSettings/qml/DHAVN_AppSettings_Sound_VolumeSettings_AndroidAuto.qml"
if [ -f "$AA_QML" ] && command -v python >/dev/null 2>&1; then
    if [ ! -f "${AA_QML}.orig" ]; then
        cp -pf "$AA_QML" "${AA_QML}.orig" 2>/dev/null || true
    fi
    if [ -f "${AA_QML}.orig" ]; then
        python - "${AA_QML}.orig" "$AA_QML" "$DH_AA_M" "$DH_AA_G" << 'EOF_QML_PATCH' >/dev/null 2>&1 || true
import os, sys
src, dst, m_str, g_str = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
s = open(src, "rb").read().decode("utf-8")

helper = """    property int dhSavedMedia: %s
    property int dhSavedGuidance: %s
    property bool dhUserChanging: false

    function dhApplySavedVol()
    {
        var mi = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_MEDIA);
        var gi = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_GUIDANCE);
        if (mi >= 0) list_model.set(mi, {"scrollValue": dhSavedMedia});
        if (gi >= 0) list_model.set(gi, {"scrollValue": dhSavedGuidance});
    }

    onVisibleChanged:""" % (m_str, g_str)

s2 = s.replace("    onVisibleChanged:", helper, 1)

s2 = s2.replace(
    "        listOfSettings.positionViewAtBeginning()\n    }",
    "        listOfSettings.positionViewAtBeginning()\n        dhApplySavedVol()\n    }",
    3
)

s2 = s2.replace(
    "                scrollValue: SettingsStorage.volumeAndroidAutoMedia,",
    "                scrollValue: dhSavedMedia,",
    1
)

s2 = s2.replace(
    "                scrollValue: SettingsStorage.volumeAndroidAutoGuidance,",
    "                scrollValue: dhSavedGuidance,",
    1
)

s2 = s2.replace(
    'EngineListener.printLogMessage("[Sound_VolumeSettings][AndroidAuto] resetVolumeAndroidAuto()")',
    'dhUserChanging = true;\n        dhSavedMedia = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        dhSavedGuidance = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        EngineListener.printLogMessage("[Sound_VolumeSettings][AndroidAuto] resetVolumeAndroidAuto()")',
    1
)

s2 = s2.replace(
    "            activeAndroidAutoResetButton()",
    "            dhApplySavedVol();\n            dhUserChanging = false;\n            activeAndroidAutoResetButton()",
    1
)

s2 = s2.replace(
    '        EngineListener.printLogMessage("Set List Model Scroll Value ---> nIndex=" + nIndex + ", nScrollValue=" + nScrollValue);',
    '        dhUserChanging = true;\n        EngineListener.printLogMessage("Set List Model Scroll Value ---> nIndex=" + nIndex + ", nScrollValue=" + nScrollValue);',
    1
)

s2 = s2.replace(
    "\t\t\tSettingsStorage.setVolumeAndroidAutoMedia(nScrollValue);",
    "\t\t\tdhSavedMedia = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAndroidAutoMedia(nScrollValue);",
    1
)

s2 = s2.replace(
    "\t\t\tSettingsStorage.setVolumeAndroidAutoGuidance(nScrollValue);",
    "\t\t\tdhSavedGuidance = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAndroidAutoGuidance(nScrollValue);",
    1
)

s2 = s2.replace(
    'EngineListener.printLogMessage("Set List Model Scroll Value ---> END");',
    'dhUserChanging = false;\n        EngineListener.printLogMessage("Set List Model Scroll Value ---> END");',
    1
)

s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_MEDIA), {"scrollValue" : SettingsStorage.volumeAndroidAutoMedia});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_MEDIA), {"scrollValue" : dhSavedMedia}); else dhApplySavedVol();',
    1
)

s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_GUIDANCE), {"scrollValue" : SettingsStorage.volumeAndroidAutoGuidance});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_ANDROID_AUTO_GUIDANCE), {"scrollValue" : dhSavedGuidance}); else dhApplySavedVol();',
    1
)

if "dhApplySavedVol" in s2:
    f = open(dst + ".tmp", "wb")
    f.write(s2.encode("utf-8"))
    f.close()
    os.chmod(dst + ".tmp", 420)
    os.rename(dst + ".tmp", dst)
EOF_QML_PATCH
        klog "Patched AndroidAuto volume QML (MEDIA=$DH_AA_M GUIDANCE=$DH_AA_G)"
    fi
fi

DH_CP_A=10
DH_CP_N=10
DH_CP_V=10
DH_CP_P=10
DH_CP_R=10
_ca=$(sed -n 's/^CP_AUDIO=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
_cn=$(sed -n 's/^CP_NAVI=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
_cv=$(sed -n 's/^CP_VOICE=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
_cp=$(sed -n 's/^CP_PHONE=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
_cr=$(sed -n 's/^CP_RING=\([0-9][0-9]*\)$/\1/p' "$OV/aa_vol.conf" 2>/dev/null | head -n 1)
[ -n "$_ca" ] && [ "$_ca" -le 45 ] 2>/dev/null && DH_CP_A="$_ca"
[ -n "$_cn" ] && [ "$_cn" -le 45 ] 2>/dev/null && DH_CP_N="$_cn"
[ -n "$_cv" ] && [ "$_cv" -le 45 ] 2>/dev/null && DH_CP_V="$_cv"
[ -n "$_cp" ] && [ "$_cp" -le 45 ] 2>/dev/null && DH_CP_P="$_cp"
[ -n "$_cr" ] && [ "$_cr" -le 45 ] 2>/dev/null && DH_CP_R="$_cr"

CP_QML="$OV/app/share/AppSettings/qml/DHAVN_AppSettings_Sound_VolumeSettings_AppleCarPlay.qml"
if [ -f "$CP_QML" ] && command -v python >/dev/null 2>&1; then
    if [ ! -f "${CP_QML}.orig" ]; then
        cp -pf "$CP_QML" "${CP_QML}.orig" 2>/dev/null || true
    fi
    if [ -f "${CP_QML}.orig" ]; then
        python - "${CP_QML}.orig" "$CP_QML" "$DH_CP_A" "$DH_CP_N" "$DH_CP_V" "$DH_CP_P" "$DH_CP_R" << 'EOF_CP_QML_PATCH' >/dev/null 2>&1 || true
import os, sys
src, dst, a_s, n_s, v_s, p_s, r_s = sys.argv[1:8]
s = open(src, "rb").read().decode("utf-8")

helper = """    property int dhCpAudio: %s
    property int dhCpNavi: %s
    property int dhCpVoice: %s
    property int dhCpPhone: %s
    property int dhCpRing: %s
    property bool dhUserChanging: false

    function dhApplySavedVol()
    {
        var ia = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_AUDIO);
        var inav = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_NAVIGATION);
        var iv = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_VOICE);
        var ip = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_PHONE);
        var ir = getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_RINGTONE);
        if (ia >= 0) list_model.set(ia, {"scrollValue": dhCpAudio});
        if (inav >= 0) list_model.set(inav, {"scrollValue": dhCpNavi});
        if (iv >= 0) list_model.set(iv, {"scrollValue": dhCpVoice});
        if (ip >= 0) list_model.set(ip, {"scrollValue": dhCpPhone});
        if (ir >= 0) list_model.set(ir, {"scrollValue": dhCpRing});
    }

    onVisibleChanged:""" % (a_s, n_s, v_s, p_s, r_s)

s2 = s.replace("    onVisibleChanged:", helper, 1)

s2 = s2.replace(
    "        listOfSettings.positionViewAtBeginning()\n    }",
    "        listOfSettings.positionViewAtBeginning()\n        dhApplySavedVol()\n    }",
    3
)

s2 = s2.replace("                scrollValue: SettingsStorage.volumeAppleCarplayAudio,", "                scrollValue: dhCpAudio,", 1)
s2 = s2.replace("                scrollValue: SettingsStorage.volumeAppleCarplayNavigation,", "                scrollValue: dhCpNavi,", 1)
s2 = s2.replace("                scrollValue: SettingsStorage.volumeAppleCarplayVoice,", "                scrollValue: dhCpVoice,", 1)
s2 = s2.replace("                scrollValue: SettingsStorage.volumeAppleCarplayPhone,", "                scrollValue: dhCpPhone,", 1)
s2 = s2.replace("                scrollValue: SettingsStorage.volumeAppleCarplayRingtone,", "                scrollValue: dhCpRing,", 1)

s2 = s2.replace(
    'EngineListener.printLogMessage("[Sound_VolumeSettings][AppleCarPlay] resetVolumeAppleCarplay()")',
    'dhUserChanging = true;\n        dhCpAudio = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        dhCpNavi = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        dhCpVoice = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        dhCpPhone = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        dhCpRing = HD.const_APP_SETTINGS_DEFAULT_SOUND_VOLUME_10;\n        EngineListener.printLogMessage("[Sound_VolumeSettings][AppleCarPlay] resetVolumeAppleCarplay()")',
    1
)

s2 = s2.replace(
    "\t\t\tactiveAppleCarplayResetButton()",
    "\t\t\tdhApplySavedVol();\n\t\t\tdhUserChanging = false;\n\t\t\tactiveAppleCarplayResetButton()",
    1
)

s2 = s2.replace(
    '        EngineListener.printLogMessage("Set List Model Scroll Value ---> nIndex=" + nIndex + ", nScrollValue=" + nScrollValue);',
    '        dhUserChanging = true;\n        EngineListener.printLogMessage("Set List Model Scroll Value ---> nIndex=" + nIndex + ", nScrollValue=" + nScrollValue);',
    1
)

s2 = s2.replace("\t\t\tSettingsStorage.setVolumeAppleCarplayAudio(nScrollValue);", "\t\t\tdhCpAudio = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAppleCarplayAudio(nScrollValue);", 1)
s2 = s2.replace("\t\t\tSettingsStorage.setVolumeAppleCarplayNavigation(nScrollValue);", "\t\t\tdhCpNavi = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAppleCarplayNavigation(nScrollValue);", 1)
s2 = s2.replace("\t\t\tSettingsStorage.setVolumeAppleCarplayVoice(nScrollValue);", "\t\t\tdhCpVoice = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAppleCarplayVoice(nScrollValue);", 1)
s2 = s2.replace("\t\t\tSettingsStorage.setVolumeAppleCarplayPhone(nScrollValue);", "\t\t\tdhCpPhone = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAppleCarplayPhone(nScrollValue);", 1)
s2 = s2.replace("\t\t\tSettingsStorage.setVolumeAppleCarplayRingtone(nScrollValue);", "\t\t\tdhCpRing = nScrollValue;\n\t\t\tSettingsStorage.setVolumeAppleCarplayRingtone(nScrollValue);", 1)

s2 = s2.replace(
    'EngineListener.printLogMessage("Set List Model Scroll Value ---> END");',
    'dhUserChanging = false;\n        EngineListener.printLogMessage("Set List Model Scroll Value ---> END");',
    1
)

s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_AUDIO), {"scrollValue" : SettingsStorage.volumeAppleCarplayAudio});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_AUDIO), {"scrollValue" : dhCpAudio}); else dhApplySavedVol();',
    1
)
s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_NAVIGATION), {"scrollValue" : SettingsStorage.volumeAppleCarplayNavigation});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_NAVIGATION), {"scrollValue" : dhCpNavi}); else dhApplySavedVol();',
    1
)
s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_VOICE), {"scrollValue" : SettingsStorage.volumeAppleCarplayVoice});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_VOICE), {"scrollValue" : dhCpVoice}); else dhApplySavedVol();',
    1
)
s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_PHONE), {"scrollValue" : SettingsStorage.volumeAppleCarplayPhone});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_PHONE), {"scrollValue" : dhCpPhone}); else dhApplySavedVol();',
    1
)
s2 = s2.replace(
    '            list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_RINGTONE), {"scrollValue" : SettingsStorage.volumeAppleCarplayRingtone});',
    '            if (dhUserChanging) list_model.set(getItemIndex(APP.const_APP_SETTINGS_SOUND_VOLUME_SETTINGS_APPLE_CARPLAY_RINGTONE), {"scrollValue" : dhCpRing}); else dhApplySavedVol();',
    1
)

if "dhApplySavedVol" in s2:
    f = open(dst + ".tmp", "wb")
    f.write(s2.encode("utf-8"))
    f.close()
    os.chmod(dst + ".tmp", 420)
    os.rename(dst + ".tmp", dst)
EOF_CP_QML_PATCH
        klog "Patched AppleCarPlay volume QML (A=$DH_CP_A N=$DH_CP_N V=$DH_CP_V P=$DH_CP_P R=$DH_CP_R)"
    fi
fi

# 7. Launch completely detached post-boot helper
if [ -x "$OV/post_boot.sh" ]; then
    if command -v setsid >/dev/null 2>&1; then
        setsid /bin/sh "$OV/post_boot.sh" </dev/null >/dev/null 2>&1 &
    else
        /bin/sh "$OV/post_boot.sh" </dev/null >/dev/null 2>&1 &
    fi
fi

klog "Overlay v1.1 mounted cleanly (attempt $FAIL_CNT); handing off to uxlaunch."
exit 0
