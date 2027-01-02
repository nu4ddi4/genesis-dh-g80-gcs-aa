"""Stable release tag gate, independent of GitHub or Windows."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_release_version import validate_release_ref
from builder_updater import __version__


class ReleaseVersionTests(unittest.TestCase):
    def test_exact_stable(self):
        self.assertEqual(validate_release_ref("refs/tags/v" + __version__), "stable")
        self.assertEqual(validate_release_ref("refs/tags/v1.10.0", "1.10.0"), "stable")

    def test_stable_mismatch(self):
        for version in ("1.2.3", "v1.2.4", "1.2.4+build", "1.2.4-rc.1"):
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "does not match"):
                validate_release_ref("refs/tags/v1.2.4", version)

    def test_prerelease_exempt(self):
        self.assertEqual(validate_release_ref("refs/tags/v1.2.4-rc.1", "1.2.3"), "prerelease")
        self.assertEqual(validate_release_ref("refs/tags/v2.0.0-beta", "1.2.3"), "prerelease")

    def test_invalid_tags_fail_closed(self):
        for tag in ("v01.2.3", "v1.2", "v1.2.3+build", "v1.2.3-rc.01", "v1.2.3-"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                validate_release_ref("refs/tags/" + tag, "1.2.3")

    def test_manual_branch_build_skips(self):
        self.assertEqual(validate_release_ref("refs/heads/main", "1.2.3"), "skip")


if __name__ == "__main__":
    unittest.main()
