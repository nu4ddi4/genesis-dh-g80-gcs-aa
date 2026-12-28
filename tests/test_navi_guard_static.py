#!/usr/bin/env python3
"""Static checks for navi_tbt_guard.c (B11/B13) when no i386 gcc is available locally."""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
src = (REPO / "src/hud_bridge/navi_tbt_guard.c").read_text(encoding="utf-8")
ok = True


def chk(name, cond, detail=""):
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + ("" if cond else f"  {detail}"))
    ok = ok and bool(cond)


externs = re.findall(r'^\s*extern\s+[^;]+;', src, re.M)
chk("only dlsym/dlopen externs (NEEDED=libdl.so.2 constraint)", len(externs) == 2 and "dlsym" in externs[0] and "dlopen" in externs[1], str(externs))
chk("no #include", "#include" not in src)
bad_hits = [b for b in ("malloc", "calloc", "realloc", "memcpy", "memset", "strlen", "strcmp", "strcpy", "snprintf") if re.search(rf'\b{b}\s*\(', src)]
chk("no libc helper calls", not bad_hits, str(bad_hits))
chk("__NR_lseek = 19", re.search(r'#define __NR_lseek\s+19\b', src) is not None)
chk("__NR_ftruncate = 93", re.search(r'#define __NR_ftruncate\s+93\b', src) is not None)
chk("LOG_MAX_BYTES = 524288 (512KiB)", re.search(r'#define LOG_MAX_BYTES\s+524288\b', src) is not None)

lines = src.splitlines()
derefs = [i for i, l in enumerate(lines, 1) if "*(const u32 *)0x0807024" in l]
chk("exactly sig0/sig1 derefs present", len(derefs) == 2, str(derefs))
guard_line = next(i for i, l in enumerate(lines, 1) if "if (is_range_readable(0x08070240U, 10U))" in l)
end_line = next(i for i, l in enumerate(lines, 1) if "} else if (is_test) {" in l)
chk("both derefs wrapped by /proc/self/maps guard", all(guard_line < d < end_line for d in derefs), f"guard={guard_line} derefs={derefs} end={end_line}")

new = src[src.index("static i32 hex_digit_val"):src.index("__attribute__((constructor))")]
calls = sorted(set(re.findall(r'\b([A-Za-z_][A-Za-z0-9_]*)\s*\(', new)))
allowed = {"if", "for", "while", "switch", "sizeof", "return", "hex_digit_val", "maps_line_matches", "is_range_readable", "sys1", "sys3"}
chk("new helpers call only raw-syscall wrappers/own functions", set(calls) <= allowed, str(set(calls) - allowed))
chk("new helper uses open/read/close raw syscalls",
    "__NR_open" in new and "__NR_read" in new and "__NR_close" in new)
logline = src[src.index("static void log_line"):src.index("static void log_simple")]
chk("log_line uses raw lseek/ftruncate, no O_APPEND",
    "__NR_lseek" in logline and "__NR_ftruncate" in logline and "O_APPEND" not in logline)

print("\nRESULT:", "ALL PASS" if ok else "FAILED")
sys.exit(0 if ok else 1)
