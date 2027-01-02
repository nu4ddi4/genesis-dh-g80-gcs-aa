"""Headless checks for the CustomTkinter 3-screen wizard (no display, no media)."""
import importlib.util
from pathlib import Path
import queue
import sys
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))


CREATED = []


class Widget:
    def __init__(self, master=None, **kw):
        self.master = master
        self.settings = dict(kw)
        self.visible = False
        self.bindings = {}
        self.text = ""
        self.destroyed = False
        self.pack_info = {}
        self.grid_info = {}
        CREATED.append(self)

    def configure(self, *args, **kw):
        if args and isinstance(args[0], dict):
            self.settings.update(args[0])
        self.settings.update(kw)

    config = configure

    def cget(self, key):
        return self.settings.get(key)

    def __getitem__(self, key):
        return self.settings.get(key, 0)

    def __setitem__(self, key, value):
        self.settings[key] = value

    def pack(self, **kw):
        self.visible = True
        self.pack_info = kw

    def grid(self, **kw):
        self.visible = True
        self.grid_info = kw

    def pack_forget(self):
        self.visible = False

    def grid_forget(self):
        self.visible = False

    def grid_remove(self):
        self.visible = False

    def bind(self, seq, func=None, add=None):
        self.bindings[seq] = func

    def unbind(self, seq):
        self.bindings.pop(seq, None)

    def destroy(self):
        self.destroyed = True

    def after(self, *args):
        return "scheduled"

    def after_cancel(self, *args):
        pass

    def title(self, *args):
        self._title = args

    def geometry(self, *args):
        self._geometry = args

    def minsize(self, *args):
        self._minsize = args

    def protocol(self, *args):
        self._protocol = args

    def mainloop(self):
        pass

    def grid_rowconfigure(self, *args, **kw):
        pass

    def grid_columnconfigure(self, *args, **kw):
        pass

    def rowconfigure(self, *args, **kw):
        pass

    def columnconfigure(self, *args, **kw):
        pass

    def winfo_children(self):
        return []

    # CTkProgressBar
    def set(self, value):
        self.settings["value"] = value

    def get(self):
        return self.settings.get("value", 0)

    # CTkTextbox
    def delete(self, *args):
        self.text = ""

    def insert(self, *args):
        self.text += str(args[-1])

    def see(self, *args):
        pass


class Var:
    def __init__(self, value=""):
        self.value = value

    def set(self, value):
        self.value = value

    def get(self):
        return self.value

    def trace_add(self, *args):
        pass


def _widget_class():
    return type("Widget", (Widget,), {})


fake_tk = types.ModuleType("tkinter")
fake_tk.Tk = _widget_class()
fake_tk.StringVar = fake_tk.BooleanVar = Var
fake_tk.ttk = types.SimpleNamespace(**{name: _widget_class() for name in (
    "Frame", "Label", "LabelFrame", "Button", "Separator", "Combobox",
    "Entry", "Radiobutton", "Checkbutton", "Spinbox", "Progressbar", "Style")})
fake_tk.scrolledtext = types.SimpleNamespace(ScrolledText=_widget_class())
fake_tk.filedialog = types.SimpleNamespace(askdirectory=Mock(), asksaveasfilename=Mock())
fake_tk.messagebox = types.SimpleNamespace(
    NO="no", askyesno=Mock(), showerror=Mock(), showinfo=Mock(), showwarning=Mock())

spec = importlib.util.spec_from_file_location("_gui_builder_for_modern_tests", TOOLS / "gui_builder.py")
gui = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"tkinter": fake_tk}):
    spec.loader.exec_module(gui)

fake_ctk = types.ModuleType("customtkinter")
_WIDGET_NAMES = (
    "CTk", "CTkFrame", "CTkLabel", "CTkButton", "CTkEntry", "CTkScrollableFrame",
    "CTkSegmentedButton", "CTkCheckBox", "CTkRadioButton", "CTkProgressBar", "CTkTextbox",
    "CTkToplevel", "CTkScrollbar", "CTkOptionMenu", "CTkComboBox", "CTkSwitch",
)
for _name in _WIDGET_NAMES:
    setattr(fake_ctk, _name, _widget_class())
fake_ctk.StringVar = fake_ctk.BooleanVar = Var
fake_ctk.set_appearance_mode = Mock()
fake_ctk.set_default_color_theme = Mock()

sys.modules["gui_builder"] = gui
spec2 = importlib.util.spec_from_file_location("_modern_ui_headless", TOOLS / "modern_ui.py")
modern = importlib.util.module_from_spec(spec2)
with patch.dict(sys.modules, {"tkinter": fake_tk, "customtkinter": fake_ctk}):
    spec2.loader.exec_module(modern)
sys.modules.pop("gui_builder", None)


def make_release(version="27.2.0"):
    return gui.ReleaseInfo(
        version=version, tag=f"v{version}", notes="",
        release_url=f"{gui.RELEASES_URL}/tag/v{version}",
        exe_url="", exe_size=0, sums_url="", sums_size=0)


class ModernWizardTests(unittest.TestCase):
    def setUp(self):
        fake_ctk.set_appearance_mode.reset_mock()
        for name in ("askyesno", "showerror", "showinfo", "showwarning"):
            getattr(fake_tk.messagebox, name).reset_mock()
        fake_tk.filedialog.askdirectory.reset_mock()
        fake_tk.filedialog.asksaveasfilename.reset_mock()

    def snapshot(self, *, blank=False, badge=None, root="fixture_sd", free=8 * 1024 ** 3, **active):
        root_path = Path(root)
        states = {name: "inactive" for name, *_ in gui.SD_MARKER_ROWS}
        states.update(active)
        marker = None if blank else gui.SDMarkerSnapshot(root_path, 123, True, states, {})
        target = gui.SDWriteTarget(root_path, 123, True, "blank" if blank else "map", free)
        return gui.WizardSD(root_path, 123, True, badge or gui.BADGE_CLEAN, marker, target,
                            "순정 백업 있음", "")

    def create_app(self):
        with patch.object(modern.threading, "Thread"):
            return modern.ModernWizardApp()

    def run_scan(self, app, cards, error=None):
        app._sd_busy = True
        app._wizard_generation += 1
        app._handle_read_event("scan", (app._wizard_generation, cards, error))

    def prepare_install_inputs(self, app):
        app.g80_var.set("source")
        app.out_var.set("output")
        app._builder_input_ok = True

    def test_app_shell_is_scrollable_minsize_and_system_appearance(self):
        app = self.create_app()
        self.assertIsInstance(app.body, fake_ctk.CTkScrollableFrame)
        self.assertEqual(app.body.settings["fg_color"], modern.COLORS["bg"])
        self.assertEqual(app._geometry, ("880x700",))
        self.assertEqual(app._minsize, (720, 580))
        fake_ctk.set_appearance_mode.assert_called_once_with("System")
        self.assertEqual(app._wizard_step, 1)
        self.assertTrue(app.pages[0].visible)
        self.assertFalse(app.pages[1].visible)
        self.assertFalse(app.pages[2].visible)
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.assertEqual(app.prev_btn.settings["state"], "disabled")
        self.assertEqual(app.sd_refresh_btn.settings["text"], "↻ 새로 고침")
        self.assertEqual(app.logs_btn.settings["text"], "진단 로그 ZIP")
        self.assertEqual(app.issue_btn.settings["text"], "문제 제보")
        self.assertEqual(app.check_btn.settings["text"], "SD 검사")
        self.assertEqual(app.pc_only_btn.settings["state"], "normal")
        self.assertEqual(app.update_status_var.get(), "")
        self.assertFalse(app.update_link_btn.visible)

    def test_scan_single_card_auto_selects_renders_pills_and_guide(self):
        app = self.create_app()
        sd = self.snapshot(DISABLE_GCS_ONCE="active", GCS_DIAG="active")
        CREATED.clear()
        self.run_scan(app, [(str(sd.root), sd, None)])
        self.assertIs(app._wizard_sd, sd)
        self.assertEqual(app.sd_var.get(), str(sd.root))
        self.assertEqual(app.sd_state_var.get(), "1회성 순정 부팅 예약됨")
        self.assertEqual(app.sd_backup_var.get(), "있음")
        self.assertIn("자동으로 소모", app.sd_next_var.get())
        self.assertEqual(app.badge_var.get(), gui.BADGE_CLEAN)
        self.assertFalse(app._sd_busy)
        # card shows root + kind pill + badge pill + active marker pills + free space
        texts = [w.settings.get("text") for w in CREATED if w.settings.get("text")]
        self.assertIn(str(sd.root), texts)
        self.assertIn("순정 지도 SD", texts)
        self.assertIn(gui.BADGE_CLEAN, texts)
        self.assertIn("1회성 순정 부팅 (자동 소모)", texts)
        self.assertIn("진단 로그 기록", texts)
        self.assertIn("여유 8.0 GB", texts)
        # With one card selected, SD is installable -> next becomes enabled
        self.assertEqual(app.next_btn.settings["state"], "normal")

    def test_scan_multiple_cards_waits_for_click_and_click_selects(self):
        app = self.create_app()
        first = self.snapshot(root="D:\\")
        second = self.snapshot(root="E:\\", badge=gui.BADGE_INSTALLED, UNINSTALL_GCS="active")
        self.run_scan(app, [("D:\\", first, None), ("E:\\", second, None)])
        self.assertIsNone(app._wizard_sd)
        self.assertEqual(app.badge_var.get(), "SD 카드 선택")
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        # Card widgets bind their click handler to select that card directly.
        self.assertTrue(app._sd_card_widgets)
        bound = [w for w in app._sd_card_widgets if "<Button-1>" in w.bindings]
        self.assertTrue(bound)
        bound[0].bindings["<Button-1>"](None)
        self.assertIsNotNone(app._wizard_sd)
        self.assertEqual(app.sd_var.get(), "D:\\")
        self.assertEqual(app.next_btn.settings["state"], "normal")
        app._select_sd_card("E:\\")
        self.assertEqual(app.sd_var.get(), "E:\\")
        self.assertEqual(app.install_radio.settings["text"], "업데이트 · 재설치")
        self.assertEqual(app.sd_state_var.get(), "완전 복원 요청됨")

    def test_scan_empty_error_and_stale_event(self):
        app = self.create_app()
        self.run_scan(app, [])
        self.assertEqual(app.badge_var.get(), "SD 카드 없음")
        self.assertIn("SD를 PC에 꽂고", app.sd_status_var.get())
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.run_scan(app, [], error="scan failed")
        self.assertEqual(app.badge_var.get(), "SD 확인 실패")
        self.assertEqual(app.sd_status_var.get(), "scan failed")
        # stale generation result is ignored and leaves the busy flag untouched
        app._sd_busy = True
        app._wizard_generation = 7
        app._handle_read_event("scan", (6, [("D:\\", self.snapshot(), None)], None))
        self.assertTrue(app._sd_busy)

    def test_single_card_with_inspect_error_shows_failure(self):
        app = self.create_app()
        self.run_scan(app, [("F:\\", None, "읽기 전용")])
        self.assertEqual(app.badge_var.get(), "SD 확인 실패")
        self.assertEqual(app.sd_status_var.get(), "읽기 전용")
        self.assertIsNone(app._wizard_sd)

    def test_navigation_install_confirm_defaults_no_and_labels(self):
        app = self.create_app()
        sd = self.snapshot()
        app._wizard_accept_snapshot(sd)
        app._wizard_next()
        self.assertEqual(app._wizard_step, 2)
        self.assertTrue(app.pages[1].visible)
        self.assertTrue(app.install_panel.visible)
        self.assertFalse(app.recovery_panel.visible)
        self.assertFalse(app.advanced.visible)
        self.assertEqual(app.advanced_btn.settings["text"], "▸ 고급 옵션")
        app._wizard_toggle_advanced()
        self.assertTrue(app.advanced.visible)
        self.assertEqual(app.advanced_btn.settings["text"], "▾ 고급 옵션")
        # invalid inputs: next stays disabled and summary explains why
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.assertIn("공식 G80", app.summary_var.get())
        self.prepare_install_inputs(app)
        app._wizard_update_summary()
        self.assertEqual(app.next_btn.settings["state"], "normal")
        self.assertEqual(app.next_btn.settings["text"], "SD에 설치 파일 준비 →")
        self.assertEqual(app.next_btn.settings["fg_color"], modern.COLORS["accent"])
        with patch.object(gui.messagebox, "askyesno", return_value=False) as ask, \
             patch.object(app, "_wizard_execute") as execute:
            app._wizard_next()
            self.assertEqual(ask.call_args.kwargs["default"], gui.messagebox.NO)
            self.assertEqual(ask.call_args.args[0], "SD 카드에 쓰기")
            execute.assert_not_called()
        with patch.object(gui.messagebox, "askyesno", return_value=True) as ask, \
             patch.object(app, "_wizard_execute") as execute:
            app._wizard_next()
            execute.assert_called_once()
        # back button returns to screen 1 without rescanning away the card list
        app._wizard_prev()
        self.assertEqual(app._wizard_step, 1)
        self.assertTrue(app.pages[0].visible)

    def test_install_advanced_flags_marker_operations_and_validation(self):
        app = self.create_app()
        sd = self.snapshot(badge=gui.BADGE_INSTALLED, DISABLE_GCS="active")
        app._wizard_accept_snapshot(sd)
        self.assertTrue(app.disable_once_var.get())  # default ON only for patched update
        self.assertFalse(app.clear_recovery_var.get())
        self.assertEqual(app.install_radio.settings["text"], "업데이트 · 재설치")
        app._wizard_next()
        self.prepare_install_inputs(app)
        app._wizard_update_summary()
        self.assertIn("1개 설정됨", app.advanced_btn.settings["text"])
        plan = app._wizard_plan_from_inputs()
        self.assertIn(("DISABLE_GCS_ONCE", True), plan.operations)
        self.assertNotIn(("DISABLE_GCS", False), plan.operations)  # preserved unless cleared
        self.assertIn(gui.ONE_SHOT_FLOW, app.summary_var.get())
        app.clear_recovery_var.set(True)
        app.flag_vars["KEEP_INSTALLER"].set(True)
        app._wizard_update_summary()
        plan = app._wizard_plan_from_inputs()
        self.assertIn(("DISABLE_GCS", False), plan.operations)
        self.assertIn(("KEEP_INSTALLER", True), plan.operations)
        self.assertIn(("DISABLE_GCS_ONCE", True), plan.operations)
        app.disable_once_var.set(False)
        app._wizard_update_summary()
        self.assertNotIn(("DISABLE_GCS_ONCE", True), app._wizard_plan_from_inputs().operations)
        self.assertIn("DISABLE_GCS_ONCE", app.flag_checks)
        self.assertIn("GCS_DIAG", app.flag_checks)
        self.assertIn("RESET_GCS_WATCHDOG", app.flag_checks)

        # validation is debounced, ignores stale generations and only touches state on match
        fresh = self.create_app()
        fresh.after = Mock(return_value="scheduled")
        fresh.after_cancel = Mock()
        fresh.g80_var.set("source")
        fresh._validate_g80_hint()
        self.assertEqual(fresh.g80_check_var.get(), "경로 확인 중…")
        self.assertEqual(fresh.after.call_args.args[0], 250)
        fresh._validation_generation = 5
        fresh._builder_input_ok = False
        fresh._apply_validation(4, True, "stale")
        self.assertFalse(fresh._builder_input_ok)
        self.assertEqual(fresh.g80_check_var.get(), "경로 확인 중…")
        fresh._apply_validation(5, True, "공식 펌웨어 확인됨 (v1.0)")
        self.assertTrue(fresh._builder_input_ok)
        self.assertEqual(fresh.g80_check_var.get(), "공식 펌웨어 확인됨 (v1.0)")

    def test_recovery_three_cards_once_ops_and_destructive_cta(self):
        app = self.create_app()
        sd = self.snapshot(DISABLE_GCS="active", KEEP_INSTALLER="active")
        app._wizard_accept_snapshot(sd)
        app._wizard_next()
        app._choose_mode("recovery")
        self.assertTrue(app.recovery_panel.visible)
        self.assertFalse(app.install_panel.visible)
        self.assertEqual(set(app.recovery_option_cards), set(modern.RECOVERY_CHOICES))
        self.assertEqual(app.recovery_var.get(), "DISABLE_GCS")
        app._choose_recovery("DISABLE_GCS_ONCE")
        self.assertEqual(app.recovery_var.get(), "DISABLE_GCS_ONCE")
        plan = app._wizard_plan_from_inputs()
        self.assertEqual(plan.mode, "recovery")
        self.assertIn(("DISABLE_GCS_ONCE", True), plan.operations)
        self.assertIn(("DISABLE_GCS", False), plan.operations)
        self.assertIn("1회성 순정 부팅 (DISABLE_GCS_ONCE)", app.summary_var.get())
        self.assertIn("임시 순정 모드 (지속형) (DISABLE_GCS)", app.summary_var.get())
        self.assertEqual(app.next_btn.settings["text"], "1회성 순정 부팅 준비 →")
        self.assertEqual(app.next_btn.settings["state"], "normal")
        self.assertEqual(app.next_btn.settings["fg_color"], modern.COLORS["accent"])
        self.assertFalse(app._primary_danger)

        app._choose_recovery("UNINSTALL_GCS")
        self.assertIn("완전 복원 (UNINSTALL_GCS)", app.summary_var.get())
        self.assertEqual(app.next_btn.settings["text"], "완전 제거 준비 →")
        self.assertEqual(app.next_btn.settings["fg_color"], modern.COLORS["danger"])
        self.assertTrue(app._primary_danger)
        with patch.object(gui.messagebox, "askyesno", return_value=False) as ask, \
             patch.object(app, "_wizard_execute") as execute:
            app._wizard_next()
            self.assertEqual(ask.call_args.kwargs["default"], gui.messagebox.NO)
            self.assertEqual(ask.call_args.args[0], "완전 복원 — 되돌리기 어려움")
            execute.assert_not_called()

    def test_recovery_once_unavailable_when_uninstall_active(self):
        app = self.create_app()
        sd = self.snapshot(UNINSTALL_GCS="active")
        self.assertFalse(modern.recovery_once_offered(sd))
        app._wizard_accept_snapshot(sd)
        app._wizard_next()
        app._choose_mode("recovery")
        _card, once_radio = app.recovery_option_cards["DISABLE_GCS_ONCE"]
        self.assertEqual(once_radio.settings["state"], "disabled")
        app._choose_recovery("DISABLE_GCS_ONCE")
        self.assertEqual(app.recovery_var.get(), "DISABLE_GCS")
        self.assertFalse(app.disable_once_var.get())
        self.assertEqual(app.flag_checks["DISABLE_GCS_ONCE"].settings["state"], "disabled")

    def test_recovery_inline_flags_gcs_diag_off_and_watchdog_locked_when_active(self):
        app = self.create_app()
        sd = self.snapshot(GCS_DIAG="active", RESET_GCS_WATCHDOG="active")
        app._wizard_accept_snapshot(sd)
        self.assertTrue(app.flag_vars["GCS_DIAG"].get())
        self.assertTrue(app.flag_vars["RESET_GCS_WATCHDOG"].get())
        app._wizard_next()
        app._choose_mode("recovery")
        self.assertEqual(app.recovery_diag_check.settings["state"], "normal")
        self.assertEqual(app.recovery_watchdog_check.settings["state"], "disabled")
        self.assertEqual(app.recovery_diag_check.settings["text"], "진단 로그 기록 (GCS_DIAG)")
        app.flag_vars["GCS_DIAG"].set(False)
        app._wizard_update_summary()
        self.assertIn(("GCS_DIAG", False), app._wizard_plan_from_inputs().operations)
        self.assertIn("진단 로그 기록 (GCS_DIAG)", app.summary_var.get())

    def test_pc_only_and_existing_package_inputs(self):
        app = self.create_app()
        app._wizard_pc_only()
        self.assertEqual(app._wizard_step, 2)
        self.assertTrue(app._pc_only)
        self.assertFalse(app.mode_cards.visible)
        self.assertTrue(app.install_panel.visible)
        self.assertEqual(app.target_summary_var.get(), "PC에서만 만들기 · SD 변경 없음")
        self.assertEqual(app.next_btn.settings["text"], "PC에 설치 파일 만들기 →")
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.prepare_install_inputs(app)
        app._wizard_update_summary()
        plan = app._wizard_plan_from_inputs()
        self.assertEqual(plan.mode, "pc")
        self.assertIsNone(plan.sd)
        self.assertEqual(plan.operations, ())
        self.assertEqual(app.next_btn.settings["text"], "PC에 설치 파일 만들기 →")
        self.assertEqual(app.next_btn.settings["state"], "normal")

        other = self.create_app()
        other._wizard_accept_snapshot(self.snapshot())
        other._wizard_next()
        other.existing_var.set(True)
        other.existing_path_var.set("previous")
        other._wizard_input_mode()
        self.assertTrue(other.existing_panel.visible)
        self.assertFalse(other.install_inputs.visible)
        other._builder_input_ok = False
        plan = other._wizard_plan_from_inputs()
        self.assertEqual(plan.mode, "existing")
        self.assertEqual(plan.source, "previous")
        self.assertEqual(plan.operations, ())

    def test_custom_dpi_and_segment_defaults(self):
        app = self.create_app()
        self.assertEqual(app.dpi_label_var.get(), "190 권장")
        self.assertIsNone(app._selected_dpi())
        app.dpi_label_var.set("240 순정")
        self.assertEqual(app._selected_dpi(), 240)
        app.dpi_label_var.set("직접 입력")
        app._toggle_custom_dpi()
        self.assertEqual(app.custom_entry.settings["state"], "normal")
        app.custom_dpi_var.set("205")
        self.assertEqual(app._selected_dpi(), 205)
        app.custom_dpi_var.set("999")
        with self.assertRaises(ValueError):
            app._selected_dpi()
        app.custom_dpi_var.set("abc")
        with self.assertRaises(ValueError):
            app._selected_dpi()

    def test_execute_progress_morphs_into_calm_completion_and_details(self):
        app = self.create_app()
        sd = self.snapshot()
        app._wizard_accept_snapshot(sd)
        app._wizard_next()
        self.prepare_install_inputs(app)
        app._wizard_update_summary()
        plan = app._wizard_plan_from_inputs()
        with patch.object(modern.threading, "Thread"):
            app._wizard_execute(plan)
        self.assertEqual(app._wizard_step, 3)
        self.assertEqual(app.wizard_title.get(), "준비 중")
        self.assertTrue(app.progress_view.visible)
        self.assertFalse(app.done_view.visible)
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.assertEqual(app.next_btn.settings["text"], "작업 중…")
        self.assertEqual(app.prev_btn.settings["state"], "disabled")
        app._events.put(("progress", (45, "SD에 복사·검증 중")))
        app._poll_events()
        self.assertAlmostEqual(app.progress.get(), 0.45)
        self.assertEqual(app.status_var.get(), "45% · SD에 복사·검증 중")
        self.assertIn("SD에 복사·검증 중", app.log_box.text)
        copied = gui.SDWriteResult(sd.root, Path("backup"), 27)
        app._events.put(("result", gui.WizardResult(Path("pkg"), copied, "", None)))
        app._poll_events()
        self.assertTrue(app._work_done)
        self.assertFalse(app.progress_view.visible)
        self.assertTrue(app.done_view.visible)
        self.assertEqual(app.wizard_title.get(), "완료")
        self.assertEqual(app.done_title_var.get(), "완료")
        self.assertEqual(app.done_icon.settings["text"], "✓")
        self.assertTrue(app.next_steps_frame.visible)
        self.assertIn("1. SD 꽂고 시동", app.next_steps_var.get())
        self.assertEqual(app.details_toggle.settings["text"], "▸ 자세히 보기")
        self.assertTrue(app.details_toggle.visible)
        self.assertFalse(app.details_frame.visible)
        self.assertEqual(app.open_btn.settings["state"], "normal")
        self.assertEqual(app.preserved_btn.settings["state"], "disabled")
        self.assertEqual(app.backup_btn.settings["state"], "normal")
        self.assertEqual(app.next_btn.settings["text"], "처음으로")
        self.assertEqual(app.next_btn.settings["state"], "normal")
        app._wizard_toggle_details()
        self.assertTrue(app.details_frame.visible)
        self.assertEqual(app.details_toggle.settings["text"], "▾ 자세히 보기")
        app._wizard_toggle_details()
        self.assertFalse(app.details_frame.visible)
        self.assertEqual(app.details_toggle.settings["text"], "▸ 자세히 보기")
        # restart resets state and rescans
        with patch.object(app, "_wizard_scan") as scan:
            app._wizard_next()
            scan.assert_called_once()
        self.assertEqual(app._wizard_step, 1)
        self.assertIsNone(app._wizard_sd)
        self.assertFalse(app._work_done)

    def test_execute_failure_opens_details_and_keeps_safety_message(self):
        app = self.create_app()
        app._wizard_active_plan = gui.WizardPlan(self.snapshot(), "recovery", "DISABLE_GCS",
                                                  "", "", None, ())
        app._running = True
        app._wizard_step = 3
        app._work_done = False
        with patch.object(gui.messagebox, "showerror") as error:
            app._events.put(("result", gui.WizardResult(None, None, "SD 카드가 바뀜", None)))
            app._poll_events()
            error.assert_called_once()
            self.assertIn("SD를 차에 꽂지 마세요", error.call_args.args[1])
        self.assertTrue(app._work_done)
        self.assertEqual(app.wizard_title.get(), "작업 중단")
        self.assertEqual(app.done_icon.settings["text"], "✕")
        self.assertIn("작업 중단", app.status_var.get())
        self.assertFalse(app.next_steps_frame.visible)
        self.assertTrue(app.details_frame.visible)
        self.assertEqual(app.details_toggle.settings["text"], "▾ 자세히 보기")
        self.assertEqual(app.next_btn.settings["text"], "처음으로")
        self.assertEqual(app.next_btn.settings["state"], "normal")
        # a failure never offers an unverified folder as a completed build
        self.assertEqual(app.open_btn.settings["state"], "disabled")

    def test_busy_lock_disables_controls_and_stale_read_event_is_ignored(self):
        app = self.create_app()
        sd = self.snapshot()
        app._wizard_accept_snapshot(sd)
        with patch.object(modern.threading, "Thread"):
            app._wizard_read_job("inspect", lambda: sd)
        generation = app._wizard_generation
        self.assertTrue(app._sd_busy)
        self.assertEqual(app.next_btn.settings["state"], "disabled")
        self.assertEqual(app.prev_btn.settings["state"], "disabled")
        self.assertEqual(app.check_btn.settings["state"], "disabled")
        self.assertEqual(app.sd_refresh_btn.settings["state"], "disabled")
        self.assertEqual(app.update_btn.settings["state"], "disabled")
        app._handle_read_event("inspect", (generation - 1, sd, None))  # stale
        self.assertTrue(app._sd_busy)
        app._handle_read_event("inspect", (generation, sd, None))
        self.assertFalse(app._sd_busy)
        self.assertEqual(app.next_btn.settings["state"], "normal")

    def test_sd_diagnostics_and_log_zip_use_volume_serial_recheck(self):
        app = self.create_app()
        sd = self.snapshot()
        app._wizard_accept_snapshot(sd)
        # volume serial changed mid-check -> worker raises, no result is shown
        with patch.object(gui, "_sd_volume_info", return_value=(sd.root, 999, True)), \
             patch.object(modern.threading, "Thread") as thread:
            app._check_sd_card()
            thread.call_args.kwargs["target"]()
            kind, payload = app._events.get_nowait()
        self.assertEqual(kind, "diagnostic")
        self.assertIn("바뀌었습니다", payload[2])
        app._handle_read_event(kind, payload)
        fake_tk.messagebox.showerror.assert_called_once()

        with patch.object(gui, "_sd_volume_info", return_value=(sd.root, sd.serial, True)), \
             patch.object(gui, "check_sd_card", return_value=(True, ["FAT32", "정상"])), \
             patch.object(modern.threading, "Thread") as thread:
            app._check_sd_card()
            thread.call_args.kwargs["target"]()
            kind, payload = app._events.get_nowait()
        app._handle_read_event(kind, payload)
        fake_tk.messagebox.showinfo.assert_called_with("SD 검사 결과", "FAT32\n정상")

        fake_tk.filedialog.asksaveasfilename.return_value = "/tmp/bug_report.zip"
        with patch.object(gui, "_sd_volume_info", return_value=(sd.root, sd.serial, True)), \
             patch.object(gui, "collect_bug_report_zip", return_value=(Path("/tmp/bug_report.zip"), ["a", "b"])), \
             patch.object(modern.threading, "Thread") as thread:
            app._collect_logs()
            thread.call_args.kwargs["target"]()
            kind, payload = app._events.get_nowait()
        self.assertEqual(kind, "logzip")
        app._handle_read_event(kind, payload)
        fake_tk.messagebox.showinfo.assert_called_with(
            "진단 로그 ZIP 완료", "전화번호 마스킹 · 2개 파일\n/tmp/bug_report.zip")

    def test_update_link_only_for_newer_release_manual_click_opens_official_page(self):
        app = self.create_app()
        with patch.object(modern.webbrowser, "open", return_value=True) as browser:
            release = make_release("27.2.0")
            app._handle_update_check(False, release, None)
            browser.assert_not_called()
            self.assertTrue(app.update_link_btn.visible)
            self.assertEqual(app.update_link_btn.settings["text"], "릴리스 열기")
            self.assertEqual(app.update_status_var.get(), "새 버전 v27.2.0")
            app._open_release_link()
            browser.assert_called_once_with(release.release_url)
            browser.reset_mock()
            # manual check with no newer release still opens the official list
            app._handle_update_check(True, None, None)
            self.assertEqual(app.update_status_var.get(), "최신 버전")
            browser.assert_called_once_with(gui.RELEASES_URL)
            browser.reset_mock()
            app._handle_update_check(True, None, "offline")
            self.assertEqual(app.update_status_var.get(), "확인 실패")
            browser.assert_called_once_with(gui.RELEASES_URL)
        # manual check during a busy SD job is deferred until idle
        with patch.object(modern.webbrowser, "open", return_value=True) as browser:
            app._sd_busy = True
            app._handle_update_check(True, make_release("27.2.1"), None)
            browser.assert_not_called()
            self.assertEqual(app._pending_update_url, f"{gui.RELEASES_URL}/tag/v27.2.1")
            app._sd_busy = False
            app._offer_pending_release()
            browser.assert_called_once_with(f"{gui.RELEASES_URL}/tag/v27.2.1")

    def test_update_check_rejects_foreign_release_url(self):
        app = self.create_app()
        release = gui.ReleaseInfo(version="99.0.0", tag="v99.0.0", notes="",
                                  release_url="https://evil.example/x", exe_url="",
                                  exe_size=0, sums_url="", sums_size=0)
        with patch.object(modern.webbrowser, "open", return_value=True) as browser:
            app._handle_update_check(True, release, None)
            browser.assert_called_once_with(gui.RELEASES_URL)

    def test_close_policy_requires_confirmation_default_no_while_running(self):
        app = self.create_app()
        app.destroy = Mock()
        app._running = True
        with patch.object(gui.messagebox, "askyesno", side_effect=[False, True]) as ask:
            app._on_close()
            self.assertEqual(ask.call_args.kwargs["default"], gui.messagebox.NO)
            app.destroy.assert_not_called()
            app._on_close()
            app.destroy.assert_called_once()

    def test_pure_recovery_helpers(self):
        sd = self.snapshot()
        self.assertTrue(modern.recovery_once_offered(sd))
        ops = modern.recovery_marker_operations(sd, "DISABLE_GCS_ONCE", {"GCS_DIAG": True})
        self.assertEqual(ops, (("DISABLE_GCS_ONCE", True), ("GCS_DIAG", True)))
        plan = gui.WizardPlan(sd, "recovery", "DISABLE_GCS_ONCE", "", "", None, ops)
        summary = modern.plan_summary(plan)
        self.assertIn("1회성 순정 부팅 (DISABLE_GCS_ONCE)", summary)
        self.assertIn(gui.ONE_SHOT_FLOW, summary)
        steps = modern.plan_next_steps(plan)
        self.assertIn("1회만 순정 화면", steps)
        self.assertIn("자동으로 사라져", steps)
        blocked = self.snapshot(KEEP_INSTALLER="blocked")
        with self.assertRaises(ValueError):
            modern.recovery_marker_operations(blocked, "DISABLE_GCS_ONCE", {})
        with self.assertRaises(ValueError):
            modern.recovery_marker_operations(self.snapshot(blank=True), "DISABLE_GCS_ONCE", {})
        with self.assertRaises(ValueError):
            modern.recovery_marker_operations(sd, "BOGUS", {})
        # legacy recovery choices keep their exact old behaviour
        installed = self.snapshot(DISABLE_GCS="active", KEEP_INSTALLER="active")
        self.assertEqual(
            modern.recovery_marker_operations(installed, "UNINSTALL_GCS", {"GCS_DIAG": True}),
            (("UNINSTALL_GCS", True), ("DISABLE_GCS", False), ("KEEP_INSTALLER", False),
             ("GCS_DIAG", True)))

    def test_packaging_workflows_pin_and_bundle_customtkinter(self):
        release = (ROOT / ".github/workflows/release.yml").read_text()
        ci = (ROOT / ".github/workflows/ci.yml").read_text()
        if "customtkinter==6.0.0" not in release:
            self.skipTest("workflow upload pending: GitHub App token lacks workflows permission")
        self.assertIn("customtkinter==6.0.0", release)
        self.assertIn("--collect-all customtkinter", release)
        self.assertIn("--hidden-import modern_ui", release)
        self.assertIn("tools/modern_ui.py", release)
        self.assertIn("customtkinter==6.0.0", ci)


if __name__ == "__main__":
    unittest.main()
