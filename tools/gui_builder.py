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
from tkinter import filedialog, messagebox, scrolledtext, ttk

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from build_sd_native import run_build  # noqa: E402
from builder_workflow import (  # noqa: E402
    VerifiedPackagePublishError, build_verified_package, select_firmware, validate_output_parent,
)
from collect_logs import check_sd_card, collect_bug_report_zip, create_gcs_diag_marker  # noqa: E402
from builder_updater import (  # noqa: E402
    __version__, UPSTREAM_BASE, check_for_update, can_auto_update, prepare_update, launch_update_helper,
    discard_prepared_update, ReleaseInfo, PreparedUpdate, run_apply_update, signal_update_started,
)

APP_TITLE = f"제네시스 DH 안드로이드 오토 · SD 패키지 준비 (v{__version__} 개발판)"
GITHUB_ISSUES_URL = "https://github.com/emrdole-kr/genesis-dh-g80-gcs-aa/issues/new/choose"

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

        self._build_ui()
        threading.Thread(target=self._validation_worker, daemon=True).start()
        self.g80_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self.out_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self._validate_g80_hint()
        self.after(100, self._poll_events)
        self.after(750, lambda: self._begin_update_check(manual=False))

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=12)
        container.pack(fill="both", expand=True)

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
        ttk.Label(container, text="개발판: QEMU 복구 시험 통과 · 실차 검증 전 · 실제 SD에 자동 설치하지 않습니다.",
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
        ttk.Label(f2, text="공식 펌웨어 또는 SD 카드에 직접 덮어쓰지 않습니다. 기존 결과도 유지합니다.", foreground="#555555", wraplength=650).pack(anchor="w", pady=(4, 0))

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
        ttk.Label(container, textvariable=self.status_var, wraplength=680).pack(anchor="w", pady=(0, 4))
        ttk.Label(container, textvariable=self.preserved_var, foreground="#a33b00", wraplength=680).pack(anchor="w")

        self.progress = ttk.Progressbar(container, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=(0, 8))

        self.log_box = scrolledtext.ScrolledText(container, height=12, state="disabled", font=("Consolas", 9))
        self.log_box.pack(fill="both", expand=True)

        # Section 4: Bug Report & Diagnostic Logs
        f4 = ttk.LabelFrame(container, text="4. SD 점검 · 버그 제보 및 진단 로그 (선택)", padding=8)
        f4.pack(fill="x", pady=(8, 0))
        self.check_btn = ttk.Button(f4, text="SD 읽기 전용 점검", command=self._check_sd_card)
        self.diag_btn = ttk.Button(f4, text="진단 마커 만들기", command=self._create_diag_marker)
        self.logs_btn = ttk.Button(f4, text="로그 ZIP 만들기", command=self._collect_logs)
        for btn in (self.check_btn, self.diag_btn, self.logs_btn):
            btn.pack(side="left", padx=3)
        ttk.Button(f4, text="GitHub 제보", command=lambda: webbrowser.open(GITHUB_ISSUES_URL)).pack(side="left", padx=3)
        self._mutable_controls = [self.source_entry, self.source_btn, self.output_entry,
                                  self.output_btn, self.dpi_combo, self.custom_spin,
                                  self.check_btn, self.diag_btn, self.logs_btn]


    def _browse_g80(self) -> None:
        chosen = filedialog.askdirectory(title="GENESIS_G80_2018_DIS_GCS 폴더 선택")
        if chosen:
            self.g80_var.set(chosen)

    def _browse_out(self) -> None:
        chosen = filedialog.askdirectory(title="SD 카드 패키지 출력 폴더 선택")
        if chosen:
            self.out_var.set(chosen)

    def _check_sd_card(self) -> None:
        sd = filedialog.askdirectory(title="점검할 Genesis DH SD 카드 최상위 폴더 선택")
        if not sd:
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
        sd = filedialog.askdirectory(title="GCS_DIAG 파일을 만들 SD 카드 최상위 폴더 선택")
        if not sd:
            return
        try:
            ok, lines = check_sd_card(Path(sd))
            if not ok:
                messagebox.showwarning("SD 점검 필요", "\n".join(lines))
                return
            if not messagebox.askyesno("진단 파일 생성", "선택한 SD에 GCS_DIAG 파일 하나를 생성합니다. 계속할까요?"):
                return
            marker = create_gcs_diag_marker(Path(sd))
            self._append_log(f"[DIAG] 생성됨: {marker}")
            messagebox.showinfo(
                "GCS_DIAG 생성 완료",
                f"SD 카드에 진단 마커가 생성되었습니다:\n{marker}\n\n"
                "안전하게 정차한 상태에서 가능한 증상만 재현한 뒤 PC로 돌아와 [버그 로그 묶기 (.zip)]를 실행해 주세요.",
            )
        except Exception as exc:
            messagebox.showerror("GCS_DIAG 생성 실패", str(exc))

    def _collect_logs(self) -> None:
        sd = filedialog.askdirectory(title="로그를 수집할 차량 SD 카드 최상위 폴더 선택")
        if not sd:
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
        if self._running or self._update_downloading:
            return
        self._cancel_validation()
        self.build_btn.configure(state="disabled")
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
        if self._running or self._update_downloading:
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
        if self._running or self._update_downloading or generation != self._validation_generation:
            return
        self.g80_hint.configure(foreground="#0a7d32" if ok else "#a33b00")
        self.g80_check_var.set(hint)
        self.build_btn.configure(state="normal" if ok else "disabled")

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
                "응답이 장시간 멈춘 경우에만 강제 종료하세요. 미완성 .building_ 폴더가 남을 수 있으며 "
                "검증 확인 없이 사용하지 마세요. 기존 완성 패키지와 순정 펌웨어는 유지됩니다.\n\n"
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

    def _start_build(self) -> None:
        if self._running or self._update_downloading:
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
                self._events.put(("done", result))
            except VerifiedPackagePublishError as exc:
                self._events.put(("publish_error", exc))
            except Exception as exc:
                self._events.put(("error", str(exc)))

        # After explicit force-exit confirmation, this worker cannot keep the
        # process alive indefinitely. Unpublished folders are never auto-used.
        threading.Thread(target=worker, daemon=True).start()

    def _sync_update_controls(self) -> None:
        busy = self._running or self._update_checking or self._update_downloading
        self.update_btn.configure(state="disabled" if busy else "normal")

    def _manual_update_check(self) -> None:
        if self._running or self._update_downloading or self._update_checking:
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
            if manual and not self._running:
                messagebox.showwarning("업데이트 확인 실패", "네트워크 또는 GitHub 상태를 확인하세요. 기존 빌더는 그대로 사용할 수 있습니다.")
            return
        if release is None:
            self._pending_release = None
            self.update_status_var.set(f"현재 v{__version__} · 새 안정 버전 없음")
            if manual and not self._running:
                messagebox.showinfo("업데이트 확인", "새 안정 버전이 없습니다.")
            return
        self._last_update_release = release
        self.update_status_var.set(f"현재 v{__version__} · 새 버전 v{release.version}")
        if self._running or self._update_downloading:
            if release.version not in self._offered_versions:
                self._pending_release = release
            return
        if manual or release.version not in self._offered_versions:
            self._offer_release(release)

    def _offer_pending_release(self) -> None:
        if self._running or self._update_downloading:
            return
        release, self._pending_release = self._pending_release, None
        if release is not None and release.version not in self._offered_versions:
            self._offer_release(release)

    def _offer_release(self, release: ReleaseInfo) -> None:
        if self._running or self._update_downloading:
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

    def _poll_events(self) -> None:
        stages = ("공식 펌웨어 확인", "펌웨어 읽기", "패치 파일 생성",
                  "브리지 준비", "패키지 묶기", "최종 23개 파일 검증")
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "update_check_result":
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
                self._remember_preserved_output(payload.staging)
                self._set_running(False)
                self.status_var.set("23/23 검증 완료 · 폴더 이동 실패, 검증본 보존")
                self._append_log(f"\n[PUBLISH ERROR] {payload}")
                if messagebox.askyesno("검증본 보존됨",
                    f"{payload}\n\n이것은 실차 설치 승인이 아닙니다. 검증본 폴더를 열까요?"):
                    self._open_preserved_output()
            elif kind == "error":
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
    app = BuilderApp()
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
