#!/usr/bin/env python3
"""Simulation: builder render_install_scripts() + 23-payload MD5 parsing for both builders."""
import hashlib
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import build_sd_package as bp  # noqa: E402
import build_sd_native as bn  # noqa: E402

FAIL = 0


def check(name, cond, detail=""):
    global FAIL
    if cond:
        print(f"PASS  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}  {detail}")


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


DUMMY = {
    "g80_overlay.tar": "1" * 32,
    "g80_patch_v3.tar": "2" * 32,
    "g80_manual_v16.tar": "3" * 32,
    "libaa_hud_bridge.so": "4" * 32,
    "libnavi_tbt_guard.so": "5" * 32,
}

check("native CLI explicit default DPI is 190", bn.validate_aa_dpi("default") == 190)
check("native CLI omitted DPI stays optional", bn.validate_aa_dpi(None) is None)

for label, render in (
    ("build_sd_package", lambda out: bp.render_install_scripts(REPO, out, DUMMY, aa_dpi=190)),
    ("build_sd_native", lambda out: bn.render_install_scripts(REPO, out, DUMMY, 190, print)),
):
    print(f"--- {label} ---")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td)
        render(out)
        check(f"{label}: explicit default DPI is written", (out / "AA_DPI.txt").read_bytes() == b"190\n")
        inst = (out / "install_gcs_v1.sh").read_text(encoding="utf-8")
        DUMMY_VARS = {
            "MD5_G80_OVERLAY_TAR": DUMMY["g80_overlay.tar"],
            "MD5_G80_PATCH_V3_TAR": DUMMY["g80_patch_v3.tar"],
            "MD5_G80_MANUAL_TAR": DUMMY["g80_manual_v16.tar"],
            "MD5_AA_HUD_BRIDGE_SO": DUMMY["libaa_hud_bridge.so"],
            "MD5_NAVI_TBT_GUARD_SO": DUMMY["libnavi_tbt_guard.so"],
        }
        check(f"{label}: 5 payload build vars replaced",
              all(f'{k}="{v}"' in inst for k, v in DUMMY_VARS.items()),
              str([k for k, v in DUMMY_VARS.items() if f'{k}="{v}"' not in inst]))
        vars_map = {m.group(1): m.group(2) for m in re.finditer(r'^([A-Z0-9_]+)="([0-9a-f]{32})"$', inst, re.MULTILINE)}
        checks = []
        for m in re.finditer(r'verify_md5\s+"\$OUTBASE/([^"]+)"\s+"([^"]+)"', inst):
            fname, want = m.group(1), m.group(2)
            if want.startswith("$"):
                want = vars_map[want[1:]]
            checks.append((fname, want))
        check(f"{label}: exactly 23 Step-1 verify_md5 checks", len(checks) == len(dict(checks)) == 23, f"got {len(checks)}")
        hook_md5 = md5(out / "boot_hook_v1.sh")
        post_md5 = md5(out / "post_boot_v1.sh")
        check(f"{label}: MD5_BOOT_HOOK_SH matches rendered boot_hook_v1.sh",
              vars_map.get("MD5_BOOT_HOOK_SH") == hook_md5 == md5(REPO / "installer" / "boot_hook_v1.sh"),
              f"{vars_map.get('MD5_BOOT_HOOK_SH')} vs {hook_md5}")
        check(f"{label}: MD5_POST_BOOT_SH matches rendered post_boot_v1.sh",
              vars_map.get("MD5_POST_BOOT_SH") == post_md5 == md5(REPO / "installer" / "post_boot_v1.sh"),
              f"{vars_map.get('MD5_POST_BOOT_SH')} vs {post_md5}")
        last_two = dict(checks[-3:])
        guard_md5 = md5(out / "recovery_guard_v1.sh")
        check(f"{label}: independent guard hash", vars_map.get("MD5_RECOVERY_GUARD_SH") == guard_md5 == last_two.get("recovery_guard_v1.sh"))
        check(f"{label}: packaged AppUpgrade identity pin",
              vars_map.get("MD5_APPUPGRADE_SH") == md5(out / "AppUpgrade"))
        check(f"{label}: hook entries resolved inside checks",
              last_two.get("boot_hook_v1.sh") == hook_md5 and last_two.get("post_boot_v1.sh") == post_md5,
              str(checks[-2:]))
        check(f"{label}: Step 4 staged hook MD5 re-check present",
              'verify_md5 "$TARGET/boot_hook.sh" "$MD5_BOOT_HOOK_SH"' in inst and
              'verify_md5 "$TARGET/post_boot.sh" "$MD5_POST_BOOT_SH"' in inst)
        check(f"{label}: rendered install script passes dash -n",
              __import__("subprocess").run(["dash", "-n", str(out / "install_gcs_v1.sh")]).returncode == 0)
        # negative: tamper hook after render => declared MD5 no longer matches on-disk bytes
        (out / "boot_hook_v1.sh").write_bytes((out / "boot_hook_v1.sh").read_bytes() + b"\n# tamper\n")
        check(f"{label}: tampered boot_hook_v1.sh detected as mismatch", md5(out / "boot_hook_v1.sh") != hook_md5)

print("\nRESULT:", "ALL PASS" if FAIL == 0 else f"{FAIL} FAILED")
sys.exit(1 if FAIL else 0)
