"""Safe PC-only packaging workflow for the desktop GUI (no vehicle I/O)."""
from __future__ import annotations

import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

SUPPORTED_VERSION = "DHPE.KOR.SOP.03.057"
FIRMWARE_NAME = "GENESIS_G80_2018_DIS_GCS"
REQUIRED_FILES = ("AppUpgrade", ".lge.upgrade.xml", "BIN/APPNAVI", "HU/images/NP/rootfs.img")
MIN_FREE_BYTES = 1024 ** 3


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
    # A unique staging directory is never a valid SD output. Publish only after
    # the existing builder reports successful payload verification.
    prefix = datetime.now().strftime("DH_GCS_%Y%m%d_%H%M%S")
    staging = Path(tempfile.mkdtemp(prefix=".building_", dir=parent))
    final = parent / (prefix + "_" + uuid.uuid4().hex[:8])
    published = False
    try:
        build(g80_dir=source, out_dir=staging, bridge_dir=None, aa_dpi=dpi, progress_cb=progress)
        if final.exists():
            raise FileExistsError("새 출력 폴더 이름이 충돌했습니다. 다시 시도하세요.")
        staging.rename(final)
        published = True
        return final
    finally:
        if not published:
            # Only remove the unique temporary directory we created ourselves.
            shutil.rmtree(staging, ignore_errors=True)
