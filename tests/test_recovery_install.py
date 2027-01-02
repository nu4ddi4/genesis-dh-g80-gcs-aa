"""Run installer preflight and first staging operation only, with synthetic SD files."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

INSTALL = Path(__file__).resolve().parents[1] / "installer/install_gcs_v1.sh"


class Install(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ov = self.root / "dh_gcs_v1"
        self.old = self.root / "dh_gcs_v1_old"
        self.sd = self.root / "sd"
        for directory in (self.ov, self.old, self.sd):
            directory.mkdir()
        (self.old / "backup").write_text("known")
        (self.ov / "active").write_text("active")
        manifest = hashlib.md5(b"active").hexdigest() + "  active\n"
        (self.ov / ".recovery.md5").write_text(manifest)
        for marker in (".ready_v1", ".healthy_v1"):
            (self.ov / marker).write_text("active " + hashlib.md5(manifest.encode()).hexdigest() + "\n")
        (self.ov / ".boot_fail_count").write_text("0\n")
        data = INSTALL.read_text()
        block = data[data.index("# Step 0:"):data.index("stage_or_fail cp -a /app/.")]
        block = block.replace("/usr_data", "$PWD").replace("/proc/mounts", "mounts")
        block = block.replace("/home/meego/myip.sh", "myip.sh")
        (self.root / "mounts").write_text(f"dev {self.root} ext4 rw 0 0\n")
        files = re.findall(r'^verify_md5 "\$OUTBASE/([^"]+)"', block, re.M)
        self.assertEqual(len(files), 23)
        for name in files:
            (self.sd / name).write_bytes(b"fixture")
        digest = hashlib.md5(b"fixture").hexdigest()
        self.script = """
OUTBASE=$PWD/sd
df() { printf 'header\\ndev 2000000 0 %s 0%% %s\\n' "$FREE" "$PWD"; }
sync() { :; }
log() { echo "$1"; }
""" + re.sub(
            r'^(verify_md5 "\$OUTBASE/[^"]+") "[^"]+"', rf'\1 "{digest}"', block, flags=re.M
        ) + """
# Simulate an SD read failure after initial integrity checks.
tar() { return 1; }
stage_or_fail tar -xmf "$OUTBASE/g80_overlay.tar" -C "$TARGET/g80_src"
"""

    def reject(self, reason, free="1200000"):
        result = subprocess.run(["dash", "-c", 'FREE=$1\n' + self.script, "test", free],
                                cwd=self.root, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 1, result)
        self.assertIn(reason, result.stdout)
        self.assertEqual((self.ov / "active").read_text(), "active")
        self.assertEqual((self.old / "backup").read_text(), "known")
        self.assertFalse((self.root / "dh_gcs_v1_new/.ready_v1").exists())

    def test_low_space(self):
        self.reject("insufficient free space", "786432")

    def test_unreadable_space(self):
        self.reject("could not verify free space", "?")

    def test_missing_sd_file(self):
        (self.sd / "boot_hook_v1.sh").unlink()
        self.reject("FAIL MISSING")

    def test_corrupt_sd_file(self):
        (self.sd / "recovery_guard_v1.sh").write_bytes(b"bad")
        self.reject("FAIL MD5 MISMATCH")

    def test_sd_read_failure_after_verification(self):
        self.reject("staging command failed: tar")

    def test_changed_manifest_cannot_authorize_backup_deletion(self):
        with (self.ov / ".recovery.md5").open("a") as out:
            out.write("# changed\n")
        self.reject("cannot reclaim")

    def test_unhealthy_active_cannot_authorize_backup_deletion(self):
        (self.ov / ".boot_fail_count").write_text("1\n")
        self.reject("cannot reclaim")

    def test_missing_data_mount(self):
        (self.root / "mounts").write_text("")
        self.reject("not mounted")



class Startup(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rc = self.root / "etc/rc.d/rc.sysinit"
        self.rec = self.root / "usr_data/dh_gcs_recovery"
        self.sd = self.root / "navi"
        self.rc.parent.mkdir(parents=True)
        self.sd.mkdir()
        self.stock = "#!/bin/sh\necho stock\n"
        self.rc.write_text(self.stock)
        self.backup = self.rc.with_name("rc.sysinit.dh_orig")
        target = self.root / "candidate"
        target.mkdir()
        (target / ".recovery.md5").write_text("fixture\n")
        self.ready = target / ".ready_v1"
        data = INSTALL.read_text()
        helpers = data[data.index("verify_md5()"):data.index("FAIL=0")]
        stage = data[data.index("stage_or_fail()"):data.index("stage_or_fail cp -a /app/.")]
        block = data[data.index("# Step 5:"):]
        block = block.replace('RC="/etc/rc.d/rc.sysinit"', 'RC="$PWD/etc/rc.d/rc.sysinit"')
        block = block.replace("/tmp/rc.sysinit.recovery", "./rc.sysinit.recovery")
        self.script = """
OUTBASE=$1
OV=$PWD/overlay
RECLAIM_KB=0
REC=$PWD/usr_data/dh_gcs_recovery
TARGET=$PWD/candidate
mount() { :; }
sync() { :; }
log() { echo "$1"; }
""" + re.search(r'^MD5_RECOVERY_GUARD_SH=.*$', data, re.M)[0] + "\n" + helpers + stage + block

    def provision(self):
        return subprocess.run(["dash", "-c", self.script, "test", str(INSTALL.parent)],
                              cwd=self.root, text=True, capture_output=True, timeout=10)

    def test_factory_backup_and_repeat_install(self):
        for _ in range(2):
            result = self.provision()
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual(self.backup.read_text(), self.stock)
            self.assertEqual(self.rc.read_text().count("boot_recovery.sh ]"), 1)
            self.assertTrue(self.ready.is_file())
            self.ready.unlink()

    def test_competing_hook_with_existing_guard(self):
        self.assertEqual(self.provision().returncode, 0)
        self.ready.unlink()
        self.rc.write_text(self.rc.read_text() + "/usr_data/dh_proj_overlay/run.sh\n")
        self.assertNotEqual(self.provision().returncode, 0)
        self.assertFalse(self.ready.exists())
        self.assertEqual(self.backup.read_text(), self.stock)

    def test_nonexecutable_guard_not_armed(self):
        self.assertEqual(self.provision().returncode, 0)
        self.ready.unlink()
        (self.rec / "boot_recovery.sh").chmod(0o644)
        self.assertNotEqual(self.provision().returncode, 0)
        self.assertFalse(self.ready.exists())

    def uninstall(self):
        (self.sd / "UNINSTALL_GCS").touch()
        result = subprocess.run(["dash", str(INSTALL.with_name("recovery_guard_v1.sh")),
                                 "--test-root", str(self.root)], capture_output=True, text=True, timeout=15)
        (self.sd / "UNINSTALL_GCS").unlink()
        self.assertEqual(result.returncode, 0, result)
        self.assertIn("factory rc.sysinit restored and verified", result.stderr)
        self.assertEqual(self.rc.read_text(), self.stock)

    def restored_fixture(self):
        self.assertEqual(self.provision().returncode, 0)
        self.ready.unlink()
        self.uninstall()
        return self.rc.with_name("rc.sysinit.dh_pre_uninstall")

    def test_install_uninstall_reinstall_uninstall_retains_both_inodes(self):
        saved = self.restored_fixture()
        first_inode = saved.stat().st_ino
        first_bytes = saved.read_bytes()
        pin = self.rec / "rc.sysinit.orig.md5"
        verified_pin = pin.read_bytes()
        pin_stat = pin.stat().st_ino
        result = self.provision()
        self.assertEqual(result.returncode, 0, result)
        self.assertTrue(self.ready.exists())
        self.assertFalse(saved.exists())
        archives = list(self.rc.parent.glob("rc.sysinit.dh_pre_uninstall.archive.*"))
        self.assertEqual(len(archives), 1)
        archive = archives[0] / "rc.sysinit"
        self.assertEqual(archive.read_bytes(), first_bytes)
        self.assertEqual(archive.stat().st_ino, first_inode)
        self.assertEqual(pin.read_bytes(), verified_pin)
        self.assertEqual(pin.stat().st_ino, pin_stat)
        new_inode = self.rc.stat().st_ino
        self.assertNotEqual(new_inode, first_inode)
        self.uninstall()
        self.assertEqual(saved.stat().st_ino, new_inode)
        self.assertEqual(archive.stat().st_ino, first_inode)
        self.assertEqual(self.backup.read_text(), self.stock)

    def test_restored_backup_tamper_or_stale_receipt_rejected(self):
        saved = self.restored_fixture()
        self.backup.write_text("#!/bin/sh\n# foreign\n")
        result = self.provision()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.ready.exists())
        self.assertEqual(self.rc.read_text(), self.stock)
        self.assertTrue(saved.exists())
        self.backup.write_text(self.stock)
        (self.rec / "last_result").unlink()
        self.assertNotEqual(self.provision().returncode, 0)
        self.assertFalse(self.ready.exists())
        self.assertTrue(saved.exists())

    def test_unverified_previous_link_preserves_evidence(self):
        saved = self.restored_fixture()
        saved.unlink()
        saved.write_text("unknown evidence")
        result = self.provision()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.ready.exists())
        self.assertEqual(saved.read_text(), "unknown evidence")
        self.assertEqual(self.rc.read_text(), self.stock)

    def test_cut_after_archive_before_hook_allows_safe_retry(self):
        saved = self.restored_fixture()
        archive = self.rc.parent / "rc.sysinit.dh_pre_uninstall.archive.fixture"
        archive.mkdir()
        saved.rename(archive / "rc.sysinit")
        result = self.provision()
        self.assertEqual(result.returncode, 0, result)
        self.assertTrue((archive/"rc.sysinit").is_file())
        self.assertTrue(self.ready.exists())


class DpiReinstall(unittest.TestCase):
    def test_explicit_default_overrides_old_240(self):
        data = INSTALL.read_text()
        copy = data[data.index("for cfg in aa_vol.conf aa_dpi.conf; do"):data.index("# Step 2e:")]
        dpi = data[data.index('for dpif in "$OUTBASE/AA_DPI.txt"'):]
        dpi = dpi[:dpi.index("\ndone")+5]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ov, candidate, sd = (root/n for n in ("old", "new", "sd"))
            for folder in (ov, candidate, sd):
                folder.mkdir()
            (ov/"aa_dpi.conf").write_text("240\n")
            (sd/"AA_DPI.txt").write_text("190\n")
            script = 'OV=$1\nTARGET=$2\nOUTBASE=$3\nstage_or_fail(){ "$@" || exit 1; }\nlog(){ :; }\n'+copy+dpi
            result = subprocess.run(["dash","-c",script,"fixture",str(ov),str(candidate),str(sd)],
                                    capture_output=True,text=True,timeout=5)
            self.assertEqual(result.returncode, 0, result)
            self.assertEqual((candidate/"aa_dpi.conf").read_text(), "190\n")
            self.assertEqual((ov/"aa_dpi.conf").read_text(), "240\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
