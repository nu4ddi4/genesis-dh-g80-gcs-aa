"""Offline updater protocol and staging checks; no Windows replacement is run."""
import hashlib
from io import BytesIO
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from urllib.error import URLError, HTTPError
from urllib.request import Request
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import builder_updater as u


class Response(BytesIO):
    def __init__(self, data, size=None):
        super().__init__(data)
        self.headers = {} if size is None else {"Content-Length": str(size)}


EXE = b"MZ" + b"\0" * (u.MIN_EXE_BYTES - 2)
DIGEST = hashlib.sha256(EXE).hexdigest()
MANIFEST = f"{DIGEST}  {u.EXE_NAME}\n".encode()


def release_json(tag="v1.2.4", **kwargs):
    data = {
        "draft": False, "prerelease": False, "tag_name": tag, "body": "Changes",
        "assets": [
            {"name": u.EXE_NAME, "browser_download_url": u._asset_url(tag, u.EXE_NAME), "size": len(EXE)},
            {"name": u.SUMS_NAME, "browser_download_url": u._asset_url(tag, u.SUMS_NAME), "size": len(MANIFEST)},
        ],
    }
    data.update(kwargs)
    return data


class ReleaseTests(unittest.TestCase):
    def check(self, data, current="1.2.3"):
        payload = json.dumps(data).encode()
        with patch.object(u, "_open_https", return_value=Response(payload, len(payload))) as request:
            result = u.check_for_update(current)
            request.assert_called_once_with(u.LATEST_API)
            return result

    def test_stable_numeric_compare_and_build_metadata(self):
        self.assertGreater(u.stable_version("v1.10.0"), u.stable_version("1.9.999"))
        self.assertEqual(u.stable_version("v2.0.1+build.1"), (2, 0, 1))
        for bad in ("1.2", "1.2.3-rc.1", "01.2.3", "1.2.3.4", "1.2.3\n", "1.2.3+", "1.2.-3", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                u.stable_version(bad)

    def test_only_strictly_newer_versions(self):
        self.assertIsNone(self.check(release_json("v1.2.2")))
        self.assertIsNone(self.check(release_json("v1.2.3")))
        self.assertIsNone(self.check(release_json("v1.2.3+build.1")))
        latest = self.check(release_json("v1.10.0"))
        self.assertEqual(latest.version, "1.10.0")
        self.assertEqual(latest.release_url, f"{u.RELEASES_URL}/tag/v1.10.0")
        self.assertEqual(latest.notes, "Changes")

    def test_calver_migrates_upstream_version_and_never_downgrades(self):
        self.assertEqual(self.check(release_json("v27.1.1"), "1.2.3").version, "27.1.1")
        self.assertIsNone(self.check(release_json("v1.2.3"), "27.1.1"))
        self.assertIsNone(self.check(release_json("v27.1.1"), "27.1.1"))

    def test_draft_and_prerelease_excluded(self):
        self.assertIsNone(self.check(release_json(draft=True)))
        self.assertIsNone(self.check(release_json(prerelease=True)))
        self.assertIsNone(self.check(release_json("v2.0.0-rc.1")))
        self.assertIsNone(self.check(release_json(draft="false")))

    def test_asset_requires_exact_pinned_repo_and_names(self):
        data = release_json()
        data["assets"][0]["browser_download_url"] = "https://github.com/not-owner/not-repo/releases/download/v1.2.4/GenesisDH_Builder.exe"
        with self.assertRaises(u.UpdateError):
            self.check(data)
        data = release_json()
        data["assets"].append(data["assets"][0].copy())
        with self.assertRaises(u.UpdateError):
            self.check(data)
        data = release_json()
        data["assets"][0]["size"] = u.MAX_EXE_BYTES + 1
        with self.assertRaises(u.UpdateError):
            self.check(data)

    def test_redirect_rejects_http_and_foreign_hosts(self):
        url = u._asset_url("v1.2.4", u.EXE_NAME)
        handler = u._PinnedRedirect(url)
        req = Request(url)
        for redirect in ("http://release-assets.githubusercontent.com/item",
                         "https://release-assets.githubusercontent.com.evil.test/item",
                         "https://github.com/other/repo/releases/download/v1.2.4/a.exe",
                         "https://evil.test/item"):
            with self.subTest(redirect=redirect), self.assertRaises(u.UpdateError):
                handler.redirect_request(req, None, 302, "Found", {}, redirect)
        redirected = handler.redirect_request(req, None, 302, "Found", {},
                                              "https://release-assets.githubusercontent.com/item?sig=x")
        self.assertEqual(redirected.full_url, "https://release-assets.githubusercontent.com/item?sig=x")

    def test_offline_or_rate_limit_manual_error_and_quiet_no_update(self):
        for exc in (URLError("offline"), HTTPError(u.LATEST_API, 403, "limit", {}, None)):
            with self.subTest(exc=exc), patch.object(u, "_open_https", side_effect=exc):
                self.assertIsNone(u.quiet_check_for_update("1.2.3"))
                with self.assertRaises(u.UpdateError):
                    u.check_for_update("1.2.3")

    def test_api_size_capped(self):
        with patch.object(u, "_open_https", return_value=Response(b"{}", u.MAX_API_BYTES + 1)):
            self.assertIsNone(u.quiet_check_for_update("1.2.3"))


class ManifestAndDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.staging = self.folder / ".GenesisDH-update-0123456789abcdef0123456789abcdef.pending"
        year, month, sequence = u.stable_version(u.__version__)
        self.release = u._release_from_json(
            release_json(f"v{year}.{month}.{sequence + 1}"), u.__version__)

    def test_manifest_exact_single_exe_hash(self):
        self.assertEqual(u._manifest_hash(MANIFEST), DIGEST)
        self.assertEqual(u._manifest_hash(b"\xef\xbb\xbf" + MANIFEST), DIGEST)
        self.assertEqual(u._manifest_hash(f"{DIGEST.upper()} *{u.EXE_NAME}\r\n".encode()), DIGEST)
        for bad in (MANIFEST + MANIFEST,
                    f"{DIGEST}  {u.EXE_NAME.lower()}\n".encode(),
                    f"{DIGEST}  other.exe\n".encode(),
                    b"not a valid checksum\n"):
            with self.subTest(bad=bad), self.assertRaises(u.UpdateError):
                u._manifest_hash(bad)

    def test_verified_download(self):
        with patch.object(u, "_open_https", return_value=Response(EXE, len(EXE))):
            u._download_verified_exe(self.release, self.staging, DIGEST)
        self.assertEqual(self.staging.read_bytes(), EXE)

    def test_hash_mismatch_deletes_staging(self):
        with patch.object(u, "_open_https", return_value=Response(EXE, len(EXE))), self.assertRaises(u.UpdateError):
            u._download_verified_exe(self.release, self.staging, "0" * 64)
        self.assertFalse(self.staging.exists())

    def test_header_size_mismatch_deletes_staging(self):
        with patch.object(u, "_open_https", return_value=Response(EXE, len(EXE) + 1)), self.assertRaises(u.UpdateError):
            u._download_verified_exe(self.release, self.staging, DIGEST)
        self.assertFalse(self.staging.exists())

    def test_truncated_without_content_length_deletes_staging(self):
        with patch.object(u, "_open_https", return_value=Response(EXE[:-1])), self.assertRaises(u.UpdateError):
            u._download_verified_exe(self.release, self.staging, DIGEST)
        self.assertFalse(self.staging.exists())

    def test_bad_magic_even_valid_hash_deletes_staging(self):
        invalid = b"ZZ" + EXE[2:]
        with patch.object(u, "_open_https", return_value=Response(invalid, len(invalid))), self.assertRaises(u.UpdateError):
            u._download_verified_exe(self.release, self.staging, hashlib.sha256(invalid).hexdigest())
        self.assertFalse(self.staging.exists())

    def test_existing_staging_never_overwritten_or_deleted(self):
        self.staging.write_bytes(b"existing")
        with patch.object(u, "_open_https") as request, self.assertRaises(u.UpdateError):
            u._download_verified_exe(self.release, self.staging, DIGEST)
        self.assertEqual(self.staging.read_bytes(), b"existing")
        request.assert_not_called()

    def test_prepare_pins_manifest_and_preserves_current_exe(self):
        target = self.folder / u.EXE_NAME
        target.write_bytes(b"original")
        with patch.object(u, "_current_target", return_value=target), patch.object(
            u, "_open_https", side_effect=[Response(MANIFEST, len(MANIFEST)), Response(EXE, len(EXE))]
        ) as request:
            prepared = u.prepare_update(self.release)
        self.assertEqual([call.args[0] for call in request.call_args_list], [self.release.sums_url, self.release.exe_url])
        self.assertEqual(target.read_bytes(), b"original")
        self.assertEqual(prepared.staged_path.parent, target.parent)
        self.assertEqual(prepared.staged_path.read_bytes(), EXE)
        u.discard_prepared_update(prepared)
        self.assertFalse(prepared.staged_path.exists())
        self.assertEqual(target.read_bytes(), b"original")

    def test_source_or_nonwindows_refuses_automatic_update(self):
        target = self.folder / u.EXE_NAME
        target.write_bytes(b"original")
        with patch.object(u, "can_auto_update", return_value=False), patch.object(u, "_open_https") as request:
            with self.assertRaises(u.UpdateError):
                u.prepare_update(self.release)
            prepared = u.PreparedUpdate(target, self.staging, DIGEST, DIGEST, len(EXE))
            with self.assertRaises(u.UpdateError):
                u.launch_update_helper(prepared)
        request.assert_not_called()
        self.assertEqual(target.read_bytes(), b"original")

    def test_helper_is_local_atomic(self):
        self.assertIn("ReplaceFileW", u._atomic_replace.__code__.co_names)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.target = self.folder / u.EXE_NAME
        self.target.write_bytes(b"original")
        self.staged = self.folder / ".GenesisDH-update-0123456789abcdef0123456789abcdef.pending"
        self.staged.write_bytes(EXE)
        self.prepared = u.PreparedUpdate(self.target, self.staged,
            hashlib.sha256(b"original").hexdigest(), DIGEST, len(EXE))
        for patcher in [patch.object(u, "_check_prepared"), patch.object(u, "_process_birth", return_value=1), patch.object(u.subprocess, "CREATE_NO_WINDOW", 0, create=True)]:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_helper_ready_then_commit_marker(self):
        proc = Mock()
        proc.poll.return_value = None
        def launch(args, **kwargs):
            helper, flag, token = args
            self.assertEqual(flag, "--apply-update")
            h = u._Handoff(self.folder, token)
            self.assertEqual(Path(helper).read_bytes(), EXE)
            self.assertFalse(h.path(".go").exists())
            self.assertFalse(kwargs.get("shell", False))
            self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            h.path(".ready").write_text(f"ready:{token}")
            self.h = h
            return proc
        with patch.object(u.subprocess, "Popen", side_effect=launch):
            log = u.launch_update_helper(self.prepared)
        self.assertEqual(self.h.path(".go").read_text(), f"go:{self.h.token}")
        self.assertTrue(log.is_file())
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertTrue(self.staged.is_file())

    def test_helper_start_failure_does_not_commit_or_modify_exe(self):
        proc = Mock()
        proc.poll.return_value = 1
        with patch.object(u.subprocess, "Popen", return_value=proc):
            with self.assertRaises(u.UpdateError):
                u.launch_update_helper(self.prepared)
        self.assertFalse(list(self.folder.glob("*.go")))
        self.assertEqual(self.target.read_bytes(), b"original")
        self.assertTrue(self.staged.is_file())

    def test_helper_timeout_even_if_kill_fails_does_not_commit(self):
        proc = Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = subprocess.TimeoutExpired("helper", 3)
        with patch.object(u.subprocess, "Popen", return_value=proc), patch.object(u.time, "monotonic", side_effect=[0, 61]):
            with self.assertRaises(u.UpdateError):
                u.launch_update_helper(self.prepared)
        proc.terminate.assert_called_once()
        self.assertFalse(list(self.folder.glob("*.go")))
        self.assertEqual(self.target.read_bytes(), b"original")


class TargetGuardTests(unittest.TestCase):
    def test_removable_exe_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / u.EXE_NAME
            exe.write_bytes(EXE)
            with patch.object(u, "can_auto_update", return_value=True), \
                 patch.object(u.sys, "executable", str(exe)), \
                 patch.object(u, "_is_removable", return_value=True):
                with self.assertRaisesRegex(u.UpdateError, "SD"):
                    u._current_target()

    def test_nonfixed_drive_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / u.EXE_NAME
            exe.write_bytes(EXE)
            with patch.object(u, "can_auto_update", return_value=True), \
                 patch.object(u.sys, "executable", str(exe)), \
                 patch.object(u, "_is_fixed_drive", return_value=False):
                with self.assertRaisesRegex(u.UpdateError, "네트워크"):
                    u._current_target()

    def test_stock_package_ancestor_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / ".lge.upgrade.xml").touch()
            inner = folder / "nested"
            inner.mkdir()
            exe = inner / u.EXE_NAME
            exe.write_bytes(EXE)
            with patch.object(u, "can_auto_update", return_value=True), \
                 patch.object(u.sys, "executable", str(exe)), \
                 patch.object(u, "_is_removable", return_value=False):
                with self.assertRaisesRegex(u.UpdateError, "SD"):
                    u._current_target()


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.h = u._Handoff(self.folder, "a" * 32)
        self.old = b"original"
        self.old_hash = hashlib.sha256(self.old).hexdigest()
        self.h.target.write_bytes(self.old)
        self.staged = self.folder / (".GenesisDH-update-" + "b" * 32 + ".pending")
        self.staged.write_bytes(EXE)
        self.log = Mock()

    def atomic(self, source, target, backup):
        backup.write_bytes(target.read_bytes())
        source.replace(target)

    def run_transaction(self):
        return u._apply_transaction(self.h, self.staged, self.old_hash, DIGEST, len(EXE), self.log)

    def test_lock_retries_and_success_retains_previous(self):
        attempts = []
        def flaky(source, target, backup):
            attempts.append(source)
            if len(attempts) == 1:
                raise PermissionError("locked")
            self.atomic(source, target, backup)
        with patch.object(u, "_atomic_replace", side_effect=flaky), patch.object(u, "_restart_updated") as restart, patch.object(u.time, "sleep") as sleep:
            self.assertTrue(self.run_transaction())
        restart.assert_called_once_with(self.h)
        sleep.assert_called_once_with(u._RETRY_SECONDS)
        self.assertEqual(self.h.target.read_bytes(), EXE)
        self.assertEqual(self.h.path(".previous.exe").read_bytes(), self.old)
        self.assertFalse(self.staged.exists())

    def test_persistent_lock_preserves_current_staged_and_backup(self):
        with patch.object(u, "_atomic_replace", side_effect=PermissionError("locked")) as replace, patch.object(u, "_restart"), patch.object(u.time, "sleep"), patch.object(u, "_RETRY_COUNT", 2):
            self.assertFalse(self.run_transaction())
        self.assertEqual(replace.call_count, 2)
        self.assertEqual(self.h.target.read_bytes(), self.old)
        self.assertEqual(self.h.path(".previous.exe").read_bytes(), self.old)
        self.assertEqual(self.staged.read_bytes(), EXE)

    def test_restart_failure_rolls_back_atomically(self):
        with patch.object(u, "_atomic_replace", side_effect=self.atomic), patch.object(u, "_restart_updated", side_effect=OSError("restart failed")), patch.object(u, "_restart"):
            self.assertFalse(self.run_transaction())
        self.assertEqual(self.h.target.read_bytes(), self.old)
        self.assertEqual(self.h.path(".previous.exe").read_bytes(), self.old)
        self.assertEqual(self.staged.read_bytes(), EXE)
        self.assertEqual(self.h.path(".failed-new.exe").read_bytes(), EXE)


class ApplyModeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.h = u._Handoff(self.folder, "a" * 32)
        self.helper = self.h.path(".helper.exe")
        self.helper.write_bytes(EXE)
        self.h.target.write_bytes(b"old")
        self.staged = self.folder / (".GenesisDH-update-" + "b" * 32 + ".pending")
        self.staged.write_bytes(EXE)
        self.h.path(".log").touch()
        self.h.path(".json").write_text(json.dumps({"pid": 123, "birth": 12345, "staged": self.staged.name, "old_hash": hashlib.sha256(b"old").hexdigest(), "new_hash": DIGEST, "size": len(EXE)}))
        self.parent = Mock()
        self.parent.image.return_value = self.h.target
        self.parent.birth.return_value = 12345
        for patcher in (patch.object(u, "_windows_frozen", return_value=True), patch.object(u.sys, "executable", str(self.helper)), patch.object(u, "_is_removable", return_value=False), patch.object(u, "_firmware_or_card", return_value=False), patch.object(u, "_ParentProcess", return_value=self.parent), patch.object(u, "_UpdateLock")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_no_go_no_replacement(self):
        self.parent.wait.return_value = True
        with patch.object(u, "_apply_transaction") as apply:
            self.assertEqual(u.run_apply_update([self.h.token]), 1)
            apply.assert_not_called()
        self.assertTrue(self.h.path(".ready").is_file())
        self.assertEqual(self.h.target.read_bytes(), b"old")

    def test_concurrent_helper_cannot_start_transaction(self):
        with patch.object(u, "_UpdateLock", side_effect=u.UpdateError("busy")), \
             patch.object(u, "_apply_transaction") as apply:
            self.assertEqual(u.run_apply_update([self.h.token]), 1)
            apply.assert_not_called()
        self.assertFalse(self.h.path(".ready").exists())
        self.assertEqual(self.h.target.read_bytes(), b"old")

    def test_parent_identity_mismatch_no_readiness(self):
        self.parent.birth.return_value = 12346
        with patch.object(u, "_apply_transaction") as apply:
            self.assertEqual(u.run_apply_update([self.h.token]), 1)
            apply.assert_not_called()
        self.assertFalse(self.h.path(".ready").exists())

    def test_parent_exit_after_go_allows_transaction(self):
        def wait(ms):
            self.assertEqual(ms, u._PARENT_WAIT_MS)
            self.h.path(".go").write_text(f"go:{self.h.token}")
            return True
        self.parent.wait.side_effect = wait
        with patch.object(u, "_apply_transaction", return_value=True) as apply:
            self.assertEqual(u.run_apply_update([self.h.token]), 0)
            apply.assert_called_once()

    def test_parent_timeout_no_replacement(self):
        self.parent.wait.return_value = False
        with patch.object(u, "_apply_transaction") as apply:
            self.assertEqual(u.run_apply_update([self.h.token]), 1)
            apply.assert_not_called()

    def test_malformed_and_source_blocked(self):
        for args in ([], ["bad"], [self.h.token, "extra"]):
            self.assertEqual(u.run_apply_update(args), 2)
        with patch.object(u, "_windows_frozen", return_value=False):
            self.assertEqual(u.run_apply_update([self.h.token]), 2)
        self.assertFalse(self.h.path(".ready").exists())


class StartupHealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.h = u._Handoff(self.folder, "a" * 32)
        self.h.target.write_bytes(EXE)
        self.h.path(".json").write_text(json.dumps({"new_hash": DIGEST, "size": len(EXE)}))
        self.h.path(".go").write_text(f"go:{self.h.token}")
        self.h.path(".ready").write_text(f"ready:{self.h.token}")

    def test_signal_requires_verified_new_image(self):
        with patch.object(u, "_current_target", return_value=self.h.target):
            u.signal_update_started(self.h.token)
        self.assertEqual(self.h.path(".started").read_text(), f"started:{self.h.token}")

    def test_wrong_hash_does_not_signal(self):
        self.h.target.write_bytes(b"wrong")
        with patch.object(u, "_current_target", return_value=self.h.target), self.assertRaises(u.UpdateError):
            u.signal_update_started(self.h.token)
        self.assertFalse(self.h.path(".started").exists())

    def test_relaunch_waits_for_signal(self):
        proc = Mock()
        proc.poll.return_value = None
        def launch(args, **kwargs):
            self.assertEqual(args, [str(self.h.target), "--update-started", self.h.token])
            self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.h.path(".started").write_text(f"started:{self.h.token}")
            return proc
        with patch.object(u.subprocess, "Popen", side_effect=launch):
            u._restart_updated(self.h)
        proc.terminate.assert_not_called()

    def test_relaunch_timeout_terminates_only_new_process(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(u.subprocess, "Popen", return_value=proc), patch.object(u.time, "monotonic", side_effect=[0,61]):
            with self.assertRaises(u.UpdateError):
                u._restart_updated(self.h)
        proc.terminate.assert_called_once()

    def test_relaunch_exit_before_ready_fails(self):
        proc = Mock()
        proc.poll.return_value = 0
        with patch.object(u.subprocess, "Popen", return_value=proc), self.assertRaises(u.UpdateError):
            u._restart_updated(self.h)
        proc.terminate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
