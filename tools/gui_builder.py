#!/usr/bin/env python3
"""
1-Click Windows/Desktop GUI Builder for Genesis DH -> G80 2018 GCS + Android Auto.

Zero WSL, zero terminal, zero OEM files bundled.
Users pick their own official GENESIS_G80_2018_DIS_GCS folder, optionally choose
an Android Auto DPI preset (120~240), and click [SD 카드 패키지 생성].
"""

from __future__ import annotations

import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import NamedTuple
from tkinter import filedialog, messagebox, scrolledtext, ttk

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_sd_native import run_build  # noqa: E402
from builder_workflow import (  # noqa: E402
    VerifiedPackagePublishError, build_verified_package, select_firmware, validate_output_parent,
    SDMarkerSnapshot, get_sd_marker_state, set_sd_marker,
    SDWriteTarget, SDWriteResult, inspect_sd_write_target, copy_verified_package_to_sd,
    _sd_volume_info, _sd_root_entries, _sd_regular, _sd_hash, _SD_OEM_APPUPGRADE_SHA256,
)
from collect_logs import check_sd_card, collect_bug_report_zip  # noqa: E402
from builder_updater import (  # noqa: E402
    __version__, UPSTREAM_BASE, check_for_update, can_auto_update, prepare_update, launch_update_helper,
    discard_prepared_update, ReleaseInfo, PreparedUpdate, run_apply_update, signal_update_started,
)

APP_TITLE = f"제네시스 DH 안드로이드 오토 · SD 패키지 준비 (v{__version__} 개발판)"
GITHUB_ISSUES_URL = "https://github.com/emrdole-kr/genesis-dh-g80-gcs-aa/issues/new/choose"

SD_MARKER_ROWS = (
    ("DISABLE_GCS", "다음 부팅에 GCS를 비활성화하고 임시 순정 부팅을 요청", True),
    ("UNINSTALL_GCS", "다음 부팅에 순정 시작 파일 복원을 요청 (완전 복원)", True),
    ("RESET_GCS_WATCHDOG", "부팅 실패 카운터 초기화 요청 (1회성)", False),
    ("KEEP_INSTALLER", "검증 성공 뒤에도 설치 트리거를 유지하여 SD 재사용", True),
    ("GCS_DIAG", "다음 진단 시점의 상태 스냅샷을 SD에 기록하도록 요청", False),
)


DPI_PRESETS: list[tuple[str, int | None]] = [
    ("190 (패치 기본값 — 추천)", None),
    ("240 (순정 기본값 — 큰 아이콘)", 240),
    ("200 (약간 넓게)", 200),
    ("180 (쾌적)", 180),
    ("160 (Coolwalk 넓은 분할화면)", 160),
    ("140 (더 넓게)", 140),
    ("120 (초광역 — 작은 글씨)", 120),
    ("직접 입력 (100~260)", -1),
]


def open_folder(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


class BuilderApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("850x760")
        self.minsize(700, 670)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._running = False
        self._sd_busy = False
        self._sd_writing = False
        self._sd_copy_active = False
        self._builder_input_ok = False
        self._sd_snapshot: SDMarkerSnapshot | None = None
        self._update_checking = False
        self._update_downloading = False
        self._update_applying = False
        self._pending_release: ReleaseInfo | None = None
        self._last_update_release: ReleaseInfo | None = None
        self._offered_versions: set[str] = set()
        self._validation_after: str | None = None
        self._validation_generation = 0
        self._validation_requests: queue.Queue[tuple[int, str, str]] = queue.Queue(maxsize=1)
        self._last_output: Path | None = None
        self._last_preserved_output: Path | None = None
        self._mutable_controls: list[ttk.Widget] = []
        documents = Path.home() / "Documents"
        default_out = (documents if documents.is_dir() else Path.home()) / "GenesisDH_packages"

        self.g80_var = tk.StringVar()
        self.out_var = tk.StringVar(value=str(default_out))
        self.status_var = tk.StringVar(value="공식 GENESIS_G80_2018_DIS_GCS 폴더를 선택해 주세요.")
        self.dpi_label_var = tk.StringVar(value=DPI_PRESETS[0][0])  # Default: 190 patch default
        self.custom_dpi_var = tk.StringVar(value="190")
        self.g80_check_var = tk.StringVar(value="")
        self.preserved_var = tk.StringVar(value="")
        self.update_status_var = tk.StringVar(value=f"현재 v{__version__}")
        self.sd_var = tk.StringVar()
        self.sd_status_var = tk.StringVar(value="차량용 SD 카드 최상위 경로를 선택하세요.")
        self._sd_marker_vars = {name: tk.StringVar(value="—") for name, _, _ in SD_MARKER_ROWS}

        self._build_ui()
        threading.Thread(target=self._validation_worker, daemon=True).start()
        self.g80_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self.out_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self._validate_g80_hint()
        self.after(100, self._poll_events)
        self.after(750, lambda: self._begin_update_check(manual=False))

    def _build_ui(self) -> None:
        # Separate tabs keep all five marker rows visible without squeezing
        # package build controls or the log view on small laptop displays.
        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True)
        container = ttk.Frame(notebook, padding=12)
        sd_page = ttk.Frame(notebook, padding=12)
        notebook.add(container, text="PC 패키지 생성")
        notebook.add(sd_page, text="SD 마커 관리")

        # Header
        hdr = ttk.Label(
            container,
            text="제네시스 DH · Android Auto 패키지 만들기",
            font=("Segoe UI", 13, "bold"),
        )
        hdr.pack(anchor="w", pady=(0, 2))
        ttk.Label(container, text=f"포크 v{__version__} · Upstream 기준: {UPSTREAM_BASE}",
                  foreground="#444444").pack(anchor="w", pady=(0, 2))
        updates = ttk.Frame(container)
        updates.pack(fill="x", pady=(0, 4))
        self.update_btn = ttk.Button(updates, text="업데이트 확인", command=self._manual_update_check)
        self.update_btn.pack(side="left", padx=(0, 8))
        ttk.Label(updates, textvariable=self.update_status_var, wraplength=570).pack(side="left")
        sub = ttk.Label(
            container,
            text="① 공식 G80 펌웨어 선택  →  ② PC 저장 폴더 선택  →  ③ 패키지 검증 및 생성",
            foreground="#444444",
        )
        sub.pack(anchor="w", pady=(0, 4))
        ttk.Label(container, text="개발판: QEMU 복구 시험 통과 · 실차 검증 전 · SD 복사와 차량 설치는 별개입니다.",
                  foreground="#a33b00", wraplength=660).pack(anchor="w", pady=(0, 8))

        # Section 1: G80 source folder
        f1 = ttk.LabelFrame(container, text="1. 공식 G80 2018 펌웨어 (다운로드된 상위 폴더도 선택 가능)", padding=10)
        f1.pack(fill="x", pady=5)
        row1 = ttk.Frame(f1)
        row1.pack(fill="x")
        self.source_entry = ttk.Entry(row1, textvariable=self.g80_var)
        self.source_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.source_btn = ttk.Button(row1, text="찾아보기...", command=self._browse_g80)
        self.source_btn.pack(side="right")
        self.g80_hint = ttk.Label(f1, textvariable=self.g80_check_var, foreground="#0a7d32", wraplength=640)
        self.g80_hint.pack(anchor="w", pady=(4, 0))

        # Section 2: Output folder
        f2 = ttk.LabelFrame(container, text="2. PC 저장 위치 (완성본은 별도 새 폴더에 저장)", padding=10)
        f2.pack(fill="x", pady=5)
        row2 = ttk.Frame(f2)
        row2.pack(fill="x")
        self.output_entry = ttk.Entry(row2, textvariable=self.out_var)
        self.output_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.output_btn = ttk.Button(row2, text="찾아보기...", command=self._browse_out)
        self.output_btn.pack(side="right")
        ttk.Label(f2, text="PC에 먼저 생성·검증합니다. SD 쓰기는 별도 버튼과 확인창에서 실행하며 기존 PC 결과도 유지합니다.", foreground="#555555", wraplength=650).pack(anchor="w", pady=(4, 0))

        # Section 3: Android Auto DPI
        f3 = ttk.LabelFrame(container, text="3. 화면 크기 (선택 사항 · 기본값 권장)", padding=10)
        f3.pack(fill="x", pady=5)
        row3 = ttk.Frame(f3)
        row3.pack(fill="x")
        ttk.Label(row3, text="DPI 프리셋:").pack(side="left", padx=(0, 8))
        self.dpi_combo = ttk.Combobox(
            row3,
            textvariable=self.dpi_label_var,
            values=[lbl for lbl, _ in DPI_PRESETS],
            state="readonly",
            width=36,
        )
        self.dpi_combo.pack(side="left")
        self.dpi_combo.bind("<<ComboboxSelected>>", lambda *_: self._toggle_custom_dpi())
        ttk.Label(row3, text="   직접 값:").pack(side="left")
        self.custom_spin = ttk.Spinbox(row3, from_=100, to=260, textvariable=self.custom_dpi_var, width=6, state="disabled")
        self.custom_spin.pack(side="left", padx=(4, 0))
        ttk.Label(
            f3,
            text="※ 설치 후에도 SD 카드 최상위의 AA_DPI.txt 숫자(100~260)만 바꾸면 재설치 없이 즉시 DPI를 변경할 수 있습니다.",
            foreground="#555555", wraplength=650,
        ).pack(anchor="w", pady=(6, 0))

        # Section 4: Actions & Progress
        act = ttk.Frame(container)
        act.pack(fill="x", pady=(10, 6))
        self.build_btn = ttk.Button(act, text="SD 카드 패키지 생성", command=self._start_build)
        self.build_btn.pack(side="left")
        self.open_btn = ttk.Button(act, text="완성 폴더 열기", command=self._open_last_output, state="disabled")
        self.open_btn.pack(side="left", padx=8)
        self.preserved_btn = ttk.Button(act, text="보존 검증본 열기", command=self._open_preserved_output, state="disabled")
        self.preserved_btn.pack(side="left", padx=4)
        ttk.Button(act, text="복구 안내", command=self._show_recovery).pack(side="left", padx=4)
        write_actions = ttk.Frame(container)
        write_actions.pack(fill="x", pady=(0, 6))
        self.direct_write_btn = ttk.Button(write_actions, text="SD에 바로 쓰기 (생성 후 복사)",
                                           command=lambda: self._choose_sd_write_target(True), state="disabled")
        self.direct_write_btn.pack(side="left", padx=(0, 6))
        self.existing_write_btn = ttk.Button(write_actions, text="기존 검증 패키지 SD에 복사",
                                             command=lambda: self._choose_sd_write_target(False))
        self.existing_write_btn.pack(side="left")
        ttk.Label(container, text="PC 검증본을 보존하고 확인된 FAT32 SD에 설치 파일만 복사합니다. 자동 포맷하지 않습니다.",
                  foreground="#555555", wraplength=680).pack(anchor="w", pady=(0, 4))
        ttk.Label(container, textvariable=self.status_var, wraplength=680).pack(anchor="w", pady=(0, 4))
        ttk.Label(container, textvariable=self.preserved_var, foreground="#a33b00", wraplength=680).pack(anchor="w")

        self.progress = ttk.Progressbar(container, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=(0, 8))

        self.log_box = scrolledtext.ScrolledText(container, height=12, state="disabled", font=("Consolas", 9))
        self.log_box.pack(fill="both", expand=True)

        self._mutable_controls = [self.source_entry, self.source_btn, self.output_entry,
                                  self.output_btn, self.dpi_combo, self.custom_spin]
        self._build_sd_ui(sd_page)
        self._sync_direct_write_controls()

    def _build_sd_ui(self, parent) -> None:
        ttk.Label(parent, text="SD 마커 관리", font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(0, 6))
        ttk.Label(parent, text="PC에서 선택한 카드에 마커 파일만 작성합니다. 차량에서 직접 복구·설치를 실행하지 않습니다.",
                  wraplength=680, foreground="#555555").pack(anchor="w", pady=(0, 8))
        path_frame = ttk.LabelFrame(parent, text="대상 SD · 최상위 경로", padding=8)
        path_frame.pack(fill="x", pady=(0, 8))
        path_row = ttk.Frame(path_frame)
        path_row.pack(fill="x")
        ttk.Entry(path_row, textvariable=self.sd_var, state="readonly").pack(side="left", fill="x", expand=True)
        self.sd_choose_btn = ttk.Button(path_row, text="SD 선택…", command=self._browse_sd)
        self.sd_choose_btn.pack(side="left", padx=6)
        self.sd_refresh_btn = ttk.Button(path_row, text="새로 고침", command=self._refresh_sd_state, state="disabled")
        self.sd_refresh_btn.pack(side="left")
        ttk.Label(path_frame, textvariable=self.sd_status_var, wraplength=680).pack(anchor="w", pady=(8, 0))
        markers = ttk.LabelFrame(parent, text="현재 마커 · 생성 / 해제", padding=8)
        markers.pack(fill="x", pady=(0, 8))
        markers.columnconfigure(0, weight=1)
        self._sd_marker_buttons = {}
        for index, (name, description, can_clear) in enumerate(SD_MARKER_ROWS):
            row = index * 2
            ttk.Label(markers, text=name, font=("Segoe UI", 10, "bold")).grid(row=row, column=0, sticky="w", pady=(6, 0))
            ttk.Label(markers, textvariable=self._sd_marker_vars[name], width=11).grid(row=row, column=1, padx=4, sticky="w")
            on = ttk.Button(markers, text="진단 마커 만들기" if name == "GCS_DIAG" else "생성",
                            command=self._create_diag_marker if name == "GCS_DIAG" else lambda n=name: self._change_sd_marker(n, True),
                            state="disabled")
            on.grid(row=row, column=2, padx=4, sticky="ew")
            off = None
            if can_clear:
                off = ttk.Button(markers, text="해제", command=lambda n=name: self._change_sd_marker(n, False), state="disabled")
                off.grid(row=row, column=3, padx=4, sticky="ew")
            ttk.Label(markers, text=description, foreground="#555555", wraplength=650).grid(
                row=row+1, column=0, columnspan=4, sticky="w", pady=(0, 4))
            self._sd_marker_buttons[name] = (on, off)
            if name == "GCS_DIAG":
                self.diag_btn = on
        ttk.Label(parent, text="UNINSTALL_GCS는 다음 부팅에 복원을 요청합니다. 차량 정차 후 복구 안내를 확인하고 사용하세요.",
                  wraplength=680, foreground="#a33b00").pack(anchor="w", pady=(4, 6))
        checks = ttk.LabelFrame(parent, text="SD 읽기 전용 점검 · 진단 로그", padding=8)
        checks.pack(fill="x")
        self.check_btn = ttk.Button(checks, text="SD 읽기 전용 점검", command=self._check_sd_card)
        self.logs_btn = ttk.Button(checks, text="로그 ZIP 만들기", command=self._collect_logs)
        for btn in (self.check_btn, self.logs_btn):
            btn.pack(side="left", padx=3)
        ttk.Button(checks, text="GitHub 제보", command=lambda: webbrowser.open(GITHUB_ISSUES_URL)).pack(side="left", padx=3)
        self._sync_sd_controls()

    def _sync_sd_controls(self) -> None:
        available = not (self._running or self._update_downloading or self._sd_busy)
        self.sd_choose_btn.configure(state="normal" if available else "disabled")
        selected = bool(self.sd_var.get().strip())
        for button in (self.sd_refresh_btn, self.check_btn, self.logs_btn):
            button.configure(state="normal" if available and selected else "disabled")
        snapshot = self._sd_snapshot
        writable = available and snapshot is not None and snapshot.writable
        for name, (on, off) in self._sd_marker_buttons.items():
            state = snapshot.states.get(name, "blocked") if snapshot is not None else "blocked"
            on.configure(state="normal" if writable and state == "inactive" else "disabled")
            if off is not None:
                off.configure(state="normal" if writable and state == "active" else "disabled")

    def _sync_direct_write_controls(self) -> None:
        idle = not (self._running or self._update_downloading or self._sd_busy)
        self.direct_write_btn.configure(state="normal" if idle and self._builder_input_ok else "disabled")
        self.existing_write_btn.configure(state="normal" if idle else "disabled")

    def _choose_sd_write_target(self, build_first: bool) -> None:
        if self._running or self._update_downloading or self._sd_busy:
            return
        package = None
        if not build_first:
            if self._last_output is not None:
                package = self._last_output
            else:
                chosen = filedialog.askdirectory(title="검증된 PC 패키지 폴더 선택", mustexist=True)
                if not chosen:
                    return
                package = Path(chosen)
        selected = filedialog.askdirectory(title="설치 파일을 복사할 FAT32 SD 최상위 선택", mustexist=True)
        if not selected:
            return
        self._begin_sd_job(False)
        self.status_var.set("선택 SD의 드라이브 유형·용량·파티션 확인 중…")
        def worker() -> None:
            try:
                self._events.put(("sd_write_target", (inspect_sd_write_target(selected), package, build_first, None)))
            except Exception as exc:
                self._events.put(("sd_write_target", (None, package, build_first, str(exc))))
        threading.Thread(target=worker, daemon=True).start()

    def _handle_sd_write_target(self, target: SDWriteTarget | None, package: Path | None,
                                build_first: bool, error: str | None) -> None:
        self._sd_busy = self._sd_writing = False
        if target is None or not target.writable:
            self.status_var.set("SD 쓰기 대상 확인 실패")
            messagebox.showerror("SD 쓰기 대상 확인", error or "SD 카드가 읽기 전용입니다.")
        else:
            kind = {"blank": "빈 업데이트 전용 SD", "map": "순정 지도 SD",
                    "package": "기존 업데이트 SD"}.get(target.kind, target.kind)
            action = "PC 패키지를 먼저 생성·검증한 뒤 SD에 쓰기" if build_first else f"기존 PC 패키지 검증 후 SD에 쓰기\n{package}"
            text = (f"대상: {target.root} ({kind})\n여유 공간: {target.free_bytes / 1024**3:.2f} GiB\n\n"
                    f"{action}\n\n"
                    "순정 지도·펌웨어·복구 마커는 변경하지 않습니다. 확인된 기존 AppUpgrade와 설치 파일은 보존하고, "
                    "검증되지 않은 충돌 파일이 있으면 중단합니다. SD를 뽑지 마세요.\n"
                    "이것은 SD 준비 작업이며 실제 차량 설치는 별도로 확인해야 합니다. 계속할까요?")
            if messagebox.askyesno("SD 쓰기 확인", text, default=messagebox.NO):
                self._sd_snapshot = None
                if build_first:
                    self._start_build(target)
                elif package is not None:
                    self._start_existing_sd_copy(package, target)
                if self._running:
                    return
            else:
                self.status_var.set("SD 쓰기 취소 · 원본 유지")
        self._sync_sd_controls()
        self._validate_g80_hint()
        self._sync_update_controls()
        self._sync_direct_write_controls()
        self._offer_pending_release()

    def _start_existing_sd_copy(self, package: Path, target: SDWriteTarget) -> None:
        if self._running or self._update_downloading or self._sd_busy:
            return
        self._sd_copy_active = True
        self._set_running(True)
        self.status_var.set("PC 패키지 재검증 및 SD 복사 중…")
        self.progress["value"] = 0
        pc_verified = self._last_output == package
        threading.Thread(target=lambda: self._run_sd_copy(package, target, pc_verified), daemon=True).start()

    def _run_sd_copy(self, package: Path, target: SDWriteTarget, pc_verified: bool) -> None:
        """Worker only; do not touch Tk while writing removable media."""
        try:
            result = copy_verified_package_to_sd(package, target,
                progress=lambda pct, msg: self._events.put(("sd_copy_progress", (pct, msg))))
            self._events.put(("sd_copy_result", (package, target, result, None, pc_verified)))
        except Exception as exc:
            self._events.put(("sd_copy_result", (package, target, None, str(exc), pc_verified)))

    def _finish_sd_copy(self, package: Path, target: SDWriteTarget,
                        result: SDWriteResult | None, error: str | None, pc_verified: bool) -> None:
        self._sd_copy_active = False
        # An unverified manually selected folder never becomes a completed build
        # just because the SD copy was attempted.
        if pc_verified or result is not None:
            self._last_output = package
        self._set_running(False)
        self.sd_var.set(str(target.root))
        self._sd_snapshot = None
        for var in self._sd_marker_vars.values():
            var.set("확인 필요")
        if result is None:
            self.status_var.set("SD 복사 실패 · PC 패키지 보존")
            self.sd_status_var.set("복사 실패 · 카드 상태 다시 확인 필요")
            self._append_log(f"[SD COPY ERROR] {error}")
            messagebox.showerror("SD 복사 실패",
                f"{error}\n\nPC 패키지 보존: {package}\nSD 복사 완료를 확인하기 전 차량에 사용하지 마세요.")
        else:
            self.progress["value"] = 100
            self.status_var.set("SD 복사 및 파일 무결성 검증 완료 (실차 설치 승인 아님)")
            self._append_log(f"[SD COPY] {result.files}개 파일 검증 완료: {result.root}")
            backup = f"\n보존 폴더: {result.backup}" if result.backup else ""
            messagebox.showinfo("SD 쓰기 완료", f"대상: {result.root}\n{result.files}개 파일 복사·검증 완료{backup}\nPC 검증본: {package}\n\n안전하게 제거하기 전 카드 상태를 확인하세요. 실차 설치가 검증됐다는 의미는 아닙니다.")
            self._refresh_sd_state()
        self._sync_sd_controls()
        self._sync_direct_write_controls()
        self._offer_pending_release()

    def _browse_sd(self) -> None:
        if self._running or self._update_downloading or self._sd_busy:
            return
        chosen = filedialog.askdirectory(title="Genesis DH 차량용 SD 카드 최상위 선택", mustexist=True)
        if chosen:
            self.sd_var.set(chosen)
            self._refresh_sd_state()

    def _refresh_sd_state(self) -> None:
        if self._running or self._update_downloading or self._sd_busy or not self.sd_var.get().strip():
            return
        selected = self.sd_var.get()
        self._sd_snapshot = None
        for var in self._sd_marker_vars.values():
            var.set("확인 중…")
        self.sd_status_var.set("선택한 SD 경로와 마커 상태 확인 중…")
        self._begin_sd_job(False)
        def worker() -> None:
            try:
                self._events.put(("sd_job", (get_sd_marker_state(selected), None, None)))
            except Exception as exc:
                self._events.put(("sd_job", (None, str(exc), None)))
        threading.Thread(target=worker, daemon=True).start()

    def _begin_sd_job(self, writing: bool) -> None:
        self._sd_busy = True
        self._sd_writing = writing
        self.build_btn.configure(state="disabled")
        self._sync_update_controls()
        self._sync_sd_controls()
        self._sync_direct_write_controls()

    def _finish_sd_job(self, snapshot: SDMarkerSnapshot | None, error: str | None, action: str | None) -> None:
        self._sd_busy = self._sd_writing = False
        self._sd_snapshot = snapshot
        if snapshot is None:
            for var in self._sd_marker_vars.values():
                var.set("확인 불가")
            self.sd_status_var.set(error or "SD 상태 확인 실패")
            # A failed write never silently refreshes to a possibly swapped card.
            if action:
                messagebox.showerror("SD 마커 작업 실패", f"{error}\n\n카드와 마커 상태를 다시 확인하세요.")
        else:
            self.sd_var.set(str(snapshot.root))
            hint = f"확인된 SD: {snapshot.root} · " + ("마커 변경 가능" if snapshot.writable else "읽기 전용 / 변경 불가")
            blocked = [f"{name}: {snapshot.details.get(name, '파일 상태 확인 필요')}"
                       for name, state in snapshot.states.items() if state == "blocked"]
            if blocked:
                hint += "\n" + " · ".join(blocked)
            self.sd_status_var.set(hint)
            for name, var in self._sd_marker_vars.items():
                var.set({"active": "있음", "inactive": "없음", "blocked": "확인 필요"}.get(snapshot.states.get(name), "확인 불가"))
            if action:
                self._append_log(f"[SD MARKER] {action} · {snapshot.root}")
                if action.startswith("GCS_DIAG"):
                    messagebox.showinfo("GCS_DIAG 생성 완료", "진단 요청 마커를 생성했습니다. 안전하게 정차한 상태에서 증상을 재현한 뒤 로그 ZIP을 수집하세요.")
        self._sync_sd_controls()
        self._validate_g80_hint()
        self._sync_update_controls()
        self._offer_pending_release()

    def _change_sd_marker(self, name: str, enabled: bool) -> None:
        snapshot = self._sd_snapshot
        can_clear = {row[0]: row[2] for row in SD_MARKER_ROWS}
        if name not in can_clear or (not enabled and not can_clear[name]):
            return
        if self._running or self._update_downloading or self._sd_busy or snapshot is None or not snapshot.writable:
            return
        if snapshot.states.get(name) != ("inactive" if enabled else "active"):
            return
        # Keep the specific target identity captured before the dialog. The
        # backend rechecks it after consent and rejects a removed/swapped SD.
        if name == "UNINSTALL_GCS" and enabled:
            if not messagebox.askyesno("완전 순정 복원 요청", f"대상: {snapshot.root}\n\nUNINSTALL_GCS를 생성하면 다음 차량 부팅 때 순정 시작 파일 복원을 요청합니다. 실차 복원은 여기에서 실행하지 않습니다. 계속할까요?", default=messagebox.NO):
                return
        elif name in ("RESET_GCS_WATCHDOG", "GCS_DIAG") and enabled:
            if not messagebox.askyesno("SD 마커 생성", f"대상: {snapshot.root}\n\n{name} 마커를 생성할까요? 정차 상태에서만 차량을 확인하세요.", default=messagebox.NO):
                return
        elif name in ("DISABLE_GCS", "UNINSTALL_GCS") and not enabled:
            if not messagebox.askyesno("순정 부팅/복원 요청 해제", f"대상: {snapshot.root}\n\n{name} 마커를 해제할까요? 다음 차량 부팅 시 해당 순정 요청이 취소됩니다.", default=messagebox.NO):
                return
        action = f"{name} {'생성' if enabled else '해제'}"
        self.sd_status_var.set(f"{action} 중…")
        self._begin_sd_job(True)
        def worker() -> None:
            try:
                self._events.put(("sd_job", (set_sd_marker(snapshot, name, enabled), None, action)))
            except Exception as exc:
                self._events.put(("sd_job", (None, str(exc), action)))
        threading.Thread(target=worker, daemon=True).start()

    def _browse_g80(self) -> None:
        chosen = filedialog.askdirectory(title="GENESIS_G80_2018_DIS_GCS 폴더 선택")
        if chosen:
            self.g80_var.set(chosen)

    def _browse_out(self) -> None:
        chosen = filedialog.askdirectory(title="SD 카드 패키지 출력 폴더 선택")
        if chosen:
            self.out_var.set(chosen)

    def _check_sd_card(self) -> None:
        sd = self.sd_var.get()
        if not sd or self._sd_busy:
            return
        try:
            ok, lines = check_sd_card(Path(sd))
        except Exception as exc:
            messagebox.showerror("SD 점검 실패", str(exc))
            return
        report = "\n".join(lines)
        self._append_log("[SD CHECK]\n" + report)
        if ok:
            messagebox.showinfo("SD 카드 점검 정상", report)
        else:
            messagebox.showwarning("SD 카드 점검 주의/오류", report)

    def _create_diag_marker(self) -> None:
        self._change_sd_marker("GCS_DIAG", True)

    def _collect_logs(self) -> None:
        sd = self.sd_var.get()
        if not sd or self._sd_busy:
            return
        try:
            base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
            out_zip = base / f"bug_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"
            zpath, included = collect_bug_report_zip(Path(sd), out_zip, sanitize=True)
            self._append_log(f"[LOG] 버그 리포트 생성: {zpath} ({len(included)}개 파일)")
            if messagebox.askyesno(
                "로그 묶기 완료",
                f"진단 로그 {len(included)}개 파일을 묶었습니다 (전화번호 자동 마스킹):\n\n{zpath}\n\n"
                "폴더를 열까요? (GitHub 버그 제보 페이지에 .zip을 끌어다 놓으세요.)",
            ):
                open_folder(zpath.parent)
        except Exception as exc:
            messagebox.showerror("로그 수집 실패", str(exc))

    def _toggle_custom_dpi(self) -> None:
        selected = self.dpi_label_var.get()
        is_custom = not self._running and selected == DPI_PRESETS[-1][0]
        self.custom_spin.configure(state="normal" if is_custom else "disabled")

    def _selected_dpi(self) -> int | None:
        selected = self.dpi_label_var.get()
        for lbl, val in DPI_PRESETS:
            if lbl == selected:
                if val == -1:
                    dpi = int(self.custom_dpi_var.get().strip())
                    if not (100 <= dpi <= 260):
                        raise ValueError("직접 입력 DPI는 100~260 사이여야 합니다.")
                    return dpi
                return val
        return None

    def _cancel_validation(self) -> None:
        if self._validation_after is not None:
            self.after_cancel(self._validation_after)
            self._validation_after = None
        self._validation_generation += 1

    def _validate_g80_hint(self) -> None:
        """Debounce edits and avoid filesystem calls on Tk's event thread."""
        if self._running or self._update_downloading or self._sd_busy:
            return
        self._cancel_validation()
        self.build_btn.configure(state="disabled")
        self._builder_input_ok = False
        self._sync_direct_write_controls()
        self.g80_hint.configure(foreground="#555555")
        if not self.g80_var.get().strip():
            self.g80_check_var.set("공식 G80 2018 펌웨어 폴더를 선택해 주세요.")
            return
        if not self.out_var.get().strip():
            self.g80_check_var.set("PC 저장 폴더를 선택해 주세요.")
            return
        self.g80_check_var.set("입력 경로 확인 중…")
        self._validation_after = self.after(250, self._queue_validation)

    def _queue_validation(self) -> None:
        self._validation_after = None
        if self._running or self._update_downloading or self._sd_busy:
            return
        request = (self._validation_generation, self.g80_var.get(), self.out_var.get())
        # Keep only the newest waiting request. One daemon worker is sufficient
        # even if a sleeping/network drive blocks an earlier check.
        try:
            self._validation_requests.get_nowait()
        except queue.Empty:
            pass
        self._validation_requests.put_nowait(request)

    def _validation_worker(self) -> None:
        while True:
            generation, source_text, output_text = self._validation_requests.get()
            try:
                source, version = select_firmware(source_text)
                validate_output_parent(output_text, source)
                ok = True
                hint = f"지원 버전 확인: {version} · 필수 파일 4개 확인 (전체 무결성은 생성 중 검사)"
            except Exception as exc:
                ok = False
                hint = str(exc) or "경로를 확인하지 못했습니다."
            self._events.put(("validation", (generation, ok, hint)))

    def _apply_validation(self, generation: int, ok: bool, hint: str) -> None:
        if self._running or self._update_downloading or self._sd_busy or generation != self._validation_generation:
            return
        self.g80_hint.configure(foreground="#0a7d32" if ok else "#a33b00")
        self.g80_check_var.set(hint)
        self.build_btn.configure(state="normal" if ok else "disabled")
        self._builder_input_ok = ok
        self._sync_direct_write_controls()

    def _set_running(self, running: bool) -> None:
        self._running = running
        if running:
            self._cancel_validation()
        for control in self._mutable_controls:
            control.configure(state="disabled" if running else "normal")
        self.dpi_combo.configure(state="disabled" if running else "readonly")
        self._toggle_custom_dpi()
        self.open_btn.configure(state="normal" if not running and self._last_output else "disabled")
        self.preserved_btn.configure(state="normal" if not running and self._last_preserved_output else "disabled")
        if running:
            self.build_btn.configure(state="disabled")
        else:
            self._validate_g80_hint()
        self._sync_update_controls()
        self._sync_sd_controls()
        self._sync_direct_write_controls()

    def _open_last_output(self) -> None:
        if self._last_output is not None:
            open_folder(self._last_output)

    def _remember_preserved_output(self, path: Path) -> None:
        self._last_preserved_output = path
        self.preserved_var.set(f"최근 보존 검증본: {path}")
        self.preserved_btn.configure(state="disabled" if self._running else "normal")

    def _open_preserved_output(self) -> None:
        if self._last_preserved_output is not None:
            open_folder(self._last_preserved_output)

    def _on_close(self) -> None:
        if self._sd_writing:
            if not messagebox.askyesno("SD 마커 작업 중 · 종료?", "SD 쓰기가 진행 중입니다. 작업 완료 후 종료하는 것을 권장합니다. 응답이 멈춘 경우만 종료하고 마커 상태를 다시 확인하세요. 종료할까요?", default=messagebox.NO):
                return
        if self._update_applying:
            messagebox.showinfo("업데이트 준비 중", "안전한 교체 도우미 시작을 확인 중입니다. 잠시 기다려 주세요.")
            return
        if self._update_downloading:
            if not messagebox.askyesno("다운로드 중 · 종료?", "다운로드가 아직 끝나지 않았습니다. 종료하면 검증되지 않은 파일은 실행되지 않으며 기존 EXE는 유지됩니다. 정말 종료하시겠습니까?", default=messagebox.NO):
                return
        if self._running:
            if not messagebox.askyesno(
                "생성 진행 중 · 강제 종료?",
                "정상 생성 중에는 완료될 때까지 기다리는 것을 권장합니다.\n\n"
                "응답이 장시간 멈춘 경우에만 강제 종료하세요. 미완성 .building_ 폴더 또는 SD 스테이징/보존 파일이 남을 수 있습니다. "
                "검증 확인 없이 SD를 차량에 사용하지 마세요. 기존 PC 검증본 및 순정 파일은 보존됩니다.\n\n"
                "정말 강제 종료하시겠습니까?",
                default=messagebox.NO,
            ):
                return
        self._cancel_validation()
        self.destroy()

    def _show_recovery(self) -> None:
        messagebox.showinfo("복구 안내 (개발판)",
            "실차 검증 전 개발판입니다. 현재 순정 SD와 펌웨어는 보존하세요.\n\n"
            "DISABLE_GCS: GCS를 잠시 비활성화하고 순정 부팅을 요청합니다.\n"
            "UNINSTALL_GCS: 순정 시작 파일 복원을 요청합니다. 복구 파일은 보존됩니다.\n\n"
            "이 GUI는 실제 차량 설치나 복구 실행을 하지 않습니다. 이상 증상이 있거나 복구가 확인되지 않으면 "
            "순정을 유지하고 정비 지원을 받으세요. 물리 저장장치 고장 및 정전 내구성은 보증되지 않습니다.")

    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _start_build(self, sd_target: SDWriteTarget | None = None) -> None:
        if self._running or self._update_downloading or self._sd_busy:
            return
        try:
            # Snapshot only strings here; verify again in the build thread.
            # Filesystem calls can block if a drive goes asleep after preview.
            source_text = self.g80_var.get().strip()
            output_text = self.out_var.get().strip()
            if not source_text or not output_text:
                raise ValueError("펌웨어 및 PC 저장 폴더를 선택해 주세요.")
            aa_dpi = self._selected_dpi()
        except (ValueError, OSError) as exc:
            messagebox.showerror("입력 확인", str(exc))
            return
        self._sd_copy_active = sd_target is not None
        self._set_running(True)
        self.progress["value"] = 0
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.status_var.set("1/6 · 공식 펌웨어 확인 중")
        self._append_log(f"선택한 펌웨어 경로: {source_text}")
        self._append_log(f"PC 저장 위치: {output_text}")

        def worker() -> None:
            try:
                result = build_verified_package(Path(source_text), Path(output_text), aa_dpi,
                    build=run_build,
                    progress=lambda pct, msg: self._events.put(("progress", (pct, msg))))
                if sd_target is None:
                    self._events.put(("done", result))
                else:
                    self._run_sd_copy(result, sd_target, True)
            except VerifiedPackagePublishError as exc:
                self._events.put(("publish_error", exc))
            except Exception as exc:
                self._events.put(("error", str(exc)))

        # After explicit force-exit confirmation, this worker cannot keep the
        # process alive indefinitely. Unpublished folders are never auto-used.
        threading.Thread(target=worker, daemon=True).start()

    def _sync_update_controls(self) -> None:
        busy = self._running or self._update_checking or self._update_downloading or self._sd_busy
        self.update_btn.configure(state="disabled" if busy else "normal")

    def _manual_update_check(self) -> None:
        if self._running or self._update_downloading or self._update_checking or self._sd_busy:
            return
        self._begin_update_check(manual=True)

    def _begin_update_check(self, manual: bool) -> None:
        if self._update_checking or self._update_downloading:
            return
        self._update_checking = True
        self._sync_update_controls()
        if manual:
            self.update_status_var.set(f"현재 v{__version__} · 확인 중…")

        def check_worker() -> None:
            try:
                release = check_for_update()
                self._events.put(("update_check_result", (manual, release, None)))
            except Exception as exc:
                self._events.put(("update_check_result", (manual, None, str(exc))))

        threading.Thread(target=check_worker, daemon=True).start()

    def _handle_update_check(self, manual: bool, release: ReleaseInfo | None, error: str | None) -> None:
        self._update_checking = False
        self._sync_update_controls()
        if error is not None:
            # Startup check is best-effort: no dialog or error state on failure.
            self.update_status_var.set(f"현재 v{__version__}" + (" · 확인 실패" if manual else ""))
            if manual and not self._running and not self._sd_busy:
                messagebox.showwarning("업데이트 확인 실패", "네트워크 또는 GitHub 상태를 확인하세요. 기존 빌더는 그대로 사용할 수 있습니다.")
            return
        if release is None:
            self._pending_release = None
            self.update_status_var.set(f"현재 v{__version__} · 새 안정 버전 없음")
            if manual and not self._running and not self._sd_busy:
                messagebox.showinfo("업데이트 확인", "새 안정 버전이 없습니다.")
            return
        self._last_update_release = release
        self.update_status_var.set(f"현재 v{__version__} · 새 버전 v{release.version}")
        if self._running or self._update_downloading or self._sd_busy:
            if release.version not in self._offered_versions:
                self._pending_release = release
            return
        if manual or release.version not in self._offered_versions:
            self._offer_release(release)

    def _offer_pending_release(self) -> None:
        if self._running or self._update_downloading or self._sd_busy:
            return
        release, self._pending_release = self._pending_release, None
        if release is not None and release.version not in self._offered_versions:
            self._offer_release(release)

    def _offer_release(self, release: ReleaseInfo) -> None:
        if self._running or self._update_downloading or self._sd_busy:
            if release.version not in self._offered_versions:
                self._pending_release = release
            return
        # Consume before showing the modal, regardless of the user's answer.
        self._pending_release = None
        self._last_update_release = release
        self._offered_versions.add(release.version)
        notes = release.notes.strip()[:1200] or "변경 설명은 릴리스 페이지에서 확인할 수 있습니다."
        info = f"현재 v{__version__} → 새 버전 v{release.version}\n\n{notes}\n\n"
        if not can_auto_update():
            if messagebox.askyesno("새 버전 안내", info + "현재 환경에서는 EXE 자동 교체를 지원하지 않습니다. 공식 릴리스 페이지를 열까요?", default=messagebox.NO):
                webbrowser.open(release.release_url)
            return
        if not messagebox.askyesno("새 안정 버전", info +
                "새 EXE와 SHA-256 목록을 다운로드해 검증할까요? 검증 후 교체 여부를 다시 확인합니다. "
                "무서명 EXE는 Windows SmartScreen 경고가 나타날 수 있습니다.", default=messagebox.NO):
            return
        self._set_update_downloading(True)
        self.update_status_var.set(f"v{release.version} 다운로드 및 SHA-256 검증 중…")

        def download_worker() -> None:
            try:
                prepared = prepare_update(release)
                self._events.put(("update_prepared", prepared))
            except Exception as exc:
                self._events.put(("update_error", str(exc)))

        threading.Thread(target=download_worker, daemon=True).start()

    def _set_update_downloading(self, active: bool) -> None:
        self._update_downloading = active
        if active:
            self._cancel_validation()
            self.build_btn.configure(state="disabled")
        else:
            self._update_applying = False
            self._validate_g80_hint()
        self._sync_update_controls()
        self._sync_sd_controls()
        self._sync_direct_write_controls()

    def _handle_prepared_update(self, prepared: PreparedUpdate) -> None:
        self.update_status_var.set("새 EXE SHA-256 검증 완료 · 교체 확인 대기")
        if not messagebox.askyesno("다운로드 검증 완료",
            "새 EXE의 SHA-256 및 크기 검증이 완료되었습니다. 기존 EXE를 백업하고 지금 종료·교체·재실행할까요? "
            "실패하면 기존 파일은 보존됩니다.", default=messagebox.NO):
            try:
                discard_prepared_update(prepared)
            except Exception as exc:
                self.update_status_var.set(f"현재 v{__version__} · 임시 파일 정리 실패")
                messagebox.showwarning("업데이트 취소", f"기존 EXE는 유지됩니다. 임시 파일을 실행하지 마세요.\n\n{exc}")
            else:
                self.update_status_var.set(f"현재 v{__version__} · 업데이트 취소")
            finally:
                self._set_update_downloading(False)
            return
        self._update_applying = True
        self.update_status_var.set("교체 도우미 시작 확인 중…")

        def apply_worker() -> None:
            try:
                log = launch_update_helper(prepared)
                self._events.put(("update_helper_ready", log))
            except Exception as exc:
                error = f"{exc}\n검증된 임시 파일 보존: {prepared.staged_path}"
                self._events.put(("update_error", error))

        threading.Thread(target=apply_worker, daemon=True).start()

    def _handle_custom_event(self, kind, payload) -> bool:
        return False

    def _poll_events(self) -> None:
        stages = ("공식 펌웨어 확인", "펌웨어 읽기", "패치 파일 생성",
                  "브리지 준비", "패키지 묶기", "최종 23개 파일 검증")
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if self._handle_custom_event(kind, payload):
                continue
            if kind == "sd_job":
                self._finish_sd_job(*payload)
            elif kind == "sd_write_target":
                self._handle_sd_write_target(*payload)
            elif kind == "sd_copy_progress":
                pct, msg = payload
                self.progress["value"] = min(99, max(0, pct))
                self.status_var.set(f"SD 복사 · {pct}%")
                self._append_log(msg)
            elif kind == "sd_copy_result":
                self._finish_sd_copy(*payload)
            elif kind == "update_check_result":
                self._handle_update_check(*payload)
            elif kind == "update_prepared":
                self._handle_prepared_update(payload)
            elif kind == "update_helper_ready":
                self._cancel_validation()
                self.destroy()
                return
            elif kind == "update_error":
                self._set_update_downloading(False)
                self.update_status_var.set(f"현재 v{__version__} · 업데이트 실패")
                if self._last_update_release is not None:
                    if messagebox.askyesno("업데이트 실패",
                        f"기존 EXE는 유지됩니다.\n\n{payload}\n\n공식 릴리스 페이지를 열까요?",
                        default=messagebox.NO):
                        webbrowser.open(self._last_update_release.release_url)
                else:
                    messagebox.showerror("업데이트 실패", f"기존 EXE는 유지됩니다.\n\n{payload}")
            elif kind == "validation":
                self._apply_validation(*payload)
            elif kind == "progress":
                pct, msg = payload
                self.progress["value"] = min(99, max(float(self.progress["value"]), pct))
                self._append_log(msg)
                if msg.startswith("[") and len(msg) >= 5 and msg[1] in "123456" and msg[2:5] == "/6]":
                    step = int(msg[1])
                    self.status_var.set(f"{step}/6 · {stages[step-1]}")
            elif kind == "done":
                self._last_output = Path(str(payload))
                self._set_running(False)
                self.progress["value"] = 100
                self.status_var.set("완료 · 23/23 파일 검증 통과 (실차 설치 승인 아님)")
                self._append_log(f"완성 폴더: {self._last_output}")
                if messagebox.askyesno("PC 패키지 완성",
                    f"23/23 MD5 파일 검사 통과!\n\n{self._last_output}\n\n"
                    "이것은 PC용 검증 결과이며 실차 설치 승인은 아닙니다. 순정 SD를 보존하세요.\n\n"
                    "완성 폴더를 열까요?"):
                    self._open_last_output()
            elif kind == "publish_error":
                self._sd_copy_active = False
                self._remember_preserved_output(payload.staging)
                self._set_running(False)
                self.status_var.set("23/23 검증 완료 · 폴더 이동 실패, 검증본 보존")
                self._append_log(f"\n[PUBLISH ERROR] {payload}")
                if messagebox.askyesno("검증본 보존됨",
                    f"{payload}\n\n이것은 실차 설치 승인이 아닙니다. 검증본 폴더를 열까요?"):
                    self._open_preserved_output()
            elif kind == "error":
                self._sd_copy_active = False
                self._set_running(False)
                self.status_var.set("생성 실패 · 완성본으로 저장하지 않았습니다")
                self._append_log(f"\n[ERROR] {payload}")
                messagebox.showerror("빌드 실패",
                    "공식 펌웨어 버전/다운로드 상태, 저장 공간, PC 경로를 확인하세요.\n"
                    "기존 완성 패키지는 그대로 유지됩니다. .building_ 임시 폴더가 남아 있으면 사용하지 마세요.\n\n"
                    f"상세 오류: {payload}")
            # Result modals must have returned before offering a deferred update.
            if kind in ("done", "publish_error", "error"):
                self._offer_pending_release()
        self.after(100, self._poll_events)


class WizardSD(NamedTuple):
    root: Path
    serial: int
    writable: bool
    badge: str
    markers: SDMarkerSnapshot | None
    target: SDWriteTarget | None
    backup: str
    warning: str


class WizardPlan(NamedTuple):
    sd: WizardSD | None
    mode: str
    recovery: str
    source: str
    output: str
    dpi: int | None
    operations: tuple[tuple[str, bool], ...]


def scan_removable_sd() -> list[str]:
    """List all valid removable FAT32 roots, irrespective of map data."""
    if os.name != "nt":
        return []
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetLogicalDrives.restype = ctypes.c_uint32
    kernel.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    kernel.GetDriveTypeW.restype = ctypes.c_uint32
    mask = kernel.GetLogicalDrives()
    roots = []
    for i in range(26):
        if mask & (1 << i):
            root = chr(ord("A") + i) + ":\\"
            if kernel.GetDriveTypeW(ctypes.c_wchar_p(root)) != 2:
                continue
            try:
                checked, _, _ = _sd_volume_info(root)
                roots.append(str(checked))
            except (ValueError, OSError):
                continue
    return roots


def inspect_wizard_sd(selection: str) -> WizardSD:
    root, serial, writable = _sd_volume_info(selection)
    entries = _sd_root_entries(root)
    try:
        markers = get_sd_marker_state(root)
    except (ValueError, OSError):
        markers = None
    try:
        target, error = inspect_sd_write_target(root), ""
    except (ValueError, OSError) as exc:
        target, error = None, str(exc)
    backup_path = entries.get("appupgrade.stock.bak")
    app = entries.get("appupgrade")
    stock = bool(app and _sd_regular(app) and _sd_hash(app)[1] == _SD_OEM_APPUPGRADE_SHA256)
    backup_ok = bool(backup_path and _sd_regular(backup_path)
                     and _sd_hash(backup_path)[1] == _SD_OEM_APPUPGRADE_SHA256)
    backup = ("기존 순정 백업 보존" if backup_ok else "기존 백업 확인 필요" if backup_path
              else "순정 AppUpgrade 자동 백업 예정" if stock else "순정 AppUpgrade 백업 대상 없음")
    if markers and any(markers.states.get(n) == "active" for n in ("DISABLE_GCS", "UNINSTALL_GCS")):
        badge = "복구 마커 활성"
    elif "install_gcs_v1.sh" in entries or "appupgrade.installed" in entries:
        badge = "설치됨 (SD 패치 파일 기준 · 실차 미확인)"
    else:
        badge = "미패치"
    warnings = []
    if target and target.kind == "map" and (not (stock or backup_ok) or (backup_path and not backup_ok)):
        target = None
        error = "확인된 순정 AppUpgrade 또는 정확한 백업이 없습니다. 수동 확인이 필요합니다."
    if not writable:
        warnings.append("읽기 전용 카드: 쓰기 불가")
    if ".lge.upgrade.xml" not in entries:
        warnings.append("DH 순정 버전 정보 없음: 차량에서 업데이트가 인식되지 않을 수 있습니다.")
    if target is None:
        warnings.append("패치 쓰기 제한: " + error)
    if markers is None:
        warnings.append("복구 마커 변경은 확인된 DH/패키지 카드에서만 가능합니다.")
    if markers and any(v == "blocked" for v in markers.states.values()):
        warnings.append("비정상 마커가 있습니다. 원인을 해결한 뒤 다시 확인하세요.")
    identity = root, serial, writable
    if (_sd_volume_info(root) != identity
            or markers and (markers.root, markers.volume_serial, markers.writable) != identity
            or target and (target.root, target.volume_serial, target.writable) != identity):
        raise ValueError("검사 중 SD 카드가 변경되었습니다.")
    return WizardSD(root, serial, writable, badge, markers, target, backup, "\n".join(warnings))


def wizard_marker_operations(sd: WizardSD, mode: str, recovery: str,
                             flags: dict[str, bool], clear_recovery: bool) -> tuple[tuple[str, bool], ...]:
    """Generate exactly the confirmed actions. Never delete one-shot markers."""
    states = sd.markers.states if sd.markers else {}
    if any(value == "blocked" for value in states.values()):
        raise ValueError("비정상 마커를 확인한 뒤 다시 선택하세요.")
    ops = []
    if mode == "recovery":
        if sd.markers is None or recovery not in ("DISABLE_GCS", "UNINSTALL_GCS"):
            raise ValueError("확인된 DH/패키지 SD와 복구 모드를 선택하세요.")
        if states.get(recovery) != "active":
            ops.append((recovery, True))
        other = "UNINSTALL_GCS" if recovery == "DISABLE_GCS" else "DISABLE_GCS"
        if states.get(other) == "active":
            ops.append((other, False))
    elif mode == "install":
        if sd.target is None:
            raise ValueError("패치 쓰기 검증을 통과한 SD가 아닙니다.")
        if clear_recovery:
            ops.extend((name, False) for name in ("DISABLE_GCS", "UNINSTALL_GCS")
                       if states.get(name) == "active")
    else:
        raise ValueError("작업 모드를 선택하세요.")
    for name in ("KEEP_INSTALLER", "RESET_GCS_WATCHDOG", "GCS_DIAG"):
        selected, active = flags.get(name, False), states.get(name) == "active"
        if selected and not active:
            ops.append((name, True))
        elif name == "KEEP_INSTALLER" and active and not selected:
            ops.append((name, False))
    return tuple(ops)


def recheck_wizard_sd(expected: WizardSD) -> WizardSD:
    current = inspect_wizard_sd(str(expected.root))
    def identity(sd):
        return (sd.root, sd.serial, sd.writable, sd.badge, sd.backup, sd.markers,
                sd.target.kind if sd.target else None)
    if not current.writable or identity(current) != identity(expected):
        raise ValueError("SD 카드 또는 확인한 상태가 변경되었습니다. 다시 선택하세요.")
    return current


def apply_wizard_markers(sd: WizardSD, operations: tuple[tuple[str, bool], ...],
                         *, after_copy: bool = False, report=lambda *_: None) -> None:
    if not operations:
        return
    current = get_sd_marker_state(sd.root)
    if current.volume_serial != sd.serial or not current.writable:
        raise ValueError("SD 카드가 변경되었거나 읽기 전용입니다.")
    if sd.markers is not None and current != sd.markers:
        raise ValueError("확인했던 마커 상태가 변경되었습니다.")
    if sd.markers is None and (not after_copy or any(v != "inactive" for v in current.states.values())):
        raise ValueError("복사 후 마커 상태를 재검증하지 못했습니다.")
    for name, enabled in operations:
        report(f"{name} {'생성' if enabled else '해제'}")
        current = set_sd_marker(current, name, enabled)



class WizardResult(NamedTuple):
    package: Path | None
    copied: SDWriteResult | None
    error: str
    preserved: Path | None


def execute_wizard_plan(plan: WizardPlan, progress, *, build=run_build) -> WizardResult:
    package = None
    copied = None
    try:
        if plan.mode == "pc":
            progress(0, "PC 패키지 생성 및 검증")
            package = build_verified_package(Path(plan.source), Path(plan.output), plan.dpi,
                build=build, progress=progress)
            return WizardResult(package, None, "", None)
        if plan.sd is None:
            raise ValueError("SD 카드 선택이 필요합니다.")
        progress(1, "SD 카드와 확인한 설정 재검증")
        sd = recheck_wizard_sd(plan.sd)
        if plan.mode in ("install", "existing"):
            if sd.target is None:
                raise ValueError("패치 쓰기 검증을 통과하지 못했습니다.")
            candidate = Path(plan.source)
            if plan.mode == "install":
                progress(5, "PC 패키지 생성 및 검증")
                package = build_verified_package(candidate, Path(plan.output), plan.dpi,
                    build=build, progress=lambda p, m: progress(5 + p * 45 // 100, m))
                candidate = package
            sd = recheck_wizard_sd(plan.sd)
            if sd.target is None:
                raise ValueError("SD 카드가 변경되었습니다.")
            progress(50, "SD 임시 복사 및 전체 SHA-256 검증")
            copied = copy_verified_package_to_sd(candidate, sd.target,
                progress=lambda p, m: progress(50 + p * 44 // 100, m))
            package = candidate
        elif plan.mode != "recovery":
            raise ValueError("알 수 없는 작업 모드")
        progress(95, "확인한 복구/고급 마커 반영")
        apply_wizard_markers(sd, plan.operations, after_copy=copied is not None,
                            report=lambda msg: progress(96, msg))
        progress(100, "PC 작업 완료 · 차량 설치/복구 성공을 의미하지 않습니다.")
        return WizardResult(package, copied, "", None)
    except VerifiedPackagePublishError as exc:
        return WizardResult(package, copied, str(exc), exc.staging)
    except Exception as exc:
        return WizardResult(package, copied, str(exc) or type(exc).__name__, None)


def wizard_summary(plan: WizardPlan) -> str:
    sd = plan.sd
    if plan.mode == "pc":
        return (f"작업: PC 패키지만 생성\nSD 드라이브: 선택하지 않음 · 쓰기 없음\n"
                f"G80 펌웨어: {plan.source}\nPC 검증본 저장: {plan.output}\n"
                f"화면 크기: {plan.dpi if plan.dpi is not None else 190} DPI\n마커: 변경 없음")
    if sd is None:
        raise ValueError("SD 카드 선택이 필요합니다.")
    action = ("업데이트 / 재설치" if sd.badge.startswith("설치됨") else "패치 설치") if plan.mode in ("install", "existing") else (
        "임시 순정 부팅 요청 (DISABLE_GCS)" if plan.recovery == "DISABLE_GCS"
        else "완전 복원 요청 (UNINSTALL_GCS)")
    ops = ", ".join(f"{name} {'생성' if enabled else '해제'}" for name, enabled in plan.operations) or "변경 없음"
    lines = [f"SD 드라이브: {sd.root} · {sd.badge}", f"작업: {action}"]
    if plan.mode == "install":
        lines += [f"G80 펌웨어: {plan.source}", f"PC 검증본 저장: {plan.output}",
                  f"화면 크기: {plan.dpi if plan.dpi is not None else 190} DPI",
                  f"순정 AppUpgrade: {sd.backup}"]
    elif plan.mode == "existing":
        lines += [f"기존 PC 패키지: {plan.source}", "펌웨어 / DPI: 기존 패키지 설정 유지",
                  f"순정 AppUpgrade: {sd.backup}"]
    else:
        lines += ["G80 펌웨어 / DPI: 변경 없음", "순정 AppUpgrade: PC에서 변경하지 않음"]
    lines += ["마커: " + ops, "지도·순정 파일 유지 · 포맷하지 않음"]
    if plan.mode in ("install", "existing") and sd.markers:
        retained = [n for n in ("DISABLE_GCS", "UNINSTALL_GCS")
                    if sd.markers.states.get(n) == "active" and (n, False) not in plan.operations]
        if retained:
            lines.append("활성 복구 요청 유지: " + ", ".join(retained) + " (다음 부팅 시 복구 우선 가능)")
    if sd.warning:
        lines += ["주의: " + sd.warning]
    return "\n".join(lines)


class WizardApp(BuilderApp):
    """Three-step guided preparation. Disk checks and writes use workers."""

    def _build_ui(self):
        self.geometry("920x720")
        self.minsize(760, 660)
        self._wizard_step = 1
        self._wizard_sd = self._wizard_plan = None
        self._wizard_generation = 0
        self._work_done = False
        self._pc_only = False
        self.existing_var = tk.BooleanVar(value=False)
        self.existing_path_var = tk.StringVar()
        self.mode_var = tk.StringVar(value="install")
        self.recovery_var = tk.StringVar(value="DISABLE_GCS")
        self.clear_recovery_var = tk.BooleanVar(value=False)
        self.flag_vars = {name: tk.BooleanVar(value=False) for name in ("KEEP_INSTALLER", "RESET_GCS_WATCHDOG", "GCS_DIAG")}
        self.badge_var = tk.StringVar(value="SD를 선택해 주세요.")
        self.summary_var = tk.StringVar()
        self.wizard_title = tk.StringVar()
        self.wizard_subtitle = tk.StringVar()
        self._last_write_backup = None
        style = ttk.Style(self)
        style.configure("Wizard.Primary.TButton", font=("Segoe UI", 10, "bold"), padding=(12, 7))
        style.configure("Wizard.Primary.TRadiobutton", font=("Segoe UI", 11, "bold"), foreground="#175985")
        style.configure("Wizard.Secondary.TRadiobutton", font=("Segoe UI", 10))
        header = ttk.Frame(self, padding=(20, 14, 20, 6))
        header.pack(fill="x")
        ttk.Label(header, text="제네시스 DH · Android Auto 설치 준비", font=("Segoe UI", 17, "bold")).pack(anchor="w")
        banner = ttk.Frame(header)
        banner.pack(fill="x", pady=4)
        ttk.Label(banner, text=f"개발판 v{__version__} · upstream {UPSTREAM_BASE} · 실차 검증 전",
                  foreground="#a33b00").pack(side="left")
        self.update_btn = ttk.Button(banner, text="업데이트 확인", command=self._manual_update_check)
        self.update_btn.pack(side="right")
        ttk.Label(banner, textvariable=self.update_status_var).pack(side="right", padx=8)
        stepper = ttk.Frame(header)
        stepper.pack(fill="x", pady=(8, 0))
        self.step_labels = []
        for text in ("1  SD 선택", "2  작업 선택", "3  확인 및 실행"):
            label = ttk.Label(stepper, text=text, anchor="center", padding=7)
            label.pack(side="left", fill="x", expand=True)
            self.step_labels.append(label)
        ttk.Separator(self).pack(fill="x", padx=20)
        footer = ttk.Frame(self, padding=(20, 10))
        footer.pack(side="bottom", fill="x")
        self.check_btn = ttk.Button(footer, text="SD 읽기 전용 점검", command=self._check_sd_card)
        self.logs_btn = ttk.Button(footer, text="로그 ZIP", command=self._collect_logs)
        self.issue_btn = ttk.Button(footer, text="GitHub 제보", command=lambda: webbrowser.open(GITHUB_ISSUES_URL))
        for btn in (self.check_btn, self.logs_btn, self.issue_btn):
            btn.pack(side="left", padx=(0, 6))
        self.next_btn = ttk.Button(footer, text="다음 →", style="Wizard.Primary.TButton", command=self._wizard_next)
        self.next_btn.pack(side="right")
        self.prev_btn = ttk.Button(footer, text="← 이전", command=self._wizard_prev)
        self.prev_btn.pack(side="right", padx=8)
        self.build_btn = self.next_btn
        body = ttk.Frame(self, padding=(20, 12, 20, 6))
        body.pack(fill="both", expand=True)
        ttk.Label(body, textvariable=self.wizard_title, font=("Segoe UI", 15, "bold")).pack(anchor="w")
        ttk.Label(body, textvariable=self.wizard_subtitle, wraplength=740, foreground="#555555").pack(anchor="w", pady=(4, 10))
        self.pages = [ttk.Frame(body) for _ in range(4)]
        self._wizard_build_sd(self.pages[0])
        self._wizard_build_action(self.pages[1])
        self._wizard_build_confirm(self.pages[2])
        self._wizard_build_progress(self.pages[3])
        self.existing_path_var.trace_add("write", lambda *_: self._sync_direct_write_controls())
        self._wizard_show(1)
        self.after(150, self._wizard_scan)

    def _wizard_build_sd(self, page):
        box = ttk.LabelFrame(page, text="대상 SD 드라이브", padding=16)
        box.pack(fill="x")
        row = ttk.Frame(box)
        row.pack(fill="x")
        self.sd_combo = ttk.Combobox(row, textvariable=self.sd_var, state="readonly", width=28)
        self.sd_combo.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.sd_combo.bind("<<ComboboxSelected>>", lambda *_: self._wizard_inspect())
        self.sd_choose_btn = ttk.Button(row, text="직접 선택…", command=self._wizard_manual_sd)
        self.sd_choose_btn.pack(side="left", padx=(0, 8))
        self.sd_refresh_btn = ttk.Button(row, text="새로 고침", command=self._wizard_scan)
        self.sd_refresh_btn.pack(side="left")
        ttk.Label(box, textvariable=self.badge_var, font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(14, 4))
        ttk.Label(box, textvariable=self.sd_status_var, wraplength=720, justify="left").pack(anchor="w")
        ttk.Label(page, text="이동식 FAT32 드라이브를 찾습니다. 실제 쓰기는 검증된 DH/패키지 또는 지원되는 빈 SD만 가능합니다. 카드 선택 후 작업 완료 전까지 빼지 마세요.",
                  wraplength=720, foreground="#555555").pack(anchor="w", pady=(14, 0))
        self.pc_only_btn = ttk.Button(page, text="PC 패키지만 생성 (SD 없이)", command=self._wizard_pc_only)
        self.pc_only_btn.pack(anchor="w", pady=(14, 0))

    def _wizard_build_action(self, page):
        ttk.Label(page, textvariable=self.badge_var, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 2))
        self.current_markers = tk.StringVar()
        ttk.Label(page, textvariable=self.current_markers, wraplength=720).pack(anchor="w", pady=(0, 6))
        choice = ttk.Frame(page)
        choice.pack(fill="x", pady=(0, 12))
        install = ttk.LabelFrame(choice, text="패치 설치 / 업데이트", padding=12)
        recovery = ttk.LabelFrame(choice, text="순정 복구 요청", padding=12)
        for frame in (install, recovery):
            frame.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self.install_radio = ttk.Radiobutton(install, text="설치 또는 재설치", variable=self.mode_var, value="install", command=self._wizard_mode_changed)
        self.install_radio.pack(anchor="w")
        ttk.Label(install, text="PC에서 검증한 패키지를 SD에 복사", wraplength=300).pack(anchor="w", pady=(4, 0))
        self.recovery_radio = ttk.Radiobutton(recovery, text="복구 모드", variable=self.mode_var, value="recovery", command=self._wizard_mode_changed)
        self.recovery_radio.pack(anchor="w")
        ttk.Label(recovery, text="다음 차량 부팅용 복구 마커 작성", wraplength=300).pack(anchor="w", pady=(4, 0))
        self.install_panel = ttk.LabelFrame(page, text="설치 설정", padding=12)
        self.existing_check = ttk.Checkbutton(self.install_panel, text="기존 PC 검증 패키지 사용",
                                                variable=self.existing_var, command=self._wizard_input_mode)
        self.existing_check.pack(anchor="w", pady=(0, 6))
        self.existing_panel = ttk.Frame(self.install_panel)
        ttk.Label(self.existing_panel, text="PC 패키지 폴더 (복사 전에 전체 재검증)").pack(anchor="w")
        existing_row = ttk.Frame(self.existing_panel)
        existing_row.pack(fill="x")
        self.existing_entry = ttk.Entry(existing_row, textvariable=self.existing_path_var)
        self.existing_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.existing_btn = ttk.Button(existing_row, text="찾아보기…", command=self._wizard_browse_existing)
        self.existing_btn.pack(side="right")
        self.install_inputs = ttk.Frame(self.install_panel)
        self.install_inputs.pack(fill="x")
        ttk.Label(self.install_inputs, text="공식 G80 2018 펌웨어 폴더").pack(anchor="w")
        row = ttk.Frame(self.install_inputs)
        row.pack(fill="x", pady=(3, 2))
        self.source_entry = ttk.Entry(row, textvariable=self.g80_var)
        self.source_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.source_btn = ttk.Button(row, text="찾아보기…", command=self._browse_g80)
        self.source_btn.pack(side="left")
        self.g80_hint = ttk.Label(self.install_inputs, textvariable=self.g80_check_var, foreground="#555555", wraplength=720)
        self.g80_hint.pack(anchor="w", pady=(2, 8))
        ttk.Label(self.install_inputs, text="PC 검증본 저장 위치 (기존 완성본 보존)").pack(anchor="w")
        row = ttk.Frame(self.install_inputs)
        row.pack(fill="x", pady=(3, 10))
        self.output_entry = ttk.Entry(row, textvariable=self.out_var)
        self.output_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.output_btn = ttk.Button(row, text="찾아보기…", command=self._browse_out)
        self.output_btn.pack(side="right")
        row = ttk.Frame(self.install_inputs)
        row.pack(fill="x")
        ttk.Label(row, text="화면 크기 (DPI)").pack(side="left", padx=(0, 8))
        self.dpi_combo = ttk.Combobox(row, textvariable=self.dpi_label_var, state="readonly", values=[name for name, _ in DPI_PRESETS], width=36)
        self.dpi_combo.pack(side="left")
        self.dpi_combo.bind("<<ComboboxSelected>>", lambda *_: self._toggle_custom_dpi())
        self.custom_spin = ttk.Spinbox(row, from_=100, to=260, textvariable=self.custom_dpi_var, width=6, state="disabled")
        self.custom_spin.pack(side="left", padx=8)
        self.clear_recovery = ttk.Checkbutton(self.install_panel, text="활성 DISABLE_GCS / UNINSTALL_GCS 해제도 요청 (선택 시에만)", variable=self.clear_recovery_var)
        self.clear_recovery.pack(anchor="w", pady=(10, 0))
        self.recovery_panel = ttk.LabelFrame(page, text="복구 방식", padding=12)
        self.disable_radio = ttk.Radiobutton(self.recovery_panel, text="임시 순정 부팅 (DISABLE_GCS)", variable=self.recovery_var, value="DISABLE_GCS")
        self.disable_radio.pack(anchor="w")
        ttk.Label(self.recovery_panel, text="GCS 비활성화 요청. 마커를 해제하고 다시 부팅할 때까지 유지될 수 있습니다.", wraplength=720, foreground="#555555").pack(anchor="w", pady=(2, 12))
        self.uninstall_radio = ttk.Radiobutton(self.recovery_panel, text="완전 복원 요청 (UNINSTALL_GCS)", variable=self.recovery_var, value="UNINSTALL_GCS")
        self.uninstall_radio.pack(anchor="w")
        ttk.Label(self.recovery_panel, text="주의: 다음 부팅에 순정 시작 파일 복원을 요청합니다. 실차 복원 검증 전입니다.", wraplength=720, foreground="#a33b00").pack(anchor="w", pady=(2, 8))
        ttk.Label(self.recovery_panel, text="선택하지 않은 활성 복구 마커는 요약에서 해제 요청으로 표시합니다. PC에서는 실제 차량 복구를 실행하지 않습니다.", wraplength=720).pack(anchor="w")

    def _wizard_build_confirm(self, page):
        summary = ttk.LabelFrame(page, text="작업 요약", padding=12)
        summary.pack(fill="x")
        ttk.Label(summary, textvariable=self.summary_var, justify="left", wraplength=720).pack(anchor="w")
        self.advanced_btn = ttk.Button(page, text="▸ 고급 옵션", command=self._wizard_toggle_advanced)
        self.advanced_btn.pack(anchor="w", pady=(10, 4))
        self.advanced = ttk.LabelFrame(page, text="마커 옵션 (자동 실행 아님)", padding=10)
        self.flag_checks = {}
        descriptions = {"KEEP_INSTALLER": "검증 성공 후에도 설치 파일 재사용 [지속]",
                        "RESET_GCS_WATCHDOG": "부팅 실패 카운터 초기화 요청 [1회성]",
                        "GCS_DIAG": "다음 진단 시점 상태 스냅샷 요청 [진단]"}
        for name, description in descriptions.items():
            checkbox = ttk.Checkbutton(self.advanced, text=f"{name} · {description}", variable=self.flag_vars[name], command=self._wizard_update_summary)
            checkbox.pack(anchor="w", pady=2)
            self.flag_checks[name] = checkbox
        ttk.Label(self.advanced, text="이미 존재하는 1회성/진단 마커는 해제하지 않습니다.", foreground="#555555").pack(anchor="w", pady=(4, 0))
        self._advanced_open = False
        ttk.Label(page, text="확인 후에만 SD를 변경합니다. 검증 중 카드 제거 금지.", foreground="#a33b00").pack(anchor="w", pady=(12, 0))

    def _wizard_build_progress(self, page):
        ttk.Label(page, textvariable=self.status_var, font=("Segoe UI", 12, "bold"), wraplength=720).pack(anchor="w", pady=(0, 8))
        self.progress = ttk.Progressbar(page, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=(0, 10))
        ttk.Label(page, textvariable=self.preserved_var, foreground="#a33b00", wraplength=720).pack(anchor="w")
        actions = ttk.Frame(page)
        actions.pack(fill="x", pady=(6, 4))
        self.open_btn = ttk.Button(actions, text="PC 검증본 열기", command=self._open_last_output)
        self.open_btn.pack(side="left", padx=(0, 5))
        self.preserved_btn = ttk.Button(actions, text="보존 검증본 열기", command=self._open_preserved_output)
        self.preserved_btn.pack(side="left", padx=(0, 5))
        self.backup_btn = ttk.Button(actions, text="SD 보존 폴더 열기", command=lambda: open_folder(self._last_write_backup) if self._last_write_backup else None)
        self.backup_btn.pack(side="left")
        self.log_toggle = ttk.Button(page, text="▾ 상세 로그", command=self._wizard_toggle_log)
        self.log_toggle.pack(anchor="w", pady=(4, 2))
        self.log_box = scrolledtext.ScrolledText(page, height=12, state="disabled", font=("Consolas", 9))
        self.log_box.pack(fill="both", expand=True)
        self._log_open = True

    def _wizard_toggle_log(self):
        self._log_open = not self._log_open
        if self._log_open:
            self.log_box.pack(fill="both", expand=True)
        else:
            self.log_box.pack_forget()
        self.log_toggle.configure(text="▾ 상세 로그" if self._log_open else "▸ 상세 로그")

    def _wizard_toggle_advanced(self):
        self._advanced_open = not self._advanced_open
        if self._advanced_open:
            self.advanced.pack(fill="x", after=self.advanced_btn)
        else:
            self.advanced.pack_forget()
        self.advanced_btn.configure(text="▾ 고급 옵션" if self._advanced_open else "▸ 고급 옵션")

    def _wizard_show(self, step):
        self._wizard_step = step
        titles = ("1. 대상 SD 카드 선택", "2. 작업 및 옵션 선택", "3. 마지막 확인", "작업 진행 및 결과")
        subtitles = ("연결된 이동식 FAT32 카드의 상태를 먼저 확인합니다.",
                     "설치에는 공식 G80 펌웨어가 필요합니다. 복구에는 필요하지 않습니다.",
                     "드라이브와 변경할 마커를 확인한 뒤 진행하세요.",
                     "검증 완료까지 SD 카드를 제거하지 마세요. PC 준비와 차량 설치는 별개입니다.")
        self.wizard_title.set(titles[step-1])
        self.wizard_subtitle.set(subtitles[step-1])
        for page in self.pages:
            page.pack_forget()
        self.pages[step-1].pack(fill="both", expand=True)
        for i, label in enumerate(self.step_labels, 1):
            label.configure(foreground="#0a7d32" if i <= min(step, 3) else "#777777",
                            font=("Segoe UI", 10, "bold" if i == min(step, 3) else "normal"))
        if step == 2:
            self._wizard_mode_changed()
        if step == 3:
            self._wizard_update_summary()
        self._sync_direct_write_controls()

    def _wizard_pc_only(self):
        if not self._wizard_idle():
            return
        self._pc_only = True
        self._wizard_sd = None
        self.mode_var.set("install")
        self.existing_var.set(False)
        self.badge_var.set("PC 패키지만 생성 · SD 쓰기 없음")
        self.current_markers.set("복구 마커 변경 없음")
        if self._advanced_open:
            self._wizard_toggle_advanced()
        self._wizard_show(2)

    def _wizard_browse_existing(self):
        selected = filedialog.askdirectory(title="PC 검증 패키지 폴더 선택", mustexist=True)
        if selected:
            self.existing_path_var.set(selected)

    def _wizard_input_mode(self):
        self.install_inputs.pack_forget()
        self.existing_panel.pack_forget()
        if self.existing_var.get() and not self._pc_only:
            self.existing_panel.pack(fill="x", after=self.existing_check)
        else:
            self.install_inputs.pack(fill="x", after=self.existing_check)
        self._sync_direct_write_controls()

    def _wizard_mode_changed(self):
        self.install_panel.pack_forget()
        self.recovery_panel.pack_forget()
        (self.install_panel if self.mode_var.get() == "install" else self.recovery_panel).pack(fill="x")
        self._wizard_input_mode()

    def _wizard_idle(self):
        return not (self._running or self._sd_busy or self._update_downloading or self._update_applying)

    def _wizard_can_install(self):
        sd = self._wizard_sd
        return bool(sd and sd.writable and sd.target and not (sd.markers and "blocked" in sd.markers.states.values()))

    def _wizard_can_recover(self):
        sd = self._wizard_sd
        return bool(sd and sd.writable and sd.markers and "blocked" not in sd.markers.states.values())

    def _sync_sd_controls(self):
        self._sync_direct_write_controls()

    def _sync_direct_write_controls(self):
        idle, step = self._wizard_idle(), self._wizard_step
        install, recovery = self._wizard_can_install(), self._wizard_can_recover()
        self.sd_combo.configure(state="readonly" if idle and step == 1 else "disabled")
        for control in (self.sd_choose_btn, self.sd_refresh_btn):
            control.configure(state="normal" if idle and step == 1 else "disabled")
        self.pc_only_btn.configure(state="normal" if idle and step == 1 else "disabled")
        self.existing_check.configure(state="normal" if idle and install and not self._pc_only else "disabled")
        self.existing_entry.configure(state="normal" if idle and install else "disabled")
        self.existing_btn.configure(state="normal" if idle and install else "disabled")
        self.install_radio.configure(state="normal" if idle and install else "disabled")
        self.recovery_radio.configure(state="normal" if idle and recovery else "disabled")
        for control in (self.source_entry, self.source_btn, self.output_entry, self.output_btn):
            control.configure(state="normal" if idle else "disabled")
        self.dpi_combo.configure(state="readonly" if idle else "disabled")
        self._toggle_custom_dpi()
        self.clear_recovery.configure(state="normal" if idle and recovery else "disabled")
        for control in (self.disable_radio, self.uninstall_radio):
            control.configure(state="normal" if idle and recovery else "disabled")
        states = self._wizard_sd.markers.states if self._wizard_sd and self._wizard_sd.markers else {}
        for name, control in self.flag_checks.items():
            editable = idle and (install or recovery) and not (name != "KEEP_INSTALLER" and states.get(name) == "active")
            control.configure(state="normal" if editable else "disabled")
        for btn in (self.check_btn, self.logs_btn):
            btn.configure(state="normal" if idle and self._wizard_sd is not None else "disabled")
        self.issue_btn.configure(state="normal" if idle else "disabled")
        self.advanced_btn.configure(state="normal" if idle and not self._pc_only else "disabled")
        self.open_btn.configure(state="normal" if idle and self._last_output else "disabled")
        self.preserved_btn.configure(state="normal" if idle and self._last_preserved_output else "disabled")
        self.backup_btn.configure(state="normal" if idle and self._last_write_backup else "disabled")
        self.prev_btn.configure(state="normal" if idle and 1 < step < 4 else "disabled")
        label = "다음 →"
        if step == 1:
            allowed = install or recovery
        elif step == 2:
            allowed = (self._builder_input_ok if self._pc_only else
                       install and (bool(self.existing_path_var.get().strip()) if self.existing_var.get() else self._builder_input_ok)
                       if self.mode_var.get() == "install" else recovery)
        elif step == 3:
            allowed = self._wizard_plan is not None
            label = ("PC 패키지 생성" if self._pc_only else
                     "복구 요청 준비" if self.mode_var.get() == "recovery" else "패치 적용")
        else:
            allowed = self._work_done
            label = "처음으로"
        self.next_btn.configure(text=label, state="normal" if idle and allowed else "disabled")

    def _toggle_custom_dpi(self):
        self.custom_spin.configure(state="normal" if self._wizard_idle() and self.dpi_label_var.get() == DPI_PRESETS[-1][0] else "disabled")

    def _validate_g80_hint(self):
        if not self._wizard_idle():
            return
        self._cancel_validation()
        self._builder_input_ok = False
        self._wizard_plan = None
        self.g80_hint.configure(foreground="#555555")
        if not self.g80_var.get().strip() or not self.out_var.get().strip():
            self.g80_check_var.set("공식 펌웨어 및 PC 저장 위치를 선택해 주세요.")
        else:
            self.g80_check_var.set("입력 경로 확인 중…")
            self._validation_after = self.after(250, self._queue_validation)
        if self._wizard_step == 3 and not self._pc_only and (self.mode_var.get() == "recovery" or self.existing_var.get()):
            self._wizard_update_summary()
        self._sync_direct_write_controls()

    def _apply_validation(self, generation, ok, hint):
        if not self._wizard_idle() or generation != self._validation_generation:
            return
        self._builder_input_ok = ok
        self.g80_hint.configure(foreground="#0a7d32" if ok else "#a33b00")
        self.g80_check_var.set(hint)
        if self._wizard_step == 3:
            self._wizard_update_summary()
        self._sync_direct_write_controls()

    def _wizard_read_job(self, kind, worker):
        self._sd_busy = True
        self._cancel_validation()
        self._wizard_generation += 1
        generation = self._wizard_generation
        self._sync_update_controls()
        self._sync_direct_write_controls()
        def run():
            try:
                self._events.put(("wizard_" + kind, (generation, worker(), None)))
            except Exception as exc:
                self._events.put(("wizard_" + kind, (generation, None, str(exc) or type(exc).__name__)))
        threading.Thread(target=run, daemon=True).start()

    def _wizard_scan(self):
        if not self._wizard_idle() or self._wizard_step != 1:
            return
        self._wizard_sd = self._wizard_plan = None
        self._pc_only = False
        self.existing_var.set(False)
        self.badge_var.set("SD 검색 중…")
        self.sd_status_var.set("이동식 FAT32 드라이브 목록 확인")
        self._wizard_read_job("scan", scan_removable_sd)

    def _wizard_manual_sd(self):
        if not self._wizard_idle():
            return
        path = filedialog.askdirectory(title="이동식 FAT32 SD 최상위 선택", mustexist=True)
        if path:
            self.sd_var.set(path)
            self._wizard_inspect()

    def _wizard_inspect(self):
        if not self._wizard_idle():
            return
        selection = self.sd_var.get()
        if not selection:
            return
        self._wizard_sd = self._wizard_plan = None
        self.badge_var.set("SD 확인 중…")
        self.sd_status_var.set("카드 종류, 마커, 순정 백업을 읽는 중입니다.")
        self._wizard_read_job("inspect", lambda: inspect_wizard_sd(selection))

    def _wizard_accept_snapshot(self, sd):
        self._wizard_sd = sd
        self._pc_only = False
        self.existing_var.set(False)
        self.badge_var.set(sd.badge)
        states = sd.markers.states if sd.markers else {}
        active = ", ".join(name for name, state in states.items() if state == "active") or "없음"
        self.current_markers.set("활성 마커: " + active)
        kind = {"map": "순정 지도 SD", "blank": "빈 전용 SD", "package": "기존 패키지 SD"}.get(sd.target.kind, "") if sd.target else "패치 쓰기 제한"
        self.sd_status_var.set(f"{sd.root} · {kind}\n활성 마커: {active}\n{sd.backup}" + (f"\n\n{sd.warning}" if sd.warning else ""))
        self.mode_var.set("install" if self._wizard_can_install() else "recovery")
        patched = sd.badge != "미패치"
        self.install_radio.configure(text="업데이트 / 재설치" if patched else "업데이트 / 설치 (추천)",
            style="Wizard.Secondary.TRadiobutton" if patched else "Wizard.Primary.TRadiobutton")
        self.recovery_radio.configure(style="Wizard.Secondary.TRadiobutton")
        self.recovery_var.set("DISABLE_GCS")
        self.clear_recovery_var.set(False)
        for name, var in self.flag_vars.items():
            var.set(states.get(name) == "active")
        self._sync_direct_write_controls()

    def _wizard_plan_from_inputs(self):
        sd = self._wizard_sd
        if self._pc_only:
            if not self._builder_input_ok:
                raise ValueError("공식 G80 펌웨어 및 PC 저장 위치 확인이 필요합니다.")
            return WizardPlan(None, "pc", "", self.g80_var.get().strip(), self.out_var.get().strip(), self._selected_dpi(), ())
        if sd is None or not sd.writable:
            raise ValueError("쓰기 가능한 SD 카드를 먼저 선택하세요.")
        mode = self.mode_var.get()
        existing = mode == "install" and self.existing_var.get()
        if mode == "install" and not existing and not self._builder_input_ok:
            raise ValueError("공식 G80 펌웨어 및 PC 저장 위치 확인이 필요합니다.")
        recovery = self.recovery_var.get()
        ops = wizard_marker_operations(sd, mode, recovery, {n: v.get() for n, v in self.flag_vars.items()}, self.clear_recovery_var.get())
        if existing:
            source = self.existing_path_var.get().strip()
            if not source:
                raise ValueError("PC 검증 패키지 폴더를 선택하세요.")
            return WizardPlan(sd, "existing", recovery, source, "", None, ops)
        return WizardPlan(sd, mode, recovery, self.g80_var.get().strip(), self.out_var.get().strip(),
                          self._selected_dpi() if mode == "install" else None, ops)

    def _wizard_update_summary(self):
        try:
            self._wizard_plan = self._wizard_plan_from_inputs()
            self.summary_var.set(wizard_summary(self._wizard_plan))
        except (ValueError, OSError) as exc:
            self._wizard_plan = None
            self.summary_var.set(str(exc))
        self._sync_direct_write_controls()

    def _wizard_next(self):
        if not self._wizard_idle():
            return
        step = self._wizard_step
        if step == 1 and (self._wizard_can_install() or self._wizard_can_recover()):
            self._wizard_show(2)
        elif step == 2:
            try:
                self._wizard_plan_from_inputs()
            except (ValueError, OSError) as exc:
                messagebox.showerror("설정 확인", str(exc))
                return
            self._wizard_show(3)
        elif step == 3:
            self._wizard_update_summary()
            plan = self._wizard_plan
            if plan is None:
                return
            title = "PC 패키지 생성 확인" if plan.mode == "pc" else "완전 복원 요청 확인" if plan.mode == "recovery" and plan.recovery == "UNINSTALL_GCS" else "SD 변경 확인"
            if not messagebox.askyesno(title, wizard_summary(plan) +
                "\n\n위 작업을 준비할까요?\n차량 설치/복구 성공을 보증하지 않습니다.", default=messagebox.NO):
                return
            self._wizard_execute(plan)
        elif step == 4 and self._work_done:
            self._wizard_sd = self._wizard_plan = None
            self._wizard_show(1)
            self._wizard_scan()

    def _wizard_prev(self):
        if self._wizard_idle() and 1 < self._wizard_step < 4:
            self._wizard_show(self._wizard_step - 1)
            if self._wizard_step == 1 and self._pc_only:
                self._wizard_scan()

    def _wizard_execute(self, plan):
        self._running = True
        self._work_done = False
        self._last_write_backup = None
        self._cancel_validation()
        self._wizard_show(4)
        self.status_var.set("확인한 작업 준비 중…")
        self.preserved_var.set("")
        self.progress["value"] = 0
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self._sync_update_controls()
        def worker():
            result = execute_wizard_plan(plan, lambda pct, msg: self._events.put(("wizard_progress", (pct, msg))))
            self._events.put(("wizard_result", result))
        threading.Thread(target=worker, daemon=True).start()

    def _check_sd_card(self):
        if not self._wizard_idle() or self._wizard_sd is None:
            return
        selected = self._wizard_sd
        def worker():
            if _sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError("SD 카드가 변경되었습니다.")
            result = check_sd_card(selected.root)
            if _sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError("SD 카드가 변경되었습니다.")
            return result
        self._wizard_read_job("diagnostic", worker)

    def _collect_logs(self):
        if not self._wizard_idle() or self._wizard_sd is None:
            return
        selected = self._wizard_sd
        chosen = filedialog.asksaveasfilename(title="진단 로그 ZIP 저장", defaultextension=".zip",
            initialfile=f"bug_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip", filetypes=[("ZIP", "*.zip")])
        if not chosen:
            return
        def worker():
            if _sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError("SD 카드가 변경되었습니다.")
            output = Path(chosen).resolve()
            if selected.root == output or selected.root in output.parents:
                raise ValueError("로그 ZIP은 SD가 아닌 PC에 저장하세요.")
            result = collect_bug_report_zip(selected.root, output, sanitize=True)
            if _sd_volume_info(selected.root)[:2] != (selected.root, selected.serial):
                raise ValueError(f"수집 중 SD 카드가 변경되었습니다. 로그 ZIP을 공유하지 말고 다시 확인하세요: {output}")
            return result
        self._wizard_read_job("logzip", worker)

    def _handle_custom_event(self, kind, payload):
        if kind == "wizard_progress":
            pct, msg = payload
            self.progress["value"] = min(99, max(float(self.progress["value"]), pct))
            self.status_var.set(f"{pct}% · {msg}")
            self._append_log(msg)
            return True
        if kind == "wizard_result":
            result = payload
            if result.package is not None:
                self._last_output = result.package
                self._append_log(f"PC 검증본: {result.package}")
            if result.copied is not None and result.copied.backup:
                self._last_write_backup = result.copied.backup
                self._append_log(f"이전 SD 파일 보존: {result.copied.backup}")
            if result.preserved is not None:
                self._remember_preserved_output(result.preserved)
            self._running = False
            self._work_done = True
            self._wizard_sd = self._wizard_plan = None
            paths = ((f"PC 검증본: {result.package}\n" if result.package else "") +
                     (f"보존 검증본: {result.preserved}\n" if result.preserved else "") +
                     (f"SD 보존 폴더: {result.copied.backup}\n" if result.copied and result.copied.backup else ""))
            if result.error:
                self.status_var.set("작업 중단 · SD 상태를 다시 확인하세요.")
                self.preserved_var.set(paths + result.error)
                self._append_log("[오류] " + result.error)
                messagebox.showerror("작업 중단", paths + result.error + "\n검증 확인 없이 SD를 차량에 사용하지 마세요.")
            else:
                self.progress["value"] = 100
                self.status_var.set("PC 준비 완료 · 실제 차량 성공 여부는 아직 미확인")
                self.preserved_var.set(paths)
                messagebox.showinfo("작업 완료", "PC 준비 작업을 완료했습니다. 차량에 연결하기 전 설치/복구 안내를 확인하세요.")
            self._sync_update_controls()
            self._sync_direct_write_controls()
            self._offer_pending_release()
            return True
        if kind not in ("wizard_scan", "wizard_inspect", "wizard_diagnostic", "wizard_logzip"):
            return False
        generation, result, error = payload
        if generation != self._wizard_generation:
            return True
        self._sd_busy = False
        if kind == "wizard_scan":
            roots = result or []
            self.sd_combo.configure(values=roots)
            if error:
                self.badge_var.set("SD 검색 실패")
                self.sd_status_var.set(error)
            elif roots:
                old = self.sd_var.get()
                selected = old if old in roots else roots[0] if len(roots) == 1 else ""
                self.sd_var.set(selected)
                self.badge_var.set("SD 선택 대기")
                self.sd_status_var.set("목록에서 SD 카드를 선택하세요.")
                if selected:
                    self._wizard_inspect()
                    return True
            else:
                self.sd_var.set("")
                self.badge_var.set("이동식 FAT32 SD를 찾지 못했습니다")
                self.sd_status_var.set("SD 카드를 연결한 다음 새로 고침하거나 직접 선택하세요.")
        elif kind == "wizard_inspect":
            if error:
                self.badge_var.set("SD 확인 실패")
                self.sd_status_var.set(error)
                self._wizard_sd = None
            else:
                self._wizard_accept_snapshot(result)
        elif error:
            messagebox.showerror("점검/로그 수집 실패", error)
        elif kind == "wizard_diagnostic":
            ok, lines = result
            (messagebox.showinfo if ok else messagebox.showwarning)("SD 읽기 전용 점검", "\n".join(lines))
        else:
            path, included = result
            messagebox.showinfo("로그 ZIP 완료", f"전화번호 자동 마스킹 · {len(included)}개 파일\n{path}")
        self._sync_update_controls()
        self._validate_g80_hint()
        self._sync_direct_write_controls()
        self._offer_pending_release()
        return True

    def _set_update_downloading(self, active):
        super()._set_update_downloading(active)
        self._sync_direct_write_controls()



def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    # Dispatch strictly before constructing Tk; a malformed helper invocation
    # must never fall through to the normal builder GUI.
    startup_token = None
    if args:
        if args[0] == "--apply-update":
            return run_apply_update(args[1:])
        if (len(args) == 2 and args[0] == "--update-started"
                and re.fullmatch(r"[0-9a-f]{32}", args[1]) and can_auto_update()):
            startup_token = args[1]
        else:
            return 2
    # Retained helper copy is not a general-purpose builder.
    if getattr(sys, "frozen", False) and Path(sys.executable).name.lower().endswith(".helper.exe"):
        return 2
    app = WizardApp()
    exit_code = 0
    if startup_token is not None:
        def signal_startup() -> None:
            nonlocal exit_code
            try:
                # Tk is initialized and the first idle cycle is reached.
                signal_update_started(startup_token)
            except Exception:
                # No health marker: the helper will preserve/restore old EXE.
                exit_code = 1
                app.destroy()
        app.after_idle(signal_startup)
    app.mainloop()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
