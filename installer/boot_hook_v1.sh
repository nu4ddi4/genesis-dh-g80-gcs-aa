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

# Only the independent guard may select this generation. A legacy hook that
# still calls this file directly must leave the head unit stock.
[ "${GCS_RECOVERY_ACTIVE:-}" = 1 ] || exit 0

# Three-strike watchdog: malformed or unwritable state is NOT healthy.
FAIL_CNT=$(cat "$OV/.boot_fail_count" 2>/dev/null) || exit 1
case "$FAIL_CNT" in 0|1|2|3) ;; *) klog "Invalid watchdog state"; exit 1 ;; esac
if [ "$FAIL_CNT" -ge 3 ]; then
    klog "WATCHDOG TRIPPED ($FAIL_CNT consecutive boot failures); stock requested."
    exit 1
fi
FAIL_CNT=$((FAIL_CNT + 1))
printf '%s\n' "$FAIL_CNT" > "$OV/.boot_fail_count.tmp" && sync &&
    mv -f "$OV/.boot_fail_count.tmp" "$OV/.boot_fail_count" && sync || {
    klog "Cannot persist watchdog counter; stock requested."
    exit 1
}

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
    klog "Overlay incomplete or missing critical binaries; stock requested."
    exit 1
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

# 6. Mount as a single activation transaction. Never touch pre-existing
# mount points. On failure unwind only the mounts created in this boot.
MOUNTS=""
is_mounted() { awk -v p="$1" '$2 == p { found=1 } END { exit !found }' /proc/mounts; }
rollback_mounts() {
    unwind_failed=0
    for dst in $MOUNTS; do
        if ! umount "$dst" 2>/dev/null; then
            unwind_failed=1
            klog "FATAL: could not unwind $dst; next boot must use stock."
        fi
    done
    # Signal a possible mixed state after trying every owned mount.
    [ "$unwind_failed" = 0 ] || exit 2
}
mount_required() {
    src=$1 dst=$2
    if [ ! -e "$src" ] || [ ! -e "$dst" ] || is_mounted "$dst"; then
        klog "Required mount missing or already occupied: $dst"
        return 1
    fi
    if ! mount --bind "$src" "$dst" 2>/dev/null; then
        klog "Required mount failed: $dst"
        return 1
    fi
    MOUNTS="$dst $MOUNTS"
    is_mounted "$dst"
}
mount_or_abort() {
    mount_required "$1" "$2" || { rollback_mounts; exit 1; }
}

mount_or_abort "$OV/app" /app
mount_or_abort "$OV/usr_sbin/dhavn_wm" /usr/sbin/dhavn_wm
# Optional pairs remain optional on factory variants, but an attempted
# bind is never allowed to fail silently.
for dst in /usr/lib/alsa-lib /usr/lib/qt4/imports /usr/lib/libqmlstatusbarplugin.so; do
    case "$dst" in
        /usr/lib/alsa-lib) src="$OV/g80_src/alsa_lib/alsa-lib" ;;
        /usr/lib/qt4/imports) src="$OV/qt4_imports" ;;
        *) src="$OV/extra_libs/libqmlstatusbarplugin.so" ;;
    esac
    if [ -e "$dst" ]; then mount_or_abort "$src" "$dst"; fi
done
for ef in version.txt asound.conf nsswitch.conf .lge.upgrade.xml; do
    if [ -f "/etc/$ef" ]; then
        mount_or_abort "$OV/g80_src/etc/$ef" "/etc/$ef"
    fi
done
if [ -s "$OV/g80_src/etc/xorg.conf.gcs" ] && [ -s "$OV/g80_src/etc/xorg.conf.path" ]; then
    XORG_DST=$(cat "$OV/g80_src/etc/xorg.conf.path" 2>/dev/null)
    case "$XORG_DST" in
        /etc/X11/xorg.conf.d/xorg.conf|/etc/X11/xorg.conf)
            mount_or_abort "$OV/g80_src/etc/xorg.conf.gcs" "$XORG_DST" ;;
        *) klog "Unexpected Xorg path"; rollback_mounts; exit 1 ;;
    esac
fi
if [ ! -f "$OV/.ldcache_v1_ok" ] || [ ! -s "$OV/ld.so.cache" ]; then
    if ! ldconfig -f "$OV/ld.so.conf.ov" -C "$OV/ld.so.cache" 2>/dev/null ||
        [ ! -s "$OV/ld.so.cache" ] || ! printf '%s\n' ok > "$OV/.ldcache_v1_ok" || ! sync; then
        klog "Linker cache creation failed"; rollback_mounts; exit 1
    fi
fi
mount_or_abort "$OV/ld.so.cache" /etc/ld.so.cache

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
else
    klog "Post-boot helper missing"; rollback_mounts; exit 1
fi

klog "Overlay mounted (attempt $FAIL_CNT); handing off to uxlaunch."
exit 0
