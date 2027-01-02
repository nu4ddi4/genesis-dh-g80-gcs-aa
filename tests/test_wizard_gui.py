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
        return gui.WizardSD(root, 123, True, gui.BADGE_CLEAN, marker, target,
                            "아직 백업 없음 — 설치할 때 자동 저장돼요",
                            "차량 순정 버전 정보 없음 — 업데이트가 인식되지 않을 수 있습니다" if blank else "")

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
        self.assertEqual(result.badge, gui.BADGE_CLEAN)
        self.assertIn("차량 순정 버전 정보 없음", result.warning)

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
        sd = self.snapshot(DISABLE_GCS="active", RESET_GCS_WATCHDOG="active")
        self.assertEqual(self.plan(sd).operations, ())
        self.assertIn("임시 순정 모드 (지속형) (DISABLE_GCS)", gui.wizard_summary(self.plan(sd)))
        self.assertEqual(self.plan(sd, clear=True).operations, (("DISABLE_GCS", False),))
        self.assertNotIn(("RESET_GCS_WATCHDOG", False), self.plan(sd).operations)

    def test_gcs_diag_can_be_turned_off_when_active(self):
        sd = self.snapshot(GCS_DIAG="active")
        self.assertEqual(self.plan(sd, flags={"GCS_DIAG": False}).operations, (("GCS_DIAG", False),))
        self.assertEqual(self.plan(sd, flags={"GCS_DIAG": True}).operations, ())
        summary = gui.wizard_summary(self.plan(sd, flags={"GCS_DIAG": False}))
        self.assertIn("꺼질 옵션: 진단 로그 기록 (GCS_DIAG)", summary)
        app = self.create_app()
        app._wizard_accept_snapshot(sd)
        self.assertTrue(app.flag_vars["GCS_DIAG"].get())
        self.assertEqual(app.flag_checks["GCS_DIAG"].settings["text"], "진단 로그 기록 (GCS_DIAG)")
        self.assertEqual(app.flag_checks["GCS_DIAG"].settings["state"], "normal")
        app.flag_vars["GCS_DIAG"].set(False)
        app._builder_input_ok = True
        self.assertEqual(app._wizard_plan_from_inputs().operations, (("GCS_DIAG", False),))

    def test_recovery_exclusive_and_flags(self):
        sd = self.snapshot(DISABLE_GCS="active", KEEP_INSTALLER="active")
        plan = self.plan(sd, mode="recovery", recovery="UNINSTALL_GCS", flags={"GCS_DIAG": True})
        self.assertEqual(plan.operations, (("UNINSTALL_GCS", True), ("DISABLE_GCS", False),
                                           ("KEEP_INSTALLER", False), ("GCS_DIAG", True)))
        self.assertIn("완전 복원 (UNINSTALL_GCS)", gui.wizard_summary(plan))
        self.assertIn("진단 로그 기록 (GCS_DIAG)", gui.wizard_summary(plan))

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

    def test_sd_guide_translates_states_backup_and_next_step(self):
        clean = self.snapshot()._replace(backup="순정 백업 있음")
        self.assertEqual(gui.wizard_sd_guide(clean)[0], "처음 쓰는 순정 SD")
        self.assertIn("있음", gui.wizard_sd_guide(clean)[1])
        self.assertIn("설치 파일", gui.wizard_sd_guide(clean)[2])

        installed = self.snapshot()._replace(badge=gui.BADGE_INSTALLED)
        current, _backup, nxt = gui.wizard_sd_guide(installed)
        self.assertEqual(current, "설치 파일 있음")
        self.assertIn("업데이트", nxt)

        temp = self.snapshot(DISABLE_GCS="active")
        current, _backup, nxt = gui.wizard_sd_guide(temp)
        self.assertEqual(current, "임시 순정 모드 켜짐")
        self.assertIn("기존 순정·삭제 설정 해제", nxt)

        full = self.snapshot(UNINSTALL_GCS="active")
        self.assertEqual(gui.wizard_sd_guide(full)[0], "완전 복원 요청됨")
        self.assertIn("복원이 시작", gui.wizard_sd_guide(full)[2])

        readonly = self.snapshot()._replace(writable=False)
        self.assertIn("읽기 전용", gui.wizard_sd_guide(readonly)[2])

        for raw, expected in (
            ("순정 백업 확인 필요", "확인 필요"),
            ("아직 백업 없음 — 설치할 때 자동 저장돼요", "설치 시 자동 저장"),
            ("아직 백업 없음 — 자동 저장할 순정 파일이 없어요", "자동 저장 불가"),
        ):
            backup = gui.wizard_sd_guide(self.snapshot()._replace(backup=raw))[1]
            self.assertIn(expected, backup)

    def test_next_steps_are_tailored_per_mode(self):
        sd = self.snapshot()
        pc = gui.wizard_next_steps(gui.WizardPlan(None, "pc", "", "source", "output", None, ()))
        self.assertIn("PC에 설치 파일", pc)
        self.assertIn("순정 SD를 따로 백업", pc)
        install = gui.wizard_next_steps(self.plan(sd))
        self.assertEqual(install, "1. SD 꽂고 시동\n2. [업데이트] 실행\n3. 재시동 (새 G80 적용)")
        temp = gui.wizard_next_steps(self.plan(sd, mode="recovery", recovery="DISABLE_GCS"))
        self.assertIn("순정 화면으로 켜집니다", temp)
        self.assertIn("기존 순정·삭제 설정 해제", temp)
        full = gui.wizard_next_steps(self.plan(sd, mode="recovery", recovery="UNINSTALL_GCS"))
        self.assertIn("복원이 시작", full)
        self.assertIn("정비 지원", full)

    def test_summary_uses_plain_korean_labels_for_all_modes(self):
        sd = self.snapshot()
        install = gui.wizard_summary(self.plan(sd))
        for label in ("대상 SD:", "할 일:", "순정 백업:", "켜질 옵션:", "꺼질 옵션:"):
            self.assertIn(label, install)
        self.assertIn("처음 쓰는 순정 SD", install)
        self.assertNotIn("PC 검증본", install)
        self.assertNotIn("AppUpgrade", install)
        pc = gui.wizard_summary(gui.WizardPlan(None, "pc", "", "source", "output", 190, ()))
        self.assertIn("PC에만 설치 파일 만들기", pc)
        self.assertIn("SD 미변경", pc)

    def test_headless_friendly_copy_empty_state_summary_and_next_steps(self):
        self.assertNotIn(gui.__version__, gui.APP_TITLE)
        app = self.create_app()
        self.assertEqual(app.update_status_var.get(), "")
        self.assertEqual(app.check_btn.settings["text"], "SD 검사")
        self.assertEqual(app.logs_btn.settings["text"], "진단 로그 ZIP")
        self.assertEqual(app.issue_btn.settings["text"], "문제 제보")
        self.assertEqual(app.prev_btn.settings["text"], "← 이전")
        self.assertEqual(app.next_btn.settings["text"], "다음 →")
        self.assertEqual(app.open_btn.settings["text"], "완성 폴더 열기")
        self.assertEqual(app.preserved_btn.settings["text"], "보존된 폴더 열기")
        self.assertEqual(app.backup_btn.settings["text"], "SD 백업 폴더 열기")
        self.assertEqual(app.details_toggle.settings["text"], "▸ 폴더 · 로그 보기")
        self.assertFalse(app.details_frame.visible)
        self.assertFalse(app.preserved_btn.visible)
        app.details_toggle.pack()
        app._wizard_toggle_details()
        self.assertTrue(app.details_frame.visible)
        self.assertEqual(app.details_toggle.settings["text"], "▾ 폴더 · 로그 보기")
        app._wizard_toggle_details()
        self.assertFalse(app.details_frame.visible)
        self.assertEqual(app.details_toggle.settings["text"], "▸ 폴더 · 로그 보기")

        app._sd_busy = True
        app._wizard_generation = 3
        app._handle_custom_event("wizard_scan", (3, [], None))
        self.assertEqual(app.badge_var.get(), "SD 카드 없음")
        self.assertEqual(app.sd_status_var.get(),
                         "SD를 PC에 꽂고 [새로 고침]을 누르세요. 안 보이면 [직접 선택…].")

        app._wizard_accept_snapshot(self.snapshot(DISABLE_GCS="active"))
        self.assertEqual(app.sd_state_var.get(), "임시 순정 모드 켜짐")
        self.assertIn("없음", app.sd_backup_var.get())
        self.assertIn("기존 순정·삭제 설정 해제", app.sd_next_var.get())

        app._wizard_active_plan = self.plan(self.snapshot())
        with patch.object(gui.messagebox, "showinfo"):
            app._handle_custom_event("wizard_result", gui.WizardResult(Path("pkg"), None, "", None))
        self.assertTrue(app._work_done)
        self.assertTrue(app.next_steps_frame.visible)
        self.assertIn("1. SD 꽂고 시동", app.next_steps_var.get())
        self.assertEqual(app.wizard_title.get(), "4. 완료")
        self.assertEqual(app.wizard_subtitle.get(), "")
        self.assertFalse(app.progress_status_label.visible)
        self.assertTrue(app.details_toggle.visible)
        self.assertFalse(app.details_frame.visible)
        self.assertTrue(app.open_btn.visible)
        self.assertFalse(app.preserved_btn.visible)

        failed = self.create_app()
        failed._wizard_active_plan = self.plan(self.snapshot())
        with patch.object(gui.messagebox, "showerror"):
            failed._handle_custom_event("wizard_result", gui.WizardResult(None, None, "중단", None))
        self.assertFalse(failed.next_steps_frame.visible)
        self.assertIn("작업 중단", failed.status_var.get())
        self.assertTrue(failed.details_frame.visible)

    def test_disable_once_default_on_only_for_already_patched_update(self):
        clean = self.snapshot()
        self.assertFalse(gui.disable_once_default_on(clean))
        installed = clean._replace(badge=gui.BADGE_INSTALLED)
        self.assertTrue(gui.disable_once_default_on(installed))
        temp = clean._replace(badge=gui.BADGE_TEMP_STOCK)
        self.assertFalse(gui.disable_once_default_on(temp))
        full = self.snapshot(UNINSTALL_GCS="active")._replace(badge=gui.BADGE_INSTALLED)
        self.assertFalse(gui.disable_once_default_on(full))
        active_once = self.snapshot(DISABLE_GCS_ONCE="active")
        self.assertTrue(gui.disable_once_default_on(active_once))

    def test_installed_update_creates_one_shot_but_not_persistent_disable(self):
        sd = self.snapshot()._replace(badge=gui.BADGE_INSTALLED)
        plan = self.plan(sd, flags={"DISABLE_GCS_ONCE": True})
        self.assertIn(("DISABLE_GCS_ONCE", True), plan.operations)
        self.assertNotIn(("DISABLE_GCS", True), plan.operations)
        summary = gui.wizard_summary(plan)
        self.assertIn(gui.ONE_SHOT_FLOW, summary)
        self.assertIn("1회성 순정 부팅 (자동 소모) (DISABLE_GCS_ONCE)", summary)
        self.assertIn("임시 순정 모드", gui.MARKER_LABELS["DISABLE_GCS"])
        self.assertEqual(gui.ONE_SHOT_FLOW,
                         "1. SD 꽂고 시동 (1회 순정 부팅) → 2. [업데이트] 실행 → 3. 재시동 (새 G80 적용)")
        self.assertEqual(gui.wizard_next_steps(plan),
                         "1. SD 꽂고 시동 (1회 순정 부팅)\n2. [업데이트] 실행\n3. 재시동 (새 G80 적용)")
        # Unpatched stock SD keeps the generic checklist and never adds the marker on its own.
        clean_plan = self.plan(self.snapshot())
        self.assertNotIn(("DISABLE_GCS_ONCE", True), clean_plan.operations)
        self.assertNotIn("1회 순정 부팅", gui.wizard_next_steps(clean_plan))

    def test_one_shot_toggle_clear_and_active_marker_keeps_flow(self):
        sd = self.snapshot(DISABLE_GCS_ONCE="active")._replace(badge=gui.BADGE_INSTALLED)
        self.assertEqual(self.plan(sd, flags={"DISABLE_GCS_ONCE": False}).operations,
                         (("DISABLE_GCS_ONCE", False),))
        self.assertEqual(self.plan(sd, flags={"DISABLE_GCS_ONCE": True}).operations, ())
        active_plan = self.plan(sd, flags={"DISABLE_GCS_ONCE": True})
        self.assertIn(gui.ONE_SHOT_FLOW, gui.wizard_summary(active_plan))
        self.assertIn("1회 순정 부팅", gui.wizard_next_steps(active_plan))
        cleared = self.plan(sd, flags={"DISABLE_GCS_ONCE": False})
        self.assertNotIn(gui.ONE_SHOT_FLOW, gui.wizard_summary(cleared))
        recovery = self.plan(self.snapshot(), mode="recovery", recovery="DISABLE_GCS",
                             flags={"DISABLE_GCS_ONCE": True})
        self.assertNotIn(("DISABLE_GCS_ONCE", True), recovery.operations)

    def test_wizard_app_sets_default_and_advanced_option_toggles_same_marker(self):
        guarded = self.create_app()
        guarded._wizard_accept_snapshot(self.snapshot()._replace(badge=gui.BADGE_INSTALLED))
        self.assertTrue(guarded.disable_once_var.get())
        self.assertFalse(guarded.flag_vars["KEEP_INSTALLER"].get())
        self.assertIn("DISABLE_GCS_ONCE", guarded.flag_checks)
        guarded._wizard_next()
        guarded.g80_var.set("source")
        guarded.out_var.set("output")
        guarded._builder_input_ok = True
        guarded._wizard_next()
        self.assertEqual(guarded._wizard_step, 3)
        self.assertIn(gui.ONE_SHOT_FLOW, guarded.summary_var.get())
        # The Step 3 advanced options checkbox shares the same variable.
        guarded.disable_once_var.set(False)
        guarded._wizard_update_summary()
        self.assertNotIn(gui.ONE_SHOT_FLOW, guarded.summary_var.get())
        guarded.disable_once_var.set(True)
        guarded._wizard_update_summary()
        self.assertIn(gui.ONE_SHOT_FLOW, guarded.summary_var.get())
        self.assertIn("1회성 순정 부팅", guarded.flag_checks["DISABLE_GCS_ONCE"].settings["text"])

        clean_app = self.create_app()
        clean_app._wizard_accept_snapshot(self.snapshot())
        self.assertFalse(clean_app.disable_once_var.get())
        # Explicit toggle is still offered (unchecked) for an ordinary install target.
        self.assertEqual(clean_app.disable_once.settings["state"], "normal")
        clean_app._wizard_next()
        clean_app.g80_var.set("source")
        clean_app.out_var.set("output")
        clean_app._builder_input_ok = True
        clean_app._wizard_next()
        self.assertEqual(clean_app._wizard_step, 3)
        self.assertNotIn(gui.ONE_SHOT_FLOW, clean_app.summary_var.get())
        self.assertEqual(clean_app.flag_checks["DISABLE_GCS_ONCE"].settings["state"], "normal")
        clean_app.disable_once_var.set(True)
        clean_app._wizard_update_summary()
        self.assertIn(("DISABLE_GCS_ONCE", True), clean_app._wizard_plan.operations)
        self.assertIn(gui.ONE_SHOT_FLOW, clean_app.summary_var.get())
        full_app = self.create_app()
        full_app._wizard_accept_snapshot(self.snapshot(UNINSTALL_GCS="active"))
        self.assertFalse(full_app.disable_once_var.get())
        self.assertEqual(full_app.disable_once.settings["state"], "disabled")
        temp_app = self.create_app()
        temp_app._wizard_accept_snapshot(self.snapshot(DISABLE_GCS="active"))
        self.assertFalse(temp_app.disable_once_var.get())
        self.assertEqual(temp_app.disable_once.settings["state"], "normal")

    def test_marker_controls_expose_one_shot_and_distinguish_persistent(self):
        rows = {name: (desc, can_clear) for name, desc, can_clear in gui.SD_MARKER_ROWS}
        self.assertIn("DISABLE_GCS_ONCE", rows)
        self.assertTrue(rows["DISABLE_GCS_ONCE"][1])
        self.assertIn("1회성", rows["DISABLE_GCS_ONCE"][0])
        self.assertIn("지속형 DISABLE_GCS와 다름", rows["DISABLE_GCS_ONCE"][0])
        self.assertIn("지속형", rows["DISABLE_GCS"][0])
        self.assertIn("1회성", gui.MARKER_LABELS["DISABLE_GCS_ONCE"])
        self.assertNotIn("1회성", gui.MARKER_LABELS["DISABLE_GCS"])
        once = self.snapshot(DISABLE_GCS_ONCE="active")
        current, _backup, nxt = gui.wizard_sd_guide(once)
        self.assertIn("1회성", current)
        self.assertIn("자동으로 소모", nxt)
        self.assertIn("1회성", gui.wizard_summary(self.plan(once)))

    def test_action_button_labels_follow_the_chosen_work(self):
        app = self.create_app()
        app._wizard_accept_snapshot(self.snapshot())
        app._wizard_next()
        app.g80_var.set("source")
        app.out_var.set("output")
        app._builder_input_ok = True
        app._wizard_next()
        self.assertEqual(app._wizard_step, 3)
        self.assertEqual(app.next_btn.settings["text"], "SD에 설치 파일 준비 →")
        app.mode_var.set("recovery")
        app.recovery_var.set("DISABLE_GCS")
        app._wizard_update_summary()
        self.assertEqual(app.next_btn.settings["text"], "복구 파일 SD에 쓰기 →")
        pc = self.create_app()
        pc._wizard_pc_only()
        pc.g80_var.set("source")
        pc.out_var.set("output")
        pc._builder_input_ok = True
        pc._wizard_next()
        self.assertEqual(pc.next_btn.settings["text"], "PC에 설치 파일 만들기 →")


if __name__ == "__main__":
    unittest.main()
