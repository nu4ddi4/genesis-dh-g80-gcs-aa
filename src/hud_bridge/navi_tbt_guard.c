/*
 * navi_tbt_guard.c - RAM-only LD_PRELOAD TBT Conflict Guard for AppNavi (v48)
 *
 * Pure -nostdlib i386 shared library loaded into AppNavi via /tmp/AppNavi.wrap.
 * External dynamic symbols: ONLY dlsym@GLIBC_2.0 & dlopen@GLIBC_2.1 (libdl.so.2).
 * Zero libc.so.6, libstdc++.so.6, or libgcc_s.so.1 dependencies!
 *
 * Behavior:
 *   1. readlink("/proc/self/exe") -> "/navi/Bin/AppNavi" (so APPNAVI_v24's path check succeeds
 *      even when exec'd from /tmp/navi_real/AppNavi).
 *   2. Verifies APPNAVI_v24 in constructor (actual exe name + exact bytes at 0x08070240),
 *      after confirming via raw-syscall /proc/self/maps parsing that 0x08070240 is mapped readable.
 *   3. Hooks AppEngineBase::NotifyUISHCommon(Event&): on EVT_SET_ROUTE_GUIDE (0xafd) cmd==1,
 *      immediately unmutes APPNAVI_v24's CarPlay/AA TTS flag (main_app + 0x330 = 1) BEFORE
 *      forwarding to UISH, eliminating the 500-1000ms race that muted initial route/toll TTS.
 *   4. Tracks PF_CAN (29) sockets via socket()/close() hooks.
 *   5. In write() on tracked PF_CAN sockets (count == 16):
 *        - Caches AppNavi's real CAN 0x506 byte[3] compass heading (1..0x31) to /tmp/oem_compass
 *          even while /tmp/aa_nav_active == '1' (fixes North compass snap!).
 *        - When CAN 0x115 byte[0] == 0x09 ("경로 탐색중"): unmutes TTS as extra safety and
 *          PASSES THROUGH even while /tmp/aa_nav_active == '1'.
 *        - When /tmp/aa_nav_active starts with '1': drops other 0x115 / 0x123 / 0x506 (returns 16).
 *        - PASSES 0x1E5 (OEM speed limit / camera / bump warnings) and ALL other CAN IDs!
 *   6. When /tmp/aa_nav_active starts with '1': drops ONLY AppNavi CAN-TP 0x49B (0x04 0x9B)
 *      via LgeDBus_CANTPSendMsg across dbus_connection_send() and
 *      dbus_connection_send_with_reply_and_block() (QDBus::Block path used by SendTPNaviCluster!).
 *      - Passes 0x483 (0x04 0x83) periodic heartbeat and all other CAN-TP IDs!
 *      - Ensures non-zero message serial before dbus_message_new_method_return(msg) so
 *        libdbus-1.so.3 NEVER hits _dbus_return_val_if_fail(reply_serial != 0) abort!
 *      - Scopes guard hooks & logging strictly to AppNavi (and unit test binaries), avoiding
 *        noise/overhead in forked helper shells (/bin/sh, busybox, etc.).
 */

typedef unsigned char u8;
typedef unsigned int  u32;
typedef int           i32;

extern void *dlsym(void *handle, const char *symbol);
extern void *dlopen(const char *filename, int flag);

#define RTLD_DEFAULT       ((void *)0)
#define RTLD_NEXT          ((void *)-1)
#define RTLD_LAZY          1

/* Linux i386 syscall numbers */
#define __NR_read          3
#define __NR_write         4
#define __NR_open          5
#define __NR_close         6
#define __NR_lseek         19
#define __NR_getpid        20
#define __NR_gettimeofday  78
#define __NR_readlink      85
#define __NR_ftruncate     93

#define O_RDONLY           0
#define O_WRONLY           01
#define O_CREAT            0100
#define O_TRUNC            01000
#define O_APPEND           02000

#define PF_CAN             29

#define LOG_PATH           "/tmp/navi_tbt_guard.log"
/* /tmp is tmpfs: cap the guard log so long AA drives cannot eat RAM */
#define LOG_MAX_BYTES      524288   /* 512 KiB */
#define SEEK_SET_C         0
#define SEEK_END_C         2
#define MAPS_PATH          "/proc/self/maps"
#define FLAG_PATH          "/tmp/aa_nav_active"
#define COMPASS_PATH       "/tmp/oem_compass"
#define SEARCH_PATH        "/tmp/oem_searching"

struct timeval32 {
    i32 tv_sec;
    i32 tv_usec;
};

/* Safe i386 -fPIC int $0x80 wrappers (preserve %ebx without shifting %esp) */
static inline i32 sys0(i32 nr) {
    i32 ret;
    __asm__ volatile("int $0x80" : "=a"(ret) : "0"(nr) : "memory", "cc");
    return ret;
}

static inline i32 sys1(i32 nr, i32 a1) {
    i32 ret;
    __asm__ volatile(
        "xchgl %%ebx, %%edi\n\t"
        "int $0x80\n\t"
        "xchgl %%ebx, %%edi\n\t"
        : "=a"(ret)
        : "0"(nr), "D"(a1)
        : "memory", "cc"
    );
    return ret;
}

static inline i32 sys2(i32 nr, i32 a1, i32 a2) {
    i32 ret;
    __asm__ volatile(
        "xchgl %%ebx, %%edi\n\t"
        "int $0x80\n\t"
        "xchgl %%ebx, %%edi\n\t"
        : "=a"(ret)
        : "0"(nr), "D"(a1), "c"(a2)
        : "memory", "cc"
    );
    return ret;
}

static inline i32 sys3(i32 nr, i32 a1, i32 a2, i32 a3) {
    i32 ret;
    __asm__ volatile(
        "xchgl %%ebx, %%edi\n\t"
        "int $0x80\n\t"
        "xchgl %%ebx, %%edi\n\t"
        : "=a"(ret)
        : "0"(nr), "D"(a1), "c"(a2), "d"(a3)
        : "memory", "cc"
    );
    return ret;
}

/* Tiny libc-free helpers */
static i32 str_eq(const char *a, const char *b) {
    while (*a && *b) {
        if (*a != *b) return 0;
        a++;
        b++;
    }
    return (*a == *b) ? 1 : 0;
}

static u32 str_len(const char *s) {
    u32 n = 0;
    while (s[n]) n++;
    return n;
}

static i32 str_ends_with(const char *s, u32 slen, const char *suf) {
    u32 flen = str_len(suf);
    if (slen < flen) return 0;
    u32 i;
    for (i = 0; i < flen; i++) {
        if (s[slen - flen + i] != suf[i]) return 0;
    }
    return 1;
}

static char *put_str(char *p, const char *s) {
    while (*s) *p++ = *s++;
    return p;
}

static char *put_char(char *p, char c) {
    *p++ = c;
    return p;
}

static char *put_hex_digit(char *p, u32 v) {
    v &= 0xFU;
    *p++ = (v < 10U) ? (char)('0' + v) : (char)('a' + (v - 10U));
    return p;
}

static char *put_hex8(char *p, u8 v) {
    p = put_hex_digit(p, v >> 4);
    p = put_hex_digit(p, v);
    return p;
}

static char *put_u32(char *p, u32 v) {
    char tmp[12];
    i32 n = 0;
    if (v == 0) {
        *p++ = '0';
        return p;
    }
    while (v > 0 && n < 12) {
        tmp[n++] = (char)('0' + (v % 10U));
        v /= 10U;
    }
    while (n > 0) *p++ = tmp[--n];
    return p;
}

static char *put_i32(char *p, i32 v) {
    if (v < 0) {
        *p++ = '-';
        return put_u32(p, (u32)(-(v + 1)) + 1U);
    }
    return put_u32(p, (u32)v);
}

static char *put_usec6(char *p, i32 usec) {
    u32 u = (usec < 0) ? 0U : (u32)usec;
    u32 div = 100000U;
    while (div > 0) {
        *p++ = (char)('0' + ((u / div) % 10U));
        div /= 10U;
    }
    return p;
}

static char *put_ts(char *p) {
    struct timeval32 tv;
    tv.tv_sec = 0;
    tv.tv_usec = 0;
    sys2(__NR_gettimeofday, (i32)&tv, 0);
    p = put_str(p, "T=");
    p = put_i32(p, tv.tv_sec);
    p = put_char(p, '.');
    p = put_usec6(p, tv.tv_usec);
    p = put_char(p, ' ');
    return p;
}

/* Raw-syscall logger (never calls libc write() -> zero recursion).
 * The log lives on /tmp (tmpfs). Once it would grow past LOG_MAX_BYTES it is
 * truncated back to 0 and re-used, so a long drive with AA active cannot
 * consume unbounded RAM. Raw lseek/ftruncate syscalls only - no libc. */
static void log_line(const char *buf, i32 len) {
    if (len <= 0) return;
    i32 fd = sys3(__NR_open, (i32)LOG_PATH, O_WRONLY | O_CREAT, 0666);
    if (fd < 0) return;
    i32 end = sys3(__NR_lseek, fd, 0, SEEK_END_C);
    if (end < 0 || end + len > LOG_MAX_BYTES) {
        sys2(__NR_ftruncate, fd, 0);
        end = 0;
    }
    if (end > 0) sys3(__NR_lseek, fd, end, SEEK_SET_C);
    sys3(__NR_write, fd, (i32)buf, len);
    sys1(__NR_close, fd);
}

static void log_simple(const char *msg) {
    char buf[160];
    char *p = put_ts(buf);
    p = put_str(p, msg);
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
}

/* Pure raw-syscall flag reader/writer (never touches errno or libc) */
static i32 is_aa_nav_active(void) {
    i32 fd = sys3(__NR_open, (i32)FLAG_PATH, O_RDONLY, 0);
    if (fd < 0) return 0;
    char c = 0;
    i32 n = sys3(__NR_read, fd, (i32)&c, 1);
    sys1(__NR_close, fd);
    return (n == 1 && c == '1') ? 1 : 0;
}

static void clear_aa_nav_active_flag(void) {
    i32 fd = sys3(__NR_open, (i32)FLAG_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd < 0) return;
    static const char s[2] = { '0', '\n' };
    sys3(__NR_write, fd, (i32)s, 2);
    sys1(__NR_close, fd);
}

static void write_oem_searching_flag(i32 searching) {
    i32 fd = sys3(__NR_open, (i32)SEARCH_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd < 0) return;
    const char *s = searching ? "1\n" : "0\n";
    sys3(__NR_write, fd, (i32)s, 2);
    sys1(__NR_close, fd);
}

static volatile u8 g_last_compass = 0xFFU;

static void cache_oem_compass(u8 heading) {
    if (heading < 1U || heading > 0x31U) return;
    if (heading == g_last_compass) return;
    i32 fd = sys3(__NR_open, (i32)COMPASS_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd < 0) return;
    sys3(__NR_write, fd, (i32)&heading, 1);
    sys1(__NR_close, fd);
    g_last_compass = heading;
}

/* Real symbol pointers */
typedef i32         (*fn_readlink_t)(const char *, char *, u32);
typedef i32         (*fn_socket_t)(i32, i32, i32);
typedef i32         (*fn_close_t)(i32);
typedef i32         (*fn_write_t)(i32, const void *, u32);
typedef i32         (*fn_dbus_send_t)(void *, void *, u32 *);
typedef void       *(*fn_dbus_send_block_t)(void *, void *, i32, void *);
typedef const char *(*fn_dbus_get_member_t)(void *);
typedef void       *(*fn_dbus_new_mret_t)(void *);
typedef u32         (*fn_dbus_get_serial_t)(void *);
typedef void        (*fn_dbus_set_serial_t)(void *, u32);
typedef i32         (*fn_dbus_iter_init_t)(void *, void *);
typedef i32         (*fn_dbus_iter_type_t)(void *);
typedef void        (*fn_dbus_iter_rec_t)(void *, void *);
typedef void        (*fn_dbus_iter_getfix_t)(void *, void *, i32 *);
typedef void        (*fn_notify_uish_t)(void *, void *);
typedef i32         (*fn_ev_get_int_t)(void *);

static fn_readlink_t         g_real_readlink          = 0;
static fn_socket_t           g_real_socket            = 0;
static fn_close_t            g_real_close             = 0;
static fn_write_t            g_real_write             = 0;
static fn_dbus_send_t        g_real_dbus_send         = 0;
static fn_dbus_send_block_t  g_real_dbus_send_block   = 0;
static fn_dbus_get_member_t  g_dbus_get_member        = 0;
static fn_dbus_new_mret_t    g_dbus_new_method_return = 0;
static fn_dbus_get_serial_t  g_dbus_get_serial        = 0;
static fn_dbus_set_serial_t  g_dbus_set_serial        = 0;
static fn_dbus_iter_init_t   g_dbus_iter_init         = 0;
static fn_dbus_iter_type_t   g_dbus_iter_get_type     = 0;
static fn_dbus_iter_rec_t    g_dbus_iter_recurse      = 0;
static fn_dbus_iter_getfix_t g_dbus_iter_get_fixed    = 0;
static i32                   g_dbus_resolved          = 0;
static volatile i32          g_pass_49b_log_cnt       = 0;
static volatile i32          g_prev_aa_active         = 0;
static volatile i32          g_oem_searching          = 0;
static volatile u32          g_fake_serial            = 0x70000000U;
static volatile i32          g_guard_enabled          = 0;

static fn_notify_uish_t     g_real_notify_uish  = 0;
static fn_ev_get_int_t      g_ev_get_id         = 0;
static fn_ev_get_int_t      g_ev_get_cmd        = 0;
static i32                  g_uish_resolved     = 0;

static volatile i32         g_appnavi_v24_verified = 0;

/* Tracked PF_CAN socket file descriptors (0..511) */
static volatile u32 g_can_fd_bits[16];

static void resolve_base_syms(void) {
    if (!g_real_readlink) g_real_readlink = (fn_readlink_t)dlsym(RTLD_NEXT, "readlink");
    if (!g_real_socket)   g_real_socket   = (fn_socket_t)dlsym(RTLD_NEXT, "socket");
    if (!g_real_close)    g_real_close    = (fn_close_t)dlsym(RTLD_NEXT, "close");
    if (!g_real_write)    g_real_write    = (fn_write_t)dlsym(RTLD_NEXT, "write");
}

static void *resolve_dbus_sym(void *lib, const char *name) {
    void *s = dlsym(RTLD_DEFAULT, name);
    if (!s && lib) s = dlsym(lib, name);
    return s;
}

static void resolve_dbus_syms(void) {
    if (g_dbus_resolved) return;
    g_dbus_resolved = 1;
    g_real_dbus_send       = (fn_dbus_send_t)dlsym(RTLD_NEXT, "dbus_connection_send");
    g_real_dbus_send_block = (fn_dbus_send_block_t)dlsym(RTLD_NEXT, "dbus_connection_send_with_reply_and_block");
    void *lib = 0;
    g_dbus_get_member        = (fn_dbus_get_member_t)dlsym(RTLD_DEFAULT, "dbus_message_get_member");
    g_dbus_new_method_return = (fn_dbus_new_mret_t)dlsym(RTLD_DEFAULT, "dbus_message_new_method_return");
    g_dbus_get_serial        = (fn_dbus_get_serial_t)dlsym(RTLD_DEFAULT, "dbus_message_get_serial");
    g_dbus_set_serial        = (fn_dbus_set_serial_t)dlsym(RTLD_DEFAULT, "dbus_message_set_serial");
    g_dbus_iter_init         = (fn_dbus_iter_init_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_init");
    g_dbus_iter_get_type     = (fn_dbus_iter_type_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_get_arg_type");
    g_dbus_iter_recurse      = (fn_dbus_iter_rec_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_recurse");
    g_dbus_iter_get_fixed    = (fn_dbus_iter_getfix_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_get_fixed_array");
    if (!g_dbus_get_member || !g_dbus_new_method_return) {
        lib = dlopen("libdbus-1.so.3", RTLD_LAZY);
        if (lib) {
            if (!g_dbus_get_member)        g_dbus_get_member        = (fn_dbus_get_member_t)resolve_dbus_sym(lib, "dbus_message_get_member");
            if (!g_dbus_new_method_return) g_dbus_new_method_return = (fn_dbus_new_mret_t)resolve_dbus_sym(lib, "dbus_message_new_method_return");
            if (!g_dbus_get_serial)        g_dbus_get_serial        = (fn_dbus_get_serial_t)resolve_dbus_sym(lib, "dbus_message_get_serial");
            if (!g_dbus_set_serial)        g_dbus_set_serial        = (fn_dbus_set_serial_t)resolve_dbus_sym(lib, "dbus_message_set_serial");
            if (!g_dbus_iter_init)         g_dbus_iter_init         = (fn_dbus_iter_init_t)resolve_dbus_sym(lib, "dbus_message_iter_init");
            if (!g_dbus_iter_get_type)     g_dbus_iter_get_type     = (fn_dbus_iter_type_t)resolve_dbus_sym(lib, "dbus_message_iter_get_arg_type");
            if (!g_dbus_iter_recurse)      g_dbus_iter_recurse      = (fn_dbus_iter_rec_t)resolve_dbus_sym(lib, "dbus_message_iter_recurse");
            if (!g_dbus_iter_get_fixed)    g_dbus_iter_get_fixed    = (fn_dbus_iter_getfix_t)resolve_dbus_sym(lib, "dbus_message_iter_get_fixed_array");
        }
    }
}

/* Returns 1 ONLY if msg is LgeDBus_CANTPSendMsg with CAN-TP ID 0x04 0x9B (cluster TBT text).
 * Lets 0x04 0x83 (1s periodic heartbeat) and all other CAN-TP IDs pass through untouched!
 * If opcode_out is non-NULL and payload has >= 4 bytes, stores arr[3] (0xF0/0xF1/0xF4). */
static i32 is_cantp_0x49b_msg(void *msg, u8 *opcode_out) {
    if (opcode_out) *opcode_out = 0xFFU;
    if (!msg || !g_dbus_get_member) return 0;
    const char *m = g_dbus_get_member(msg);
    if (!m || !str_eq(m, "LgeDBus_CANTPSendMsg")) return 0;

    if (g_dbus_iter_init && g_dbus_iter_get_type && g_dbus_iter_recurse && g_dbus_iter_get_fixed) {
        u8 iter[128] __attribute__((aligned(16)));
        u8 sub[128]  __attribute__((aligned(16)));
        u32 i;
        for (i = 0; i < sizeof(iter); i++) iter[i] = 0;
        for (i = 0; i < sizeof(sub); i++)  sub[i] = 0;
        if (g_dbus_iter_init(msg, iter) && g_dbus_iter_get_type(iter) == (i32)'a') {
            g_dbus_iter_recurse(iter, sub);
            if (g_dbus_iter_get_type(sub) == (i32)'y') {
                const u8 *arr = 0;
                i32 n = 0;
                g_dbus_iter_get_fixed(sub, &arr, &n);
                if (arr && n >= 2 && arr[0] == 0x04U && arr[1] == 0x9BU) {
                    if (opcode_out && n >= 4) *opcode_out = arr[3];
                    return 1;
                }
            }
        }
        return 0;
    }
    /* Minimal mock fallback when iterator symbols are absent */
    return 1;
}

static void resolve_uish_syms(void) {
    if (g_uish_resolved) return;
    g_uish_resolved = 1;
    g_real_notify_uish = (fn_notify_uish_t)dlsym(RTLD_NEXT, "_ZN13AppEngineBase16NotifyUISHCommonER5Event");
    g_ev_get_id  = (fn_ev_get_int_t)dlsym(RTLD_DEFAULT, "_ZNK5Event10GetEventIdEv");
    g_ev_get_cmd = (fn_ev_get_int_t)dlsym(RTLD_DEFAULT, "_ZNK5Event10GetCommandEv");
}

static void invalidate_appnavi_49b_cache(const char *reason) {
    g_pass_49b_log_cnt = 0;
    if (!g_appnavi_v24_verified) return;
    /* APPNAVI_v24 .bss 0x49B dedup cache lengths (ebx = 0x085fd5cc):
     *   0x0860500c = g_last_f4_len (ebx + 0x7a40)
     *   0x08605010 = g_last_f1_len (ebx + 0x7a44)
     *   0x08605014 = g_last_f0_len (ebx + 0x7a48) */
    *(volatile u32 *)0x0860500cU = 0U;
    *(volatile u32 *)0x08605010U = 0U;
    *(volatile u32 *)0x08605014U = 0U;
    char buf[192];
    char *p = put_ts(buf);
    p = put_str(p, "GUARD_RESET_49B_CACHE reason=");
    p = put_str(p, reason);
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
}

static i32 check_aa_active_with_edge(void) {
    i32 active = is_aa_nav_active();
    i32 prev = g_prev_aa_active;
    if (prev != active) {
        g_prev_aa_active = active;
        if (prev == 1 && active == 0) {
            invalidate_appnavi_49b_cache("AA_ACTIVE_1_TO_0");
        }
    }
    return active;
}

static void log_pass_49b(const char *tag, u8 opcode) {
    if (g_pass_49b_log_cnt < 12) {
        g_pass_49b_log_cnt++;
        char buf[160];
        char *p = put_ts(buf);
        p = put_str(p, tag);
        p = put_str(p, " op=0x");
        p = put_hex8(p, opcode);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
}

static void enable_appnavi_tts_now(const char *reason) {
    if (!g_appnavi_v24_verified) return;
    u8 *main_app = *(u8 * const *)0x085fff00U;
    if ((u32)main_app >= 0x08000000U) {
        volatile i32 *p_en = (volatile i32 *)(main_app + 0x330);
        if (*p_en == 0) {
            *p_en = 1;
            char buf[192];
            char *p = put_ts(buf);
            p = put_str(p, "GUARD_UNMUTE_TTS reason=");
            p = put_str(p, reason);
            p = put_char(p, '\n');
            log_line(buf, (i32)(p - buf));
        }
    }
}

/* Raw-syscall /proc/self/maps readable-range check (B13).
 * 0x08070240 must only be dereferenced when this process actually maps it readable
 * (a different firmware layout or foreign binary may leave that address unmapped).
 * Fixed stack buffers only: no malloc, no libc calls. */
static i32 hex_digit_val(char c) {
    if (c >= '0' && c <= '9') return (i32)(c - '0');
    if (c >= 'a' && c <= 'f') return (i32)(c - 'a') + 10;
    if (c >= 'A' && c <= 'F') return (i32)(c - 'A') + 10;
    return -1;
}

/* Parse one /proc/self/maps line: "<start>-<end> <perms> ..."
 * Return 1 if [addr, addr+size) lies inside this mapping and perms start with 'r'. */
static i32 maps_line_matches(const char *line, u32 len, u32 addr, u32 size) {
    u32 i = 0;
    u32 start = 0;
    u32 end = 0;
    u32 end_digits = 0;
    i32 d;
    if (len < 12U) return 0;
    while (i < len) {
        d = hex_digit_val(line[i]);
        if (d < 0) break;
        start = (start << 4) | (u32)d;
        i++;
    }
    if (i == 0U || i >= len || line[i] != '-') return 0;
    i++;
    while (i < len) {
        d = hex_digit_val(line[i]);
        if (d < 0) break;
        end = (end << 4) | (u32)d;
        i++;
        end_digits++;
    }
    if (end_digits == 0U || i >= len || line[i] != ' ') return 0;
    i++;
    if (i >= len || line[i] != 'r') return 0;      /* readable mapping only */
    if (end <= start) return 0;
    if (addr < start) return 0;
    if (addr - start >= end - start) return 0;
    if (size > (end - start) - (addr - start)) return 0;
    return 1;
}

static i32 is_range_readable(u32 addr, u32 size) {
    char rbuf[512];
    char line[256];
    u32 linelen = 0;
    i32 fd = sys3(__NR_open, (i32)MAPS_PATH, O_RDONLY, 0);
    i32 found = 0;
    if (fd < 0) return 0;
    for (;;) {
        i32 n = sys3(__NR_read, fd, (i32)rbuf, (i32)sizeof(rbuf));
        i32 i;
        if (n <= 0) break;
        for (i = 0; i < n; i++) {
            char c = rbuf[i];
            if (c == '\n') {
                if (linelen > 0U && maps_line_matches(line, linelen, addr, size)) {
                    found = 1;
                    break;
                }
                linelen = 0;
            } else if (linelen < (u32)sizeof(line) - 1U) {
                line[linelen++] = c;
            }
        }
        if (found) break;
    }
    sys1(__NR_close, fd);
    return found;
}

__attribute__((constructor))
static void navi_tbt_guard_init(void) {
    resolve_base_syms();

    /* Safely verify actual executable is AppNavi (or unit test binary) */
    char exe[256];
    i32 n = g_real_readlink ? g_real_readlink("/proc/self/exe", exe, sizeof(exe) - 1U)
                            : sys3(__NR_readlink, (i32)"/proc/self/exe", (i32)exe, (i32)(sizeof(exe) - 1U));
    if (n > 0) {
        exe[n] = '\0';
        i32 is_appnavi = (str_ends_with(exe, (u32)n, "/AppNavi") || str_ends_with(exe, (u32)n, "/APPNAVI"));
        i32 is_test = (str_ends_with(exe, (u32)n, "/test_guard_harness") ||
                       str_ends_with(exe, (u32)n, "/test_guard_real_dbus") ||
                       str_ends_with(exe, (u32)n, "/test_guard_real_dbus_filter"));
        if (is_appnavi) {
            g_guard_enabled = 1;
            /* EnableCarplayNaviSound @ 0x08070240: 55 89 e5 8b 45 08 c7 80 30 03 00 00 ...
             * Read the signature only when /proc/self/maps says 0x08070240..+10 is mapped readable (B13). */
            if (is_range_readable(0x08070240U, 10U)) {
                u32 sig0 = *(const u32 *)0x08070240U;
                u32 sig1 = *(const u32 *)0x08070246U;
                if (sig0 == 0x8be58955U && sig1 == 0x033080c7U) {
                    g_appnavi_v24_verified = 1;
                }
            }
        } else if (is_test) {
            g_guard_enabled = 1;
        }
    }

    if (g_guard_enabled) {
        char buf[160];
        char *p = put_ts(buf);
        i32 pid = sys0(__NR_getpid);
        p = put_str(p, "NAVI_GUARD_V48_LOADED pid=");
        p = put_i32(p, pid);
        p = put_str(p, " v24_verified=");
        p = put_i32(p, g_appnavi_v24_verified);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
}

/* 1. readlink hook: keep APPNAVI_v24's /proc/self/exe -> "/navi" check happy */
i32 readlink(const char *path, char *buf, u32 bufsiz) {
    if (path && buf && str_eq(path, "/proc/self/exe")) {
        static const char fake_exe[] = "/navi/Bin/AppNavi";
        u32 n = 17U;
        if (bufsiz < n) n = bufsiz;
        u32 i;
        for (i = 0; i < n; i++) buf[i] = fake_exe[i];
        return (i32)n;
    }
    if (!g_real_readlink) g_real_readlink = (fn_readlink_t)dlsym(RTLD_NEXT, "readlink");
    if (g_real_readlink) return g_real_readlink(path, buf, bufsiz);
    return sys3(__NR_readlink, (i32)path, (i32)buf, (i32)bufsiz);
}

/* 2. NotifyUISHCommon hook: unmute APPNAVI_v24 TTS & force 0x49B resend on EVT_SET_ROUTE_GUIDE=1 */
void _ZN13AppEngineBase16NotifyUISHCommonER5Event(void *this_ptr, void *ev) {
    resolve_uish_syms();
    if (ev && g_ev_get_id && g_ev_get_cmd) {
        if (g_ev_get_id(ev) == 0xAFD && g_ev_get_cmd(ev) == 1) {
            enable_appnavi_tts_now("EVT_SET_ROUTE_GUIDE=1");
            g_prev_aa_active = 0;
            g_oem_searching = 0;
            write_oem_searching_flag(0);
            clear_aa_nav_active_flag();
            invalidate_appnavi_49b_cache("EVT_SET_ROUTE_GUIDE=1");
            log_simple("GUARD_OEM_ROUTE_START");
        }
    }
    if (g_real_notify_uish) {
        g_real_notify_uish(this_ptr, ev);
    }
}

/* 3. socket hook: record PF_CAN (29) fds */
i32 socket(i32 domain, i32 type, i32 protocol) {
    if (!g_real_socket) g_real_socket = (fn_socket_t)dlsym(RTLD_NEXT, "socket");
    if (!g_real_socket) return -1;
    i32 fd = g_real_socket(domain, type, protocol);
    if (g_guard_enabled && domain == PF_CAN && fd >= 0 && fd < 512) {
        g_can_fd_bits[fd >> 5] |= (1U << (fd & 31));
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "GUARD_CAN_SOCK fd=");
        p = put_i32(p, fd);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
    return fd;
}

/* 4. close hook: clear tracked CAN fd bit */
i32 close(i32 fd) {
    if (fd >= 0 && fd < 512) {
        g_can_fd_bits[fd >> 5] &= ~(1U << (fd & 31));
    }
    if (!g_real_close) g_real_close = (fn_close_t)dlsym(RTLD_NEXT, "close");
    if (g_real_close) return g_real_close(fd);
    return sys1(__NR_close, fd);
}

/* 5. write hook: cache compass, pass 0x115=0x09 searching & 0x1E5, drop other 0x115/0x123/0x506 when AA active */
i32 write(i32 fd, const void *buf, u32 count) {
    if (g_guard_enabled && count == 16U && fd >= 0 && fd < 512 && buf &&
        (g_can_fd_bits[fd >> 5] & (1U << (fd & 31)))) {
        u32 id = ((const u32 *)buf)[0] & 0x7FFU;
        const u8 *d = ((const u8 *)buf) + 8;

        /* Always cache live OEM compass heading (even when AA nav is active!) */
        if (id == 0x506U) {
            cache_oem_compass(d[3]);
        }

        /* Pass through "경로 탐색중" (0x115 byte[0] == 0x09) and pause AA TX first */
        if (id == 0x115U && d[0] == 0x09U) {
            enable_appnavi_tts_now("CAN_0x115_SEARCHING");
            g_oem_searching = 1;
            write_oem_searching_flag(1);
            log_simple("GUARD_PASS_SEARCHING_0x115");
            if (!g_real_write) g_real_write = (fn_write_t)dlsym(RTLD_NEXT, "write");
            if (g_real_write) return g_real_write(fd, buf, count);
            return sys3(__NR_write, fd, (i32)buf, (i32)count);
        }

        /* Route search finished (e.g. entered route options screen with 0x115=0x08) */
        if (id == 0x115U && g_oem_searching) {
            g_oem_searching = 0;
            write_oem_searching_flag(0);
            char lbuf[128];
            char *p = put_ts(lbuf);
            p = put_str(p, "GUARD_OEM_SEARCH_DONE b0=0x");
            p = put_hex8(p, d[0]);
            p = put_char(p, '\n');
            log_line(lbuf, (i32)(p - lbuf));
        }

        if ((id == 0x115U || id == 0x123U || id == 0x506U) && check_aa_active_with_edge()) {
            char lbuf[128];
            char *p = put_ts(lbuf);
            p = put_str(p, "GUARD_DROP_CAN ID=0x");
            p = put_hex_digit(p, id >> 8);
            p = put_hex8(p, (u8)id);
            p = put_char(p, '\n');
            log_line(lbuf, (i32)(p - lbuf));
            return 16;
        }
    }
    if (!g_real_write) g_real_write = (fn_write_t)dlsym(RTLD_NEXT, "write");
    if (g_real_write) return g_real_write(fd, buf, count);
    return sys3(__NR_write, fd, (i32)buf, (i32)count);
}

/* 6. D-Bus hooks: drop ONLY AppNavi CAN-TP 0x49B (0x04 0x9B) while AA nav active.
 *    Cover send (NoBlock safety) and send_with_reply_and_block (QDBus::Block path).
 *    NEVER abort inside libdbus: always ensure msg->serial != 0 before new_method_return! */
i32 dbus_connection_send(void *conn, void *msg, u32 *serial) {
    resolve_dbus_syms();
    u8 op = 0xFFU;
    if (g_guard_enabled && msg && is_cantp_0x49b_msg(msg, &op)) {
        if (check_aa_active_with_edge()) {
            log_simple("GUARD_DROP_0x49B_SEND");
            if (serial) *serial = 1U;
            return 1;
        }
        log_pass_49b("GUARD_PASS_0x49B_SEND", op);
    }
    if (g_real_dbus_send) return g_real_dbus_send(conn, msg, serial);
    return 0;
}

void *dbus_connection_send_with_reply_and_block(void *conn, void *msg, i32 timeout_ms, void *error) {
    resolve_dbus_syms();
    u8 op = 0xFFU;
    if (g_guard_enabled && msg && is_cantp_0x49b_msg(msg, &op)) {
        if (check_aa_active_with_edge()) {
            log_simple("GUARD_DROP_0x49B_BLOCK");
            if (g_dbus_get_serial && g_dbus_set_serial && g_dbus_get_serial(msg) == 0U) {
                g_fake_serial++;
                if (g_fake_serial == 0U) g_fake_serial = 1U;
                g_dbus_set_serial(msg, g_fake_serial);
            }
            return g_dbus_new_method_return ? g_dbus_new_method_return(msg) : (void *)0;
        }
        log_pass_49b("GUARD_PASS_0x49B_BLOCK", op);
    }
    if (g_real_dbus_send_block) return g_real_dbus_send_block(conn, msg, timeout_ms, error);
    return 0;
}
