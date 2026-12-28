#!/usr/bin/env python3
"""
1-Click Bug Report Log Collector for Genesis DH -> G80 2018 GCS + Android Auto.

Collects ONLY known diagnostic text logs and metadata from a user's SD card
(zero OEM binaries, zero map files), masks personal data (Korean phone numbers,
navigation road/destination payloads, media song/artist metadata, Bluetooth
device names and MAC addresses), caps each log file at 1 MB so the resulting
.zip always fits comfortably within GitHub's 10 MB attachment limit, and writes
`bug_report_YYYYMMDD_HHMMSS.zip`.
"""

from __future__ import annotations

import argparse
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
    "DISABLE_GCS",
    "DISABLE_GCS.done",
    "UNINSTALL_GCS",
    "UNINSTALL_GCS.done",
    "UNINSTALL_GCS_DONE.txt",
    "GCS_DIAG",
    "RESET_GCS_WATCHDOG",
    "AA_DPI.txt",
]

# Mask Korean mobile numbers (e.g., 010-1234-5678, 01012345678, +82 10-1234-5678)
# Word boundaries prevent touching long hex strings, MD5s, or timestamps.
PHONE_PATTERN = re.compile(
    r"(?<![0-9A-Fa-f])(?:\+82[- ]?0?1[016789]|01[016789])[- ]?\d{3,4}[- ]?\d{4}(?![0-9A-Fa-f])"
)

# Bluetooth MAC addresses (e.g., AA:BB:CC:DD:EE:FF or aa-bb-cc-dd-ee-ff)
MAC_PATTERN = re.compile(
    r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])"
)

# Bluetooth / device names written as key=value or key: value
# (e.g., BT_NAME=Samsung Galaxy S23, bt_device_name="My Phone", device_name: Foo)
BT_NAME_PATTERN = re.compile(
    r"(?i)\b("
    r"(?:(?:bt|bluetooth)[ _-]?(?:device[ _-]?)?(?:name|alias|devname)|device[ _-]?name)"
    r"\s*[=:]\s*)"
    r"(\"[^\"\r\n]*\"|'[^'\r\n]*'|[^,;\r\n]+)"
)

# Navigation TBT (0x8006/0x8007) text log fields carry road names / destinations / ETA
NAV_ROAD_PATTERN = re.compile(r"\broad=\[[^\]]*\]")
NAV_DEST_PATTERN = re.compile(r"\bdest=\[[^\r\n]*")
NAV_ETA_PATTERN = re.compile(r"\beta=\[[^\r\n]*")
# Raw hex dumps of the same payloads (RAW_0x8006 / RAW_0x8007) contain UTF-16 text
NAV_HEX_PATTERN = re.compile(r"\bHEX=[^\r\n]*")

# Android Auto media metadata: pl=[playlist] disp=[song - artist]
MEDIA_PL_PATTERN = re.compile(r"\bpl=\[.*?\]")
MEDIA_DISP_PATTERN = re.compile(r"\bdisp=\[[^\r\n]*")


def _sanitize_line(line: str) -> str:
    line = PHONE_PATTERN.sub("[PHONE_REDACTED]", line)
    line = MAC_PATTERN.sub("[MAC_REDACTED]", line)
    line = BT_NAME_PATTERN.sub(r"\1[BT_NAME_REDACTED]", line)
    if "RX_0x8006" in line:
        line = NAV_ROAD_PATTERN.sub("road=[ROAD_REDACTED]", line)
        line = NAV_DEST_PATTERN.sub("dest=[DEST_REDACTED]", line)
    if "RX_0x8007" in line:
        line = NAV_ETA_PATTERN.sub("eta=[ETA_REDACTED]", line)
    if "RAW_0x8006" in line or "RAW_0x8007" in line:
        line = NAV_HEX_PATTERN.sub("HEX=[PAYLOAD_REDACTED]", line)
    if "RX_MEDIA_META" in line:
        line = MEDIA_PL_PATTERN.sub("pl=[PLAYLIST_REDACTED]", line)
        line = MEDIA_DISP_PATTERN.sub("disp=[MEDIA_REDACTED]", line)
    return line


def sanitize_log_text(text: str) -> str:
    return "".join(_sanitize_line(line) for line in text.splitlines(keepends=True))


def create_gcs_diag_marker(sd_dir: Path) -> Path:
    if not sd_dir.is_dir():
        raise RuntimeError(f"SD card folder does not exist: {sd_dir}")
    marker = sd_dir / "GCS_DIAG"
    marker.write_bytes(b"DIAG\n")
    return marker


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
        if p.suffix.lower() in (".so", ".sh") or p.name in ("AppUpgrade", "g80_18_upgrade.xml"):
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
    parser.add_argument("--no-sanitize", action="store_true", help="Do not redact phone / road-destination / media / Bluetooth patterns")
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
