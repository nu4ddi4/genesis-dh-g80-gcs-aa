#!/usr/bin/env python3
"""
Cross-platform native SD-card package builder for Genesis DH -> G80 2018 GCS + Android Auto.

Works natively on Windows (no WSL, no Linux tools, no admin/symlink privileges,
no 3.2 GB temporary ext4 image!), macOS, and Linux.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from native_extractor import (  # noqa: E402
    Ext4Inode,
    Ext4Reader,
    LguEncryptedFile,
    PartcloneV1Image,
    derive_lgu_aes_key,
    extract_keystore_from_appupgrade,
)

DETERMINISTIC_MTIME = 1700000000
REQUIRED_G80_FILES = [
    "AppUpgrade",
    ".lge.upgrade.xml",
    "BIN/APPNAVI",
    "HU/images/NP/rootfs.img",
]
ProgressCb = Callable[[int, str], None]


def resource_root() -> Path:
    """Resolve repo root (or PyInstaller bundle dir when frozen as .exe)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def md5_file(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_aa_dpi(value: int | str | None) -> int | None:
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in ("", "0", "default", "stock", "none"):
        return None
    dpi = int(s)
    if not (100 <= dpi <= 260):
        raise ValueError(f"AA DPI must be between 100 and 260 (or 'default'), got: {value}")
    return dpi


def ensure_nsswitch_mdns_bytes(raw: bytes) -> bytes:
    txt = raw.decode("utf-8", errors="replace")
    if "mdns4_minimal" in txt:
        return raw
    out_lines = []
    updated = False
    for ln in txt.splitlines():
        if ln.startswith("hosts:"):
            out_lines.append("hosts:      files mdns4_minimal [NOTFOUND=return] dns")
            updated = True
        else:
            out_lines.append(ln)
    if not updated:
        return raw
    return ("\n".join(out_lines) + "\n").encode("utf-8")


def apply_binary_patch_entry(entry: dict, stock_b: bytes) -> bytes:
    out_name = entry["output_name"]
    if len(stock_b) != entry["stock_size"]:
        raise RuntimeError(f"{out_name}: stock size mismatch ({len(stock_b)} != {entry['stock_size']})")
    got_stock_md5 = md5_bytes(stock_b)
    got_stock_sha = sha256_bytes(stock_b)
    if got_stock_md5 != entry["stock_md5"] or got_stock_sha != entry["stock_sha256"]:
        raise RuntimeError(
            f"{out_name}: stock hash mismatch (got md5={got_stock_md5}, want={entry['stock_md5']})"
        )
    buf = bytearray(stock_b)
    for sp in entry["spans"]:
        off = int(sp["offset"])
        old_b = bytes.fromhex(sp["old"])
        new_b = bytes.fromhex(sp["new"])
        if len(old_b) != len(new_b):
            raise RuntimeError(f"{out_name}: span length mismatch at offset {off}")
        actual = bytes(buf[off : off + len(old_b)])
        if actual != old_b:
            raise RuntimeError(
                f"{out_name}: old bytes mismatch at 0x{off:x} (got {actual.hex()}, want {old_b.hex()})"
            )
        buf[off : off + len(new_b)] = new_b
    res = bytes(buf)
    got_md5 = md5_bytes(res)
    got_sha = sha256_bytes(res)
    if got_md5 != entry["patched_md5"] or got_sha != entry["patched_sha256"]:
        raise RuntimeError(f"{out_name}: patched hash mismatch (got {got_md5}, want {entry['patched_md5']})")
    return res


def apply_asound_rules(raw: bytes, rules: dict) -> bytes:
    txt = raw.decode("utf-8", errors="strict")
    got_stock_md5 = md5_bytes(txt.encode("utf-8"))
    if got_stock_md5 != rules["stock_md5"]:
        raise RuntimeError(f"asound.conf stock MD5 mismatch (got {got_stock_md5}, want {rules['stock_md5']})")
    for r in rules["replacements"]:
        cnt = txt.count(r["old"])
        if cnt != 1:
            raise RuntimeError(f"asound.conf rule matched {cnt} times (expected 1): {r['description']}")
        txt = txt.replace(r["old"], r["new"], 1)
    res = txt.encode("utf-8")
    if md5_bytes(res) != rules["patched_md5"] or sha256_bytes(res) != rules["patched_sha256"]:
        raise RuntimeError(f"{rules['output_name']} hash mismatch (got {md5_bytes(res)})")
    return res


def _add_parent_dirs(entries: dict[str, tuple[str, int, object]], path: str) -> None:
    parts = path.strip("/").split("/")
    for i in range(1, len(parts)):
        parent = "/".join(parts[:i])
        if parent and parent not in entries:
            entries[parent] = ("D", 0o755, None)


def build_tar_from_ext4(
    ext4: Ext4Reader,
    spec: dict,
    tar_path: Path,
    mtime: int,
    log: Callable[[str], None],
    patch_nsswitch: bool = False,
) -> str:
    """Stream deterministic GNU tar directly from Ext4Reader (zero NTFS symlinks needed!)."""
    entries: dict[str, tuple[str, int, object]] = {}

    for f in spec.get("files", []):
        src = f["src"]
        if not ext4.exists(src):
            found_alt = None
            for alt in f.get("alt_src", []):
                if ext4.exists(alt):
                    found_alt = alt
                    break
            if found_alt is None:
                raise RuntimeError(f"Required file not found in rootfs.img: {src}")
            src = found_alt
        inode = ext4.resolve_path(src, follow_final=True)
        if not inode.is_reg:
            raise RuntimeError(f"Expected regular file: {src}")
        dst = f["dst"].strip("/")
        _add_parent_dirs(entries, dst)
        entries[dst] = ("F", inode.perm, inode)

    for d in spec.get("dirs", []):
        src = d["src"]
        dst_parent = d["dst"].strip("/")
        base = posixpath.basename(src.rstrip("/"))
        arc_prefix = f"{dst_parent}/{base}" if dst_parent else base
        _add_parent_dirs(entries, arc_prefix)
        for arc_path, kind, mode, payload in ext4.walk_tree(src, arc_prefix):
            entries[arc_path] = (kind, mode, payload)

    for sym in spec.get("symlinks", []):
        spath = sym["path"].strip("/")
        _add_parent_dirs(entries, spath)
        entries[spath] = ("L", 0o777, sym["target"])

    dedupe = spec.get("dedupe_symlink")
    if dedupe:
        dup_k = dedupe["duplicate"].strip("/")
        can_k = dedupe["canonical"].strip("/")
        if can_k not in entries:
            raise RuntimeError(f"Canonical file missing for dedupe: {can_k}")
        if dup_k in entries:
            dup_kind, _, dup_obj = entries[dup_k]
            can_kind, _, can_obj = entries[can_k]
            if dup_kind == "F" and can_kind == "F":
                assert isinstance(dup_obj, Ext4Inode) and isinstance(can_obj, Ext4Inode)
                dup_b = ext4.read_file_bytes(dup_obj)
                can_b = ext4.read_file_bytes(can_obj)
                if md5_bytes(dup_b) != md5_bytes(can_b):
                    raise RuntimeError(f"Dedupe files differ in MD5: {dup_k} vs {can_k}")
            del entries[dup_k]
            log(f"  Removed duplicate {dup_k} (symlinked on target unit)")

    sorted_keys = sorted(entries.keys())
    with tarfile.open(tar_path, "w", format=tarfile.GNU_FORMAT) as tf:
        for rel in sorted_keys:
            kind, mode, payload = entries[rel]
            ti = tarfile.TarInfo(name=rel)
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "root"
            ti.mtime = mtime
            if kind == "D":
                ti.type = tarfile.DIRTYPE
                ti.mode = mode
                tf.addfile(ti)
            elif kind == "L":
                ti.type = tarfile.SYMTYPE
                ti.mode = 0o777
                ti.linkname = str(payload)
                tf.addfile(ti)
            elif kind == "F":
                assert isinstance(payload, Ext4Inode)
                data = ext4.read_file_bytes(payload)
                if patch_nsswitch and rel == "etc/nsswitch.conf":
                    new_data = ensure_nsswitch_mdns_bytes(data)
                    if new_data != data:
                        log("  Updated etc/nsswitch.conf with mdns4_minimal")
                        data = new_data
                ti.type = tarfile.REGTYPE
                ti.mode = mode
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))

    h = md5_file(tar_path)
    log(f"  {tar_path.name}: {tar_path.stat().st_size / (1024**2):.1f} MB ({len(sorted_keys)} entries), md5={h}")
    return h


def resolve_bridges(root: Path, bridge_dir: Path | None, out_dir: Path, log: Callable[[str], None]) -> tuple[str, str]:
    candidates = []
    if bridge_dir is not None:
        candidates.append(bridge_dir)
    candidates.extend([
        root / "prebuilt",
        root / "src" / "hud_bridge" / "build",
    ])
    for cand in candidates:
        hud = cand / "libaa_hud_bridge.so"
        grd = cand / "libnavi_tbt_guard.so"
        if hud.is_file() and grd.is_file():
            dst_hud = out_dir / "libaa_hud_bridge.so"
            dst_grd = out_dir / "libnavi_tbt_guard.so"
            if hud.resolve() != dst_hud.resolve():
                shutil.copyfile(hud, dst_hud)
            if grd.resolve() != dst_grd.resolve():
                shutil.copyfile(grd, dst_grd)
            if os.name != "nt":
                dst_hud.chmod(0o755)
                dst_grd.chmod(0o755)
            h_md5 = md5_file(dst_hud)
            g_md5 = md5_file(dst_grd)
            log(f"  Using bridges from {cand}")
            log(f"  OK libaa_hud_bridge.so            -> {h_md5}")
            log(f"  OK libnavi_tbt_guard.so           -> {g_md5}")
            return h_md5, g_md5

    # Fallback: compile on Linux if gcc -m32 is available
    build_sh = root / "src" / "hud_bridge" / "build_and_test.sh"
    if os.name != "nt" and build_sh.is_file() and shutil.which("gcc"):
        log("  Compiling open-source HUD/cluster bridges via build_and_test.sh...")
        env = os.environ.copy()
        env["OUT_DIR"] = str(out_dir)
        rc = subprocess.run(["bash", str(build_sh)], env=env)
        if rc.returncode != 0:
            raise RuntimeError(f"build_and_test.sh failed (rc={rc.returncode})")
        return md5_file(out_dir / "libaa_hud_bridge.so"), md5_file(out_dir / "libnavi_tbt_guard.so")

    raise RuntimeError(
        "Could not find libaa_hud_bridge.so and libnavi_tbt_guard.so. "
        "Use the Windows release EXE, or compile bridges on Linux/WSL with src/hud_bridge/build_and_test.sh and pass --bridge-dir or copy into ./prebuilt/."
    )


def render_install_scripts(
    root: Path,
    out_dir: Path,
    md5_map: dict[str, str],
    aa_dpi: int | None,
    log: Callable[[str], None],
) -> None:
    inst_dir = root / "installer"
    for name in ("AppUpgrade", "boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh"):
        raw = (inst_dir / name).read_bytes().replace(b"\r\n", b"\n")
        dst = out_dir / name
        dst.write_bytes(raw)
        if os.name != "nt":
            dst.chmod(0o755)

    inst_txt = (inst_dir / "install_gcs_v1.sh").read_text(encoding="utf-8").replace("\r\n", "\n")
    # boot_hook_v1.sh / post_boot_v1.sh are rendered above, so hash the exact bytes
    # written to the SD card package and inject those MD5s into install_gcs_v1.sh.
    boot_hook_md5 = md5_file(out_dir / "boot_hook_v1.sh")
    post_boot_md5 = md5_file(out_dir / "post_boot_v1.sh")
    replacements = {
        "MD5_BOOT_HOOK_SH": boot_hook_md5,
        "MD5_POST_BOOT_SH": post_boot_md5,
        "MD5_RECOVERY_GUARD_SH": md5_file(out_dir / "recovery_guard_v1.sh"),
        "MD5_APPUPGRADE_SH": md5_file(out_dir / "AppUpgrade"),
        "MD5_G80_OVERLAY_TAR": md5_map["g80_overlay.tar"],
        "MD5_G80_PATCH_V3_TAR": md5_map["g80_patch_v3.tar"],
        "MD5_G80_MANUAL_TAR": md5_map["g80_manual_v16.tar"],
        "MD5_AA_HUD_BRIDGE_SO": md5_map["libaa_hud_bridge.so"],
        "MD5_NAVI_TBT_GUARD_SO": md5_map["libnavi_tbt_guard.so"],
    }
    for var, val in replacements.items():
        pat = re.compile(rf'^{var}="[0-9a-f]{{32}}"$', re.MULTILINE)
        inst_txt, count = pat.subn(f'{var}="{val}"', inst_txt)
        if count != 1:
            raise RuntimeError(f"Expected 1 occurrence of {var} in install_gcs_v1.sh, found {count}")

    out_inst = out_dir / "install_gcs_v1.sh"
    out_inst.write_bytes(inst_txt.encode("utf-8"))
    if os.name != "nt":
        out_inst.chmod(0o755)

    (out_dir / "INSTALL_GCS_V1").write_bytes(b"INSTALL_V1\n")

    dpi_note = (
        f"Current AA DPI setting: {aa_dpi} (saved in AA_DPI.txt)\n"
        if aa_dpi is not None
        else "Current AA DPI setting: Patch default (190; OEM stock is 240)\n"
    )
    (out_dir / "HOW_TO_INSTALL.txt").write_text(
        "Genesis DH (DIS 2.0) -> G80 2018 GCS + Android Auto (v1.2.3)\n"
        "=============================================================\n"
        + dpi_note
        + "\n"
        "1. Copy ALL files in this folder to the root of your Genesis DH SD card.\n"
        "   (Keep your existing map data & stock BIN/APPNAVI/LIB intact!)\n"
        "   Before copying, preserve any original OEM AppUpgrade as AppUpgrade.stock.bak; never overwrite a backup.\n"
        "   MAP/DATA cards retire verified patch triggers on success. KEEP_INSTALLER opts out.\n"
        "   * All Genesis DH map versions are supported automatically.\n"
        "   * If upgrading from v1.0-v1.2.2, place an empty file named\n"
        "     DISABLE_GCS on the SD card root and reboot once first.\n"
        "     (Recovery development build: always stage from stock.)\n"
        "2. Insert the SD card and press:\n"
        "   [Settings -> General -> SW Info/Update -> Update]\n"
        "3. Wait for verified staging; restart manually while parked. Remove DISABLE_GCS only after checking the result.\n"
        "\n"
        "Change Android Auto DPI anytime (no reinstall needed):\n"
        "  Edit AA_DPI.txt on SD card root to a number between 100 and 260\n"
        "  (patch default: 190, OEM stock: 240, wide Coolwalk: 160).\n"
        "\n"
        "Emergency recovery (empty file on SD card root):\n"
        "  - DISABLE_GCS   : Temporarily boot pure stock DH (persistent until removed)\n"
        "  - DISABLE_GCS_ONCE : Boot pure stock once; marker consumed automatically\n"
        "  - UNINSTALL_GCS : Restore factory startup; keep recovery evidence\n"
        "  - GCS_DIAG      : Save cold-boot diagnostic snapshot to proj_logs/\n",
        encoding="utf-8",
        newline="\n",
    )

    dpi_path = out_dir / "AA_DPI.txt"
    if aa_dpi is not None:
        dpi_path.write_bytes(f"{aa_dpi}\n".encode("ascii"))
        log(f"  OK AA_DPI.txt             ({aa_dpi} dpi)")
    elif dpi_path.exists():
        dpi_path.unlink()

    for name in ("AppUpgrade", "install_gcs_v1.sh", "boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh"):
        p = out_dir / name
        raw = p.read_bytes()
        if b"\r" in raw or raw.startswith(b"\xef\xbb\xbf"):
            raise RuntimeError(f"Line ending / BOM check failed on {p}")
        if shutil.which("dash"):
            rc = subprocess.run(["dash", "-n", str(p)], capture_output=True, text=True)
            if rc.returncode != 0:
                raise RuntimeError(f"dash -n failed on {p}: {rc.stderr}")
    log("  OK All 5 installer scripts verified (LF, no BOM)")


def self_verify_20_payloads(out_dir: Path, log: Callable[[str], None]) -> None:
    text = (out_dir / "install_gcs_v1.sh").read_text(encoding="utf-8")
    vars_map = {
        m.group(1): m.group(2)
        for m in re.finditer(r'^([A-Z0-9_]+)="([0-9a-f]{32})"$', text, re.MULTILINE)
    }
    checks = []
    for m in re.finditer(r'verify_md5\s+"\$OUTBASE/([^"]+)"\s+"([^"]+)"', text):
        fname = m.group(1)
        want = m.group(2)
        if want.startswith("$"):
            want = vars_map[want[1:]]
        checks.append((fname, want))
    if len(checks) != 23:
        raise RuntimeError(f"Expected 23 verify_md5 entries, found {len(checks)}")

    bad = 0
    for idx, (fname, want) in enumerate(checks, 1):
        p = out_dir / fname
        if not p.is_file():
            log(f"  [{idx:2d}/23] MISSING {fname}")
            bad += 1
            continue
        got = md5_file(p)
        ok = got == want
        if not ok:
            bad += 1
        log(f"  [{idx:2d}/23] {'PASS' if ok else 'FAIL'} {fname:32s} {got}")
    if bad != 0:
        raise RuntimeError(f"Payload verification failed: {bad}/23 mismatches")


def run_build(
    g80_dir: Path,
    out_dir: Path,
    bridge_dir: Path | None = None,
    aa_dpi: int | None = None,
    progress_cb: ProgressCb | None = None,
) -> None:
    def report(pct: int, msg: str) -> None:
        if progress_cb is not None:
            progress_cb(pct, msg)
        else:
            print(msg, flush=True)

    aa_dpi = validate_aa_dpi(aa_dpi)
    g80_dir = g80_dir.resolve()
    out_dir = out_dir.resolve()
    root = resource_root()

    report(2, f"[1/6] Checking G80 2018 firmware directory: {g80_dir}")
    if not g80_dir.is_dir():
        raise RuntimeError(f"Firmware directory does not exist: {g80_dir}")
    for rel in REQUIRED_G80_FILES:
        if not (g80_dir / rel).is_file():
            raise RuntimeError(f"Missing required firmware file: {g80_dir / rel}")

    patch_manifest = json.loads((root / "patches" / "binary_patches.json").read_text(encoding="utf-8"))
    asound_rules = json.loads((root / "patches" / "asound_patch.json").read_text(encoding="utf-8"))
    tar_manifests = json.loads((root / "patches" / "tar_manifests.json").read_text(encoding="utf-8"))

    out_dir.mkdir(parents=True, exist_ok=True)

    report(8, "[2/6] Extracting keystore & opening encrypted rootfs.img (zero temp image)...")
    ks_meta = patch_manifest["keystore"]
    ks_bytes = extract_keystore_from_appupgrade(
        g80_dir / "AppUpgrade", int(ks_meta["size"]), ks_meta["md5"]
    )
    aes_key = derive_lgu_aes_key(ks_bytes)
    report(12, f"  OK derived AES-128 key from {ks_meta['resource_name']} (md5={ks_meta['md5']})")

    with LguEncryptedFile(g80_dir / "HU" / "images" / "NP" / "rootfs.img", aes_key) as enc:
        ptc = PartcloneV1Image(enc)
        ext4 = Ext4Reader(ptc)
        report(
            18,
            f"  OK Partclone v{ptc.version} / Ext4 ({ext4.blocks_count} blocks, {ptc.used_blocks} used, bs={ext4.block_size})",
        )

        # Step 3: Patch all 13 ELF binaries + asound.conf + copy upgrade XML
        report(22, "[3/6] Applying declarative binary & ALSA patches (15/15 MD5 check)...")
        for i, entry in enumerate(patch_manifest["patches"], 1):
            if entry["source_type"] == "rootfs":
                stock_b = ext4.read_path_bytes(entry["source_path"])
            elif entry["source_type"] == "update_dir":
                stock_b = (g80_dir / entry["source_path"]).read_bytes()
            else:
                raise RuntimeError(f"Unknown source_type: {entry['source_type']}")
            patched = apply_binary_patch_entry(entry, stock_b)
            dst = out_dir / entry["output_name"]
            dst.write_bytes(patched)
            if os.name != "nt":
                dst.chmod(0o755)
            report(22 + int(i * 18 / len(patch_manifest["patches"])), f"  OK {entry['output_name']:30s} -> {entry['patched_md5']}")

        asound_stock = ext4.read_path_bytes(asound_rules["source_path"])
        asound_patched = apply_asound_rules(asound_stock, asound_rules)
        dst_asound = out_dir / asound_rules["output_name"]
        dst_asound.write_bytes(asound_patched)
        report(42, f"  OK {asound_rules['output_name']:30s} -> {asound_rules['patched_md5']}")

        xml_meta = patch_manifest["upgrade_xml"]
        xml_data = (g80_dir / xml_meta["source_path"]).read_bytes()
        if md5_bytes(xml_data) != xml_meta["md5"]:
            raise RuntimeError(f"{xml_meta['output_name']} MD5 mismatch")
        (out_dir / xml_meta["output_name"]).write_bytes(xml_data)
        report(44, f"  OK {xml_meta['output_name']:30s} -> {xml_meta['md5']}")

        # Step 4: Bridges
        report(46, "[4/6] Staging open-source HUD/cluster bridges...")
        hud_md5, guard_md5 = resolve_bridges(root, bridge_dir, out_dir, lambda m: report(48, m))

        # Step 5: Stream-build deterministic tarballs directly from Ext4Reader
        mtime = int(tar_manifests.get("deterministic_mtime", DETERMINISTIC_MTIME))
        report(52, "[5/6] Streaming g80_overlay.tar directly from rootfs.img...")
        ov_md5 = build_tar_from_ext4(
            ext4,
            tar_manifests["g80_overlay.tar"],
            out_dir / "g80_overlay.tar",
            mtime,
            lambda m: report(74, m),
            patch_nsswitch=True,
        )
        report(78, "  Streaming g80_patch_v3.tar...")
        v3_md5 = build_tar_from_ext4(
            ext4,
            tar_manifests["g80_patch_v3.tar"],
            out_dir / "g80_patch_v3.tar",
            mtime,
            lambda m: report(82, m),
        )
        report(84, "  Streaming g80_manual_v16.tar...")
        man_md5 = build_tar_from_ext4(
            ext4,
            tar_manifests["g80_manual_v16.tar"],
            out_dir / "g80_manual_v16.tar",
            mtime,
            lambda m: report(90, m),
        )

    md5_map = {
        "g80_overlay.tar": ov_md5,
        "g80_patch_v3.tar": v3_md5,
        "g80_manual_v16.tar": man_md5,
        "libaa_hud_bridge.so": hud_md5,
        "libnavi_tbt_guard.so": guard_md5,
    }
    report(92, "[6/6] Rendering installer scripts & verifying all 23 payload MD5s...")
    render_install_scripts(root, out_dir, md5_map, aa_dpi, lambda m: report(94, m))
    self_verify_20_payloads(out_dir, lambda m: report(98, m))
    report(100, f"SUCCESS! Ready to copy all files in '{out_dir}' to your DH SD card root.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Native cross-platform SD-card builder for Genesis DH -> G80 2018 GCS + AA (no WSL required)."
    )
    parser.add_argument("--g80-dir", required=True, type=Path, help="Path to GENESIS_G80_2018_DIS_GCS folder")
    parser.add_argument("--output-dir", type=Path, default=Path("./sd_output"), help="Output folder")
    parser.add_argument("--bridge-dir", type=Path, default=None, help="Directory with libaa_hud_bridge.so & libnavi_tbt_guard.so")
    parser.add_argument("--aa-dpi", default=None, help="Android Auto DPI (100-260, or 'default' for patch default 190; use 240 for OEM stock)")
    args = parser.parse_args()

    try:
        dpi = validate_aa_dpi(args.aa_dpi)
        run_build(args.g80_dir, args.output_dir, args.bridge_dir, dpi)
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
