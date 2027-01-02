#!/usr/bin/env python3
"""
1-Click PC SD-Card Package Builder for Genesis DH -> G80 2018 GCS + Android Auto.

Zero copyrighted OEM binaries or keys are bundled with this repository.
Users provide their own official Hyundai Navigation Updater download of:
  GENESIS_G80_2018_DIS_GCS (DHPE.KOR.SOP.03.057)

This script extracts the decryption tool and keystore directly from the user's
own firmware download, decrypts rootfs.img into a temporary ext4 image, extracts
only the required files, applies declarative binary/ALSA patches, compiles and
tests the open-source HUD/cluster bridges, packs deterministic tarballs, renders
installer scripts, and verifies all 23 payload MD5 checksums.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
from pathlib import Path

REQUIRED_TOOLS = ["partclone.extfs", "debugfs", "gcc", "tar", "dash", "sh", "file", "readelf"]
REQUIRED_G80_FILES = [
    "essentials",
    "AppUpgrade",
    ".lge.upgrade.xml",
    "BIN/APPNAVI",
    "HU/images/NP/rootfs.img",
]
DETERMINISTIC_MTIME = 1700000000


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


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def preflight_check(g80_dir: Path, skip_tests: bool) -> None:
    print("[Preflight] Checking required tools...")
    missing = [t for t in REQUIRED_TOOLS if shutil.which(t) is None]
    if missing:
        print(f"ERROR: Missing required tools: {', '.join(missing)}")
        print("Install on Ubuntu / WSL2:")
        print("  sudo apt update && sudo apt install -y partclone e2fsprogs gcc-multilib libc6-i386 dash file binutils")
        if not skip_tests:
            print("  (Optional for real D-Bus tests: sudo apt install -y libdbus-1-3:i386)")
        sys.exit(1)

    # Verify gcc -m32 works
    rc = subprocess.run(
        ["gcc", "-m32", "-x", "c", "-", "-o", "/dev/null"],
        input=b"int _start(void){return 0;}\n",
        capture_output=True,
    )
    if rc.returncode != 0:
        # Try nostdlib probe so we only test 32-bit compiler support
        rc = subprocess.run(
            ["gcc", "-m32", "-nostdlib", "-x", "c", "-", "-o", "/dev/null"],
            input=b"void _start(void){}\n",
            capture_output=True,
        )
        if rc.returncode != 0:
            print("ERROR: gcc -m32 (32-bit i386 multilib toolchain) is not working.")
            print("Install on Ubuntu / WSL2:")
            print("  sudo apt install -y gcc-multilib libc6-i386")
            print(rc.stderr.decode(errors="replace"))
            sys.exit(1)

    print(f"[Preflight] Checking G80 2018 firmware directory: {g80_dir}")
    if not g80_dir.is_dir():
        print(f"ERROR: Firmware directory does not exist: {g80_dir}")
        sys.exit(1)
    for rel in REQUIRED_G80_FILES:
        p = g80_dir / rel
        if not p.is_file():
            print(f"ERROR: Missing required firmware file: {p}")
            print("Download official GENESIS_G80_2018_DIS_GCS via Hyundai Navigation Updater.")
            sys.exit(1)
    print("[Preflight] OK")


def extract_decryptor_and_keystore(g80_dir: Path, work_dir: Path, ks_meta: dict) -> tuple[Path, Path]:
    print("\n[Step A] Extracting DecryptToPIPE & keystore from user's G80 2018 firmware...")
    dec_pipe = work_dir / "DecryptToPIPE"
    with tarfile.open(g80_dir / "essentials", "r:*") as tf:
        target_member = None
        for m in tf.getmembers():
            if m.name.endswith("/DecryptToPIPE") or m.name == "DecryptToPIPE":
                target_member = m
                break
        if target_member is None:
            raise RuntimeError("Could not find DecryptToPIPE inside essentials archive.")
        with tf.extractfile(target_member) as src, dec_pipe.open("wb") as dst:
            shutil.copyfileobj(src, dst)
    dec_pipe.chmod(0o755)
    print(f"  Extracted DecryptToPIPE ({dec_pipe.stat().st_size} bytes)")

    # Extract embedded Qt RCC resource :decrypt/genesis.keystore from AppUpgrade
    appupgrade_data = (g80_dir / "AppUpgrade").read_bytes()
    ks_size = int(ks_meta["size"])
    ks_want_md5 = ks_meta["md5"].lower()
    size_prefix = struct.pack(">I", ks_size)

    keystore_bytes = None
    search_pos = 0
    while True:
        idx = appupgrade_data.find(size_prefix, search_pos)
        if idx < 0:
            break
        start = idx + 4
        if start + ks_size <= len(appupgrade_data):
            cand = appupgrade_data[start : start + ks_size]
            if md5_bytes(cand) == ks_want_md5:
                keystore_bytes = cand
                print(f"  Extracted {ks_meta['resource_name']} at offset 0x{start:x} (md5={ks_want_md5})")
                break
        search_pos = idx + 1

    if keystore_bytes is None:
        raise RuntimeError(
            f"Could not locate {ks_meta['resource_name']} ({ks_size} bytes, md5={ks_want_md5}) in AppUpgrade. "
            "Verify that --g80-dir points to official GENESIS_G80_2018_DIS_GCS."
        )

    keystore_path = work_dir / "genesis.keystore"
    keystore_path.write_bytes(keystore_bytes)
    return dec_pipe, keystore_path


def decrypt_rootfs_to_ext4(dec_pipe: Path, keystore: Path, rootfs_img: Path, ext4_out: Path) -> None:
    if ext4_out.exists():
        ext4_out.unlink()

    # DecryptToPIPE performs small reads; staging rootfs.img off WSL /mnt/* (9p)
    # onto local ext4 speeds up decryption by ~15-20x (~1.5 min vs ~30 min).
    local_img_copy = None
    src_img = rootfs_img
    if str(rootfs_img).startswith("/mnt/"):
        local_img_copy = ext4_out.parent / "rootfs_local_copy.img"
        print(f"\n[Step A] Staging {rootfs_img.name} onto fast local filesystem for decryption...")
        shutil.copyfile(rootfs_img, local_img_copy)
        src_img = local_img_copy

    print(f"\n[Step A] Stream-decrypting {src_img.name} -> {ext4_out.name} (this takes ~1-3 minutes)...")
    pc_log = ext4_out.parent / "partclone.log"
    dec_cmd = [str(dec_pipe), "-d", str(keystore), str(src_img), "0"]
    pc_cmd = [
        "partclone.extfs", "-r", "-s", "-", "-O", str(ext4_out),
        "-W", "-F", "-L", str(pc_log),
    ]

    try:
        p_dec = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p_dec.stdout is not None
        p_pc = subprocess.Popen(pc_cmd, stdin=p_dec.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p_dec.stdout.close()  # Allow p_dec to receive SIGPIPE if p_pc exits

        pc_out, pc_err = p_pc.communicate()
        dec_err = p_dec.stderr.read() if p_dec.stderr else b""
        dec_rc = p_dec.wait()

        if p_pc.returncode != 0 or not ext4_out.is_file() or ext4_out.stat().st_size == 0:
            log_tail = pc_log.read_text(errors="replace")[-1000:] if pc_log.is_file() else ""
            raise RuntimeError(
                f"partclone.extfs failed (rc={p_pc.returncode}, dec_rc={dec_rc}).\n"
                f"partclone stdout: {pc_out.decode(errors='replace')}\n"
                f"partclone stderr: {pc_err.decode(errors='replace')}\n"
                f"partclone log: {log_tail}\n"
                f"decrypt stderr: {dec_err.decode(errors='replace')}"
            )
        if dec_rc != 0:
            raise RuntimeError(
                f"DecryptToPIPE failed (rc={dec_rc}). On 64-bit Linux ensure libc6-i386 is installed.\n"
                f"stderr: {dec_err.decode(errors='replace')}"
            )
    finally:
        if local_img_copy is not None and local_img_copy.exists():
            local_img_copy.unlink()
    print(f"  Restored ext4 image: {ext4_out} ({ext4_out.stat().st_size / (1024**3):.2f} GB)")


def debugfs_exists(ext4_path: Path, fs_path: str) -> bool:
    rc = subprocess.run(
        ["debugfs", "-R", f"stat {fs_path}", str(ext4_path)],
        capture_output=True,
        text=True,
    )
    return rc.returncode == 0 and "Inode:" in rc.stdout


def run_debugfs_cmds(ext4_path: Path, cmds: list[str], work_dir: Path, tag: str) -> None:
    cmd_file = work_dir / f"debugfs_{tag}.cmd"
    cmd_file.write_text("\n".join(cmds) + "\n", encoding="utf-8")
    rc = subprocess.run(
        ["debugfs", "-f", str(cmd_file), str(ext4_path)],
        capture_output=True,
        text=True,
    )
    if rc.returncode != 0:
        raise RuntimeError(f"debugfs ({tag}) failed (rc={rc.returncode}):\n{rc.stderr}")
    # Check for explicit fatal errors in stderr
    err_lines = [
        ln for ln in rc.stderr.splitlines()
        if "File not found" in ln or "Permission denied" in ln or "No such file" in ln
    ]
    if err_lines:
        print(f"  [debugfs {tag} warnings]: {len(err_lines)} lines")
        for ln in err_lines[:10]:
            print(f"    {ln}")


def extract_tar_stage(ext4_path: Path, spec: dict, stage_dir: Path, work_dir: Path, tag: str) -> None:
    if stage_dir.exists():
        shutil.rmtree(stage_dir)
    stage_dir.mkdir(parents=True, exist_ok=True)

    cmds: list[str] = []
    for f in spec.get("files", []):
        src = f["src"]
        if not debugfs_exists(ext4_path, src):
            found_alt = None
            for alt in f.get("alt_src", []):
                if debugfs_exists(ext4_path, alt):
                    found_alt = alt
                    break
            if found_alt is None:
                raise RuntimeError(f"Required file not found in rootfs.ext4: {src}")
            src = found_alt
        dst = stage_dir / f["dst"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        cmds.append(f"dump {src} {dst}")

    for d in spec.get("dirs", []):
        src = d["src"]
        dst_parent = stage_dir / d["dst"]
        dst_parent.mkdir(parents=True, exist_ok=True)
        if not debugfs_exists(ext4_path, src):
            raise RuntimeError(f"Required directory not found in rootfs.ext4: {src}")
        cmds.append(f"rdump {src} {dst_parent}")

    run_debugfs_cmds(ext4_path, cmds, work_dir, tag)

    # Verify every single dumped file exists and is non-empty
    for f in spec.get("files", []):
        dst = stage_dir / f["dst"]
        if not dst.is_file():
            raise RuntimeError(f"Failed to extract {f['src']} -> {dst}")

    # Apply explicit symlinks (e.g., extra_libs SONAME links)
    for sym in spec.get("symlinks", []):
        link_path = stage_dir / sym["path"]
        link_path.parent.mkdir(parents=True, exist_ok=True)
        if link_path.exists() or link_path.is_symlink():
            link_path.unlink()
        os.symlink(sym["target"], link_path)

    # Optional duplicate PDF removal (symlinked at install time on target unit)
    dedupe = spec.get("dedupe_symlink")
    if dedupe:
        dup_p = stage_dir / dedupe["duplicate"]
        can_p = stage_dir / dedupe["canonical"]
        if not can_p.is_file():
            raise RuntimeError(f"Canonical file missing for dedupe: {can_p}")
        if dup_p.is_file() or dup_p.is_symlink():
            if dup_p.is_file() and md5_file(dup_p) != md5_file(can_p):
                raise RuntimeError(f"Dedupe files differ in MD5: {dup_p} vs {can_p}")
            dup_p.unlink()
            print(f"  Removed duplicate {dedupe['duplicate']} (identical to canonical PDF; symlinked on target)")


def ensure_nsswitch_mdns(nsswitch_path: Path) -> None:
    if not nsswitch_path.is_file():
        return
    text = nsswitch_path.read_text(encoding="utf-8", errors="replace")
    if "mdns4_minimal" in text:
        return
    lines = text.splitlines()
    out_lines = []
    updated = False
    for ln in lines:
        if ln.startswith("hosts:"):
            out_lines.append("hosts:      files mdns4_minimal [NOTFOUND=return] dns")
            updated = True
        else:
            out_lines.append(ln)
    if updated:
        nsswitch_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
        print("  Updated etc/nsswitch.conf with mdns4_minimal for CarPlay/mDNS")


def apply_binary_patches(
    ext4_path: Path,
    g80_dir: Path,
    patch_manifest: dict,
    out_dir: Path,
    work_dir: Path,
) -> list[tuple[str, str]]:
    print("\n[Step C] Applying declarative binary patches & verifying bit-exact MD5s...")
    raw_dir = work_dir / "patch_inputs"
    raw_dir.mkdir(parents=True, exist_ok=True)

    # Batch-extract all rootfs patch inputs in a single debugfs pass
    cmds = []
    for entry in patch_manifest["patches"]:
        if entry["source_type"] == "rootfs":
            dst = raw_dir / entry["output_name"]
            cmds.append(f"dump {entry['source_path']} {dst}")
    if cmds:
        run_debugfs_cmds(ext4_path, cmds, work_dir, "patch_inputs")

    verified = []
    for entry in patch_manifest["patches"]:
        out_name = entry["output_name"]
        if entry["source_type"] == "rootfs":
            src_path = raw_dir / out_name
        elif entry["source_type"] == "update_dir":
            src_path = g80_dir / entry["source_path"]
        else:
            raise RuntimeError(f"Unknown source_type: {entry['source_type']}")

        if not src_path.is_file():
            raise RuntimeError(f"Missing stock input for {out_name}: {src_path}")

        buf = bytearray(src_path.read_bytes())
        if len(buf) != entry["stock_size"]:
            raise RuntimeError(f"{out_name}: stock size mismatch ({len(buf)} != {entry['stock_size']})")
        got_stock_md5 = md5_bytes(buf)
        got_stock_sha = sha256_bytes(buf)
        if got_stock_md5 != entry["stock_md5"] or got_stock_sha != entry["stock_sha256"]:
            raise RuntimeError(
                f"{out_name}: stock hash mismatch! got md5={got_stock_md5}, want={entry['stock_md5']}"
            )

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

        got_md5 = md5_bytes(buf)
        got_sha = sha256_bytes(buf)
        if got_md5 != entry["patched_md5"] or got_sha != entry["patched_sha256"]:
            raise RuntimeError(
                f"{out_name}: patched hash mismatch! got md5={got_md5}, want={entry['patched_md5']}"
            )

        out_path = out_dir / out_name
        out_path.write_bytes(buf)
        out_path.chmod(0o755)
        verified.append((out_name, got_md5))
        print(f"  OK {out_name:30s} -> {got_md5}")

    return verified


def apply_asound_patch(stock_asound: Path, asound_rules: dict, out_dir: Path) -> str:
    txt = stock_asound.read_text(encoding="utf-8", errors="strict")
    got_stock_md5 = md5_bytes(txt.encode("utf-8"))
    if got_stock_md5 != asound_rules["stock_md5"]:
        raise RuntimeError(
            f"asound.conf stock MD5 mismatch (got {got_stock_md5}, want {asound_rules['stock_md5']})"
        )
    for r in asound_rules["replacements"]:
        cnt = txt.count(r["old"])
        if cnt != 1:
            raise RuntimeError(f"asound.conf rule matched {cnt} times (expected 1): {r['description']}")
        txt = txt.replace(r["old"], r["new"], 1)

    raw = txt.encode("utf-8")
    got_md5 = md5_bytes(raw)
    got_sha = sha256_bytes(raw)
    if got_md5 != asound_rules["patched_md5"] or got_sha != asound_rules["patched_sha256"]:
        raise RuntimeError(f"{asound_rules['output_name']} hash mismatch (got {got_md5}, want {asound_rules['patched_md5']})")

    out_path = out_dir / asound_rules["output_name"]
    out_path.write_bytes(raw)
    out_path.chmod(0o644)
    print(f"  OK {asound_rules['output_name']:30s} -> {got_md5}")
    return got_md5


def copy_upgrade_xml(g80_dir: Path, xml_meta: dict, out_dir: Path) -> str:
    src = g80_dir / xml_meta["source_path"]
    data = src.read_bytes()
    got_md5 = md5_bytes(data)
    if got_md5 != xml_meta["md5"]:
        raise RuntimeError(f"{xml_meta['output_name']} MD5 mismatch (got {got_md5}, want {xml_meta['md5']})")
    dst = out_dir / xml_meta["output_name"]
    dst.write_bytes(data)
    dst.chmod(0o644)
    print(f"  OK {xml_meta['output_name']:30s} -> {got_md5}")
    return got_md5


def build_hud_bridges(repo_root: Path, out_dir: Path, skip_tests: bool) -> tuple[str, str]:
    print("\n[Step D] Building & testing open-source HUD/cluster bridges...")
    bridge_script = repo_root / "src" / "hud_bridge" / "build_and_test.sh"
    env = os.environ.copy()
    env["OUT_DIR"] = str(out_dir)
    env["SKIP_TESTS"] = "1" if skip_tests else "0"
    rc = subprocess.run(["bash", str(bridge_script)], env=env)
    if rc.returncode != 0:
        raise RuntimeError(f"build_and_test.sh failed with exit code {rc.returncode}")

    hud_so = out_dir / "libaa_hud_bridge.so"
    guard_so = out_dir / "libnavi_tbt_guard.so"
    hud_md5 = md5_file(hud_so)
    guard_md5 = md5_file(guard_so)
    print(f"  OK libaa_hud_bridge.so            -> {hud_md5}")
    print(f"  OK libnavi_tbt_guard.so           -> {guard_md5}")
    return hud_md5, guard_md5


def create_deterministic_tar(stage_dir: Path, tar_path: Path, mtime: int = DETERMINISTIC_MTIME) -> str:
    print(f"  Packing deterministic tar: {tar_path.name} ...")
    entries: list[Path] = []
    for root, dirs, files in os.walk(stage_dir):
        root_p = Path(root)
        dirs.sort()
        files.sort()
        if root_p != stage_dir:
            entries.append(root_p)
        for name in files:
            entries.append(root_p / name)
        # Note: directory symlinks appear in dirs; capture them too
        for name in list(dirs):
            dp = root_p / name
            if dp.is_symlink():
                entries.append(dp)
                dirs.remove(name)

    entries.sort(key=lambda p: p.relative_to(stage_dir).as_posix())

    with tarfile.open(tar_path, "w", format=tarfile.GNU_FORMAT) as tf:
        for p in entries:
            rel = p.relative_to(stage_dir).as_posix()
            st = os.lstat(p)
            ti = tarfile.TarInfo(name=rel)
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "root"
            ti.mtime = mtime
            if stat.S_ISLNK(st.st_mode):
                ti.type = tarfile.SYMTYPE
                ti.linkname = os.readlink(p)
                ti.mode = 0o777
                tf.addfile(ti)
            elif stat.S_ISDIR(st.st_mode):
                ti.type = tarfile.DIRTYPE
                ti.mode = stat.S_IMODE(st.st_mode)
                tf.addfile(ti)
            elif stat.S_ISREG(st.st_mode):
                ti.type = tarfile.REGTYPE
                ti.mode = stat.S_IMODE(st.st_mode)
                ti.size = st.st_size
                with p.open("rb") as f:
                    tf.addfile(ti, f)
            else:
                continue

    h = md5_file(tar_path)
    print(f"    {tar_path.name}: {tar_path.stat().st_size / (1024**2):.1f} MB, md5={h}")
    return h


def render_install_scripts(
    repo_root: Path,
    out_dir: Path,
    md5_map: dict[str, str],
    aa_dpi: int | None = None,
) -> None:
    print("\n[Step E] Rendering installer scripts & validating shell hygiene...")
    inst_dir = repo_root / "installer"
    for name in ("AppUpgrade", "boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh"):
        src = inst_dir / name
        raw = src.read_bytes().replace(b"\r\n", b"\n")
        dst = out_dir / name
        dst.write_bytes(raw)
        dst.chmod(0o755)

    # Render install_gcs_v1.sh updating ONLY the 9 build-specific MD5 variables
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
            raise RuntimeError(f"Expected exactly 1 occurrence of {var} in install_gcs_v1.sh (found {count})")

    out_inst = out_dir / "install_gcs_v1.sh"
    out_inst.write_bytes(inst_txt.encode("utf-8"))
    out_inst.chmod(0o755)

    # Marker file & short user guide
    (out_dir / "INSTALL_GCS_V1").write_bytes(b"INSTALL_V1\n")
    dpi_path = out_dir / "AA_DPI.txt"
    if aa_dpi is not None:
        dpi_path.write_bytes(f"{aa_dpi}\n".encode("ascii"))
        print(f"  OK AA_DPI.txt             ({aa_dpi} dpi)")
    elif dpi_path.exists():
        dpi_path.unlink()
    (out_dir / "HOW_TO_INSTALL.txt").write_text(
        "Genesis DH (DIS 2.0) -> G80 2018 GCS + Android Auto (v1.2.3)\n"
        "=============================================================\n"
        "1. Copy ALL files in this folder to the root of your Genesis DH SD card\n"
        "   (Keep your existing map data & stock BIN/APPNAVI/LIB intact!).\n"
        "   Before copying, preserve any original OEM AppUpgrade as AppUpgrade.stock.bak; never overwrite a backup.\n"
        "   MAP/DATA cards retire verified patch triggers on success. KEEP_INSTALLER opts out.\n"
        "   * All Genesis DH map versions are supported automatically.\n"
        "   * If upgrading from v1.0-v1.2.2, also create an empty file named\n"
        "     DISABLE_GCS on the SD card root and reboot once first.\n"
        "     (Updates are staged from stock; the overlay must not be active while staging.)\n"
        "2. Insert the SD card and press:\n"
        "   [Settings -> General -> SW Info/Update -> Update]\n"
        "3. Wait for verified staging; restart manually while parked. Remove DISABLE_GCS only after checking the result.\n"
        "\n"
        "Emergency recovery (empty file on SD card root):\n"
        "  - DISABLE_GCS   : Temporarily boot pure stock DH (persistent until removed)\n"
        "  - DISABLE_GCS_ONCE : Boot pure stock once; marker consumed automatically\n"
        "  - UNINSTALL_GCS : Restore factory startup; keep recovery evidence\n"
        "  - GCS_DIAG      : Save cold-boot diagnostic snapshot to proj_logs/\n",
        encoding="utf-8",
        newline="\n",
    )

    # Verify LF, no BOM, sh -n, dash -n on ALL 5 shell scripts
    for name in ("AppUpgrade", "install_gcs_v1.sh", "boot_hook_v1.sh", "post_boot_v1.sh", "recovery_guard_v1.sh"):
        p = out_dir / name
        raw = p.read_bytes()
        if b"\r" in raw:
            raise RuntimeError(f"CR byte detected in {p}")
        if raw.startswith(b"\xef\xbb\xbf"):
            raise RuntimeError(f"UTF-8 BOM detected in {p}")
        for sh in ("sh", "dash"):
            rc = subprocess.run([sh, "-n", str(p)], capture_output=True, text=True)
            if rc.returncode != 0:
                raise RuntimeError(f"{sh} -n failed on {p}:\n{rc.stderr}")
        print(f"  OK {name:22s} (CR=0, BOM=False, sh -n & dash -n PASS)")


def self_verify_20_payloads(out_dir: Path) -> None:
    print("\n[Verify] Parsing rendered install_gcs_v1.sh and checking all 23 payload MD5s...")
    text = (out_dir / "install_gcs_v1.sh").read_text(encoding="utf-8")
    vars_map: dict[str, str] = {}
    for m in re.finditer(r'^([A-Z0-9_]+)="([0-9a-f]{32})"$', text, re.MULTILINE):
        vars_map[m.group(1)] = m.group(2)

    checks: list[tuple[str, str]] = []
    for m in re.finditer(r'verify_md5\s+"\$OUTBASE/([^"]+)"\s+"([^"]+)"', text):
        fname = m.group(1)
        want = m.group(2)
        if want.startswith("$"):
            want = vars_map[want[1:]]
        checks.append((fname, want))

    if len(checks) != 23:
        raise RuntimeError(f"Expected 23 verify_md5 checks in Step 1 of install_gcs_v1.sh, found {len(checks)}")

    bad = 0
    for idx, (fname, want) in enumerate(checks, 1):
        p = out_dir / fname
        if not p.is_file():
            print(f"  [{idx:2d}/23] MISSING {fname}")
            bad += 1
            continue
        got = md5_file(p)
        ok = got == want
        if not ok:
            bad += 1
        status = "PASS" if ok else "FAIL"
        print(f"  [{idx:2d}/23] {status} {fname:32s} {got}")

    if bad != 0:
        raise RuntimeError(f"Self-verification failed: {bad}/23 mismatches")
    print(f"\nALL 23/23 PAYLOADS VERIFIED! Ready to copy {out_dir} to SD card root.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a verified SD-card package for Genesis DH -> G80 2018 GCS + Android Auto."
    )
    parser.add_argument(
        "--g80-dir",
        required=True,
        type=Path,
        help="Path to official GENESIS_G80_2018_DIS_GCS firmware directory",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("./sd_output"),
        help="Directory to write the ready-to-copy SD card package (default: ./sd_output)",
    )
    parser.add_argument(
        "--work-dir",
        type=Path,
        default=Path("./work"),
        help="Temporary working directory for rootfs decryption & staging (default: ./work)",
    )
    parser.add_argument(
        "--keep-work",
        action="store_true",
        help="Keep temporary work directory (~4 GB) after completion",
    )
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="Skip unit & real-D-Bus tests when building HUD bridges (ABI gate still runs)",
    )
    parser.add_argument(
        "--aa-dpi",
        default=None,
        help="Optional Android Auto DPI override (100-260, or 'default' for patch default 190; use 240 for OEM stock)",
    )
    args = parser.parse_args()

    aa_dpi = None
    if args.aa_dpi is not None and str(args.aa_dpi).strip().lower() not in ("", "0", "default", "stock", "none"):
        aa_dpi = int(str(args.aa_dpi).strip())
        if not (100 <= aa_dpi <= 260):
            print(f"ERROR: --aa-dpi must be 100..260 (got {aa_dpi})", file=sys.stderr)
            return 1

    repo_root = Path(__file__).resolve().parent.parent
    g80_dir = args.g80_dir.resolve()
    out_dir = args.output_dir.resolve()
    work_dir = args.work_dir.resolve()

    preflight_check(g80_dir, args.skip_tests)

    patch_manifest = json.loads((repo_root / "patches" / "binary_patches.json").read_text(encoding="utf-8"))
    asound_rules = json.loads((repo_root / "patches" / "asound_patch.json").read_text(encoding="utf-8"))
    tar_manifests = json.loads((repo_root / "patches" / "tar_manifests.json").read_text(encoding="utf-8"))

    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        dec_pipe, keystore = extract_decryptor_and_keystore(g80_dir, work_dir, patch_manifest["keystore"])
        ext4_path = work_dir / "g80_18_rootfs.ext4"
        decrypt_rootfs_to_ext4(dec_pipe, keystore, g80_dir / "HU" / "images" / "NP" / "rootfs.img", ext4_path)

        print("\n[Step B] Extracting overlay, patch_v3, and E-Manual files from rootfs.ext4...")
        stage_overlay = work_dir / "stage_overlay"
        stage_v3 = work_dir / "stage_patch_v3"
        stage_manual = work_dir / "stage_manual"
        extract_tar_stage(ext4_path, tar_manifests["g80_overlay.tar"], stage_overlay, work_dir, "overlay")
        ensure_nsswitch_mdns(stage_overlay / "etc" / "nsswitch.conf")
        extract_tar_stage(ext4_path, tar_manifests["g80_patch_v3.tar"], stage_v3, work_dir, "patch_v3")
        extract_tar_stage(ext4_path, tar_manifests["g80_manual_v16.tar"], stage_manual, work_dir, "manual")

        apply_binary_patches(ext4_path, g80_dir, patch_manifest, out_dir, work_dir)
        apply_asound_patch(stage_overlay / "etc" / "asound.conf", asound_rules, out_dir)
        copy_upgrade_xml(g80_dir, patch_manifest["upgrade_xml"], out_dir)

        hud_md5, guard_md5 = build_hud_bridges(repo_root, out_dir, args.skip_tests)

        print("\n[Step E] Creating deterministic SD-card tarballs...")
        mtime = int(tar_manifests.get("deterministic_mtime", DETERMINISTIC_MTIME))
        md5_map = {
            "g80_overlay.tar": create_deterministic_tar(stage_overlay, out_dir / "g80_overlay.tar", mtime),
            "g80_patch_v3.tar": create_deterministic_tar(stage_v3, out_dir / "g80_patch_v3.tar", mtime),
            "g80_manual_v16.tar": create_deterministic_tar(stage_manual, out_dir / "g80_manual_v16.tar", mtime),
            "libaa_hud_bridge.so": hud_md5,
            "libnavi_tbt_guard.so": guard_md5,
        }

        render_install_scripts(repo_root, out_dir, md5_map, aa_dpi=aa_dpi)
        self_verify_20_payloads(out_dir)
        return 0
    finally:
        if not args.keep_work and work_dir.exists():
            print(f"\n[Cleanup] Removing temporary work directory: {work_dir}")
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
