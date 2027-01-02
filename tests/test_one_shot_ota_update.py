#!/usr/bin/env python3
"""One-shot DISABLE_GCS_ONCE flow tests using synthetic files; never mounts a device."""
import hashlib
import re
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "installer"
GUARD = BASE / "recovery_guard_v1.sh"
ENTRY = BASE / "AppUpgrade"
INSTALL = BASE / "install_gcs_v1.sh"
LEGACY_GUARD_MD5 = "760e26c420809f44e43de2681824e946"


def md5_bytes(data):
    return hashlib.md5(data).hexdigest()


def md5(path):
    return md5_bytes(path.read_bytes())


ENTRY_SRC = ENTRY.read_text()
INSTALL_SRC = INSTALL.read_text()
GUARD_PIN = re.search(r'^MD5_RECOVERY_GUARD_SH="([0-9a-f]{32})"$', ENTRY_SRC, re.M).group(1)
APP_HELPERS = ENTRY_SRC[ENTRY_SRC.index("# One-shot stock reboot support"):ENTRY_SRC.index("# Hold AppUpgrade so stock AppSettings does not trigger premature reboot.")]
APP_TAIL = ENTRY_SRC[ENTRY_SRC.index("# Hold AppUpgrade so stock AppSettings does not trigger premature reboot."):]
PROGRESS_SRC = ENTRY_SRC.split("<<'DH_PROGRESS_PY'\n", 1)[1].split("\nDH_PROGRESS_PY", 1)[0]
PROGRESS = {"__name__": "test_progress"}
exec(compile(PROGRESS_SRC, "install_progress.py", "exec"), PROGRESS)


class OneShotGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ov = self.root / "usr_data/dh_gcs_v1"
        self.new = self.ov.with_name(self.ov.name + "_new")
        self.old = self.ov.with_name(self.ov.name + "_old")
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

    def once_done(self):
        return sorted(self.sd.glob("DISABLE_GCS_ONCE*.done.*")) + sorted(self.sd.glob("disable_gcs_once*.done.*"))

    def test_one_shot_consumes_marker_and_next_boot_returns_to_g80(self):
        self.generation(self.ov, "current")
        (self.sd / "DISABLE_GCS_ONCE").touch()
        result = self.boot()
        self.assert_active(result, False)
        self.assertIn("one-shot stock boot (marker consumed)", result.stderr)
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        done = list(self.sd.glob("DISABLE_GCS_ONCE.done.*"))
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0].read_bytes(), b"")
        self.assertEqual(self.name(self.ov), "current")
        self.assert_active(self.boot())

    def test_one_shot_alias_is_consumed(self):
        self.generation(self.ov, "current")
        (self.sd / "DISABLE_GCS_ONCE.TXT").touch()
        result = self.boot()
        self.assert_active(result, False)
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE.TXT").exists())
        self.assertEqual(len(list(self.sd.glob("DISABLE_GCS_ONCE.TXT.done.*"))), 1)
        self.assert_active(self.boot())

    def test_one_shot_defers_pending_update_then_promotes_next_boot(self):
        self.generation(self.ov, "known")
        self.generation(self.new, "candidate")
        (self.sd / "DISABLE_GCS_ONCE").touch()
        self.assert_active(self.boot(), False)
        self.assertEqual(self.name(self.new), "candidate")
        self.assertEqual(self.name(self.ov), "known")
        self.assertFalse(self.old.exists())
        self.assertFalse((self.rec / "pending").exists())
        self.assert_active(self.boot())
        self.assertEqual(self.name(self.ov), "candidate")

    def test_persistent_disable_wins_and_once_stays_until_consumed(self):
        self.generation(self.ov, "current")
        (self.sd / "DISABLE_GCS").touch()
        (self.sd / "DISABLE_GCS_ONCE").touch()
        for _ in range(2):
            self.assert_active(self.boot(), False)
            self.assertTrue((self.sd / "DISABLE_GCS").exists())
            self.assertTrue((self.sd / "DISABLE_GCS_ONCE").exists())
            self.assertIn("manual stock boot (no changes)", self.boot().stderr)
        (self.sd / "DISABLE_GCS").unlink()
        self.assert_active(self.boot(), False)
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assert_active(self.boot())

    def test_uninstall_takes_priority_over_once_marker(self):
        self.generation(self.ov, "current")
        self.rc.write_text("#!/bin/sh\n# hook\n")
        self.backup.write_text("#!/bin/sh\nexit 0\n")
        (self.rec / "rc.sysinit.orig.md5").write_text("wrong\n")
        (self.sd / "UNINSTALL_GCS").touch()
        (self.sd / "DISABLE_GCS_ONCE").touch()
        self.assert_active(self.boot(), False)
        self.assertIn("hook", self.rc.read_text())
        self.assertTrue((self.rec / "hold").exists())
        self.assertTrue((self.sd / "UNINSTALL_GCS").exists())
        self.assertTrue((self.sd / "DISABLE_GCS_ONCE").exists())

    def test_retire_failure_is_logged_and_stays_safe_then_recovers(self):
        self.generation(self.ov, "current")
        (self.sd / "DISABLE_GCS_ONCE").touch()
        self.sd.chmod(0o555)
        self.addCleanup(lambda: self.sd.chmod(0o755))
        result = self.boot()
        self.assert_active(result, False)
        self.assertIn("could not be retired", result.stderr)
        self.assertFalse((self.rec / "hold").exists())
        self.assertTrue((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertEqual(self.name(self.ov), "current")
        self.sd.chmod(0o755)
        self.assert_active(self.boot(), False)
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assert_active(self.boot())

    def test_guard_advertises_one_shot_marker(self):
        self.assertIn("DISABLE_GCS_ONCE", GUARD.read_text())
        self.assertIn("retire_once()", GUARD.read_text())


class OneShotAppUpgrade(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sd = self.root / "sd"
        self.sd.mkdir()
        self.logs = self.sd / "proj_logs"
        self.logs.mkdir()
        self.guard = self.root / "guard.sh"
        self.guard.write_bytes(GUARD.read_bytes())
        self.guard.chmod(0o755)
        (self.sd / "AppUpgrade").write_bytes(b"entry")
        (self.sd / "INSTALL_GCS_V1").write_bytes(b"INSTALL_V1\n")

    def run_app(self, rc=10, receipt=True, guard="new", sd_mode="rw"):
        if guard == "new":
            guard_path = self.guard
        elif guard == "legacy":
            guard_path = self.root / "legacy_guard.sh"
            guard_path.write_text("#!/bin/sh\nlog() { :; }\nexit 0\n")
            guard_path.chmod(0o755)
        else:
            guard_path = self.root / "missing_guard.sh"
        (self.logs / "runner").write_text("NEEDS_STOCK_REBOOT=1\n" if receipt else "log\n")
        script = """MODE=install_v1
OUTBASE=$1
LOGDIR=$2
RUN_FOR=$3
RETURN_RC=$4
SD_MODE=$5
GUARD_ACTIVE=$6
RUNNER_LOG="$LOGDIR/runner"
RUN_PID=123
elapsed=0
MD5_RECOVERY_GUARD_SH="%s"
sync() { printf 'sync\\n' >> "$LOGDIR/sync_calls"; }
sd_mount_mode() { printf '%%s\\n' "$SD_MODE"; }
sd_restore_ro() { printf 'restore\\n' >> "$LOGDIR/restore_calls"; return 0; }
progress_write() { printf '%%s\\n' "$1" > "$LOGDIR/progress"; }
kill() { [ "$elapsed" -lt "$RUN_FOR" ]; }
sleep() { elapsed=$((elapsed + $1)); printf '%%s\\n' "$elapsed" > "$LOGDIR/elapsed"; }
wait() { return "$RETURN_RC"; }
retire_install_triggers() { printf 'called\\n' > "$LOGDIR/retire_called"; return 0; }
""" % GUARD_PIN + APP_HELPERS + "\n" + APP_TAIL
        argv = ["fixture", str(self.sd), str(self.logs), "0", str(rc), sd_mode, str(guard_path)]
        result = subprocess.run(["/bin/dash", "-c", script] + argv, capture_output=True, text=True, timeout=15)
        out = {
            "rc": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "elapsed": int((self.logs / "elapsed").read_text()) if (self.logs / "elapsed").exists() else 0,
            "progress": (self.logs / "progress").read_text().strip() if (self.logs / "progress").exists() else "",
            "log": (self.logs / "00_entry.log").read_text() if (self.logs / "00_entry.log").exists() else "",
            "retired": (self.logs / "retire_called").exists(),
            "restored": (self.logs / "restore_calls").exists(),
        }
        return out

    def assert_triggers_preserved(self):
        self.assertEqual((self.sd / "AppUpgrade").read_bytes(), b"entry")
        self.assertEqual((self.sd / "INSTALL_GCS_V1").read_bytes(), b"INSTALL_V1\n")

    def test_safe_conditions_create_once_marker_amber_banner_and_preserve_triggers(self):
        out = self.run_app()
        self.assertEqual(out["rc"], 0, out["stdout"] + out["stderr"])
        self.assertEqual((self.sd / "DISABLE_GCS_ONCE").read_bytes(), b"")
        self.assert_triggers_preserved()
        self.assertFalse(out["retired"])
        self.assertTrue(out["restored"])
        self.assertEqual(out["progress"], "100|REBOOT TO STOCK FIRST|Reboot once, then tap Update again|stock")
        self.assertEqual(PROGRESS["parse_status"](out["progress"].encode()),
                         (100, "REBOOT TO STOCK FIRST", "Reboot once, then tap Update again", "stock"))
        self.assertIn("stock reboot required (rc=10): DISABLE_GCS_ONCE created", out["log"])
        self.assertEqual(out["elapsed"], 20)

    def test_legacy_guard_falls_back_to_manual_disable_without_marker(self):
        out = self.run_app(guard="legacy")
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assert_triggers_preserved()
        self.assertFalse(out["retired"])
        self.assertEqual(out["progress"], "100|REBOOT TO STOCK FIRST|Old guard: add DISABLE_GCS to SD, reboot, then tap Update|stock")
        self.assertEqual(PROGRESS["parse_status"](out["progress"].encode())[3], "stock")
        self.assertIn("active guard is not verified for DISABLE_GCS_ONCE; manual DISABLE_GCS required", out["log"])

    def test_missing_guard_is_not_claimed_as_automatic(self):
        out = self.run_app(guard="missing")
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("active guard is not verified", out["log"])
        self.assertEqual(out["progress"], "100|REBOOT TO STOCK FIRST|Old guard: add DISABLE_GCS to SD, reboot, then tap Update|stock")

    def test_uninstall_marker_blocks_one_shot_creation(self):
        (self.sd / "UNINSTALL_GCS").touch()
        out = self.run_app()
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("UNINSTALL_GCS is on the SD card: reboot to start restore", out["progress"])
        self.assertIn("UNINSTALL_GCS present", out["log"])
        self.assert_triggers_preserved()

    def test_persistent_disable_marker_keeps_manual_semantics(self):
        (self.sd / "DISABLE_GCS").touch()
        out = self.run_app()
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("DISABLE_GCS on SD: reboot, Update, then remove it and restart", out["progress"])
        self.assertIn("persistent DISABLE_GCS already present", out["log"])
        (self.sd / "DISABLE_GCS").unlink()
        self.assert_triggers_preserved()

    def test_legacy_guard_with_persistent_disable_keeps_manual_message(self):
        (self.sd / "DISABLE_GCS").touch()
        out = self.run_app(guard="legacy")
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("Old guard: keep DISABLE_GCS, reboot, then tap Update", out["progress"])

    def test_unverified_receipt_or_read_only_sd_falls_back(self):
        (self.sd / "INSTALL_GCS_V1").write_bytes(b"garbage")
        out = self.run_app()
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("receipt not verified", out["log"])
        self.assertEqual(out["progress"], "100|REBOOT TO STOCK FIRST|Add DISABLE_GCS to the SD card, reboot, then tap Update|stock")
        (self.sd / "INSTALL_GCS_V1").write_bytes(b"INSTALL_V1\n")
        out = self.run_app(sd_mode="ro")
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("SD not confirmed writable", out["log"])

    def test_existing_once_marker_is_reported_ready(self):
        (self.sd / "DISABLE_GCS_ONCE").write_bytes(b"")
        out = self.run_app()
        self.assertEqual(out["progress"], "100|REBOOT TO STOCK FIRST|Reboot once, then tap Update again|stock")
        self.assertIn("DISABLE_GCS_ONCE already present", out["log"])
        self.assertEqual((self.sd / "DISABLE_GCS_ONCE").read_bytes(), b"")

    def test_rc10_without_receipt_is_generic_failure_not_one_shot(self):
        out = self.run_app(receipt=False)
        self.assertEqual(out["progress"], "100|INSTALL FAILED|Check SD proj_logs/00_entry.log|fail")
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())
        self.assertIn("install failed (rc=10)", out["log"])

    def test_rc1_with_receipt_is_generic_failure(self):
        out = self.run_app(rc=1, receipt=True)
        self.assertEqual(out["progress"], "100|INSTALL FAILED|Check SD proj_logs/00_entry.log|fail")
        self.assertFalse((self.sd / "DISABLE_GCS_ONCE").exists())


class AppMountedInstaller(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sd = self.root / "sd"
        self.sd.mkdir()
        self.ov = self.root / "dh_gcs_v1"
        self.ov.mkdir()
        (self.ov / "active").write_text("active")
        block = INSTALL_SRC[INSTALL_SRC.index("# Step 0:"):INSTALL_SRC.index("stage_or_fail cp -a /app/.")]
        block = block.replace("/usr_data", "$PWD").replace("/proc/mounts", "mounts")
        block = block.replace("/home/meego/myip.sh", "myip.sh")
        files = re.findall(r'^verify_md5 "\$OUTBASE/([^"]+)"', block, re.M)
        self.assertEqual(len(files), 23)
        for name in files:
            (self.sd / name).write_bytes(b"fixture")
        digest = hashlib.md5(b"fixture").hexdigest()
        patched = re.sub(r'^(verify_md5 "\$OUTBASE/[^"]+") "[^"]+"', rf'\1 "{digest}"', block, flags=re.M)
        self.script = """
OUTBASE=$PWD/sd
df() { printf 'header\\ndev 2000000 0 2000000 0%% %s\\n' "$PWD"; }
sync() { printf 'sync\\n' >> sync_calls; }
log() { echo "$1"; }
""" + patched + "\necho REACHED_STAGING\n"

    def run_install(self, app_mounted):
        mounts = f"dev {self.root} ext4 rw 0 0\n"
        if app_mounted:
            mounts = "dev /app ext4 rw 0 0\n" + mounts
        (self.root / "mounts").write_text(mounts)
        return subprocess.run(["/bin/dash", "-c", self.script], cwd=self.root,
                              capture_output=True, text=True, timeout=10)

    def test_app_mounted_exits_10_with_receipt_and_no_staging(self):
        result = self.run_install(app_mounted=True)
        self.assertEqual(result.returncode, 10, result.stdout + result.stderr)
        self.assertIn("NEEDS_STOCK_REBOOT=1", result.stdout.splitlines())
        self.assertNotIn("FATAL", result.stdout)
        self.assertNotIn("REACHED_STAGING", result.stdout)
        self.assertEqual((self.ov / "active").read_text(), "active")
        self.assertFalse((self.root / "dh_gcs_v1_new").exists())
        self.assertTrue((self.root / "sync_calls").exists())

    def test_stock_mount_continues_past_app_check(self):
        result = self.run_install(app_mounted=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("NEEDS_STOCK_REBOOT=1", result.stdout.splitlines())
        self.assertIn("REACHED_STAGING", result.stdout)


class GuardMigration(unittest.TestCase):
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
        self.outbase = self.root / "outbase"
        self.outbase.mkdir()
        self.new_guard = self.outbase / "recovery_guard_v1.sh"
        self.new_guard.write_bytes(GUARD.read_bytes())
        data = INSTALL_SRC
        self.constants = re.findall(r'^MD5_RECOVERY_GUARD[A-Z_]*="[0-9a-f]{32}"$', data, re.M)
        self.assertEqual(len(self.constants), 2)
        helpers = data[data.index("verify_md5()"):data.index("FAIL=0")]
        stage = data[data.index("stage_or_fail()"):data.index("stage_or_fail cp -a /app/.")]
        block = data[data.index("# Step 5:"):]
        block = block.replace('RC="/etc/rc.d/rc.sysinit"', 'RC="$PWD/rc.sysinit"')
        block = block.replace("/tmp/rc.sysinit.recovery", "./rc.sysinit.recovery")
        self.tail = helpers + stage + block

    def provision(self, legacy_md5=None, guard_bytes=b"#!/bin/sh\n# synthetic legacy guard\nexit 0\n", executable=True):
        recovery = self.root / "recovery"
        recovery.mkdir(exist_ok=True)
        guard = recovery / "boot_recovery.sh"
        guard.write_bytes(guard_bytes)
        guard.chmod(0o755 if executable else 0o644)
        legacy = legacy_md5 if legacy_md5 is not None else md5_bytes(guard_bytes)
        constants = "\n".join(line.replace(LEGACY_GUARD_MD5, legacy) for line in self.constants)
        script = """
OUTBASE=$1
OV=$PWD/overlay
RECLAIM_KB=0
REC=$PWD/recovery
TARGET=$PWD/candidate
mount() { :; }
sync() { :; }
log() { echo "$1"; }
""" + constants + "\n" + self.tail
        result = subprocess.run(["/bin/dash", "-c", script, "test", str(self.outbase)],
                                cwd=self.root, capture_output=True, text=True, timeout=10)
        return result, guard

    def test_verified_legacy_guard_migrates_atomically(self):
        old = b"#!/bin/sh\n# synthetic legacy guard\nexit 0\n"
        result, guard = self.provision()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Recovery guard migrated from verified legacy hash to one-shot capable guard", result.stdout)
        self.assertEqual(guard.read_bytes(), GUARD.read_bytes())
        self.assertEqual(md5(guard), md5(GUARD))
        self.assertFalse((self.root / "recovery/boot_recovery.sh.tmp").exists())
        self.assertEqual(self.rc.read_text().count("boot_recovery.sh ]"), 1)
        self.assertEqual(self.backup.read_text(), self.stock)
        self.assertTrue(self.ready.is_file())
        self.assertNotEqual(guard.read_bytes(), old)

    def test_unknown_guard_aborts_without_overwrite(self):
        unknown = b"#!/bin/sh\n# unknown guard\nexit 0\n"
        result, guard = self.provision(legacy_md5="0" * 32, guard_bytes=unknown)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("recovery guard differs; dedicated migration required", result.stdout)
        self.assertEqual(guard.read_bytes(), unknown)
        self.assertFalse(self.ready.exists())
        self.assertFalse(self.backup.exists())

    def test_tampered_new_guard_is_not_installed(self):
        self.new_guard.write_bytes(GUARD.read_bytes() + b"\n# tampered\n")
        result, guard = self.provision()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("recovery guard migration not verified; legacy guard retained", result.stdout)
        self.assertFalse((self.root / "recovery/boot_recovery.sh.tmp").exists())
        self.assertFalse(self.ready.exists())
        self.assertEqual(guard.read_bytes(), b"#!/bin/sh\n# synthetic legacy guard\nexit 0\n")

    def test_nonexecutable_legacy_guard_aborts(self):
        result, guard = self.provision(executable=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not an executable regular file", result.stdout)
        self.assertEqual(md5(guard), md5_bytes(b"#!/bin/sh\n# synthetic legacy guard\nexit 0\n"))
        self.assertFalse(self.ready.exists())


class RetireStaleOnceMarker(unittest.TestCase):
    FUNCTION = INSTALL_SRC[INSTALL_SRC.index("retire_once_marker() {"):INSTALL_SRC.index("# AppUpgrade alone handles SD trigger retirement")]

    def run_helper(self, sd):
        script = 'OUTBASE=$1\nsync() { :; }\nlog() { printf \'%s\\n\' "$1"; }\n' + self.FUNCTION + "\nretire_once_marker || exit 1\n"
        return subprocess.run(["/bin/dash", "-c", script, "fixture", str(sd)],
                              capture_output=True, text=True, timeout=5)

    def test_retires_aliases_and_keeps_done_copy(self):
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            (sd / "DISABLE_GCS_ONCE").write_bytes(b"")
            (sd / "disable_gcs_once.txt").write_bytes(b"x")
            result = self.run_helper(sd)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse((sd / "DISABLE_GCS_ONCE").exists())
            self.assertFalse((sd / "disable_gcs_once.txt").exists())
            self.assertEqual(len(list(sd.glob("DISABLE_GCS_ONCE.done.*"))), 1)
            self.assertEqual(len(list(sd.glob("disable_gcs_once.txt.done.*"))), 1)
            self.assertIn("Retired stale one-shot marker", result.stdout)

    def test_directory_marker_is_left_untouched_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            sd = Path(td)
            (sd / "DISABLE_GCS_ONCE").mkdir()
            result = self.run_helper(sd)
            self.assertEqual(result.returncode, 1)
            self.assertTrue((sd / "DISABLE_GCS_ONCE").is_dir())


class Pins(unittest.TestCase):
    def test_install_and_appupgrade_pins_match_packaged_files(self):
        guard_pin = re.search(r'^MD5_RECOVERY_GUARD_SH="([0-9a-f]{32})"$', INSTALL_SRC, re.M).group(1)
        app_pin = re.search(r'^MD5_APPUPGRADE_SH="([0-9a-f]{32})"$', INSTALL_SRC, re.M).group(1)
        self.assertEqual(guard_pin, md5(GUARD))
        self.assertEqual(app_pin, md5(ENTRY))
        self.assertEqual(re.search(r'^MD5_RECOVERY_GUARD_SH="([0-9a-f]{32})"$', ENTRY_SRC, re.M).group(1), guard_pin)
        self.assertEqual(re.search(r'^MD5_RECOVERY_GUARD_LEGACY="([0-9a-f]{32})"$', INSTALL_SRC, re.M).group(1),
                         LEGACY_GUARD_MD5)

    def test_builder_prior_template_keeps_v2716_v2717_family(self):
        import sys
        sys.path.insert(0, str(ROOT / "tools"))
        import builder_workflow as w
        legacy = w._SD_PRIOR_TEMPLATES["ad3b367b67afc3ad845cffc8735de452c5cde0d9c5499e3b64a4e926d622496f"]
        self.assertEqual(legacy["AppUpgrade"],
                         "0bcc3100eab5a119f23a39922a5d7e30d5c6ff7e355f99178984e51d1eea2ecc")
        self.assertEqual(legacy["recovery_guard_v1.sh"],
                         "aedb0ab28c85fb95d2342e7e49557d5a78ce8d9504edde2f5f1b59af15cdebc6")
        self.assertIn("DISABLE_GCS_ONCE", w.SD_MARKER_NAMES)
        self.assertIn("DISABLE_GCS_ONCE", w.SD_CLEARABLE_MARKERS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
