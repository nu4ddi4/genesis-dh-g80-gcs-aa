#!/usr/bin/env python3
"""
1-Click Bug Report Log Collector for Genesis DH -> G80 2018 GCS + Android Auto.

Collects ONLY known diagnostic text logs and metadata from a user's SD card
(zero OEM binaries, zero map files), masks Korean phone numbers, caps each log
file at 1 MB so the resulting .zip always fits comfortably within GitHub's
10 MB attachment limit, and writes `bug_report_YYYYMMDD_HHMMSS.zip`.
"""

from __future__ import annotations

import argparse
import ctypes
import os
import re
import sys
import zipfile
from datetime import datetime
from pathlib import Path

MAX_SINGLE_LOG_BYTES = 1024 * 1024  # 1 MB per file

KNOWN_PROJ_LOGS = [
    "install_v1_report.txt",
    "install_v1_console.log",
    "00_entry.log",
    "v1_cold_boot_diag.txt",
]

KNOWN_MARKERS = [
    "INSTALL_GCS_V1",
    "INSTALL_GCS_V1.done",
    "DISABLE_GCS_ONCE",
    "DISABLE_GCS",
    "DISABLE_GCS.done",
    "UNINSTALL_GCS",
    "UNINSTALL_GCS.done",
    "UNINSTALL_GCS_DONE.txt",
    "GCS_DIAG",
    "GCS_DIAG.txt",
    "DISABLE_GCS.txt",
    "KEEP_INSTALLER",
    "RESET_GCS_WATCHDOG",
    "AA_DPI.txt",
]

# Mask Korean mobile numbers (e.g., 010-1234-5678, 01012345678, +82 10-1234-5678)
# Word boundaries prevent touching long hex strings, MD5s, or timestamps.
PHONE_PATTERN = re.compile(
    r"(?<![0-9A-Fa-f])(?:\+82[- ]?0?1[016789]|01[016789])[- ]?\d{3,4}[- ]?\d{4}(?![0-9A-Fa-f])"
)


def sanitize_log_text(text: str) -> str:
    return PHONE_PATTERN.sub("[PHONE_REDACTED]", text)


def create_gcs_diag_marker(sd_dir: Path) -> Path:
    if not sd_dir.is_dir():
        raise RuntimeError(f"SD card folder does not exist: {sd_dir}")
    marker = sd_dir / "GCS_DIAG"
    marker.write_bytes(b"DIAG\n")
    return marker


def _get_volume_fs_windows(path: Path) -> str | None:
    if os.name != "nt":
        return None
    anchor = path.resolve().anchor
    if not anchor:
        return None
    fs_buf = ctypes.create_unicode_buffer(64)
    vol_buf = ctypes.create_unicode_buffer(256)
    serial = ctypes.c_ulong(0)
    max_comp = ctypes.c_ulong(0)
    flags = ctypes.c_ulong(0)
    ok = ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(anchor),
        vol_buf,
        len(vol_buf),
        ctypes.byref(serial),
        ctypes.byref(max_comp),
        ctypes.byref(flags),
        fs_buf,
        len(fs_buf),
    )
    return fs_buf.value if ok else None


def check_sd_card(sd_dir: Path) -> tuple[bool, list[str]]:
    """Read-only pre-flight check for a Genesis DH SD card root."""
    sd_dir = sd_dir.resolve()
    if not sd_dir.is_dir():
        return False, [f"[FAIL] 폴더가 존재하지 않습니다: {sd_dir}"]

    ok = True
    lines: list[str] = [f"점검 경로: {sd_dir}"]

    # 1. Filesystem check (Windows)
    fs_name = _get_volume_fs_windows(sd_dir)
    if fs_name is not None:
        if fs_name.upper() == "FAT32":
            lines.append(f"[PASS] 파일시스템: {fs_name}")
        else:
            ok = False
            lines.append(f"[FAIL] 파일시스템: {fs_name} (차량은 FAT32/MBR SD 카드만 인식합니다!)")

    # 2. .lge.upgrade.xml check
    xml_path = _find_case_insensitive_file(sd_dir, ".lge.upgrade.xml")
    if xml_path is None:
        ok = False
        lines.append("[FAIL] .lge.upgrade.xml 없음 — 내비게이션/업데이트가 동작하지 않습니다.")
    else:
        txt = xml_path.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"<version>\s*([^<]+?)\s*</version>", txt, re.IGNORECASE)
        ver = m.group(1) if m else "(버전 태그 없음)"
        if ver.upper().startswith("DH."):
            lines.append(f"[PASS] .lge.upgrade.xml: {ver} (Genesis DH 순정 SD 확인)")
        elif ver.upper().startswith("DHPE."):
            ok = False
            lines.append(
                f"[FAIL] .lge.upgrade.xml: {ver} — 차량 SD 카드에 G80 2018 펌웨어가 잘못 다운로드되었습니다! "
                "순정 DH 펌웨어로 SD를 복원하고, G80 2018 파일은 PC 별도 폴더에만 받으세요."
            )
        else:
            lines.append(f"[WARN] .lge.upgrade.xml 버전 확인 필요: {ver}")

    # 3. Stock BIN/APPNAVI and LIB/LIBIENGINE1.so
    def _find_ci_dir(parent: Path, name: str) -> Path | None:
        if not parent.is_dir():
            return None
        w = name.lower()
        for c in parent.iterdir():
            if c.is_dir() and c.name.lower() == w:
                return c
        return None

    bin_dir = _find_ci_dir(sd_dir, "BIN")
    appnavi = _find_case_insensitive_file(bin_dir, "APPNAVI") if bin_dir else None
    if appnavi is not None:
        lines.append(f"[PASS] {appnavi.parent.name}/{appnavi.name} ({appnavi.stat().st_size:,} B)")
    else:
        ok = False
        lines.append("[FAIL] BIN/APPNAVI 없음 — 순정 DH SD 카드 파일이 유지되어야 합니다.")

    lib_dir = _find_ci_dir(sd_dir, "LIB")
    iengine = _find_case_insensitive_file(lib_dir, "LIBIENGINE1.so") if lib_dir else None
    if iengine is not None:
        lines.append(f"[PASS] {iengine.parent.name}/{iengine.name} ({iengine.stat().st_size:,} B)")
    else:
        ok = False
        lines.append("[FAIL] LIB/LIBIENGINE1.so 없음 — 내비게이션이 실행되지 않습니다.")

    # 4. SD artifacts only: retired triggers are normal after successful staging.
    # This read-only check cannot establish the actual vehicle boot/install state.
    names = ("INSTALL_GCS_V1", "INSTALL_GCS_V1.done",
             "AppUpgrade.installed", "install_gcs_v1.sh",
             "recovery_guard_v1.sh", "g80_overlay.tar",
             "libaa_hud_bridge.so", "libnavi_tbt_guard.so")
    artifacts = [p.name for name in names
                 if (p := _find_case_insensitive_file(sd_dir, name)) is not None]
    appupgrade = _find_case_insensitive_file(sd_dir, "AppUpgrade")
    if appupgrade is not None:
        # A factory AppUpgrade binary is not evidence of a patched SD.
        try:
            with appupgrade.open("rb") as inp:
                header = inp.read(8192)
            if (header.startswith(b"#!/bin/sh")
                    and b"Genesis DH DIS 2.0 Dual-Mode Entry" in header):
                artifacts.append(appupgrade.name)
        except OSError:
            lines.append("[WARN] AppUpgrade 파일 종류를 확인하지 못했습니다.")
    found = {name.lower() for name in artifacts}
    if artifacts:
        lines.append(f"[INFO] 감지된 패치 파일: {', '.join(artifacts)}")
        active = found & {"install_gcs_v1", "appupgrade"}
        retired = found & {"install_gcs_v1.done", "appupgrade.installed"}
        if len(retired) == 2 and not active:
            lines.append("[INFO] 설치 트리거 비활성화됨 (.done / .installed) — "
                         "설치 파일은 SD에 남아 있습니다. 실제 차량 적용 여부는 별도 확인하세요.")
        elif len(active) == 2 and not retired:
            lines.append("[INFO] 활성 설치 트리거 감지 — SD 설치 요청 준비 상태입니다.")
        elif active or retired:
            lines.append("[WARN] 설치 트리거가 일부만 있거나 활성/비활성 파일이 섞여 있습니다. "
                         "SD 상태를 확인하세요.")
        else:
            lines.append("[INFO] 패치 관련 파일이 있지만 설치 트리거는 확인되지 않았습니다.")
    else:
        lines.append("[INFO] 패치 파일 미감지 (SD 파일만 기준; 차량 상태는 확인할 수 없음)")

    markers = [p.name for name in KNOWN_MARKERS
               if name not in ("INSTALL_GCS_V1", "INSTALL_GCS_V1.done")
               if (p := _find_case_insensitive_file(sd_dir, name)) is not None]
    if markers:
        lines.append(f"[INFO] 감지된 설정/복구 마커: {', '.join(markers)}")

    return ok, lines


def _find_case_insensitive_file(parent: Path, target_name: str) -> Path | None:
    if not parent.is_dir():
        return None
    want = target_name.lower()
    for p in parent.iterdir():
        if p.is_file() and p.name.lower() == want:
            return p
    return None


def _read_capped_sanitized(path: Path, sanitize: bool) -> bytes:
    size = path.stat().st_size
    with path.open("rb") as f:
        if size > MAX_SINGLE_LOG_BYTES:
            f.seek(size - MAX_SINGLE_LOG_BYTES)
            raw = b"[...truncated to last 1MB...]\n" + f.read()
        else:
            raw = f.read()
    if sanitize:
        txt = raw.decode("utf-8", errors="replace")
        return sanitize_log_text(txt).encode("utf-8")
    return raw


def _build_sd_summary(sd_dir: Path) -> str:
    lines = [
        "=== Genesis DH SD Card Diagnostic Summary ===",
        f"Collected: {datetime.now().isoformat(timespec='seconds')}",
        "",
        "--- Root Markers & Configs ---",
    ]
    for name in KNOWN_MARKERS:
        p = _find_case_insensitive_file(sd_dir, name)
        if p is not None:
            extra = ""
            if name.lower() == "aa_dpi.txt":
                try:
                    extra = f" content={p.read_text(encoding='utf-8', errors='replace').strip()!r}"
                except Exception:
                    pass
            lines.append(f"  PRESENT  {p.name} ({p.stat().st_size} B){extra}")
        else:
            lines.append(f"  absent   {name}")

    lines.append("")
    lines.append("--- Installed Overlay Scripts / Libraries (names & sizes only) ---")
    for p in sorted(sd_dir.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_file():
            continue
        if p.suffix.lower() in (".so", ".sh") or p.name.lower() in ("appupgrade", "appupgrade.installed",
                                                      "appupgrade.stock.bak", "g80_18_upgrade.xml"):
            lines.append(f"  {p.stat().st_size:10d}  {p.name}")
    return "\n".join(lines) + "\n"


def collect_bug_report_zip(
    sd_dir: Path,
    out_zip: Path | None = None,
    sanitize: bool = True,
) -> tuple[Path, list[str]]:
    sd_dir = sd_dir.resolve()
    if not sd_dir.is_dir():
        raise RuntimeError(f"SD 카드 폴더가 존재하지 않습니다: {sd_dir}")

    proj_logs = sd_dir / "proj_logs"
    files_to_pack: list[tuple[str, Path]] = []

    if proj_logs.is_dir():
        for name in KNOWN_PROJ_LOGS:
            p = _find_case_insensitive_file(proj_logs, name)
            if p is not None:
                files_to_pack.append((f"proj_logs/{p.name}", p))
        live_diag = proj_logs / "live_diag"
        if live_diag.is_dir():
            for p in sorted(live_diag.iterdir(), key=lambda x: x.name.lower()):
                if p.is_file() and p.suffix.lower() in (".log", ".txt"):
                    files_to_pack.append((f"proj_logs/live_diag/{p.name}", p))

    dpi_file = _find_case_insensitive_file(sd_dir, "AA_DPI.txt")
    if dpi_file is not None:
        files_to_pack.append(("AA_DPI.txt", dpi_file))

    if not any(arc.startswith("proj_logs/") for arc, _ in files_to_pack):
        raise RuntimeError(
            "proj_logs 폴더에서 진단 로그를 찾을 수 없습니다.\n"
            "1) [SD에 GCS_DIAG 만들기]로 SD 카드 최상위에 GCS_DIAG 파일을 넣고\n"
            "2) 차량에서 증상을 재현한 뒤\n"
            "3) 다시 [버그 로그 묶기 (.zip)]를 실행해 주세요."
        )

    if out_zip is None:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_zip = Path.cwd() / f"bug_report_{ts}.zip"
    else:
        out_zip = out_zip.resolve()
    out_zip.parent.mkdir(parents=True, exist_ok=True)

    included: list[str] = []
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        summary = _build_sd_summary(sd_dir)
        zf.writestr("sd_summary.txt", summary.encode("utf-8"))
        included.append("sd_summary.txt")
        for arc_name, src_path in files_to_pack:
            data = _read_capped_sanitized(src_path, sanitize=sanitize)
            zf.writestr(arc_name, data)
            included.append(arc_name)

    return out_zip, included


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect diagnostic logs from Genesis DH SD card into a .zip")
    parser.add_argument("--sd-dir", required=True, type=Path, help="SD card root directory (e.g. E:\\)")
    parser.add_argument("--output", type=Path, default=None, help="Output .zip path")
    parser.add_argument("--no-sanitize", action="store_true", help="Do not redact phone number patterns")
    parser.add_argument("--create-diag-marker", action="store_true", help="Create empty GCS_DIAG marker on SD card")
    args = parser.parse_args()

    try:
        if args.create_diag_marker:
            m = create_gcs_diag_marker(args.sd_dir)
            print(f"Created marker: {m}")
            return 0
        zpath, included = collect_bug_report_zip(args.sd_dir, args.output, sanitize=not args.no_sanitize)
        print(f"Created {zpath} ({zpath.stat().st_size} bytes, {len(included)} files):")
        for name in included:
            print(f"  - {name}")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
