#!/usr/bin/env python3
"""dash stub tests for needs-car-test boot_hook_v1.sh (B1, B5, B6) and post_boot_v1.sh (B2, B5)."""
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
BOOT = (REPO / "installer/boot_hook_v1.sh").read_text(encoding="utf-8")
POST = (REPO / "installer/post_boot_v1.sh").read_text(encoding="utf-8")

FAIL = 0


def check(name, cond, detail=""):
    global FAIL
    if cond:
        print(f"PASS  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}  {detail}")


def stub(path: Path, body: str):
    path.write_text(body)
    path.chmod(0o755)


def make_boot_script(td: Path) -> Path:
    s = BOOT
    s = s.replace("> /dev/kmsg", ">> /dev/kmsg")  # device appends; regular test file must too
    s = s.replace("/tmp/", f"{td}/tmp/")  # must run before inserting td-prefixed paths
    s = s.replace("PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin", f'PATH="{td}/bin:/sbin:/usr/sbin:/bin:/usr/bin:/app/bin"')
    s = s.replace('OV="/usr_data/dh_gcs_v1"', f'OV="{td}/usr_data/dh_gcs_v1"')
    s = s.replace("/proc/mounts", f"{td}/proc_mounts")
    s = s.replace("/dev/kmsg", f"{td}/kmsg")
    s = s.replace("/navi", f"{td}/navi")
    p = td / "boot_hook_under_test.sh"
    p.write_text(s, encoding="utf-8")
    return p


def run_boot(td: Path, env_extra=None):
    p = make_boot_script(td)
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    return subprocess.run(["dash", str(p)], capture_output=True, text=True, env=env)


def setup_boot_tree(td: Path, count=None, phase=None, mkdir_count=False):
    ov = td / "usr_data" / "dh_gcs_v1"
    ov.mkdir(parents=True)
    (td / "navi").mkdir(exist_ok=True)
    (td / "tmp").mkdir(exist_ok=True)
    (td / "proc_mounts").write_text("rootfs / rootfs ro 0 0\n")
    (td / "kmsg").write_text("")
    (td / "mount.log").write_text("")
    if mkdir_count:
        (ov / ".boot_fail_count").mkdir()
    elif count is not None:
        (ov / ".boot_fail_count").write_text(str(count))
    if phase is not None:
        (ov / ".boot_phase").write_text(phase)
    return ov


def make_mount_stub(td: Path):
    stub(td / "bin/mount", f"""#!/bin/sh
printf '%s\\n' "$*" >> "{td}/mount.log"
case "$*" in
  *remount,rw*)
    [ "${{FAIL_RW:-0}}" = "1" ] && exit 1
    exit 0 ;;
esac
exit 0
""")


# ---------------- boot_hook tests ----------------
def test_b1_reset_marker_with_existing_done():
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=2, phase="fail")
        navi = td / "navi"
        (navi / "RESET_GCS_WATCHDOG").write_text("")
        (navi / "RESET_GCS_WATCHDOG.done").write_text("old")
        r = run_boot(td)
        klog = (td / "kmsg").read_text()
        mounts = (td / "mount.log").read_text().splitlines()
        done_files = sorted(p.name for p in navi.iterdir())
        check("B1: marker renamed with timestamp preserving existing .done",
              not (navi / "RESET_GCS_WATCHDOG").exists()
              and any(n.startswith("RESET_GCS_WATCHDOG.done.") for n in done_files)
              and (navi / "RESET_GCS_WATCHDOG.done").read_text() == "old",
              str(done_files))
        check("B1: remount rw then ro on /navi in order",
              len(mounts) >= 2 and "remount,rw" in mounts[0] and mounts[0].endswith(str(navi))
              and "remount,ro" in mounts[1] and mounts[1].endswith(str(navi)),
              str(mounts))
        check("B1: counter 0 and phase boot after reset+watchdog", (ov / ".boot_fail_count").read_text().strip() == "0"
              and (ov / ".boot_phase").read_text().strip() == "boot",
              f"count={(ov/'.boot_fail_count').read_text()!r} phase={(ov/'.boot_phase').read_text()!r}")
        check("B1: klog mentions reset + retired", "reset to 0" in klog and "retired (.done)" in klog, klog)


def test_b1_reset_lowercase_txt_and_remount_fail():
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        (td / "bin").mkdir(); make_mount_stub(td)
        setup_boot_tree(td, count=1, phase="fail")
        navi = td / "navi"
        (navi / "reset_gcs_watchdog.txt").write_text("")
        r = run_boot(td)
        check("B1: lowercase .txt variant renamed to .done",
              not (navi / "reset_gcs_watchdog.txt").exists() and (navi / "reset_gcs_watchdog.txt.done").exists(),
              str([p.name for p in navi.iterdir()]))
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        (td / "bin").mkdir(); make_mount_stub(td)
        setup_boot_tree(td, count=1, phase="fail")
        navi = td / "navi"
        (navi / "RESET_GCS_WATCHDOG").write_text("")
        r = run_boot(td, {"FAIL_RW": "1"})
        klog = (td / "kmsg").read_text()
        check("B1: remount rw failure leaves marker in place + warns",
              (navi / "RESET_GCS_WATCHDOG").exists() and "remount rw failed" in klog, klog)


def test_b5_phase_semantics():
    # alive -> quick power-off: no strike
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=1, phase="alive")
        run_boot(td)
        klog = (td / "kmsg").read_text()
        check("B5: phase=alive does NOT increment counter",
              (ov / ".boot_fail_count").read_text().strip() == "1"
              and (ov / ".boot_phase").read_text().strip() == "boot"
              and "strike NOT counted" in klog, klog)
    # alive repeated 3 times from 0 -> stays 0
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=0, phase="alive")
        for _ in range(3):
            (ov / ".boot_phase").write_text("alive")  # simulate quick power-off before +35s
            run_boot(td)
        check("B5: 3 quick power-offs keep counter at 0 (no false trip)",
              (ov / ".boot_fail_count").read_text().strip() == "0", (ov / ".boot_fail_count").read_text())
    # fail -> strike increments
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=1, phase="fail")
        run_boot(td)
        klog = (td / "kmsg").read_text()
        check("B5: phase=fail increments counter to 2/3",
              (ov / ".boot_fail_count").read_text().strip() == "2"
              and (ov / ".boot_phase").read_text().strip() == "boot"
              and "incremented to 2/3" in klog, klog)
    # boot (post_boot never started) -> increment
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=0, phase="boot")
        run_boot(td)
        check("B5: phase=boot increments counter to 1/3", (ov / ".boot_fail_count").read_text().strip() == "1")
    # ok -> normalize 0, no strike
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=2, phase="ok")
        run_boot(td)
        check("B5: phase=ok resets counter to 0 (no strike)", (ov / ".boot_fail_count").read_text().strip() == "0")
    # no phase (fresh install) -> count 1
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=0, phase=None)
        run_boot(td)
        check("B5: fresh install (no phase) increments to 1", (ov / ".boot_fail_count").read_text().strip() == "1")
    # 3 strikes -> trip stock
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=3, phase="fail")
        r = run_boot(td)
        klog = (td / "kmsg").read_text()
        check("B5: counter>=3 still trips watchdog to stock",
              r.returncode == 0 and "WATCHDOG TRIPPED" in klog and (ov / ".boot_fail_count").read_text().strip() == "3", klog)
        check("B5: trip exits before phase=boot (stays stock)", (ov / ".boot_phase").read_text().strip() == "fail")
    # DISABLE_GCS resets counter+phase
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, count=2, phase="fail")
        (td / "navi" / "DISABLE_GCS").write_text("")
        run_boot(td)
        check("B5: DISABLE_GCS resets counter 0 and phase ok",
              (ov / ".boot_fail_count").read_text().strip() == "0"
              and (ov / ".boot_phase").read_text().strip() == "ok")


def test_b6_counter_write_failure():
    with tempfile.TemporaryDirectory() as d:
        td = Path(d); (td / "bin").mkdir(); make_mount_stub(td)
        ov = setup_boot_tree(td, mkdir_count=True, phase=None)
        run_boot(td)
        klog = (td / "kmsg").read_text()
        marker = td / "tmp" / "dh_gcs_v1_counter_write_failed"
        check("B6: write failure -> klog WARNING", "failed to write" in klog and "boot_fail_count" in klog, klog)
        check("B6: write failure -> /tmp/dh_gcs_v1_counter_write_failed marker",
              marker.is_file() and "failed value=1" in marker.read_text(), marker.read_text() if marker.is_file() else "missing")


# ---------------- post_boot tests ----------------
def make_post_script(td: Path) -> Path:
    s = POST
    s = s.replace("> /dev/kmsg", ">> /dev/kmsg")  # device appends; regular test file must too
    # Protect literal paths with tokens first, then substitute td-prefixed paths once.
    s = s.replace("/tmp/navi_tbt_guard.log", "@@GUARDLOG@@")
    s = s.replace("/tmp/", "@@TMP@@/")
    s = s.replace("/navi", "@@NAVI@@")
    s = s.replace("/proc/mounts", "@@PROC_MOUNTS@@")
    s = s.replace('PROC_ROOT="/proc"', 'PROC_ROOT="@@PROC_ROOT@@"')
    s = s.replace("/dev/kmsg", "@@KMSG@@")
    s = s.replace("/var/run", "@@VAR_RUN@@")
    s = s.replace("PATH=/sbin:/usr/sbin:/bin:/usr/bin:/app/bin", f'PATH="{td}/bin:/sbin:/usr/sbin:/bin:/usr/bin:/app/bin"')
    s = s.replace('OV="/usr_data/dh_gcs_v1"', f'OV="{td}/usr_data/dh_gcs_v1"')
    s = s.replace("@@GUARDLOG@@", f"{td}/tmp/navi_tbt_guard.log")
    s = s.replace("@@TMP@@", f"{td}/tmp")
    s = s.replace("@@NAVI@@", f"{td}/navi")
    s = s.replace("@@PROC_MOUNTS@@", f"{td}/proc_mounts")
    s = s.replace("@@PROC_ROOT@@", f"{td}/proc")
    s = s.replace("@@KMSG@@", f"{td}/kmsg")
    s = s.replace("@@VAR_RUN@@", f"{td}/var_run")
    s = s.replace("sleep 20", "sleep 0").replace("sleep 15", "sleep 0").replace("sleep 1\n", "sleep 0\n")
    p = td / "post_boot_under_test.sh"
    p.write_text(s, encoding="utf-8")
    return p


def run_post(td: Path, ap_pids="333", ap_exe="/app/bin/.real/AppProjection", uish="111", wm="222", extra_env=None):
    p = make_post_script(td)
    env = os.environ.copy()
    env.update({"AP_PIDS": ap_pids, "AP_EXE": ap_exe, "UISH_PID_STUB": uish, "WM_PID_STUB": wm})
    if extra_env:
        env.update(extra_env)
    return subprocess.run(["dash", str(p)], capture_output=True, text=True, env=env)


def setup_post_tree(td: Path, count=1, phase="boot"):
    (td / "bin").mkdir(exist_ok=True)
    ov = setup_boot_tree(td, count=count, phase=phase)
    (td / "var_run").mkdir(exist_ok=True)
    (td / "proc").mkdir(exist_ok=True)
    (td / "proc").joinpath("uptime").write_text("1234.56 789.00\n", encoding="utf-8")
    (td / "proc_mounts").write_text("rootfs / rootfs ro 0 0\n")
    make_mount_stub(td)
    stub(td / "bin/ifconfig", "#!/bin/sh\nexit 0\n")
    stub(td / "bin/renice", "#!/bin/sh\nexit 0\n")
    stub(td / "bin/aplay", "#!/bin/sh\nexit 0\n")
    stub(td / "bin/df", """#!/bin/sh
echo 'Filesystem 1K-blocks Used Available Use% Mounted on'
echo '/dev/data 1000000 200000 800000 20% /usr_data'
""")
    stub(td / "bin/pidof", f"""#!/bin/sh
case "$1" in
  UIStateManagerDaemon) [ -n "$UISH_PID_STUB" ] && echo "$UISH_PID_STUB" ;;
  dhavn_wm) [ -n "$WM_PID_STUB" ] && echo "$WM_PID_STUB" ;;
  AppProjection) echo "$AP_PIDS" ;;
  AppNavi|APPNAVI) [ -n "$NAVI_PIDS" ] && echo "$NAVI_PIDS" ;;
esac
exit 0
""")
    stub(td / "bin/readlink", f"""#!/bin/sh
case "$1" in
  /proc/*/exe) echo "$AP_EXE" ;;
  *) exit 1 ;;
esac
""")
    return ov


def test_post_b2_b5():
    # healthy with .real/AppProjection
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=1, phase="boot")
        run_post(td)
        klog = (td / "kmsg").read_text()
        okf = td / "tmp" / "dh_gcs_v1_boot_ok"
        check("B2/B5: healthy boot resets counter 0 + phase ok", (ov / ".boot_fail_count").read_text().strip() == "0"
              and (ov / ".boot_phase").read_text().strip() == "ok", klog)
        check("B2/B5: boot_ok includes AP pid", okf.is_file() and "AP=333" in okf.read_text(), okf.read_text() if okf.is_file() else "missing")
        check("B2/B5: klog health OK includes AP", "AP=333" in klog and "phase=ok" in klog, klog)
        check("B5: post_boot records alive early (final phase ok proves wrote alive then ok)",
              (td / "tmp" / "dh_gcs_v1_boot_ok").exists())
    # lingering wrapper shell (/bin/sh) must NOT satisfy AppProjection check
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=2, phase="boot")
        run_post(td, ap_exe="/bin/sh")
        klog = (td / "kmsg").read_text()
        check("B2: wrapper shell exe (/bin/sh) rejected -> phase fail, counter kept",
              (ov / ".boot_phase").read_text().strip() == "fail"
              and (ov / ".boot_fail_count").read_text().strip() == "2"
              and "AP=[]" in klog and "phase=fail" in klog, klog)
        check("B2: no boot_ok file when health fails", not (td / "tmp" / "dh_gcs_v1_boot_ok").exists())
    # readlink unavailable (empty) -> fallback to pidof match
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=2, phase="boot")
        run_post(td, ap_exe="")
        klog = (td / "kmsg").read_text()
        check("B2: readlink unavailable -> pidof fallback accepted",
              (ov / ".boot_phase").read_text().strip() == "ok"
              and (ov / ".boot_fail_count").read_text().strip() == "0"
              and "AP=333" in klog, klog)
    # AppProjection missing entirely -> fail
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=0, phase="boot")
        run_post(td, ap_pids="")
        klog = (td / "kmsg").read_text()
        check("B2: missing AppProjection -> phase fail", (ov / ".boot_phase").read_text().strip() == "fail" and "AP=[]" in klog, klog)
    # multiple pids: wrapper first, real second -> accepted
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=1, phase="boot")
        # readlink stub returns .real path only for pid 334 -> emulate via PID-specific script
        stub(td / "bin/readlink", """#!/bin/sh
case "$1" in
  /proc/334/exe) echo "/app/bin/.real/AppProjection" ;;
  /proc/333/exe) echo "/bin/sh" ;;
  *) exit 1 ;;
esac
""")
        run_post(td, ap_pids="333 334", ap_exe="")
        klog = (td / "kmsg").read_text()
        check("B2: picks .real/AppProjection pid among multiple",
              (ov / ".boot_phase").read_text().strip() == "ok" and "AP=334" in klog, klog)


# ---------------- GCS_SELFTEST / B10 tests ----------------
def test_post_selftest_off_no_sd_write():
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=1, phase="boot")
        r = run_post(td)
        report = td / "navi" / "gcs_selftest_report.txt"
        klog = (td / "kmsg").read_text()
        check("SELFTEST OFF: no report created without marker", r.returncode == 0 and not report.exists(), klog)
        check("SELFTEST OFF: zero /navi mount calls (no SD writes)", (td / "mount.log").read_text().strip() == "", (td / "mount.log").read_text())
        check("SELFTEST OFF: boot health flow unchanged", (ov / ".boot_phase").read_text().strip() == "ok"
              and (ov / ".boot_fail_count").read_text().strip() == "0", klog)
        check("SELFTEST OFF: no selftest klog noise", "GCS_SELFTEST" not in klog, klog)


def test_post_selftest_pass_and_keepalive_marker():
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        setup_post_tree(td, count=1, phase="boot")
        (td / "navi" / "gcs_selftest.txt").write_text("", encoding="utf-8")  # lowercase variant
        (td / "navi" / "DISABLE_KEEPALIVE").write_text("", encoding="utf-8")
        (td / "proc" / "4321").mkdir(parents=True, exist_ok=True)
        (td / "proc" / "4321" / "maps").write_text(
            "08048000-08072000 r-xp 00000000 1f:01 123 /app/bin/AppNavi\n", encoding="utf-8")
        (td / "tmp" / "navi_tbt_guard.log").write_bytes(b"G" * 123)
        r = run_post(td, extra_env={"NAVI_PIDS": "4321"})
        report = td / "navi" / "gcs_selftest_report.txt"
        text = report.read_text(encoding="utf-8") if report.is_file() else ""
        mounts = (td / "mount.log").read_text().splitlines()
        klog = (td / "kmsg").read_text()
        check("SELFTEST ON: report created from lowercase .txt marker", r.returncode == 0 and report.is_file(), klog)
        check("SELFTEST ON: timestamp + uptime", "Timestamp:" in text and "Uptime: 1234.56s" in text, text)
        check("SELFTEST ON: B2 PASS with UISH/WM/AP/AP_MODE/readlink",
              "[PASS] B2 health:" in text and "UISH_PID=111" in text and "WM_PID=222" in text
              and "AP_PID=333" in text and "AP_MODE=real" in text and "readlink=available" in text, text)
        check("SELFTEST ON: B5 PASS phase=ok count=0",
              "[PASS] B5 watchdog:" in text and ".boot_phase=ok" in text and ".boot_fail_count=0" in text, text)
        check("SELFTEST ON: B6 PASS df summary + absent write-fail marker",
              "[PASS] B6 /usr_data:" in text and "total=1000000KB" in text and "avail=800000KB" in text
              and "counter_write_failed=absent" in text, text)
        check("SELFTEST ON: B11 PASS size <= 524288",
              "[PASS] B11 guard.log:" in text and "size=123 bytes (<= 524288 PASS)" in text, text)
        check("SELFTEST ON: B13 PASS readable mapping covering 0x08070240",
              "[PASS] B13 AppNavi maps:" in text and "PID=4321" in text
              and "0x08070240 mapped readable" in text and "08048000-08072000 r-xp" in text, text)
        check("SELFTEST ON: B10 keepalive disabled-by-marker",
              "[INFO] B10 keepalive: disabled-by-marker" in text, text)
        check("SELFTEST ON: B1 manual note is INFO",
              "[INFO] B1 RESET_GCS_WATCHDOG:" in text and "verify manually once" in text, text)
        check("SELFTEST ON: /navi remounted rw then restored ro",
              len(mounts) >= 2 and "remount,rw" in mounts[0] and mounts[0].endswith(str(td / "navi"))
              and "remount,ro" in mounts[-1] and mounts[-1].endswith(str(td / "navi")), str(mounts))
        check("B10: DISABLE_KEEPALIVE skips aplay loop",
              "skipping aplay silence keepalive" in klog and not (td / "tmp" / "dh_alsa_keepalive.pid").exists(), klog)
    # marker NO_KEEPALIVE.txt variant also skips keepalive
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        setup_post_tree(td, count=1, phase="boot")
        (td / "navi" / "NO_KEEPALIVE.txt").write_text("", encoding="utf-8")
        r = run_post(td)
        klog = (td / "kmsg").read_text()
        check("B10: NO_KEEPALIVE.txt variant skips aplay loop",
              r.returncode == 0 and "skipping aplay silence keepalive" in klog
              and not (td / "tmp" / "dh_alsa_keepalive.pid").exists(), klog)


def test_post_selftest_failures_and_info():
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        setup_post_tree(td, count=0, phase="boot")
        (td / "navi" / "GCS_SELFTEST").write_text("", encoding="utf-8")
        (td / "tmp" / "dh_gcs_v1_counter_write_failed").write_text("failed value=1\n", encoding="utf-8")
        (td / "tmp" / "navi_tbt_guard.log").write_bytes(b"X" * 524289)
        run_post(td, ap_pids="", uish="", wm="222")
        report = td / "navi" / "gcs_selftest_report.txt"
        text = report.read_text(encoding="utf-8") if report.is_file() else ""
        mounts = (td / "mount.log").read_text().splitlines()
        check("SELFTEST FAIL: B2 FAIL when AP/UISH missing + AP_MODE=none",
              "[FAIL] B2 health:" in text and "AP_MODE=none" in text and "UISH_PID=none" in text, text)
        check("SELFTEST FAIL: B5 FAIL on health failure phase=fail",
              "[FAIL] B5 watchdog:" in text and ".boot_phase=fail" in text, text)
        check("SELFTEST FAIL: B6 FAIL when counter_write_failed present",
              "[FAIL] B6 /usr_data:" in text and "counter_write_failed=PRESENT" in text, text)
        check("SELFTEST FAIL: B11 FAIL when guard log > 524288",
              "[FAIL] B11 guard.log:" in text and "size=524289 bytes (> 524288 FAIL)" in text, text)
        check("SELFTEST INFO: B13 INFO when AppNavi not running",
              "[INFO] B13 AppNavi maps:" in text and "AppNavi PID not found" in text, text)
        check("SELFTEST: B10 keepalive=on without opt-out marker",
              "[INFO] B10 keepalive: on" in text, text)
        check("SELFTEST FAIL: ro still restored",
              len(mounts) >= 2 and "remount,ro" in mounts[-1], str(mounts))
    # mapping range that does not cover 0x08070240 -> FAIL
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        setup_post_tree(td, count=1, phase="boot")
        (td / "navi" / "GCS_SELFTEST").write_text("", encoding="utf-8")
        (td / "navi" / "DISABLE_KEEPALIVE").write_text("", encoding="utf-8")
        (td / "proc" / "4321").mkdir(parents=True, exist_ok=True)
        (td / "proc" / "4321" / "maps").write_text(
            "08048000-08070000 r-xp 00000000 1f:01 123 /app/bin/AppNavi\n", encoding="utf-8")
        run_post(td, extra_env={"NAVI_PIDS": "4321"})
        text = (td / "navi" / "gcs_selftest_report.txt").read_text(encoding="utf-8")
        check("SELFTEST FAIL: B13 FAIL when no mapping covers 0x08070240",
              "[FAIL] B13 AppNavi maps:" in text and "no mapping covers 0x08070240" in text, text)


def test_post_selftest_write_and_remount_failure_do_not_break_boot():
    # report path is a directory -> redirection/write fails, but boot/watchdog flow must finish
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=1, phase="boot")
        (td / "navi" / "GCS_SELFTEST").write_text("", encoding="utf-8")
        (td / "navi" / "DISABLE_KEEPALIVE").write_text("", encoding="utf-8")
        (td / "navi" / "gcs_selftest_report.txt").mkdir()
        r = run_post(td)
        mounts = (td / "mount.log").read_text().splitlines()
        klog = (td / "kmsg").read_text()
        check("SELFTEST write-fail: process still exits 0 and health ok",
              r.returncode == 0 and (ov / ".boot_phase").read_text().strip() == "ok"
              and (ov / ".boot_fail_count").read_text().strip() == "0", klog)
        check("SELFTEST write-fail: klog warning + ro restore",
              "report write failed" in klog and len(mounts) >= 2 and "remount,ro" in mounts[-1], klog + str(mounts))
    # /navi remount rw fails -> skip report safely and still boot health ok
    with tempfile.TemporaryDirectory() as d:
        td = Path(d)
        ov = setup_post_tree(td, count=1, phase="boot")
        (td / "navi" / "GCS_SELFTEST").write_text("", encoding="utf-8")
        (td / "navi" / "DISABLE_KEEPALIVE").write_text("", encoding="utf-8")
        r = run_post(td, extra_env={"FAIL_RW": "1"})
        klog = (td / "kmsg").read_text()
        check("SELFTEST rw-fail: process exits 0, no report, health ok",
              r.returncode == 0 and not (td / "navi" / "gcs_selftest_report.txt").exists()
              and (ov / ".boot_phase").read_text().strip() == "ok"
              and (ov / ".boot_fail_count").read_text().strip() == "0", klog)
        check("SELFTEST rw-fail: klog mentions remount rw failed",
              "remount rw failed" in klog, klog)

if __name__ == "__main__":
    test_b1_reset_marker_with_existing_done()
    test_b1_reset_lowercase_txt_and_remount_fail()
    test_b5_phase_semantics()
    test_b6_counter_write_failure()
    test_post_b2_b5()
    test_post_selftest_off_no_sd_write()
    test_post_selftest_pass_and_keepalive_marker()
    test_post_selftest_failures_and_info()
    test_post_selftest_write_and_remount_failure_do_not_break_boot()

    print("\nRESULT:", "ALL PASS" if FAIL == 0 else f"{FAIL} FAILED")
    sys.exit(1 if FAIL else 0)
