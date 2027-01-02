import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from collect_logs import check_sd_card, _build_sd_summary


class SDInspectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sd = Path(temp.name)
        (self.sd / "BIN").mkdir()
        (self.sd / "LIB").mkdir()
        (self.sd / "BIN" / "APPNAVI").write_bytes(b"stock")
        (self.sd / "LIB" / "LIBIENGINE1.so").write_bytes(b"stock")
        (self.sd / ".lge.upgrade.xml").write_text(
            "<version>DH.KOR.SOP.10.065</version>", encoding="utf-8")

    def put(self, name, data=b"fixture"):
        (self.sd / name).write_bytes(data)

    def inspect(self):
        before = {p.relative_to(self.sd): (p.read_bytes(), p.stat().st_mtime_ns)
                  for p in self.sd.rglob("*") if p.is_file()}
        ok, lines = check_sd_card(self.sd)
        after = {p.relative_to(self.sd): (p.read_bytes(), p.stat().st_mtime_ns)
                 for p in self.sd.rglob("*") if p.is_file()}
        self.assertEqual(before, after)
        self.assertTrue(ok, lines)
        return "\n".join(lines)

    def test_retired_install_markers_detected(self):
        for name in ("AppUpgrade.installed", "INSTALL_GCS_V1.done",
                     "install_gcs_v1.sh", "AppUpgrade.stock.bak"):
            self.put(name)
        result = self.inspect()
        self.assertIn("감지된 패치 파일", result)
        self.assertIn("AppUpgrade.installed", result)
        self.assertIn("INSTALL_GCS_V1.done", result)
        self.assertIn("설치 트리거 비활성화됨", result)
        self.assertNotIn("패치 파일 미감지", result)
        self.assertIn("실제 차량 적용 여부는 별도 확인", result)

    def test_active_trigger_detected(self):
        self.put("AppUpgrade", b"#!/bin/sh\n# Genesis DH DIS 2.0 Dual-Mode Entry\n")
        self.put("INSTALL_GCS_V1", b"INSTALL_V1\n")
        self.assertIn("활성 설치 트리거 감지", self.inspect())

    def test_stock_entry_is_not_patch_evidence(self):
        self.put("AppUpgrade", b"\x7fELFstock")
        self.put("AppUpgrade.stock.bak", b"\x7fELFstock")
        self.assertIn("패치 파일 미감지", self.inspect())

    def test_recovery_marker_alone_is_not_install(self):
        self.put("UNINSTALL_GCS")
        result = self.inspect()
        self.assertIn("패치 파일 미감지", result)
        self.assertIn("감지된 설정/복구 마커: UNINSTALL_GCS", result)

    def test_partial_or_mixed_triggers_warn(self):
        self.put("APPUPGRADE.INSTALLED")
        self.assertIn("일부만 있거나", self.inspect())
        self.put("install_gcs_v1.DONE")
        self.put("INSTALL_GCS_V1")
        self.assertIn("일부만 있거나", self.inspect())

    def test_payload_without_trigger_detected(self):
        self.put("install_gcs_v1.sh")
        result = self.inspect()
        self.assertIn("감지된 패치 파일", result)
        self.assertIn("설치 트리거는 확인되지", result)

    def test_diagnostic_summary_lists_retired_artifacts_without_contents(self):
        for name in ("INSTALL_GCS_V1.done", "AppUpgrade.installed",
                     "AppUpgrade.stock.bak", "KEEP_INSTALLER"):
            self.put(name, b"private-test-data")
        summary = _build_sd_summary(self.sd)
        for name in ("INSTALL_GCS_V1.done", "AppUpgrade.installed",
                     "AppUpgrade.stock.bak", "KEEP_INSTALLER"):
            self.assertIn(name, summary)
        self.assertNotIn("private-test-data", summary)


if __name__ == "__main__":
    unittest.main()
