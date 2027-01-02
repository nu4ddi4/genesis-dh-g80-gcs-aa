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

SD_MARKER_NAMES = ("DISABLE_GCS_ONCE", "DISABLE_GCS", "UNINSTALL_GCS", "RESET_GCS_WATCHDOG", "GCS_DIAG", "KEEP_INSTALLER")
SD_CLEARABLE_MARKERS = frozenset(("DISABLE_GCS_ONCE", "DISABLE_GCS", "UNINSTALL_GCS", "KEEP_INSTALLER", "GCS_DIAG"))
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
# Direct SD writer: all file mutations are constrained to the selected removable
# volume and a fixed, verified package allowlist.
@dataclass(frozen=True)
class SDWriteTarget:
    root: Path
    volume_serial: int
    writable: bool
    kind: str
    free_bytes: int


@dataclass(frozen=True)
class SDWriteResult:
    root: Path
    backup: Path | None
    files: int


class SDWriteError(RuntimeError):
    def __init__(self, cause: Exception, stage: Path, backup: Path | None):
        self.stage = stage
        self.backup = backup
        super().__init__(f"SD 쓰기 실패: {cause}\n검증/복구 작업 폴더: {stage}\n이전 파일 보존 위치: {backup or '없음'}")


_SD_OEM_APPUPGRADE_SHA256 = "ebe569cf954df306c37380ae8e7c1f79e64b9b2f67906abcd70519e878899246"
_SD_PAYLOADS = (
    "g80_overlay.tar", "g80_patch_v3.tar", "g80_manual_v16.tar",
    "g80_18_upgrade.xml", "UIStateManagerDaemon_v30", "AppProjection_v28",
    "APPNAVI_v25", "dhavn_wm_v18", "AppSettings_v11", "AppHomeMenu_v11",
    "AppBtPhone_v11", "AppStandBy_v11", "libqmlstatusbarplugin_v13.so",
    "liblinux-head-unit_v21.so", "libAAPMediaFramework_v21.so",
    "libiPodController_v6.so", "librpmclient_v18.so", "asound_v27.conf",
    "libaa_hud_bridge.so", "libnavi_tbt_guard.so", "boot_hook_v1.sh",
    "post_boot_v1.sh", "recovery_guard_v1.sh",
)
_SD_DYNAMIC_PINS = frozenset((
    "MD5_G80_OVERLAY_TAR", "MD5_G80_PATCH_V3_TAR", "MD5_G80_MANUAL_TAR",
    "MD5_AA_HUD_BRIDGE_SO", "MD5_NAVI_TBT_GUARD_SO", "MD5_BOOT_HOOK_SH",
    "MD5_POST_BOOT_SH", "MD5_RECOVERY_GUARD_SH", "MD5_APPUPGRADE_SH",
))
# Historical *official fork* templates, only for verifying existing SD files.
# Keys pin the normalized installer SHA-256; each companion script is pinned
# to the same release family. Never accept an older PC package for writing.
_SD_PRIOR_TEMPLATES = {
    # v27.1.2, v27.1.3, v27.1.4
    "4ee0677d4aa04b7d8bff97dbfeb5b6bdef77bab4bf85e881cef5bc3eea59c5ff": {
        "AppUpgrade": "af96cfb84fc25a7d602c33b3e46e99847a75982a59d99cd0c62d8252240c2bcb",
        "boot_hook_v1.sh": "514a03cd2a185437f95138e3a45f95497f498c62a0716f5be7972397a0254638",
        "post_boot_v1.sh": "1f6b654eafe7cd656df67e9351c93958c6340d2177496ccabaf0b2ba828dc073",
        "recovery_guard_v1.sh": "aedb0ab28c85fb95d2342e7e49557d5a78ce8d9504edde2f5f1b59af15cdebc6",
    },
    # v27.1.5
    "a277fe6c1ffca13a6043da9a853d8fa32b369b8ae409210c81a7b771814d353d": {
        "AppUpgrade": "371a714c1599c75664f6f01060ba1bd3140781b57a2ca76f0e93499c4a07ad50",
        "boot_hook_v1.sh": "514a03cd2a185437f95138e3a45f95497f498c62a0716f5be7972397a0254638",
        "post_boot_v1.sh": "1f6b654eafe7cd656df67e9351c93958c6340d2177496ccabaf0b2ba828dc073",
        "recovery_guard_v1.sh": "aedb0ab28c85fb95d2342e7e49557d5a78ce8d9504edde2f5f1b59af15cdebc6",
    },
    # v27.1.6, v27.1.7 (install progress banner; one-shot flow added after)
    "ad3b367b67afc3ad845cffc8735de452c5cde0d9c5499e3b64a4e926d622496f": {
        "AppUpgrade": "0bcc3100eab5a119f23a39922a5d7e30d5c6ff7e355f99178984e51d1eea2ecc",
        "boot_hook_v1.sh": "514a03cd2a185437f95138e3a45f95497f498c62a0716f5be7972397a0254638",
        "post_boot_v1.sh": "1f6b654eafe7cd656df67e9351c93958c6340d2177496ccabaf0b2ba828dc073",
        "recovery_guard_v1.sh": "aedb0ab28c85fb95d2342e7e49557d5a78ce8d9504edde2f5f1b59af15cdebc6",
    },
}

_SD_REQUIRED_PACKAGE = frozenset((*_SD_PAYLOADS, "install_gcs_v1.sh", "AppUpgrade",
                                  "INSTALL_GCS_V1", "HOW_TO_INSTALL.txt"))
_SD_PACKAGE_NAMES = _SD_REQUIRED_PACKAGE | {"AA_DPI.txt"}
_SD_RETIRED_NAMES = {"AppUpgrade.installed", "INSTALL_GCS_V1.done"}
_SD_METADATA = {"system volume information", "$recycle.bin", ".spotlight-v100",
                ".trashes", ".fseventsd", ".ds_store"}
_SD_COPY_CHUNK = 1024 * 1024
_SD_SPACE_MARGIN = 4 * 1024 * 1024


def _sd_template_root() -> Path:
    import sys
    return (Path(sys._MEIPASS) if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent.parent) / "installer"


def _sd_hash(path: Path) -> tuple[str, str, int]:
    import hashlib
    identity = _sd_identity(path)
    md5, sha256 = hashlib.md5(), hashlib.sha256()
    count = 0
    with path.open("rb") as reader:
        for block in iter(lambda: reader.read(_SD_COPY_CHUNK), b""):
            md5.update(block)
            sha256.update(block)
            count += len(block)
    if _sd_identity(path) != identity or count != identity[3]:
        raise ValueError(f"검증 중 파일이 변경되었습니다: {path.name}")
    return md5.hexdigest(), sha256.hexdigest(), count


def _sd_root_entries(root: Path) -> dict[str, Path]:
    entries = {}
    for path in root.iterdir():
        name = path.name.casefold()
        if name in entries:
            raise ValueError("대소문자만 다른 중복 파일이 있습니다.")
        entries[name] = path
    return entries


def _sd_package_hashes(root: Path, *, prior: bool = False) -> dict[str, tuple[str, str, int]]:
    """Verify the exact trusted installer structure, its 23 pins, scripts and marker.

    Build-specific pins are rendered by the PC builder, so compare the remaining
    script bytes to the bundled trusted template, rather than trusting arbitrary
    assertions from an SD script. Only pinned older release families may be
    used to verify prior SD content, not new PC packages.
    """
    entries = _sd_root_entries(root)
    template_root = _sd_template_root()
    installer = entries.get("install_gcs_v1.sh")
    if installer is None:
        raise ValueError("검증 가능한 설치 패키지가 아닙니다.")
    raw = _sd_read_bounded(installer, 1024 * 1024)
    template = (template_root / "install_gcs_v1.sh").read_bytes().replace(b"\r\n", b"\n")
    pin_re = re.compile(rb'^([A-Z0-9_]+)="([0-9a-f]{32})"$', re.M)

    def normalize(data):
        pins = {}
        def replace(match):
            key = match[1].decode()
            if key not in _SD_DYNAMIC_PINS:
                return match[0]
            if key in pins:
                raise ValueError("중복 패키지 검증 핀")
            pins[key] = match[2].decode()
            return match[1] + b'="<PIN>"'
        normalized = pin_re.sub(replace, data)
        if set(pins) != _SD_DYNAMIC_PINS:
            raise ValueError("패키지 검증 핀 누락")
        return normalized, pins

    normalized, pins = normalize(raw)
    historical = None
    if normalized != normalize(template)[0]:
        import hashlib
        if prior:
            historical = _SD_PRIOR_TEMPLATES.get(hashlib.sha256(normalized).hexdigest())
        if historical is None:
            where = "SD 기존" if prior else "PC"
            raise ValueError(f"{where} 패키지: 현재 빌더에서 검증할 수 없는 설치 스크립트입니다.")

    checks = {}
    for match in re.finditer(rb'verify_md5\s+"\$OUTBASE/([^"]+)"\s+"([^"]+)"', raw):
        name, want = match[1].decode(), match[2].decode()
        if name in checks:
            raise ValueError("중복 패키지 파일")
        checks[name] = pins[want[1:]] if want.startswith("$") else want
    if set(checks) != set(_SD_PAYLOADS):
        raise ValueError("패키지 검증 대상이 올바르지 않습니다.")

    expected_names = {name.casefold() for name in _SD_PACKAGE_NAMES}
    if not prior and (set(entries) - expected_names or any(path.name not in _SD_PACKAGE_NAMES for path in entries.values())):
        raise ValueError("PC 패키지 폴더에 알 수 없는 파일이 있습니다.")
    result = {}

    def verify(name, *, md5=None, data=None, sha256=None):
        path = entries.get(name.casefold())
        if path is None:
            raise ValueError(f"패키지 파일 누락: {name}")
        digest = _sd_hash(path)
        if md5 is not None and digest[0] != md5:
            raise ValueError(f"패키지 MD5 불일치: {name}")
        if sha256 is not None and digest[1] != sha256:
            raise ValueError(f"이전 정식 스크립트 SHA-256 불일치: {name}")
        if data is not None and _sd_read_bounded(path, len(data)) != data:
            raise ValueError(f"패키지 파일 불일치: {name}")
        result[path.name] = digest

    for name, digest in checks.items():
        script = name in ("boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh")
        if script and historical is not None:
            verify(name, md5=digest, sha256=historical[name])
        else:
            verify(name, md5=digest, data=(template_root/name).read_bytes().replace(b"\r\n", b"\n") if script else None)
    verify("install_gcs_v1.sh", data=raw)
    app_names = ["AppUpgrade"]
    marker_names = ["INSTALL_GCS_V1"]
    if prior:
        app_names += ["AppUpgrade.installed"]
        marker_names += ["INSTALL_GCS_V1.done"]
        # Active stock may coexist with a retired verified patch.
        app_names = [name for name in app_names if name.casefold() in entries and
                     _sd_hash(entries[name.casefold()])[1] != _SD_OEM_APPUPGRADE_SHA256]
        marker_names = [name for name in marker_names if name.casefold() in entries]
    if not app_names or not marker_names:
        raise ValueError("패키지 실행 진입점/마커 누락")
    app_data = (template_root / "AppUpgrade").read_bytes().replace(b"\r\n", b"\n")
    for name in app_names:
        if historical is not None:
            verify(name, md5=pins["MD5_APPUPGRADE_SH"], sha256=historical["AppUpgrade"])
        else:
            verify(name, md5=pins["MD5_APPUPGRADE_SH"], data=app_data)
    for name in marker_names:
        verify(name, data=b"INSTALL_V1\n")

    guide = entries.get("how_to_install.txt")
    if guide is not None:
        guide_text = _sd_read_bounded(guide, 65536)
        if not guide_text.startswith(b"Genesis DH (DIS 2.0) -> G80 2018 GCS + Android Auto"):
            raise ValueError("알 수 없는 설치 가이드입니다.")
        verify("HOW_TO_INSTALL.txt", data=guide_text)
    elif not prior:
        raise ValueError("설치 가이드 누락")
    dpi = entries.get("aa_dpi.txt")
    if dpi is not None:
        data = _sd_read_bounded(dpi, 16)
        if not re.fullmatch(rb"(?:1[0-9]{2}|2[0-5][0-9]|260)\r?\n?", data):
            raise ValueError("DPI 파일이 올바르지 않습니다.")
        verify("AA_DPI.txt", data=data)
    return result


def _sd_partition_metadata(root: Path) -> tuple[int, int, int]:
    """Read partition metadata only; open with zero requested access, never raw write."""
    import ctypes
    import struct
    from ctypes import wintypes
    if os.name != "nt":
        raise ValueError("SD 파티션 확인은 Windows에서만 지원합니다.")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel.DeviceIoControl.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    volume = "\\\\.\\" + str(root)[:2]
    handle = kernel.CreateFileW(volume, 0, 7, None, 3, 0, None)
    if handle in (None, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_last_error(), "SD 파티션 정보를 열지 못했습니다.")
    try:
        data = ctypes.create_string_buffer(256)
        count = wintypes.DWORD()
        # IOCTL_DISK_GET_PARTITION_INFO_EX: read metadata, FILE_ANY_ACCESS.
        if not kernel.DeviceIoControl(handle, 0x00070048, None, 0, data, len(data), ctypes.byref(count), None):
            raise OSError(ctypes.get_last_error(), "SD 파티션 정보를 읽지 못했습니다.")
        if count.value < 33:
            raise ValueError("SD 파티션 정보가 불완전합니다.")
        raw = data.raw
        return struct.unpack_from("<i", raw, 0)[0], struct.unpack_from("<q", raw, 8)[0], raw[32]
    finally:
        kernel.CloseHandle(handle)


def _check_sd_mbr(metadata: tuple[int, int, int]) -> None:
    style, offset, part_type = metadata
    if style != 0 or offset <= 0 or part_type not in (11, 12):
        raise ValueError("차량용 SD는 정상 MBR/FAT32 파티션(오프셋 0 초과, 타입 0B/0C)이 필요합니다. 자동 포맷하지 않습니다.")


def inspect_sd_write_target(selection: str | Path) -> SDWriteTarget:
    root, serial, writable = _sd_volume_info(selection)
    _check_sd_mbr(_sd_partition_metadata(root))
    entries = _sd_root_entries(root)
    if ".lge.upgrade.xml" in entries:
        _recognized_sd_root(root)
        kind = "map"
    elif set(entries) <= _SD_METADATA:
        kind = "blank"
    else:
        _sd_package_hashes(root, prior=True)
        # A dedicated package card must not also contain stock firmware/map paths.
        if set(entries) & {"map", "data", "bin", "lib", "hu", ".ver"}:
            raise ValueError("지원하는 DH 순정 SD 버전 정보를 확인할 수 없습니다.")
        kind = "package"
    free = shutil.disk_usage(root).free
    if _sd_volume_info(root) != (root, serial, writable):
        raise ValueError("검사 중 SD 카드가 변경되었습니다.")
    return SDWriteTarget(root, serial, writable, kind, free)


def _sd_write_recheck(target: SDWriteTarget) -> None:
    if not target.writable or _sd_volume_info(target.root) != (target.root, target.volume_serial, True):
        raise ValueError("SD 카드가 변경되었거나 읽기 전용입니다.")


def _sd_check_work_parent(path: Path, target: SDWriteTarget) -> None:
    if path == target.root:
        return
    if path.parent != target.root or not re.fullmatch(r"\.dh_gcs_(?:stage|backup)_[0-9a-f]{32}", path.name):
        raise ValueError("SD 작업 폴더 경로가 올바르지 않습니다.")
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or not _no_reparse(info):
        raise ValueError("SD 작업 폴더가 일반 폴더가 아닙니다.")


def _sd_copy_checked(source: Path, destination: Path, expected: tuple[str, str, int],
                     target: SDWriteTarget) -> None:
    _sd_write_recheck(target)
    import hashlib
    _sd_check_work_parent(destination.parent, target)
    identity = _sd_identity(source)
    md5, sha256, count = hashlib.md5(), hashlib.sha256(), 0
    with source.open("rb") as reader, destination.open("xb") as writer:
        for block in iter(lambda: reader.read(_SD_COPY_CHUNK), b""):
            writer.write(block)
            md5.update(block)
            sha256.update(block)
            count += len(block)
        writer.flush()
        os.fsync(writer.fileno())
    _sd_write_recheck(target)
    _sd_check_work_parent(destination.parent, target)
    if (_sd_identity(source) != identity or (md5.hexdigest(), sha256.hexdigest(), count) != expected
            or _sd_hash(destination) != expected):
        raise ValueError(f"복사 검증 실패: {source.name}")


def _sd_move(source: Path, destination: Path, target: SDWriteTarget) -> None:
    _sd_write_recheck(target)
    _sd_check_work_parent(source.parent, target)
    _sd_check_work_parent(destination.parent, target)
    if not _sd_regular(source) or _sd_has_entry(destination):
        raise ValueError(f"파일 이동 충돌: {source.name}")
    # Windows rename is non-overwriting; destination is also checked before
    # the call. All paths are in a single selected FAT32 volume.
    source.rename(destination)


def _sd_hidden_dir(path: Path) -> None:
    path.mkdir()
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        setter = ctypes.windll.kernel32.SetFileAttributesW
        setter.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
        setter.restype = wintypes.BOOL
        if not setter(str(path), 0x2):
            raise OSError("SD 작업 폴더를 숨길 수 없습니다.")


def copy_verified_package_to_sd(package: Path, target: SDWriteTarget, *, progress) -> SDWriteResult:
    package = Path(package).resolve(strict=True)
    if package == target.root or target.root in package.parents or _is_removable(package):
        raise ValueError("PC에 저장된 검증 패키지만 선택하세요.")
    _sd_write_recheck(target)
    current = inspect_sd_write_target(target.root)
    if current.kind != target.kind or current.volume_serial != target.volume_serial:
        raise ValueError("SD 종류가 변경되었습니다. 다시 선택하세요.")
    progress(0, "PC 패키지 무결성 검증")
    source = _sd_package_hashes(package)
    entries = _sd_root_entries(target.root)
    old = {}
    stock = entries.get("appupgrade")
    stock_backup = entries.get("appupgrade.stock.bak")
    if stock_backup is not None:
        if current.kind != "map" or _sd_hash(stock_backup)[1] != _SD_OEM_APPUPGRADE_SHA256:
            raise ValueError("기존 순정 AppUpgrade 백업이 확인된 원본과 다릅니다.")
    if stock is not None and _sd_hash(stock)[1] == _SD_OEM_APPUPGRADE_SHA256:
        if current.kind != "map":
            raise ValueError("순정 AppUpgrade는 DH 지도 SD에서만 지원합니다.")
        old[stock.name] = _sd_hash(stock)
    else:
        stock = None

    # No unknown collisions: require complete prior package verification before
    # replacing any nonidentical file or retired trigger. Identical files can
    # be retained (except trigger files which must be disarmed during publish).
    source_by_key = {name.casefold(): value for name, value in source.items()}
    package_keys = {name.casefold() for name in _SD_PACKAGE_NAMES | _SD_RETIRED_NAMES}
    conflicts = []
    for key in package_keys & set(entries):
        path = entries[key]
        digest = _sd_hash(path)
        if path.name in old:
            continue
        if key in source_by_key and source_by_key[key] == digest:
            old[path.name] = digest
        else:
            conflicts.append(path)
    if conflicts:
        prior_hashes = _sd_package_hashes(target.root, prior=True)
        for path in conflicts:
            if path.name not in prior_hashes:
                raise ValueError(f"알 수 없는 기존 파일 충돌: {path.name}")
            old[path.name] = prior_hashes[path.name]
    if current.kind == "map" and stock is None and stock_backup is None:
        raise ValueError("확인된 순정 AppUpgrade 또는 백업이 없습니다. 수동 확인이 필요합니다.")

    # Keep byte-identical, exactly named non-trigger files in place. They
    # remain part of both pre-publication and final full hash checks. Only
    # changed/new files need staging space or backup renames.
    trigger_keys = {"appupgrade", "appupgrade.installed", "install_gcs_v1", "install_gcs_v1.done"}
    reused = {name: digest for name, digest in old.items()
              if name.casefold() not in trigger_keys and source.get(name) == digest}
    staged = {name: digest for name, digest in source.items() if name not in reused}
    needs_backup = stock is not None and stock_backup is None
    total = sum(item[2] for item in staged.values())
    if needs_backup:
        total += old[stock.name][2]
    if current.free_bytes < total + _SD_SPACE_MARGIN:
        raise ValueError("SD 카드의 여유 공간이 부족합니다.")
    _sd_write_recheck(target)

    token = uuid.uuid4().hex
    stage = target.root / (".dh_gcs_stage_" + token)
    backup = target.root / (".dh_gcs_backup_" + token)
    moved_old = []
    published = []
    made_backup = False
    root_started = False
    try:
        _sd_hidden_dir(stage)
        for index, (name, digest) in enumerate(staged.items(), 1):
            progress(5 + 60 * index // len(staged), f"SD 임시 복사 검증: {name}")
            _sd_copy_checked(package / name, stage / name, digest, target)

        if needs_backup:
            _sd_copy_checked(stock, stage / "AppUpgrade.stock.bak", old[stock.name], target)
        _sd_write_recheck(target)
        if _sd_root_entries(target.root) != {**entries, stage.name.casefold(): stage}:
            raise ValueError("SD 루트 항목이 변경되었습니다.")
        for name, digest in old.items():
            if _sd_hash(target.root / name) != digest:
                raise ValueError(f"기존 파일이 변경되었습니다: {name}")
        if stock_backup is not None and _sd_hash(stock_backup)[1] != _SD_OEM_APPUPGRADE_SHA256:
            raise ValueError("순정 백업이 변경되었습니다.")

        replaced = {name: digest for name, digest in old.items() if name not in reused}
        if replaced:
            _sd_hidden_dir(backup)
            made_backup = True
        # Disable active patch entry first, then install marker. Rename old
        # replaced files without deletion; verified reused files stay in place.
        order = sorted(replaced, key=lambda name: (0 if name.casefold() == "appupgrade" else
                                              1 if name.casefold() == "install_gcs_v1" else 2, name))
        root_started = True
        if needs_backup:
            _sd_move(stage/"AppUpgrade.stock.bak", target.root/"AppUpgrade.stock.bak", target)
            if _sd_hash(target.root/"AppUpgrade.stock.bak")[1] != _SD_OEM_APPUPGRADE_SHA256:
                raise ValueError("순정 AppUpgrade 백업 검증 실패")
        for name in order:
            _sd_move(target.root/name, backup/name, target)
            moved_old.append(name)
            if _sd_hash(backup/name) != old[name]:
                raise ValueError(f"이전 파일 보존 검증 실패: {name}")

        names = sorted(staged, key=lambda name: (2 if name.casefold() == "appupgrade" else
                                                 1 if name.casefold() == "install_gcs_v1" else 0, name))
        for index, name in enumerate(names, 1):
            progress(65 + 30 * index // len(names), f"SD 패키지 반영: {name}")
            # Recheck every retained payload before arming active AppUpgrade.
            # On failure, rollback leaves retained payloads untouched.
            if name.casefold() == "appupgrade":
                for keep, digest in reused.items():
                    if _sd_hash(target.root/keep) != digest:
                        raise ValueError(f"재사용 파일이 변경되었습니다: {keep}")
            _sd_move(stage/name, target.root/name, target)
            published.append(name)
        _sd_write_recheck(target)
        # Single full verification after all moves: every published and reused
        # file must match its verified source digest before the card is usable.
        for name, digest in source.items():
            if _sd_hash(target.root/name) != digest:
                raise ValueError(f"최종 재검증 실패: {name}")
        _sd_write_recheck(target)
        if current.kind == "map" and _sd_hash(target.root/"AppUpgrade.stock.bak")[1] != _SD_OEM_APPUPGRADE_SHA256:
            raise ValueError("최종 순정 백업 검증 실패")
        _sd_write_recheck(target)
        _sd_check_work_parent(stage, target)
        stage.rmdir()  # Only our now-empty stage; never recursive deletion.
    except Exception as exc:
        # Roll back in reverse publications; restore old trigger(s) last, only
        # when every earlier restoration was successful. Never write to a new card.
        if root_started:
            rollback_ok = True
            # A retained payload may have changed while the card was being
            # written. Never rearm either old trigger on unverified data.
            for name, digest in reused.items():
                try:
                    if _sd_hash(target.root/name) != digest:
                        rollback_ok = False
                except Exception:
                    rollback_ok = False
            for name in reversed(published):
                try:
                    _sd_move(target.root/name, stage/name, target)
                except Exception:
                    rollback_ok = False
            # If the newly published active trigger could not be removed,
            # do not mix old payloads into a still-active new package.
            active_new = any(name.casefold() == "appupgrade" for name in published)
            for name in reversed(moved_old):
                if active_new and not rollback_ok:
                    continue
                if name.casefold() in trigger_keys and not rollback_ok:
                    continue
                try:
                    _sd_move(backup/name, target.root/name, target)
                    if _sd_hash(target.root/name) != old[name]:
                        rollback_ok = False
                except Exception:
                    rollback_ok = False
        raise SDWriteError(exc, stage, backup if made_backup else None) from exc
    progress(100, "SD 복사 및 전체 SHA-256 검증 완료")
    return SDWriteResult(target.root, backup if made_backup else None, len(source))
