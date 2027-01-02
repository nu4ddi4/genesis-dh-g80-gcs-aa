"""Opt-in Windows CI: actual onefile PE fixture, never the vehicle builder.

The same updater module is bundled into two test executables. Only isolated
temporary folders/files are used. No network downloads, security settings,
administrator access, release publishing, or real vehicle artifacts.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[1]

# This fixture intentionally does not open Tk. It exercises exactly the bundled
# updater's frozen dispatch, parent wait, file replacement and process restart.
FIXTURE = """
import hashlib
import os
from pathlib import Path
import sys
import time
import traceback
from builder_updater import PreparedUpdate, launch_update_helper, run_apply_update, signal_update_started, _current_target

ROLE = {role!r}
# Match prepare_update's canonical path (Windows TEMP may contain 8.3 aliases).
target = Path(sys.executable).resolve(strict=True)
args = sys.argv[1:]

def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

if args and args[0] == "--apply-update":
    raise SystemExit(run_apply_update(args[1:]))

if args and args[0] == "--fixture-update":
    try:
        staged = target.parent / args[1]
        prepared = PreparedUpdate(target, staged, digest(target), digest(staged), staged.stat().st_size)
        log = launch_update_helper(prepared)
        (target.parent / "handoff.txt").write_text(str(log), encoding="utf-8")
        raise SystemExit(0)
    except Exception:
        (target.parent / "fixture-error.txt").write_text(
            traceback.format_exc() + "\\nfixture target=" + str(target) + "\\nactual target=" + str(_current_target()),
            encoding="utf-8")
        raise SystemExit(1)

# The new process signals startup only when initialization succeeds.
if ROLE == "new" and os.environ.get("GENESIS_FIXTURE_FAIL") == "1":
    raise SystemExit(7)
if args and args[0] == "--update-started" and len(args) == 2:
    signal_update_started(args[1])
elif args:
    raise SystemExit(2)
(target.parent / ("launched-" + ROLE + ".txt")).write_text("started", encoding="utf-8")
time.sleep(2)
"""


def digest(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


@unittest.skipUnless(os.name == "nt" and os.environ.get("GENESIS_NATIVE_UPDATE_INTEGRATION") == "1",
                     "opt-in Windows frozen updater integration")
class WindowsNativeUpdate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="Genesis native update ", ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name).resolve(strict=True)
        cls.images = {}
        for role in ("old", "new"):
            folder = cls.root / role
            folder.mkdir()
            source = folder / "fixture.py"
            source.write_text(FIXTURE.format(role=role), encoding="utf-8")
            subprocess.run([sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm",
                            "--name", "GenesisDH_Builder", "--paths", str(ROOT / "tools"),
                            "--distpath", str(folder / "dist"), "--workpath", str(folder / "work"),
                            "--specpath", str(folder), str(source)], check=True, timeout=240)
            cls.images[role] = folder / "dist" / "GenesisDH_Builder.exe"
        assert digest(cls.images["old"]) != digest(cls.images["new"])

    def run_case(self, fail: bool):
        folder = self.root / ("rollback" if fail else "success")
        folder.mkdir()
        target = folder / "GenesisDH_Builder.exe"
        staged = folder / (".GenesisDH-update-" + uuid.uuid4().hex + ".pending")
        shutil.copyfile(self.images["old"], target)
        shutil.copyfile(self.images["new"], staged)
        old_hash, new_hash = digest(target), digest(staged)
        env = os.environ.copy()
        if fail:
            env["GENESIS_FIXTURE_FAIL"] = "1"
        else:
            env.pop("GENESIS_FIXTURE_FAIL", None)
        with subprocess.Popen([str(target), "--fixture-update", staged.name], cwd=folder, env=env) as parent:
            try:
                self.assertEqual(parent.wait(100), 0, (folder / "fixture-error.txt").read_text(encoding="utf-8")
                                 if (folder / "fixture-error.txt").exists() else "handoff failed")
            finally:
                if parent.poll() is None:
                    parent.terminate()
                    parent.wait(10)
        handoff = folder / "handoff.txt"
        self.assertTrue(handoff.is_file())
        log = Path(handoff.read_text(encoding="utf-8"))
        self.assertEqual(log.parent, folder)
        deadline = time.monotonic() + 150
        expected_role = "old" if fail else "new"
        # Wait for a relaunch/rollback and marker disposition, not merely a PID.
        while time.monotonic() < deadline:
            text = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
            launched = (folder / ("launched-" + expected_role + ".txt")).is_file()
            backs = list(folder.glob("*.previous.exe"))
            ready = list(folder.glob("*.ready"))
            if launched and backs and (fail or (not ready and not staged.exists() and not list(folder.glob("*.go")) and not list(folder.glob("*.started")))):
                break
            time.sleep(0.25)
        else:
            self.fail("Updater did not complete: " + text)
        self.assertEqual(digest(target), old_hash if fail else new_hash, text)
        self.assertEqual(len(backs), 1, text)
        self.assertEqual(digest(backs[0]), old_hash, text)
        self.assertTrue(log.is_file())
        atomic = list(folder.glob("*.atomic-backup.exe"))
        self.assertEqual(len(atomic), 1, text)
        self.assertEqual(digest(atomic[0]), old_hash, text)
        if fail:
            self.assertTrue(staged.is_file(), text)
            self.assertTrue(list(folder.glob("*.ready")), text)
            self.assertTrue(list(folder.glob("*.go")), text)
            failed = list(folder.glob("*.failed-new.exe"))
            self.assertEqual(len(failed), 1, text)
            self.assertEqual(digest(failed[0]), new_hash, text)
        else:
            self.assertFalse(staged.exists(), text)
            self.assertFalse(list(folder.glob("*.ready")), text)
            self.assertFalse(list(folder.glob("*.go")), text)
            self.assertFalse(list(folder.glob("*.started")), text)
        # Let the disposable restarted app exit and release its file locks.
        time.sleep(3)

    def test_successful_frozen_replace(self):
        self.run_case(False)

    def test_frozen_restart_failure_rolls_back(self):
        self.run_case(True)


if __name__ == "__main__":
    unittest.main()
