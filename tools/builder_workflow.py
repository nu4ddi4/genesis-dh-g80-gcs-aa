"""Safe PC-only packaging workflow for the desktop GUI (no vehicle I/O)."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
import uuid
from datetime import datetime
from pathlib import Path

SUPPORTED_VERSION = "DHPE.KOR.SOP.03.057"
FIRMWARE_NAME = "GENESIS_G80_2018_DIS_GCS"
REQUIRED_FILES = ("AppUpgrade", ".lge.upgrade.xml", "BIN/APPNAVI", "HU/images/NP/rootfs.img")
MIN_FREE_BYTES = 1024 ** 3
# Four retries, with bounded backoff for Windows file sharing violations.
PUBLISH_RETRY_DELAYS = (0.15, 0.30, 0.60, 1.20)


class VerifiedPackagePublishError(RuntimeError):
    """Build passed verification, but the final directory name could not be published."""

    def __init__(self, staging: Path, final: Path, cause: OSError):
        self.staging = staging
        self.final = final
        super().__init__(f"23/23 검증은 완료되었으나 완성 폴더로 이동하지 못했습니다.\n"
                         f"검증된 파일 보존 위치: {staging}\n목표 폴더: {final}\n"
                         f"파일 잠금이나 접근 권한을 확인하고 PC에서 수동 점검하세요.\n상세: {cause}")


def select_firmware(selection: str | Path) -> tuple[Path, str]:
    if not str(selection).strip():
        raise ValueError("공식 G80 2018 펌웨어 폴더를 먼저 선택해 주세요.")
    selected = Path(selection).expanduser().resolve()
    if not selected.is_dir():
        raise ValueError("선택한 펌웨어 폴더가 존재하지 않습니다.")
    child = selected / FIRMWARE_NAME
    root = (child if child.is_dir() and not (selected / "AppUpgrade").exists() else selected).resolve()
    missing = [name for name in REQUIRED_FILES if not (root / name).is_file()]
    if missing:
        raise ValueError("필수 파일 없음: " + ", ".join(missing) + ". 다운로드가 완료된 G80 2018 폴더를 선택하세요.")
    xml = root / ".lge.upgrade.xml"
    if xml.stat().st_size > 1024 * 1024:
        raise ValueError("펌웨어 버전 정보가 비정상적으로 큽니다.")
    match = re.search(r"<version>\s*([^<]+?)\s*</version>", xml.read_text(encoding="utf-8", errors="replace"), re.I)
    version = match.group(1) if match else ""
    if version.upper() != SUPPORTED_VERSION:
        raise ValueError(f"지원 펌웨어: {SUPPORTED_VERSION}. 선택한 버전: {version or '확인 불가'}. 순정 DH SD는 입력으로 쓰지 마세요.")
    return root, version


def _is_removable(path: Path) -> bool:
    if os.name != "nt":
        return False
    import ctypes
    # DRIVE_REMOVABLE=2; DRIVE_CDROM=5; root is rejected separately.
    return ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) in (2, 5)


def _firmware_or_card(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    # Recognize firmware, stock map, and already-generated package roots.
    return any((folder / name).exists() for name in (".lge.upgrade.xml", "INSTALL_GCS_V1", "install_gcs_v1.sh")) or (
        (folder / "BIN" / "APPNAVI").is_file() and (folder / "LIB").is_dir()
    ) or (folder / "HU" / "images" / "NP" / "rootfs.img").is_file()


def validate_output_parent(selection: str | Path, source: Path) -> Path:
    if not str(selection).strip():
        raise ValueError("PC에 패키지를 저장할 폴더를 선택해 주세요.")
    output = Path(selection).expanduser().resolve()
    source = source.resolve()
    if output == Path(output.anchor) or _is_removable(output):
        raise ValueError("드라이브 최상위나 이동식 SD 카드에 직접 생성하지 마세요. PC의 문서 폴더를 선택하세요.")
    if output == source or source in output.parents:
        raise ValueError("공식 펌웨어 폴더 내부에 패키지를 생성할 수 없습니다.")
    for ancestor in (output, *output.parents):
        if ancestor.exists() and _firmware_or_card(ancestor):
            raise ValueError("펌웨어 또는 기존 SD/패키지 폴더 안에는 생성할 수 없습니다. 별도 PC 폴더를 선택하세요.")
    existing = output
    while not existing.exists():
        existing = existing.parent
    if not existing.is_dir():
        raise ValueError("출력 경로에 폴더 대신 파일이 존재합니다.")
    if shutil.disk_usage(existing).free < MIN_FREE_BYTES:
        raise ValueError("PC 저장 공간이 부족합니다. 최소 1GB를 확보하고 다시 시도하세요.")
    return output


def build_verified_package(source: Path, parent: Path, dpi: int | None, *, build, progress) -> Path:
    source, _ = select_firmware(source)
    parent = validate_output_parent(parent, source)
    parent.mkdir(parents=True, exist_ok=True)
    # A unique staging directory is not published as a usable package until
    # the existing builder has verified every payload.
    prefix = datetime.now().strftime("DH_GCS_%Y%m%d_%H%M%S")
    staging = Path(tempfile.mkdtemp(prefix=".building_", dir=parent))
    final = parent / (prefix + "_" + uuid.uuid4().hex[:8])
    try:
        build(g80_dir=source, out_dir=staging, bridge_dir=None, aa_dpi=dpi, progress_cb=progress)
    except BaseException:
        # Build itself failed: only remove our own unverified temporary directory.
        shutil.rmtree(staging, ignore_errors=True)
        raise

    # From here the contents were verified. Never delete them on a publish
    # failure (Defender/Search may hold files open on Windows).
    try:
        for attempt in range(len(PUBLISH_RETRY_DELAYS) + 1):
            if final.exists():
                raise FileExistsError("새 출력 폴더 이름이 충돌했습니다.")
            try:
                staging.rename(final)
                return final
            except PermissionError:
                if attempt == len(PUBLISH_RETRY_DELAYS):
                    raise
                time.sleep(PUBLISH_RETRY_DELAYS[attempt])
    except OSError as exc:
        raise VerifiedPackagePublishError(staging, final, exc) from exc


# Explicit marker management is separate from normal read-only SD inspection.
# It is intentionally limited to a recognized Windows removable FAT32 root.
from dataclasses import dataclass
import stat

SD_MARKER_NAMES = ("DISABLE_GCS", "UNINSTALL_GCS", "RESET_GCS_WATCHDOG", "GCS_DIAG", "KEEP_INSTALLER")
SD_CLEARABLE_MARKERS = frozenset(("DISABLE_GCS", "UNINSTALL_GCS", "KEEP_INSTALLER"))
_SD_MARKER_BYTES = {name: b"DIAG\n" if name == "GCS_DIAG" else b"" for name in SD_MARKER_NAMES}


@dataclass(frozen=True)
class SDMarkerSnapshot:
    root: Path
    volume_serial: int
    writable: bool
    states: dict[str, str]
    details: dict[str, str]


def _sd_root_text(selection: str | Path) -> str:
    raw = str(selection)
    if not re.fullmatch(r"[A-Za-z]:[\\/]", raw):
        raise ValueError("이동식 FAT32 SD 카드의 드라이브 최상위만 선택하세요.")
    return raw[0].upper() + ":\\"


def _no_reparse(info: os.stat_result) -> bool:
    return not (getattr(info, "st_file_attributes", 0) & 0x400)


def _sd_regular(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and _no_reparse(info)
    except FileNotFoundError:
        return False


def _check_sd_drive(root_text: str, drive_type: int, system_roots: list[str]) -> None:
    if any(value[:2].casefold() == root_text[:2].casefold() for value in system_roots if value):
        raise ValueError("시스템 드라이브는 선택할 수 없습니다.")
    if drive_type != 2:
        raise ValueError("이동식 드라이브가 아닙니다.")


def _check_sd_filesystem(filesystem: str, flags: int) -> bool:
    if filesystem.upper() != "FAT32":
        raise ValueError("FAT32 SD 카드만 지원합니다.")
    return not bool(flags & 0x00080000)  # FILE_READ_ONLY_VOLUME


def _sd_volume_info(selection: str | Path) -> tuple[Path, int, bool]:
    """Native volume metadata; tests substitute this boundary, never devices."""
    if os.name != "nt":
        raise ValueError("SD 마커 변경은 Windows 이동식 FAT32 드라이브에서만 지원합니다.")
    import ctypes
    from ctypes import wintypes

    root_text = _sd_root_text(selection)
    system_roots = [os.environ.get(key, "") for key in ("SystemDrive", "SystemRoot", "WINDIR")]
    root = Path(root_text)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or not _no_reparse(info) or root.resolve(strict=True) != root:
        raise ValueError("실제 드라이브 최상위가 아니거나 경로 별칭입니다.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel.GetDriveTypeW.restype = wintypes.UINT
    windows_dir = ctypes.create_unicode_buffer(32768)
    kernel.GetWindowsDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    kernel.GetWindowsDirectoryW.restype = wintypes.UINT
    length = kernel.GetWindowsDirectoryW(windows_dir, len(windows_dir))
    if not length or length >= len(windows_dir):
        raise ValueError("Windows 시스템 드라이브를 확인하지 못했습니다.")
    system_roots.append(windows_dir.value)
    _check_sd_drive(root_text, kernel.GetDriveTypeW(root_text), system_roots)
    serial, max_component, flags = wintypes.DWORD(), wintypes.DWORD(), wintypes.DWORD()
    filesystem = ctypes.create_unicode_buffer(32)
    api = kernel.GetVolumeInformationW
    api.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                    ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                    ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
    api.restype = wintypes.BOOL
    if not api(root_text, None, 0, ctypes.byref(serial), ctypes.byref(max_component),
               ctypes.byref(flags), filesystem, len(filesystem)):
        raise OSError(ctypes.get_last_error(), "SD 볼륨 정보를 읽지 못했습니다.")
    if not serial.value:
        raise ValueError("SD 볼륨 일련번호를 확인하지 못했습니다.")
    return root, serial.value, _check_sd_filesystem(filesystem.value, flags.value)


def _sd_read_bounded(path: Path, limit: int) -> bytes:
    if not _sd_regular(path):
        raise ValueError(f"파일 형식이 올바르지 않습니다: {path.name}")
    with path.open("rb") as file:
        data = file.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"파일 크기가 비정상입니다: {path.name}")
    return data


def _sd_has_entry(path: Path) -> bool:
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


def _recognized_sd_root(root: Path) -> None:
    xml = root / ".lge.upgrade.xml"
    if _sd_has_entry(xml):
        try:
            data = _sd_read_bounded(xml, 1024 * 1024).decode("utf-8-sig")
        except UnicodeError as exc:
            raise ValueError("SD 버전 정보를 읽지 못했습니다.") from exc
        import xml.etree.ElementTree as ET
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
            raise ValueError("SD 버전 XML에 허용하지 않는 선언이 있습니다.")
        try:
            document = ET.fromstring(data)
        except ET.ParseError as exc:
            raise ValueError("SD 버전 XML 형식이 올바르지 않습니다.") from exc
        versions = [(element.text or "").strip() for element in document.iter()
                    if element.tag.rsplit("}", 1)[-1].casefold() == "version"]
        if len(versions) == 1 and re.fullmatch(r"DH\.[A-Z0-9]+(?:\.[A-Z0-9]+)+", versions[0], re.I):
            return
        # Never treat official G80 or another firmware card as an update-only package.
        raise ValueError("공식 G80 또는 지원하지 않는 차량 펌웨어 SD입니다.")
    if _sd_has_entry(root / "HU" / "images" / "NP" / "rootfs.img"):
        raise ValueError("공식 펌웨어 폴더는 SD 마커 대상이 아닙니다.")
    installer = root / "install_gcs_v1.sh"
    overlay = root / "g80_overlay.tar"
    if not _sd_regular(installer) or not _sd_regular(overlay):
        raise ValueError("순정 DH SD 또는 검증 대상 GCS 설치 패키지가 아닙니다.")
    # Check bounded identifying script prefixes; do not accept a stock AppUpgrade
    # binary or a random USB merely because it contains one matching filename.
    with installer.open("rb") as inp:
        prefix = inp.read(8192)
    if not prefix.startswith(b"#!/bin/sh") or b"Genesis DH -> G80 2018 GCS" not in prefix:
        raise ValueError("알 수 없는 GCS 설치 스크립트입니다.")
    entries = []
    for name in ("AppUpgrade", "AppUpgrade.installed"):
        candidate = root / name
        if _sd_regular(candidate):
            with candidate.open("rb") as inp:
                header = inp.read(8192)
            if header.startswith(b"#!/bin/sh") and b"Genesis DH DIS 2.0 Dual-Mode Entry" in header:
                entries.append(candidate)
    markers = []
    for name in ("INSTALL_GCS_V1", "INSTALL_GCS_V1.done"):
        candidate = root / name
        if _sd_regular(candidate):
            try:
                if _sd_read_bounded(candidate, 64) in (b"INSTALL_V1\n", b""):
                    markers.append(candidate)
            except ValueError:
                continue
    if not entries or not markers:
        raise ValueError("알 수 없는 업데이트 전용 SD입니다.")


def _sd_marker_aliases(name: str) -> frozenset[str]:
    names = {name.casefold()}
    if name != "KEEP_INSTALLER":
        names.add((name + ".txt").casefold())
    return frozenset(names)


def _sd_marker_entries(root: Path, name: str) -> list[Path]:
    aliases = _sd_marker_aliases(name)
    return sorted((path for path in root.iterdir() if path.name.casefold() in aliases), key=lambda p: p.name)


def get_sd_marker_state(selection: str | Path) -> SDMarkerSnapshot:
    root, serial, writable = _sd_volume_info(selection)
    _recognized_sd_root(root)
    states: dict[str, str] = {}
    details: dict[str, str] = {}
    for name in SD_MARKER_NAMES:
        paths = _sd_marker_entries(root, name)
        if any(not _sd_regular(path) for path in paths):
            states[name] = "blocked"
            details[name] = "동일 이름의 폴더/링크/비정상 파일이 있어 건너뜁니다."
        elif paths:
            states[name] = "active"
            details[name] = ", ".join(path.name for path in paths)
        else:
            states[name] = "inactive"
            details[name] = "없음"
    # Card removal or drive-letter reuse during inspection invalidates the view.
    if _sd_volume_info(root) != (root, serial, writable):
        raise ValueError("SD 카드가 검사 도중 변경되었습니다. 다시 선택하세요.")
    return SDMarkerSnapshot(root, serial, writable, states, details)


def _sd_revalidate(snapshot: SDMarkerSnapshot) -> SDMarkerSnapshot:
    current = get_sd_marker_state(snapshot.root)
    if current.root != snapshot.root or current.volume_serial != snapshot.volume_serial:
        raise ValueError("선택한 SD 카드가 변경되었습니다. 다시 선택하세요.")
    if not current.writable or not snapshot.writable:
        raise ValueError("SD 카드가 읽기 전용입니다.")
    return current


def _sd_identity(path: Path) -> tuple:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not _no_reparse(info):
        raise ValueError("마커가 일반 파일이 아닙니다.")
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns,
            getattr(info, "st_file_attributes", 0))


def set_sd_marker(snapshot: SDMarkerSnapshot, name: str, enabled: bool) -> SDMarkerSnapshot:
    if name not in SD_MARKER_NAMES or type(enabled) is not bool:
        raise ValueError("지원하지 않는 마커 작업입니다.")
    if not enabled and name not in SD_CLEARABLE_MARKERS:
        raise ValueError("이 마커는 이 도구에서 삭제하지 않습니다.")
    current = _sd_revalidate(snapshot)
    if current.states[name] == "blocked":
        raise ValueError(current.details[name])
    paths = _sd_marker_entries(current.root, name)
    identities = [(path, _sd_identity(path)) for path in paths]
    # Recheck the volume immediately before writes; never use a stale path
    # or delete arbitrary entries. A physical swap during an OS call remains
    # an OS/hardware race, so do not remove the card while a write is running.
    if enabled and not paths:
        _sd_revalidate(snapshot)
        if _sd_marker_entries(current.root, name):
            raise ValueError("마커 상태가 변경되었습니다. 다시 확인하세요.")
        target = current.root / name
        with target.open("xb") as marker:
            marker.write(_SD_MARKER_BYTES[name])
            marker.flush()
            os.fsync(marker.fileno())
    elif not enabled:
        remaining = set(paths)
        for path, identity in identities:
            checked = _sd_revalidate(snapshot)
            if checked.states[name] == "blocked" or set(_sd_marker_entries(current.root, name)) != remaining:
                raise ValueError("마커 상태가 변경되었습니다. 다시 확인하세요.")
            if _sd_identity(path) != identity:
                raise ValueError("마커 파일이 변경되었습니다. 다시 확인하세요.")
            path.unlink()
            remaining.remove(path)
    return _sd_revalidate(snapshot)
