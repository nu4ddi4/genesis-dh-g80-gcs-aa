import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from builder_workflow import (FIRMWARE_NAME, REQUIRED_FILES, SUPPORTED_VERSION,
                              build_verified_package, select_firmware, validate_output_parent)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "firmware" / FIRMWARE_NAME
        for name in REQUIRED_FILES:
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture")
        self.xml = self.source / ".lge.upgrade.xml"
        self.xml.write_text(f"<version>{SUPPORTED_VERSION}</version>")
        self.out = self.root / "한글 path packages"

    def fake_build(self, **kwargs):
        target = kwargs["out_dir"]
        (target / "INSTALL_GCS_V1").write_text("mock")
        (target / "verified.txt").write_text("mock")
        kwargs["progress_cb"](100, "mock")

    def test_direct_source(self):
        self.assertEqual(select_firmware(self.source), (self.source.resolve(), SUPPORTED_VERSION))

    def test_parent_detection(self):
        self.assertEqual(select_firmware(self.source.parent)[0], self.source.resolve())

    def test_empty_and_missing(self):
        with self.assertRaises(ValueError):
            select_firmware("")
        (self.source / "BIN/APPNAVI").unlink()
        with self.assertRaisesRegex(ValueError, "BIN/APPNAVI"):
            select_firmware(self.source)

    def test_wrong_firmware_rejected(self):
        self.xml.write_text("<version>DH.KOR.SOP.10.065</version>")
        with self.assertRaisesRegex(ValueError, SUPPORTED_VERSION):
            select_firmware(self.source)

    def test_direct_firmware_and_root_rejected(self):
        for folder in (self.source, self.source / "outputs", Path(self.root.anchor)):
            with self.subTest(folder=folder), self.assertRaises(ValueError):
                validate_output_parent(folder, self.source)

    def test_sd_marker_ancestor_rejected(self):
        sd = self.root / "SD"
        sd.mkdir()
        (sd / ".lge.upgrade.xml").write_text("<version>DH.KOR.SOP.10.065</version>")
        with self.assertRaises(ValueError):
            validate_output_parent(sd / "nested", self.source)

    def test_removable_rejected(self):
        with patch("builder_workflow._is_removable", return_value=True):
            with self.assertRaises(ValueError):
                validate_output_parent(self.out, self.source)

    def test_existing_package_rejected(self):
        target = self.root / "previous"
        target.mkdir()
        (target / "INSTALL_GCS_V1").touch()
        with self.assertRaises(ValueError):
            validate_output_parent(target, self.source)

    def test_low_disk_space(self):
        with patch("builder_workflow.shutil.disk_usage") as usage:
            usage.return_value.free = 1
            with self.assertRaisesRegex(ValueError, "1GB"):
                validate_output_parent(self.out, self.source)

    def test_success_isolated_and_unique(self):
        first = build_verified_package(self.source, self.out, None, build=self.fake_build, progress=lambda *_: None)
        second = build_verified_package(self.source, self.out, 240, build=self.fake_build, progress=lambda *_: None)
        self.assertNotEqual(first, second)
        self.assertTrue((first / "verified.txt").is_file())
        self.assertTrue((second / "verified.txt").is_file())
        self.assertEqual(set(self.out.iterdir()), {first, second})

    def test_failure_does_not_publish_or_touch_previous(self):
        first = build_verified_package(self.source, self.out, None, build=self.fake_build, progress=lambda *_: None)
        def broken(**kwargs):
            (kwargs["out_dir"] / "INSTALL_GCS_V1").touch()
            raise RuntimeError("injected error")
        with self.assertRaisesRegex(RuntimeError, "injected error"):
            build_verified_package(self.source, self.out, None, build=broken, progress=lambda *_: None)
        self.assertEqual(list(self.out.iterdir()), [first])
        self.assertTrue((first / "verified.txt").is_file())


if __name__ == "__main__":
    unittest.main()
