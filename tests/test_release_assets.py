"""Release asset boundary: embed bridges, publish only builder and integrity manifest."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/release.yml").read_text()
sys.path.insert(0, str(ROOT / "tools"))
from builder_updater import EXE_NAME, SUMS_NAME, _manifest_hash


class ReleaseAssetsTests(unittest.TestCase):
    def test_bridges_are_still_built_and_embedded(self):
        self.assertIn("name: hud-bridges-i386", WORKFLOW)
        self.assertIn("path: dist/bridges/*.so", WORKFLOW)
        self.assertIn("path: prebuilt", WORKFLOW)
        self.assertIn('--add-data "prebuilt;prebuilt"', WORKFLOW)

    def test_only_exe_and_checksum_staged_and_uploaded(self):
        stage = WORKFLOW.split("      - name: Stage release artifacts", 1)[1].split("      - name: Upload Windows EXE artifact", 1)[0]
        publish = WORKFLOW.split("      - name: Publish assets", 1)[1]
        self.assertNotIn(".so", stage + publish)
        self.assertIn(f'Copy-Item dist{chr(92)}{EXE_NAME} release_out{chr(92)}{EXE_NAME}', stage)
        self.assertIn(f'$name = "{EXE_NAME}"', stage)
        self.assertIn('Get-FileHash -Algorithm SHA256', stage)
        self.assertIn(SUMS_NAME, stage)
        upload = WORKFLOW.split("      - name: Upload Windows EXE artifact", 1)[1].split("      - name: Publish assets", 1)[0]
        self.assertIn(f"release_out/{EXE_NAME}", upload)
        self.assertIn(f"release_out/{SUMS_NAME}", upload)
        self.assertNotIn("release_out/*", upload + publish)
        self.assertIn(f'gh release create "$TAG" release_out/{EXE_NAME} release_out/{SUMS_NAME}', publish)
        self.assertIn("Refusing to modify existing release", publish)

    def test_one_line_manifest_compatible_with_installed_updater(self):
        digest = "a" * 64
        self.assertEqual(_manifest_hash(f"{digest}  {EXE_NAME}\n".encode()), digest)


if __name__ == "__main__":
    unittest.main()
