#!/usr/bin/env python3
"""Exercise map-only installer artifact capture with synthetic SD files."""
from pathlib import Path
import hashlib
import re
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "installer/install_gcs_v1.sh"


class ArtifactCapture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.sd = self.root / "sd"
        self.rec = self.root / "recovery"
        self.sd.mkdir()
        self.rec.mkdir()
        data = SCRIPT.read_text()
        self.constants = dict(re.findall(r'^(MD5_[A-Z0-9_]+)="([0-9a-f]+)"', data, re.M))
        self.pairs = re.findall(r'^verify_md5 "\$OUTBASE/([^"]+)" "([^"]+)" \|\| FAIL=1$', data, re.M)
        self.assertEqual(len(self.pairs), 23)
        self.function = data[data.index("capture_sd_artifacts() {"):data.index("# AppUpgrade alone handles SD trigger retirement")]
        (self.sd / "AppUpgrade").write_bytes(b"fixture entry")
        (self.sd / "INSTALL_GCS_V1").write_bytes(b"INSTALL_V1\n")

    def run_capture(self):
        self.constants["MD5_APPUPGRADE_SH"] = hashlib.md5(b"fixture entry").hexdigest()
        assignments = "\n".join(f'{k}="{v}"' for k, v in self.constants.items())
        script = assignments + """
OUTBASE=$1
REC=$2
sync() { :; }
""" + self.function + """
capture_sd_artifacts || exit 1
printf 'entry=%s\\n' "$SD_APPUPGRADE_MD5"
"""
        runner = self.root / "runner.sh"
        runner.write_text(script)
        (self.sd / "install_gcs_v1.sh").write_bytes(runner.read_bytes())
        return subprocess.run(["dash", str(runner), str(self.sd), str(self.rec)], capture_output=True, text=True, timeout=10)

    def test_map_manifest_matches_verified_payload_allowlist(self):
        (self.sd / "MAP").mkdir()
        result = self.run_capture()
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = {name: digest for digest, name in (line.split() for line in (self.rec / "sd_artifacts.v1").read_text().splitlines())}
        for name, digest in self.pairs:
            self.assertEqual(actual[name], self.constants[digest[1:]] if digest.startswith("$") else digest)
        self.assertEqual(len(actual), 26)
        self.assertEqual(actual["AppUpgrade"], self.constants["MD5_APPUPGRADE_SH"])
        self.assertEqual(actual["install_gcs_v1.sh"], hashlib.md5((self.sd / "install_gcs_v1.sh").read_bytes()).hexdigest())
        self.assertEqual(actual["INSTALL_GCS_V1"], hashlib.md5(b"INSTALL_V1\n").hexdigest())

    def test_dedicated_and_keep_preserve_existing_map_manifest(self):
        record = self.rec / "sd_artifacts.v1"
        record.write_text("old map record")
        self.assertEqual(self.run_capture().returncode, 0)
        self.assertEqual(record.read_text(), "old map record")
        (self.sd / "DATA").mkdir()
        (self.sd / "KEEP_INSTALLER").touch()
        self.assertEqual(self.run_capture().returncode, 0)
        self.assertEqual(record.read_text(), "old map record")

    def test_unknown_appupgrade_omitted_from_map_manifest(self):
        (self.sd / "MAP").mkdir()
        (self.sd / "AppUpgrade").write_bytes(b"unknown entry")
        result = self.run_capture()
        self.assertEqual(result.returncode, 0)
        lines = (self.rec / "sd_artifacts.v1").read_text().splitlines()
        self.assertFalse(any(line.endswith(" AppUpgrade") for line in lines))
        self.assertEqual(result.stdout.strip(), "entry=")

    def test_empty_marker_and_recognized_optional_artifacts(self):
        (self.sd / "DATA").mkdir()
        (self.sd / "INSTALL_GCS_V1").write_bytes(b"")
        (self.sd / "HOW_TO_INSTALL.txt").write_text(
            "Genesis DH (DIS 2.0) -> G80 2018 GCS + Android Auto (v1.2.3)\nfixture\n")
        (self.sd / "AA_DPI.txt").write_text("190\n")
        result = self.run_capture()
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = {name: digest for digest, name in (line.split() for line in (self.rec / "sd_artifacts.v1").read_text().splitlines())}
        for name in ("INSTALL_GCS_V1", "HOW_TO_INSTALL.txt", "AA_DPI.txt"):
            self.assertEqual(actual[name], hashlib.md5((self.sd / name).read_bytes()).hexdigest())

    def test_manifest_collision_keeps_previous_record(self):
        (self.sd / "MAP").mkdir()
        record = self.rec / "sd_artifacts.v1"
        record.write_text("previous")
        (self.rec / "sd_artifacts.v1.tmp").write_text("interrupted")
        self.assertEqual(self.run_capture().returncode, 1)
        self.assertEqual(record.read_text(), "previous")


if __name__ == "__main__":
    unittest.main()
