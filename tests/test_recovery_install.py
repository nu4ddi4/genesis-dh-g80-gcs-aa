"""Run installer preflight and first staging operation only, with synthetic SD files."""
import hashlib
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
        self.rc = self.root / "rc.sysinit"
        self.stock = "#!/bin/sh\necho stock\n"
        self.rc.write_text(self.stock)
        self.backup = self.root / "rc.sysinit.dh_orig"
        target = self.root / "candidate"
        target.mkdir()
        (target / ".recovery.md5").write_text("fixture\n")
        self.ready = target / ".ready_v1"
        data = INSTALL.read_text()
        helpers = data[data.index("verify_md5()"):data.index("FAIL=0")]
        stage = data[data.index("stage_or_fail()"):data.index("stage_or_fail cp -a /app/.")]
        block = data[data.index("# Step 5:"):]
        block = block.replace('RC="/etc/rc.d/rc.sysinit"', 'RC="$PWD/rc.sysinit"')
        block = block.replace("/tmp/rc.sysinit.recovery", "./rc.sysinit.recovery")
        self.script = """
OUTBASE=$1
OV=$PWD/overlay
RECLAIM_KB=0
REC=$PWD/recovery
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
        (self.root / "recovery/boot_recovery.sh").chmod(0o644)
        self.assertNotEqual(self.provision().returncode, 0)
        self.assertFalse(self.ready.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
