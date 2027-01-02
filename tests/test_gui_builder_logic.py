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
spec = importlib.util.spec_from_file_location("_gui_builder_headless", TOOLS / "gui_builder.py")
gui = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"tkinter": fake_tk}):
    spec.loader.exec_module(gui)


class GuiLogicTests(unittest.TestCase):
    def setUp(self):
        self.app = gui.BuilderApp.__new__(gui.BuilderApp)
        app = self.app
        app._running = False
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


if __name__ == "__main__":
    unittest.main()
