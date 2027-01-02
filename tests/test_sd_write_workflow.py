"""SD direct writer tests use synthetic roots and trusted fixture scripts only."""
import hashlib
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import builder_workflow as w


class SDWriterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root = self.base / "card"
        self.package = self.base / "package"
        self.templates = self.base / "trusted"
        for path in (self.root, self.package, self.templates):
            path.mkdir()
        self.stock = b"fixture original stock"
        self.serial = 5
        self.writable = True
        for name in ("AppUpgrade", "boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh"):
            (self.templates / name).write_bytes(("fixture script " + name).encode())
        original = (Path(__file__).resolve().parents[1] / "installer/install_gcs_v1.sh").read_text()
        for name in w._SD_PAYLOADS:
            candidate = self.templates / name
            data = candidate.read_bytes() if candidate.exists() else ("fixture payload " + name).encode()
            (self.package / name).write_bytes(data)
            digest = hashlib.md5(data).hexdigest()
            match = re.search(r'verify_md5 "\$OUTBASE/' + re.escape(name) + r'" "([^"]+)"', original)
            pin = match[1]
            if pin.startswith("$"):
                original = re.sub(r'^' + pin[1:] + r'="[0-9a-f]{32}"$', pin[1:] + '="' + digest + '"', original, flags=re.M)
            else:
                original = original.replace('"' + pin + '"', '"' + digest + '"')
        app = (self.templates / "AppUpgrade").read_bytes()
        original = re.sub(r'^MD5_APPUPGRADE_SH="[0-9a-f]{32}"$', 'MD5_APPUPGRADE_SH="' + hashlib.md5(app).hexdigest() + '"', original, flags=re.M)
        (self.templates / "install_gcs_v1.sh").write_text(original)
        (self.package / "install_gcs_v1.sh").write_text(original)
        (self.package / "AppUpgrade").write_bytes(app)
        (self.package / "INSTALL_GCS_V1").write_bytes(b"INSTALL_V1\n")
        (self.package / "HOW_TO_INSTALL.txt").write_bytes(b"Genesis DH (DIS 2.0) -> G80 2018 GCS + Android Auto (fixture)\n")
        for p in (
            patch.object(w, "_sd_template_root", return_value=self.templates),
            patch.object(w, "_sd_partition_metadata", return_value=(0, 4194304, 12)),
            patch.object(w, "_sd_volume_info", side_effect=lambda _: (self.root, self.serial, self.writable)),
            patch.object(w, "_SD_OEM_APPUPGRADE_SHA256", hashlib.sha256(self.stock).hexdigest()),
        ):
            p.start()
            self.addCleanup(p.stop)

    def inspect(self):
        return w.inspect_sd_write_target(self.root)

    def copy(self, target=None):
        return w.copy_verified_package_to_sd(self.package, target or self.inspect(), progress=lambda *_: None)

    def map_card(self):
        (self.root / ".lge.upgrade.xml").write_text("<version>DH.KOR.SOP.10.065</version>")
        (self.root / "AppUpgrade").write_bytes(self.stock)
        (self.root / "MAP").mkdir()
        (self.root / "MAP" / "stock").write_bytes(b"map")
        (self.root / "KEEP_INSTALLER").write_bytes(b"keep")
        (self.root / "UNINSTALL_GCS").write_bytes(b"")
        (self.root / ".ver").write_bytes(b"version")

    def test_blank_package(self):
        (self.root / "System Volume Information").mkdir()
        self.assertEqual(self.inspect().kind, "blank")
        result = self.copy()
        self.assertEqual(result.files, len(w._SD_REQUIRED_PACKAGE))
        self.assertIsNone(result.backup)
        self.assertEqual(self.inspect().kind, "package")
        self.assertEqual((self.root / "AppUpgrade").read_bytes(), (self.package / "AppUpgrade").read_bytes())
        self.assertFalse(list(self.root.glob(".dh_gcs_stage_*")))

    def test_map_stock_backup_and_markers(self):
        self.map_card()
        result = self.copy()
        self.assertEqual((self.root / "AppUpgrade.stock.bak").read_bytes(), self.stock)
        self.assertEqual((result.backup / "AppUpgrade").read_bytes(), self.stock)
        self.assertEqual((self.root / "MAP" / "stock").read_bytes(), b"map")
        self.assertEqual((self.root / "KEEP_INSTALLER").read_bytes(), b"keep")
        self.assertEqual((self.root / "UNINSTALL_GCS").read_bytes(), b"")
        self.assertEqual((self.root / ".ver").read_bytes(), b"version")

    def test_retired_prior_triggers_backed_up(self):
        self.copy()
        (self.root / "AppUpgrade").rename(self.root / "AppUpgrade.installed")
        (self.root / "INSTALL_GCS_V1").rename(self.root / "INSTALL_GCS_V1.done")
        result = self.copy()
        self.assertTrue((result.backup / "AppUpgrade.installed").exists())
        self.assertTrue((result.backup / "INSTALL_GCS_V1.done").exists())
        self.assertFalse((self.root / "AppUpgrade.installed").exists())

    def historical_fixture(self):
        # Build a prior, self-consistent fixture with a distinct installer and
        # entry but all unchanged payloads, just like v27.1.2 -> v27.1.6.
        self.map_card()
        self.copy()
        prior = self.root / "install_gcs_v1.sh"
        app = b"trusted earlier AppUpgrade"
        prior_text = prior.read_text() + "\n# historical version\n"
        prior_text = re.sub(r'^MD5_APPUPGRADE_SH="[0-9a-f]{32}"$',
                            'MD5_APPUPGRADE_SH="' + hashlib.md5(app).hexdigest() + '"',
                            prior_text, flags=re.M)
        prior.write_bytes(prior_text.encode())
        (self.root / "AppUpgrade").write_bytes(app)
        (self.root / "AppUpgrade").rename(self.root / "AppUpgrade.installed")
        (self.root / "INSTALL_GCS_V1").rename(self.root / "INSTALL_GCS_V1.done")
        normalized = re.sub(rb'^([A-Z0-9_]+)="([0-9a-f]{32})"$',
                            lambda m: m[1]+b'="<PIN>"' if m[1].decode() in w._SD_DYNAMIC_PINS else m[0],
                            prior.read_bytes(), flags=re.M)
        companion = {"AppUpgrade": hashlib.sha256(app).hexdigest()}
        for n in ("boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh"):
            companion[n] = hashlib.sha256((self.root/n).read_bytes()).hexdigest()
        return {hashlib.sha256(normalized).hexdigest(): companion}

    def test_prior_release_and_small_space_reuse_only_changed_files(self):
        pins = self.historical_fixture()
        copied = []
        real = w._sd_copy_checked
        def track(source, *args):
            copied.append(source.name)
            return real(source, *args)
        need = sum((self.package/n).stat().st_size for n in ("AppUpgrade", "INSTALL_GCS_V1", "install_gcs_v1.sh"))
        with patch.object(w, "_SD_PRIOR_TEMPLATES", pins), \
                patch.object(w, "_SD_SPACE_MARGIN", 0), \
                patch.object(w.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(need, 0, need)), \
                patch.object(w, "_sd_copy_checked", side_effect=track):
            result = self.copy()
        self.assertEqual(set(copied), {"AppUpgrade", "INSTALL_GCS_V1", "install_gcs_v1.sh"})
        self.assertEqual((result.backup/"AppUpgrade.installed").read_bytes(), b"trusted earlier AppUpgrade")
        self.assertEqual((self.root/"AppUpgrade.stock.bak").read_bytes(), self.stock)
        self.assertEqual((self.root/"MAP"/"stock").read_bytes(), b"map")

    def test_prior_not_accepted_as_new_pc_package(self):
        pins = self.historical_fixture()
        with patch.object(w, "_SD_PRIOR_TEMPLATES", pins):
            with self.assertRaisesRegex(ValueError, "PC"):
                w._sd_package_hashes(self.root)
            self.assertIn("AppUpgrade.installed", w._sd_package_hashes(self.root, prior=True))

    def test_prior_wrong_companion_even_with_matching_md5_rejected(self):
        pins = self.historical_fixture()
        # A mismatched companion that passes the SD's self-supplied MD5
        # still fails the pinned release's SHA-256.
        app = self.root/"AppUpgrade.installed"
        app.write_bytes(b"foreign entry")
        prior = self.root/"install_gcs_v1.sh"
        prior.write_bytes(re.sub(rb'^MD5_APPUPGRADE_SH="[0-9a-f]{32}"$',
                                 b'MD5_APPUPGRADE_SH="'+hashlib.md5(app.read_bytes()).hexdigest().encode()+b'"',
                                 prior.read_bytes(), flags=re.M))
        with patch.object(w, "_SD_PRIOR_TEMPLATES", pins):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                self.copy()
        self.assertFalse((self.root/"AppUpgrade").exists())

    def test_reused_file_mutation_before_entry_publish_keeps_triggers_disarmed(self):
        pins = self.historical_fixture()
        real = w._sd_move
        def mutation(source, destination, target):
            result = real(source,destination,target)
            if source.parent.name.startswith(".dh_gcs_stage_") and destination.name == "INSTALL_GCS_V1":
                (self.root/"g80_overlay.tar").write_bytes(b"changed during publication")
            return result
        with patch.object(w, "_SD_PRIOR_TEMPLATES", pins), patch.object(w, "_sd_move", side_effect=mutation):
            with self.assertRaises(w.SDWriteError):
                self.copy()
        self.assertFalse((self.root/"AppUpgrade").exists())
        self.assertFalse((self.root/"INSTALL_GCS_V1").exists())
        self.assertFalse((self.root/"AppUpgrade.installed").exists())
        self.assertTrue(list(self.root.glob(".dh_gcs_backup_*")))

    def test_reject_superfloppy_gpt_and_wrong_partition_type(self):
        for bad in ((0, 0, 12), (1, 4194304, 12), (0, 4194304, 4)):
            with self.subTest(partition=bad), patch.object(w, "_sd_partition_metadata", return_value=bad):
                with self.assertRaisesRegex(ValueError, "MBR/FAT32"):
                    self.inspect()
        self.assertEqual(list(self.root.iterdir()), [])

    def test_unknown_card(self):
        (self.root / "random.txt").write_text("unknown")
        with self.assertRaises(ValueError):
            self.inspect()

    def test_g80_refused(self):
        (self.root / ".lge.upgrade.xml").write_text("<version>DHPE.KOR.SOP.03.057</version>")
        with self.assertRaises(ValueError):
            self.inspect()

    def test_native_boundary_refusal(self):
        with patch.object(w, "_sd_volume_info", side_effect=ValueError("not removable")):
            with self.assertRaises(ValueError):
                self.inspect()

    def test_unknown_stock_or_existing_bad_backup(self):
        self.map_card()
        (self.root / "AppUpgrade").write_bytes(b"unknown")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual((self.root / "AppUpgrade").read_bytes(), b"unknown")
        (self.root / "AppUpgrade").write_bytes(self.stock)
        (self.root / "AppUpgrade.stock.bak").write_bytes(b"bad backup")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual((self.root / "AppUpgrade.stock.bak").read_bytes(), b"bad backup")

    def test_tampered_payload_and_installer(self):
        file = self.package / w._SD_PAYLOADS[4]
        file.write_bytes(b"tamper")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(list(self.root.iterdir()), [])
        shutil.copyfile(self.templates / "install_gcs_v1.sh", self.package / "install_gcs_v1.sh")
        (self.package / "install_gcs_v1.sh").write_bytes(b"unsafe")
        with self.assertRaises(ValueError):
            self.copy()

    def test_space_and_card_swap(self):
        target = self.inspect()
        with patch.object(w.shutil, "disk_usage", return_value=shutil._ntuple_diskusage(10, 9, 1)):
            with self.assertRaises(ValueError):
                self.copy(target)
        self.serial += 1
        with self.assertRaises(ValueError):
            self.copy(target)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_readonly(self):
        self.writable = False
        with self.assertRaises(ValueError):
            self.copy()

    def test_interrupted_copy_before_root_change(self):
        self.map_card()
        real = w._sd_copy_checked
        calls = 0
        def interrupted(*args):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("interrupted")
            real(*args)
        with patch.object(w, "_sd_copy_checked", side_effect=interrupted):
            with self.assertRaises(w.SDWriteError) as raised:
                self.copy()
        self.assertEqual((self.root / "AppUpgrade").read_bytes(), self.stock)
        self.assertFalse((self.root / "INSTALL_GCS_V1").exists())
        self.assertTrue(raised.exception.stage.is_dir())

    def test_card_swap_during_copy_stops_root_publication(self):
        self.map_card()
        real = w._sd_copy_checked
        def swapped(*args):
            real(*args)
            self.serial += 1
        with patch.object(w, "_sd_copy_checked", side_effect=swapped):
            with self.assertRaises(w.SDWriteError):
                self.copy()
        self.assertEqual((self.root / "AppUpgrade").read_bytes(), self.stock)
        self.assertFalse((self.root / "INSTALL_GCS_V1").exists())

    def test_published_file_tamper_is_caught_by_final_full_verification(self):
        (self.root / "System Volume Information").mkdir()
        real = w._sd_move
        def tamper(source, destination, target):
            real(source, destination, target)
            if source.parent.name.startswith(".dh_gcs_stage_") and destination.name == "g80_overlay.tar":
                destination.write_bytes(b"tampered after move")
        with patch.object(w, "_sd_move", side_effect=tamper):
            with self.assertRaises(w.SDWriteError):
                self.copy()
        self.assertFalse((self.root / "g80_overlay.tar").exists())
        self.assertFalse((self.root / "INSTALL_GCS_V1").exists())

    def test_publish_failure_rolls_back(self):
        self.map_card()
        real = w._sd_move
        def interrupted(source, destination, target):
            if source.parent.name.startswith(".dh_gcs_stage_") and destination.name == "AppUpgrade":
                raise OSError("cannot publish trigger")
            real(source, destination, target)
        with patch.object(w, "_sd_move", side_effect=interrupted):
            with self.assertRaises(w.SDWriteError):
                self.copy()
        self.assertEqual((self.root / "AppUpgrade").read_bytes(), self.stock)
        self.assertEqual((self.root / "AppUpgrade.stock.bak").read_bytes(), self.stock)
        self.assertFalse((self.root / "INSTALL_GCS_V1").exists())

    def test_unknown_collision_preserved(self):
        self.map_card()
        path = self.root / "g80_overlay.tar"
        path.write_bytes(b"unknown")
        with self.assertRaises(ValueError):
            self.copy()
        self.assertEqual(path.read_bytes(), b"unknown")
        self.assertEqual((self.root / "AppUpgrade").read_bytes(), self.stock)


if __name__ == "__main__":
    unittest.main()
