#!/usr/bin/env python3
"""Modern CustomTkinter wizard for Genesis DH -> G80 2018 GCS + Android Auto.

Ground-up 3-screen redesign (Fluent 2 / Windows 11 utility style) that replaces
the ttk wizard window while leaving every safety rule in ``builder_workflow``,
``builder_updater`` and ``gui_builder`` untouched:

  1. SD 선택 (Home)       - detected removable FAT32 SD cards as clickable cards
  2. 작업 선택 & 설정     - one calm scrollable settings card per mode
  3. 실행 · 완료          - centred progress that morphs into a calm 완료 card

All correctness-critical work (volume serial recheck, FAT32/removable checks,
confirmation prompts with default NO, marker operations, safe backup handling)
still runs through the unchanged helpers in ``gui_builder.py`` and
``builder_workflow.py``.
"""

from __future__ import annotations

import queue
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path

import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog, messagebox

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import gui_builder as legacy  # noqa: E402  (pure logic + unchanged safety helpers)

# ---------------------------------------------------------------------------
# Design tokens (Windows 11 / Fluent 2 inspired, light & dark tuples)
# ---------------------------------------------------------------------------
COLORS = {
    "bg": ("#F3F4F6", "#18181B"),
    "card": ("#FFFFFF", "#242429"),
    "card_alt": ("#F9FAFB", "#1F1F24"),
    "card_hover": ("#F3F4F6", "#2C2C33"),
    "border": ("#E5E7EB", "#32323A"),
    "border_strong": ("#D1D5DB", "#3F3F46"),
    "accent": "#2563EB",
    "accent_hover": "#1D4ED8",
    "accent_soft": ("#EFF6FF", "#1E293B"),
    "danger": "#DC2626",
    "danger_hover": "#B91C1C",
    "danger_soft": ("#FEF2F2", "#3B1D1D"),
    "warning": ("#B45309", "#FBBF24"),
    "warning_soft": ("#FFFBEB", "#3A2E12"),
    "success": ("#15803D", "#4ADE80"),
    "success_solid": "#16A34A",
    "success_soft": ("#F0FDF4", "#14301F"),
    "text": ("#111827", "#F4F4F5"),
    "muted": ("#6B7280", "#A1A1AA"),
    "disabled_text": ("#9CA3AF", "#52525B"),
    "disabled_bg": ("#E5E7EB", "#2E2E36"),
    "input_bg": ("#FFFFFF", "#1F1F24"),
    "pill_neutral_bg": ("#F3F4F6", "#32323A"),
    "pill_neutral_fg": ("#4B5563", "#D4D4D8"),
    "pill_accent_bg": ("#DBEAFE", "#1E3A5F"),
    "pill_accent_fg": ("#1D4ED8", "#93C5FD"),
    "pill_warning_bg": ("#FEF3C7", "#3A2E12"),
    "pill_warning_fg": ("#B45309", "#FCD34D"),
    "pill_danger_bg": ("#FEE2E2", "#3F1D1D"),
    "pill_danger_fg": ("#B91C1C", "#FCA5A5"),
}

FONT_FAMILY_FALLBACK = "Malgun Gothic"
DPI_SEGMENTS = ("190 권장", "240 순정", "직접 입력")
RECOVERY_CHOICES = ("DISABLE_GCS_ONCE", "DISABLE_GCS", "UNINSTALL_GCS")

# Legacy preset labels remain accepted so existing values keep working.
_DPI_ALIASES = {
    "190 권장": None,
    "190 — 권장": None,
    "240 순정": 240,
    "240 — 원래 크기": 240,
}


def pick_font_family(root) -> str:
    """Prefer Malgun Gothic on Windows; fall back cleanly elsewhere/headless."""
    if sys.platform == "win32":
        return FONT_FAMILY_FALLBACK
    try:
        import tkinter.font as tkfont
        families = set(tkfont.families(root))
        for candidate in ("Malgun Gothic", "Noto Sans CJK KR", "Noto Sans KR",
                          "Apple SD Gothic Neo", "DejaVu Sans", "Arial"):
            if candidate in families:
                return candidate
    except Exception:
        pass
    return FONT_FAMILY_FALLBACK


# ---------------------------------------------------------------------------
# Pure plan helpers (UI-level additions for the 3-option recovery screen)
# ---------------------------------------------------------------------------
def recovery_once_offered(sd) -> bool:
    """True when a one-shot stock boot marker may be written to this SD."""
    if sd is None or sd.markers is None or not sd.writable:
        return False
    states = sd.markers.states
    if "blocked" in states.values():
        return False
    return states.get("UNINSTALL_GCS") != "active" or states.get("DISABLE_GCS_ONCE") == "active"


def _append_common_flags(ops: list[tuple[str, bool]], states: dict[str, str],
                         flags: dict[str, bool]) -> None:
    for name in ("KEEP_INSTALLER", "RESET_GCS_WATCHDOG", "GCS_DIAG"):
        selected, active = flags.get(name, False), states.get(name) == "active"
        if selected and not active:
            ops.append((name, True))
        elif active and not selected and name != "RESET_GCS_WATCHDOG":
            ops.append((name, False))


def recovery_marker_operations(sd, recovery: str,
                               flags: dict[str, bool]) -> tuple[tuple[str, bool], ...]:
    """Marker operations for a recovery-only plan.

    ``DISABLE_GCS`` and ``UNINSTALL_GCS`` delegate to the unchanged legacy
    helper. The one-shot ``DISABLE_GCS_ONCE`` recovery choice follows the same
    safety rules (refuse blocked/unknown SD; only touch the chosen restore flag
    plus the shared optional markers).
    """
    states = sd.markers.states if sd.markers else {}
    if any(value == "blocked" for value in states.values()):
        raise ValueError("SD에 문제 파일이 있습니다. [SD 검사] 후 다시 선택하세요.")
    if sd.markers is None or recovery not in RECOVERY_CHOICES:
        raise ValueError("상태 확인된 SD와 복구 방법을 선택하세요.")
    if recovery != "DISABLE_GCS_ONCE":
        return legacy.wizard_marker_operations(sd, "recovery", recovery, flags, False)
    if not recovery_once_offered(sd):
        raise ValueError("이 SD에서는 1회성 순정 부팅을 사용할 수 없습니다.")
    ops: list[tuple[str, bool]] = []
    if states.get("DISABLE_GCS_ONCE") != "active":
        ops.append(("DISABLE_GCS_ONCE", True))
    # Persistent stock / full restore contradict a one-shot request.
    for other in ("DISABLE_GCS", "UNINSTALL_GCS"):
        if states.get(other) == "active":
            ops.append((other, False))
    _append_common_flags(ops, states, flags)
    return tuple(ops)


def plan_summary(plan) -> str:
    """Summary text for the confirmation dialog and the compact summary card."""
    if not (plan.mode == "recovery" and plan.recovery == "DISABLE_GCS_ONCE"):
        return legacy.wizard_summary(plan)
    sd = plan.sd
    if sd is None:
        raise ValueError("SD 카드를 먼저 선택하세요.")
    current, _backup, _next = legacy.wizard_sd_guide(sd)
    lines = [
        f"대상 SD: {sd.root} · {current}",
        "할 일: 1회성 순정 부팅 (DISABLE_GCS_ONCE)",
        "펌웨어·화면 크기: 변경 없음",
        "순정 백업: PC의 순정 파일 미변경",
    ]
    on = [f"{legacy.MARKER_LABELS.get(name, name)} ({name})"
          for name, enabled in plan.operations if enabled]
    off = [f"{legacy.MARKER_LABELS.get(name, name)} ({name})"
           for name, enabled in plan.operations if not enabled]
    lines += [
        "켜질 옵션: " + (", ".join(on) or "없음"),
        "꺼질 옵션: " + (", ".join(off) or "없음"),
        "지도·순정 파일 유지 · SD 포맷 안 함",
        "차에서 할 순서: " + legacy.ONE_SHOT_FLOW,
    ]
    if sd.warning:
        lines.append("확인 필요: " + sd.warning)
    return "\n".join(lines)


def plan_next_steps(plan) -> str:
    """Plain-Korean in-car checklist for the calm 완료 card."""
    if plan.mode == "recovery" and plan.recovery == "DISABLE_GCS_ONCE":
        return "\n".join((
            "1. 시동을 끄고 SD를 꽂은 뒤 시동을 켜면 1회만 순정 화면으로 켜집니다.",
            "2. 1회성 마커는 자동으로 사라져 다음 시동부터 패치 화면으로 돌아옵니다.",
            "3. 순정 화면에서 [업데이트]를 실행하거나 상태를 확인하세요.",
        ))
    return legacy.wizard_next_steps(plan)


def _text_width(text: str, padding: int = 28) -> int:
    width = sum(13 if ord(ch) > 0x2E80 else 8 for ch in text)
    return max(64, width + padding)


def _format_free(free_bytes: int) -> str:
    return f"여유 {free_bytes / 1024 ** 3:.1f} GB"


# ---------------------------------------------------------------------------
# Application window
# ---------------------------------------------------------------------------
class ModernWizardApp(ctk.CTk):
    """Three-screen Fluent-style wizard backed by the unchanged safety engine."""

    def __init__(self) -> None:
        ctk.set_appearance_mode("System")
        super().__init__(fg_color=COLORS["bg"])
        self._font_family = pick_font_family(self)
        self.title(legacy.APP_TITLE)
        self.geometry("880x700")
        self.minsize(720, 580)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._title_font = (self._font_family, 18, "bold")
        self._section_font = (self._font_family, 13, "bold")
        self._body_font = (self._font_family, 12)
        self._body_bold_font = (self._font_family, 12, "bold")
        self._caption_font = (self._font_family, 11)
        self._caption_bold_font = (self._font_family, 11, "bold")

        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._running = False
        self._sd_busy = False
        self._sd_writing = False
        self._builder_input_ok = False
        self._update_checking = False
        self._pending_update_url: str | None = None
        self._release_url: str | None = None
        self._update_link_visible = False
        self._validation_after: str | None = None
        self._validation_generation = 0
        self._validation_requests: queue.Queue[tuple[int, str, str]] = queue.Queue(maxsize=1)
        self._wizard_step = 1
        self._wizard_sd = None
        self._wizard_plan = None
        self._wizard_generation = 0
        self._work_done = False
        self._pc_only = False
        self._wizard_active_plan = None
        self._last_output: Path | None = None
        self._last_preserved_output: Path | None = None
        self._last_write_backup: Path | None = None
        self._advanced_open = False
        self._details_open = False
        self._sd_cards_data: list[tuple[str, object, str | None]] = []
        self._sd_card_widgets: list = []
        self._sd_scan_state = "idle"
        self._selected_root: str | None = None

        documents = Path.home() / "Documents"
        default_out = (documents if documents.is_dir() else Path.home()) / "GenesisDH_packages"

        self.g80_var = tk.StringVar()
        self.out_var = tk.StringVar(value=str(default_out))
        self.status_var = tk.StringVar(value="")
        self.dpi_label_var = tk.StringVar(value=DPI_SEGMENTS[0])
        self.custom_dpi_var = tk.StringVar(value="190")
        self.g80_check_var = tk.StringVar(value="")
        self.preserved_var = tk.StringVar(value="")
        self.update_status_var = tk.StringVar(value="")
        self.sd_var = tk.StringVar(value="")
        self.sd_status_var = tk.StringVar(value="차량용 SD 카드를 선택하세요.")
        self.sd_state_var = tk.StringVar(value="SD 카드 미선택")
        self.sd_backup_var = tk.StringVar(value="—")
        self.sd_next_var = tk.StringVar(value="SD 카드를 선택하세요.")
        self.badge_var = tk.StringVar(value="SD 카드를 찾는 중…")
        self.current_markers = tk.StringVar(value="")
        self.summary_var = tk.StringVar(value="")
        self.wizard_title = tk.StringVar(value="")
        self.wizard_subtitle = tk.StringVar(value="")
        self.next_steps_var = tk.StringVar(value="")
        self.target_summary_var = tk.StringVar(value="SD 카드 미선택")
        self.result_message_var = tk.StringVar(value="")
        self.done_title_var = tk.StringVar(value="")
        self.existing_var = tk.BooleanVar(value=False)
        self.existing_path_var = tk.StringVar(value="")
        self.mode_var = tk.StringVar(value="install")
        self.recovery_var = tk.StringVar(value="DISABLE_GCS")
        self.clear_recovery_var = tk.BooleanVar(value=False)
        self.disable_once_var = tk.BooleanVar(value=False)
        self.flag_vars = {name: tk.BooleanVar(value=False)
                          for name in ("KEEP_INSTALLER", "RESET_GCS_WATCHDOG", "GCS_DIAG")}

        self._build_ui()
        threading.Thread(target=self._validation_worker, daemon=True).start()
        self.g80_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self.out_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self._validate_g80_hint()
        self.after(100, self._poll_events)
        self.after(750, lambda: self._begin_update_check(manual=False))

    # ------------------------------------------------------------------ shell
    def _build_ui(self) -> None:
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self._build_topbar()
        self.body = ctk.CTkScrollableFrame(
            self, fg_color=COLORS["bg"], corner_radius=0,
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["muted"],
        )
        self.body.grid(row=1, column=0, sticky="nsew")
        self._build_footer()

        self.pages = [ctk.CTkFrame(self.body, fg_color="transparent") for _ in range(3)]
        self._wizard_build_sd(self.pages[0])
        self._wizard_build_action(self.pages[1])
        self._wizard_build_execute(self.pages[2])
        self.existing_path_var.trace_add("write", lambda *_: self._sync_controls())
        self._show_screen(1)
        self.after(150, self._wizard_scan)

    def _build_topbar(self) -> None:
        bar = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=0, border_width=0)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(bar, text="◆", font=(self._font_family, 14), text_color=COLORS["accent"]).grid(
            row=0, column=0, padx=(20, 8), pady=12)
        ctk.CTkLabel(bar, text="제네시스 DH 설치 도우미", font=self._section_font,
                     text_color=COLORS["text"]).grid(row=0, column=1, sticky="w", pady=12)
        right = ctk.CTkFrame(bar, fg_color="transparent")
        right.grid(row=0, column=2, sticky="e", padx=(8, 20), pady=10)
        ctk.CTkLabel(right, text=f"v{legacy.__version__}", font=self._caption_bold_font,
                     text_color=COLORS["pill_neutral_fg"], fg_color=COLORS["pill_neutral_bg"],
                     corner_radius=10, height=22, padx=8, pady=1).pack(side="left", padx=(0, 8))
        self.update_link_btn = ctk.CTkButton(
            right, text="", command=self._open_release_link,
            fg_color="transparent", hover_color=COLORS["card_hover"],
            text_color=COLORS["accent"], border_width=0, height=28,
            width=160, font=self._caption_bold_font,
        )
        self.update_status_label = ctk.CTkLabel(
            right, textvariable=self.update_status_var, font=self._caption_font,
            text_color=COLORS["muted"])
        self.update_status_label.pack(side="left", padx=(0, 6))
        self.update_btn = ctk.CTkButton(
            right, text="업데이트 확인", command=self._manual_update_check,
            fg_color="transparent", hover_color=COLORS["card_hover"],
            text_color=COLORS["muted"], text_color_disabled=COLORS["disabled_text"],
            border_width=0, height=28, width=_text_width("업데이트 확인", 24),
            font=self._caption_font,
        )
        self.update_btn.pack(side="left")

    def _build_footer(self) -> None:
        footer = ctk.CTkFrame(self, fg_color=COLORS["card"], corner_radius=0,
                              border_width=1, border_color=COLORS["border"])
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_columnconfigure(1, weight=1)
        self.prev_btn = ctk.CTkButton(
            footer, text="← 뒤로", command=self._wizard_prev,
            fg_color="transparent", hover_color=COLORS["card_hover"],
            border_width=1, border_color=COLORS["border"], text_color=COLORS["text"],
            text_color_disabled=COLORS["disabled_text"], corner_radius=8,
            height=38, width=104, font=self._body_font,
        )
        self.prev_btn.grid(row=0, column=0, padx=(24, 12), pady=12)
        self.next_btn = ctk.CTkButton(
            footer, text="다음 →", command=self._wizard_next,
            fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"],
            text_color="#FFFFFF", text_color_disabled=COLORS["disabled_text"],
            corner_radius=8, height=40, width=220, font=self._body_bold_font,
        )
        self.next_btn.grid(row=0, column=2, padx=(12, 24), pady=12, sticky="e")
        self.build_btn = self.next_btn

    # --------------------------------------------------------------- helpers
    def _card(self, master, **kwargs):
        options = dict(fg_color=COLORS["card"], corner_radius=12,
                       border_width=1, border_color=COLORS["border"])
        options.update(kwargs)
        return ctk.CTkFrame(master, **options)

    def _label(self, master, *, text=None, textvariable=None, font=None,
               text_color=None, anchor="w", justify="left", wraplength=0, **kwargs):
        args = dict(font=font or self._body_font,
                    text_color=text_color or COLORS["text"],
                    anchor=anchor, justify=justify, wraplength=wraplength)
        if text is not None:
            args["text"] = text
        if textvariable is not None:
            args["textvariable"] = textvariable
        args.update(kwargs)
        return ctk.CTkLabel(master, **args)

    def _pill(self, master, text, *, bg, fg):
        return ctk.CTkLabel(master, text=text, font=self._caption_font,
                            text_color=fg, fg_color=bg, corner_radius=10,
                            height=22, padx=8, pady=1)

    def _outline_button(self, master, text, command, *, width=None, height=34):
        return ctk.CTkButton(
            master, text=text, command=command,
            fg_color="transparent", hover_color=COLORS["card_hover"],
            border_width=1, border_color=COLORS["border"], text_color=COLORS["text"],
            text_color_disabled=COLORS["disabled_text"], corner_radius=8,
            height=height, width=width or _text_width(text, 24), font=self._body_font,
        )

    def _link_button(self, master, text, command, *, width=None, height=30,
                     color=None, font=None):
        return ctk.CTkButton(
            master, text=text, command=command,
            fg_color="transparent", hover_color=COLORS["card_hover"],
            text_color=color or COLORS["muted"],
            text_color_disabled=COLORS["disabled_text"], border_width=0,
            height=height, width=width or _text_width(text, 20),
            font=font or self._caption_font,
        )

    def _checkbox(self, master, text, variable, command=None):
        return ctk.CTkCheckBox(
            master, text=text, variable=variable, command=command,
            font=self._body_font, text_color=COLORS["text"],
            fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"],
            border_color=COLORS["muted"], checkmark_color="#FFFFFF",
            corner_radius=4, border_width=2, checkbox_width=20, checkbox_height=20,
        )

    def _bind_click(self, widgets, callback):
        for widget in widgets:
            widget.bind("<Button-1>", lambda _event, cb=callback: cb())

    # ------------------------------------------------------- screen 1: SD 홈
    def _wizard_build_sd(self, page) -> None:
        self._label(page, text="SD 카드 선택", font=self._title_font,
                    wraplength=640).pack(anchor="w")
        self._label(page, text="차량 SD 카드를 PC에 연결하세요. 지도와 순정 파일은 유지되며 포맷하지 않습니다.",
                    font=self._caption_font, text_color=COLORS["muted"],
                    wraplength=640).pack(anchor="w", pady=(4, 0))

        toolbar = ctk.CTkFrame(page, fg_color="transparent")
        toolbar.pack(fill="x", pady=(14, 8))
        self.sd_refresh_btn = self._outline_button(toolbar, "↻ 새로 고침", self._wizard_scan, width=118)
        self.sd_refresh_btn.pack(side="left", padx=(0, 8))
        self.sd_choose_btn = self._outline_button(toolbar, "직접 선택…", self._wizard_manual_sd, width=106)
        self.sd_choose_btn.pack(side="left", padx=(0, 8))
        self.logs_btn = self._link_button(toolbar, "진단 로그 ZIP", self._collect_logs)
        self.logs_btn.pack(side="right")

        self.sd_status_label = self._label(page, textvariable=self.sd_status_var,
                                           font=self._caption_font, text_color=COLORS["muted"],
                                           wraplength=640)
        self.sd_status_label.pack(anchor="w", pady=(0, 8))

        self.sd_cards_frame = ctk.CTkFrame(page, fg_color="transparent")
        self.sd_cards_frame.pack(fill="x")

        self.sd_guide_card = self._card(page)
        self.sd_guide_card.pack(fill="x", pady=(4, 0))
        guide = ctk.CTkFrame(self.sd_guide_card, fg_color="transparent")
        guide.pack(fill="x", padx=16, pady=14)
        guide.grid_columnconfigure(1, weight=1)
        self.sd_guide_frame = self.sd_guide_card
        for row, (title, var) in enumerate((
                ("현재 상태", self.sd_state_var),
                ("순정 백업", self.sd_backup_var),
                ("다음 할 일", self.sd_next_var))):
            ctk.CTkLabel(guide, text=title, font=self._caption_font,
                         text_color=COLORS["muted"], anchor="nw", justify="left").grid(
                row=row, column=0, sticky="nw", padx=(0, 14), pady=3)
            ctk.CTkLabel(guide, textvariable=var, font=self._body_font,
                         text_color=COLORS["text"], anchor="w", justify="left",
                         wraplength=540).grid(row=row, column=1, sticky="w", pady=3)

        bottom = ctk.CTkFrame(page, fg_color="transparent")
        bottom.pack(fill="x", pady=(14, 0))
        self.pc_only_btn = self._outline_button(bottom, "SD 카드 없이 PC에서만 만들기",
                                                self._wizard_pc_only, width=236)
        self.pc_only_btn.pack(side="left")
        self.issue_btn = self._link_button(bottom, "문제 제보",
                                           lambda: webbrowser.open(legacy.GITHUB_ISSUES_URL))
        self.issue_btn.pack(side="right")
        self.check_btn = self._link_button(bottom, "SD 검사", self._check_sd_card)
        self.check_btn.pack(side="right", padx=(0, 8))

    def _render_sd_cards(self) -> None:
        for widget in self._sd_card_widgets:
            widget.destroy()
        self._sd_card_widgets = []
        if self._sd_scan_state == "scanning" and not self._sd_cards_data:
            card = self._card(self.sd_cards_frame)
            card.pack(fill="x", pady=(0, 8))
            inner = ctk.CTkFrame(card, fg_color="transparent")
            inner.pack(fill="x", padx=16, pady=16)
            self._label(inner, text="SD 카드를 찾는 중…", font=self._body_font,
                        text_color=COLORS["muted"]).pack(anchor="w")
            self._sd_card_widgets.append(card)
            return
        if not self._sd_cards_data:
            card = self._card(self.sd_cards_frame)
            card.pack(fill="x", pady=(0, 8))
            inner = ctk.CTkFrame(card, fg_color="transparent")
            inner.pack(fill="x", padx=16, pady=16)
            self._label(inner, text="SD 카드를 찾지 못했습니다", font=self._section_font).pack(anchor="w")
            self._label(inner, text="SD를 PC에 꽂고 [↻ 새로 고침]을 누르세요. 안 보이면 [직접 선택…]을 사용하세요.",
                        font=self._caption_font, text_color=COLORS["muted"],
                        wraplength=560).pack(anchor="w", pady=(4, 0))
            self._sd_card_widgets.append(card)
            return
        for root, sd, error in self._sd_cards_data:
            self._build_sd_card(root, sd, error)

    def _build_sd_card(self, root: str, sd, error: str | None) -> None:
        selected = self._selected_root == root
        card = self._card(
            self.sd_cards_frame,
            border_width=2 if selected else 1,
            border_color=COLORS["accent"] if selected else COLORS["border"],
            fg_color=COLORS["accent_soft"] if selected else COLORS["card"],
        )
        card.pack(fill="x", pady=(0, 8))
        self._sd_card_widgets.append(card)
        clickable = [card]
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=16, pady=12)
        clickable.append(inner)

        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x")
        title = self._label(head, text=root, font=self._section_font)
        title.pack(side="left")
        clickable.append(title)
        if sd is None:
            self._label(head, text="상태 확인 실패", font=self._caption_font,
                        text_color=COLORS["danger"]).pack(side="left", padx=(10, 0))
            detail = self._label(inner, text=error or "SD 상태를 확인하지 못했습니다.",
                                 font=self._caption_font, text_color=COLORS["danger"],
                                 wraplength=560)
            detail.pack(anchor="w", pady=(4, 0))
            clickable += [detail]
        else:
            target = sd.target
            kind = {"map": "순정 지도 SD", "blank": "업데이트 전용 SD",
                    "package": "설치 파일 SD"}.get(target.kind if target else "", "자동 쓰기 불가")
            kind_tone = (COLORS["pill_accent_bg"], COLORS["pill_accent_fg"]) if target else (
                COLORS["pill_warning_bg"], COLORS["pill_warning_fg"])
            pill = self._pill(head, kind, bg=kind_tone[0], fg=kind_tone[1])
            pill.pack(side="left", padx=(10, 0))
            clickable.append(pill)
            badge_tone = {
                legacy.BADGE_INSTALLED: (COLORS["pill_accent_bg"], COLORS["pill_accent_fg"]),
                legacy.BADGE_TEMP_STOCK: (COLORS["pill_warning_bg"], COLORS["pill_warning_fg"]),
                legacy.BADGE_FULL_RESTORE: (COLORS["pill_danger_bg"], COLORS["pill_danger_fg"]),
            }.get(sd.badge, (COLORS["pill_neutral_bg"], COLORS["pill_neutral_fg"]))
            badge_pill = self._pill(head, sd.badge, bg=badge_tone[0], fg=badge_tone[1])
            badge_pill.pack(side="left", padx=(8, 0))
            clickable.append(badge_pill)
            if target is not None:
                free = self._label(head, text=_format_free(target.free_bytes),
                                   font=self._caption_font, text_color=COLORS["muted"])
                free.pack(side="right")
                clickable.append(free)
            states = sd.markers.states if sd.markers else {}
            active = [name for name, state in states.items() if state == "active"]
            if active:
                markers_row = ctk.CTkFrame(inner, fg_color="transparent")
                markers_row.pack(fill="x", pady=(8, 0))
                clickable.append(markers_row)
                for name in active:
                    marker_pill = self._pill(markers_row, legacy.MARKER_LABELS.get(name, name),
                                             bg=COLORS["pill_neutral_bg"], fg=COLORS["pill_neutral_fg"])
                    marker_pill.pack(side="left", padx=(0, 6))
                    clickable.append(marker_pill)
            if sd.warning:
                warning = self._label(inner, text=sd.warning, font=self._caption_font,
                                      text_color=COLORS["warning"], wraplength=560)
                warning.pack(anchor="w", pady=(6, 0))
                clickable.append(warning)
        self._bind_click(clickable, lambda r=root: self._select_sd_card(r))

    def _select_sd_card(self, root: str) -> None:
        if not self._wizard_idle() or self._wizard_step != 1:
            return
        entry = next((item for item in self._sd_cards_data if item[0] == root), None)
        if entry is None:
            return
        _root, sd, _error = entry
        if sd is None:
            self.sd_var.set(root)
            self._wizard_inspect()
            return
        self._wizard_accept_snapshot(sd)

    def _target_summary(self, sd) -> str:
        target = sd.target
        kind = {"map": "순정 지도 SD", "blank": "업데이트 전용 SD",
                "package": "설치 파일 SD"}.get(target.kind if target else "", "자동 쓰기 불가")
        return f"{sd.root} · {kind} · {sd.badge}"

    # -------------------------------------------------- screen 2: 작업 · 설정
    def _wizard_build_action(self, page) -> None:
        self._label(page, text="작업 선택", font=self._title_font,
                    wraplength=640).pack(anchor="w")

        self.target_card = self._card(page)
        self.target_card.pack(fill="x", pady=(10, 12))
        trow = ctk.CTkFrame(self.target_card, fg_color="transparent")
        trow.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(trow, text="대상", font=self._caption_font,
                     text_color=COLORS["muted"]).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(trow, textvariable=self.target_summary_var, font=self._body_bold_font,
                     text_color=COLORS["text"], anchor="w").pack(side="left", fill="x", expand=True)
        self.change_sd_btn = self._link_button(trow, "SD 변경", self._change_sd)
        self.change_sd_btn.pack(side="right")

        self.mode_cards = ctk.CTkFrame(page, fg_color="transparent")
        self.mode_cards.pack(fill="x", pady=(0, 12))
        self.mode_cards.grid_columnconfigure(0, weight=1)
        self.mode_cards.grid_columnconfigure(1, weight=1)
        self.install_card = self._card(self.mode_cards)
        self.install_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.recovery_card = self._card(self.mode_cards)
        self.recovery_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        install_inner = ctk.CTkFrame(self.install_card, fg_color="transparent")
        install_inner.pack(fill="both", expand=True, padx=14, pady=12)
        self.install_radio = ctk.CTkRadioButton(
            install_inner, text="설치 · 업데이트", variable=self.mode_var, value="install",
            command=self._wizard_mode_changed, font=self._body_bold_font,
            text_color=COLORS["text"], fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"], border_color=COLORS["muted"],
            radiobutton_width=18, radiobutton_height=18,
            border_width_unchecked=2, border_width_checked=2,
        )
        self.install_radio.pack(anchor="w")
        self.install_desc = self._label(
            install_inner, text="PC에서 설치 파일을 만들고 SD에 씁니다.",
            font=self._caption_font, text_color=COLORS["muted"], wraplength=250)
        self.install_desc.pack(anchor="w", pady=(4, 0))
        recovery_inner = ctk.CTkFrame(self.recovery_card, fg_color="transparent")
        recovery_inner.pack(fill="both", expand=True, padx=14, pady=12)
        self.recovery_radio = ctk.CTkRadioButton(
            recovery_inner, text="복구 · 제거", variable=self.mode_var, value="recovery",
            command=self._wizard_mode_changed, font=self._body_bold_font,
            text_color=COLORS["text"], fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"], border_color=COLORS["muted"],
            radiobutton_width=18, radiobutton_height=18,
            border_width_unchecked=2, border_width_checked=2,
        )
        self.recovery_radio.pack(anchor="w")
        self.recovery_desc = self._label(
            recovery_inner, text="차를 순정 화면으로 되돌릴 SD 설정을 기록합니다.",
            font=self._caption_font, text_color=COLORS["muted"], wraplength=250)
        self.recovery_desc.pack(anchor="w", pady=(4, 0))
        self._bind_click([self.install_card, self.install_desc], lambda: self._choose_mode("install"))
        self._bind_click([self.recovery_card, self.recovery_desc], lambda: self._choose_mode("recovery"))

        # --- install settings panel ---
        self.install_panel = self._card(page)
        ibody = ctk.CTkFrame(self.install_panel, fg_color="transparent")
        ibody.pack(fill="x", padx=16, pady=14)
        self.install_body = ibody

        self.install_inputs = ctk.CTkFrame(ibody, fg_color="transparent")
        self._label(self.install_inputs, text="공식 G80 2018 펌웨어 폴더",
                    font=self._body_bold_font).pack(anchor="w")
        row = ctk.CTkFrame(self.install_inputs, fg_color="transparent")
        row.pack(fill="x", pady=(6, 2))
        self.source_entry = self._entry(row, self.g80_var)
        self.source_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.source_btn = self._outline_button(row, "찾아보기…", self._browse_g80, width=98)
        self.source_btn.pack(side="left")
        self.g80_hint = self._label(self.install_inputs, textvariable=self.g80_check_var,
                                    font=self._caption_font, text_color=COLORS["muted"],
                                    wraplength=580)
        self.g80_hint.pack(anchor="w", pady=(2, 10))

        self._label(self.install_inputs, text="PC 저장 폴더",
                    font=self._body_bold_font).pack(anchor="w")
        row = ctk.CTkFrame(self.install_inputs, fg_color="transparent")
        row.pack(fill="x", pady=(6, 10))
        self.output_entry = self._entry(row, self.out_var)
        self.output_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.output_btn = self._outline_button(row, "찾아보기…", self._browse_out, width=98)
        self.output_btn.pack(side="left")

        self._label(self.install_inputs, text="화면 크기 (DPI)",
                    font=self._body_bold_font).pack(anchor="w")
        dpi_row = ctk.CTkFrame(self.install_inputs, fg_color="transparent")
        dpi_row.pack(fill="x", pady=(6, 0))
        self.dpi_segment = ctk.CTkSegmentedButton(
            dpi_row, values=list(DPI_SEGMENTS), variable=self.dpi_label_var,
            command=lambda _value: self._toggle_custom_dpi(), height=34,
            corner_radius=8, font=self._caption_font,
            selected_color=COLORS["accent"], selected_hover_color=COLORS["accent_hover"],
            unselected_color=COLORS["pill_neutral_bg"],
            unselected_hover_color=COLORS["card_hover"],
            text_color=COLORS["text"], fg_color=COLORS["pill_neutral_bg"],
        )
        self.dpi_segment.pack(side="left")
        self.custom_entry = ctk.CTkEntry(
            dpi_row, textvariable=self.custom_dpi_var, width=76, height=34,
            corner_radius=8, border_width=1, fg_color=COLORS["input_bg"],
            border_color=COLORS["border"], text_color=COLORS["text"],
            placeholder_text="100~260", font=self._body_font,
        )
        self.custom_entry.pack(side="left", padx=(8, 0))
        self.custom_spin = self.custom_entry
        self._label(self.install_inputs,
                    text="190 권장 · 240 순정. 설치 후에는 SD의 AA_DPI.txt로 바꿀 수 있습니다.",
                    font=self._caption_font, text_color=COLORS["muted"],
                    wraplength=600).pack(anchor="w", pady=(6, 0))

        self.existing_check = self._checkbox(ibody, "기존 설치 파일 사용", self.existing_var,
                                             command=self._wizard_input_mode)
        self.existing_check.pack(anchor="w", pady=(14, 0))

        self.existing_panel = ctk.CTkFrame(ibody, fg_color="transparent")
        self._label(self.existing_panel, text="기존 설치 파일 폴더 (쓰기 전 전체 재검사)",
                    font=self._body_bold_font).pack(anchor="w")
        erow = ctk.CTkFrame(self.existing_panel, fg_color="transparent")
        erow.pack(fill="x", pady=(6, 0))
        self.existing_entry = self._entry(erow, self.existing_path_var)
        self.existing_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.existing_btn = self._outline_button(erow, "찾아보기…", self._wizard_browse_existing, width=98)
        self.existing_btn.pack(side="left")

        self.advanced_btn = self._link_button(ibody, "▸ 고급 옵션", self._wizard_toggle_advanced,
                                              width=250, color=COLORS["accent"],
                                              font=self._caption_bold_font)
        self.advanced_btn.pack(anchor="w", pady=(14, 4))
        self.advanced = ctk.CTkFrame(ibody, fg_color="transparent")
        self.clear_recovery = self._checkbox(self.advanced, "기존 순정·삭제 설정 해제 (권장)",
                                             self.clear_recovery_var, command=self._wizard_update_summary)
        self.clear_recovery.pack(anchor="w", pady=3)
        self.disable_once = self._checkbox(self.advanced,
                                           "1회성 순정 부팅 (DISABLE_GCS_ONCE · 자동 소모)",
                                           self.disable_once_var, command=self._wizard_update_summary)
        self.disable_once.pack(anchor="w", pady=3)
        self.flag_checks = {"DISABLE_GCS_ONCE": self.disable_once}
        descriptions = (
            ("KEEP_INSTALLER", "설치 파일 유지 (KEEP_INSTALLER)"),
            ("RESET_GCS_WATCHDOG", "부팅 실패 횟수 초기화 (RESET_GCS_WATCHDOG · 1회성)"),
            ("GCS_DIAG", "진단 로그 기록 (GCS_DIAG)"),
        )
        for name, description in descriptions:
            checkbox = self._checkbox(self.advanced, description, self.flag_vars[name],
                                      command=self._wizard_update_summary)
            checkbox.pack(anchor="w", pady=3)
            self.flag_checks[name] = checkbox
        self._label(self.advanced,
                    text="켜져 있는 '진단 로그 기록'은 체크를 해제하면 SD에서 삭제됩니다.",
                    font=self._caption_font, text_color=COLORS["muted"],
                    wraplength=580).pack(anchor="w", pady=(6, 0))

        # --- recovery settings panel ---
        self.recovery_panel = self._card(page)
        rbody = ctk.CTkFrame(self.recovery_panel, fg_color="transparent")
        rbody.pack(fill="x", padx=16, pady=14)
        self._label(rbody, text="복구 방법", font=self._body_bold_font).pack(anchor="w", pady=(0, 8))
        self.recovery_option_cards = {}
        self.recovery_option_cards["DISABLE_GCS_ONCE"] = self._recovery_option(
            rbody, "DISABLE_GCS_ONCE", "1회성 순정 부팅",
            "다음 시동에 딱 1번만 순정 화면으로 켜지고, 마커는 자동으로 사라집니다.")
        self.recovery_option_cards["DISABLE_GCS"] = self._recovery_option(
            rbody, "DISABLE_GCS", "계속 순정 부팅",
            "패치는 유지한 채, 해제할 때까지 매 시동 순정 화면으로 켜집니다.")
        self.recovery_option_cards["UNINSTALL_GCS"] = self._recovery_option(
            rbody, "UNINSTALL_GCS", "완전 제거",
            "패치를 삭제하고 순정 상태로 되돌립니다. 되돌리기 어렵습니다.", danger=True)
        self.once_radio_card, self.once_radio = self.recovery_option_cards["DISABLE_GCS_ONCE"]
        self.disable_radio_card, self.disable_radio = self.recovery_option_cards["DISABLE_GCS"]
        self.uninstall_radio_card, self.uninstall_radio = self.recovery_option_cards["UNINSTALL_GCS"]

        self.recovery_flags = ctk.CTkFrame(rbody, fg_color="transparent")
        self.recovery_flags.pack(fill="x", pady=(10, 0))
        self.recovery_diag_check = self._checkbox(
            self.recovery_flags, "진단 로그 기록 (GCS_DIAG)", self.flag_vars["GCS_DIAG"],
            command=self._wizard_update_summary)
        self.recovery_diag_check.pack(anchor="w", pady=3)
        self.recovery_watchdog_check = self._checkbox(
            self.recovery_flags, "부팅 실패 횟수 초기화 (RESET_GCS_WATCHDOG · 1회성)",
            self.flag_vars["RESET_GCS_WATCHDOG"], command=self._wizard_update_summary)
        self.recovery_watchdog_check.pack(anchor="w", pady=3)

        # --- compact live summary ---
        self.summary_card = self._card(page)
        self.summary_card.pack(fill="x", pady=(0, 12))
        sbody = ctk.CTkFrame(self.summary_card, fg_color="transparent")
        sbody.pack(fill="x", padx=16, pady=14)
        self._label(sbody, text="요약", font=self._caption_bold_font,
                    text_color=COLORS["muted"]).pack(anchor="w", pady=(0, 6))
        self.summary_label = self._label(sbody, textvariable=self.summary_var,
                                         font=self._body_font, wraplength=600)
        self.summary_label.pack(anchor="w")
        self._label(sbody, text="확인 후에만 SD에 기록합니다. 작업 중 SD를 빼지 마세요.",
                    font=self._caption_font, text_color=COLORS["warning"]).pack(anchor="w", pady=(8, 0))

    def _entry(self, master, textvariable):
        return ctk.CTkEntry(
            master, textvariable=textvariable, height=36, corner_radius=8,
            border_width=1, fg_color=COLORS["input_bg"],
            border_color=COLORS["border"], text_color=COLORS["text"],
            font=self._body_font,
        )

    def _recovery_option(self, master, value, title, description, *, danger=False):
        card = ctk.CTkFrame(master, fg_color=COLORS["card"], corner_radius=10,
                            border_width=1, border_color=COLORS["border"])
        card.pack(fill="x", pady=(0, 6))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="x", padx=12, pady=10)
        radio = ctk.CTkRadioButton(
            inner, text=title, variable=self.recovery_var, value=value,
            command=self._wizard_recovery_changed, font=self._body_bold_font,
            text_color=COLORS["danger"] if danger else COLORS["text"],
            fg_color=COLORS["danger"] if danger else COLORS["accent"],
            hover_color=COLORS["danger_hover"] if danger else COLORS["accent_hover"],
            border_color=COLORS["danger"] if danger else COLORS["muted"],
            radiobutton_width=18, radiobutton_height=18,
            border_width_unchecked=2, border_width_checked=2,
        )
        radio.pack(anchor="w")
        desc = self._label(inner, text=description, font=self._caption_font,
                           text_color=COLORS["muted"], wraplength=520)
        desc.pack(anchor="w", pady=(3, 0))
        self._bind_click([card, desc], lambda v=value: self._choose_recovery(v))
        return card, radio

    # ------------------------------------------------ screen 3: 실행 · 완료
    def _wizard_build_execute(self, page) -> None:
        ctk.CTkLabel(page, textvariable=self.wizard_title, font=self._title_font,
                     text_color=COLORS["text"], anchor="w").pack(anchor="w")
        ctk.CTkLabel(page, textvariable=self.wizard_subtitle, font=self._caption_font,
                     text_color=COLORS["muted"], anchor="w", justify="left",
                     wraplength=640).pack(anchor="w", pady=(4, 14))

        self.progress_view = self._card(page)
        self.progress_view.pack(fill="x")
        pbody = ctk.CTkFrame(self.progress_view, fg_color="transparent")
        pbody.pack(fill="x", padx=20, pady=24)
        self.progress_status_label = ctk.CTkLabel(
            pbody, textvariable=self.status_var, font=self._body_bold_font,
            text_color=COLORS["text"], anchor="w", justify="left", wraplength=600)
        self.progress_status_label.pack(anchor="w", pady=(0, 12))
        self.progress = ctk.CTkProgressBar(
            pbody, height=12, corner_radius=6, mode="determinate",
            progress_color=COLORS["accent"], fg_color=COLORS["pill_neutral_bg"])
        self.progress.pack(fill="x")
        self.progress.set(0)

        self.done_view = ctk.CTkFrame(page, fg_color="transparent")
        self.done_card = self._card(self.done_view)
        self.done_card.pack(fill="x")
        dbody = ctk.CTkFrame(self.done_card, fg_color="transparent")
        dbody.pack(fill="x", padx=20, pady=20)
        top = ctk.CTkFrame(dbody, fg_color="transparent")
        top.pack(fill="x")
        self.done_icon = ctk.CTkLabel(
            top, text="✓", font=(self._font_family, 20, "bold"), text_color="#FFFFFF",
            fg_color=COLORS["success_solid"], corner_radius=100, width=40, height=40)
        self.done_icon.pack(side="left")
        self.done_title_label = ctk.CTkLabel(top, textvariable=self.done_title_var,
                                             font=self._title_font, text_color=COLORS["text"],
                                             anchor="w")
        self.done_title_label.pack(side="left", padx=(12, 0))
        self.result_message_label = ctk.CTkLabel(
            dbody, textvariable=self.result_message_var, font=self._body_font,
            text_color=COLORS["text"], anchor="w", justify="left", wraplength=560)

        self.next_steps_frame = ctk.CTkFrame(dbody, fg_color="transparent")
        ctk.CTkLabel(self.next_steps_frame, text="차에서 할 일", font=self._caption_bold_font,
                     text_color=COLORS["muted"], anchor="w").pack(anchor="w", pady=(0, 4))
        self.next_steps_label = ctk.CTkLabel(
            self.next_steps_frame, textvariable=self.next_steps_var, font=self._body_font,
            text_color=COLORS["text"], anchor="w", justify="left", wraplength=560)
        self.next_steps_label.pack(anchor="w")

        self.details_toggle = self._link_button(dbody, "▸ 자세히 보기", self._wizard_toggle_details,
                                                color=COLORS["accent"], font=self._caption_bold_font)
        self.details_frame = ctk.CTkFrame(dbody, fg_color="transparent")
        self.preserved_label = ctk.CTkLabel(
            self.details_frame, textvariable=self.preserved_var, font=self._caption_font,
            text_color=COLORS["muted"], anchor="w", justify="left", wraplength=560)
        self.preserved_label.pack(anchor="w")
        actions = ctk.CTkFrame(self.details_frame, fg_color="transparent")
        actions.pack(fill="x", pady=(8, 6))
        self.open_btn = self._outline_button(actions, "완성 폴더 열기", self._open_last_output, height=32)
        self.preserved_btn = self._outline_button(actions, "보존된 폴더 열기", self._open_preserved_output, height=32)
        self.backup_btn = self._outline_button(
            actions, "SD 백업 폴더 열기",
            lambda: legacy.open_folder(self._last_write_backup) if self._last_write_backup else None,
            height=32)
        self.log_box = ctk.CTkTextbox(
            self.details_frame, height=180, corner_radius=8, border_width=1,
            border_color=COLORS["border"], fg_color=COLORS["input_bg"],
            text_color=COLORS["text"], font=("Consolas", 11), wrap="word",
            state="disabled")

    # -------------------------------------------------------- navigation
    def _show_screen(self, step: int) -> None:
        self._wizard_step = step
        for page in self.pages:
            page.pack_forget()
        self.pages[step - 1].pack(fill="both", expand=True, padx=24, pady=20)
        if step == 2:
            self._wizard_mode_changed()
        self._sync_controls()

    def _change_sd(self) -> None:
        if not self._wizard_idle() or self._wizard_step != 2:
            return
        was_pc_only = self._pc_only
        self._pc_only = False
        self._show_screen(1)
        if was_pc_only or not self._sd_cards_data:
            self._wizard_scan()

    def _wizard_pc_only(self) -> None:
        if not self._wizard_idle() or self._wizard_step != 1:
            return
        self._pc_only = True
        self._wizard_sd = None
        self._selected_root = None
        self.mode_var.set("install")
        self.existing_var.set(False)
        self.recovery_var.set("DISABLE_GCS")
        self.badge_var.set("SD 카드 없이 PC에서만 만들기")
        self.current_markers.set("SD 카드 변경 없음")
        self.target_summary_var.set("PC에서만 만들기 · SD 변경 없음")
        if self._advanced_open:
            self._wizard_toggle_advanced()
        self._show_screen(2)

    def _wizard_prev(self) -> None:
        if self._wizard_idle() and self._wizard_step == 2:
            was_pc_only = self._pc_only
            self._show_screen(1)
            if was_pc_only:
                self._pc_only = False
                self._wizard_scan()

    def _wizard_next(self) -> None:
        if not self._wizard_idle():
            return
        step = self._wizard_step
        if step == 1:
            if self._wizard_can_install() or self._wizard_can_recover():
                self._show_screen(2)
        elif step == 2:
            self._wizard_update_summary()
            plan = self._wizard_plan
            if plan is None:
                try:
                    self._wizard_plan_from_inputs()
                except (ValueError, OSError) as exc:
                    messagebox.showerror("확인해 주세요", str(exc))
                return
            if plan.mode == "pc":
                title = "PC에 설치 파일 만들기"
            elif plan.mode == "recovery" and plan.recovery == "UNINSTALL_GCS":
                title = "완전 복원 — 되돌리기 어려움"
            elif plan.mode == "recovery" and plan.recovery == "DISABLE_GCS_ONCE":
                title = "1회성 순정 부팅 — SD에 기록"
            else:
                title = "SD 카드에 쓰기"
            if not messagebox.askyesno(
                    title,
                    plan_summary(plan) + "\n\n이대로 진행할까요?\n차량 동작은 직접 확인해야 합니다.",
                    default=messagebox.NO):
                return
            self._wizard_execute(plan)
        elif step == 3 and self._work_done:
            self._reset_to_start()

    def _reset_to_start(self) -> None:
        self._wizard_sd = self._wizard_plan = self._wizard_active_plan = None
        self._work_done = False
        self._pc_only = False
        self._last_write_backup = None
        self.next_steps_var.set("")
        self._show_screen(1)
        self._wizard_scan()

    def _wizard_idle(self) -> bool:
        return not (self._running or self._sd_busy)

    # ----------------------------------------------------- mode / settings
    def _choose_mode(self, value: str) -> None:
        if not self._wizard_idle() or self._wizard_step != 2 or self._pc_only:
            return
        if value == "install" and not self._wizard_can_install():
            return
        if value == "recovery" and not self._wizard_can_recover():
            return
        self.mode_var.set(value)
        self._wizard_mode_changed()

    def _choose_recovery(self, value: str) -> None:
        if not self._wizard_idle() or self._wizard_step != 2 or self._pc_only:
            return
        if not self._wizard_can_recover():
            return
        if value == "DISABLE_GCS_ONCE" and not recovery_once_offered(self._wizard_sd):
            return
        self.recovery_var.set(value)
        self._wizard_recovery_changed()

    def _wizard_recovery_changed(self) -> None:
        self._wizard_update_summary()

    def _wizard_mode_changed(self) -> None:
        self.install_panel.pack_forget()
        self.recovery_panel.pack_forget()
        if self._pc_only:
            self.mode_cards.pack_forget()
            self.install_panel.pack(fill="x", pady=(0, 12), before=self.summary_card)
        else:
            self.mode_cards.pack(fill="x", pady=(0, 12), after=self.target_card)
            if self.mode_var.get() == "install":
                self.install_panel.pack(fill="x", pady=(0, 12), before=self.summary_card)
            else:
                self.recovery_panel.pack(fill="x", pady=(0, 12), before=self.summary_card)
        self._wizard_input_mode()

    def _wizard_input_mode(self) -> None:
        self.install_inputs.pack_forget()
        self.existing_panel.pack_forget()
        if self.existing_var.get() and not self._pc_only:
            self.existing_panel.pack(fill="x", pady=(8, 0), after=self.existing_check)
        else:
            self.install_inputs.pack(fill="x", before=self.existing_check)
        self._wizard_update_summary()

    def _wizard_toggle_advanced(self) -> None:
        self._advanced_open = not self._advanced_open
        if self._advanced_open:
            self.advanced.pack(fill="x", pady=(4, 0))
        else:
            self.advanced.pack_forget()
        self.advanced_btn.configure(text=self._advanced_label())

    def _advanced_label(self) -> str:
        count = int(bool(self.clear_recovery_var.get())) + int(bool(self.disable_once_var.get())) \
            + sum(1 for var in self.flag_vars.values() if var.get())
        suffix = f" · {count}개 설정됨" if count else ""
        return ("▾ " if self._advanced_open else "▸ ") + "고급 옵션" + suffix

    def _wizard_toggle_details(self) -> None:
        self._details_open = not self._details_open
        if self._details_open:
            self.details_frame.pack(fill="x", pady=(8, 0))
        else:
            self.details_frame.pack_forget()
        self.details_toggle.configure(text="▾ 자세히 보기" if self._details_open else "▸ 자세히 보기")

    def _toggle_custom_dpi(self) -> None:
        selected = self.dpi_label_var.get()
        enabled = self._wizard_idle() and selected in ("직접 입력", legacy.DPI_PRESETS[-1][0])
        self.custom_entry.configure(state="normal" if enabled else "disabled")

    def _selected_dpi(self) -> int | None:
        selected = self.dpi_label_var.get()
        if selected in _DPI_ALIASES:
            return _DPI_ALIASES[selected]
        if selected in ("직접 입력", legacy.DPI_PRESETS[-1][0]):
            raw = self.custom_dpi_var.get().strip()
            try:
                dpi = int(raw)
            except ValueError:
                raise ValueError("직접 입력 DPI는 숫자로 100~260 사이여야 합니다.")
            if not (100 <= dpi <= 260):
                raise ValueError("직접 입력 DPI는 100~260 사이여야 합니다.")
            return dpi
        for label, value in legacy.DPI_PRESETS:
            if label == selected:
                return value
        return None

    def _browse_g80(self) -> None:
        chosen = filedialog.askdirectory(title="GENESIS_G80_2018_DIS_GCS 폴더 선택")
        if chosen:
            self.g80_var.set(chosen)

    def _browse_out(self) -> None:
        chosen = filedialog.askdirectory(title="SD 카드 패키지 출력 폴더 선택")
        if chosen:
            self.out_var.set(chosen)

    def _wizard_browse_existing(self) -> None:
        selected = filedialog.askdirectory(title="기존 설치 파일 폴더 선택", mustexist=True)
        if selected:
            self.existing_path_var.set(selected)

    # ------------------------------------------------------- capability checks
    def _wizard_can_install(self) -> bool:
        sd = self._wizard_sd
        return bool(sd and sd.writable and sd.target
                    and not (sd.markers and "blocked" in sd.markers.states.values()))

    def _wizard_can_recover(self) -> bool:
        sd = self._wizard_sd
        return bool(sd and sd.writable and sd.markers
                    and "blocked" not in sd.markers.states.values())

    def _disable_once_offered(self) -> bool:
        sd = self._wizard_sd
        if sd is None or sd.markers is None or not sd.writable or sd.target is None:
            return False
        states = sd.markers.states
        if "blocked" in states.values():
            return False
        return states.get("UNINSTALL_GCS") != "active" or states.get("DISABLE_GCS_ONCE") == "active"

    def _wizard_plan_from_inputs(self):
        sd = self._wizard_sd
        if self._pc_only:
            if not self._builder_input_ok:
                raise ValueError("공식 G80 펌웨어 폴더와 PC 저장 폴더를 확인하세요.")
            return legacy.WizardPlan(None, "pc", "", self.g80_var.get().strip(),
                                     self.out_var.get().strip(), self._selected_dpi(), ())
        if sd is None or not sd.writable:
            raise ValueError("쓰기 가능한 SD 카드를 먼저 선택하세요.")
        mode = self.mode_var.get()
        existing = mode == "install" and self.existing_var.get()
        if mode == "install" and not existing and not self._builder_input_ok:
            raise ValueError("공식 G80 펌웨어 폴더와 PC 저장 폴더를 확인하세요.")
        recovery = self.recovery_var.get()
        flags = {name: var.get() for name, var in self.flag_vars.items()}
        flags["DISABLE_GCS_ONCE"] = self.disable_once_var.get()
        if mode == "recovery":
            if recovery == "DISABLE_GCS_ONCE":
                ops = recovery_marker_operations(sd, recovery, flags)
            else:
                ops = legacy.wizard_marker_operations(sd, "recovery", recovery, flags, False)
        else:
            ops = legacy.wizard_marker_operations(sd, "install", recovery, flags,
                                                  self.clear_recovery_var.get())
        if existing:
            source = self.existing_path_var.get().strip()
            if not source:
                raise ValueError("기존 설치 파일 폴더를 선택하세요.")
            return legacy.WizardPlan(sd, "existing", recovery, source, "", None, ops)
        return legacy.WizardPlan(
            sd, mode, recovery, self.g80_var.get().strip(), self.out_var.get().strip(),
            self._selected_dpi() if mode == "install" else None, ops)

    def _wizard_update_summary(self) -> None:
        try:
            self._wizard_plan = self._wizard_plan_from_inputs()
            self.summary_var.set(plan_summary(self._wizard_plan))
        except (ValueError, OSError) as exc:
            self._wizard_plan = None
            self.summary_var.set(str(exc) or "입력값을 확인하세요.")
        self.advanced_btn.configure(text=self._advanced_label())
        self._sync_controls()

    # ----------------------------------------------------------- validation
    def _validate_g80_hint(self) -> None:
        if not self._wizard_idle():
            return
        self._cancel_validation()
        self._builder_input_ok = False
        self._wizard_plan = None
        self.g80_hint.configure(text_color=COLORS["muted"])
        if not self.g80_var.get().strip() or not self.out_var.get().strip():
            self.g80_check_var.set("공식 G80 펌웨어 폴더와 PC 저장 폴더를 선택하세요.")
        else:
            self.g80_check_var.set("경로 확인 중…")
            self._validation_after = self.after(250, self._queue_validation)
        if self._wizard_step == 2:
            self._wizard_update_summary()
        self._sync_controls()

    def _cancel_validation(self) -> None:
        if self._validation_after is not None:
            self.after_cancel(self._validation_after)
            self._validation_after = None
        self._validation_generation += 1

    def _queue_validation(self) -> None:
        self._validation_after = None
        if not self._wizard_idle():
            return
        request = (self._validation_generation, self.g80_var.get(), self.out_var.get())
        try:
            self._validation_requests.get_nowait()
        except queue.Empty:
            pass
        self._validation_requests.put_nowait(request)

    def _validation_worker(self) -> None:
        while True:
            generation, source_text, output_text = self._validation_requests.get()
            try:
                source, version = legacy.select_firmware(source_text)
                legacy.validate_output_parent(output_text, source)
                ok = True
                hint = f"공식 펌웨어 확인됨 (v{version}) · 나머지 검사는 빌드 중 진행"
            except Exception as exc:
                ok = False
                hint = str(exc) or "경로를 확인하지 못했습니다."
            self._events.put(("validation", (generation, ok, hint)))

    def _apply_validation(self, generation: int, ok: bool, hint: str) -> None:
        if not self._wizard_idle() or generation != self._validation_generation:
            return
        self._builder_input_ok = ok
        self.g80_hint.configure(text_color=COLORS["success"] if ok else COLORS["danger"])
        self.g80_check_var.set(hint)
        if self._wizard_step == 2:
            self._wizard_update_summary()
        self._sync_controls()

    # ------------------------------------------------------- SD scan/read
    def _wizard_read_job(self, kind: str, worker) -> None:
        self._sd_busy = True
        self._cancel_validation()
        self._wizard_generation += 1
        generation = self._wizard_generation
        self._sync_update_controls()
        self._sync_controls()

        def run() -> None:
            try:
                self._events.put((kind, (generation, worker(), None)))
            except Exception as exc:
                self._events.put((kind, (generation, None, str(exc) or type(exc).__name__)))
        threading.Thread(target=run, daemon=True).start()

    def _wizard_scan(self) -> None:
        if not self._wizard_idle() or self._wizard_step != 1:
            return
        self._wizard_sd = self._wizard_plan = None
        self._pc_only = False
        self._selected_root = None
        self.existing_var.set(False)
        self.sd_var.set("")
        self._sd_cards_data = []
        self._sd_scan_state = "scanning"
        self.badge_var.set("SD 카드를 찾는 중…")
        self.sd_status_var.set("연결된 SD 카드 확인 중…")
        self.sd_state_var.set("찾는 중…")
        self.sd_backup_var.set("—")
        self.sd_next_var.set("SD 카드를 선택하세요.")
        self.target_summary_var.set("SD 카드 미선택")
        self._render_sd_cards()

        def worker():
            cards = []
            for root in legacy.scan_removable_sd():
                try:
                    cards.append((root, legacy.inspect_wizard_sd(root), None))
                except Exception as exc:
                    cards.append((root, None, str(exc) or type(exc).__name__))
            return cards
        self._wizard_read_job("scan", worker)

    def _wizard_manual_sd(self) -> None:
        if not self._wizard_idle() or self._wizard_step != 1:
            return
        path = filedialog.askdirectory(title="SD 카드 최상위 폴더 선택", mustexist=True)
        if path:
            self.sd_var.set(path)
            self._wizard_inspect()

    def _wizard_inspect(self) -> None:
        if not self._wizard_idle() or self._wizard_step != 1:
            return
        selection = self.sd_var.get().strip()
        if not selection:
            return
        self._wizard_sd = self._wizard_plan = None
        self.badge_var.set("SD 상태 확인 중…")
        self.sd_status_var.set("SD 종류와 상태 확인 중…")
        self.sd_state_var.set("확인 중…")
        self.sd_backup_var.set("확인 중…")
        self.sd_next_var.set("확인 중…")
        self._wizard_read_job("inspect", lambda: legacy.inspect_wizard_sd(selection))

    def _handle_scan(self, cards: list, error: str | None) -> None:
        self._sd_scan_state = "idle"
        if error:
            self._sd_cards_data = []
            self.badge_var.set("SD 확인 실패")
            self.sd_status_var.set(error)
            self.sd_state_var.set("확인 실패")
            self.sd_backup_var.set("—")
            self.sd_next_var.set("SD를 다시 꽂고 [새로 고침]을 누르세요.")
            self._render_sd_cards()
            return
        self._sd_cards_data = list(cards or [])
        if not self._sd_cards_data:
            self.sd_var.set("")
            self.badge_var.set("SD 카드 없음")
            self.sd_status_var.set("SD를 PC에 꽂고 [새로 고침]을 누르세요. 안 보이면 [직접 선택…].")
            self.sd_state_var.set("SD 카드 없음")
            self.sd_backup_var.set("—")
            self.sd_next_var.set("SD를 PC에 꽂고 [새로 고침]을 누르세요.")
            self._render_sd_cards()
        elif len(self._sd_cards_data) == 1:
            root, sd, err = self._sd_cards_data[0]
            if sd is not None:
                self._wizard_accept_snapshot(sd)
            else:
                self.badge_var.set("SD 확인 실패")
                self.sd_status_var.set(err or "SD 상태를 확인하지 못했습니다.")
                self.sd_state_var.set("확인 실패")
                self.sd_backup_var.set("—")
                self.sd_next_var.set("SD를 다시 꽂고 [새로 고침]을 누르세요.")
                self._render_sd_cards()
        else:
            self.badge_var.set("SD 카드 선택")
            self.sd_status_var.set("목록에서 사용할 SD 카드를 선택하세요.")
            self.sd_state_var.set("선택 전")
            self.sd_backup_var.set("—")
            self.sd_next_var.set("SD 카드를 클릭하세요.")
            self._render_sd_cards()

    def _wizard_accept_snapshot(self, sd) -> None:
        self._wizard_sd = sd
        self._pc_only = False
        self.existing_var.set(False)
        root_text = str(sd.root)
        self.sd_var.set(root_text)
        self._selected_root = root_text
        if root_text in [entry[0] for entry in self._sd_cards_data]:
            self._sd_cards_data = [
                (entry[0], sd if entry[0] == root_text else entry[1],
                 None if entry[0] == root_text else entry[2])
                for entry in self._sd_cards_data
            ]
        else:
            self._sd_cards_data.insert(0, (root_text, sd, None))
        self.badge_var.set(sd.badge)
        states = sd.markers.states if sd.markers else {}
        active = ", ".join(f"{legacy.MARKER_LABELS.get(name, name)} ({name})"
                           for name, state in states.items() if state == "active") or "없음"
        self.current_markers.set("켜진 옵션: " + active)
        kind = {"map": "순정 지도 SD", "blank": "업데이트 전용 SD",
                "package": "설치 파일 SD"}.get(sd.target.kind, "자동 쓰기 불가") \
            if sd.target else "자동 쓰기 불가"
        self.sd_status_var.set(f"{root_text} · {kind}"
                               + (f" · 확인 필요: {sd.warning}" if sd.warning else ""))
        current, backup, nxt = legacy.wizard_sd_guide(sd)
        self.sd_state_var.set(current)
        self.sd_backup_var.set(backup)
        self.sd_next_var.set(nxt)
        self.mode_var.set("install" if self._wizard_can_install() else "recovery")
        patched = sd.badge == legacy.BADGE_INSTALLED
        self.install_radio.configure(text="업데이트 · 재설치" if patched else "설치 · 업데이트")
        self.recovery_var.set("DISABLE_GCS")
        self.clear_recovery_var.set(False)
        for name, var in self.flag_vars.items():
            var.set(states.get(name) == "active")
        self.disable_once_var.set(legacy.disable_once_default_on(sd))
        self.target_summary_var.set(self._target_summary(sd))
        self._render_sd_cards()
        self._advanced_btn_refresh()
        if self._wizard_step == 2:
            self._wizard_update_summary()
        self._sync_controls()

    def _advanced_btn_refresh(self) -> None:
        self.advanced_btn.configure(text=self._advanced_label())

    # ----------------------------------------------------------- sync controls
    def _sync_direct_write_controls(self) -> None:
        # Legacy hook name kept for parity; the modern window uses _sync_controls.
        self._sync_controls()

    def _style_primary(self, *, text: str, enabled: bool, danger: bool) -> None:
        self._primary_danger = bool(enabled and danger)
        self.next_btn.configure(
            text=text,
            state="normal" if enabled else "disabled",
            fg_color=(COLORS["danger"] if danger else COLORS["accent"]) if enabled else COLORS["disabled_bg"],
            hover_color=(COLORS["danger_hover"] if danger else COLORS["accent_hover"]) if enabled else COLORS["disabled_bg"],
            text_color="#FFFFFF" if enabled else COLORS["disabled_text"],
        )

    def _style_option_cards(self) -> None:
        install_active = (self.mode_var.get() == "install" and self._wizard_can_install()
                          and not self._pc_only)
        recovery_active = (self.mode_var.get() == "recovery" and self._wizard_can_recover()
                           and not self._pc_only)
        for card, active in ((self.install_card, install_active), (self.recovery_card, recovery_active)):
            card.configure(border_width=2 if active else 1,
                           border_color=COLORS["accent"] if active else COLORS["border"],
                           fg_color=COLORS["accent_soft"] if active else COLORS["card"])
        for value, (card, _radio) in self.recovery_option_cards.items():
            selected = self.recovery_var.get() == value
            danger = value == "UNINSTALL_GCS"
            card.configure(
                border_width=2 if selected else 1,
                border_color=(COLORS["danger"] if danger else COLORS["accent"]) if selected else COLORS["border"],
                fg_color=(COLORS["danger_soft"] if danger else COLORS["accent_soft"]) if selected else COLORS["card"],
            )

    def _sync_controls(self) -> None:
        idle, step = self._wizard_idle(), self._wizard_step
        install, recovery = self._wizard_can_install(), self._wizard_can_recover()
        states = self._wizard_sd.markers.states if self._wizard_sd and self._wizard_sd.markers else {}
        # screen 1
        screen1 = idle and step == 1
        for control in (self.sd_refresh_btn, self.sd_choose_btn, self.pc_only_btn):
            control.configure(state="normal" if screen1 else "disabled")
        sd_selected = self._wizard_sd is not None
        for btn in (self.check_btn, self.logs_btn):
            btn.configure(state="normal" if idle and sd_selected else "disabled")
        self.issue_btn.configure(state="normal" if idle else "disabled")
        # screen 2
        screen2 = idle and step == 2
        self.change_sd_btn.configure(state="normal" if screen2 else "disabled")
        self.existing_check.configure(state="normal" if screen2 and install and not self._pc_only else "disabled")
        self.existing_entry.configure(state="normal" if screen2 and install and not self._pc_only else "disabled")
        self.existing_btn.configure(state="normal" if screen2 and install and not self._pc_only else "disabled")
        self.install_radio.configure(state="normal" if screen2 and install and not self._pc_only else "disabled")
        self.recovery_radio.configure(state="normal" if screen2 and recovery and not self._pc_only else "disabled")
        for control in (self.source_entry, self.source_btn, self.output_entry, self.output_btn):
            control.configure(state="normal" if idle else "disabled")
        self.dpi_segment.configure(state="normal" if idle else "disabled")
        self._toggle_custom_dpi()
        self.clear_recovery.configure(state="normal" if idle and install and not self._pc_only else "disabled")
        install_panel_idle = idle and install and not self._pc_only
        for name, control in self.flag_checks.items():
            if name == "DISABLE_GCS_ONCE":
                editable = install_panel_idle and self._disable_once_offered()
            else:
                editable = install_panel_idle and not (name not in ("KEEP_INSTALLER", "GCS_DIAG")
                                                       and states.get(name) == "active")
            control.configure(state="normal" if editable else "disabled")
        recovery_idle = idle and recovery and not self._pc_only
        self.recovery_diag_check.configure(state="normal" if recovery_idle else "disabled")
        self.recovery_watchdog_check.configure(
            state="normal" if recovery_idle and states.get("RESET_GCS_WATCHDOG") != "active" else "disabled")
        once_ok = recovery_idle and recovery_once_offered(self._wizard_sd)
        for value, (_card, radio) in self.recovery_option_cards.items():
            enabled = once_ok if value == "DISABLE_GCS_ONCE" else recovery_idle
            radio.configure(state="normal" if enabled else "disabled")
        self.advanced_btn.configure(
            state="normal" if screen2 and install and not self._pc_only else "disabled")
        self._style_option_cards()
        # screen 3 buttons
        for btn, available, padx in (
                (self.open_btn, bool(self._last_output), (0, 5)),
                (self.preserved_btn, bool(self._last_preserved_output), (0, 5)),
                (self.backup_btn, bool(self._last_write_backup), 0)):
            btn.configure(state="normal" if idle and available else "disabled")
            btn.pack_forget()
            if available:
                btn.pack(side="left", padx=padx)
        self.prev_btn.configure(state="normal" if idle and step == 2 else "disabled")
        # primary CTA
        danger = False
        if step == 1:
            label = "다음 →"
            allowed = install or recovery
        elif step == 2:
            allowed = idle and self._wizard_plan is not None
            if self._pc_only:
                label = "PC에 설치 파일 만들기 →"
            elif self.mode_var.get() == "recovery":
                choice = self.recovery_var.get()
                danger = choice == "UNINSTALL_GCS"
                label = {
                    "UNINSTALL_GCS": "완전 제거 준비 →",
                    "DISABLE_GCS_ONCE": "1회성 순정 부팅 준비 →",
                }.get(choice, "순정 부팅 준비 →")
            else:
                label = "SD에 설치 파일 준비 →"
        elif step == 3:
            label = "작업 중…" if self._running else "처음으로"
            allowed = idle and self._work_done
        else:
            label, allowed = "다음 →", False
        self._style_primary(text=label, enabled=bool(idle and allowed), danger=danger)

    # ---------------------------------------------------------- execution
    def _wizard_execute(self, plan) -> None:
        self._running = True
        self._work_done = False
        self._wizard_active_plan = plan
        self._last_write_backup = None
        self._cancel_validation()
        self._show_screen(3)
        self.wizard_title.set("준비 중")
        self.wizard_subtitle.set("작업 중 SD를 빼지 마세요. 차량 동작은 별도로 확인해야 합니다.")
        self.progress_view.pack(fill="x")
        self.done_view.pack_forget()
        self.status_var.set("작업 준비 중…")
        self.preserved_var.set("")
        self.progress.set(0)
        self.next_steps_var.set("")
        self.done_title_var.set("")
        self.result_message_var.set("")
        self.result_message_label.pack_forget()
        self.next_steps_frame.pack_forget()
        self.details_toggle.pack_forget()
        self.details_frame.pack_forget()
        self._details_open = False
        self.details_toggle.configure(text="▸ 자세히 보기")
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self._sync_update_controls()
        self._sync_controls()

        def worker() -> None:
            result = legacy.execute_wizard_plan(
                plan, lambda pct, msg: self._events.put(("progress", (pct, msg))))
            self._events.put(("result", result))
        threading.Thread(target=worker, daemon=True).start()

    def _check_sd_card(self) -> None:
        if not self._wizard_idle() or self._wizard_sd is None:
            return
        selected = self._wizard_sd

        def worker():
            if legacy._sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError("SD 카드가 바뀌었습니다. 다시 확인하세요.")
            result = legacy.check_sd_card(selected.root)
            if legacy._sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError("SD 카드가 바뀌었습니다. 다시 확인하세요.")
            return result
        self._wizard_read_job("diagnostic", worker)

    def _collect_logs(self) -> None:
        if not self._wizard_idle() or self._wizard_sd is None:
            return
        selected = self._wizard_sd
        chosen = filedialog.asksaveasfilename(
            title="진단 로그 ZIP 저장", defaultextension=".zip",
            initialfile=f"bug_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip",
            filetypes=[("ZIP", "*.zip")])
        if not chosen:
            return

        def worker():
            if legacy._sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError("SD 카드가 바뀌었습니다. 다시 확인하세요.")
            output = Path(chosen).resolve()
            if selected.root == output or selected.root in output.parents:
                raise ValueError("로그 ZIP은 SD가 아닌 PC 폴더에 저장하세요.")
            result = legacy.collect_bug_report_zip(selected.root, output, sanitize=True)
            if legacy._sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError(f"수집 중 SD 카드가 바뀌었습니다. 이 로그 ZIP은 공유하지 말고 다시 확인하세요: {output}")
            return result
        self._wizard_read_job("logzip", worker)

    # ------------------------------------------------------------ event loop
    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                pct, msg = payload
                self.progress.set(min(0.99, max(self.progress.get(), pct / 100)))
                self.status_var.set(f"{pct}% · {msg}")
                self._append_log(msg)
            elif kind == "result":
                self._handle_result(payload)
            elif kind == "validation":
                self._apply_validation(*payload)
            elif kind == "update_check":
                self._handle_update_check(*payload)
            elif kind in ("scan", "inspect", "diagnostic", "logzip"):
                self._handle_read_event(kind, payload)
        self.after(100, self._poll_events)

    def _handle_read_event(self, kind: str, payload) -> None:
        generation, result, error = payload
        if generation != self._wizard_generation:
            return
        self._sd_busy = False
        if kind == "scan":
            self._handle_scan(result or [], error)
        elif kind == "inspect":
            if error:
                self.badge_var.set("SD 확인 실패")
                self.sd_status_var.set(error)
                self._wizard_sd = None
                self._selected_root = None
                self.sd_state_var.set("확인 실패")
                self.sd_backup_var.set("—")
                self.sd_next_var.set("SD를 다시 꽂고 [새로 고침]을 누르세요.")
                self._render_sd_cards()
            else:
                self._wizard_accept_snapshot(result)
        elif error:
            messagebox.showerror("점검·로그 수집 실패", error)
        elif kind == "diagnostic":
            ok, lines = result
            (messagebox.showinfo if ok else messagebox.showwarning)("SD 검사 결과", "\n".join(lines))
        else:
            path, included = result
            messagebox.showinfo("진단 로그 ZIP 완료",
                                f"전화번호 마스킹 · {len(included)}개 파일\n{path}")
        self._sync_update_controls()
        self._sync_controls()
        self._offer_pending_release()

    def _handle_result(self, result) -> None:
        if result.package is not None:
            self._last_output = result.package
            self._append_log(f"완성 폴더: {result.package}")
        if result.copied is not None and result.copied.backup:
            self._last_write_backup = result.copied.backup
            self._append_log(f"SD 백업 폴더: {result.copied.backup}")
        if result.preserved is not None:
            self._remember_preserved_output(result.preserved)
        self._running = False
        self._work_done = True
        self._wizard_sd = self._wizard_plan = None
        paths = ((f"완성 폴더: {result.package}\n" if result.package else "")
                 + (f"보존된 폴더: {result.preserved}\n" if result.preserved else "")
                 + (f"SD 백업 폴더: {result.copied.backup}\n"
                    if result.copied and result.copied.backup else ""))
        self.progress_view.pack_forget()
        self.done_view.pack(fill="x")
        if result.error:
            self.status_var.set("작업 중단 — SD 상태를 다시 확인하세요.")
            self.wizard_title.set("작업 중단")
            self.wizard_subtitle.set("")
            self.done_icon.configure(text="✕", fg_color=COLORS["danger"])
            self.done_title_var.set("작업 중단")
            self.result_message_var.set(
                result.error + "\n확인이 끝나지 않았습니다. 이 SD를 차에 꽂지 마세요.")
            self.result_message_label.configure(text_color=COLORS["danger"])
            self.result_message_label.pack(anchor="w", pady=(12, 0))
            self.preserved_var.set(paths)
            self.next_steps_frame.pack_forget()
            self._append_log("[오류] " + result.error)
            self.details_toggle.pack(anchor="w", pady=(14, 0))
            self._details_open = False
            self._wizard_toggle_details()
            messagebox.showerror(
                "작업 중단",
                paths + result.error + "\n\n확인이 끝나지 않았습니다. 이 SD를 차에 꽂지 마세요.")
        else:
            self.progress.set(1.0)
            self.status_var.set("")
            self.wizard_title.set("완료")
            self.wizard_subtitle.set("")
            self.done_icon.configure(text="✓", fg_color=COLORS["success_solid"])
            self.done_title_var.set("완료")
            self.result_message_var.set("PC 준비를 마쳤습니다. 아래 순서만 확인하고 차에 꽂으세요.")
            self.result_message_label.configure(text_color=COLORS["text"])
            self.result_message_label.pack(anchor="w", pady=(12, 0))
            self.preserved_var.set(paths)
            plan = self._wizard_active_plan
            if plan is not None:
                self.next_steps_var.set(plan_next_steps(plan))
                self.next_steps_frame.pack(fill="x", pady=(12, 0))
            else:
                self.next_steps_frame.pack_forget()
            self.details_toggle.configure(text="▸ 자세히 보기")
            self.details_toggle.pack(anchor="w", pady=(14, 0))
            self.details_frame.pack_forget()
            self._details_open = False
        self._sync_update_controls()
        self._sync_controls()
        self._offer_pending_release()

    # ---------------------------------------------------- logging / folders
    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _open_last_output(self) -> None:
        if self._last_output is not None:
            legacy.open_folder(self._last_output)

    def _remember_preserved_output(self, path: Path) -> None:
        self._last_preserved_output = path
        self.preserved_var.set(f"최근에 보존된 폴더: {path}")
        self.preserved_btn.configure(state="disabled" if self._running else "normal")

    def _open_preserved_output(self) -> None:
        if self._last_preserved_output is not None:
            legacy.open_folder(self._last_preserved_output)

    # --------------------------------------------------------- update check
    def _sync_update_controls(self) -> None:
        busy = self._running or self._update_checking or self._sd_busy
        state = "disabled" if busy else "normal"
        self.update_btn.configure(state=state)
        if self._update_link_visible:
            self.update_link_btn.configure(state=state)

    def _manual_update_check(self) -> None:
        if self._running or self._update_checking or self._sd_busy:
            return
        self._begin_update_check(manual=True)

    def _begin_update_check(self, manual: bool) -> None:
        if self._update_checking:
            return
        self._update_checking = True
        self._sync_update_controls()
        if manual:
            self.update_status_var.set("확인 중…")

        def worker() -> None:
            try:
                release = legacy.check_for_update()
                self._events.put(("update_check", (manual, release, None)))
            except Exception as exc:
                self._events.put(("update_check", (manual, None, str(exc))))
        threading.Thread(target=worker, daemon=True).start()

    def _show_release_link(self, text: str, url: str) -> None:
        self._release_url = url
        self.update_link_btn.configure(text=text, width=_text_width(text, 24))
        if not self._update_link_visible:
            self.update_link_btn.pack(side="left", padx=(0, 6), before=self.update_status_label)
            self._update_link_visible = True

    def _open_release_link(self) -> None:
        self._open_release_page(self._release_url or legacy.RELEASES_URL)

    def _handle_update_check(self, manual: bool, release, error: str | None) -> None:
        self._update_checking = False
        self._sync_update_controls()
        url = legacy.RELEASES_URL
        if error is not None:
            self.update_status_var.set("확인 실패" if manual else "")
        elif release is None:
            self.update_status_var.set("최신 버전")
        else:
            # check_for_update validates the release against the fixed repository.
            self.update_status_var.set(f"새 버전 v{release.version}")
            if release.release_url.startswith(legacy.RELEASES_URL + "/tag/"):
                url = release.release_url
            self._show_release_link("릴리스 열기", url)
        # Startup checks are informational only; never pop up or open a browser.
        # An explicit button click opens the official page even if the API is
        # offline or there is no newer stable release.
        if manual:
            if self._running or self._sd_busy:
                self._pending_update_url = url
            else:
                self._open_release_page(url)

    def _open_release_page(self, url: str) -> None:
        try:
            if not webbrowser.open(url):
                raise RuntimeError("브라우저를 열지 못했습니다.")
        except Exception:
            messagebox.showwarning(
                "릴리스 페이지 열기 실패",
                f"브라우저에서 공식 릴리스 페이지를 직접 열어 주세요.\n{url}")

    def _offer_pending_release(self) -> None:
        if self._running or self._sd_busy:
            return
        url, self._pending_update_url = self._pending_update_url, None
        if url:
            self._open_release_page(url)

    def _on_close(self) -> None:
        if self._running:
            if not messagebox.askyesno(
                    "작업 중 · 정말 끌까요?",
                    "작업이 끝날 때까지 기다리세요.\n\n"
                    "강제 종료 시 SD에 불완전한 파일이 남을 수 있습니다. 확인하지 않은 SD는 차에 꽂지 마세요. "
                    "기존 PC 완성 폴더와 순정 파일은 유지됩니다.\n\n"
                    "정말 끌까요?",
                    default=messagebox.NO):
                return
        self._cancel_validation()
        self.destroy()


def main() -> int:
    app = ModernWizardApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
