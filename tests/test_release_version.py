"""Stable release tag gate, independent of GitHub or Windows."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from check_release_version import validate_release_ref
from builder_updater import __version__, UPSTREAM_BASE, stable_version


class ReleaseVersionTests(unittest.TestCase):
    def test_exact_stable(self):
        self.assertEqual(validate_release_ref("refs/tags/v" + __version__), "stable")
        self.assertEqual(validate_release_ref("refs/tags/v1.10.0", "1.10.0"), "stable")

    def test_fork_calver_and_upstream_are_independent(self):
        self.assertRegex(__version__, r"^[1-9][0-9]*\.(?:[1-9]|1[0-2])\.[1-9][0-9]*$")
        self.assertRegex(UPSTREAM_BASE, r"^emrdole-kr v[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertGreater(stable_version("27.1.1"), stable_version("1.2.3"))
        self.assertEqual(stable_version("v27.1.1"), (27, 1, 1))
        self.assertEqual(validate_release_ref("refs/tags/v27.1.1", "27.1.1"), "stable")
        with self.assertRaisesRegex(ValueError, "does not match"):
            validate_release_ref("refs/tags/v1.2.3", "27.1.1")
        with self.assertRaises(ValueError):
            validate_release_ref("refs/tags/v27.01.1", "27.1.1")
        with self.assertRaises(ValueError):
            stable_version("27.01.1")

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
