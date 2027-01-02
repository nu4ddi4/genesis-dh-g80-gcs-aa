"""Headless checks of Tk scheduling and close policy, not a Windows GUI test."""
import importlib.util
import queue
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
# Exercise unbound GUI methods without constructing Tk or requiring a display.
fake_tk = types.ModuleType("tkinter")
fake_tk.Tk = object
for name in ("filedialog", "messagebox", "scrolledtext", "ttk"):
    setattr(fake_tk, name, types.SimpleNamespace())
fake_tk.messagebox.NO = "no"
fake_tk.messagebox.askyesno = Mock()
fake_tk.messagebox.showinfo = Mock()
fake_tk.messagebox.showwarning = Mock()
fake_tk.messagebox.showerror = Mock()
spec = importlib.util.spec_from_file_location("_gui_builder_headless", TOOLS / "gui_builder.py")
gui = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"tkinter": fake_tk}):
    spec.loader.exec_module(gui)


class GuiLogicTests(unittest.TestCase):
    def setUp(self):
        self.app = gui.BuilderApp.__new__(gui.BuilderApp)
        app = self.app
        app._running = False
        app._update_checking = False
        app._update_downloading = False
        app._update_applying = False
        app._pending_release = None
        app._last_update_release = None
        app._offered_versions = set()
        app.update_btn = Mock()
        app.update_status_var = Mock()
        app._validation_after = None
        app._validation_generation = 0
        app._validation_requests = queue.Queue(maxsize=1)
        app.g80_var = Mock()
        app.g80_var.get.return_value = "source"
        app.out_var = Mock()
        app.out_var.get.return_value = "output"
        app.g80_check_var = Mock()
        app.g80_hint = Mock()
        app.build_btn = Mock()
        app.after = Mock(side_effect=["first", "second", "third"])
        app.after_cancel = Mock()
        app.destroy = Mock()

    def test_apply_update_dispatches_before_tk(self):
        with patch.object(gui, "BuilderApp") as builder, \
             patch.object(gui, "run_apply_update", return_value=0) as helper:
            self.assertEqual(gui.main(["--apply-update", "a" * 32]), 0)
            helper.assert_called_once_with(["a" * 32])
            builder.assert_not_called()

    def test_bad_helper_command_does_not_start_gui(self):
        with patch.object(gui, "BuilderApp") as builder, \
             patch.object(gui, "run_apply_update", return_value=2) as helper:
            self.assertEqual(gui.main(["--apply-update"]), 2)
            self.assertEqual(gui.main(["--unknown", "--apply-update"]), 2)
            self.assertEqual(gui.main(["--apply-update=bad"]), 2)
            helper.assert_called_once_with([])
            builder.assert_not_called()

    def test_relaunched_gui_signals_only_after_tk_initialization(self):
        token = "a" * 32
        with patch.object(gui, "BuilderApp") as builder, \
             patch.object(gui, "can_auto_update", return_value=True), \
             patch.object(gui, "signal_update_started") as signal:
            instance = builder.return_value
            instance.mainloop.side_effect = lambda: instance.after_idle.call_args.args[0]()
            self.assertEqual(gui.main(["--update-started", token]), 0)
            builder.assert_called_once()
            signal.assert_called_once_with(token)
            instance.destroy.assert_not_called()

    def test_relaunched_gui_bad_health_marker_exits(self):
        with patch.object(gui, "BuilderApp") as builder, \
             patch.object(gui, "can_auto_update", return_value=True), \
             patch.object(gui, "signal_update_started", side_effect=RuntimeError("invalid marker")):
            instance = builder.return_value
            instance.mainloop.side_effect = lambda: instance.after_idle.call_args.args[0]()
            self.assertEqual(gui.main(["--update-started", "a" * 32]), 1)
            instance.destroy.assert_called_once()

    def test_relaunched_gui_requires_exact_token_and_frozen_windows(self):
        with patch.object(gui, "BuilderApp") as builder, \
             patch.object(gui, "can_auto_update", return_value=False):
            self.assertEqual(gui.main(["--update-started", "a" * 32]), 2)
            self.assertEqual(gui.main(["--update-started", "bad"]), 2)
            builder.assert_not_called()

    def test_retained_helper_cannot_open_normal_builder(self):
        with patch.object(gui, "BuilderApp") as builder, \
             patch.object(gui.sys, "frozen", True, create=True), \
             patch.object(gui.sys, "executable", "a.helper.exe"):
            self.assertEqual(gui.main([]), 2)
            builder.assert_not_called()

    def test_typing_debounces_without_filesystem_on_tk_thread(self):
        a = self.app
        with patch.object(gui, "select_firmware") as select, patch.object(gui, "validate_output_parent") as check:
            a._validate_g80_hint()
            a.g80_var.get.return_value = "new source"
            a._validate_g80_hint()
            select.assert_not_called()
            check.assert_not_called()
        a.after_cancel.assert_called_once_with("first")
        self.assertEqual(a.after.call_args_list, [call(250, a._queue_validation), call(250, a._queue_validation)])
        self.assertEqual(a._validation_generation, 2)
        self.assertEqual(a._validation_after, "second")
        self.assertTrue(a._validation_requests.empty())

    def test_queue_coalesces_latest_request(self):
        a = self.app
        a._validation_generation = 1
        a._queue_validation()
        a._validation_generation = 2
        a.out_var.get.return_value = "new output"
        a._queue_validation()
        self.assertEqual(a._validation_requests.get_nowait(), (2, "source", "new output"))
        self.assertTrue(a._validation_requests.empty())

    def test_stale_or_running_validation_cannot_reenable_build(self):
        a = self.app
        a._validation_generation = 3
        a._apply_validation(2, True, "stale")
        a.build_btn.configure.assert_not_called()
        a._running = True
        a._apply_validation(3, True, "building")
        a.build_btn.configure.assert_not_called()
        a._running = False
        a._apply_validation(3, True, "current")
        a.build_btn.configure.assert_called_once_with(state="normal")

    def test_close_requires_confirmation_and_defaults_to_no(self):
        a = self.app
        a._running = True
        with patch.object(gui.messagebox, "askyesno", side_effect=[False, True]) as ask:
            a._on_close()
            a.destroy.assert_not_called()
            self.assertEqual(ask.call_args.kwargs["default"], "no")
            a._on_close()
            a.destroy.assert_called_once()
        self.assertEqual(a._validation_generation, 1)

    def test_verified_staging_remains_reopenable_after_popup(self):
        a = self.app
        a._last_output = Path("older-completed")
        a._last_preserved_output = None
        a.preserved_var = Mock()
        a.preserved_btn = Mock()
        saved = Path("packages/.building_verified")
        a._remember_preserved_output(saved)
        self.assertEqual(a._last_preserved_output, saved)
        self.assertEqual(a._last_output, Path("older-completed"))
        self.assertIn(str(saved), a.preserved_var.set.call_args.args[0])
        a.preserved_btn.configure.assert_called_once_with(state="normal")
        with patch.object(gui, "open_folder") as opened:
            a._open_preserved_output()
            opened.assert_called_once_with(saved)

    @staticmethod
    def _release():
        return types.SimpleNamespace(version="1.2.4", notes="changes", release_url="https://github.com/nu4ddi4/genesis-dh-g80-gcs-aa/releases/tag/v1.2.4")

    def test_startup_check_failure_silent(self):
        a = self.app
        a._update_checking = True
        with patch.object(gui.messagebox, "showwarning") as warning:
            a._handle_update_check(False, None, "offline")
            warning.assert_not_called()
        self.assertFalse(a._update_checking)

    def test_declined_windows_offer_does_not_download(self):
        a = self.app
        with patch.object(gui, "can_auto_update", return_value=True), \
             patch.object(gui.messagebox, "askyesno", return_value=False), \
             patch.object(gui, "prepare_update") as download, patch.object(gui.threading, "Thread") as thread:
            a._offer_release(self._release())
            download.assert_not_called()
            thread.assert_not_called()
        self.assertFalse(a._update_downloading)

    def test_source_offer_only_opens_release_page_after_consent(self):
        a = self.app
        release = self._release()
        with patch.object(gui, "can_auto_update", return_value=False), \
             patch.object(gui.messagebox, "askyesno", return_value=True), \
             patch.object(gui, "prepare_update") as download, patch.object(gui.webbrowser, "open") as browser:
            a._offer_release(release)
            download.assert_not_called()
            browser.assert_called_once_with(release.release_url)

    def test_new_release_deferred_during_build(self):
        a = self.app
        a._running = True
        release = self._release()
        with patch.object(gui.messagebox, "askyesno") as confirm:
            a._handle_update_check(False, release, None)
            confirm.assert_not_called()
        self.assertIs(a._pending_release, release)

    def test_deferred_offer_after_each_result_modal_and_not_repeated(self):
        for kind, payload in (("done", "package"),
                              ("publish_error", types.SimpleNamespace(staging=Path("saved"))),
                              ("error", "failed")):
            with self.subTest(kind=kind):
                self.setUp()
                a = self.app
                a._running = True
                release = self._release()
                a._handle_update_check(False, release, None)
                a._events = queue.Queue()
                a._events.put((kind, payload))
                a._set_running = Mock(side_effect=lambda value: setattr(a, "_running", value))
                a._remember_preserved_output = Mock()
                a._append_log = Mock()
                a.progress = {"value": 0}
                a.status_var = Mock()
                calls = []
                def result_popup(*args, **kwargs):
                    calls.append(args[0])
                    return False
                with patch.object(gui, "can_auto_update", return_value=True), \
                     patch.object(gui.messagebox, "askyesno", side_effect=result_popup), \
                     patch.object(gui.messagebox, "showerror", side_effect=result_popup):
                    a._poll_events()
                    self.assertEqual(len(calls), 2)
                    self.assertEqual(calls[1], "새 안정 버전")
                    self.assertNotEqual(calls[0], calls[1])
                    self.assertIsNone(a._pending_release)
                    self.assertIn(release.version, a._offered_versions)
                    a._running = True
                    a._handle_update_check(False, release, None)
                    a._events.put((kind, payload))
                    a._poll_events()
                    self.assertEqual(len(calls), 3)  # result only
                    a._handle_update_check(True, release, None)
                    self.assertEqual(len(calls), 4)  # explicit manual retry still works

    def test_deferred_accepted_offer_is_consumed(self):
        a = self.app
        release = self._release()
        a._running = True
        a._handle_update_check(False, release, None)
        a._running = False
        with patch.object(gui, "can_auto_update", return_value=True), \
             patch.object(gui.messagebox, "askyesno", return_value=True) as ask, \
             patch.object(gui.threading, "Thread") as thread:
            a._offer_pending_release()
            self.assertIsNone(a._pending_release)
            self.assertTrue(a._update_downloading)
            thread.return_value.start.assert_called_once()
            a._update_downloading = False
            a._running = True
            a._handle_update_check(False, release, None)
            a._running = False
            a._offer_pending_release()
            ask.assert_called_once()
            thread.assert_called_once()

    def test_failed_helper_retains_verified_staging(self):
        a = self.app
        a._events = queue.Queue()
        a._update_downloading = True
        prepared = types.SimpleNamespace(staged_path=Path("verified.pending"))
        def run_worker(*args, **kwargs):
            kwargs["target"]()
            return Mock()
        with patch.object(gui.messagebox, "askyesno", return_value=True), \
             patch.object(gui, "launch_update_helper", side_effect=RuntimeError("policy")), \
             patch.object(gui, "discard_prepared_update") as discard, \
             patch.object(gui.threading, "Thread", side_effect=run_worker):
            a._handle_prepared_update(prepared)
            discard.assert_not_called()
        kind, error = a._events.get_nowait()
        self.assertEqual(kind, "update_error")
        self.assertIn("verified.pending", error)

    def test_verified_download_decline_never_launches_helper(self):
        a = self.app
        a._update_downloading = True
        prepared = Mock()
        with patch.object(gui.messagebox, "askyesno", return_value=False), \
             patch.object(gui, "discard_prepared_update") as discard, \
             patch.object(gui, "launch_update_helper") as launch:
            a._handle_prepared_update(prepared)
            discard.assert_called_once_with(prepared)
            launch.assert_not_called()
        self.assertFalse(a._update_downloading)


if __name__ == "__main__":
    unittest.main()
