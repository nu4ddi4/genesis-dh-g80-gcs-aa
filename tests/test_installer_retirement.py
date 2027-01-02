#!/usr/bin/env python3
"""Run real retirement helpers against synthetic files; never mount a device."""
from pathlib import Path
import hashlib
import subprocess
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1] / "installer"
ENTRY = (BASE / "AppUpgrade").read_text()
INSTALL = (BASE / "install_gcs_v1.sh").read_text()


class Retirement(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.sd = self.root / "map card"
        self.sd.mkdir()
        (self.sd / "DATA").mkdir()
        self.logs = self.sd / "proj_logs"
        self.logs.mkdir()
        (self.sd / "AppUpgrade").write_bytes(b"entry")
        (self.sd / "INSTALL_GCS_V1").write_bytes(b"marker")
        for name in ("DISABLE_GCS", "UNINSTALL_GCS", "RESET_GCS_WATCHDOG", "GCS_DIAG"):
            (self.sd / name).write_bytes(b"untouched")
        (self.logs / "install_v1_console.log").write_text(
            "STAGING_VERIFIED=1\nSTAGING_APPUPGRADE_MD5=" + hashlib.md5(b"entry").hexdigest() + "\n")
        self.mounts = self.root / "mounts"
        self.history = self.root / "history"
        self.mountpoint = str(self.sd).replace(" ", r"\040")
        self.mounts.write_text(f"fake {self.mountpoint} vfat ro,relatime 0 0\n")

    def run_fixture(self, mode="ok", initial="ro", rc=0):
        self.mounts.write_text(f"fake {self.mountpoint} vfat {initial},relatime 0 0\n")
        helpers = ENTRY[ENTRY.index("sd_mount_mode() {"):ENTRY.index("entry_cleanup() {")].replace("/proc/mounts", '"$MOUNTS"')
        retirement = ENTRY[ENTRY.index("retire_one_trigger() {"):ENTRY.index("# Hold AppUpgrade")]
        script = """
OUTBASE=$1
LOGDIR=$2
RUNNER_LOG="$LOGDIR/install_v1_console.log"
MOUNTS=$3
HISTORY=$4
MOUNTPOINT=$5
MODE=$6
RUN_RC=$7
SD_RESTORE_RO=0
sync() { printf 'sync\\n' >> "$HISTORY"; }
mount() {
    for arg in "$@"; do
        case "$arg" in remount,ro) newmode=ro;; remount,rw) newmode=rw;; esac
    done
    printf 'remount %s\\n' "$newmode" >> "$HISTORY"
    [ "$MODE" = restore_fail ] && [ "$newmode" = ro ] && return 1
    printf 'fake %s vfat %s,relatime 0 0\\n' "$MOUNTPOINT" "$newmode" > "$MOUNTS"
}
mv() {
    [ "$1" = -i ] || exit 99
    printf 'mv %s\\n' "${2##*/}" >> "$HISTORY"
    if [ "$MODE" = race ] && [ "${2##*/}" = AppUpgrade ]; then
        printf 'foreign' > "$3"
    fi
    if [ "$MODE" = second_fail ] && [ "${2##*/}" = INSTALL_GCS_V1 ]; then
        return 1
    fi
    command mv "$@"
}
""" + helpers + retirement + """
initial=$(sd_mount_mode) || exit 9
if [ "$initial" = ro ]; then
    SD_RESTORE_RO=1
    sd_remount rw || exit 8
fi
retire_rc=0
retire_install_triggers || retire_rc=$?
[ "$MODE" != removed ] || : > "$MOUNTS"
restore_rc=0
sd_restore_ro || restore_rc=$?
printf 'retire=%s restore=%s owned=%s\\n' "$retire_rc" "$restore_rc" "$SD_RESTORE_RO"
[ "$restore_rc" = 0 ] || exit 6
exit "$retire_rc"
"""
        # Only fixture paths and fake shell functions are used by these helpers.
        result = subprocess.run(["dash", "-c", script, "fixture", str(self.sd), str(self.logs),
                                 str(self.mounts), str(self.history), self.mountpoint, mode, str(rc)],
                                capture_output=True, text=True, timeout=5)
        for name in ("DISABLE_GCS", "UNINSTALL_GCS", "RESET_GCS_WATCHDOG", "GCS_DIAG"):
            self.assertEqual((self.sd / name).read_bytes(), b"untouched")
        return result, self.history.read_text().splitlines() if self.history.exists() else []

    def assert_canonical(self):
        self.assertEqual((self.sd / "AppUpgrade").read_bytes(), b"entry")
        self.assertEqual((self.sd / "INSTALL_GCS_V1").read_bytes(), b"marker")

    def assert_retired(self):
        self.assertFalse((self.sd / "AppUpgrade").exists())
        self.assertFalse((self.sd / "INSTALL_GCS_V1").exists())
        self.assertEqual((self.sd / "AppUpgrade.installed").read_bytes(), b"entry")
        self.assertEqual((self.sd / "INSTALL_GCS_V1.done").read_bytes(), b"marker")

    def test_success_original_ro(self):
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 0, result)
        self.assert_retired()
        self.assertEqual(history, ["remount rw", "mv AppUpgrade", "sync", "mv INSTALL_GCS_V1", "sync", "sync", "remount ro"])
        self.assertIn("vfat ro,", self.mounts.read_text())
        self.assertIn("owned=0", result.stdout)

    def test_success_original_rw_never_remounts(self):
        result, history = self.run_fixture(initial="rw")
        self.assertEqual(result.returncode, 0, result)
        self.assert_retired()
        self.assertEqual(history, ["mv AppUpgrade", "sync", "mv INSTALL_GCS_V1", "sync"])
        self.assertIn("vfat rw,", self.mounts.read_text())

    def test_failed_runner_even_with_receipt_preserves(self):
        result, history = self.run_fixture(rc=1)
        self.assertEqual(result.returncode, 1)
        self.assert_canonical()
        self.assertNotIn("mv AppUpgrade", history)
        self.assertIn("vfat ro,", self.mounts.read_text())

    def test_missing_receipt_preserves(self):
        (self.logs / "install_v1_console.log").write_text("not STAGING_VERIFIED=1\n")
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 1)
        self.assert_canonical()
        self.assertNotIn("mv AppUpgrade", history)

    def test_dedicated_sd_preserves_triggers(self):
        (self.sd / "DATA").rmdir()
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 0)
        self.assert_canonical()
        self.assertNotIn("mv AppUpgrade", history)
        self.assertIn("vfat ro,", self.mounts.read_text())

    def test_map_folder_also_retires(self):
        (self.sd / "DATA").rmdir()
        (self.sd / "MAP").mkdir()
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 0)
        self.assert_retired()

    def test_substituted_appupgrade_never_renamed(self):
        (self.sd / "AppUpgrade").write_bytes(b"stock ELF")
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.sd / "AppUpgrade").read_bytes(), b"stock ELF")
        self.assertEqual((self.sd / "INSTALL_GCS_V1").read_bytes(), b"marker")
        self.assertNotIn("mv AppUpgrade", history)

    def test_keep_installer_preserves(self):
        (self.sd / "KEEP_INSTALLER").touch()
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 0)
        self.assert_canonical()
        self.assertNotIn("mv AppUpgrade", history)

    def test_destination_collision_preserves_all(self):
        (self.sd / "INSTALL_GCS_V1.done").write_bytes(b"prior")
        result, history = self.run_fixture()
        self.assertEqual(result.returncode, 1)
        self.assert_canonical()
        self.assertEqual((self.sd / "INSTALL_GCS_V1.done").read_bytes(), b"prior")
        self.assertNotIn("mv AppUpgrade", history)

    def test_mv_i_skip_never_counts_as_retired(self):
        result, history = self.run_fixture(mode="race")
        self.assertEqual(result.returncode, 1)
        self.assert_canonical()
        self.assertEqual((self.sd / "AppUpgrade.installed").read_bytes(), b"foreign")
        self.assertNotIn("mv INSTALL_GCS_V1", history)

    def test_partial_second_rename_preserves_surviving_names(self):
        result, history = self.run_fixture(mode="second_fail")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.sd / "AppUpgrade").exists())
        self.assertEqual((self.sd / "AppUpgrade.installed").read_bytes(), b"entry")
        self.assertEqual((self.sd / "INSTALL_GCS_V1").read_bytes(), b"marker")
        self.assertFalse((self.sd / "INSTALL_GCS_V1.done").exists())
        self.assertIn("vfat ro,", self.mounts.read_text())

    def test_ro_restore_failure_is_not_reported_success(self):
        result, history = self.run_fixture(mode="restore_fail")
        self.assertEqual(result.returncode, 6)
        self.assert_retired()
        self.assertIn("owned=1", result.stdout)
        self.assertEqual(history.count("remount ro"), 2)

    def test_removed_mount_is_not_remounted_during_cleanup(self):
        result, history = self.run_fixture(mode="removed")
        self.assertEqual(result.returncode, 6)
        self.assert_retired()
        self.assertNotIn("remount ro", history)
        self.assertIn("owned=1", result.stdout)

    def test_invalid_mount_mode_does_not_remount(self):
        result, history = self.run_fixture(initial="unknown")
        self.assertEqual(result.returncode, 9)
        self.assert_canonical()
        self.assertEqual(history, [])


class InstallerReceipt(unittest.TestCase):
    def test_install_lock_collision_is_failure_and_keeps_lock(self):
        block = INSTALL[INSTALL.index('LOCK_DIR="/tmp/dh_gcs_v1_install.lock"'):INSTALL.index("# Lock acquired:")]
        with tempfile.TemporaryDirectory() as td:
            lock = Path(td) / "lock"
            lock.mkdir()
            block = block.replace("/tmp/dh_gcs_v1_install.lock", str(lock))
            result = subprocess.run(["dash", "-c", block], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(lock.is_dir())
            self.assertNotIn("STAGING_VERIFIED=1", result.stdout)

    def test_final_sync_failure_never_exits_success(self):
        block = INSTALL[INSTALL.rindex("sync || exit 1\n# Machine-readable"):]
        for failure in (1, 2, 0):
            script = """
count=0
fail=$1
sync() { count=$((count + 1)); [ "$count" != "$fail" ]; }
""" + block
            result = subprocess.run(["dash", "-c", script, "fixture", str(failure)], capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, 0 if failure == 0 else 1)
            self.assertEqual("STAGING_VERIFIED=1" in result.stdout, failure != 1)


if __name__ == "__main__":
    unittest.main()
