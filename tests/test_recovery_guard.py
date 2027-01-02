#!/usr/bin/env python3
"""Offline filesystem fault matrix. Never mounts, writes real rc.sysinit or runs a payload."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

GUARD = Path(__file__).resolve().parents[1] / "installer" / "recovery_guard_v1.sh"


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


class Guard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.ov = self.root / "usr_data/dh_gcs_v1"
        self.new = self.ov.with_name(self.ov.name + "_new")
        self.old = self.ov.with_name(self.ov.name + "_old")
        self.failed = self.ov.with_name(self.ov.name + "_failed")
        self.failed_stage = self.ov.with_name(self.ov.name + "_failed_stage")
        self.rec = self.ov.with_name("dh_gcs_recovery")
        self.sd = self.root / "navi"
        self.token = self.root / "tmp/dh_gcs_recovery_trial"
        self.rc = self.root / "etc/rc.d/rc.sysinit"
        self.backup = self.rc.with_name("rc.sysinit.dh_orig")
        for path in (self.rec, self.sd, self.token.parent, self.rc.parent):
            path.mkdir(parents=True, exist_ok=True)

    def generation(self, dst, name, counter="0"):
        dst.mkdir()
        for file in ("boot_hook.sh", "post_boot.sh"):
            path = dst / file
            path.write_text("#!/bin/sh\n# " + name + "\nexit 0\n")
            path.chmod(0o755)
        manifest = dst / ".recovery.md5"
        manifest.write_text("".join(f"{md5(dst / n)}  {n}\n" for n in ("boot_hook.sh", "post_boot.sh")))
        (dst / ".ready_v1").write_text(f"{name} {md5(manifest)}\n")
        (dst / ".boot_fail_count").write_text(counter + "\n")

    def boot(self, *args):
        return subprocess.run(
            ["/bin/dash", str(GUARD), "--test-root", str(self.root), *args],
            capture_output=True, text=True, timeout=45, check=False,
        )

    def assert_active(self, result, active=True):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual("ACTIVATE" in result.stdout, active, result.stderr)

    def name(self, dst):
        return (dst / ".ready_v1").read_text().split()[0]

    def journal(self, phase):
        (self.rec / "pending").write_text(phase + "\n")

    def test_bad_counter_never_activates(self):
        self.generation(self.ov, "current", "")
        self.assert_active(self.boot(), False)
        self.assertTrue((self.rec / "hold").exists())

    def test_invalid_trial_counter_blocks_swap(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate", "bad")
        self.assert_active(self.boot(), False)
        self.assertEqual(self.name(self.ov), "known")

    def test_limit_on_both_generations_stays_stock(self):
        self.generation(self.ov, "current", "3")
        self.generation(self.old, "previous", "3")
        self.assert_active(self.boot(), False)
        self.assert_active(self.boot(), False)

    def test_unwritable_health_record_retains_journal(self):
        self.generation(self.new, "first")
        self.assert_active(self.boot())
        (self.ov / ".healthy_v1").mkdir()
        self.assertNotEqual(self.boot("confirm").returncode, 0)
        self.assertTrue((self.rec / "pending").exists())
        self.assert_active(self.boot(), False)

    def test_disable_defers_pending_and_reset(self):
        self.generation(self.new, "first")
        self.assert_active(self.boot())
        disable = self.sd / "DISABLE_GCS.TXT"
        reset = self.sd / "RESET_GCS_WATCHDOG"
        disable.touch()
        reset.touch()
        self.assert_active(self.boot(), False)
        self.assertTrue(reset.exists() and (self.rec / "pending").exists())
        self.assertFalse(self.token.exists())

    def test_reset_does_not_repeat(self):
        self.generation(self.ov, "known", "3")
        marker = self.sd / "RESET_GCS_WATCHDOG.txt"
        marker.touch()
        self.assert_active(self.boot())
        (self.ov / ".boot_fail_count").write_text("3\n")
        self.assert_active(self.boot(), False)
        marker.touch()
        self.assert_active(self.boot())

    def test_success_keeps_prior_and_requires_confirmation(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.old), "known")
        self.assertEqual(self.name(self.ov), "candidate")
        self.assertTrue((self.rec / "pending").exists())
        self.assertEqual(self.boot("confirm").returncode, 0)
        self.assertFalse((self.rec / "pending").exists())
        self.assertTrue((self.ov / ".healthy_v1").is_file())
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.old), "known")

    def test_no_confirm_rolls_back_and_quarantines(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate")
        self.assert_active(self.boot())
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")
        self.assertEqual(self.name(self.failed), "candidate")
        self.assertFalse((self.rec / "pending").exists())
        self.assert_active(self.boot())

    def test_cut_before_first_rename(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate")
        self.journal("previous")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")
        self.assertEqual(self.name(self.failed_stage), "candidate")

    def test_cut_between_renames(self):
        self.generation(self.old, "known")
        self.generation(self.new, "candidate")
        self.journal("previous")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")
        self.assertEqual(self.name(self.failed_stage), "candidate")

    def test_cut_during_rollback_after_quarantine(self):
        self.generation(self.old, "known")
        self.generation(self.failed, "candidate")
        self.journal("previous")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")

    def test_cut_after_old_restored_before_journal_close(self):
        self.generation(self.ov, "known")
        self.generation(self.failed, "candidate")
        self.journal("previous")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")

    def test_power_cut_before_first_candidate_armed_stays_stock_without_latch(self):
        self.new.mkdir()
        self.assert_active(self.boot(), False)
        self.assertFalse((self.rec / "hold").exists())

    def test_reset_can_enable_verified_new_generation_without_current(self):
        self.generation(self.new, "first")
        (self.rec / "hold").write_text("previous interrupted setup\n")
        (self.sd / "RESET_GCS_WATCHDOG").touch()
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "first")

    def test_first_install_without_confirm_stays_stock(self):
        self.generation(self.new, "first")
        self.assert_active(self.boot())
        self.assert_active(self.boot(), False)
        self.assertTrue((self.rec / "hold").exists())
        self.assertEqual(self.name(self.failed), "first")
        self.assert_active(self.boot(), False)

    def test_bad_candidate_not_promoted(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "bad")
        (self.new / "boot_hook.sh").write_text("corrupted\n")
        self.assert_active(self.boot(), False)
        self.assertEqual(self.name(self.ov), "known")
        self.assertFalse(self.old.exists())

    def test_truncated_manifest_rejected(self):
        self.generation(self.ov, "known")
        (self.ov / ".recovery.md5").write_text(f"{md5(self.ov / 'boot_hook.sh')}  boot_hook.sh\n")
        self.assert_active(self.boot(), False)

    def test_corrupted_active_restores_verified_old(self):
        self.generation(self.ov, "bad")
        self.generation(self.old, "known")
        (self.ov / "boot_hook.sh").write_text("# corrupt\n")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")

    def test_watchdog_limit_restores_verified_old(self):
        self.generation(self.ov, "bad", "3")
        self.generation(self.old, "known")
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "known")

    def test_manual_disable_before_swap(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate")
        (self.sd / "DISABLE_GCS").touch()
        self.assert_active(self.boot(), False)
        self.assertEqual(self.name(self.ov), "known")
        self.assertEqual(self.name(self.new), "candidate")
        self.assertFalse(self.old.exists())

    def simulate_remount(self, writable_attempts):
        code = GUARD.read_text()
        helper = code[code.index("restore_root_ro()"):code.index("uninstall()")]
        self.assertIn("/proc/mounts", helper)
        # No mount command reaches the host. Simulate a successful command
        # with a still-writable root and check the kernel state independently.
        script = """
attempts=0
mount() {
    attempts=$((attempts+1))
    mode=rw
    if [ "$attempts" -gt "$limit" ]; then mode=ro; fi
    printf 'rootfs / rootfs rw 0 0\\n/dev/root / ext4 %s,noatime 0 0\\n' "$mode" > mounts
}
sleep() { :; }
log() { :; }
limit=$1
""" + helper.replace("/proc/mounts", "mounts") + """
restore_root_ro
rc=$?
echo "$attempts"
exit "$rc"
"""
        result = subprocess.run(["dash", "-c", script, "fixture", str(writable_attempts)],
                                cwd=self.root, capture_output=True, text=True, timeout=5)
        return result.returncode, int(result.stdout)

    def test_remount_retries_transient_writable_root(self):
        self.assertEqual(self.simulate_remount(1), (0, 2))

    def test_remount_persistent_failure_is_bounded(self):
        self.assertEqual(self.simulate_remount(99), (1, 4))

    def test_uninstall_bad_backup_preserves_all_state(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate")
        self.rc.write_text("#!/bin/sh\n# hook\n")
        self.backup.write_text("#!/bin/sh\nexit 0\n")
        (self.rec / "rc.sysinit.orig.md5").write_text("wrong\n")
        (self.sd / "UNINSTALL_GCS").touch()
        self.assert_active(self.boot(), False)
        self.assertIn("hook", self.rc.read_text())
        self.assertTrue(self.backup.exists() and self.ov.exists() and self.new.exists())

    def test_uninstall_preserves_conflicting_evidence(self):
        self.rc.write_text("#!/bin/sh\n# hook\n")
        self.backup.write_text("#!/bin/sh\nexit 0\n")
        (self.rec / "rc.sysinit.orig.md5").write_text(md5(self.backup) + "\n")
        saved = self.rc.with_name("rc.sysinit.dh_pre_uninstall")
        saved.write_text("other evidence")
        (self.sd / "UNINSTALL_GCS").touch()
        self.assert_active(self.boot(), False)
        self.assertEqual(saved.read_text(), "other evidence")
        self.assertIn("hook", self.rc.read_text())
        self.assertTrue((self.rec / "hold").exists())

    def test_uninstall_verified_before_success(self):
        self.generation(self.ov, "known")
        self.rc.write_text("#!/bin/sh\n# hook\n")
        self.backup.write_text("#!/bin/sh\nexit 0\n")
        (self.rec / "rc.sysinit.orig.md5").write_text(md5(self.backup) + "\n")
        (self.sd / "UNINSTALL_GCS").touch()
        with self.rc.open() as parent:
            self.assert_active(self.boot(), False)
            saved = self.rc.with_name("rc.sysinit.dh_pre_uninstall")
            self.assertEqual(saved.stat().st_ino, os.fstat(parent.fileno()).st_ino)
            self.assertIn("hook", saved.read_text())
        self.assertEqual(self.rc.read_bytes(), self.backup.read_bytes())
        self.assertIn("verified", (self.rec / "last_result").read_text())
        self.assertTrue(self.ov.exists())  # deliberately retained recovery evidence

    def test_invalid_journal_never_activates(self):
        self.generation(self.ov, "known")
        self.journal("garbage")
        self.assert_active(self.boot(), False)
        self.assertTrue((self.rec / "hold").exists())

    def test_reset_is_one_shot(self):
        self.generation(self.ov, "known", "3")
        (self.rec / "hold").write_text("old failure\n")
        (self.sd / "RESET_GCS_WATCHDOG").touch()
        self.assert_active(self.boot())
        self.assertFalse((self.sd / "RESET_GCS_WATCHDOG").exists())
        self.assertFalse((self.rec / "hold").exists())
        self.assertEqual((self.ov / ".boot_fail_count").read_text().strip(), "0")

    def test_untrusted_confirm_rejected(self):
        self.generation(self.ov, "known")
        self.journal("first")
        self.assertNotEqual(self.boot("confirm").returncode, 0)
        self.assertTrue((self.rec / "pending").exists())

    def test_existing_older_backup_refuses_ambiguous_swap(self):
        self.generation(self.ov, "active")
        self.generation(self.old, "rollback")
        self.generation(self.new, "candidate")
        self.assert_active(self.boot(), False)
        self.assertEqual(self.name(self.old), "rollback")
        self.assertEqual(self.name(self.ov), "active")


if __name__ == "__main__":
    unittest.main(verbosity=2)
