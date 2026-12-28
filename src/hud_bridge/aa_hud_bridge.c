/*
 * aa_hud_bridge.c - Android Auto -> Genesis DH 7" Cluster & HUD TBT Bridge (v48)
 *
 * Pure -nostdlib i386 shared library (LD_PRELOAD inside AppProjection).
 * External dynamic symbols: ONLY dlsym@GLIBC_2.0 & dlopen@GLIBC_2.1 (libdl.so.2).
 * Zero libc.so.6, libstdc++.so.6, or libgcc_s.so.1 dependencies!
 *
 * v35 upgrades (from real-car hud_v33/v34 logs & APPNAVI_v24 / lhu binary RE):
 *   1. Separate Stock AppNavi takeover from normal AA route cancel:
 *      hooks CAndroidAutoInterface::appRequestNaviFocusChange(bool) (ONLY called
 *      when Stock AppNavi sends EVT_SET_ROUTE_GUIDE=1). Controller::setNavigationFocus(1)
 *      no longer cancels the debounced clear, fixing the v34 stuck-HUD regression!
 *   2. 0x49B F4 persistence: 260ms CAN-TP pacing, skip redundant idle 0x115=0x08 wakeup
 *      bursts on subsequent route starts, re-queue F4 after ANY non-empty F0 road change,
 *      1.5s one-shot F4 reconfirm on route start, and 15s F4 keepalive while active.
 *   3. Suppress trailing AA guidance TTS (e.g., Naver Map speed-bump alert) for 10s
 *      after Stock AppNavi takeover by hooking AudioSinkCallbacks (mStreamType==1 only),
 *      cleanly calling MediaSinkBase::ackFrames() while leaving MEDIA audio untouched.
 *   4. 400ms INACTIVE debounce & 60s elapsed_ms_since() ceiling.
 */

typedef unsigned char      u8;
typedef unsigned short     u16;
typedef unsigned int       u32;
typedef unsigned long long u64;
typedef int                i32;

extern void *dlsym(void *handle, const char *symbol);
extern void *dlopen(const char *filename, int flag);

#define RTLD_DEFAULT       ((void *)0)
#define RTLD_NEXT          ((void *)-1)
#define RTLD_LAZY          1

/* Linux i386 syscall numbers (nanosleep ONLY used on background worker thread!) */
#define __NR_read          3
#define __NR_write         4
#define __NR_open          5
#define __NR_close         6
#define __NR_getpid        20
#define __NR_ioctl         54
#define __NR_gettimeofday  78
#define __NR_socketcall    102
#define __NR_sched_yield   158
#define __NR_nanosleep     162

#define SYS_SOCKET         1
#define SYS_BIND           2

#define PF_CAN             29
#define AF_CAN             29
#define SOCK_RAW           3
#define CAN_RAW            1
#define SIOCGIFINDEX       0x8933

#define O_RDONLY           0
#define O_WRONLY           01
#define O_CREAT            0100
#define O_TRUNC            01000
#define O_APPEND           02000

#define LOG_PATH             "/tmp/aa_hud_bridge.log"
#define FLAG_PATH            "/tmp/aa_nav_active"
#define COMPASS_PATH         "/tmp/oem_compass"
#define SEARCH_PATH          "/tmp/oem_searching"

#define MAX_ROAD_UTF8        128
#define MAX_ROAD_UTF16       32
#define MAX_DEST_UTF16       31
#define MAX_MEDIA_UTF8        256
#define MAX_MEDIA_UTF16       31
#define MARQUEE_MAX_CHARS     128U
#define MARQUEE_FIT_WIDTH     214U
#define MARQUEE_END_WIDTH     186U
#define MARQUEE_HOLD_START_MS 2500U
#define MARQUEE_STEP_MS       600U
#define MARQUEE_HOLD_END_MS   2000U
#define MEDIA_HIST_MAX        128U
#define CANTP_PACE_MS        260U
#define INACTIVE_DEBOUNCE_MS 400U
#define F4_RECONFIRM_MS      1500U
#define F4_KEEPALIVE_MS      15000U
#define GUIDANCE_SUPPRESS_MS 10000U
#define OEM_SEARCH_MAX_MS    20000U
#define WORKER_TICK_MS       40U
#define CAN_HEARTBEAT_SEC    5
#define MAX_RAW_DUMPS        10

struct timeval32 {
    i32 tv_sec;
    i32 tv_usec;
};

struct timespec32 {
    i32 tv_sec;
    i32 tv_nsec;
};

struct ifreq_min {
    char ifr_name[16];
    i32  ifr_ifindex;
    u8   pad[20];
};

struct sockaddr_can {
    u16 can_family;
    u16 pad;
    i32 can_ifindex;
    u32 rx_id;
    u32 tx_id;
};

struct can_frame {
    u32 can_id;
    u8  can_dlc;
    u8  pad[3];
    u8  data[8];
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

/* Tiny libc-free string/memory helpers */
static void zero_bytes(void *p, u32 n) {
    volatile u8 *b = (volatile u8 *)p;
    u32 i;
    for (i = 0; i < n; i++) b[i] = 0;
}

static void copy_bytes(u8 *dst, const u8 *src, u32 n) {
    u32 i;
    for (i = 0; i < n; i++) dst[i] = src[i];
}

static i32 bytes_eq(const u8 *a, const u8 *b, u32 n) {
    u32 i;
    for (i = 0; i < n; i++) {
        if (a[i] != b[i]) return 0;
    }
    return 1;
}

static i32 str_eq(const char *a, const char *b) {
    while (*a && *b) {
        if (*a != *b) return 0;
        a++;
        b++;
    }
    return (*a == *b) ? 1 : 0;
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

static char *put_hex16(char *p, u16 v) {
    p = put_hex8(p, (u8)(v >> 8));
    p = put_hex8(p, (u8)v);
    return p;
}

static char *put_hex32(char *p, u32 v) {
    i32 s;
    for (s = 28; s >= 0; s -= 4) p = put_hex_digit(p, v >> s);
    return p;
}

static char *put_hex_buf(char *p, const u8 *d, i32 n, i32 max_p_room) {
    i32 i;
    for (i = 0; i < n && max_p_room >= 3; i++) {
        if (i > 0) {
            *p++ = ' ';
            max_p_room--;
        }
        p = put_hex8(p, d[i]);
        max_p_room -= 2;
    }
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

static void log_line(const char *buf, i32 len) {
    if (len <= 0) return;
    i32 fd = sys3(__NR_open, (i32)LOG_PATH, O_WRONLY | O_CREAT | O_APPEND, 0666);
    if (fd < 0) return;
    sys3(__NR_write, fd, (i32)buf, len);
    sys1(__NR_close, fd);
}

static void log_simple(const char *msg) {
    char buf[256];
    char *p = put_ts(buf);
    p = put_str(p, msg);
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
}

static void log_raw_hex(const char *tag, const u8 *pay, i32 len) {
    char buf[640];
    char *p = put_ts(buf);
    p = put_str(p, tag);
    p = put_str(p, " len=");
    p = put_i32(p, len);
    p = put_str(p, " HEX=");
    i32 n = (len > 160) ? 160 : len;
    p = put_hex_buf(p, pay, n, 520);
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
}

static void write_nav_active_flag(i32 active) {
    i32 fd = sys3(__NR_open, (i32)FLAG_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd < 0) return;
    const char *s = active ? "1\n" : "0\n";
    sys3(__NR_write, fd, (i32)s, 2);
    sys1(__NR_close, fd);
}

static i32 read_oem_searching_flag(void) {
    i32 fd = sys3(__NR_open, (i32)SEARCH_PATH, O_RDONLY, 0);
    if (fd < 0) return 0;
    char c = 0;
    i32 n = sys3(__NR_read, fd, (i32)&c, 1);
    sys1(__NR_close, fd);
    return (n == 1 && c == '1') ? 1 : 0;
}

static void write_oem_searching_flag(i32 searching) {
    i32 fd = sys3(__NR_open, (i32)SEARCH_PATH, O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd < 0) return;
    const char *s = searching ? "1\n" : "0\n";
    sys3(__NR_write, fd, (i32)s, 2);
    sys1(__NR_close, fd);
}

static u8 read_oem_compass(void) {
    i32 fd = sys3(__NR_open, (i32)COMPASS_PATH, O_RDONLY, 0);
    if (fd < 0) return 0xFFU;
    u8 b = 0;
    i32 n = sys3(__NR_read, fd, (i32)&b, 1);
    sys1(__NR_close, fd);
    if (n == 1 && b >= 1U && b <= 0x31U) return b;
    return 0xFFU;
}

static void sleep_ms_worker(u32 ms) {
    struct timespec32 req;
    req.tv_sec = (i32)(ms / 1000U);
    req.tv_nsec = (i32)((ms % 1000U) * 1000000U);
    sys2(__NR_nanosleep, (i32)&req, 0);
}

static volatile i32 g_q_lock = 0;
static volatile i32 g_can_lock = 0;

/* B12: short pause spin, then yield via raw i386 syscall so a preempted lock holder can run.
 * No pthread/libc dependency and no new external symbol (ABI gate stays libdl.so.2 only). */
static inline void lock_backoff(void) {
    i32 i;
    for (i = 0; i < 64; i++) {
        __asm__ volatile("pause" ::: "memory");
    }
    sys0(__NR_sched_yield);
}

static inline void q_lock(void) {
    while (__sync_lock_test_and_set(&g_q_lock, 1)) {
        lock_backoff();
    }
}

static inline void q_unlock(void) {
    __sync_lock_release(&g_q_lock);
}

static inline void can_lock(void) {
    while (__sync_lock_test_and_set(&g_can_lock, 1)) {
        lock_backoff();
    }
}

static inline void can_unlock(void) {
    __sync_lock_release(&g_can_lock);
}

static i32 elapsed_ms_since(i32 sec, i32 usec, u32 threshold_ms) {
    struct timeval32 now;
    now.tv_sec = 0;
    now.tv_usec = 0;
    sys2(__NR_gettimeofday, (i32)&now, 0);

    i32 dsec = now.tv_sec - sec;
    if (dsec < 0 || dsec >= 60) return 1;
    i32 dusec = (dsec * 1000000) + (now.tv_usec - usec);
    return (dusec >= (i32)(threshold_ms * 1000U)) ? 1 : 0;
}

/* =========================================================================
 * SocketCAN can0 sender (lazy open + auto-reopen + lightweight change-dedup)
 * ========================================================================= */
static i32 g_can_fd = -1;

static i32 g_have_tx_115 = 0;
static i32 g_last_tx_115_sec = 0;
static u8  g_last_tx_115[8];

static i32 g_have_tx_123 = 0;
static i32 g_last_tx_123_sec = 0;
static u8  g_last_tx_123[8];

static i32 g_have_tx_506 = 0;
static i32 g_last_tx_506_sec = 0;
static u8  g_last_tx_506[8];

static i32 g_have_tx_114 = 0;
static i32 g_last_tx_114_sec = 0;
static i32 g_last_log_114_sec = 0;
static i32 g_last_log_114_valid = -1;
static u16 g_last_log_114_trk = 0xFFFFU;
static u8  g_last_log_114_b0 = 0xFFU;
static u8  g_last_tx_114[8];

static void reset_can_dedup(void) {
    can_lock();
    g_have_tx_115 = 0;
    g_have_tx_123 = 0;
    g_have_tx_506 = 0;
    g_have_tx_114 = 0;
    can_unlock();
}

static i32 ensure_can_open(void) {
    if (g_can_fd >= 0) return g_can_fd;

    u32 sc_args[3];
    sc_args[0] = PF_CAN;
    sc_args[1] = SOCK_RAW;
    sc_args[2] = CAN_RAW;
    i32 fd = sys2(__NR_socketcall, SYS_SOCKET, (i32)sc_args);
    if (fd < 0) {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "CAN_ERR socket err=");
        p = put_i32(p, fd);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
        return fd;
    }

    struct ifreq_min ifr;
    zero_bytes(&ifr, sizeof(ifr));
    ifr.ifr_name[0] = 'c';
    ifr.ifr_name[1] = 'a';
    ifr.ifr_name[2] = 'n';
    ifr.ifr_name[3] = '0';
    ifr.ifr_name[4] = '\0';

    i32 rc = sys3(__NR_ioctl, fd, (i32)SIOCGIFINDEX, (i32)&ifr);
    if (rc < 0) {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "CAN_ERR ioctl(SIOCGIFINDEX) err=");
        p = put_i32(p, rc);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
        sys1(__NR_close, fd);
        return rc;
    }

    struct sockaddr_can addr;
    zero_bytes(&addr, sizeof(addr));
    addr.can_family = AF_CAN;
    addr.can_ifindex = ifr.ifr_ifindex;

    sc_args[0] = (u32)fd;
    sc_args[1] = (u32)&addr;
    sc_args[2] = sizeof(addr);
    rc = sys2(__NR_socketcall, SYS_BIND, (i32)sc_args);
    if (rc < 0) {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "CAN_ERR bind(can0) err=");
        p = put_i32(p, rc);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
        sys1(__NR_close, fd);
        return rc;
    }

    g_can_fd = fd;
    {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "CAN_OK bound can0 ifindex=");
        p = put_i32(p, ifr.ifr_ifindex);
        p = put_str(p, " fd=");
        p = put_i32(p, fd);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
    return fd;
}

static void send_can_frame_dedup(u32 id, const u8 data[8], i32 force) {
    struct timeval32 now;
    now.tv_sec = 0;
    now.tv_usec = 0;
    sys2(__NR_gettimeofday, (i32)&now, 0);

    can_lock();

    i32 *p_have = 0;
    i32 *p_sec  = 0;
    u8  *p_last = 0;

    if (id == 0x115U) {
        p_have = &g_have_tx_115; p_sec = &g_last_tx_115_sec; p_last = g_last_tx_115;
    } else if (id == 0x123U) {
        p_have = &g_have_tx_123; p_sec = &g_last_tx_123_sec; p_last = g_last_tx_123;
    } else if (id == 0x506U) {
        p_have = &g_have_tx_506; p_sec = &g_last_tx_506_sec; p_last = g_last_tx_506;
    } else if (id == 0x114U) {
        p_have = &g_have_tx_114; p_sec = &g_last_tx_114_sec; p_last = g_last_tx_114;
    }

    if (!force && p_have && *p_have && bytes_eq(p_last, data, 8)) {
        i32 dt = now.tv_sec - *p_sec;
        if (dt >= 0 && dt < CAN_HEARTBEAT_SEC) {
            can_unlock();
            return;
        }
    }

    struct can_frame fr;
    zero_bytes(&fr, sizeof(fr));
    fr.can_id = id;
    fr.can_dlc = 8;
    copy_bytes(fr.data, data, 8);

    i32 wr = -1;
    i32 fd = ensure_can_open();
    if (fd >= 0) {
        wr = sys3(__NR_write, fd, (i32)&fr, (i32)sizeof(fr));
        if (wr < 0) {
            sys1(__NR_close, fd);
            g_can_fd = -1;
            fd = ensure_can_open();
            if (fd >= 0) {
                wr = sys3(__NR_write, fd, (i32)&fr, (i32)sizeof(fr));
            }
        }
    }

    if (p_have) {
        *p_have = 1;
        *p_sec = now.tv_sec;
        copy_bytes(p_last, data, 8);
    }

    can_unlock();

    /* Suppress per-second CAN 0x114 tick log spam */
    if (id == 0x114U) {
        i32 cur_valid = (data[4] == 0xFFU && data[5] == 0xFFU) ? 0 : 1;
        u16 cur_trk = (u16)(((u16)data[2] << 8) | (u16)data[3]);
        i32 dt_log = now.tv_sec - g_last_log_114_sec;
        if (!force && g_last_log_114_b0 == data[0] && g_last_log_114_valid == cur_valid &&
            g_last_log_114_trk == cur_trk && dt_log >= 0 && dt_log < 30) {
            return;
        }
        g_last_log_114_sec = now.tv_sec;
        g_last_log_114_valid = cur_valid;
        g_last_log_114_trk = cur_trk;
        g_last_log_114_b0 = data[0];
    }

    {
        char buf[192];
        char *p = put_ts(buf);
        p = put_str(p, "TX_CAN ID=0x");
        p = put_hex_digit(p, id >> 8);
        p = put_hex8(p, (u8)id);
        p = put_str(p, " DATA=");
        p = put_hex_buf(p, data, 8, 64);
        p = put_str(p, " wr=");
        p = put_i32(p, wr);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
}

/* =========================================================================
 * Private libdbus-1.so.3 session bus sender (0x49B F0/F4 & AppBootComplete)
 * ========================================================================= */
#define DBUS_BUS_SESSION        0
#define DBUS_TYPE_ARRAY         ((int)'a')
#define DBUS_TYPE_BYTE          ((int)'y')

typedef void *(*fn_dbus_bus_get_private_t)(int, void *);
typedef void  (*fn_dbus_conn_set_exit_t)(void *, int);
typedef void *(*fn_dbus_msg_new_mc_t)(const char *, const char *, const char *, const char *);
typedef void  (*fn_dbus_iter_init_app_t)(void *, void *);
typedef int   (*fn_dbus_iter_app_basic_t)(void *, int, const void *);
typedef int   (*fn_dbus_iter_open_cnt_t)(void *, int, const char *, void *);
typedef int   (*fn_dbus_iter_app_fix_t)(void *, int, const void *, int);
typedef int   (*fn_dbus_iter_close_cnt_t)(void *, void *);
typedef int   (*fn_dbus_conn_send_t)(void *, void *, u32 *);
typedef void  (*fn_dbus_conn_flush_t)(void *);
typedef int   (*fn_dbus_conn_is_conn_t)(void *);
typedef void  (*fn_dbus_conn_unref_t)(void *);
typedef void  (*fn_dbus_msg_unref_t)(void *);

static i32                       g_dbus_tried = 0;
static void                     *g_dbus_conn  = 0;
static fn_dbus_bus_get_private_t p_dbus_get_priv  = 0;
static fn_dbus_conn_set_exit_t   p_dbus_set_exit  = 0;
static fn_dbus_msg_new_mc_t      p_dbus_new_mc    = 0;
static fn_dbus_iter_init_app_t   p_dbus_iter_init = 0;
static fn_dbus_iter_app_basic_t  p_dbus_iter_basic = 0;
static fn_dbus_iter_open_cnt_t   p_dbus_iter_open = 0;
static fn_dbus_iter_app_fix_t    p_dbus_iter_fix  = 0;
static fn_dbus_iter_close_cnt_t  p_dbus_iter_cls  = 0;
static fn_dbus_conn_send_t       p_dbus_send      = 0;
static fn_dbus_conn_flush_t      p_dbus_flush     = 0;
static fn_dbus_conn_is_conn_t    p_dbus_is_conn   = 0;
static fn_dbus_conn_unref_t      p_dbus_conn_unref = 0;
static fn_dbus_msg_unref_t       p_dbus_unref     = 0;

/* Non-blocking CAN-TP pacing timestamp (MICOM single-slot queue >= 160ms) */
static i32 g_last_cantp_sent = 0;
static i32 g_last_cantp_sec  = 0;
static i32 g_last_cantp_usec = 0;

static void *resolve_dbus_sym(void *lib, const char *name) {
    void *s = dlsym(RTLD_DEFAULT, name);
    if (!s && lib) s = dlsym(lib, name);
    return s;
}

static i32 ensure_dbus_ready(void) {
    if (g_dbus_conn) {
        if (p_dbus_is_conn && !p_dbus_is_conn(g_dbus_conn)) {
            if (p_dbus_conn_unref) p_dbus_conn_unref(g_dbus_conn);
            g_dbus_conn = 0;
            log_simple("DBUS_RECONNECT disconnected session bus");
        } else {
            return 1;
        }
    }
    if (g_dbus_tried == -1) return 0;

    if (g_dbus_tried == 0) {
        g_dbus_tried = 1;
        void *lib = dlopen("libdbus-1.so.3", RTLD_LAZY);
        p_dbus_get_priv   = (fn_dbus_bus_get_private_t)resolve_dbus_sym(lib, "dbus_bus_get_private");
        p_dbus_set_exit   = (fn_dbus_conn_set_exit_t)  resolve_dbus_sym(lib, "dbus_connection_set_exit_on_disconnect");
        p_dbus_new_mc     = (fn_dbus_msg_new_mc_t)     resolve_dbus_sym(lib, "dbus_message_new_method_call");
        p_dbus_iter_init  = (fn_dbus_iter_init_app_t)  resolve_dbus_sym(lib, "dbus_message_iter_init_append");
        p_dbus_iter_basic = (fn_dbus_iter_app_basic_t) resolve_dbus_sym(lib, "dbus_message_iter_append_basic");
        p_dbus_iter_open  = (fn_dbus_iter_open_cnt_t)  resolve_dbus_sym(lib, "dbus_message_iter_open_container");
        p_dbus_iter_fix   = (fn_dbus_iter_app_fix_t)   resolve_dbus_sym(lib, "dbus_message_iter_append_fixed_array");
        p_dbus_iter_cls   = (fn_dbus_iter_close_cnt_t) resolve_dbus_sym(lib, "dbus_message_iter_close_container");
        p_dbus_send       = (fn_dbus_conn_send_t)      resolve_dbus_sym(lib, "dbus_connection_send");
        p_dbus_flush      = (fn_dbus_conn_flush_t)     resolve_dbus_sym(lib, "dbus_connection_flush");
        if (dlsym(RTLD_DEFAULT, "dbus_bus_get_private")) {
            p_dbus_is_conn    = (fn_dbus_conn_is_conn_t)dlsym(RTLD_DEFAULT, "dbus_connection_get_is_connected");
            p_dbus_conn_unref = (fn_dbus_conn_unref_t)  dlsym(RTLD_DEFAULT, "dbus_connection_unref");
        } else if (lib) {
            p_dbus_is_conn    = (fn_dbus_conn_is_conn_t)dlsym(lib, "dbus_connection_get_is_connected");
            p_dbus_conn_unref = (fn_dbus_conn_unref_t)  dlsym(lib, "dbus_connection_unref");
        }
        p_dbus_unref      = (fn_dbus_msg_unref_t)      resolve_dbus_sym(lib, "dbus_message_unref");

        if (!p_dbus_get_priv || !p_dbus_new_mc || !p_dbus_iter_init ||
            !p_dbus_iter_open || !p_dbus_iter_fix || !p_dbus_iter_cls ||
            !p_dbus_send || !p_dbus_unref) {
            g_dbus_tried = -1;
            log_simple("DBUS_ERR missing libdbus-1.so.3 symbols; D-Bus TX disabled");
            return 0;
        }
    }

    g_dbus_conn = p_dbus_get_priv(DBUS_BUS_SESSION, 0);
    if (!g_dbus_conn) {
        log_simple("DBUS_ERR dbus_bus_get_private(SESSION) returned NULL");
        return 0;
    }
    if (p_dbus_set_exit) {
        p_dbus_set_exit(g_dbus_conn, 0);
    }
    log_simple("DBUS_OK connected private session bus for 0x49B & AppBootComplete");
    return 1;
}

static void send_app_boot_complete(void) {
    i32 ok = 0;
    u8 app_id = 0x02U;

    if (ensure_dbus_ready() && p_dbus_iter_basic) {
        void *msg = p_dbus_new_mc(
            "com.lge.car.micom",
            "/System",
            "com.lge.car.micom.system",
            "LgeDBus_AppBootComplete");
        if (msg) {
            u8 iter[128] __attribute__((aligned(16)));
            zero_bytes(iter, sizeof(iter));
            p_dbus_iter_init(msg, iter);
            if (p_dbus_iter_basic(iter, DBUS_TYPE_BYTE, &app_id)) {
                if (p_dbus_send(g_dbus_conn, msg, 0)) {
                    if (p_dbus_flush) p_dbus_flush(g_dbus_conn);
                    ok = 1;
                }
            }
            p_dbus_unref(msg);
        }
    }

    {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "TX_BOOT_COMPLETE ok=");
        p = put_i32(p, ok);
        p = put_str(p, " app_id=0x02\n");
        log_line(buf, (i32)(p - buf));
    }
}

static u32 utf8_to_utf16le(const u8 *src, u32 src_len, u8 *dst, u32 max_units) {
    u32 i = 0;
    u32 n = 0;
    while (i < src_len && n < max_units) {
        u8 c = src[i];
        u32 cp = 0;
        if (c == 0) break;
        if (c < 0x80U) {
            cp = c;
            i += 1;
        } else if ((c & 0xE0U) == 0xC0U && i + 1 < src_len &&
                   (src[i + 1] & 0xC0U) == 0x80U) {
            cp = ((u32)(c & 0x1FU) << 6) | (u32)(src[i + 1] & 0x3FU);
            i += 2;
        } else if ((c & 0xF0U) == 0xE0U && i + 2 < src_len &&
                   (src[i + 1] & 0xC0U) == 0x80U && (src[i + 2] & 0xC0U) == 0x80U) {
            cp = ((u32)(c & 0x0FU) << 12) | ((u32)(src[i + 1] & 0x3FU) << 6) | (u32)(src[i + 2] & 0x3FU);
            i += 3;
        } else if ((c & 0xF8U) == 0xF0U && i + 3 < src_len) {
            cp = 0x20U;
            i += 4;
        } else {
            i += 1;
            continue;
        }
        dst[n * 2]     = (u8)(cp & 0xFFU);
        dst[n * 2 + 1] = (u8)((cp >> 8) & 0xFFU);
        n++;
    }
    return n;
}

static u32 utf8_to_u16_units(const u8 *src, u32 src_len, u16 *dst, u32 max_units) {
    u32 i = 0;
    u32 n = 0;
    while (i < src_len && n < max_units) {
        u8 c = src[i];
        u32 cp = 0;
        if (c == 0) break;
        if (c < 0x80U) {
            cp = c;
            i += 1;
        } else if ((c & 0xE0U) == 0xC0U && i + 1 < src_len &&
                   (src[i + 1] & 0xC0U) == 0x80U) {
            cp = ((u32)(c & 0x1FU) << 6) | (u32)(src[i + 1] & 0x3FU);
            i += 2;
        } else if ((c & 0xF0U) == 0xE0U && i + 2 < src_len &&
                   (src[i + 1] & 0xC0U) == 0x80U && (src[i + 2] & 0xC0U) == 0x80U) {
            cp = ((u32)(c & 0x0FU) << 12) | ((u32)(src[i + 1] & 0x3FU) << 6) | (u32)(src[i + 2] & 0x3FU);
            i += 3;
        } else if ((c & 0xF8U) == 0xF0U && i + 3 < src_len) {
            cp = 0x20U;
            i += 4;
        } else {
            i += 1;
            continue;
        }
        dst[n++] = (u16)(cp & 0xFFFFU);
    }
    return n;
}

static i32 is_cluster_printable_cp(u32 cp) {
    if (cp >= 0x21U && cp <= 0x7EU) return 1;        /* Printable ASCII */
    if (cp >= 0x00A1U && cp <= 0x02FFU) return 1;    /* Latin-1/Ext symbols (× ÷ ° · ˚ ʚ ɞ é etc.) */
    if (cp >= 0x2010U && cp <= 0x26FFU) return 1;    /* Punctuation, arrows, math, shapes, ♡ ♥ ★ ☆ ♪ ♫ */
    if (cp >= 0x3001U && cp <= 0x303FU &&
        cp != 0x3005U && cp != 0x3006U && cp != 0x3007U) return 1; /* 「」『』【】〜 (exclude 々〆〇) */
    if (cp >= 0x3131U && cp <= 0x318EU) return 1;    /* Hangul Compatibility Jamo */
    if (cp >= 0xAC00U && cp <= 0xD7A3U) return 1;    /* Hangul Syllables */
    return 0;
}

static i32 utf8_append_cp(u8 *dst, u32 dst_cap, u32 *dpos, u32 cp) {
    if (cp < 0x80U) {
        if (*dpos + 1U >= dst_cap) return 0;
        dst[(*dpos)++] = (u8)cp;
        return 1;
    } else if (cp < 0x800U) {
        if (*dpos + 2U >= dst_cap) return 0;
        dst[(*dpos)++] = (u8)(0xC0U | (cp >> 6));
        dst[(*dpos)++] = (u8)(0x80U | (cp & 0x3FU));
        return 1;
    } else if (cp < 0x10000U) {
        if (*dpos + 3U >= dst_cap) return 0;
        dst[(*dpos)++] = (u8)(0xE0U | (cp >> 12));
        dst[(*dpos)++] = (u8)(0x80U | ((cp >> 6) & 0x3FU));
        dst[(*dpos)++] = (u8)(0x80U | (cp & 0x3FU));
        return 1;
    }
    return 0;
}

/* Strictly accept ONLY strings where every char is ASCII/Hangul/space (after safe punctuation norm) */
static i32 utf8_normalize_and_check_supported(
    const u8 *src, u32 src_len, u8 *dst, u32 dst_cap, u32 *out_len)
{
    u32 i = 0U;
    u32 dpos = 0U;
    i32 has_visible = 0;

    if (!dst || dst_cap == 0U) {
        if (out_len) *out_len = 0U;
        return 0;
    }
    dst[0] = 0;
    if (out_len) *out_len = 0U;
    if (!src || src_len == 0U) return 0;

    while (i < src_len) {
        u8 c = src[i];
        u32 cp = 0U;
        if (c == 0) break;
        if (c < 0x80U) {
            cp = c;
            i += 1U;
        } else if ((c & 0xE0U) == 0xC0U && i + 1U < src_len &&
                   (src[i + 1U] & 0xC0U) == 0x80U) {
            cp = ((u32)(c & 0x1FU) << 6) | (u32)(src[i + 1U] & 0x3FU);
            i += 2U;
        } else if ((c & 0xF0U) == 0xE0U && i + 2U < src_len &&
                   (src[i + 1U] & 0xC0U) == 0x80U && (src[i + 2U] & 0xC0U) == 0x80U) {
            cp = ((u32)(c & 0x0FU) << 12) | ((u32)(src[i + 1U] & 0x3FU) << 6) | (u32)(src[i + 2U] & 0x3FU);
            i += 3U;
        } else {
            /* 4-byte UTF-8 (emoji/SMP) or invalid byte -> reject entire field */
            dst[0] = 0;
            if (out_len) *out_len = 0U;
            return 0;
        }

        if (cp == 0x2018U || cp == 0x2019U) cp = '\'';
        else if (cp == 0x201CU || cp == 0x201DU) cp = '"';
        else if (cp == 0x2013U || cp == 0x2014U) cp = '-';
        else if (cp == 0x3000U) cp = ' ';
        else if (cp >= 0xFF01U && cp <= 0xFF5EU) cp = cp - 0xFEE0U;

        if (cp == 0x20U) {
            /* allowed space, does not count as visible */
        } else if (is_cluster_printable_cp(cp)) {
            has_visible = 1;
        } else {
            /* Any unsupported char mixed in (Japanese/CJK/symbols) rejects entire field */
            dst[0] = 0;
            if (out_len) *out_len = 0U;
            return 0;
        }

        if (!utf8_append_cp(dst, dst_cap, &dpos, cp)) break;
    }

    dst[dpos] = 0;
    if (out_len) *out_len = dpos;
    return has_visible;
}

static u32 cp_vis_width(u16 cp) {
    if (cp >= 0x3000U) return 14U; /* Hangul, CJK punctuation (~27px) */
    if (cp >= 0x0080U) return 11U; /* Latin-1/Ext & BMP symbols (♡, ×, ˚, ö, ü, °, ·) */
    if (cp == 'i' || cp == 'l' || cp == 'I' || cp == '!' || cp == '|' ||
        cp == '.' || cp == ',' || cp == ':' || cp == ';' || cp == '\'' || cp == '`') {
        return 5U;                 /* ~8-10px */
    }
    if (cp == ' ' || cp == '(' || cp == ')' || cp == '[' || cp == ']' || cp == '-') {
        return 6U;                 /* ~11-13px */
    }
    if (cp == 'f' || cp == 'j' || cp == 'r' || cp == 't' ||
        cp == '/' || cp == '\\' || cp == '"') {
        return 8U;                 /* ~16-18px */
    }
    if (cp == 'm' || cp == 'w') return 13U;
    if (cp == 'M' || cp == 'W' || cp == '&' || cp == '%' || cp == '@') return 15U;
    if ((cp >= 'A' && cp <= 'Z') || (cp >= '0' && cp <= '9')) return 12U; /* ~24px */
    return 9U;                     /* lowercase a-z & misc ASCII (~18-19px) */
}

static u32 u16_slice_vis_width(const u16 *u, u32 start, u32 len) {
    u32 w = 0U;
    u32 i;
    for (i = start; i < len; i++) {
        w += cp_vis_width(u[i]);
    }
    return w;
}

static u32 fnv1a_32_update(u32 h, const u8 *d, u32 n) {
    u32 i;
    for (i = 0; i < n; i++) {
        h ^= (u32)d[i];
        h *= 16777619U;
    }
    return h;
}

/* Pure non-blocking check: returns 1 if >= CANTP_PACE_MS elapsed since last 0x49B TX */
static i32 cantp_can_send_now(void) {
    if (!g_last_cantp_sent) return 1;
    return elapsed_ms_since(g_last_cantp_sec, g_last_cantp_usec, CANTP_PACE_MS);
}

static void send_cantp_packet(const u8 *pkt, u32 pkt_len, const char *tag) {
    i32 ok = 0;
    if (ensure_dbus_ready()) {
        void *msg = p_dbus_new_mc(
            "com.lge.car.micom",
            "/Dtc",
            "com.lge.car.micom.dtc",
            "LgeDBus_CANTPSendMsg");
        if (msg) {
            u8 iter[128] __attribute__((aligned(16)));
            u8 sub[128]  __attribute__((aligned(16)));
            zero_bytes(iter, sizeof(iter));
            zero_bytes(sub, sizeof(sub));
            p_dbus_iter_init(msg, iter);
            if (p_dbus_iter_open(iter, DBUS_TYPE_ARRAY, "y", sub)) {
                const u8 *ptr = pkt;
                if (p_dbus_iter_fix(sub, DBUS_TYPE_BYTE, &ptr, (int)pkt_len)) {
                    if (p_dbus_iter_cls(iter, sub)) {
                        if (p_dbus_send(g_dbus_conn, msg, 0)) {
                            if (p_dbus_flush) p_dbus_flush(g_dbus_conn);
                            ok = 1;
                        }
                    }
                }
            }
            p_dbus_unref(msg);
        }
    }

    {
        struct timeval32 tv;
        tv.tv_sec = 0;
        tv.tv_usec = 0;
        sys2(__NR_gettimeofday, (i32)&tv, 0);
        g_last_cantp_sec = tv.tv_sec;
        g_last_cantp_usec = tv.tv_usec;
        g_last_cantp_sent = 1;
    }

    if (tag) {
        char buf[384];
        char *p = put_ts(buf);
        p = put_str(p, tag);
        p = put_str(p, " ok=");
        p = put_i32(p, ok);
        p = put_str(p, " len=");
        p = put_u32(p, pkt_len);
        p = put_str(p, " DATA=");
        p = put_hex_buf(p, pkt, (i32)pkt_len, 280);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
}

/* Exact APPNAVI_v24 0x49B Next-Turn Road Name framing (0xF0) */
static void send_cantp_0x49b_road(const u8 *road_utf8, u32 road_len) {
    u8 pkt[80];
    u32 pkt_len;

    if (road_len == 0) {
        pkt[0] = 0x04;
        pkt[1] = 0x9B;
        pkt[2] = 0x03;
        pkt[3] = 0xF0;
        pkt[4] = 0x00;
        pkt[5] = 0x00;
        pkt_len = 6;
    } else {
        u8 u16buf[MAX_ROAD_UTF16 * 2];
        u32 n_units = utf8_to_utf16le(road_utf8, road_len, u16buf, MAX_ROAD_UTF16);
        if (n_units == 0) {
            pkt[0] = 0x04;
            pkt[1] = 0x9B;
            pkt[2] = 0x03;
            pkt[3] = 0xF0;
            pkt[4] = 0x00;
            pkt[5] = 0x00;
            pkt_len = 6;
        } else {
            u32 pay_len = 1U + n_units * 2U;
            pkt[0] = 0x04;
            pkt[1] = 0x9B;
            pkt[2] = (u8)pay_len;
            pkt[3] = 0xF0;
            copy_bytes(&pkt[4], u16buf, n_units * 2U);
            pkt_len = 3U + pay_len;
        }
    }

    send_cantp_packet(pkt, pkt_len, "TX_0x49B_F0");
}

/* Exact APPNAVI_v24 0x49B Destination Name framing (0xF4 0x00) */
static void send_cantp_0x49b_dest(const u8 *dest_utf8, u32 dest_len) {
    u8 pkt[80];
    u32 pkt_len;

    if (dest_len == 0) {
        pkt[0] = 0x04;
        pkt[1] = 0x9B;
        pkt[2] = 0x03;
        pkt[3] = 0xF4;
        pkt[4] = 0x00;
        pkt[5] = 0x00;
        pkt_len = 6;
    } else {
        u8 u16buf[MAX_DEST_UTF16 * 2];
        u32 n_units = utf8_to_utf16le(dest_utf8, dest_len, u16buf, MAX_DEST_UTF16);
        if (n_units == 0) {
            pkt[0] = 0x04;
            pkt[1] = 0x9B;
            pkt[2] = 0x03;
            pkt[3] = 0xF4;
            pkt[4] = 0x00;
            pkt[5] = 0x00;
            pkt_len = 6;
        } else {
            u32 pay_len = 2U + n_units * 2U;
            pkt[0] = 0x04;
            pkt[1] = 0x9B;
            pkt[2] = (u8)pay_len;
            pkt[3] = 0xF4;
            pkt[4] = 0x00;
            copy_bytes(&pkt[5], u16buf, n_units * 2U);
            pkt_len = 3U + pay_len;
        }
    }

    send_cantp_packet(pkt, pkt_len, "TX_0x49B_F4");
}

/* Exact DH iPod 0x48F Media Title framing (opcode 0x01, UTF-16LE max 31 units -> pkt[2] <= 0x3F) */
static void build_48f_pkt_from_u16(const u16 *u, u32 n_units, u8 out[80], u32 *out_len) {
    if (!u || n_units == 0U) {
        out[0] = 0x04; out[1] = 0x8F; out[2] = 0x03;
        out[3] = 0x01; out[4] = 0x00; out[5] = 0x00;
        *out_len = 6U;
        return;
    }
    if (n_units > MAX_MEDIA_UTF16) n_units = MAX_MEDIA_UTF16;
    out[0] = 0x04;
    out[1] = 0x8F;
    out[2] = (u8)(1U + n_units * 2U);
    out[3] = 0x01;
    u32 i;
    for (i = 0; i < n_units; i++) {
        out[4U + i * 2U]      = (u8)(u[i] & 0xFFU);
        out[4U + i * 2U + 1U] = (u8)((u[i] >> 8) & 0xFFU);
    }
    *out_len = 4U + n_units * 2U;
}

static void send_cantp_0x48f_pkt(const u8 *pkt, u32 pkt_len) {
    send_cantp_packet(pkt, pkt_len, "TX_0x48F_MEDIA");
}

static void send_cantp_0x48f_silent(const u8 *pkt, u32 pkt_len) {
    send_cantp_packet(pkt, pkt_len, 0);
}

/* Exact DH CAN 0x114 iPod (0x61) builder (pure u32 math, zero 64-bit div/mod!) */
static void build_ipod_114_frame(u8 out[8], i32 valid_pos, u32 pos_sec, u16 track_num) {
    /* HU_OpState=0x61 (iPod), Tuner=0x7, Preset=0x1F -> out[1]=0xFF.
     * DH 7" cluster hides play-time when HU_Track_Number == 0xFFFF, so send valid 1-based track_num. */
    out[0] = 0x61U;
    out[1] = 0xFFU;
    if (valid_pos) {
        u16 tn = (track_num >= 1U) ? track_num : 1U;
        out[2] = (u8)((tn >> 8) & 0xFFU);
        out[3] = (u8)(tn & 0xFFU);
    } else {
        out[2] = 0xFFU;
        out[3] = 0xFFU;
    }

    u32 lo32;
    if (valid_pos) {
        u32 sec   = pos_sec % 60U;
        u32 m_tot = pos_sec / 60U;
        u32 min   = m_tot % 60U;
        u32 hr    = m_tot / 60U;
        if (hr > 62U) hr = 62U;
        lo32 = (sec << 26) | (min << 19) | (hr << 13) | 0x1FFFU;
    } else {
        lo32 = 0xFFFFE00FU;
    }
    out[4] = (u8)((lo32 >> 24) & 0xFFU);
    out[5] = (u8)((lo32 >> 16) & 0xFFU);
    out[6] = (u8)((lo32 >> 8) & 0xFFU);
    out[7] = (u8)(lo32 & 0xFFU);
}

/* =========================================================================
 * Minimal Protobuf Wire Decoder (AAP v1 0x8003-0x8005 & v1.6 0x8006-0x8007)
 * ========================================================================= */
static i32 pb_read_varint(const u8 *buf, i32 len, i32 *pos, u64 *out) {
    u64 val = 0;
    u32 shift = 0;
    while (*pos < len && shift <= 63U) {
        u8 b = buf[(*pos)++];
        val |= ((u64)(b & 0x7FU)) << shift;
        if ((b & 0x80U) == 0) {
            *out = val;
            return 1;
        }
        shift += 7U;
    }
    return 0;
}

static i32 pb_skip(const u8 *buf, i32 len, i32 *pos, u32 wtype) {
    u64 v = 0;
    if (wtype == 0) {
        return pb_read_varint(buf, len, pos, &v);
    } else if (wtype == 1) {
        if (*pos + 8 > len) return 0;
        *pos += 8;
        return 1;
    } else if (wtype == 2) {
        if (!pb_read_varint(buf, len, pos, &v)) return 0;
        if (v > (u64)(len - *pos)) return 0;
        *pos += (i32)v;
        return 1;
    } else if (wtype == 5) {
        if (*pos + 4 > len) return 0;
        *pos += 4;
        return 1;
    }
    return 0;
}

static void pb_copy_str(const u8 *src, u32 slen, u8 *dst, u32 dst_cap, u32 *out_len) {
    u32 n = (slen > dst_cap - 1U) ? (dst_cap - 1U) : slen;
    if (n > 0) copy_bytes(dst, src, n);
    dst[n] = 0;
    *out_len = n;
}

/* =========================================================================
 * Android Auto -> DH Gen4 Supervision Cluster & HUD TBT State & Encoder
 * ========================================================================= */
/* AA v1 TurnSide */
#define TS_LEFT        1
#define TS_RIGHT       2
#define TS_UNSPEC      3

/* AA v1 NextTurnEnum */
#define TE_UNKNOWN     0
#define TE_DEPART      1
#define TE_NAME_CHANGE 2
#define TE_SLIGHT_TURN 3
#define TE_TURN        4
#define TE_SHARP_TURN  5
#define TE_U_TURN      6
#define TE_ON_RAMP     7
#define TE_OFF_RAMP    8
#define TE_FORK        9
#define TE_MERGE       10
#define TE_RB_ENTER    11
#define TE_RB_EXIT     12
#define TE_RB_ENT_EXIT 13
#define TE_STRAIGHT    14
#define TE_FERRY_BOAT  16
#define TE_FERRY_TRAIN 17
#define TE_DEST        19

/* AA DistanceUnit / DistanceDisplayUnit */
#define DU_METERS      1
#define DU_KM          2
#define DU_KM_P1       3
#define DU_MILES       4
#define DU_MILES_P1    5
#define DU_FEET        6
#define DU_YARDS       7

/* Bridge state */
static volatile void *g_nav_ep     = 0;
static volatile void *g_started_ep = 0;

static i32 g_nav_active         = 0;
static i32 g_oem_navi_took_over = 0;
static i32 g_boot_complete_sent = 0;
static i32 g_have_turn          = 0;
static i32 g_have_dist          = 0;

static i32 g_use_v2_maneuver    = 0;
static u32 g_v2_maneuver_type   = 0;
static i32 g_v2_raw_count       = 0;
static i32 g_v2_dist_raw_cnt    = 0;

static u32 g_turn_side  = TS_UNSPEC;
static u32 g_turn_event = TE_UNKNOWN;
static u32 g_turn_num   = 0;
static u32 g_turn_angle = 0;

static u8  g_road_utf8[MAX_ROAD_UTF8];
static u32 g_road_len = 0;
static u8  g_last_road_utf8[MAX_ROAD_UTF8];
static u32 g_last_road_len = 0;
static i32 g_last_road_sent = 0;

static u8  g_dest_utf8[MAX_ROAD_UTF8];
static u32 g_dest_len = 0;
static u8  g_last_dest_utf8[MAX_ROAD_UTF8];
static u32 g_last_dest_len = 0;
static i32 g_last_dest_sent = 0;
static i32 g_dest_dirty = 0;
static i32 g_have_real_dest = 0;

static u32 g_dist_m     = 0;
static u32 g_time_sec   = 0;

static i32 g_have_dest_506      = 0;
static u32 g_last_dest_m        = 0;
static i32 g_last_have_dest_sec = 0;
static u32 g_last_dest_sec      = 0;

static void reset_turn_dist_state(void) {
    g_have_turn          = 0;
    g_have_dist          = 0;
    g_use_v2_maneuver    = 0;
    g_v2_maneuver_type   = 0;
    g_turn_side          = TS_UNSPEC;
    g_turn_event         = TE_UNKNOWN;
    g_turn_num           = 0;
    g_turn_angle         = 0;
    g_road_len           = 0;
    g_dest_len           = 0;
    g_dist_m             = 0;
    g_time_sec           = 0;
    g_have_dest_506      = 0;
    g_last_dest_m        = 0;
    g_last_have_dest_sec = 0;
    g_last_dest_sec      = 0;
}

/* Async CAN-TP & debounce worker state (ALL D-Bus calls happen on worker when running) */
static volatile i32 g_worker_started = 0; /* 0=uninit, 1=running, 2=starting, -1=unavailable */
static volatile i32 g_q_boot_complete = 0;

static volatile i32 g_q_f0_dirty = 0;
static u32          g_q_f0_len = 0;
static u8           g_q_f0_utf8[MAX_ROAD_UTF8];

static volatile i32 g_q_f4_dirty = 0;
static u32          g_q_f4_len = 0;
static u8           g_q_f4_utf8[MAX_ROAD_UTF8];

static volatile i32   g_pending_clear = 0;
static volatile i32   g_need_reconnect_idle_clear = 0;
static i32            g_clear_req_sec = 0;
static i32          g_clear_req_usec = 0;

/* F4 persistence state (reconfirm 1.5s after initial F4, keepalive every 15s) */
static i32          g_have_f4_tx = 0;
static i32          g_last_f4_tx_sec = 0;
static i32          g_last_f4_tx_usec = 0;
static i32          g_f4_reconfirm_pending = 0;
static i32          g_f4_reconfirm_armed = 0;

/* OEM takeover guidance TTS suppression state (suppress trailing Naver bump alert) */
static volatile i32 g_suppress_aa_guidance = 0;
static i32          g_oem_takeover_sec = 0;
static i32          g_oem_takeover_usec = 0;
static volatile i32 g_suppressed_guid_active = 0;
static volatile i32 g_suppressed_guid_sid = -1;

/* OEM route-search pause state (cluster shows "경로 탐색중" only during 0x115=0x09) */
static volatile i32 g_oem_searching_seen = 0;
static i32          g_oem_search_sec = 0;
static i32          g_oem_search_usec = 0;

/* AA -> Cluster iPod (0x61 / 0x48F) media bridge state */
static volatile void *g_media_ep             = 0;
static volatile i32   g_media_cluster_active = 0;
static u32            g_media_state          = 1U; /* 1=STOPPED, 2=PLAYING, 3=PAUSED */
static u32            g_media_pos_sec        = 0U;
static i32            g_media_have_pos       = 0;
static u32            g_media_duration_sec   = 0U;
static u8             g_media_disp_utf8[MAX_MEDIA_UTF8];
static u32            g_media_disp_len        = 0U;
static u16            g_marquee_u16[MARQUEE_MAX_CHARS];
static u32            g_marquee_len           = 0U;
static u32            g_marquee_offset        = 0U;
static i32            g_marquee_scroll_needed = 0;
static i32            g_marquee_phase         = 0; /* 0=HOLD_START, 1=SCROLLING, 2=HOLD_END */
static i32            g_marquee_ts_sec        = 0;
static i32            g_marquee_ts_usec       = 0;

static u32            g_hist_hashes[MEDIA_HIST_MAX];
static u32            g_hist_len              = 0U;
static u32            g_hist_idx              = 0U;
static u16            g_media_track_num       = 0U;

static u8             g_media_playlist_utf8[MAX_MEDIA_UTF8];
static u32            g_media_playlist_len    = 0U;
static u8             g_media_source_utf8[MAX_ROAD_UTF8];
static u32            g_media_source_len      = 0U;
static i32            g_have_prev_key         = 0;
static i32            g_prev_key_sec          = 0;
static i32            g_prev_key_usec         = 0;

static u32            g_last_mstat_state     = 0xFFU;
static u32            g_last_mstat_pos       = 0xFFFFFFFFU;
static i32            g_last_mstat_active    = -1;
static i32            g_last_mstat_log_sec   = 0;

static u32            g_last_rw114_state     = 0xFFU;
static i32            g_last_rw114_valid     = -1;
static u16            g_last_rw114_track     = 0xFFFFU;
static i32            g_last_rw114_log_sec   = 0;

static volatile i32   g_q_48f_dirty          = 0;
static u8             g_q_48f_pkt[80];
static u32            g_q_48f_len            = 0U;
static i32            g_last_48f_sent        = 0;
static u8             g_last_48f_pkt[80];
static u32            g_last_48f_len         = 0U;

/* Tracked PF_CAN socket fds opened by AppProjection (libDHAVN_QCANController) */
static u32   g_app_can_fd_bits[16];
static u32   g_bridge_fake_serial   = 0x71000000U;

static void emit_active_tbt(i32 send_road_if_changed);
static void emit_active_506(u32 dest_dist_m, i32 have_time, u32 dest_time_sec);
static i32  ensure_cantp_worker(void);

static i32 is_unknown_song_u16(const u8 *u16_bytes, u32 nbytes) {
    /* "알 수 없음" (12 bytes UTF-16LE) */
    static const u8 unk_ko[12] = {
        0x4c, 0xc5, 0x20, 0x00, 0x18, 0xc2, 0x20, 0x00, 0xc6, 0xc5, 0x4c, 0xc7
    };
    /* "Unknown" (14 bytes UTF-16LE) */
    static const u8 unk_en[14] = {
        0x55, 0x00, 0x6e, 0x00, 0x6b, 0x00, 0x6e, 0x00, 0x6f, 0x00, 0x77, 0x00, 0x6e, 0x00
    };
    if (nbytes == 12U && bytes_eq(u16_bytes, unk_ko, 12U)) return 1;
    if (nbytes == 14U && bytes_eq(u16_bytes, unk_en, 14U)) return 1;
    return 0;
}

static i32 update_track_history_locked(u32 song_hash, i32 is_prev_hint) {
    if (g_hist_len == 0U) {
        g_hist_hashes[0] = song_hash;
        g_hist_len = 1U;
        g_hist_idx = 0U;
        g_media_track_num = 1U;
        return 1;
    }
    if (g_hist_hashes[g_hist_idx] == song_hash) {
        return 0;
    }
    if (g_hist_idx > 0U && g_hist_hashes[g_hist_idx - 1U] == song_hash) {
        g_hist_idx--;
        g_media_track_num = (u16)(g_hist_idx + 1U);
        return 1;
    }
    if (g_hist_idx + 1U < g_hist_len && g_hist_hashes[g_hist_idx + 1U] == song_hash) {
        g_hist_idx++;
        g_media_track_num = (u16)(g_hist_idx + 1U);
        return 1;
    }
    u32 k;
    for (k = 0; k < g_hist_len; k++) {
        if (g_hist_hashes[k] == song_hash) {
            g_hist_idx = k;
            g_media_track_num = (u16)(k + 1U);
            return 1;
        }
    }
    if (is_prev_hint && g_hist_idx == 0U) {
        u32 new_len = (g_hist_len < MEDIA_HIST_MAX) ? (g_hist_len + 1U) : MEDIA_HIST_MAX;
        for (k = new_len - 1U; k > 0U; k--) {
            g_hist_hashes[k] = g_hist_hashes[k - 1U];
        }
        g_hist_hashes[0] = song_hash;
        g_hist_len = new_len;
        g_hist_idx = 0U;
        g_media_track_num = 1U;
        return 0;
    }
    if (g_hist_idx + 1U < MEDIA_HIST_MAX) {
        g_hist_idx++;
        g_hist_hashes[g_hist_idx] = song_hash;
        g_hist_len = g_hist_idx + 1U;
        g_media_track_num = (u16)(g_hist_idx + 1U);
    } else {
        for (k = 0; k + 1U < MEDIA_HIST_MAX; k++) {
            g_hist_hashes[k] = g_hist_hashes[k + 1U];
        }
        g_hist_hashes[MEDIA_HIST_MAX - 1U] = song_hash;
        g_hist_idx = MEDIA_HIST_MAX - 1U;
        g_hist_len = MEDIA_HIST_MAX;
        g_media_track_num++;
        if (g_media_track_num > 9999U) g_media_track_num = 1U;
    }
    return 1;
}

static void emit_media_114_now(i32 force) {
    i32 active = 0;
    i32 valid_pos = 0;
    u32 pos_sec = 0U;
    u16 track_num = 0U;
    q_lock();
    active = g_media_cluster_active;
    valid_pos = (g_media_have_pos && g_media_state != 1U) ? 1 : 0;
    pos_sec = g_media_pos_sec;
    track_num = g_media_track_num;
    q_unlock();
    if (!active) return;

    u8 f114[8];
    build_ipod_114_frame(f114, valid_pos, pos_sec, track_num);
    send_can_frame_dedup(0x114U, f114, force);
}

static i32 queue_48f_pkt(const u8 *pkt, u32 pkt_len, i32 force) {
    if (!pkt || pkt_len == 0U || pkt_len > sizeof(g_q_48f_pkt)) return 0;
    q_lock();
    if (!force && g_last_48f_sent && pkt_len == g_last_48f_len &&
        bytes_eq(pkt, g_last_48f_pkt, pkt_len)) {
        q_unlock();
        return 0;
    }
    copy_bytes(g_last_48f_pkt, pkt, pkt_len);
    g_last_48f_len = pkt_len;
    g_last_48f_sent = 1;
    q_unlock();

    if (ensure_cantp_worker()) {
        q_lock();
        copy_bytes(g_q_48f_pkt, pkt, pkt_len);
        g_q_48f_len = pkt_len;
        g_q_48f_dirty = 1;
        q_unlock();
    } else if (cantp_can_send_now()) {
        send_cantp_0x48f_pkt(pkt, pkt_len);
    }
    return 1;
}

static i32 is_oem_searching_paused(void) {
    if (!read_oem_searching_flag()) return 0;
    struct timeval32 tv;
    tv.tv_sec = 0;
    tv.tv_usec = 0;
    sys2(__NR_gettimeofday, (i32)&tv, 0);
    i32 log_start = 0;
    i32 log_timeout = 0;
    i32 paused = 1;
    q_lock();
    if (!g_oem_searching_seen) {
        g_oem_search_sec = tv.tv_sec;
        g_oem_search_usec = tv.tv_usec;
        g_oem_searching_seen = 1;
        log_start = 1;
    } else if (elapsed_ms_since(g_oem_search_sec, g_oem_search_usec, OEM_SEARCH_MAX_MS)) {
        log_timeout = 1;
        paused = 0;
    }
    q_unlock();
    if (log_start) log_simple("OEM_SEARCH_START_DETECTED");
    if (log_timeout) {
        write_oem_searching_flag(0);
        log_simple("OEM_SEARCH_TIMEOUT_20S");
    }
    return paused;
}

static void restore_aa_tbt_after_oem_search(void) {
    log_simple("RESTORE_AA_TBT_AFTER_OEM_SEARCH");
    reset_can_dedup();
    emit_active_tbt(0);
    i32 emit506 = 0;
    u32 dm = 0U;
    i32 ht = 0;
    u32 dt = 0U;
    q_lock();
    if (g_nav_active && g_have_dest_506) {
        emit506 = 1;
        dm = g_last_dest_m;
        ht = g_last_have_dest_sec;
        dt = g_last_dest_sec;
    }
    q_unlock();
    if (emit506) {
        emit_active_506(dm, ht, dt);
    }
    q_lock();
    if (g_nav_active && !g_oem_navi_took_over && !g_pending_clear) {
        if (g_last_road_sent) {
            if (g_last_road_len > 0U) copy_bytes(g_q_f0_utf8, g_last_road_utf8, g_last_road_len);
            g_q_f0_utf8[g_last_road_len] = 0;
            g_q_f0_len = g_last_road_len;
            g_q_f0_dirty = 1;
        }
        if (g_last_dest_sent && g_last_dest_len > 0U) {
            copy_bytes(g_q_f4_utf8, g_last_dest_utf8, g_last_dest_len);
            g_q_f4_utf8[g_last_dest_len] = 0;
            g_q_f4_len = g_last_dest_len;
            g_q_f4_dirty = 1;
            g_f4_reconfirm_armed = 0;
            g_f4_reconfirm_pending = 0;
        }
    }
    q_unlock();
}

static i32 is_aa_guidance_suppressed(void) {
    i32 sup = 0;
    i32 sec = 0, usec = 0;
    q_lock();
    sup = g_suppress_aa_guidance;
    sec = g_oem_takeover_sec;
    usec = g_oem_takeover_usec;
    q_unlock();
    if (!sup) return 0;
    if (elapsed_ms_since(sec, usec, GUIDANCE_SUPPRESS_MS)) {
        q_lock();
        g_suppress_aa_guidance = 0;
        q_unlock();
        return 0;
    }
    return 1;
}

typedef int (*fn_pthread_create_t)(u32 *, const void *, void *(*)(void *), void *);
typedef int (*fn_pthread_detach_t)(u32);

static void emit_idle_can_and_flag(const char *reason) {
    static const u8 idle_115[8] = { 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xf0 };
    static const u8 idle_123[8] = { 0x00, 0x00, 0x00, 0x00, 0xff, 0xff, 0x0f, 0x64 };
    u8 idle_506[8] = { 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x0f, 0x00 };
    idle_506[3] = read_oem_compass();

    log_simple(reason);
    send_can_frame_dedup(0x115U, idle_115, 1);
    send_can_frame_dedup(0x123U, idle_123, 1);
    send_can_frame_dedup(0x506U, idle_506, 1);
    /* Intentionally NOT sending 0x1E5 -> preserve stock AppNavi speed limit/camera/bump alerts! */
    write_nav_active_flag(0);
}

static void *cantp_worker_thread(void *arg) {
    (void)arg;
    log_simple("CANTP_WORKER_STARTED");
    for (;;) {
        i32 do_clear = 0;
        q_lock();
        if (g_pending_clear && elapsed_ms_since(g_clear_req_sec, g_clear_req_usec, INACTIVE_DEBOUNCE_MS)) {
            g_pending_clear = 0;
            if (g_nav_active && !g_oem_navi_took_over) {
                g_nav_active = 0;
                reset_turn_dist_state();
                g_last_road_len = 0;
                g_last_road_sent = 0;
                g_last_dest_len = 0;
                g_last_dest_sent = 0;
                g_dest_dirty = 0;
                g_have_real_dest = 0;
                g_have_f4_tx = 0;
                g_f4_reconfirm_pending = 0;
                g_f4_reconfirm_armed = 0;
                g_q_f0_dirty = 1; g_q_f0_len = 0; g_q_f0_utf8[0] = 0;
                g_q_f4_dirty = 1; g_q_f4_len = 0; g_q_f4_utf8[0] = 0;
                do_clear = 1;
            }
        }
        q_unlock();

        if (do_clear) {
            emit_idle_can_and_flag("CLEAR_ON_0x8003_INACTIVE_DEBOUNCED");
        }

        i32 do_boot = 0;
        q_lock();
        if (g_q_boot_complete) {
            g_q_boot_complete = 0;
            do_boot = 1;
        }
        q_unlock();

        if (do_boot) {
            send_app_boot_complete();
        }

        i32 oem_srch = 0;
        i32 worker_nav_on = 0;
        i32 worker_took = 0;
        i32 worker_pending = 0;
        q_lock();
        worker_nav_on = g_nav_active;
        worker_took = g_oem_navi_took_over;
        worker_pending = g_pending_clear;
        q_unlock();
        if (worker_nav_on && !worker_took && !worker_pending) {
            oem_srch = is_oem_searching_paused();
            if (!oem_srch) {
                i32 was_searching = 0;
                q_lock();
                if (g_oem_searching_seen) {
                    g_oem_searching_seen = 0;
                    was_searching = 1;
                }
                q_unlock();
                if (was_searching) restore_aa_tbt_after_oem_search();
            }
        }

        if (cantp_can_send_now()) {
            i32 send_kind = 0; /* 1=F0, 2=F4, 3=F4_RECONFIRM, 4=F4_KEEPALIVE, 5=0x48F_MEDIA, 6=0x48F_MARQUEE */
            u8  local_buf[MAX_ROAD_UTF8];
            u32 local_len = 0;

            q_lock();
            if (!oem_srch && g_q_f0_dirty) {
                send_kind = 1;
                local_len = g_q_f0_len;
                if (local_len > 0) copy_bytes(local_buf, g_q_f0_utf8, local_len);
                local_buf[local_len] = 0;
                g_q_f0_dirty = 0;
            } else if (!oem_srch && g_q_f4_dirty) {
                send_kind = 2;
                local_len = g_q_f4_len;
                if (local_len > 0) copy_bytes(local_buf, g_q_f4_utf8, local_len);
                local_buf[local_len] = 0;
                g_q_f4_dirty = 0;
            } else if (g_q_48f_dirty) {
                send_kind = 5;
                local_len = g_q_48f_len;
                if (local_len > 0 && local_len <= sizeof(local_buf)) {
                    copy_bytes(local_buf, g_q_48f_pkt, local_len);
                } else {
                    local_len = 0;
                }
                g_q_48f_dirty = 0;
            } else if (!oem_srch && g_nav_active && !g_oem_navi_took_over && !g_pending_clear &&
                       g_last_dest_sent && g_last_dest_len > 0U && g_have_f4_tx) {
                if (g_f4_reconfirm_pending &&
                    elapsed_ms_since(g_last_f4_tx_sec, g_last_f4_tx_usec, F4_RECONFIRM_MS)) {
                    g_f4_reconfirm_pending = 0;
                    send_kind = 3;
                    local_len = g_last_dest_len;
                    copy_bytes(local_buf, g_last_dest_utf8, local_len);
                    local_buf[local_len] = 0;
                } else if (elapsed_ms_since(g_last_f4_tx_sec, g_last_f4_tx_usec, F4_KEEPALIVE_MS)) {
                    send_kind = 4;
                    local_len = g_last_dest_len;
                    copy_bytes(local_buf, g_last_dest_utf8, local_len);
                    local_buf[local_len] = 0;
                }
            } else if (g_media_cluster_active && g_media_state == 2U &&
                       g_marquee_scroll_needed && g_marquee_len > 0U) {
                u32 wait_ms = (g_marquee_phase == 0) ? MARQUEE_HOLD_START_MS :
                              (g_marquee_phase == 2) ? MARQUEE_HOLD_END_MS :
                              MARQUEE_STEP_MS;
                if (elapsed_ms_since(g_marquee_ts_sec, g_marquee_ts_usec, wait_ms)) {
                    if (g_marquee_phase == 2) {
                        g_marquee_offset = 0U;
                        g_marquee_phase = 0;
                    } else {
                        u32 step = (g_marquee_offset < g_marquee_len &&
                                    g_marquee_u16[g_marquee_offset] >= 0x0080U) ? 1U : 2U;
                        if (g_marquee_offset + step >= g_marquee_len) {
                            g_marquee_offset = g_marquee_len - 1U;
                        } else {
                            g_marquee_offset += step;
                        }
                        if ((u16_slice_vis_width(g_marquee_u16, g_marquee_offset, g_marquee_len) <= MARQUEE_END_WIDTH &&
                             (g_marquee_len - g_marquee_offset) <= MAX_MEDIA_UTF16) ||
                            g_marquee_offset + 1U >= g_marquee_len) {
                            g_marquee_phase = 2;
                        } else {
                            g_marquee_phase = 1;
                        }
                    }
                    struct timeval32 mqtv;
                    mqtv.tv_sec = 0;
                    mqtv.tv_usec = 0;
                    sys2(__NR_gettimeofday, (i32)&mqtv, 0);
                    g_marquee_ts_sec = mqtv.tv_sec;
                    g_marquee_ts_usec = mqtv.tv_usec;

                    u32 rem = g_marquee_len - g_marquee_offset;
                    u32 pkt_len = 0U;
                    build_48f_pkt_from_u16(&g_marquee_u16[g_marquee_offset], rem, local_buf, &pkt_len);
                    local_len = pkt_len;
                    copy_bytes(g_last_48f_pkt, local_buf, pkt_len);
                    g_last_48f_len = pkt_len;
                    g_last_48f_sent = 1;
                    send_kind = 6;
                }
            }
            q_unlock();

            if (send_kind == 1) {
                send_cantp_0x49b_road(local_buf, local_len);
            } else if (send_kind == 5) {
                if (local_len > 0U) send_cantp_0x48f_pkt(local_buf, local_len);
            } else if (send_kind == 6) {
                if (local_len > 0U) send_cantp_0x48f_silent(local_buf, local_len);
            } else if (send_kind >= 2) {
                if (send_kind == 3) {
                    log_simple("TX_0x49B_F4_RECONFIRM");
                } else if (send_kind == 4) {
                    log_simple("TX_0x49B_F4_KEEPALIVE");
                }
                send_cantp_0x49b_dest(local_buf, local_len);
                if (local_len > 0U) {
                    struct timeval32 f4tv;
                    f4tv.tv_sec = 0;
                    f4tv.tv_usec = 0;
                    sys2(__NR_gettimeofday, (i32)&f4tv, 0);
                    q_lock();
                    g_last_f4_tx_sec = f4tv.tv_sec;
                    g_last_f4_tx_usec = f4tv.tv_usec;
                    g_have_f4_tx = 1;
                    if (send_kind == 2 && !g_f4_reconfirm_armed) {
                        g_f4_reconfirm_pending = 1;
                        g_f4_reconfirm_armed = 1;
                    }
                    q_unlock();
                }
            }
        }

        sleep_ms_worker(WORKER_TICK_MS);
    }
    return 0;
}

static i32 ensure_cantp_worker(void) {
    i32 st;
    q_lock();
    st = g_worker_started;
    if (st == 0) {
        g_worker_started = 2; /* starting */
    }
    q_unlock();

    if (st == 1) return 1;
    if (st != 0) return 0;

    void *pc_sym = dlsym(RTLD_DEFAULT, "pthread_create");
    void *pd_sym = dlsym(RTLD_DEFAULT, "pthread_detach");
    if (!pc_sym) {
        void *lp = dlopen("libpthread.so.0", RTLD_LAZY);
        if (lp) {
            pc_sym = dlsym(lp, "pthread_create");
            if (!pd_sym) pd_sym = dlsym(lp, "pthread_detach");
        }
    }

    if (!pc_sym) {
        q_lock();
        g_worker_started = -1;
        q_unlock();
        log_simple("CANTP_WORKER_ERR pthread_create not found; falling back to sync");
        return 0;
    }

    fn_pthread_create_t p_create = (fn_pthread_create_t)pc_sym;
    fn_pthread_detach_t p_detach = (fn_pthread_detach_t)pd_sym;
    u32 tid = 0;
    int rc = p_create(&tid, 0, cantp_worker_thread, 0);
    if (rc != 0) {
        q_lock();
        g_worker_started = -1;
        q_unlock();
        log_simple("CANTP_WORKER_ERR pthread_create failed; falling back to sync");
        return 0;
    }
    if (p_detach) {
        p_detach(tid);
    }

    q_lock();
    g_worker_started = 1;
    q_unlock();
    return 1;
}

static void queue_boot_complete(void) {
    if (ensure_cantp_worker()) {
        q_lock();
        g_q_boot_complete = 1;
        q_unlock();
    } else {
        send_app_boot_complete();
    }
}

static void queue_f0(const u8 *utf8, u32 len) {
    if (len >= MAX_ROAD_UTF8) len = MAX_ROAD_UTF8 - 1U;
    if (ensure_cantp_worker()) {
        q_lock();
        if (len > 0) copy_bytes(g_q_f0_utf8, utf8, len);
        g_q_f0_utf8[len] = 0;
        g_q_f0_len = len;
        g_q_f0_dirty = 1;
        q_unlock();
    } else {
        send_cantp_0x49b_road(utf8, len);
    }
}

static void queue_f4(const u8 *utf8, u32 len) {
    if (len >= MAX_ROAD_UTF8) len = MAX_ROAD_UTF8 - 1U;
    if (ensure_cantp_worker()) {
        q_lock();
        if (len > 0) copy_bytes(g_q_f4_utf8, utf8, len);
        g_q_f4_utf8[len] = 0;
        g_q_f4_len = len;
        g_q_f4_dirty = 1;
        q_unlock();
    } else if (cantp_can_send_now()) {
        send_cantp_0x49b_dest(utf8, len);
    }
}

static void emit_oem_wakeup_burst(void) {
    static const u8 wake_115[8] = { 0x08, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00, 0xf0 };
    u8 wake_506[8] = { 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0x0f, 0x00 };
    static const u8 wake_123[8] = { 0x00, 0x00, 0x00, 0x00, 0xff, 0xff, 0x0f, 0x64 };
    wake_506[3] = read_oem_compass();
    send_can_frame_dedup(0x115U, wake_115, 1);
    send_can_frame_dedup(0x506U, wake_506, 1);
    send_can_frame_dedup(0x123U, wake_123, 1);
}

static i32 emit_road_if_changed(void) {
    u8 road[MAX_ROAD_UTF8];
    u32 len = 0U;
    i32 changed = 0;
    q_lock();
    len = g_road_len;
    if (len >= MAX_ROAD_UTF8) len = MAX_ROAD_UTF8 - 1U;
    if (len > 0U) copy_bytes(road, g_road_utf8, len);
    road[len] = 0;
    if (!g_last_road_sent ||
        len != g_last_road_len ||
        (len > 0U && !bytes_eq(road, g_last_road_utf8, len))) {
        if (len > 0U) copy_bytes(g_last_road_utf8, road, len);
        g_last_road_utf8[len] = 0;
        g_last_road_len = len;
        g_last_road_sent = 1;
        changed = 1;
    }
    q_unlock();
    if (changed) {
        queue_f0(road, len);
        return 1;
    }
    return 0;
}

static void set_dest_if_changed(const u8 *utf8, u32 len) {
    if (len == 0U) return;
    if (len >= MAX_ROAD_UTF8) len = MAX_ROAD_UTF8 - 1U;
    q_lock();
    if (g_last_dest_sent && len == g_last_dest_len && bytes_eq(utf8, g_last_dest_utf8, len)) {
        q_unlock();
        return;
    }
    if (g_dest_dirty && len == g_dest_len && bytes_eq(utf8, g_dest_utf8, len)) {
        q_unlock();
        return;
    }
    copy_bytes(g_dest_utf8, utf8, len);
    g_dest_utf8[len] = 0;
    g_dest_len = len;
    g_dest_dirty = 1;
    q_unlock();
}

static void maybe_emit_dest(void) {
    u8 dest[MAX_ROAD_UTF8];
    u32 len = 0U;
    i32 have_dest = 0;
    q_lock();
    if (g_dest_dirty && g_dest_len > 0U) {
        len = g_dest_len;
        if (len >= MAX_ROAD_UTF8) len = MAX_ROAD_UTF8 - 1U;
        copy_bytes(dest, g_dest_utf8, len);
        dest[len] = 0;
        copy_bytes(g_last_dest_utf8, dest, len);
        g_last_dest_utf8[len] = 0;
        g_last_dest_len = len;
        g_last_dest_sent = 1;
        g_dest_dirty = 0;
        have_dest = 1;
    }
    q_unlock();
    if (have_dest) queue_f4(dest, len);
}

static void emit_idle_clear(const char *reason) {
    i32 have_worker = ensure_cantp_worker();
    q_lock();
    g_pending_clear = 0;
    g_last_road_len = 0;
    g_last_road_sent = 0;
    g_last_dest_len = 0;
    g_last_dest_sent = 0;
    g_dest_dirty = 0;
    g_have_real_dest = 0;
    g_have_f4_tx = 0;
    g_f4_reconfirm_pending = 0;
    g_f4_reconfirm_armed = 0;
    if (have_worker) {
        g_q_f0_dirty = 1; g_q_f0_len = 0; g_q_f0_utf8[0] = 0;
        g_q_f4_dirty = 1; g_q_f4_len = 0; g_q_f4_utf8[0] = 0;
    }
    q_unlock();

    emit_idle_can_and_flag(reason);

    if (!have_worker) {
        send_cantp_0x49b_road(0, 0);
    }
}

static void map_roundabout_to_dh(u32 tnum, u32 tangle, u8 *icon_far, i32 *allow_close) {
    if (tangle >= 315U || (tangle > 0U && tangle <= 45U)) {
        *icon_far = 0x62;
    } else if (tangle > 45U && tangle <= 115U) {
        *icon_far = 0x63;
    } else if (tangle > 115U && tangle <= 165U) {
        *icon_far = 0x66;
    } else if (tangle > 165U && tangle <= 215U) {
        *icon_far = 0x60;
    } else if (tangle > 215U && tangle <= 265U) {
        *icon_far = 0x68;
    } else if (tangle > 265U && tangle < 315U) {
        *icon_far = 0x67;
    } else if (tnum == 1U) {
        *icon_far = 0x63;
    } else if (tnum == 2U) {
        *icon_far = 0x60;
    } else if (tnum == 3U) {
        *icon_far = 0x67;
    } else if (tnum >= 4U) {
        *icon_far = 0x6a;
    } else {
        *icon_far = 0x60;
    }
    *allow_close = 0;
}

static void map_aa_turn_to_dh(u32 te, u32 ts, u32 tnum, u32 tangle,
                              u8 *icon_far, i32 *allow_close, u8 *angle_step)
{
    *allow_close = 0;
    *angle_step = 0x00;

    switch (te) {
    case TE_STRAIGHT:
    case TE_DEPART:
    case TE_NAME_CHANGE:
        *icon_far = 0x41; *allow_close = 1; *angle_step = 0x00; return;
    case TE_SLIGHT_TURN:
        if (ts == TS_RIGHT) { *icon_far = 0x42; *angle_step = 0x06; }
        else if (ts == TS_LEFT) { *icon_far = 0x47; *angle_step = 0x2a; }
        else { *icon_far = 0x41; *angle_step = 0x00; }
        *allow_close = 1; return;
    case TE_TURN:
        if (ts == TS_RIGHT) { *icon_far = 0x43; *angle_step = 0x0c; }
        else if (ts == TS_LEFT) { *icon_far = 0x46; *angle_step = 0x24; }
        else { *icon_far = 0x41; *angle_step = 0x00; }
        *allow_close = 1; return;
    case TE_SHARP_TURN:
        if (ts == TS_RIGHT) { *icon_far = 0x44; *angle_step = 0x12; }
        else if (ts == TS_LEFT) { *icon_far = 0x48; *angle_step = 0x1e; }
        else { *icon_far = 0x41; *angle_step = 0x00; }
        *allow_close = 1; return;
    case TE_U_TURN:
        *icon_far = (ts == TS_RIGHT) ? 0x4a : 0x45; *allow_close = 0; *angle_step = 0x18; return;
    case TE_ON_RAMP:
    case TE_OFF_RAMP:
    case TE_FORK:
        if (ts == TS_RIGHT) { *icon_far = 0xa0; *angle_step = 0x06; }
        else { *icon_far = 0xa3; *angle_step = 0x2a; }
        *allow_close = 1; return;
    case TE_MERGE:
        *icon_far = (ts == TS_RIGHT) ? 0x57 : 0x58; *allow_close = 0; return;
    case TE_RB_ENTER:
    case TE_RB_EXIT:
    case TE_RB_ENT_EXIT:
        map_roundabout_to_dh(tnum, tangle, icon_far, allow_close); return;
    case TE_DEST:
        if (ts == TS_LEFT) *icon_far = 0x71;
        else if (ts == TS_RIGHT) *icon_far = 0x72;
        else *icon_far = 0x70;
        *allow_close = 0; return;
    default:
        *icon_far = 0x41; *allow_close = 0; return;
    }
}

static void map_v2_maneuver_to_dh(u32 mtype, u32 rb_exit, u32 rb_angle,
                                  u8 *icon_far, i32 *allow_close, u8 *angle_step)
{
    *allow_close = 0;
    *angle_step = 0x00;

    switch (mtype) {
    case 0: case 1: case 2: case 36:
        *icon_far = 0x41; *allow_close = 1; *angle_step = 0x00; return;
    case 3: case 13: case 15: case 17: case 21: case 23: case 25:
        *icon_far = 0xa3; *allow_close = 1; *angle_step = 0x2a; return;
    case 4: case 14: case 16: case 18: case 22: case 24: case 26:
        *icon_far = 0xa0; *allow_close = 1; *angle_step = 0x06; return;
    case 5:  *icon_far = 0x47; *allow_close = 1; *angle_step = 0x2a; return;
    case 6:  *icon_far = 0x42; *allow_close = 1; *angle_step = 0x06; return;
    case 7:  *icon_far = 0x46; *allow_close = 1; *angle_step = 0x24; return;
    case 8:  *icon_far = 0x43; *allow_close = 1; *angle_step = 0x0c; return;
    case 9:  *icon_far = 0x48; *allow_close = 1; *angle_step = 0x1e; return;
    case 10: *icon_far = 0x44; *allow_close = 1; *angle_step = 0x12; return;
    case 11: case 19: *icon_far = 0x45; *allow_close = 0; *angle_step = 0x18; return;
    case 12: case 20: *icon_far = 0x4a; *allow_close = 0; *angle_step = 0x18; return;
    case 27: *icon_far = 0x58; *allow_close = 0; return;
    case 28: case 29: *icon_far = 0x57; *allow_close = 0; return;
    case 32: case 33: case 34: case 35: case 43: case 44: case 45: case 46:
        map_roundabout_to_dh(rb_exit, rb_angle, icon_far, allow_close); return;
    case 39: case 40: *icon_far = 0x70; *allow_close = 0; return;
    case 41: *icon_far = 0x71; *allow_close = 0; return;
    case 42: *icon_far = 0x72; *allow_close = 0; return;
    default: *icon_far = 0x41; *allow_close = 0; return;
    }
}

static void oem_format_distance(u32 d, u16 *val_out, u8 *is_km_out, u8 *dec_out) {
    if (d >= 100000U) {
        u32 km = (d + 500U) / 1000U;
        if (km > 65535U) km = 65535U;
        *val_out = (u16)km; *is_km_out = 1; *dec_out = 0;
    } else if (d >= 1000U) {
        u32 t = d + 50U;
        if (t >= 100000U) {
            *val_out = (u16)(t / 1000U); *is_km_out = 1; *dec_out = 0;
        } else {
            *val_out = (u16)(t / 1000U); *is_km_out = 1; *dec_out = (u8)((t / 100U) % 10U);
        }
    } else if (d >= 300U) {
        u32 m = ((d + 50U) / 100U) * 100U;
        if (m >= 1000U) {
            *val_out = 1; *is_km_out = 1; *dec_out = 0;
        } else {
            *val_out = (u16)m; *is_km_out = 0; *dec_out = 0;
        }
    } else if (d >= 10U) {
        *val_out = (u16)((d / 10U) * 10U); *is_km_out = 0; *dec_out = 0;
    } else if (d >= 1U) {
        *val_out = (d <= 7U) ? 5U : 10U; *is_km_out = 0; *dec_out = 0;
    } else {
        *val_out = 0; *is_km_out = 0; *dec_out = 0;
    }
}

static void emit_active_tbt(i32 send_road_if_changed) {
    i32 nav_on = 0;
    i32 have_turn = 0;
    i32 have_dist = 0;
    i32 use_v2 = 0;
    u32 v2_type = 0U;
    u32 tnum = 0U;
    u32 tang = 0U;
    u32 tev = 0U;
    u32 tside = 0U;
    u32 dist_m = 0U;
    q_lock();
    nav_on = g_nav_active;
    have_turn = g_have_turn;
    have_dist = g_have_dist;
    use_v2 = g_use_v2_maneuver;
    v2_type = g_v2_maneuver_type;
    tnum = g_turn_num;
    tang = g_turn_angle;
    tev = g_turn_event;
    tside = g_turn_side;
    dist_m = g_dist_m;
    q_unlock();
    if (!nav_on || !have_turn || !have_dist) return;
    if (is_oem_searching_paused()) return;

    u8 icon_far = 0x41;
    i32 allow_close = 0;
    u8 angle_step = 0x00;
    if (use_v2) {
        map_v2_maneuver_to_dh(v2_type, tnum, tang,
                              &icon_far, &allow_close, &angle_step);
    } else {
        map_aa_turn_to_dh(tev, tside, tnum, tang,
                          &icon_far, &allow_close, &angle_step);
    }

    u16 dist_val = 0;
    u8 is_km = 0;
    u8 dec_digit = 0;
    oem_format_distance(dist_m, &dist_val, &is_km, &dec_digit);

    u8 f115[8];
    u8 f123[8];

    zero_bytes(f115, 8);
    f123[0] = 0x00; f123[1] = 0x00; f123[2] = 0x00; f123[3] = 0x00;
    f123[4] = 0xff; f123[5] = 0xff; f123[6] = 0x0f;

    if (allow_close && dist_m <= 300U) {
        u32 bar100 = (dist_m * 100U) / 300U;
        if (bar100 < 1U) bar100 = 1U;
        if (bar100 > 100U) bar100 = 100U;
        u32 bar10 = (bar100 + 9U) / 10U;
        if (bar10 < 1U) bar10 = 1U;
        if (bar10 > 10U) bar10 = 10U;

        f115[0] = 0x0d; f115[1] = 0x00; f115[2] = 0x00; f115[3] = angle_step;
        f115[4] = (u8)((dist_val >> 8) & 0xFFU);
        f115[5] = (u8)(dist_val & 0xFFU);
        f115[6] = 0x00;
        f115[7] = (u8)((bar10 << 4) & 0xF0U);
        f123[7] = (u8)bar100;
    } else {
        f115[0] = icon_far; f115[1] = 0x00; f115[2] = 0x00; f115[3] = 0x0f;
        f115[4] = (u8)((dist_val >> 8) & 0xFFU);
        f115[5] = (u8)(dist_val & 0xFFU);
        f115[6] = is_km ? 0x1f : 0x0f;
        f115[7] = (u8)(0xf0U | (is_km ? (dec_digit & 0x0FU) : 0x00U));
        f123[7] = 0xff;
    }

    send_can_frame_dedup(0x115U, f115, 0);
    send_can_frame_dedup(0x123U, f123, 0);
    /* Intentionally NOT sending 0x1E5 -> preserve stock AppNavi speed limit/camera/bump alerts! */

    if (send_road_if_changed) {
        emit_road_if_changed();
    }
}

static void emit_active_506(u32 dest_dist_m, i32 have_time, u32 dest_time_sec) {
    if (is_oem_searching_paused()) return;
    u16 val = 0;
    u8 is_km = 0;
    u8 dec = 0;
    oem_format_distance(dest_dist_m, &val, &is_km, &dec);

    u8 f506[8];
    if (!is_km) {
        f506[0] = 0x0fU;
    } else if (val >= 100U) {
        f506[0] = 0x1fU;
    } else {
        f506[0] = (u8)(0x10U | (dec & 0x0FU));
    }

    if (have_time) {
        u32 mins = (dest_time_sec + 30U) / 60U;
        if (dest_time_sec > 0U && mins == 0U) mins = 1U;
        u32 hrs = mins / 60U;
        u32 rem_m = mins % 60U;
        if (hrs > 254U) hrs = 254U;
        f506[1] = (u8)hrs;
        f506[2] = (u8)rem_m;
        f506[6] = 0x06U;
    } else {
        f506[1] = 0xffU;
        f506[2] = 0xffU;
        f506[6] = 0x0fU;
    }
    f506[3] = read_oem_compass();
    f506[4] = (u8)((val >> 8) & 0xFFU);
    f506[5] = (u8)(val & 0xFFU);
    f506[7] = 0x00U;

    send_can_frame_dedup(0x506U, f506, 0);
}

/* =========================================================================
 * Hooked libreceiver-lib.so functions
 * ========================================================================= */
typedef void (*fn_add_discovery_t)(void *, void *);
typedef void (*fn_on_chan_open_t)(void *, u8);
typedef void (*fn_on_chan_closed_t)(void *, u8);
typedef void (*fn_nav_start_t)(void *);
typedef i32  (*fn_route_msg_t)(void *, u8, u16, const void *);
typedef i32  (*fn_send_ver_req_t)(void *);
typedef void (*fn_queue_unenc_t)(void *, u8, void *, u32);
typedef void (*fn_set_nav_focus_t)(void *, i32);
typedef void (*fn_app_req_nav_focus_t)(void *, u8);
typedef void (*fn_audio_play_start_t)(void *, i32);
typedef void (*fn_audio_play_stop_t)(void *, i32);
typedef void (*fn_audio_data_avail_t)(void *, i32, u64, u8 *, u32);
typedef void (*fn_ack_frames_t)(void *, i32, u32);
typedef i32  (*fn_input_send_key_t)(void *, u64, u32, u8, u8, u32);
typedef void (*fn_deinit_proj_t)(void *);
typedef void (*fn_aa_main_shutdown_t)(void *);
typedef void (*fn_gal_shutdown_t)(void *);
typedef i32  (*fn_add_video_cfg_t)(void *, i32, i32, i32, i32, i32);
typedef i32  (*fn_socket_t)(i32, i32, i32);
typedef i32  (*fn_close_t)(i32);
typedef i32  (*fn_write_t)(i32, const void *, u32);
typedef void *(*fn_dbus_send_block_t)(void *, void *, i32, void *);
typedef const char *(*fn_dbus_get_member_t)(void *);
typedef void *(*fn_dbus_new_mret_t)(void *);
typedef u32  (*fn_dbus_get_serial_t)(void *);
typedef void (*fn_dbus_set_serial_t)(void *, u32);
typedef i32  (*fn_dbus_iter_init_t)(void *, void *);
typedef i32  (*fn_dbus_iter_type_t)(void *);
typedef void (*fn_dbus_iter_rec_t)(void *, void *);
typedef void (*fn_dbus_iter_getfix_t)(void *, void *, i32 *);

static fn_add_discovery_t     g_real_add_discovery     = 0;
static fn_on_chan_open_t      g_real_on_chan_open      = 0;
static fn_on_chan_closed_t    g_real_on_chan_closed    = 0;
static fn_nav_start_t         g_real_nav_start         = 0;
static fn_route_msg_t         g_real_route_msg         = 0;
static fn_route_msg_t         g_real_media_route_msg   = 0;
static fn_send_ver_req_t      g_real_send_ver_req      = 0;
static fn_queue_unenc_t       g_real_queue_unenc       = 0;
static fn_set_nav_focus_t     g_real_set_nav_focus     = 0;
static fn_app_req_nav_focus_t g_real_app_req_nav_focus = 0;
static fn_audio_play_start_t  g_real_audio_play_start  = 0;
static fn_audio_play_stop_t   g_real_audio_play_stop   = 0;
static fn_audio_data_avail_t  g_real_audio_data_avail  = 0;
static fn_ack_frames_t        g_real_ack_frames        = 0;
static fn_input_send_key_t    g_real_send_key          = 0;
static fn_deinit_proj_t       g_real_deinit_proj       = 0;
static fn_aa_main_shutdown_t  g_real_aa_main_shutdown  = 0;
static fn_gal_shutdown_t      g_real_gal_shutdown      = 0;
static fn_add_video_cfg_t     g_real_add_video_cfg     = 0;
static fn_socket_t            g_real_socket            = 0;
static fn_close_t             g_real_close             = 0;
static fn_write_t             g_real_write             = 0;
static fn_dbus_send_block_t   g_real_dbus_send_block   = 0;
static fn_dbus_get_member_t   g_blk_get_member         = 0;
static fn_dbus_new_mret_t     g_blk_new_method_return  = 0;
static fn_dbus_get_serial_t   g_blk_get_serial         = 0;
static fn_dbus_set_serial_t   g_blk_set_serial         = 0;
static fn_dbus_iter_init_t    g_blk_iter_init          = 0;
static fn_dbus_iter_type_t    g_blk_iter_get_type      = 0;
static fn_dbus_iter_rec_t     g_blk_iter_recurse       = 0;
static fn_dbus_iter_getfix_t  g_blk_iter_get_fixed     = 0;
static i32                    g_blk_dbus_resolved      = 0;

static void resolve_syms(void) {
    if (!g_real_add_discovery) {
        g_real_add_discovery = (fn_add_discovery_t)dlsym(
            RTLD_NEXT, "_ZN24NavigationStatusEndpoint16addDiscoveryInfoEP24ServiceDiscoveryResponse");
    }
    if (!g_real_on_chan_open) {
        g_real_on_chan_open = (fn_on_chan_open_t)dlsym(
            RTLD_NEXT, "_ZN20ProtocolEndpointBase15onChannelOpenedEh");
    }
    if (!g_real_on_chan_closed) {
        g_real_on_chan_closed = (fn_on_chan_closed_t)dlsym(
            RTLD_NEXT, "_ZN20ProtocolEndpointBase15onChannelClosedEh");
    }
    if (!g_real_nav_start) {
        g_real_nav_start = (fn_nav_start_t)dlsym(
            RTLD_NEXT, "_ZN24NavigationStatusEndpoint5startEv");
    }
    if (!g_real_route_msg) {
        g_real_route_msg = (fn_route_msg_t)dlsym(
            RTLD_NEXT, "_ZN24NavigationStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE");
    }
    if (!g_real_media_route_msg) {
        g_real_media_route_msg = (fn_route_msg_t)dlsym(
            RTLD_NEXT, "_ZN27MediaPlaybackStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE");
    }
    if (!g_real_send_key) {
        g_real_send_key = (fn_input_send_key_t)dlsym(
            RTLD_NEXT, "_ZN11InputSource7sendKeyEyjbbj");
    }
    if (!g_real_deinit_proj) {
        g_real_deinit_proj = (fn_deinit_proj_t)dlsym(
            RTLD_NEXT, "_ZN21CAndroidAutoInterface16deinitProjectionEv");
    }
    if (!g_real_aa_main_shutdown) {
        g_real_aa_main_shutdown = (fn_aa_main_shutdown_t)dlsym(
            RTLD_NEXT, "_ZN16CAndroidAutoMain8shutdownEv");
    }
    if (!g_real_gal_shutdown) {
        g_real_gal_shutdown = (fn_gal_shutdown_t)dlsym(
            RTLD_NEXT, "_ZN11GalReceiver8shutdownEv");
    }
    if (!g_real_add_video_cfg) {
        g_real_add_video_cfg = (fn_add_video_cfg_t)dlsym(
            RTLD_NEXT, "_ZN9VideoSink25addSupportedConfigurationEiiiii");
    }
    if (!g_real_send_ver_req) {
        g_real_send_ver_req = (fn_send_ver_req_t)dlsym(
            RTLD_NEXT, "_ZN10Controller18sendVersionRequestEv");
    }
    if (!g_real_queue_unenc) {
        g_real_queue_unenc = (fn_queue_unenc_t)dlsym(
            RTLD_DEFAULT, "_ZN13MessageRouter24queueOutgoingUnencryptedEhPvj");
        if (!g_real_queue_unenc) {
            g_real_queue_unenc = (fn_queue_unenc_t)dlsym(
                RTLD_NEXT, "_ZN13MessageRouter24queueOutgoingUnencryptedEhPvj");
        }
    }
    if (!g_real_set_nav_focus) {
        g_real_set_nav_focus = (fn_set_nav_focus_t)dlsym(
            RTLD_NEXT, "_ZN10Controller18setNavigationFocusE12NavFocusType");
    }
    if (!g_real_app_req_nav_focus) {
        g_real_app_req_nav_focus = (fn_app_req_nav_focus_t)dlsym(
            RTLD_NEXT, "_ZN21CAndroidAutoInterface25appRequestNaviFocusChangeEb");
    }
    if (!g_real_audio_play_start) {
        g_real_audio_play_start = (fn_audio_play_start_t)dlsym(
            RTLD_NEXT, "_ZN18AudioSinkCallbacks21playbackStartCallbackEi");
    }
    if (!g_real_audio_play_stop) {
        g_real_audio_play_stop = (fn_audio_play_stop_t)dlsym(
            RTLD_NEXT, "_ZN18AudioSinkCallbacks20playbackStopCallbackEi");
    }
    if (!g_real_audio_data_avail) {
        g_real_audio_data_avail = (fn_audio_data_avail_t)dlsym(
            RTLD_NEXT, "_ZN18AudioSinkCallbacks21dataAvailableCallbackEiyPhj");
    }
    if (!g_real_ack_frames) {
        g_real_ack_frames = (fn_ack_frames_t)dlsym(
            RTLD_DEFAULT, "_ZN13MediaSinkBase9ackFramesEij");
        if (!g_real_ack_frames) {
            g_real_ack_frames = (fn_ack_frames_t)dlsym(
                RTLD_NEXT, "_ZN13MediaSinkBase9ackFramesEij");
        }
    }
    if (!g_real_socket) g_real_socket = (fn_socket_t)dlsym(RTLD_NEXT, "socket");
    if (!g_real_close)  g_real_close  = (fn_close_t)dlsym(RTLD_NEXT, "close");
    if (!g_real_write)  g_real_write  = (fn_write_t)dlsym(RTLD_NEXT, "write");
}

static void resolve_blk_dbus_syms(void) {
    if (g_blk_dbus_resolved) return;
    g_blk_dbus_resolved = 1;
    g_real_dbus_send_block  = (fn_dbus_send_block_t)dlsym(RTLD_NEXT, "dbus_connection_send_with_reply_and_block");
    g_blk_get_member        = (fn_dbus_get_member_t)dlsym(RTLD_DEFAULT, "dbus_message_get_member");
    g_blk_new_method_return = (fn_dbus_new_mret_t)dlsym(RTLD_DEFAULT, "dbus_message_new_method_return");
    g_blk_get_serial        = (fn_dbus_get_serial_t)dlsym(RTLD_DEFAULT, "dbus_message_get_serial");
    g_blk_set_serial        = (fn_dbus_set_serial_t)dlsym(RTLD_DEFAULT, "dbus_message_set_serial");
    g_blk_iter_init         = (fn_dbus_iter_init_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_init");
    g_blk_iter_get_type     = (fn_dbus_iter_type_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_get_arg_type");
    g_blk_iter_recurse      = (fn_dbus_iter_rec_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_recurse");
    g_blk_iter_get_fixed    = (fn_dbus_iter_getfix_t)dlsym(RTLD_DEFAULT, "dbus_message_iter_get_fixed_array");
    if (!g_blk_get_member || !g_blk_new_method_return) {
        void *lib = dlopen("libdbus-1.so.3", RTLD_LAZY);
        if (lib) {
            if (!g_blk_get_member)        g_blk_get_member        = (fn_dbus_get_member_t)resolve_dbus_sym(lib, "dbus_message_get_member");
            if (!g_blk_new_method_return) g_blk_new_method_return = (fn_dbus_new_mret_t)resolve_dbus_sym(lib, "dbus_message_new_method_return");
            if (!g_blk_get_serial)        g_blk_get_serial        = (fn_dbus_get_serial_t)resolve_dbus_sym(lib, "dbus_message_get_serial");
            if (!g_blk_set_serial)        g_blk_set_serial        = (fn_dbus_set_serial_t)resolve_dbus_sym(lib, "dbus_message_set_serial");
            if (!g_blk_iter_init)         g_blk_iter_init         = (fn_dbus_iter_init_t)resolve_dbus_sym(lib, "dbus_message_iter_init");
            if (!g_blk_iter_get_type)     g_blk_iter_get_type     = (fn_dbus_iter_type_t)resolve_dbus_sym(lib, "dbus_message_iter_get_arg_type");
            if (!g_blk_iter_recurse)      g_blk_iter_recurse      = (fn_dbus_iter_rec_t)resolve_dbus_sym(lib, "dbus_message_iter_recurse");
            if (!g_blk_iter_get_fixed)    g_blk_iter_get_fixed    = (fn_dbus_iter_getfix_t)resolve_dbus_sym(lib, "dbus_message_iter_get_fixed_array");
        }
    }
}

__attribute__((constructor))
static void aa_hud_bridge_init(void) {
    char buf[160];
    char *p = put_ts(buf);
    i32 pid = sys0(__NR_getpid);
    p = put_str(p, "BRIDGE_V49_LOADED pid=");
    p = put_i32(p, pid);
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
}

static void maybe_send_nav_start(void *this_ptr, const char *reason) {
    if (g_started_ep == this_ptr) return;
    resolve_syms();
    if (!g_real_nav_start) {
        log_simple("WARN: NavigationStatusEndpoint::start not resolved");
        return;
    }
    g_started_ep = this_ptr;
    g_real_nav_start(this_ptr);

    char buf[160];
    char *p = put_ts(buf);
    p = put_str(p, reason);
    p = put_str(p, " this=0x");
    p = put_hex32(p, (u32)this_ptr);
    p = put_str(p, " chan=");
    p = put_u32(p, *((const u8 *)this_ptr + 5));
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
}

static void parse_nav_distance(const u8 *buf, i32 len, u32 *meters_out, i32 *valid_out) {
    i32 pos = 0;
    u32 raw_val = 0;
    i32 have_raw = 0;
    u8 text[32];
    u32 tlen = 0;
    i32 have_text = 0;
    u32 unit = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(buf, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(buf, len, &pos, &v)) break;
            raw_val = (u32)v;
            have_raw = 1;
        } else if (fnum == 2 && wtype == 2) {
            u64 slen = 0;
            if (!pb_read_varint(buf, len, &pos, &slen)) break;
            if (slen > (u64)(len - pos)) break;
            pb_copy_str(buf + pos, (u32)slen, text, sizeof(text), &tlen);
            have_text = 1;
            pos += (i32)slen;
        } else if (fnum == 3 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(buf, len, &pos, &v)) break;
            unit = (u32)v;
        } else {
            if (!pb_skip(buf, len, &pos, wtype)) break;
        }
    }

    if (have_raw && raw_val > 0U) {
        *meters_out = raw_val;
        *valid_out = 1;
        return;
    }

    if (have_text && tlen > 0U) {
        u32 i = 0;
        u32 int_part = 0;
        u32 frac_part = 0;
        u32 frac_digits = 0;
        i32 saw_digit = 0;
        i32 in_frac = 0;

        while (i < tlen && (text[i] == ' ' || text[i] == '\t')) i++;
        while (i < tlen) {
            u8 c = text[i++];
            if (c >= '0' && c <= '9') {
                u32 d = (u32)(c - '0');
                saw_digit = 1;
                if (!in_frac) {
                    if (int_part < 400000U) int_part = int_part * 10U + d;
                } else if (frac_digits < 3U) {
                    frac_part = frac_part * 10U + d;
                    frac_digits++;
                }
            } else if ((c == '.' || c == ',') && !in_frac) {
                in_frac = 1;
            } else {
                break;
            }
        }

        if (saw_digit) {
            while (frac_digits < 3U) {
                frac_part *= 10U;
                frac_digits++;
            }
            u32 scaled_e3 = int_part * 1000U + frac_part;
            u32 meters = 0;
            switch (unit) {
            case DU_METERS:
                meters = int_part;
                break;
            case DU_KM:
            case DU_KM_P1:
                meters = scaled_e3;
                break;
            case DU_MILES:
            case DU_MILES_P1:
                meters = (scaled_e3 / 1000U) * 1609U + ((scaled_e3 % 1000U) * 1609U) / 1000U;
                break;
            case DU_FEET:
                meters = (int_part / 1000U) * 305U + ((int_part % 1000U) * 305U) / 1000U;
                break;
            case DU_YARDS:
                meters = (int_part / 1000U) * 914U + ((int_part % 1000U) * 914U) / 1000U;
                break;
            default:
                meters = int_part;
                break;
            }
            *meters_out = meters;
            *valid_out = 1;
            return;
        }
    }

    if (have_raw) {
        *meters_out = raw_val;
        *valid_out = 1;
    }
}

static void handle_0x8003(const u8 *pay, i32 len) {
    i32 pos = 0;
    u32 status = 0;
    i32 got = 0;
    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            status = (u32)v;
            got = 1;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    {
        char buf[160];
        char *p = put_ts(buf);
        p = put_str(p, "RX_0x8003 status=");
        p = put_u32(p, status);
        p = put_str(p, " got=");
        p = put_i32(p, got);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }

    if (!got) return;

    ensure_cantp_worker();

    if (status == 1U) {
        /* ACTIVE */
        i32 was_active = 0;
        i32 was_pending = 0;
        q_lock();
        if (g_pending_clear) {
            g_pending_clear = 0;
            was_pending = 1;
        }
        g_suppress_aa_guidance = 0;
        if (g_nav_active) {
            was_active = 1;
        } else {
            g_nav_active = 1;
            g_oem_navi_took_over = 0;
            reset_turn_dist_state();
            reset_can_dedup();
            g_last_road_sent = 0;
            g_last_road_len = 0;
            g_last_dest_sent = 0;
            g_last_dest_len = 0;
            g_dest_dirty = 0;
            g_have_real_dest = 0;
            g_have_f4_tx = 0;
            g_f4_reconfirm_pending = 0;
            g_f4_reconfirm_armed = 0;
            g_oem_searching_seen = 0;
        }
        q_unlock();

        if (was_active) {
            log_simple(was_pending ? "CANCEL_PENDING_CLEAR_ON_ACTIVE" : "RX_0x8003_DUP_ACTIVE_IGNORED");
            return;
        }

        write_oem_searching_flag(0);
        write_nav_active_flag(1);
        queue_boot_complete();
        if (!g_boot_complete_sent) {
            g_boot_complete_sent = 1;
            emit_oem_wakeup_burst();
        }
    } else {
        /* INACTIVE (2) or UNAVAILABLE (0) */
        i32 oem_took = 0;
        i32 need_debounce = 0;
        i32 worker_ready = 0;
        struct timeval32 now;
        now.tv_sec = 0;
        now.tv_usec = 0;
        sys2(__NR_gettimeofday, (i32)&now, 0);

        q_lock();
        worker_ready = (g_worker_started == 1) ? 1 : 0;
        if (g_oem_navi_took_over) {
            oem_took = 1;
            g_pending_clear = 0;
            g_q_f0_dirty = 0;
            g_q_f4_dirty = 0;
            g_nav_active = 0;
            reset_turn_dist_state();
            g_last_road_sent = 0;
            g_last_road_len = 0;
            g_last_dest_sent = 0;
            g_last_dest_len = 0;
            g_dest_dirty = 0;
            g_have_real_dest = 0;
            g_have_f4_tx = 0;
            g_f4_reconfirm_pending = 0;
            g_f4_reconfirm_armed = 0;
            g_oem_searching_seen = 0;
            g_oem_navi_took_over = 0;
        } else if (g_nav_active) {
            g_oem_searching_seen = 0;
            if (worker_ready) {
                g_pending_clear = 1;
                g_clear_req_sec = now.tv_sec;
                g_clear_req_usec = now.tv_usec;
                need_debounce = 1;
            } else {
                g_nav_active = 0;
                reset_turn_dist_state();
            }
        }
        q_unlock();

        if (oem_took) {
            log_simple("SKIP_CLEAR_OEM_NAVI_ACTIVE");
            write_nav_active_flag(0);
        } else if (need_debounce) {
            log_simple("SCHEDULE_CLEAR_ON_0x8003_INACTIVE");
        } else if (!worker_ready) {
            emit_idle_clear("CLEAR_ON_0x8003_INACTIVE");
        }
    }
}

static void handle_0x8004(const u8 *pay, i32 len) {
    i32 pos = 0;
    u32 side = TS_UNSPEC;
    u32 te   = TE_UNKNOWN;
    u32 tnum = 0;
    u32 tang = 0;
    u8 road[MAX_ROAD_UTF8];
    u32 rlen = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1 && wtype == 2) {
            u64 slen = 0;
            if (!pb_read_varint(pay, len, &pos, &slen)) break;
            if (slen > (u64)(len - pos)) break;
            pb_copy_str(pay + pos, (u32)slen, road, MAX_ROAD_UTF8, &rlen);
            pos += (i32)slen;
        } else if (fnum == 2 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            side = (u32)v;
        } else if (fnum == 3 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            te = (u32)v;
        } else if (fnum == 5 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            tnum = (u32)v;
        } else if (fnum == 6 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            tang = (u32)v;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    q_lock();
    g_use_v2_maneuver = 0;
    g_turn_side  = side;
    g_turn_event = te;
    g_turn_num   = tnum;
    g_turn_angle = tang;
    if (rlen > 0) copy_bytes(g_road_utf8, road, rlen);
    g_road_utf8[rlen] = 0;
    g_road_len = rlen;
    g_have_turn = 1;
    g_have_dist = 0;
    q_unlock();

    {
        char buf[384];
        char *p = put_ts(buf);
        p = put_str(p, "RX_0x8004 side=");
        p = put_u32(p, side);
        p = put_str(p, " event=");
        p = put_u32(p, te);
        p = put_str(p, " num=");
        p = put_u32(p, tnum);
        p = put_str(p, " ang=");
        p = put_u32(p, tang);
        p = put_str(p, " road=[");
        if (rlen > 0 && (p - buf) < 350) {
            u32 n = (rlen > 120) ? 120 : rlen;
            copy_bytes((u8 *)p, road, n);
            p += n;
        }
        p = put_str(p, "]\n");
        log_line(buf, (i32)(p - buf));
    }

    i32 nav_on = 0;
    q_lock();
    nav_on = g_nav_active;
    q_unlock();
    if (nav_on) {
        emit_road_if_changed();
    }
}

static void handle_0x8005(const u8 *pay, i32 len) {
    i32 pos = 0;
    u32 dist_m = 0;
    u32 tsec   = 0;
    u32 dist_e3 = 0;
    u32 dunit   = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            dist_m = (u32)v;
        } else if (fnum == 2 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            tsec = (u32)v;
        } else if (fnum == 3 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            dist_e3 = (u32)v;
        } else if (fnum == 4 && wtype == 0) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            dunit = (u32)v;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    if (dist_m == 0 && dist_e3 > 0) {
        switch (dunit) {
        case DU_METERS:
            dist_m = dist_e3 / 1000U;
            break;
        case DU_KM:
        case DU_KM_P1:
            dist_m = dist_e3;
            break;
        case DU_MILES:
        case DU_MILES_P1:
            dist_m = (dist_e3 / 1000U) * 1609U + ((dist_e3 % 1000U) * 1609U) / 1000U;
            break;
        case DU_FEET:
            dist_m = ((dist_e3 / 1000U) * 305U) / 1000U;
            break;
        case DU_YARDS:
            dist_m = ((dist_e3 / 1000U) * 914U) / 1000U;
            break;
        default:
            break;
        }
    }

    q_lock();
    g_dist_m = dist_m;
    g_time_sec = tsec;
    g_have_dist = 1;
    q_unlock();

    {
        char buf[192];
        char *p = put_ts(buf);
        p = put_str(p, "RX_0x8005 dist_m=");
        p = put_u32(p, dist_m);
        p = put_str(p, " time_s=");
        p = put_u32(p, tsec);
        p = put_str(p, " e3=");
        p = put_u32(p, dist_e3);
        p = put_str(p, " unit=");
        p = put_u32(p, dunit);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }

    i32 nav_on = 0;
    i32 have_turn = 0;
    q_lock();
    nav_on = g_nav_active;
    have_turn = g_have_turn;
    q_unlock();
    if (nav_on && have_turn) {
        emit_active_tbt(0);
    }
}

/* Parse NavigationNotification (0x8006) */
static void handle_0x8006(const u8 *pay, i32 len) {
    if (g_v2_raw_count < MAX_RAW_DUMPS) {
        g_v2_raw_count++;
        log_raw_hex("RAW_0x8006", pay, len);
    }

    i32 pos = 0;
    i32 step_idx = 0;
    i32 have_step = 0;

    u32 mtype    = 0;
    u32 rb_exit  = 0;
    u32 rb_angle = 0;

    u8 instr_utf8[MAX_ROAD_UTF8];
    u32 instr_len = 0;
    u8 rinfo_utf8[MAX_ROAD_UTF8];
    u32 rinfo_len = 0;
    u8 dest_utf8[MAX_ROAD_UTF8];
    u32 dest_len = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1 && wtype == 2) {
            u64 slen = 0;
            if (!pb_read_varint(pay, len, &pos, &slen)) break;
            if (slen > (u64)(len - pos)) break;
            if (step_idx == 0) {
                have_step = 1;
                const u8 *sp = pay + pos;
                i32 send = (i32)slen;
                i32 spos = 0;
                while (spos < send) {
                    u64 stag = 0;
                    if (!pb_read_varint(sp, send, &spos, &stag)) break;
                    u32 sf = (u32)(stag >> 3);
                    u32 sw = (u32)(stag & 7U);
                    if (sf == 1 && sw == 2) {
                        u64 mlen = 0;
                        if (!pb_read_varint(sp, send, &spos, &mlen)) break;
                        if (mlen > (u64)(send - spos)) break;
                        const u8 *mp = sp + spos;
                        i32 mend = (i32)mlen;
                        i32 mpos = 0;
                        while (mpos < mend) {
                            u64 mtag = 0;
                            if (!pb_read_varint(mp, mend, &mpos, &mtag)) break;
                            u32 mf = (u32)(mtag >> 3);
                            u32 mw = (u32)(mtag & 7U);
                            if (mf == 1 && mw == 0) {
                                u64 v = 0;
                                if (!pb_read_varint(mp, mend, &mpos, &v)) break;
                                mtype = (u32)v;
                            } else if (mf == 2 && mw == 0) {
                                u64 v = 0;
                                if (!pb_read_varint(mp, mend, &mpos, &v)) break;
                                rb_exit = (u32)v;
                            } else if (mf == 3 && mw == 0) {
                                u64 v = 0;
                                if (!pb_read_varint(mp, mend, &mpos, &v)) break;
                                rb_angle = (u32)v;
                            } else {
                                if (!pb_skip(mp, mend, &mpos, mw)) break;
                            }
                        }
                        spos += (i32)mlen;
                    } else if (sf == 2 && sw == 2) {
                        u64 ilen = 0;
                        if (!pb_read_varint(sp, send, &spos, &ilen)) break;
                        if (ilen > (u64)(send - spos)) break;
                        const u8 *ip = sp + spos;
                        i32 iend = (i32)ilen;
                        i32 ipos = 0;
                        while (ipos < iend) {
                            u64 itag = 0;
                            if (!pb_read_varint(ip, iend, &ipos, &itag)) break;
                            u32 inf = (u32)(itag >> 3);
                            u32 inw = (u32)(itag & 7U);
                            if (inf == 1 && inw == 2) {
                                u64 tlen = 0;
                                if (!pb_read_varint(ip, iend, &ipos, &tlen)) break;
                                if (tlen > (u64)(iend - ipos)) break;
                                if (instr_len == 0 && tlen > 0) {
                                    pb_copy_str(ip + ipos, (u32)tlen, instr_utf8, MAX_ROAD_UTF8, &instr_len);
                                }
                                ipos += (i32)tlen;
                            } else {
                                if (!pb_skip(ip, iend, &ipos, inw)) break;
                            }
                        }
                        spos += (i32)ilen;
                    } else if (sf == 4 && sw == 2) {
                        u64 rlen = 0;
                        if (!pb_read_varint(sp, send, &spos, &rlen)) break;
                        if (rlen > (u64)(send - spos)) break;
                        const u8 *rp = sp + spos;
                        i32 rend = (i32)rlen;
                        i32 rpos = 0;
                        while (rpos < rend) {
                            u64 rtag = 0;
                            if (!pb_read_varint(rp, rend, &rpos, &rtag)) break;
                            u32 rf = (u32)(rtag >> 3);
                            u32 rw = (u32)(rtag & 7U);
                            if (rf == 1 && rw == 2) {
                                u64 nlen = 0;
                                if (!pb_read_varint(rp, rend, &rpos, &nlen)) break;
                                if (nlen > (u64)(rend - rpos)) break;
                                if (rinfo_len == 0 && nlen > 0) {
                                    pb_copy_str(rp + rpos, (u32)nlen, rinfo_utf8, MAX_ROAD_UTF8, &rinfo_len);
                                }
                                rpos += (i32)nlen;
                            } else {
                                if (!pb_skip(rp, rend, &rpos, rw)) break;
                            }
                        }
                        spos += (i32)rlen;
                    } else {
                        if (!pb_skip(sp, send, &spos, sw)) break;
                    }
                }
            }
            step_idx++;
            pos += (i32)slen;
        } else if (fnum == 2 && wtype == 2) {
            u64 dlen = 0;
            if (!pb_read_varint(pay, len, &pos, &dlen)) break;
            if (dlen > (u64)(len - pos)) break;
            const u8 *dp = pay + pos;
            i32 dend = (i32)dlen;
            i32 dpos = 0;
            while (dpos < dend) {
                u64 dtag = 0;
                if (!pb_read_varint(dp, dend, &dpos, &dtag)) break;
                u32 df = (u32)(dtag >> 3);
                u32 dw = (u32)(dtag & 7U);
                if (df == 1 && dw == 2) {
                    u64 alen = 0;
                    if (!pb_read_varint(dp, dend, &dpos, &alen)) break;
                    if (alen > (u64)(dend - dpos)) break;
                    if (alen > 0) {
                        pb_copy_str(dp + dpos, (u32)alen, dest_utf8, MAX_ROAD_UTF8, &dest_len);
                    }
                    dpos += (i32)alen;
                } else {
                    if (!pb_skip(dp, dend, &dpos, dw)) break;
                }
            }
            pos += (i32)dlen;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    const u8 *best_road = (rinfo_len > 0) ? rinfo_utf8 : instr_utf8;
    u32 best_road_len   = (rinfo_len > 0) ? rinfo_len  : instr_len;
    i32 road_changed = 0;
    i32 man_changed = 0;

    q_lock();
    road_changed = (best_road_len != g_road_len) ||
                   (best_road_len > 0 && !bytes_eq(best_road, g_road_utf8, best_road_len));
    man_changed  = !g_use_v2_maneuver || (mtype != g_v2_maneuver_type) ||
                   (rb_exit != g_turn_num) || (rb_angle != g_turn_angle);

    if (have_step) {
        g_use_v2_maneuver  = 1;
        g_v2_maneuver_type = mtype;
        g_turn_num         = rb_exit;
        g_turn_angle       = rb_angle;
        u32 copy_len = best_road_len;
        if (copy_len >= MAX_ROAD_UTF8) copy_len = MAX_ROAD_UTF8 - 1U;
        if (copy_len > 0) copy_bytes(g_road_utf8, best_road, copy_len);
        g_road_utf8[copy_len] = 0;
        g_road_len = copy_len;
        g_have_turn = 1;
        if (man_changed || road_changed) {
            g_have_dist = 0;
        }
    }
    if (dest_len > 0) {
        g_have_real_dest = 1;
    }
    q_unlock();

    if (dest_len > 0) {
        set_dest_if_changed(dest_utf8, dest_len);
    }

    {
        char buf[512];
        char *p = put_ts(buf);
        p = put_str(p, "RX_0x8006 mtype=");
        p = put_u32(p, mtype);
        p = put_str(p, " rb_exit=");
        p = put_u32(p, rb_exit);
        p = put_str(p, " rb_ang=");
        p = put_u32(p, rb_angle);
        p = put_str(p, " road=[");
        if (best_road_len > 0) {
            u32 n = (best_road_len > 120) ? 120 : best_road_len;
            copy_bytes((u8 *)p, best_road, n);
            p += n;
        }
        p = put_str(p, "] dest=[");
        if (dest_len > 0) {
            u32 n = (dest_len > 120) ? 120 : dest_len;
            copy_bytes((u8 *)p, dest_utf8, n);
            p += n;
        }
        p = put_str(p, "]\n");
        log_line(buf, (i32)(p - buf));
    }

    i32 nav_on = 0;
    q_lock();
    nav_on = g_nav_active;
    q_unlock();
    if (nav_on) {
        if (have_step) {
            i32 f0_sent = emit_road_if_changed();
            /* Re-queue F4 260ms after ANY non-empty F0 road update so cluster never drops destination */
            if (f0_sent && best_road_len > 0U) {
                u8 last_dest[MAX_ROAD_UTF8];
                u32 last_len = 0U;
                i32 have_last_dest = 0;
                q_lock();
                if (g_last_dest_sent && g_last_dest_len > 0U && !g_dest_dirty) {
                    last_len = g_last_dest_len;
                    if (last_len >= MAX_ROAD_UTF8) last_len = MAX_ROAD_UTF8 - 1U;
                    copy_bytes(last_dest, g_last_dest_utf8, last_len);
                    last_dest[last_len] = 0;
                    have_last_dest = 1;
                }
                q_unlock();
                if (have_last_dest) queue_f4(last_dest, last_len);
            }
        }
        /* Async queue: worker sends F0 first, then F4 260ms later with 0ms hook blocking */
        maybe_emit_dest();
    }
}

/* Parse NavigationNextTurnDistanceEvent (0x8007) */
static void handle_0x8007(const u8 *pay, i32 len) {
    if (g_v2_dist_raw_cnt < MAX_RAW_DUMPS) {
        g_v2_dist_raw_cnt++;
        log_raw_hex("RAW_0x8007", pay, len);
    }

    i32 pos = 0;
    u32 step_m = 0;
    i32 have_step_m = 0;
    u32 step_sec = 0;

    u32 dest_m = 0;
    i32 have_dest_m = 0;
    u32 dest_sec = 0;
    i32 have_dest_sec = 0;
    u8  eta_utf8[32];
    u32 eta_len = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1 && wtype == 2) {
            u64 slen = 0;
            if (!pb_read_varint(pay, len, &pos, &slen)) break;
            if (slen > (u64)(len - pos)) break;
            const u8 *sp = pay + pos;
            i32 send = (i32)slen;
            i32 spos = 0;
            while (spos < send) {
                u64 stag = 0;
                if (!pb_read_varint(sp, send, &spos, &stag)) break;
                u32 sf = (u32)(stag >> 3);
                u32 sw = (u32)(stag & 7U);
                if (sf == 1 && sw == 2) {
                    u64 dlen = 0;
                    if (!pb_read_varint(sp, send, &spos, &dlen)) break;
                    if (dlen > (u64)(send - spos)) break;
                    parse_nav_distance(sp + spos, (i32)dlen, &step_m, &have_step_m);
                    spos += (i32)dlen;
                } else if (sf == 2 && sw == 0) {
                    u64 v = 0;
                    if (!pb_read_varint(sp, send, &spos, &v)) break;
                    step_sec = (u32)v;
                } else {
                    if (!pb_skip(sp, send, &spos, sw)) break;
                }
            }
            pos += (i32)slen;
        } else if (fnum == 2 && wtype == 2) {
            u64 elen = 0;
            if (!pb_read_varint(pay, len, &pos, &elen)) break;
            if (elen > (u64)(len - pos)) break;
            const u8 *ep = pay + pos;
            i32 eend = (i32)elen;
            i32 epos = 0;
            u32 cur_m = 0;
            i32 cur_have_m = 0;
            u32 cur_sec = 0;
            i32 cur_have_sec = 0;
            u8  cur_eta[32];
            u32 cur_eta_len = 0;
            while (epos < eend) {
                u64 etag = 0;
                if (!pb_read_varint(ep, eend, &epos, &etag)) break;
                u32 ef = (u32)(etag >> 3);
                u32 ew = (u32)(etag & 7U);
                if (ef == 1 && ew == 2) {
                    u64 dlen = 0;
                    if (!pb_read_varint(ep, eend, &epos, &dlen)) break;
                    if (dlen > (u64)(eend - epos)) break;
                    parse_nav_distance(ep + epos, (i32)dlen, &cur_m, &cur_have_m);
                    epos += (i32)dlen;
                } else if (ef == 2 && ew == 2) {
                    u64 tlen = 0;
                    if (!pb_read_varint(ep, eend, &epos, &tlen)) break;
                    if (tlen > (u64)(eend - epos)) break;
                    if (tlen > 0) {
                        pb_copy_str(ep + epos, (u32)tlen, cur_eta, sizeof(cur_eta), &cur_eta_len);
                    }
                    epos += (i32)tlen;
                } else if (ef == 3 && ew == 0) {
                    u64 v = 0;
                    if (!pb_read_varint(ep, eend, &epos, &v)) break;
                    cur_sec = (u32)v;
                    cur_have_sec = 1;
                } else {
                    if (!pb_skip(ep, eend, &epos, ew)) break;
                }
            }
            if (cur_have_m) {
                dest_m = cur_m;
                have_dest_m = 1;
                dest_sec = cur_sec;
                have_dest_sec = cur_have_sec;
                if (cur_eta_len > 0) {
                    copy_bytes(eta_utf8, cur_eta, cur_eta_len);
                    eta_utf8[cur_eta_len] = 0;
                    eta_len = cur_eta_len;
                }
            }
            pos += (i32)elen;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    {
        char buf[320];
        char *p = put_ts(buf);
        p = put_str(p, "RX_0x8007 step_m=");
        if (have_step_m) p = put_u32(p, step_m); else p = put_str(p, "-");
        p = put_str(p, " step_s=");
        p = put_u32(p, step_sec);
        p = put_str(p, " dest_m=");
        if (have_dest_m) p = put_u32(p, dest_m); else p = put_str(p, "-");
        p = put_str(p, " dest_s=");
        if (have_dest_sec) p = put_u32(p, dest_sec); else p = put_str(p, "-");
        p = put_str(p, " eta=[");
        if (eta_len > 0) {
            copy_bytes((u8 *)p, eta_utf8, eta_len);
            p += eta_len;
        }
        p = put_str(p, "]\n");
        log_line(buf, (i32)(p - buf));
    }

    if (have_step_m) {
        i32 nav_on = 0;
        i32 have_turn = 0;
        q_lock();
        g_dist_m = step_m;
        g_time_sec = step_sec;
        g_have_dist = 1;
        nav_on = g_nav_active;
        have_turn = g_have_turn;
        q_unlock();
        if (nav_on && have_turn) {
            emit_active_tbt(0);
        }
    }

    /* Ignore bogus initial 0m route-calculating frames for 0x506 & ETA fallback */
    i32 nav_on = 0;
    i32 have_real_dest = 0;
    if (have_dest_m && (dest_m > 0U || have_dest_sec)) {
        q_lock();
        nav_on = g_nav_active;
        if (nav_on) {
            g_have_dest_506      = 1;
            g_last_dest_m        = dest_m;
            g_last_have_dest_sec = have_dest_sec;
            g_last_dest_sec      = dest_sec;
            have_real_dest = g_have_real_dest;
        }
        q_unlock();
        if (nav_on) {
            emit_active_506(dest_m, have_dest_sec, dest_sec);

            if (!have_real_dest) {
                u8 fb[MAX_ROAD_UTF8];
                u32 fblen = 0;
                if (eta_len > 0) {
                    /* "도착 예정 " (UTF-8: 14 bytes) + ETA */
                    static const u8 prefix[] = {
                        0xeb, 0x8f, 0x84, 0xec, 0xb0, 0xa9, 0x20,
                        0xec, 0x98, 0x88, 0xec, 0xa0, 0x95, 0x20
                    };
                    u32 plen = sizeof(prefix);
                    copy_bytes(fb, prefix, plen);
                    u32 copy_e = (eta_len > (MAX_ROAD_UTF8 - 1U - plen)) ? (MAX_ROAD_UTF8 - 1U - plen) : eta_len;
                    copy_bytes(fb + plen, eta_utf8, copy_e);
                    fblen = plen + copy_e;
                    fb[fblen] = 0;
                } else if (dest_m > 0U) {
                    static const u8 aa_lbl[] = "Android Auto";
                    fblen = 12U;
                    copy_bytes(fb, aa_lbl, fblen);
                    fb[fblen] = 0;
                }
                if (fblen > 0) {
                    set_dest_if_changed(fb, fblen);
                }
            }
        }
    }

    /* Non-blocking flush of any pending destination (real 0x8006 or ETA fallback) */
    q_lock();
    nav_on = g_nav_active;
    q_unlock();
    if (nav_on) {
        maybe_emit_dest();
    }
}

/* 1. Controller::sendVersionRequest -> request AAP v1.6 (00 01 00 01 00 06) */
i32 _ZN10Controller18sendVersionRequestEv(void *this_ptr) {
    resolve_syms();
    if (this_ptr && g_real_queue_unenc) {
        u8 active = *((const u8 *)this_ptr + 4);
        u8 chan   = *((const u8 *)this_ptr + 5);
        void *router = *(void * const *)((const u8 *)this_ptr + 8);
        u8 req[6] = { 0x00, 0x01, 0x00, 0x01, 0x00, 0x06 };
        if (active != 0) {
            g_real_queue_unenc(router, chan, req, 6U);
        }
        {
            char buf[160];
            char *p = put_ts(buf);
            p = put_str(p, "TX_VERSION_REQ 1.6 active=");
            p = put_u32(p, active);
            p = put_str(p, " chan=");
            p = put_u32(p, chan);
            p = put_str(p, " router=0x");
            p = put_hex32(p, (u32)router);
            p = put_char(p, '\n');
            log_line(buf, (i32)(p - buf));
        }
        return 0;
    }
    if (g_real_send_ver_req) {
        return g_real_send_ver_req(this_ptr);
    }
    return 0;
}

/* 2. CAndroidAutoInterface::appRequestNaviFocusChange -> true Stock AppNavi takeover signal */
void _ZN21CAndroidAutoInterface25appRequestNaviFocusChangeEb(void *this_ptr, u8 enable) {
    resolve_syms();
    if (enable != 0U) {
        struct timeval32 now;
        now.tv_sec = 0;
        now.tv_usec = 0;
        sys2(__NR_gettimeofday, (i32)&now, 0);

        q_lock();
        g_oem_navi_took_over = 1;
        g_suppress_aa_guidance = 1;
        g_oem_takeover_sec = now.tv_sec;
        g_oem_takeover_usec = now.tv_usec;
        g_pending_clear = 0;
        g_need_reconnect_idle_clear = 0;
        g_q_f0_dirty = 0;
        g_q_f4_dirty = 0;
        g_have_f4_tx = 0;
        g_f4_reconfirm_pending = 0;
        g_f4_reconfirm_armed = 0;
        g_oem_searching_seen = 0;
        g_nav_active = 0;
        reset_turn_dist_state();
        g_last_road_sent = 0;
        g_last_road_len = 0;
        g_last_dest_sent = 0;
        g_last_dest_len = 0;
        g_dest_dirty = 0;
        g_have_real_dest = 0;
        q_unlock();
        write_nav_active_flag(0);
        log_simple("OEM_NAVI_TAKEOVER_REQ enable=1");
    }
    if (g_real_app_req_nav_focus) {
        g_real_app_req_nav_focus(this_ptr, enable);
    }
}

/* 2b. Controller::setNavigationFocus -> log focus changes; clear takeover flag on PROJECTED(2).
 *     NOTE: Do NOT treat focus_type==1 as Stock Navi takeover because normal AA route cancel
 *     also calls setNavigationFocus(1) 2-10ms after 0x8003 INACTIVE! */
void _ZN10Controller18setNavigationFocusE12NavFocusType(void *this_ptr, i32 focus_type) {
    resolve_syms();
    {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "NAV_FOCUS_SET type=");
        p = put_i32(p, focus_type);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }

    if (focus_type == 2) {
        /* NAV_FOCUS_PROJECTED */
        q_lock();
        g_oem_navi_took_over = 0;
        g_suppress_aa_guidance = 0;
        q_unlock();
    }

    if (g_real_set_nav_focus) {
        g_real_set_nav_focus(this_ptr, focus_type);
    }
}

/* 2c. AudioSinkCallbacks hooks: suppress trailing AA GUIDANCE audio (mStreamType==1)
 *     for 10s after Stock AppNavi takeover so Naver Map bump alert cannot cut off
 *     Stock AppNavi initial route/toll TTS. MEDIA (mStreamType==3) is untouched. */
void _ZN18AudioSinkCallbacks21playbackStartCallbackEi(void *this_ptr, i32 session_id) {
    resolve_syms();
    void *sink = this_ptr ? *(void * const *)((const u8 *)this_ptr + 4) : 0;
    i32 stype = sink ? *(const i32 *)((const u8 *)sink + 0x18) : 0;
    if (stype == 1 && is_aa_guidance_suppressed()) {
        q_lock();
        g_suppressed_guid_active = 1;
        g_suppressed_guid_sid = session_id;
        q_unlock();
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "SUPPRESS_AA_GUIDANCE_START sid=");
        p = put_i32(p, session_id);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
        return;
    }
    if (g_real_audio_play_start) {
        g_real_audio_play_start(this_ptr, session_id);
    }
}

void _ZN18AudioSinkCallbacks21dataAvailableCallbackEiyPhj(
    void *this_ptr, i32 session_id, u64 ts, u8 *data, u32 len)
{
    resolve_syms();
    void *sink = this_ptr ? *(void * const *)((const u8 *)this_ptr + 4) : 0;
    i32 stype = sink ? *(const i32 *)((const u8 *)sink + 0x18) : 0;
    i32 suppressed_hit = 0;
    if (stype == 1) {
        q_lock();
        suppressed_hit = (g_suppressed_guid_active && session_id == g_suppressed_guid_sid) ? 1 : 0;
        q_unlock();
    }
    if (stype == 1 && (suppressed_hit || is_aa_guidance_suppressed())) {
        void *msink = *(void * const *)((const u8 *)sink + 0x10);
        if (msink && g_real_ack_frames) {
            g_real_ack_frames(msink, session_id, 1U);
        }
        return;
    }
    if (g_real_audio_data_avail) {
        g_real_audio_data_avail(this_ptr, session_id, ts, data, len);
    }
}

void _ZN18AudioSinkCallbacks20playbackStopCallbackEi(void *this_ptr, i32 session_id) {
    resolve_syms();
    void *sink = this_ptr ? *(void * const *)((const u8 *)this_ptr + 4) : 0;
    i32 stype = sink ? *(const i32 *)((const u8 *)sink + 0x18) : 0;
    if (stype == 1) {
        i32 suppress_stop = 0;
        q_lock();
        if (g_suppressed_guid_active && session_id == g_suppressed_guid_sid) {
            g_suppressed_guid_active = 0;
            suppress_stop = 1;
        }
        q_unlock();
        if (suppress_stop) {
            *((u8 *)sink + 0x2d) = 0;
            char buf[128];
            char *p = put_ts(buf);
            p = put_str(p, "SUPPRESS_AA_GUIDANCE_STOP sid=");
            p = put_i32(p, session_id);
            p = put_char(p, '\n');
            log_line(buf, (i32)(p - buf));
            return;
        }
    }
    if (g_real_audio_play_stop) {
        g_real_audio_play_stop(this_ptr, session_id);
    }
}

/* 3. MessageRouter::sendUnexpectedMessage -> suppress {0x00, 0xFF} */
i32 _ZN13MessageRouter21sendUnexpectedMessageEh(void *this_ptr, u8 chan) {
    char buf[160];
    char *p = put_ts(buf);
    p = put_str(p, "SUPPRESSED_UNEXPECTED_MSG chan=");
    p = put_u32(p, chan);
    p = put_str(p, " router=0x");
    p = put_hex32(p, (u32)this_ptr);
    p = put_char(p, '\n');
    log_line(buf, (i32)(p - buf));
    return 0;
}

static void handle_aa_session_teardown(const char *reason) {
    i32 was_media_active = 0;
    i32 was_nav_active = 0;
    i32 was_pending_clear = 0;
    q_lock();
    was_media_active = g_media_cluster_active;
    g_media_cluster_active = 0;
    g_media_state = 1U;
    g_media_have_pos = 0;
    g_media_pos_sec = 0U;
    g_media_duration_sec = 0U;
    g_media_disp_len = 0U;
    g_media_disp_utf8[0] = 0;
    g_marquee_len = 0U;
    g_marquee_offset = 0U;
    g_marquee_scroll_needed = 0;
    g_marquee_phase = 0;
    g_hist_len = 0U;
    g_hist_idx = 0U;
    g_media_track_num = 0U;
    g_media_playlist_len = 0U;
    g_media_source_len = 0U;
    g_have_prev_key = 0;
    g_last_48f_sent = 0;

    was_nav_active = g_nav_active;
    was_pending_clear = g_pending_clear;
    g_started_ep = 0;
    g_boot_complete_sent = 0;
    g_oem_navi_took_over = 0;
    g_suppress_aa_guidance = 0;
    g_suppressed_guid_active = 0;
    g_suppressed_guid_sid = -1;
    g_oem_searching_seen = 0;
    g_have_f4_tx = 0;
    g_f4_reconfirm_pending = 0;
    g_f4_reconfirm_armed = 0;
    g_nav_active = 0;
    g_pending_clear = 0;
    reset_turn_dist_state();
    if (was_nav_active || was_pending_clear) {
        g_need_reconnect_idle_clear = 1;
    }
    q_unlock();

    if (was_media_active) {
        u8 clr[6] = { 0x04, 0x8F, 0x03, 0x01, 0x00, 0x00 };
        queue_48f_pkt(clr, 6U, 1);
        log_simple("MEDIA_TEARDOWN_CLEAR_0x48F");
    }
    if (was_nav_active || was_pending_clear) {
        emit_idle_clear(reason);
    } else {
        write_nav_active_flag(0);
        write_oem_searching_flag(0);
    }
}

void _ZN21CAndroidAutoInterface16deinitProjectionEv(void *this_ptr) {
    resolve_syms();
    handle_aa_session_teardown("CLEAR_ON_AA_DEINIT");
    if (g_real_deinit_proj) g_real_deinit_proj(this_ptr);
}

void _ZN16CAndroidAutoMain8shutdownEv(void *this_ptr) {
    resolve_syms();
    handle_aa_session_teardown("CLEAR_ON_AA_SHUTDOWN");
    if (g_real_aa_main_shutdown) g_real_aa_main_shutdown(this_ptr);
}

void _ZN11GalReceiver8shutdownEv(void *this_ptr) {
    resolve_syms();
    handle_aa_session_teardown("CLEAR_ON_GAL_SHUTDOWN");
    if (g_real_gal_shutdown) g_real_gal_shutdown(this_ptr);
}

/* Optional Android Auto DPI override (reads /navi/AA_DPI.txt or persisted /usr_data/dh_gcs_v1/aa_dpi.conf) */
static i32 parse_dpi_buf(const char *buf, i32 len) {
    i32 i = 0;
    while (i < len) {
        while (i < len && (buf[i] == ' ' || buf[i] == '\t' || buf[i] == '\r' || buf[i] == '\n')) {
            i++;
        }
        if (i >= len) break;
        if (buf[i] == '#') {
            while (i < len && buf[i] != '\n') i++;
            continue;
        }
        if (i + 4 <= len &&
            (buf[i] == 'D' || buf[i] == 'd') &&
            (buf[i + 1] == 'P' || buf[i + 1] == 'p') &&
            (buf[i + 2] == 'I' || buf[i + 2] == 'i') &&
            buf[i + 3] == '=') {
            i += 4;
            while (i < len && (buf[i] == ' ' || buf[i] == '\t')) i++;
        }
        if (i < len && buf[i] >= '0' && buf[i] <= '9') {
            i32 val = 0;
            i32 digits = 0;
            while (i < len && buf[i] >= '0' && buf[i] <= '9') {
                if (digits < 6) val = val * 10 + (buf[i] - '0');
                digits++;
                i++;
            }
            while (i < len && (buf[i] == ' ' || buf[i] == '\t')) i++;
            if (i >= len || buf[i] == '\r' || buf[i] == '\n' || buf[i] == '#') {
                if (val >= 100 && val <= 260) return val;
            }
            return 0;
        }
        while (i < len && buf[i] != '\n') i++;
    }
    return 0;
}

static i32 read_configured_aa_dpi(void) {
    static const char *const paths[6] = {
        "/tmp/aa_dpi_override.txt",
        "/navi/AA_DPI.txt",
        "/navi/aa_dpi.txt",
        "/navi/AA_DPI.TXT",
        "/navi/AA_DPI",
        "/usr_data/dh_gcs_v1/aa_dpi.conf"
    };
    u32 idx;
    for (idx = 0; idx < 6; idx++) {
        i32 fd = sys2(__NR_open, (i32)paths[idx], O_RDONLY);
        if (fd >= 0) {
            char buf[128];
            i32 n = sys3(__NR_read, fd, (i32)buf, (i32)(sizeof(buf) - 1));
            sys1(__NR_close, fd);
            if (n > 0) {
                i32 dpi = parse_dpi_buf(buf, n);
                if (dpi >= 100 && dpi <= 260) return dpi;
            }
        }
    }
    return 0;
}

i32 _ZN9VideoSink25addSupportedConfigurationEiiiii(
    void *this_ptr, i32 res, i32 fps, i32 w_margin, i32 h_margin, i32 density)
{
    resolve_syms();
    i32 cfg_dpi = read_configured_aa_dpi();
    if (cfg_dpi >= 100 && cfg_dpi <= 260) {
        char buf[192];
        char *p = put_ts(buf);
        p = put_str(p, "AA_DPI_OVERRIDE res=");
        p = put_i32(p, res);
        p = put_str(p, " fps=");
        p = put_i32(p, fps);
        p = put_str(p, " orig=");
        p = put_i32(p, density);
        p = put_str(p, " new=");
        p = put_i32(p, cfg_dpi);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
        density = cfg_dpi;
    }
    if (g_real_add_video_cfg) {
        return g_real_add_video_cfg(this_ptr, res, fps, w_margin, h_margin, density);
    }
    return 0;
}

/* 4. NavigationStatusEndpoint::addDiscoveryInfo */
void _ZN24NavigationStatusEndpoint16addDiscoveryInfoEP24ServiceDiscoveryResponse(void *this_ptr, void *sdr) {
    resolve_syms();
    i32 stale_session = 0;
    q_lock();
    stale_session = (g_nav_active || g_pending_clear) ? 1 : 0;
    q_unlock();
    if (stale_session) {
        handle_aa_session_teardown("CLEAR_ON_DISCOVERY_STALE");
    }
    q_lock();
    g_nav_ep = this_ptr;
    g_started_ep = 0;
    g_boot_complete_sent = 0;
    g_v2_raw_count = 0;
    g_v2_dist_raw_cnt = 0;
    g_oem_navi_took_over = 0;
    g_suppress_aa_guidance = 0;
    g_suppressed_guid_active = 0;
    g_suppressed_guid_sid = -1;
    g_oem_searching_seen = 0;
    g_have_f4_tx = 0;
    g_f4_reconfirm_pending = 0;
    g_f4_reconfirm_armed = 0;
    q_unlock();

    if (this_ptr) {
        char buf[160];
        char *p = put_ts(buf);
        p = put_str(p, "DISCOVERY this=0x");
        p = put_hex32(p, (u32)this_ptr);
        p = put_str(p, " min_ms=");
        p = put_u32(p, *(const u32 *)((const u8 *)this_ptr + 0x14));
        p = put_str(p, " type=");
        p = put_u32(p, *(const u32 *)((const u8 *)this_ptr + 0x24));
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }

    if (g_real_add_discovery) {
        g_real_add_discovery(this_ptr, sdr);
    }
}

/* 5. ProtocolEndpointBase::onChannelOpened */
void _ZN20ProtocolEndpointBase15onChannelOpenedEh(void *this_ptr, u8 chan) {
    resolve_syms();
    if (g_real_on_chan_open) {
        g_real_on_chan_open(this_ptr, chan);
    }
    if (this_ptr != 0 && (this_ptr == g_media_ep || this_ptr == g_nav_ep)) {
        i32 was_media_active = 0;
        q_lock();
        was_media_active = g_media_cluster_active;
        g_media_cluster_active = 0;
        g_media_state = 1U;
        g_media_have_pos = 0;
        g_media_pos_sec = 0U;
        g_media_duration_sec = 0U;
        g_media_disp_len = 0U;
        g_media_disp_utf8[0] = 0;
        g_marquee_len = 0U;
        g_marquee_offset = 0U;
        g_marquee_scroll_needed = 0;
        g_marquee_phase = 0;
        g_hist_len = 0U;
        g_hist_idx = 0U;
        g_media_track_num = 0U;
        g_media_playlist_len = 0U;
        g_media_source_len = 0U;
        g_have_prev_key = 0;
        g_last_48f_sent = 0;
        q_unlock();
        if (was_media_active) {
            u8 clr[6] = { 0x04, 0x8F, 0x03, 0x01, 0x00, 0x00 };
            queue_48f_pkt(clr, 6U, 1);
            log_simple("MEDIA_CHAN_CLOSED_CLEAR_0x48F");
        }
    }
    if (this_ptr != 0 && this_ptr == g_nav_ep) {
        i32 do_reclear = 0;
        q_lock();
        if (g_need_reconnect_idle_clear && !g_nav_active && !g_oem_navi_took_over) {
            g_need_reconnect_idle_clear = 0;
            do_reclear = 1;
        }
        q_unlock();
        ensure_cantp_worker();
        if (do_reclear) {
            emit_idle_clear("RECLEAR_ON_NAV_RECONNECT");
        }
        maybe_send_nav_start(this_ptr, "SENT_NAV_START(0x8001)");
        if (!g_boot_complete_sent) {
            queue_boot_complete();
            g_boot_complete_sent = 1;
        }
    }
}

/* 6. ProtocolEndpointBase::onChannelClosed */
void _ZN20ProtocolEndpointBase15onChannelClosedEh(void *this_ptr, u8 chan) {
    resolve_syms();
    if (g_real_on_chan_closed) {
        g_real_on_chan_closed(this_ptr, chan);
    }
    if (this_ptr != 0 && (this_ptr == g_media_ep || this_ptr == g_nav_ep)) {
        i32 was_media_active = 0;
        q_lock();
        was_media_active = g_media_cluster_active;
        g_media_cluster_active = 0;
        g_media_state = 1U;
        g_media_have_pos = 0;
        g_media_pos_sec = 0U;
        g_media_duration_sec = 0U;
        g_media_disp_len = 0U;
        g_media_disp_utf8[0] = 0;
        g_marquee_len = 0U;
        g_marquee_offset = 0U;
        g_marquee_scroll_needed = 0;
        g_marquee_phase = 0;
        g_hist_len = 0U;
        g_hist_idx = 0U;
        g_media_track_num = 0U;
        g_media_playlist_len = 0U;
        g_media_source_len = 0U;
        g_have_prev_key = 0;
        g_last_48f_sent = 0;
        q_unlock();
        if (was_media_active) {
            u8 clr[6] = { 0x04, 0x8F, 0x03, 0x01, 0x00, 0x00 };
            queue_48f_pkt(clr, 6U, 1);
            log_simple("MEDIA_CHAN_CLOSED_CLEAR_0x48F");
        }
    }
    if (this_ptr != 0 && this_ptr == g_nav_ep) {
        i32 do_idle_clear = 0;
        q_lock();
        g_started_ep = 0;
        g_boot_complete_sent = 0;
        g_oem_navi_took_over = 0;
        g_suppress_aa_guidance = 0;
        g_suppressed_guid_active = 0;
        g_suppressed_guid_sid = -1;
        g_oem_searching_seen = 0;
        g_have_f4_tx = 0;
        g_f4_reconfirm_pending = 0;
        g_f4_reconfirm_armed = 0;
        if (g_nav_active || g_pending_clear) {
            g_nav_active = 0;
            g_pending_clear = 0;
            g_need_reconnect_idle_clear = 1;
            reset_turn_dist_state();
            do_idle_clear = 1;
        }
        q_unlock();
        if (do_idle_clear) {
            emit_idle_clear("CLEAR_ON_CHANNEL_CLOSED");
        } else {
            log_simple("NAV_CHAN_CLOSED (already idle)");
        }
    }
}

/* 7. NavigationStatusEndpoint::routeMessage */
i32 _ZN24NavigationStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE(
    void *this_ptr, u8 chan, u16 msg_id, const void *sp_buf)
{
    resolve_syms();
    if (!g_nav_ep && this_ptr) g_nav_ep = this_ptr;

    const u8 *payload = 0;
    i32 len = -1;
    if (sp_buf) {
        const u8 *io = *(const u8 * const *)((const u8 *)sp_buf + 4);
        if (io) {
            const u8 *base = *(const u8 * const *)(io + 0);
            i32 pos = *(const i32 *)(io + 8);
            i32 end = *(const i32 *)(io + 12);
            if (base && pos >= 0 && end >= pos + 2 && (end - pos - 2) <= 65536) {
                payload = base + pos + 2;
                len = end - pos - 2;
            }
        }
    }

    if (msg_id == 0x8006U) {
        if (payload && len >= 0) handle_0x8006(payload, len);
        return 0;
    }
    if (msg_id == 0x8007U) {
        if (payload && len >= 0) handle_0x8007(payload, len);
        return 0;
    }

    i32 rc = -1;
    if (g_real_route_msg) {
        rc = g_real_route_msg(this_ptr, chan, msg_id, sp_buf);
    }

    if (payload && len >= 0) {
        if (msg_id == 0x8003U) {
            handle_0x8003(payload, len);
            if (g_started_ep != this_ptr && this_ptr) {
                maybe_send_nav_start(this_ptr, "FALLBACK_NAV_START(0x8001)");
            }
        } else if (msg_id == 0x8004U) {
            handle_0x8004(payload, len);
        } else if (msg_id == 0x8005U) {
            handle_0x8005(payload, len);
        } else {
            char buf[256];
            char *p = put_ts(buf);
            p = put_str(p, "RX_OTHER id=0x");
            p = put_hex16(p, msg_id);
            p = put_str(p, " len=");
            p = put_i32(p, len);
            p = put_str(p, " rc=0x");
            p = put_hex32(p, (u32)rc);
            p = put_str(p, " HEX=");
            p = put_hex_buf(p, payload, (len > 48) ? 48 : len, 150);
            p = put_char(p, '\n');
            log_line(buf, (i32)(p - buf));
        }
    }

    return rc;
}

/* =========================================================================
 * AA Media -> Cluster iPod (0x61 / 0x48F opcode 0x01) + Live Play Time (0x114)
 * ========================================================================= */
static void handle_media_0x8001(const u8 *pay, i32 len) {
    i32 pos = 0;
    u32 state = 0U;
    i32 have_state = 0;
    u8 msrc[MAX_ROAD_UTF8];
    u32 msrc_len = 0U;
    u32 psec = 0U;
    i32 have_psec = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1U && wtype == 0U) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            state = (u32)v;
            have_state = 1;
        } else if (fnum == 2U && wtype == 2U) {
            u64 l = 0;
            if (!pb_read_varint(pay, len, &pos, &l)) break;
            if (l > (u64)(len - pos)) break;
            pb_copy_str(pay + pos, (u32)l, msrc, MAX_ROAD_UTF8, &msrc_len);
            pos += (i32)l;
        } else if (fnum == 3U && wtype == 0U) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            psec = (u32)v;
            have_psec = 1;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    struct timeval32 tv;
    tv.tv_sec = 0;
    tv.tv_usec = 0;
    sys2(__NR_gettimeofday, (i32)&tv, 0);

    i32 cluster_active = 0;
    u32 cur_state = 0U;
    i32 cur_have_pos = 0;
    u32 cur_pos = 0U;
    q_lock();
    if (msrc_len > 0U) {
        if (g_media_source_len > 0U &&
            (msrc_len != g_media_source_len || !bytes_eq(msrc, g_media_source_utf8, msrc_len))) {
            g_hist_len = 0U;
            g_hist_idx = 0U;
            g_media_track_num = 0U;
            g_media_playlist_len = 0U;
        }
        copy_bytes(g_media_source_utf8, msrc, msrc_len);
        g_media_source_utf8[msrc_len] = 0;
        g_media_source_len = msrc_len;
    }
    u32 eff_state = have_state ? state : g_media_state;
    if (have_state) g_media_state = state;
    if (have_psec) {
        /* AA sends floor(t)+1 while PLAYING(2) and floor(t) while PAUSED(3) */
        g_media_pos_sec = (eff_state == 2U && psec > 0U) ? (psec - 1U) : psec;
        g_media_have_pos = 1;
    } else if (have_state && state == 1U) {
        g_media_have_pos = 0;
        g_media_pos_sec = 0U;
    }
    cluster_active = g_media_cluster_active;
    cur_state = g_media_state;
    cur_have_pos = g_media_have_pos;
    cur_pos = g_media_pos_sec;
    q_unlock();

    {
        i32 dt_log = tv.tv_sec - g_last_mstat_log_sec;
        i32 should_log = (cur_state != g_last_mstat_state ||
                          cluster_active != g_last_mstat_active ||
                          !cur_have_pos ||
                          g_last_mstat_pos == 0xFFFFFFFFU ||
                          (cur_pos != g_last_mstat_pos && cur_pos != g_last_mstat_pos + 1U) ||
                          dt_log < 0 || dt_log >= 30) ? 1 : 0;
        g_last_mstat_pos = cur_have_pos ? cur_pos : 0xFFFFFFFFU;
        if (should_log) {
            g_last_mstat_state = cur_state;
            g_last_mstat_active = cluster_active;
            g_last_mstat_log_sec = tv.tv_sec;
            char buf[160];
            char *p = put_ts(buf);
            p = put_str(p, "RX_MEDIA_STATUS state=");
            p = put_u32(p, cur_state);
            p = put_str(p, " pos=");
            if (cur_have_pos) p = put_u32(p, cur_pos); else p = put_str(p, "-");
            p = put_str(p, " active=");
            p = put_i32(p, cluster_active);
            p = put_char(p, '\n');
            log_line(buf, (i32)(p - buf));
        }
    }

    if (cluster_active) {
        emit_media_114_now(0);
    }
}

static void handle_media_0x8003(const u8 *pay, i32 len) {
    i32 pos = 0;
    u8 song[MAX_MEDIA_UTF8];     u32 slen = 0U;
    u8 artist[MAX_MEDIA_UTF8];   u32 alen = 0U;
    u8 playlist[MAX_MEDIA_UTF8]; u32 pl_len = 0U;
    u32 dur = 0U;
    i32 have_dur = 0;

    while (pos < len) {
        u64 tag = 0;
        if (!pb_read_varint(pay, len, &pos, &tag)) break;
        u32 fnum = (u32)(tag >> 3);
        u32 wtype = (u32)(tag & 7U);
        if (fnum == 1U && wtype == 2U) {
            u64 l = 0;
            if (!pb_read_varint(pay, len, &pos, &l)) break;
            if (l > (u64)(len - pos)) break;
            pb_copy_str(pay + pos, (u32)l, song, MAX_MEDIA_UTF8, &slen);
            pos += (i32)l;
        } else if (fnum == 2U && wtype == 2U) {
            u64 l = 0;
            if (!pb_read_varint(pay, len, &pos, &l)) break;
            if (l > (u64)(len - pos)) break;
            pb_copy_str(pay + pos, (u32)l, artist, MAX_MEDIA_UTF8, &alen);
            pos += (i32)l;
        } else if (fnum == 5U && wtype == 2U) {
            u64 l = 0;
            if (!pb_read_varint(pay, len, &pos, &l)) break;
            if (l > (u64)(len - pos)) break;
            pb_copy_str(pay + pos, (u32)l, playlist, MAX_MEDIA_UTF8, &pl_len);
            pos += (i32)l;
        } else if (fnum == 6U && wtype == 0U) {
            u64 v = 0;
            if (!pb_read_varint(pay, len, &pos, &v)) break;
            dur = (u32)v;
            have_dur = 1;
        } else {
            if (!pb_skip(pay, len, &pos, wtype)) break;
        }
    }

    u8 norm_song[MAX_MEDIA_UTF8]; u32 nslen = 0U;
    u8 norm_art[MAX_MEDIA_UTF8];  u32 nalen = 0U;
    i32 song_ok = (slen > 0U) ? utf8_normalize_and_check_supported(song, slen, norm_song, MAX_MEDIA_UTF8, &nslen) : 0;
    i32 art_ok  = (alen > 0U) ? utf8_normalize_and_check_supported(artist, alen, norm_art, MAX_MEDIA_UTF8, &nalen) : 0;

    u8 disp[MAX_MEDIA_UTF8];
    u32 dlen = 0U;
    if (song_ok && art_ok) {
        copy_bytes(disp, norm_song, nslen);
        dlen = nslen;
        if (dlen + 3U < MAX_MEDIA_UTF8) {
            disp[dlen++] = ' ';
            disp[dlen++] = '-';
            disp[dlen++] = ' ';
            u32 room = (MAX_MEDIA_UTF8 - 1U) - dlen;
            u32 cpy = (nalen > room) ? room : nalen;
            copy_bytes(disp + dlen, norm_art, cpy);
            dlen += cpy;
        }
        disp[dlen] = 0;
    } else if (song_ok && !art_ok) {
        copy_bytes(disp, norm_song, nslen);
        dlen = nslen;
        disp[dlen] = 0;
    } else if (!song_ok && art_ok) {
        copy_bytes(disp, norm_art, nalen);
        dlen = nalen;
        disp[dlen] = 0;
    } else if (!song_ok && !art_ok && (slen > 0U || alen > 0U)) {
        static const u8 fallback_aa[] = "Android Auto \xeb\xaf\xb8\xeb\x94\x94\xec\x96\xb4"; /* Android Auto 미디어 */
        copy_bytes(disp, fallback_aa, sizeof(fallback_aa) - 1U);
        dlen = sizeof(fallback_aa) - 1U;
        disp[dlen] = 0;
    } else {
        disp[0] = 0;
    }

    u16 m_u16[MARQUEE_MAX_CHARS];
    u32 m_len = utf8_to_u16_units(disp, dlen, m_u16, MARQUEE_MAX_CHARS);
    u32 vis_w = u16_slice_vis_width(m_u16, 0U, m_len);
    i32 need_scroll = (vis_w > MARQUEE_FIT_WIDTH || m_len > MAX_MEDIA_UTF16) ? 1 : 0;

    u8 song_u16[MAX_MEDIA_UTF16 * 2];
    u32 song_u16_bytes = (slen > 0U) ? (utf8_to_utf16le(song, slen, song_u16, MAX_MEDIA_UTF16) * 2U) : 0U;
    i32 is_unk = (slen > 0U && is_unknown_song_u16(song_u16, song_u16_bytes)) ? 1 : 0;

    u32 song_hash = 2166136261U;
    if (slen > 0U) song_hash = fnv1a_32_update(song_hash, song, slen);
    {
        u8 sep = 0x1FU;
        song_hash = fnv1a_32_update(song_hash, &sep, 1U);
    }
    if (alen > 0U) song_hash = fnv1a_32_update(song_hash, artist, alen);

    struct timeval32 tv;
    tv.tv_sec = 0;
    tv.tv_usec = 0;
    sys2(__NR_gettimeofday, (i32)&tv, 0);

    i32 cluster_active = 0;
    i32 track_changed = 0;
    i32 disp_changed = 0;
    u16 cur_trk = 0U;
    q_lock();
    if (pl_len > 0U) {
        if (g_media_playlist_len > 0U &&
            (pl_len != g_media_playlist_len || !bytes_eq(playlist, g_media_playlist_utf8, pl_len))) {
            g_hist_len = 0U;
            g_hist_idx = 0U;
            g_media_track_num = 0U;
        }
        copy_bytes(g_media_playlist_utf8, playlist, pl_len);
        g_media_playlist_utf8[pl_len] = 0;
        g_media_playlist_len = pl_len;
    }
    if ((slen > 0U || alen > 0U) && !is_unk) {
        i32 was_same = (g_hist_len > 0U && g_hist_hashes[g_hist_idx] == song_hash) ? 1 : 0;
        i32 is_prev_hint = (g_have_prev_key && !elapsed_ms_since(g_prev_key_sec, g_prev_key_usec, 3000U)) ? 1 : 0;
        track_changed = update_track_history_locked(song_hash, is_prev_hint);
        if (!was_same) {
            g_have_prev_key = 0;
        }
    }
    if (m_len != g_marquee_len ||
        (m_len > 0U && !bytes_eq((const u8 *)m_u16, (const u8 *)g_marquee_u16, m_len * 2U))) {
        disp_changed = 1;
    }
    if (dlen > 0U) copy_bytes(g_media_disp_utf8, disp, dlen);
    g_media_disp_utf8[dlen] = 0;
    g_media_disp_len = dlen;
    if (m_len > 0U) copy_bytes((u8 *)g_marquee_u16, (const u8 *)m_u16, m_len * 2U);
    g_marquee_len = m_len;
    g_marquee_scroll_needed = need_scroll;
    if (have_dur) g_media_duration_sec = dur;
    if (disp_changed) {
        g_marquee_offset = 0U;
        g_marquee_phase = 0;
        g_marquee_ts_sec = tv.tv_sec;
        g_marquee_ts_usec = tv.tv_usec;
    }
    cur_trk = g_media_track_num;
    cluster_active = g_media_cluster_active;
    q_unlock();

    {
        char buf[448];
        char *p = put_ts(buf);
        p = put_str(p, "RX_MEDIA_META dur=");
        p = put_u32(p, have_dur ? dur : 0U);
        p = put_str(p, " trk=");
        p = put_u32(p, (u32)cur_trk);
        p = put_str(p, " w=");
        p = put_u32(p, vis_w);
        p = put_str(p, " scr=");
        p = put_i32(p, need_scroll);
        p = put_str(p, " active=");
        p = put_i32(p, cluster_active);
        if (pl_len > 0U) {
            u32 pn = (pl_len > 48U) ? 48U : pl_len;
            p = put_str(p, " pl=[");
            copy_bytes((u8 *)p, playlist, pn);
            p += pn;
            p = put_char(p, ']');
        }
        p = put_str(p, " disp=[");
        if (dlen > 0U) {
            u32 n = (dlen > 160U) ? 160U : dlen;
            copy_bytes((u8 *)p, disp, n);
            p += n;
        }
        p = put_str(p, "]\n");
        log_line(buf, (i32)(p - buf));
    }

    if (cluster_active && m_len > 0U && disp_changed) {
        u8 pkt[80];
        u32 plen = 0U;
        build_48f_pkt_from_u16(m_u16, m_len, pkt, &plen);
        queue_48f_pkt(pkt, plen, 0);
        if (need_scroll) {
            log_simple("TX_0x48F_MARQUEE_ARMED");
        }
    }
    if (cluster_active && track_changed) {
        emit_media_114_now(0);
    }
}

/* 8. MediaPlaybackStatusEndpoint::routeMessage (always forwards to real handler) */
i32 _ZN27MediaPlaybackStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE(
    void *this_ptr, u8 chan, u16 msg_id, const void *sp_buf)
{
    resolve_syms();
    if (!g_media_ep && this_ptr) g_media_ep = this_ptr;

    const u8 *payload = 0;
    i32 len = -1;
    i32 raw_len = -1;
    if (sp_buf) {
        const u8 *io = *(const u8 * const *)((const u8 *)sp_buf + 4);
        if (io) {
            const u8 *base = *(const u8 * const *)(io + 0);
            i32 pos = *(const i32 *)(io + 8);
            i32 end = *(const i32 *)(io + 12);
            if (base && pos >= 0 && end >= pos + 2) {
                raw_len = end - pos - 2;
                if (raw_len <= 16777216) {
                    payload = base + pos + 2;
                    len = raw_len;
                }
            }
        }
    }

    i32 rc = -1;
    if (g_real_media_route_msg) {
        rc = g_real_media_route_msg(this_ptr, chan, msg_id, sp_buf);
    }

    if (payload && len >= 0) {
        if (msg_id == 0x8001U) {
            handle_media_0x8001(payload, len);
        } else if (msg_id == 0x8003U) {
            handle_media_0x8003(payload, len);
        }
    } else if (msg_id == 0x8003U) {
        char buf[128];
        char *p = put_ts(buf);
        p = put_str(p, "RX_MEDIA_META_DROP raw_len=");
        p = put_i32(p, raw_len);
        p = put_char(p, '\n');
        log_line(buf, (i32)(p - buf));
    }
    return rc;
}

/* 8b. InputSource::sendKey hook: capture KEYCODE_MEDIA_PREVIOUS(88) hint for Track 1 prepend */
i32 _ZN11InputSource7sendKeyEyjbbj(
    void *this_ptr, u64 ts, u32 keycode, u8 down, u8 longpress, u32 metastate)
{
    resolve_syms();
    if (keycode == 88U) {
        struct timeval32 ktv;
        ktv.tv_sec = 0;
        ktv.tv_usec = 0;
        sys2(__NR_gettimeofday, (i32)&ktv, 0);
        q_lock();
        g_have_prev_key = 1;
        g_prev_key_sec = ktv.tv_sec;
        g_prev_key_usec = ktv.tv_usec;
        q_unlock();
        if (down != 0U) {
            log_simple("RX_MEDIA_KEY prev=1");
        }
    } else if (keycode == 87U) {
        q_lock();
        g_have_prev_key = 0;
        q_unlock();
    }
    if (g_real_send_key) {
        return g_real_send_key(this_ptr, ts, keycode, down, longpress, metastate);
    }
    return 0;
}

/* 9. AppProjection PF_CAN socket tracking & CAN 0x114 (0x65/0x6F -> iPod 0x61 + live time) */
i32 socket(i32 domain, i32 type, i32 protocol) {
    if (!g_real_socket) g_real_socket = (fn_socket_t)dlsym(RTLD_NEXT, "socket");
    if (!g_real_socket) return -1;
    i32 fd = g_real_socket(domain, type, protocol);
    if (domain == PF_CAN && fd >= 0 && fd < 512) {
        __sync_fetch_and_or(&g_app_can_fd_bits[fd >> 5], (1U << (fd & 31)));
    }
    return fd;
}

i32 close(i32 fd) {
    if (fd >= 0 && fd < 512) {
        __sync_fetch_and_and(&g_app_can_fd_bits[fd >> 5], ~(1U << (fd & 31)));
    }
    if (!g_real_close) g_real_close = (fn_close_t)dlsym(RTLD_NEXT, "close");
    if (g_real_close) return g_real_close(fd);
    return sys1(__NR_close, fd);
}

i32 write(i32 fd, const void *buf, u32 count) {
    if (count == 16U && fd >= 0 && fd < 512 && buf &&
        (__sync_fetch_and_or(&g_app_can_fd_bits[fd >> 5], 0U) & (1U << (fd & 31)))) {
        u32 id = ((const u32 *)buf)[0] & 0x7FFU;
        const u8 *d = ((const u8 *)buf) + 8;
        if (id == 0x114U && (d[0] == 0x65U || d[0] == 0x6FU)) {
            struct timeval32 now;
            now.tv_sec = 0;
            now.tv_usec = 0;
            sys2(__NR_gettimeofday, (i32)&now, 0);

            ensure_cantp_worker();
            i32 valid_pos = 0;
            u32 pos_sec = 0U;
            u32 st = 1U;
            u16 trk = 0U;
            q_lock();
            if (!g_media_cluster_active) {
                g_media_cluster_active = 1;
                g_marquee_offset = 0U;
                g_marquee_phase = 0;
                g_marquee_ts_sec = now.tv_sec;
                g_marquee_ts_usec = now.tv_usec;
                g_last_48f_sent = 0;
            }
            st = g_media_state;
            valid_pos = (g_media_have_pos && st != 1U) ? 1 : 0;
            pos_sec = g_media_pos_sec;
            trk = g_media_track_num;
            q_unlock();

            struct can_frame mod;
            zero_bytes(&mod, sizeof(mod));
            mod.can_id = 0x114U;
            mod.can_dlc = 8;
            build_ipod_114_frame(mod.data, valid_pos, pos_sec, trk);
            can_lock();
            g_have_tx_114 = 1;
            g_last_tx_114_sec = now.tv_sec;
            copy_bytes(g_last_tx_114, mod.data, 8);
            can_unlock();

            {
                i32 dt_log = now.tv_sec - g_last_rw114_log_sec;
                if (st != g_last_rw114_state || valid_pos != g_last_rw114_valid ||
                    trk != g_last_rw114_track || dt_log < 0 || dt_log >= 30) {
                    g_last_rw114_state = st;
                    g_last_rw114_valid = valid_pos;
                    g_last_rw114_track = trk;
                    g_last_rw114_log_sec = now.tv_sec;
                    char lbuf[160];
                    char *p = put_ts(lbuf);
                    p = put_str(p, "REWRITE_0x114_TO_IPOD state=");
                    p = put_u32(p, st);
                    p = put_str(p, " trk=");
                    p = put_u32(p, (u32)trk);
                    p = put_str(p, " pos=");
                    if (valid_pos) p = put_u32(p, pos_sec); else p = put_str(p, "-");
                    p = put_char(p, '\n');
                    log_line(lbuf, (i32)(p - lbuf));
                }
            }

            if (!g_real_write) g_real_write = (fn_write_t)dlsym(RTLD_NEXT, "write");
            if (g_real_write) return g_real_write(fd, &mod, 16U);
            return sys3(__NR_write, fd, (i32)&mod, 16);
        }
    }
    if (!g_real_write) g_real_write = (fn_write_t)dlsym(RTLD_NEXT, "write");
    if (g_real_write) return g_real_write(fd, buf, count);
    return sys3(__NR_write, fd, (i32)buf, (i32)count);
}

/* 10. Intercept AppProjection LgeDBus_CANTPSendMsg 0x490/0x4F4 -> iPod 0x48F (opcode 0x01)
 *     Uses real libdbus iterators when present; NEVER calls new_method_return with serial==0! */
static i32 inspect_cantp_media_msg(void *msg, const u8 **arr_out, i32 *len_out) {
    *arr_out = 0;
    *len_out = 0;
    if (!msg || !g_blk_get_member) return 0;
    const char *m = g_blk_get_member(msg);
    if (!m || !str_eq(m, "LgeDBus_CANTPSendMsg")) return 0;

    if (g_blk_iter_init && g_blk_iter_get_type && g_blk_iter_recurse && g_blk_iter_get_fixed) {
        u8 iter[128] __attribute__((aligned(16)));
        u8 sub[128]  __attribute__((aligned(16)));
        zero_bytes(iter, sizeof(iter));
        zero_bytes(sub, sizeof(sub));
        if (g_blk_iter_init(msg, iter) && g_blk_iter_get_type(iter) == (i32)'a') {
            g_blk_iter_recurse(iter, sub);
            if (g_blk_iter_get_type(sub) == (i32)'y') {
                const u8 *arr = 0;
                i32 n = 0;
                g_blk_iter_get_fixed(sub, &arr, &n);
                if (arr && n >= 2 && arr[0] == 0x04U && (arr[1] == 0x90U || arr[1] == 0xF4U)) {
                    *arr_out = arr;
                    *len_out = n;
                    return 1;
                }
            }
        }
    }
    return 0;
}

void *dbus_connection_send_with_reply_and_block(void *conn, void *msg, i32 timeout_ms, void *error) {
    resolve_blk_dbus_syms();
    const u8 *arr = 0;
    i32 n = 0;
    if (msg && inspect_cantp_media_msg(msg, &arr, &n)) {
        i32 is_clear = (n < 4 || arr[2] == 0U ||
                        (arr[2] == 2U && n >= 5 && arr[3] == 0U && arr[4] == 0U)) ? 1 : 0;
        if (is_clear) {
            q_lock();
            g_media_cluster_active = 0;
            g_last_48f_sent = 0;
            q_unlock();
            u8 clr[6] = { 0x04, 0x8F, 0x03, 0x01, 0x00, 0x00 };
            queue_48f_pkt(clr, 6U, 1);
            log_simple("MEDIA_CLUSTER_OFF_CLEAR_0x48F");
        } else {
            ensure_cantp_worker();
            struct timeval32 now;
            now.tv_sec = 0;
            now.tv_usec = 0;
            sys2(__NR_gettimeofday, (i32)&now, 0);

            u16 m_copy[MARQUEE_MAX_CHARS];
            u32 m_len = 0U;
            i32 need_initial_48f = 0;
            q_lock();
            if (!g_media_cluster_active) {
                g_media_cluster_active = 1;
                g_marquee_offset = 0U;
                g_marquee_phase = 0;
                g_marquee_ts_sec = now.tv_sec;
                g_marquee_ts_usec = now.tv_usec;
                g_last_48f_sent = 0;
                need_initial_48f = 1;
            } else if (!g_last_48f_sent) {
                need_initial_48f = 1;
            }
            /* 0x8003 is authoritative: NEVER wipe cached metadata, mutate track numbers,
             * or reset an active marquee scroll on AppProjection's 1Hz 0x490 heartbeat! */
            if (g_marquee_len > 0U) {
                m_len = g_marquee_len;
                if (need_initial_48f) {
                    copy_bytes((u8 *)m_copy, (const u8 *)g_marquee_u16, m_len * 2U);
                }
            }
            q_unlock();

            u8 pkt[80];
            u32 plen = 0U;
            if (m_len > 0U) {
                if (need_initial_48f) {
                    build_48f_pkt_from_u16(m_copy, m_len, pkt, &plen);
                    if (queue_48f_pkt(pkt, plen, 0)) {
                        log_simple("INTERCEPT_0x490_TO_0x48F");
                    }
                }
            } else {
                u32 avail = (u32)(n - 3);
                u32 cpy = arr[2];
                if (cpy > avail) cpy = avail;
                cpy &= ~1U;
                if (cpy > MAX_MEDIA_UTF16 * 2U) cpy = MAX_MEDIA_UTF16 * 2U;
                pkt[0] = 0x04;
                pkt[1] = 0x8F;
                pkt[2] = (u8)(1U + cpy);
                pkt[3] = 0x01;
                if (cpy > 0U) copy_bytes(&pkt[4], &arr[3], cpy);
                plen = 4U + cpy;
                if (queue_48f_pkt(pkt, plen, 0)) {
                    log_simple("INTERCEPT_0x490_FALLBACK");
                }
            }
        }

        if (g_blk_get_serial && g_blk_set_serial && g_blk_get_serial(msg) == 0U) {
            u32 fake_serial = __sync_add_and_fetch(&g_bridge_fake_serial, 1U);
            if (fake_serial == 0U) fake_serial = __sync_add_and_fetch(&g_bridge_fake_serial, 1U);
            if (fake_serial == 0U) fake_serial = 1U;
            g_blk_set_serial(msg, fake_serial);
        }
        return g_blk_new_method_return ? g_blk_new_method_return(msg) : (void *)0;
    }
    if (g_real_dbus_send_block) return g_real_dbus_send_block(conn, msg, timeout_ms, error);
    return 0;
}
