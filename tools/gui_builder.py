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
from collect_logs import check_sd_card, collect_bug_report_zip, create_gcs_diag_marker  # noqa: E402

APP_TITLE = "Genesis DH → G80 2018 GCS + Android Auto SD Builder (v1.2.3)"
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
        self.geometry("720x660")
        self.minsize(640, 580)

        self._events: queue.Queue[tuple[str, object]] = queue.Queue()
        self._running = False

        default_out = Path.cwd() / "sd_output"
        if getattr(sys, "frozen", False):
            default_out = Path(sys.executable).resolve().parent / "sd_output"

        self.g80_var = tk.StringVar()
        self.out_var = tk.StringVar(value=str(default_out))
        self.status_var = tk.StringVar(value="공식 GENESIS_G80_2018_DIS_GCS 폴더를 선택해 주세요.")
        self.dpi_label_var = tk.StringVar(value=DPI_PRESETS[0][0])  # Default: 190 patch default
        self.custom_dpi_var = tk.StringVar(value="190")
        self.g80_check_var = tk.StringVar(value="")

        self._build_ui()
        self.g80_var.trace_add("write", lambda *_: self._validate_g80_hint())
        self.after(100, self._poll_events)

    def _build_ui(self) -> None:
        pad = {"padx": 12, "pady": 6}
        container = ttk.Frame(self, padding=12)
        container.pack(fill="both", expand=True)

        # Header
        hdr = ttk.Label(
            container,
            text="Genesis DH (DIS 2.0) → G80 2018 GCS + Android Auto",
            font=("Segoe UI", 13, "bold"),
        )
        hdr.pack(anchor="w", pady=(0, 2))
        sub = ttk.Label(
            container,
            text="WSL·터미널 없이 Windows에서 바로 SD 카드 패키지를 생성합니다. (DMCA-safe · 공식 펌웨어 직접 지정)",
            foreground="#444444",
        )
        sub.pack(anchor="w", pady=(0, 10))

        # Section 1: G80 source folder
        f1 = ttk.LabelFrame(container, text="1. 공식 G80 2018 펌웨어 폴더 (GENESIS_G80_2018_DIS_GCS)", padding=10)
        f1.pack(fill="x", pady=5)
        row1 = ttk.Frame(f1)
        row1.pack(fill="x")
        ttk.Entry(row1, textvariable=self.g80_var).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(row1, text="찾아보기...", command=self._browse_g80).pack(side="right")
        self.g80_hint = ttk.Label(f1, textvariable=self.g80_check_var, foreground="#0a7d32")
        self.g80_hint.pack(anchor="w", pady=(4, 0))

        # Section 2: Output folder
        f2 = ttk.LabelFrame(container, text="2. 출력 폴더 (생성된 모든 파일을 SD 카드 최상위에 복사)", padding=10)
        f2.pack(fill="x", pady=5)
        row2 = ttk.Frame(f2)
        row2.pack(fill="x")
        ttk.Entry(row2, textvariable=self.out_var).pack(side="left", fill="x", expand=True, padx=(0, 8))
        ttk.Button(row2, text="찾아보기...", command=self._browse_out).pack(side="right")

        # Section 3: Android Auto DPI
        f3 = ttk.LabelFrame(container, text="3. Android Auto 화면 크기 (DPI 설정)", padding=10)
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
            foreground="#555555",
        ).pack(anchor="w", pady=(6, 0))

        # Section 4: Actions & Progress
        act = ttk.Frame(container)
        act.pack(fill="x", pady=(10, 6))
        self.build_btn = ttk.Button(act, text="SD 카드 패키지 생성", command=self._start_build)
        self.build_btn.pack(side="left")
        self.open_btn = ttk.Button(act, text="출력 폴더 열기", command=lambda: open_folder(Path(self.out_var.get())))
        self.open_btn.pack(side="left", padx=8)
        ttk.Label(act, textvariable=self.status_var).pack(side="left", padx=8)

        self.progress = ttk.Progressbar(container, maximum=100, mode="determinate")
        self.progress.pack(fill="x", pady=(0, 8))

        self.log_box = scrolledtext.ScrolledText(container, height=12, state="disabled", font=("Consolas", 9))
        self.log_box.pack(fill="both", expand=True)

        # Section 4: Bug Report & Diagnostic Logs
        f4 = ttk.LabelFrame(container, text="4. SD 점검 · 버그 제보 및 진단 로그 (선택)", padding=8)
        f4.pack(fill="x", pady=(8, 0))
        ttk.Button(f4, text="SD 카드 점검", command=self._check_sd_card).pack(side="left", padx=(0, 8))
        ttk.Button(f4, text="SD에 GCS_DIAG 만들기", command=self._create_diag_marker).pack(side="left")
        ttk.Button(f4, text="버그 로그 묶기 (.zip)", command=self._collect_logs).pack(side="left", padx=8)
        ttk.Button(f4, text="GitHub 버그 제보 열기", command=lambda: webbrowser.open(GITHUB_ISSUES_URL)).pack(side="left")
        ttk.Label(f4, text="  ※ 전화번호 자동 마스킹", foreground="#666666").pack(side="left", padx=4)

        del pad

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
        ok, lines = check_sd_card(Path(sd))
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
            marker = create_gcs_diag_marker(Path(sd))
            self._append_log(f"[DIAG] 생성됨: {marker}")
            messagebox.showinfo(
                "GCS_DIAG 생성 완료",
                f"SD 카드에 진단 마커가 생성되었습니다:\n{marker}\n\n"
                "차량에서 주행하며 증상을 재현한 뒤 PC로 돌아와 [버그 로그 묶기 (.zip)]를 실행해 주세요.",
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
        is_custom = selected == DPI_PRESETS[-1][0]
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

    def _validate_g80_hint(self) -> None:
        p = Path(self.g80_var.get().strip())
        if not self.g80_var.get().strip():
            self.g80_check_var.set("")
            return
        if (p / "AppUpgrade").is_file() and (p / "HU" / "images" / "NP" / "rootfs.img").is_file():
            self.g80_hint.configure(foreground="#0a7d32")
            self.g80_check_var.set("✓ 공식 G80 2018 펌웨어 파일 확인됨 (AppUpgrade / rootfs.img)")
        else:
            self.g80_hint.configure(foreground="#c0392b")
            self.g80_check_var.set("✗ AppUpgrade 또는 HU/images/NP/rootfs.img를 찾을 수 없습니다.")

    def _append_log(self, msg: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", msg + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _start_build(self) -> None:
        if self._running:
            return
        g80_str = self.g80_var.get().strip()
        out_str = self.out_var.get().strip()
        if not g80_str:
            messagebox.showwarning("경로 필요", "공식 GENESIS_G80_2018_DIS_GCS 폴더를 먼저 선택해 주세요.")
            return
        try:
            aa_dpi = self._selected_dpi()
        except Exception as exc:
            messagebox.showerror("DPI 오류", str(exc))
            return

        out_path = Path(out_str)
        if (out_path / "HU" / "images" / "NP" / "rootfs.img").is_file() and (out_path / ".lge.upgrade.xml").is_file():
            xml_txt = (out_path / ".lge.upgrade.xml").read_text(encoding="utf-8", errors="replace")
            if re.search(r"<version>\s*DHPE\.", xml_txt, re.IGNORECASE):
                messagebox.showerror(
                    "출력 폴더 확인 필요",
                    "선택한 출력 폴더는 공식 G80 2018 (DHPE) 펌웨어 폴더로 보입니다.\n\n"
                    "G80 2018 펌웨어 폴더나 차량 SD 카드에 직접 덮어쓰지 말고,\n"
                    "빈 sd_output 폴더를 출력 위치로 지정해 주세요.",
                )
                return

        self._running = True
        self.build_btn.configure(state="disabled")
        self.progress["value"] = 0
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")
        self.status_var.set("생성 중...")

        def worker() -> None:
            try:
                run_build(
                    g80_dir=Path(g80_str),
                    out_dir=Path(out_str),
                    bridge_dir=None,
                    aa_dpi=aa_dpi,
                    progress_cb=lambda pct, msg: self._events.put(("progress", (pct, msg))),
                )
                self._events.put(("done", out_str))
            except Exception as exc:
                self._events.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                pct, msg = payload  # type: ignore[misc]
                self.progress["value"] = pct
                self._append_log(msg)
                if msg.startswith("["):
                    self.status_var.set(msg)
            elif kind == "done":
                self._running = False
                self.build_btn.configure(state="normal")
                self.status_var.set("완료! (23/23 MD5 검증 통과)")
                out_path = Path(str(payload))
                if messagebox.askyesno(
                    "생성 완료",
                    f"SD 카드 패키지 생성 및 23/23 MD5 검증이 완료되었습니다!\n\n{out_path}\n\n지금 출력 폴더를 열까요?",
                ):
                    open_folder(out_path)
            elif kind == "error":
                self._running = False
                self.build_btn.configure(state="normal")
                self.status_var.set("오류 발생")
                self._append_log(f"\n[ERROR] {payload}")
                messagebox.showerror("빌드 실패", str(payload))
        self.after(100, self._poll_events)


def main() -> int:
    app = BuilderApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
