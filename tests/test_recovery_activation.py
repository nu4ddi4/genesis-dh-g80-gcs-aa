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
    def simulate(self, run_for, rc):
        data = (BASE / "AppUpgrade").read_text()
        block = data[data.index('if [ "$MODE" = "install_v1" ]; then\n    WAITED=0'):]
        with tempfile.TemporaryDirectory() as td:
            script = """
MODE=install_v1
RUN_PID=123
RUN_FOR=$2
RETURN_RC=$3
LOGDIR=$1
elapsed=0
kill() { [ "$elapsed" -lt "$RUN_FOR" ]; }
sleep() { elapsed=$((elapsed + $1)); printf '%s\\n' "$elapsed" > "$LOGDIR/elapsed"; }
wait() { return "$RETURN_RC"; }
sd_restore_ro() { :; }
retire_install_triggers() { printf '%s\\n' "$RUN_RC" > "$LOGDIR/retire_called"; }
""" + block
            r = subprocess.run(["/bin/dash", "-c", script, "fixture", td, str(run_for), str(rc)],
                               capture_output=True, text=True, check=False)
            return r.returncode, int((Path(td) / "elapsed").read_text())

    def test_success_total_600_not_double(self):
        self.assertEqual(self.simulate(150, 0), (0, 600))

    def test_failure_short_delay(self):
        self.assertEqual(self.simulate(150, 1), (0, 170))

    def test_active_update_at_600_retains_protection_until_end(self):
        self.assertEqual(self.simulate(650, 0), (0, 650))


if __name__ == "__main__":
    unittest.main(verbosity=2)
