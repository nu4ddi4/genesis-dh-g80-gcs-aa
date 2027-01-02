#!/usr/bin/env python3
"""Exercise real shell helper excerpts with fake mount/clock commands, never real devices."""
from pathlib import Path
import subprocess
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1] / "installer"


class MountRollback(unittest.TestCase):
    def simulate(self, mode):
        code = (BASE / "boot_hook_v1.sh").read_text()
        helpers = code[code.index('MOUNTS=""'):code.index('mount_or_abort "$OV/app"')]
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            for f in ("src", "a", "b", "c"):
                (d / f).touch()
            script = (
                'cd "$1" || exit 9\nMODE=$2\n'
                + helpers
                + """
klog() { :; }
is_mounted() { grep -Fxq "$1" mounts 2>/dev/null; }
mount() {
    [ "$1" = --bind ] || exit 99
    printf 'mount %s\\n' "$3" >> history
    [ "$MODE" != ok ] && [ "$3" = c ] && return 1
    printf '%s\\n' "$3" >> mounts
}
umount() {
    printf 'umount %s\\n' "$1" >> history
    [ "$MODE" = busy ] && [ "$1" = b ] && return 1
    grep -Fvx "$1" mounts > mounts.new || :
    mv mounts.new mounts
}
[ "$MODE" = occupied ] && printf '%s\\n' b > mounts
mount_or_abort src a
mount_or_abort src b
mount_or_abort src c
printf 'done\\n' >> history
"""
            )
            r = subprocess.run(["/bin/dash", "-c", script, "fixture", td, mode],
                               capture_output=True, text=True, check=False)
            return r.returncode, (d / "history").read_text().splitlines(), (d / "mounts").read_text().splitlines()

    def test_success_commits_mounts(self):
        self.assertEqual(self.simulate("ok"), (0, ["mount a", "mount b", "mount c", "done"], ["a", "b", "c"]))

    def test_failure_unmounts_only_owned_mounts_in_reverse(self):
        self.assertEqual(self.simulate("fail"), (1, ["mount a", "mount b", "mount c", "umount b", "umount a"], []))

    def test_busy_unmount_signals_mixed_state_and_continues(self):
        self.assertEqual(self.simulate("busy"), (2, ["mount a", "mount b", "mount c", "umount b", "umount a"], ["b"]))

    def test_foreign_mount_is_not_unmounted(self):
        self.assertEqual(self.simulate("occupied"), (1, ["mount a", "umount a"], ["b"]))


class AppUpgradeWait(unittest.TestCase):
    def simulate(self, run_for, rc, restore_fail=False, retire_fail=False, sync_fail=False, receipt=True, banner_fail=False):
        data = (BASE / "AppUpgrade").read_text()
        block = data[data.index('# Hold AppUpgrade so stock AppSettings does not trigger premature reboot.'):]
        with tempfile.TemporaryDirectory() as td:
            script = """
MODE=install_v1
RUN_PID=123
RUN_FOR=$2
RETURN_RC=$3
LOGDIR=$1
RESTORE_FAIL=$4
RETIRE_FAIL=$5
SYNC_FAIL=$6
RUNNER_LOG="$LOGDIR/runner"
[ "$7" = 0 ] || printf '%s\\n' STAGING_VERIFIED=1 > "$RUNNER_LOG"
progress_write() { printf '%s\\n' "$1" > "$LOGDIR/progress"; [ "$8" = 0 ]; }
elapsed=0
kill() { [ "$elapsed" -lt "$RUN_FOR" ]; }
sleep() { elapsed=$((elapsed + $1)); printf '%s\\n' "$elapsed" > "$LOGDIR/elapsed"; }
wait() { return "$RETURN_RC"; }
sync() { printf 'sync\\n' >> "$LOGDIR/sync_calls"; [ "$SYNC_FAIL" = 1 ] && return 1; return 0; }
sd_restore_ro() { [ "$RESTORE_FAIL" = 1 ] && return 1; return 0; }
retire_install_triggers() { printf '%s\\n' "$RUN_RC" > "$LOGDIR/retire_called"; [ "$RETIRE_FAIL" = 1 ] && return 1; return 0; }
""" + block
            argv = ["fixture", td, str(run_for), str(rc), "1" if restore_fail else "0",
                    "1" if retire_fail else "0", "1" if sync_fail else "0",
                    "1" if receipt else "0", "1" if banner_fail else "0"]
            r = subprocess.run(["/bin/dash", "-c", script] + argv,
                               capture_output=True, text=True, check=False)
            d = Path(td)
            log = (d / "00_entry.log").read_text() if (d / "00_entry.log").exists() else ""
            syncs = (d / "sync_calls").read_text().splitlines() if (d / "sync_calls").exists() else []
            retire_rc = (d / "retire_called").read_text().strip() if (d / "retire_called").exists() else ""
            return {"rc": r.returncode, "elapsed": int((d / "elapsed").read_text()),
                    "log": log, "syncs": syncs, "retire_rc": retire_rc,
                    "progress": (d / "progress").read_text().strip()}

    def test_success_short_hold_60s_after_completion(self):
        out = self.simulate(150, 0)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 210))
        self.assertIn("=== install completed (elapsed=150s); holding 60s before exit ===", out["log"])
        self.assertNotIn("still active after 600s", out["log"])
        self.assertEqual(out["retire_rc"], "0")
        self.assertEqual(out["syncs"], ["sync"])
        self.assertTrue(out["progress"].endswith("|ok"))

    def test_failure_short_delay(self):
        out = self.simulate(150, 1)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 170))
        self.assertIn("=== install failed (rc=1); short 20s wait ===", out["log"])
        self.assertNotIn("install completed", out["log"])
        self.assertTrue(out["progress"].endswith("|fail"))

    def test_active_update_at_600_retains_protection_until_end(self):
        out = self.simulate(650, 0)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 710))
        self.assertIn("=== installer still active after 600s; holding for safe completion ===", out["log"])
        self.assertIn("=== install completed (elapsed=650s); holding 60s before exit ===", out["log"])

    def test_restore_failure_keeps_original_600s_budget(self):
        out = self.simulate(150, 0, restore_fail=True)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 600))
        self.assertNotIn("install completed", out["log"])
        self.assertTrue(out["progress"].endswith("|fail"))

    def test_retire_failure_keeps_original_600s_budget(self):
        out = self.simulate(150, 0, retire_fail=True)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 600))
        self.assertNotIn("install completed", out["log"])
        self.assertTrue(out["progress"].endswith("|fail"))

    def test_sync_failure_keeps_original_600s_budget(self):
        out = self.simulate(150, 0, sync_fail=True)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 600))
        self.assertNotIn("install completed", out["log"])
        self.assertTrue(out["progress"].endswith("|fail"))


    def test_missing_receipt_not_green(self):
        out = self.simulate(150, 0, receipt=False)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 210))
        self.assertTrue(out["progress"].endswith("|fail"))

    def test_failed_banner_does_not_change_install_hold(self):
        out = self.simulate(150, 0, banner_fail=True)
        self.assertEqual((out["rc"], out["elapsed"]), (0, 210))


class InstallerElapsed(unittest.TestCase):
    def run_tail(self, start_ts, end_ts):
        data = (BASE / "install_gcs_v1.sh").read_text()
        tail = data[data.index("printf '%s\\n' \"STAGING_VERIFIED=1\" || exit 1"):]
        with tempfile.TemporaryDirectory() as td:
            script = """
LOGDIR=$1
START_TS=$2
END_EPOCH=$3
SD_APPUPGRADE_MD5=
date() {
    if [ "$1" = "+%s" ]; then echo "$END_EPOCH"; else echo "Sat Jan  2 20:30:12 KST 2027"; fi
}
sync() { printf 'sync\\n' >> "$LOGDIR/sync_calls"; }
log() { printf '%s\\n' "$1" >> "$LOGDIR/install_v1_report.txt"; echo "$1"; }
""" + tail
            r = subprocess.run(["/bin/dash", "-c", script, "fixture", td, str(start_ts), str(end_ts)],
                               capture_output=True, text=True, check=False)
            d = Path(td)
            report = (d / "install_v1_report.txt").read_text() if (d / "install_v1_report.txt").exists() else ""
            syncs = (d / "sync_calls").read_text().splitlines() if (d / "sync_calls").exists() else []
            return r.returncode, r.stdout.splitlines(), report.splitlines(), syncs

    def test_end_line_reports_timestamp_and_elapsed_seconds(self):
        rc, stdout, report, syncs = self.run_tail(1000, 1066)
        self.assertEqual(rc, 0)
        self.assertIn("STAGING_VERIFIED=1", stdout)
        self.assertEqual(report[-1], "End: Sat Jan  2 20:30:12 KST 2027 (elapsed=66s)")
        self.assertEqual(syncs, ["sync"])

    def test_unavailable_epoch_falls_back_to_unknown(self):
        rc, stdout, report, syncs = self.run_tail(0, 0)
        self.assertEqual(rc, 0)
        self.assertEqual(report[-1], "End: Sat Jan  2 20:30:12 KST 2027 (elapsed=unknown)")
        self.assertEqual(syncs, ["sync"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
