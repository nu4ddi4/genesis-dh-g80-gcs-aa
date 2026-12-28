#!/usr/bin/env python3
"""Regression tests for tools/collect_logs.py privacy masking + existing pack behaviour."""
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import collect_logs as cl  # noqa: E402

FAIL = 0


def check(name, cond, detail=""):
    global FAIL
    if cond:
        print(f"PASS  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}  {detail}")


# --- 1. sanitize_log_text unit checks ---------------------------------------
raw = "\n".join([
    "T=1700000000.000001 RX_0x8006 mtype=5 rb_exit=0 rb_ang=0 road=[테헤란로] dest=[서울특별시 강남구 코엑스]",
    "T=1700000001.000002 RX_0x8007 step_m=120 step_s=15 dest_m=1300 dest_s=180 eta=[14:32]",
    "T=1700000002.000003 RAW_0x8006 len=96 HEX=0500000054656872616e202d20aa00bb",
    "T=1700000003.000004 RAW_0x8007 len=64 HEX=0102030405060708090a0b0c",
    "T=1700000004.000005 RX_MEDIA_META dur=180 trk=3 w=200 scr=0 active=1 pl=[출근 플레이리스트] disp=[아이유 - 밤편지]",
    "T=1700000005.000006 RX_MEDIA_META dur=180 trk=4 w=200 scr=1 active=1 disp=[NewJeans - Hype Boy]",
    "T=1700000006.000007 RX_0x8005 dist_m=120 side=3",
    "T=1700000007.000008 GUARD_DROP_CAN ID=0x115",
    "T=1700000008.000009 RX_MEDIA_META_DROP raw_len=-1",
    "T=1700000009.000010 phone=010-1234-5678 phone2=+82 10-9876-5432 raw=01012345678",
    "T=1700000010.000011 mac=AA:BB:CC:DD:EE:FF mac2=aa-bb-cc-dd-ee-ff",
    "T=1700000011.000012 BT_NAME=Samsung Galaxy S23",
    "T=1700000012.000013 bt_device_name=\"My Phone\" , next=1",
    "T=1700000013.000014 device_name: Pixel 8 Pro",
    "T=1700000014.000015 md5=f663b2f20b7b9cd1309d459e58469df1 AA_DPI=190",
]) + "\n"

out = cl.sanitize_log_text(raw)
check("road redacted", "테헤란로" not in out and "road=[ROAD_REDACTED]" in out)
check("dest redacted", "코엑스" not in out and "강남구" not in out and "dest=[DEST_REDACTED]" in out)
check("eta redacted", "14:32" not in out and "eta=[ETA_REDACTED]" in out)
check("RAW_0x8006 hex redacted", "54656872616e" not in out and "HEX=[PAYLOAD_REDACTED]" in out)
check("RAW_0x8007 hex redacted", "0102030405060708" not in out)
check("playlist redacted", "출근" not in out and "pl=[PLAYLIST_REDACTED]" in out)
check("disp song/artist redacted (1)", "아이유" not in out and "밤편지" not in out and "disp=[MEDIA_REDACTED]" in out)
check("disp redacted even without pl/scr fields (2)", "NewJeans" not in out and "Hype Boy" not in out)
check("non-sensitive RX_0x8005 kept", "RX_0x8005 dist_m=120 side=3" in out)
check("GUARD log kept", "GUARD_DROP_CAN ID=0x115" in out)
check("RX_MEDIA_META_DROP kept", "RX_MEDIA_META_DROP raw_len=-1" in out)
check("phone redacted (hyphen)", "010-1234-5678" not in out and "010-9876-5432" not in out)
check("phone redacted (plain)", "01012345678" not in out and out.count("[PHONE_REDACTED]") == 3)
check("MAC colon/hyphen redacted", "AA:BB:CC:DD:EE:FF" not in out and "aa-bb-cc-dd-ee-ff" not in out and out.count("[MAC_REDACTED]") == 2)
check("BT_NAME redacted", "Samsung" not in out and "Galaxy S23" not in out and "BT_NAME=[BT_NAME_REDACTED]" in out)
check("bt_device_name quoted redacted, next field kept", "My Phone" not in out and ", next=1" in out and "bt_device_name=[BT_NAME_REDACTED]" in out)
check("device_name redacted", "Pixel 8 Pro" not in out and "device_name: [BT_NAME_REDACTED]" in out)
check("md5 untouched", "f663b2f20b7b9cd1309d459e58469df1" in out)
check("RX media other fields kept", "dur=180 trk=3 w=200 scr=0 active=1" in out)
check("RX_0x8006 numeric fields kept", "RX_0x8006 mtype=5 rb_exit=0 rb_ang=0" in out)

# no phone-like false positive on pure hex/md5 lines
clean = "T=1 RAW len=16 HEX=deadbeef00\nabc123 def456\n"
check("clean text unchanged", cl.sanitize_log_text(clean) == clean)

# no-sanitize path
check("--no-sanitize leaves raw", "010-1234-5678" in raw and "RX_0x8006" in raw)

# --- 2. collect_bug_report_zip end-to-end -----------------------------------
with tempfile.TemporaryDirectory() as td:
    td = Path(td)
    sd = td / "sd"
    proj = sd / "proj_logs"
    live = proj / "live_diag"
    live.mkdir(parents=True)
    (sd / "AA_DPI.txt").write_text("190\n", encoding="utf-8")
    (proj / "v1_cold_boot_diag.txt").write_text(raw, encoding="utf-8")
    (live / "aa_hud_bridge.log").write_text(raw, encoding="utf-8")
    (live / "navi_tbt_guard.log").write_text("T=1 GUARD_DROP_CAN ID=0x115\nT=2 phone 010-1111-2222\n", encoding="utf-8")
    (live / "state.txt").write_text("Date: x\n", encoding="utf-8")
    # non-whitelisted files must NOT be packed
    (proj / "g80_overlay.tar").write_bytes(b"NOT_A_LOG")
    (live / "secret.bin").write_bytes(b"NOT_A_LOG")
    (sd / "g80_overlay.tar").write_bytes(b"NOT_A_LOG")
    (proj / "install_v1_report.txt").write_text("install ok\n", encoding="utf-8")

    out_zip = td / "report.zip"
    zpath, included = cl.collect_bug_report_zip(sd, out_zip, sanitize=True)
    check("zip created", zpath.is_file())
    check("whitelist only: tar/bin excluded", not any(x.endswith((".tar", ".bin")) for x in included), str(included))
    check("sd_summary included", "sd_summary.txt" in included)
    check("AA_DPI included", "AA_DPI.txt" in included)
    with zipfile.ZipFile(zpath) as zf:
        names = zf.namelist()
        check("no traversal names", all(".." not in n and not n.startswith("/") for n in names), str(names))
        all_txt = b"".join(zf.read(n) for n in names if n.endswith((".log", ".txt")) and n != "sd_summary.txt").decode("utf-8", "replace")
        check("zip content has no sensitive tokens",
              all(tok not in all_txt for tok in ["010-1234-5678", "테헤란로", "코엑스", "밤편지", "Samsung", "AA:BB:CC:DD:EE:FF", "010-1111-2222"]),
              all_txt[:400])
        check("zip content keeps diagnostics", "GUARD_DROP_CAN ID=0x115" in all_txt and "RX_0x8006 mtype=5" in all_txt)

    # --no-sanitize: raw sensitive tokens preserved
    out_zip2 = td / "report_raw.zip"
    cl.collect_bug_report_zip(sd, out_zip2, sanitize=False)
    with zipfile.ZipFile(out_zip2) as zf:
        raw_txt = zf.read("proj_logs/v1_cold_boot_diag.txt").decode("utf-8", "replace")
        check("sanitize=False keeps raw", "테헤란로" in raw_txt and "010-1234-5678" in raw_txt)

    # 1MB size cap: large file is truncated to last 1MB (plus marker line)
    big = live / "aa_hud_bridge.log"
    head_marker = "HEAD_SHOULD_BE_DROPPED\n"
    tail_marker = "TAIL_SHOULD_BE_KEPT\n"
    big.write_text(head_marker + ("A" * (1024 * 1024)) + tail_marker, encoding="utf-8")
    data = cl._read_capped_sanitized(big, sanitize=False)
    check("size cap enforced", len(data) <= cl.MAX_SINGLE_LOG_BYTES + 40, f"len={len(data)}")
    check("size cap keeps tail", tail_marker.strip() in data.decode("utf-8", "replace") and head_marker.strip() not in data.decode("utf-8", "replace"))

    # missing proj_logs raises the user-facing error
    empty = td / "empty_sd"
    empty.mkdir()
    try:
        cl.collect_bug_report_zip(empty, td / "x.zip")
        check("missing proj_logs raises", False)
    except RuntimeError as exc:
        check("missing proj_logs raises", "proj_logs" in str(exc))

    # marker creation
    m = cl.create_gcs_diag_marker(sd)
    check("marker created", m.is_file() and m.read_bytes() == b"DIAG\n")

print("\nRESULT:", "ALL PASS" if FAIL == 0 else f"{FAIL} FAILED")
sys.exit(1 if FAIL else 0)
