"""Synthetic SD marker tests: no physical media or Win32 writes."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import builder_workflow as w


class MarkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "card"
        self.root.mkdir()
        self.xml = self.root / ".lge.upgrade.xml"
        self.xml.write_text("<version>DH.KOR.SOP.10.065</version>")
        self.serial = 1234
        self.writable = True
        self.volume = patch.object(w, "_sd_volume_info", side_effect=lambda _: (self.root, self.serial, self.writable))
        self.volume.start()
        self.addCleanup(self.volume.stop)

    def get(self):
        return w.get_sd_marker_state(self.root)

    def test_create_canonical_and_duplicate_no_overwrite(self):
        snap = self.get()
        self.assertEqual(snap.states["DISABLE_GCS"], "inactive")
        snap = w.set_sd_marker(snap, "DISABLE_GCS", True)
        self.assertEqual(snap.states["DISABLE_GCS"], "active")
        marker = self.root / "DISABLE_GCS"
        self.assertEqual(marker.read_bytes(), b"")
        marker.write_bytes(b"user content")
        snap = w.set_sd_marker(snap, "DISABLE_GCS", True)
        self.assertEqual(marker.read_bytes(), b"user content")

    def test_create_and_clear_diagnostics_but_watchdog_is_create_only(self):
        snap = w.set_sd_marker(self.get(), "GCS_DIAG", True)
        self.assertEqual((self.root / "GCS_DIAG").read_bytes(), b"DIAG\n")
        self.assertIn("GCS_DIAG", w.SD_CLEARABLE_MARKERS)
        snap = w.set_sd_marker(snap, "GCS_DIAG", False)
        self.assertEqual(snap.states["GCS_DIAG"], "inactive")
        self.assertFalse((self.root / "GCS_DIAG").exists())
        (self.root / "gcs_diag.txt").write_bytes(b"DIAG\n")
        self.assertEqual(self.get().states["GCS_DIAG"], "active")
        self.assertFalse((w.set_sd_marker(self.get(), "GCS_DIAG", False).states["GCS_DIAG"] == "active"))
        self.assertFalse((self.root / "gcs_diag.txt").exists())
        snap = w.set_sd_marker(snap, "RESET_GCS_WATCHDOG", True)
        self.assertEqual((self.root / "RESET_GCS_WATCHDOG").read_bytes(), b"")
        with self.assertRaises(ValueError):
            w.set_sd_marker(snap, "RESET_GCS_WATCHDOG", False)

    def test_clear_recognized_aliases_only(self):
        for name in ("DISABLE_GCS.txt", "disable_gcs", "DISABLE_GCS.TXT", "DISABLE_GCS.done", "DISABLE_GCS.other"):
            (self.root / name).touch()
        snap = self.get()
        self.assertEqual(snap.states["DISABLE_GCS"], "active")
        snap = w.set_sd_marker(snap, "DISABLE_GCS", False)
        self.assertEqual(snap.states["DISABLE_GCS"], "inactive")
        self.assertEqual(set(p.name for p in self.root.glob("*") if p != self.xml), {"DISABLE_GCS.done", "DISABLE_GCS.other"})

    def test_one_shot_marker_create_clear_and_done_copy_ignored(self):
        snap = self.get()
        self.assertEqual(snap.states["DISABLE_GCS_ONCE"], "inactive")
        snap = w.set_sd_marker(snap, "DISABLE_GCS_ONCE", True)
        self.assertEqual(snap.states["DISABLE_GCS_ONCE"], "active")
        self.assertEqual((self.root / "DISABLE_GCS_ONCE").read_bytes(), b"")
        (self.root / "DISABLE_GCS_ONCE.done.123").write_bytes(b"")
        self.assertEqual(self.get().states["DISABLE_GCS_ONCE"], "active")
        snap = w.set_sd_marker(self.get(), "DISABLE_GCS_ONCE", False)
        self.assertEqual(snap.states["DISABLE_GCS_ONCE"], "inactive")
        self.assertFalse((self.root / "DISABLE_GCS_ONCE").exists())
        self.assertTrue((self.root / "DISABLE_GCS_ONCE.done.123").exists())
        (self.root / "disable_gcs_once.txt").touch()
        self.assertEqual(self.get().states["DISABLE_GCS_ONCE"], "active")
        snap = w.set_sd_marker(self.get(), "DISABLE_GCS_ONCE", False)
        self.assertFalse((self.root / "disable_gcs_once.txt").exists())
        self.assertEqual(snap.states["DISABLE_GCS_ONCE"], "inactive")

    def test_one_shot_directory_blocks_and_keeps_persistent_separate(self):
        (self.root / "DISABLE_GCS").touch()
        (self.root / "DISABLE_GCS_ONCE").mkdir()
        snap = self.get()
        self.assertEqual(snap.states["DISABLE_GCS"], "active")
        self.assertEqual(snap.states["DISABLE_GCS_ONCE"], "blocked")
        with self.assertRaises(ValueError):
            w.set_sd_marker(snap, "DISABLE_GCS_ONCE", False)
        self.assertTrue((self.root / "DISABLE_GCS_ONCE").is_dir())
        self.assertTrue((self.root / "DISABLE_GCS").exists())

    def test_keep_only_canonical_casefold(self):
        (self.root / "KEEP_INSTALLER.txt").touch()
        snap = self.get()
        self.assertEqual(snap.states["KEEP_INSTALLER"], "inactive")
        snap = w.set_sd_marker(snap, "KEEP_INSTALLER", True)
        snap = w.set_sd_marker(snap, "KEEP_INSTALLER", False)
        self.assertEqual(snap.states["KEEP_INSTALLER"], "inactive")
        self.assertTrue((self.root / "KEEP_INSTALLER.txt").exists())

    def test_directory_or_symlink_blocks_all_alias_clear(self):
        (self.root / "UNINSTALL_GCS").touch()
        (self.root / "UNINSTALL_GCS.txt").mkdir()
        snap = self.get()
        self.assertEqual(snap.states["UNINSTALL_GCS"], "blocked")
        with self.assertRaises(ValueError):
            w.set_sd_marker(snap, "UNINSTALL_GCS", False)
        self.assertTrue((self.root / "UNINSTALL_GCS").exists())
        (self.root / "UNINSTALL_GCS.txt").rmdir()
        try:
            (self.root / "UNINSTALL_GCS.txt").symlink_to(self.xml)
        except OSError:
            self.skipTest("symlinks not available")
        self.assertEqual(self.get().states["UNINSTALL_GCS"], "blocked")

    def test_read_only_card_rejects_changes(self):
        self.writable = False
        snap = self.get()
        self.assertFalse(snap.writable)
        with self.assertRaises(ValueError):
            w.set_sd_marker(snap, "KEEP_INSTALLER", True)
        self.assertFalse((self.root / "KEEP_INSTALLER").exists())

    def test_card_swap_before_write(self):
        snap = self.get()
        self.serial += 1
        with self.assertRaises(ValueError):
            w.set_sd_marker(snap, "UNINSTALL_GCS", True)
        self.assertFalse((self.root / "UNINSTALL_GCS").exists())

    def test_card_swap_during_read_fails_closed(self):
        with patch.object(w, "_sd_volume_info", side_effect=[(self.root, 1, True), (self.root, 2, True)]):
            with self.assertRaises(ValueError):
                self.get()

    def test_official_g80_rejected_even_if_package_files_present(self):
        self.xml.write_text("<version>DHPE.KOR.SOP.03.057</version>")
        self.update_package()
        with self.assertRaises(ValueError):
            self.get()

    def test_malformed_or_ambiguous_xml_rejected(self):
        for bad in ("<version>DH.KOR.SOP.10.065</version>garbage",
                    "<root><version>DH.KOR.SOP.10.065</version><version>DHPE.KOR.SOP.03.057</version></root>",
                    "<!DOCTYPE root><root><version>DH.KOR.SOP.10.065</version></root>"):
            with self.subTest(bad=bad):
                self.xml.write_text(bad)
                with self.assertRaises(ValueError):
                    self.get()

    def update_package(self):
        (self.root / "install_gcs_v1.sh").write_bytes(b"#!/bin/sh\n# Genesis DH -> G80 2018 GCS\n")
        (self.root / "g80_overlay.tar").touch()
        (self.root / "AppUpgrade.installed").write_bytes(b"#!/bin/sh\n# Genesis DH DIS 2.0 Dual-Mode Entry\n")
        (self.root / "INSTALL_GCS_V1.done").write_bytes(b"INSTALL_V1\n")

    def test_recognized_update_package(self):
        self.xml.unlink()
        self.update_package()
        snap = w.set_sd_marker(self.get(), "KEEP_INSTALLER", True)
        self.assertEqual(snap.states["KEEP_INSTALLER"], "active")
        self.assertTrue((self.root / "AppUpgrade.installed").exists())
        self.assertTrue((self.root / "INSTALL_GCS_V1.done").exists())

    def test_blank_and_unrelated_usb_rejected(self):
        self.xml.unlink()
        with self.assertRaises(ValueError):
            self.get()
        self.update_package()
        (self.root / "AppUpgrade.installed").write_bytes(b"unknown")
        with self.assertRaises(ValueError):
            self.get()

    def test_missing_card_rejected(self):
        self.xml.unlink()
        self.root.rmdir()
        with self.assertRaises(ValueError):
            self.get()


class VolumePolicy(unittest.TestCase):
    def test_exact_root_syntax(self):
        self.assertEqual(w._sd_root_text("e:/"), "E:\\")
        self.assertEqual(w._sd_root_text("E:\\"), "E:\\")
        for invalid in ("E:", "E:\\folder", "\\\\server\\share\\", "\\\\?\\E:\\", "E:\\..\\"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                w._sd_root_text(invalid)

    def test_no_system_fixed_network_cdrom_unknown(self):
        w._check_sd_drive("E:\\", 2, ["C:\\Windows"])
        for drive_type in (0, 1, 3, 4, 5, 6):
            with self.assertRaises(ValueError):
                w._check_sd_drive("E:\\", drive_type, ["C:\\Windows"])
        with self.assertRaises(ValueError):
            w._check_sd_drive("C:\\", 2, ["C:\\Windows"])

    def test_fat32_and_read_only_flag(self):
        self.assertTrue(w._check_sd_filesystem("FAT32", 0))
        self.assertFalse(w._check_sd_filesystem("FAT32", 0x00080000))
        for filesystem in ("exFAT", "NTFS", "FAT"):
            with self.assertRaises(ValueError):
                w._check_sd_filesystem(filesystem, 0)

    def test_reparse_attribute_rejected(self):
        from types import SimpleNamespace
        self.assertFalse(w._no_reparse(SimpleNamespace(st_file_attributes=0x400)))
        self.assertTrue(w._no_reparse(SimpleNamespace(st_file_attributes=0)))


if __name__ == "__main__":
    unittest.main()
