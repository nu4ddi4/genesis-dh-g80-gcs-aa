"""Wizard safety and navigation tests; no real media, display, or vehicle."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))


class Widget:
    def __init__(self, *_a, **kw):
        self.settings = dict(kw)
        self.visible = False
    def configure(self, *_a, **kw):
        self.settings.update(kw)
    def pack(self, **_kw):
        self.visible = True
    def pack_forget(self):
        self.visible = False
    def bind(self, *_a): pass
    def title(self, *_a): pass
    def geometry(self, *_a): pass
    def minsize(self, *_a): pass
    def protocol(self, *_a): pass
    def after(self, *_a): return "scheduled"
    def after_cancel(self, *_a): pass
    def delete(self, *_a): pass
    def insert(self, *_a): pass
    def see(self, *_a): pass
    def __getitem__(self, key): return self.settings.get(key, 0)
    def __setitem__(self, key, value): self.settings[key] = value


class Var:
    def __init__(self, value=""):
        self.value = value
    def set(self, value): self.value = value
    def get(self): return self.value
    def trace_add(self, *_a): pass


fake_tk = types.ModuleType("tkinter")
fake_tk.Tk = Widget
fake_tk.StringVar = fake_tk.BooleanVar = Var
fake_tk.ttk = types.SimpleNamespace(**{name: Widget for name in (
    "Frame", "Label", "LabelFrame", "Button", "Separator", "Combobox",
    "Entry", "Radiobutton", "Checkbutton", "Spinbox", "Progressbar", "Style")})
fake_tk.scrolledtext = types.SimpleNamespace(ScrolledText=Widget)
fake_tk.filedialog = types.SimpleNamespace()
fake_tk.messagebox = types.SimpleNamespace(NO="no", askyesno=Mock(), showerror=Mock(), showinfo=Mock(), showwarning=Mock())
spec = importlib.util.spec_from_file_location("_wizard_gui_headless", TOOLS / "gui_builder.py")
gui = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"tkinter": fake_tk}):
    spec.loader.exec_module(gui)


class WizardTests(unittest.TestCase):
    def snapshot(self, *, blank=False, **active):
        root = Path("fixture_sd")
        states = {name: "inactive" for name, *_ in gui.SD_MARKER_ROWS}
        states.update(active)
        marker = None if blank else gui.SDMarkerSnapshot(root, 123, True, states, {})
        target = gui.SDWriteTarget(root, 123, True, "blank" if blank else "map", 10**9)
        return gui.WizardSD(root, 123, True, "미패치", marker, target, "순정 백업 안내",
                            "DH 순정 버전 정보 없음" if blank else "")

    def plan(self, sd, mode="install", recovery="DISABLE_GCS", flags=None, clear=False):
        ops = gui.wizard_marker_operations(sd, mode, recovery, flags or {}, clear)
        return gui.WizardPlan(sd, mode, recovery, "source", "output", None, ops)

    def test_blank_without_map_enumerates_and_warns(self):
        sd = self.snapshot(blank=True)
        with patch.object(gui, "_sd_volume_info", return_value=(sd.root, sd.serial, True)), \
             patch.object(gui, "_sd_root_entries", return_value={}), \
             patch.object(gui, "get_sd_marker_state", side_effect=ValueError("not recognized")), \
             patch.object(gui, "inspect_sd_write_target", return_value=sd.target):
            result = gui.inspect_wizard_sd(str(sd.root))
        self.assertEqual(result.target.kind, "blank")
        self.assertIsNone(result.markers)
        self.assertIn("DH 순정 버전 정보 없음", result.warning)

    def test_scan_lists_removable_fat32_without_map_filter(self):
        import ctypes
        kernel = types.SimpleNamespace(GetLogicalDrives=Mock(return_value=(1<<2)|(1<<3)|(1<<4)|(1<<5)),
                                      GetDriveTypeW=Mock(side_effect=lambda x: 3 if x.value.startswith("C") else 2))
        def volume(root):
            if root.startswith("F"):
                raise ValueError("NTFS or nonexistent")
            return Path(root), 123, True
        with patch.object(gui, "os", types.SimpleNamespace(name="nt")), \
             patch.object(ctypes, "WinDLL", return_value=kernel, create=True), \
             patch.object(gui, "_sd_volume_info", side_effect=volume) as check:
            roots = gui.scan_removable_sd()
        self.assertEqual(roots, ["D:\\", "E:\\"])
        self.assertEqual(check.call_count, 3)

    def test_unknown_readonly_and_blocked_do_not_produce_actions(self):
        sd = self.snapshot()
        with self.assertRaises(ValueError):
            self.plan(sd._replace(target=None))
        with self.assertRaises(ValueError):
            self.plan(sd._replace(markers=None), mode="recovery")
        with self.assertRaises(ValueError):
            self.plan(self.snapshot(KEEP_INSTALLER="blocked"))

    def test_install_preserves_recovery_without_explicit_clear(self):
        sd = self.snapshot(DISABLE_GCS="active", RESET_GCS_WATCHDOG="active", GCS_DIAG="active")
        self.assertEqual(self.plan(sd).operations, ())
        self.assertIn("활성 복구 요청 유지: DISABLE_GCS", gui.wizard_summary(self.plan(sd)))
        self.assertEqual(self.plan(sd, clear=True).operations, (("DISABLE_GCS", False),))
        self.assertNotIn(("RESET_GCS_WATCHDOG", False), self.plan(sd).operations)

    def test_recovery_exclusive_and_flags(self):
        sd = self.snapshot(DISABLE_GCS="active", KEEP_INSTALLER="active")
        plan = self.plan(sd, mode="recovery", recovery="UNINSTALL_GCS", flags={"GCS_DIAG": True})
        self.assertEqual(plan.operations, (("UNINSTALL_GCS", True), ("DISABLE_GCS", False),
                                           ("KEEP_INSTALLER", False), ("GCS_DIAG", True)))
        self.assertIn("완전 복원 요청", gui.wizard_summary(plan))
        self.assertIn("GCS_DIAG 생성", gui.wizard_summary(plan))

    def test_worker_checks_before_build_and_copy_then_flags(self):
        sd = self.snapshot(blank=True)
        plan = self.plan(sd, flags={"GCS_DIAG": True})
        calls = []
        def check(_): calls.append("check"); return sd
        def build(*_, **_kw): calls.append("build"); return Path("verified")
        def copy(*_, **_kw): calls.append("copy"); return gui.SDWriteResult(sd.root, None, 27)
        def flags(*_, **kw): calls.append("flags"); self.assertTrue(kw["after_copy"])
        with patch.object(gui, "recheck_wizard_sd", side_effect=check), patch.object(gui, "build_verified_package", side_effect=build), \
             patch.object(gui, "copy_verified_package_to_sd", side_effect=copy), patch.object(gui, "apply_wizard_markers", side_effect=flags):
            result = gui.execute_wizard_plan(plan, lambda *_: None)
        self.assertEqual(calls, ["check", "build", "check", "copy", "flags"])
        self.assertFalse(result.error)
        self.assertEqual(result.package, Path("verified"))

    def test_card_swap_after_pc_build_keeps_pc_and_prevents_copy(self):
        sd = self.snapshot()
        with patch.object(gui, "recheck_wizard_sd", side_effect=[sd, ValueError("card swapped")]), \
             patch.object(gui, "build_verified_package", return_value=Path("verified")), \
             patch.object(gui, "copy_verified_package_to_sd") as copy, patch.object(gui, "apply_wizard_markers") as flags:
            result = gui.execute_wizard_plan(self.plan(sd), lambda *_: None)
        self.assertEqual(result.package, Path("verified"))
        self.assertIn("card swapped", result.error)
        copy.assert_not_called()
        flags.assert_not_called()

    def test_recovery_no_firmware_or_copy(self):
        sd = self.snapshot()
        with patch.object(gui, "recheck_wizard_sd", return_value=sd), \
             patch.object(gui, "build_verified_package") as build, patch.object(gui, "copy_verified_package_to_sd") as copy, \
             patch.object(gui, "apply_wizard_markers") as flags:
            result = gui.execute_wizard_plan(self.plan(sd, mode="recovery"), lambda *_: None)
        self.assertFalse(result.error)
        build.assert_not_called()
        copy.assert_not_called()
        flags.assert_called_once()

    def test_marker_failure_preserves_completed_copy_and_backup(self):
        sd = self.snapshot()
        copied = gui.SDWriteResult(sd.root, Path("backup"), 27)
        with patch.object(gui, "recheck_wizard_sd", return_value=sd), patch.object(gui, "build_verified_package", return_value=Path("verified")), \
             patch.object(gui, "copy_verified_package_to_sd", return_value=copied), \
             patch.object(gui, "apply_wizard_markers", side_effect=ValueError("marker changed")):
            result = gui.execute_wizard_plan(self.plan(sd), lambda *_: None)
        self.assertEqual(result.copied, copied)
        self.assertEqual(result.package, Path("verified"))
        self.assertIn("marker changed", result.error)

    def test_apply_markers_rechecks_snapshot_and_serial(self):
        sd = self.snapshot()
        changed = sd.markers._replace(volume_serial=999) if hasattr(sd.markers, "_replace") else gui.SDMarkerSnapshot(sd.root, 999, True, sd.markers.states, {})
        with patch.object(gui, "get_sd_marker_state", return_value=changed), patch.object(gui, "set_sd_marker") as set_marker:
            with self.assertRaises(ValueError):
                gui.apply_wizard_markers(sd, (("DISABLE_GCS", True),))
            set_marker.assert_not_called()

    def create_app(self):
        with patch.object(gui.threading, "Thread"):
            return gui.WizardApp()

    def test_headless_widget_navigation_busy_lock_and_confirmation_no(self):
        app = self.create_app()
        self.assertEqual(app._wizard_step, 1)
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        app._wizard_accept_snapshot(self.snapshot())
        self.assertEqual(app.next_btn.settings["state"], "normal")
        app._wizard_next()
        self.assertEqual(app._wizard_step, 2)
        self.assertTrue(app.install_panel.visible)
        self.assertFalse(app.recovery_panel.visible)
        app.mode_var.set("recovery")
        app.recovery_var.set("UNINSTALL_GCS")
        app._wizard_mode_changed()
        self.assertFalse(app.install_panel.visible)
        self.assertTrue(app.recovery_panel.visible)
        app._wizard_next()
        self.assertEqual(app._wizard_step, 3)
        self.assertFalse(app.advanced.visible)
        app._wizard_toggle_advanced()
        self.assertTrue(app.advanced.visible)
        with patch.object(gui.messagebox, "askyesno", return_value=False) as ask, \
             patch.object(app, "_wizard_execute") as execute:
            app._wizard_next()
            self.assertEqual(ask.call_args.kwargs["default"], gui.messagebox.NO)
            execute.assert_not_called()
        app._running = True
        app._sync_direct_write_controls()
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.assertEqual(app.prev_btn.settings["state"], "disabled")
        self.assertEqual(app.check_btn.settings["state"], "disabled")

    def test_pc_only_and_existing_package_access(self):
        app = self.create_app()
        app._wizard_pc_only()
        self.assertEqual(app._wizard_step, 2)
        app.g80_var.set("source")
        app.out_var.set("output")
        app._builder_input_ok = True
        plan = app._wizard_plan_from_inputs()
        self.assertEqual(plan.mode, "pc")
        self.assertIsNone(plan.sd)
        with patch.object(gui, "build_verified_package", return_value=Path("verified")) as build, \
             patch.object(gui, "recheck_wizard_sd") as check, patch.object(gui, "copy_verified_package_to_sd") as copy:
            result = gui.execute_wizard_plan(plan, lambda *_: None)
            self.assertEqual(result.package, Path("verified"))
            build.assert_called_once()
            check.assert_not_called()
            copy.assert_not_called()
        app._wizard_accept_snapshot(self.snapshot())
        app.existing_var.set(True)
        app.existing_path_var.set("previous")
        app._wizard_input_mode()
        self.assertTrue(app.existing_panel.visible)
        self.assertFalse(app.install_inputs.visible)
        app._builder_input_ok = False
        plan = app._wizard_plan_from_inputs()
        self.assertEqual(plan.mode, "existing")
        with patch.object(gui, "recheck_wizard_sd", return_value=plan.sd), \
             patch.object(gui, "build_verified_package") as build, \
             patch.object(gui, "copy_verified_package_to_sd", return_value=gui.SDWriteResult(plan.sd.root, None, 27)) as copy, \
             patch.object(gui, "apply_wizard_markers"):
            result = gui.execute_wizard_plan(plan, lambda *_: None)
            self.assertEqual(result.package, Path("previous"))
            build.assert_not_called()
            copy.assert_called_once()

    def test_stale_scan_event_ignored(self):
        app = self.create_app()
        app._sd_busy = True
        app._wizard_generation = 7
        app._handle_custom_event("wizard_scan", (6, ["D:\\"], None))
        self.assertTrue(app._sd_busy)
        self.assertNotIn("values", app.sd_combo.settings)


if __name__ == "__main__":
    unittest.main()
