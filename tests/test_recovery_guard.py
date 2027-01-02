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


    def sd_fixture(self, map_card=True, keep=False, variants=False, stock=False):
        import re
        install = GUARD.with_name("install_gcs_v1.sh").read_text()
        names = re.findall(r'^verify_md5 "\$OUTBASE/([^"]+)"', install, re.M)
        self.assertEqual(len(names), 23)
        if map_card:
            (self.sd / "MAP").mkdir()
            (self.sd / "MAP" / "stock_map").write_bytes(b"map")
        (self.sd / ".ver").write_bytes(b"stock version")
        (self.sd / "HOW_TO_INSTALL.txt").write_bytes(b"unknown guide")
        for marker in ("DISABLE_GCS", "RESET_GCS_WATCHDOG", "GCS_DIAG"):
            (self.sd / marker).touch()
        if keep:
            (self.sd / "KEEP_INSTALLER").touch()
        lines = []
        for name in names:
            path = self.sd / name
            path.write_bytes(("verified fixture " + name).encode())
            lines.append(f"{md5(path)} {name}\n")
        entry = self.sd / ("AppUpgrade.installed" if variants else "AppUpgrade")
        entry.write_bytes(b"verified entry")
        lines.append(f"{md5(entry)} AppUpgrade\n")
        if stock:
            (self.sd / "AppUpgrade").write_bytes(b"\x7fELF stock")
        marker = self.sd / ("INSTALL_GCS_V1.done" if variants else "INSTALL_GCS_V1")
        marker.write_bytes(b"INSTALL_V1\n")
        lines.append(f"{md5(marker)} INSTALL_GCS_V1\n")
        script = self.sd / "install_gcs_v1.sh"
        script.write_bytes(b"verified script")
        lines.append(f"{md5(script)} install_gcs_v1.sh\n")
        (self.rec / "sd_artifacts.v1").write_text("".join(lines))
        self.rc.write_text("#!/bin/sh\n# hook\n")
        self.backup.write_text("#!/bin/sh\nexit 0\n")
        (self.rec / "rc.sysinit.orig.md5").write_text(md5(self.backup) + "\n")
        (self.sd / "UNINSTALL_GCS").touch()
        return names + [entry.name, marker.name, script.name]

    def sd_quarantine(self):
        dirs = list(self.sd.glob(".dh_gcs_uninstalled.*"))
        self.assertEqual(len(dirs), 1)
        return dirs[0]

    def test_uninstall_map_quarantines_verified_artifacts_only(self):
        names = self.sd_fixture(variants=True)
        originals = {n: (self.sd / n).read_bytes() for n in names}
        result = self.boot()
        self.assert_active(result, False)
        quarantine = self.sd_quarantine()
        for name, contents in originals.items():
            self.assertFalse((self.sd / name).exists(), name)
            self.assertEqual((quarantine / name).read_bytes(), contents)
        for name in (".ver", "MAP/stock_map", "HOW_TO_INSTALL.txt", "UNINSTALL_GCS", "DISABLE_GCS", "RESET_GCS_WATCHDOG", "GCS_DIAG"):
            self.assertTrue((self.sd / name).exists(), name)
        self.assertIn("cannot reconstruct original", result.stderr)
        self.assertIn("AppUpgrade absent", (self.rec / "sd_cleanup_result").read_text())

    def test_uninstall_recognized_optional_files_and_changed_config(self):
        self.sd_fixture(variants=True)
        guide = self.sd / "HOW_TO_INSTALL.txt"
        dpi = self.sd / "AA_DPI.txt"
        guide.write_bytes(b"verified package guide")
        dpi.write_bytes(b"190")
        with (self.rec / "sd_artifacts.v1").open("a") as out:
            out.write(f"{md5(guide)} HOW_TO_INSTALL.txt\n")
            out.write(f"{md5(dpi)} AA_DPI.txt\n")
        dpi.write_bytes(b"200")
        self.assert_active(self.boot(), False)
        self.assertFalse(guide.exists())
        self.assertEqual((self.sd_quarantine() / guide.name).read_bytes(), b"verified package guide")
        self.assertEqual(dpi.read_bytes(), b"200")

    def test_uninstall_dedicated_preserves_package(self):
        names = self.sd_fixture(map_card=False)
        self.assert_active(self.boot(), False)
        self.assertTrue(all((self.sd / n).exists() for n in names))
        self.assertFalse(list(self.sd.glob(".dh_gcs_uninstalled.*")))

    def test_uninstall_keep_preserves_map_package(self):
        names = self.sd_fixture(keep=True)
        self.assert_active(self.boot(), False)
        self.assertTrue(all((self.sd / n).exists() for n in names))
        self.assertFalse(list(self.sd.glob(".dh_gcs_uninstalled.*")))

    def test_uninstall_failed_internal_restore_never_touches_sd(self):
        names = self.sd_fixture()
        (self.rec / "rc.sysinit.orig.md5").write_text("bad\n")
        self.assert_active(self.boot(), False)
        self.assertTrue(all((self.sd / n).exists() for n in names))
        self.assertFalse(list(self.sd.glob(".dh_gcs_uninstalled.*")))

    def test_uninstall_core_mismatch_aborts_entire_cleanup(self):
        names = self.sd_fixture()
        (self.sd / names[0]).write_bytes(b"different package")
        self.assert_active(self.boot(), False)
        self.assertTrue(all((self.sd / n).exists() for n in names))
        self.assertFalse(list(self.sd.glob(".dh_gcs_uninstalled.*")))

    def test_uninstall_invalid_manifest_preserves_all(self):
        names = self.sd_fixture()
        with (self.rec / "sd_artifacts.v1").open("a") as out:
            out.write("0" * 32 + " ../stock_map\n")
        self.assert_active(self.boot(), False)
        self.assertTrue(all((self.sd / n).exists() for n in names))
        self.assertFalse(list(self.sd.glob(".dh_gcs_uninstalled.*")))

    def test_uninstall_active_stock_and_unknown_backup_preserved(self):
        self.sd_fixture(variants=True, stock=True)
        backup = self.sd / "AppUpgrade.stock.bak"
        backup.write_bytes(b"unknown backup")
        self.assert_active(self.boot(), False)
        self.assertEqual((self.sd / "AppUpgrade").read_bytes(), b"\x7fELF stock")
        self.assertEqual(backup.read_bytes(), b"unknown backup")
        self.assertTrue((self.sd_quarantine() / "AppUpgrade.installed").exists())
        self.assertIn("existing unverified AppUpgrade preserved", (self.rec / "sd_cleanup_result").read_text())

    def test_verified_stock_backup_restores_copy_without_overwriting(self):
        self.sd_fixture()
        backup = self.sd / "AppUpgrade.stock.bak"
        backup.write_bytes(b"synthetic known stock")
        # Replace only the expected stock digest in a TEST-ONLY guard copy.
        # No actual OEM artifacts are required or accessed.
        known = "ebe569cf954df306c37380ae8e7c1f79e64b9b2f67906abcd70519e878899246"
        simulated = self.root / "fixture-guard.sh"
        simulated.write_text(GUARD.read_text().replace(known, hashlib.sha256(backup.read_bytes()).hexdigest()))
        result = subprocess.run(["dash", str(simulated), "--test-root", str(self.root)], capture_output=True, text=True, timeout=20)
        self.assert_active(result, False)
        self.assertEqual((self.sd / "AppUpgrade").read_bytes(), backup.read_bytes())
        self.assertEqual((self.sd_quarantine() / "AppUpgrade").read_bytes(), b"verified entry")
        self.assertIn("known DH stock AppUpgrade present", (self.rec / "sd_cleanup_result").read_text())

    def test_verified_backup_never_overwrites_active_unknown(self):
        self.sd_fixture(variants=True, stock=True)
        backup = self.sd / "AppUpgrade.stock.bak"
        backup.write_bytes(b"synthetic known stock")
        known = "ebe569cf954df306c37380ae8e7c1f79e64b9b2f67906abcd70519e878899246"
        simulated = self.root / "fixture-guard.sh"
        simulated.write_text(GUARD.read_text().replace(known, hashlib.sha256(backup.read_bytes()).hexdigest()))
        result = subprocess.run(["dash", str(simulated), "--test-root", str(self.root)], capture_output=True, text=True, timeout=20)
        self.assert_active(result, False)
        self.assertEqual((self.sd / "AppUpgrade").read_bytes(), b"\x7fELF stock")
        self.assertEqual(backup.read_bytes(), b"synthetic known stock")
        self.assertTrue((self.sd_quarantine() / "AppUpgrade.installed").exists())

    def test_cleanup_mount_and_rollback_with_fake_mounts(self):
        self.sd_fixture()
        mounts = self.root / "mounts"
        mounts.write_text(f"fake {self.sd} vfat ro,relatime 0 0\n")
        history = self.root / "history"
        code = GUARD.read_text()
        helpers = code[code.index("sd_cleanup_manifest_valid()"):code.index("# A successful copy alone")].replace("/proc/mounts", '"$MOUNTS"')
        script = """
SD=$1
G=$2
MOUNTS=$3
HISTORY=$4
ROOT=
sync() { :; }
log() { printf '%s\\n' "$*"; }
durable() { printf '%s\\n' "$2" > "$1"; }
mount() {
    for arg in "$@"; do
        case "$arg" in remount,ro) newmode=ro;; remount,rw) newmode=rw;; esac
    done
    printf '%s\\n' "$newmode" >> "$HISTORY"
    printf 'fake %s vfat %s,relatime 0 0\\n' "$SD" "$newmode" > "$MOUNTS"
}
mv() {
    case "$2" in "$SD/g80_patch_v3.tar") return 1;; esac
    command mv "$@"
}
""" + helpers + "\ncleanup_sd_artifacts\n"
        result = subprocess.run(["dash", "-c", script, "fixture", str(self.sd), str(self.rec), str(mounts), str(history)], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 1, result)
        self.assertEqual(history.read_text().splitlines(), ["rw", "ro"])
        self.assertIn("vfat ro,", mounts.read_text())
        self.assertTrue((self.sd / "AppUpgrade").exists())
        self.assertTrue((self.sd / "g80_overlay.tar").exists())
        self.assertTrue((self.sd / "g80_patch_v3.tar").exists())
        self.assertIn("rollback", result.stdout)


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
