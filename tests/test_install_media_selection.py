#!/usr/bin/env python3
"""Exercise the actual AppUpgrade medium selector, without mounting anything."""
import subprocess
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "installer" / "AppUpgrade"
SELECTOR = APP.read_text().split("looks_like_media_path() {", 1)[1].split(
    'select_request_media "$0" "$@" || {', 1
)[0]


class MediaSelection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.map = self.root / "stock map"
        self.usb = self.root / "usb"
        self.internal = self.root / "AppUpgrade"
        for path in (self.map, self.usb):
            path.mkdir()
            (path / "AppUpgrade").write_bytes(b"same installer")
            (path / "g80_overlay.tar").touch()
        self.internal.write_bytes(b"same installer")
        self.mounts = self.root / "mounts"
        self.mounts.write_text("".join(
            f"dev {str(p).replace(' ', chr(92)+'040')} vfat ro 0 0\n"
            for p in (self.map, self.usb)))

    def select(self, entry, *args):
        script = "looks_like_media_path() {" + SELECTOR
        # The test mount hierarchy stands in for known /navi and /media roots.
        # Its internal copied launcher stays outside those media root names.
        script = script.replace("/navi|/navi/*", f'"{self.map}"|"{self.map}"/*|"{self.usb}"|"{self.usb}"/*')
        script = script.replace("/proc/mounts", '"$DH_TEST_MOUNTS"')
        script = ('DH_TEST_MOUNTS=$1; shift\nOUTBASE=""\n' + script +
                  'select_request_media "$@" || exit 1\nprintf "%s\\n" "$OUTBASE"\n')
        return subprocess.run(
            ["dash", "-c", script, "fixture", str(self.mounts), str(entry), *map(str, args)],
            capture_output=True, text=True, timeout=5)

    def assertSelected(self, result, expect):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(expect))

    def test_direct_usb_not_first_map(self):
        self.assertSelected(self.select(self.usb / "AppUpgrade"), self.usb)

    def test_direct_map_with_spaces(self):
        self.assertSelected(self.select(self.map / "AppUpgrade"), self.map)

    def test_copied_launcher_explicit_request(self):
        self.assertSelected(self.select(self.internal, self.usb), self.usb)
        self.assertSelected(self.select(self.internal, self.map / "AppUpgrade"), self.map)

    def test_copied_launcher_ambiguous(self):
        self.assertNotEqual(self.select(self.internal).returncode, 0)

    def test_copied_launcher_unique_exact_match(self):
        (self.map / "AppUpgrade").write_bytes(b"different old installer")
        self.assertSelected(self.select(self.internal, "opaque-status"), self.usb)

    def test_retired_old_map_is_not_active_candidate(self):
        (self.map / "AppUpgrade").rename(self.map / "AppUpgrade.installed")
        self.assertSelected(self.select(self.internal), self.usb)

    def test_explicit_conflict_does_not_fall_back(self):
        self.assertNotEqual(self.select(self.usb / "AppUpgrade", self.map).returncode, 0)
        self.assertNotEqual(self.select(self.internal, self.usb, self.map).returncode, 0)
        (self.usb / "AppUpgrade").write_bytes(b"different")
        self.assertNotEqual(self.select(self.internal, self.usb).returncode, 0)

    def test_selected_request_missing_payload_does_not_fall_back(self):
        (self.usb / "g80_overlay.tar").unlink()
        self.assertNotEqual(self.select(self.internal, self.usb).returncode, 0)

    def test_unmounted_source_not_selected(self):
        self.mounts.write_text(f"dev {self.usb} vfat ro 0 0\n")
        (self.usb / "AppUpgrade").write_bytes(b"different")
        self.assertNotEqual(self.select(self.map / "AppUpgrade").returncode, 0)

    def test_disconnected_direct_or_explicit_request_does_not_switch(self):
        self.mounts.write_text(f"dev {self.usb} vfat ro 0 0\n")
        self.assertNotEqual(self.select(self.map / "AppUpgrade").returncode, 0)
        self.assertNotEqual(self.select(self.internal, self.map).returncode, 0)

    def test_symlink_is_not_provenance(self):
        (self.map / "AppUpgrade").unlink()
        (self.map / "AppUpgrade").symlink_to(self.internal)
        self.assertNotEqual(self.select(self.internal, self.map).returncode, 0)


if __name__ == "__main__":
    unittest.main()
