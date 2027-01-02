#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <stdlib.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/time.h>
#include <sys/socket.h>

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef int i32;

struct FakeController {
    void *vtable;
    u8 active;
    u8 chan;
    u8 pad[2];
    void *router;
};

struct FakeNavEp {
    void *vtable;
    u8 opened;
    u8 chan;
    u8 pad[2];
    u32 unk1, unk2, unk3;
    u32 min_ms;
    u32 img_w;
    u32 img_h;
    u32 depth;
    u32 ctype;
};

struct FakeIoBuffer {
    const u8 *base;
    i32 cap;
    i32 pos;
    i32 end;
};

struct FakeSharedPtr {
    void *ctrl;
    struct FakeIoBuffer *ptr;
};

extern i32  _ZN10Controller18sendVersionRequestEv(void *);
extern void _ZN10Controller18setNavigationFocusE12NavFocusType(void *, i32);
extern void _ZN21CAndroidAutoInterface25appRequestNaviFocusChangeEb(void *, u8);
extern void _ZN18AudioSinkCallbacks21playbackStartCallbackEi(void *, i32);
extern void _ZN18AudioSinkCallbacks20playbackStopCallbackEi(void *, i32);
extern void _ZN18AudioSinkCallbacks21dataAvailableCallbackEiyPhj(void *, i32, unsigned long long, u8 *, u32);
extern i32  _ZN13MessageRouter21sendUnexpectedMessageEh(void *, u8);
extern void _ZN24NavigationStatusEndpoint16addDiscoveryInfoEP24ServiceDiscoveryResponse(void *, void *);
extern void _ZN20ProtocolEndpointBase15onChannelOpenedEh(void *, u8);
extern void _ZN20ProtocolEndpointBase15onChannelClosedEh(void *, u8);
extern i32  _ZN24NavigationStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE(void *, u8, u16, const void *);
extern i32  _ZN27MediaPlaybackStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE(void *, u8, u16, const void *);
extern i32  _ZN11InputSource7sendKeyEyjbbj(void *, unsigned long long, u32, u8, u8, u32);
extern void _ZN21CAndroidAutoInterface14stopProjectionEv(void *);
extern void _ZN21CAndroidAutoInterface16deinitProjectionEv(void *);
extern void _ZN16CAndroidAutoMain8shutdownEv(void *);
extern void _ZN11GalReceiver8shutdownEv(void *);
extern i32  _ZN9VideoSink25addSupportedConfigurationEiiiii(void *, i32, i32, i32, i32, i32);
extern int  fake_get_real_send_key_calls(void);
extern int  fake_get_real_stop_proj_calls(void);
extern int  fake_get_real_deinit_proj_calls(void);
extern int  fake_get_real_aa_main_shutdown_calls(void);
extern int  fake_get_real_gal_shutdown_calls(void);
extern int  fake_get_real_add_video_cfg_calls(void);
extern i32  fake_get_last_video_res(void);
extern i32  fake_get_last_video_fps(void);
extern i32  fake_get_last_video_density(void);
extern void *dbus_message_new_method_call(const char *, const char *, const char *, const char *);
extern void  dbus_message_iter_init_append(void *, void *);
extern int   dbus_message_iter_open_container(void *, int, const char *, void *);
extern int   dbus_message_iter_append_fixed_array(void *, int, const void *, int);
extern int   dbus_message_iter_close_container(void *, void *);
extern void *dbus_connection_send_with_reply_and_block(void *, void *, int, void *);
extern void  dbus_message_unref(void *);

extern int fake_get_real_route_v2_calls(void);
extern int fake_get_queue_unenc_calls(void);
extern const u8 *fake_get_queue_unenc_buf(void);
extern int fake_get_real_unexpected_calls(void);
extern int fake_get_real_nav_focus_calls(void);
extern i32 fake_get_last_nav_focus_type(void);
extern int fake_get_real_app_req_focus_calls(void);
extern u8  fake_get_last_app_req_focus(void);
extern int fake_get_real_audio_start_calls(void);
extern int fake_get_real_audio_stop_calls(void);
extern int fake_get_real_audio_data_calls(void);
extern int fake_get_real_ack_frames_calls(void);
extern i32 fake_get_last_ack_sid(void);
extern u32 fake_get_last_ack_cnt(void);
extern int fake_get_real_set_audio_focus_calls(void);
extern int fake_get_real_media_route_calls(void);
extern int mock_read_can_pipe(void *buf, unsigned int len);
extern int mock_dbus_get_block_calls(void);
extern void *mock_dbus_get_fake_reply_ptr(void);

struct FakeCanFrame {
    u32 can_id;
    u8  can_dlc;
    u8  pad[3];
    u8  data[8];
};

struct MockLinuxAudioSink {
    u8 pad0[0x10];
    void *media_sink;     /* +0x10 */
    u8 pad1[0x04];
    i32 stream_type;      /* +0x18: 1=GUIDANCE, 2=SYSTEM, 3=MEDIA */
    u8 pad2[0x11];
    u8 playing_flag;      /* +0x2d */
    u8 pad3[0x12];
};

struct MockAudioSinkCb {
    void *vtable;
    struct MockLinuxAudioSink *sink; /* +0x04 */
};

extern int mock_dbus_get_cantp_calls(void);

static i32 send_media_msg(void *ep, u16 id, const u8 *pay, i32 plen) {
    u8 stack_buf[512];
    u8 *buf = stack_buf;
    if (plen + 2 > (i32)sizeof(stack_buf)) {
        buf = (u8 *)malloc((size_t)(plen + 2));
        if (!buf) return -1;
    }
    buf[0] = (u8)(id >> 8);
    buf[1] = (u8)(id & 0xff);
    if (plen > 0) memcpy(buf + 2, pay, (size_t)plen);
    struct FakeIoBuffer io = { buf, plen + 2, 0, plen + 2 };
    struct FakeSharedPtr sp = { NULL, &io };
    i32 rc = _ZN27MediaPlaybackStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE(ep, 9, id, &sp);
    if (buf != stack_buf) free(buf);
    return rc;
}

static void *send_mock_cantp_block(const u8 *bytes, int len) {
    void *msg = dbus_message_new_method_call(
        "com.lge.car.micom", "/Dtc", "com.lge.car.micom.dtc", "LgeDBus_CANTPSendMsg");
    u8 iter[64], sub[64];
    memset(iter, 0, sizeof(iter));
    memset(sub, 0, sizeof(sub));
    dbus_message_iter_init_append(msg, iter);
    dbus_message_iter_open_container(iter, 'a', "y", sub);
    const u8 *p = bytes;
    dbus_message_iter_append_fixed_array(sub, 'y', &p, len);
    dbus_message_iter_close_container(iter, sub);
    void *rep = dbus_connection_send_with_reply_and_block(NULL, msg, 1000, NULL);
    dbus_message_unref(msg);
    return rep;
}

static i32 send_msg(struct FakeNavEp *ep, u16 id, const u8 *pay, i32 plen) {
    u8 buf[512];
    buf[0] = (u8)(id >> 8);
    buf[1] = (u8)(id & 0xff);
    if (plen > 0) memcpy(buf + 2, pay, (size_t)plen);
    struct FakeIoBuffer io = { buf, plen + 2, 0, plen + 2 };
    struct FakeSharedPtr sp = { NULL, &io };
    return _ZN24NavigationStatusEndpoint12routeMessageEhtRK10shared_ptrI8IoBufferE(ep, 8, id, &sp);
}

static void hex_to_bytes(const char *hex, u8 *out, i32 *len_out) {
    i32 n = 0;
    while (hex[0] && hex[1]) {
        unsigned int b = 0;
        sscanf(hex, "%2x", &b);
        out[n++] = (u8)b;
        hex += 2;
    }
    *len_out = n;
}

static double now_ms(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (double)tv.tv_sec * 1000.0 + (double)tv.tv_usec / 1000.0;
}

static char read_active_flag(void) {
    FILE *f = fopen("/tmp/aa_nav_active", "r");
    if (!f) return '?';
    int c = fgetc(f);
    fclose(f);
    return (c == EOF) ? '?' : (char)c;
}

static void write_compass_byte(u8 b) {
    int fd = open("/tmp/oem_compass", O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        (void)write(fd, &b, 1);
        close(fd);
    }
}

static void write_oem_searching(int searching) {
    int fd = open("/tmp/oem_searching", O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        const char *s = searching ? "1\n" : "0\n";
        (void)write(fd, s, 2);
        close(fd);
    }
}

static void pb_varint(u8 *out, i32 *p, u32 v) {
    while (v >= 0x80U) {
        out[(*p)++] = (u8)((v & 0x7FU) | 0x80U);
        v >>= 7;
    }
    out[(*p)++] = (u8)v;
}
static void pb_tag(u8 *out, i32 *p, u32 fnum, u32 wt) { pb_varint(out, p, (fnum << 3) | wt); }
static void pb_u32(u8 *out, i32 *p, u32 fnum, u32 val) { pb_tag(out, p, fnum, 0); pb_varint(out, p, val); }
static void pb_bytes(u8 *out, i32 *p, u32 fnum, const u8 *d, i32 len) {
    pb_tag(out, p, fnum, 2);
    pb_varint(out, p, (u32)len);
    if (len > 0) memcpy(out + *p, d, (size_t)len);
    *p += len;
}
static void pb_str(u8 *out, i32 *p, u32 fnum, const char *s) { pb_bytes(out, p, fnum, (const u8 *)s, (i32)strlen(s)); }

static int parse_ts_ms(const char *line, double *out_ms) {
    const char *p = strstr(line, "T=");
    if (!p) return 0;
    long sec = 0, usec = 0;
    if (sscanf(p + 2, "%ld.%ld", &sec, &usec) == 2) {
        *out_ms = (double)sec * 1000.0 + (double)usec / 1000.0;
        return 1;
    }
    return 0;
}

static int check_log_invariants(void) {
    FILE *f = fopen("/tmp/aa_hud_bridge.log", "r");
    if (!f) { printf("FAIL: cannot open /tmp/aa_hud_bridge.log\n"); return 1; }
    char line[768];

    int saw_banner = 0, saw_worker = 0, saw_ver16 = 0, saw_supp = 0, saw_boot = 0;
    int saw_1e5 = 0, saw_hardcoded_2e_2f = 0;
    int saw_f0_right = 0, saw_f4_eta0103 = 0, saw_f4_eta0125 = 0, saw_f0_deokji = 0;
    int saw_f4_real = 0, saw_f0_clear = 0, saw_f4_clear = 0, saw_f4_reconfirm = 0;
    int saw_dup_ignored = 0, saw_cancel_pending = 0;
    int saw_skip_oem = 0, saw_debounced_clear = 0, saw_oem_req = 0;
    int saw_sup_guid_start = 0, saw_sup_guid_stop = 0;
    int saw_srch_start = 0, saw_srch_restore = 0;
    int saw_48f_title = 0, saw_48f_clear = 0, saw_rewrite_114 = 0, saw_intercept_490 = 0;
    int saw_48f_9lana = 0, saw_9lana_meta = 0, saw_ea_meta = 0, saw_cap31 = 0;
    int saw_marquee_armed = 0, saw_bad_fallback = 0, saw_48f_bad_len = 0, saw_meta_drop = 0;
    int saw_aa_fallback_meta = 0, saw_48f_aa_fallback = 0, saw_prev_key = 0;
    int saw_uchiage_only = 0, saw_mixed_reject_aa = 0, saw_curly_norm = 0, saw_baukl_noscroll = 0, saw_symbols_ok = 0, saw_sicha_scroll = 0, saw_brain_scroll = 0, saw_chu_noscroll = 0;
    int saw_clear_aa_deinit = 0, saw_reclear_reconnect = 0, saw_f0_teheran = 0;
    int boot_complete_cnt = 0;
    int cutie_48f_cnt = 0;
    int saw_idle_ff = 0, saw_idle_cached_17 = 0;
    int f4_eta0125_count = 0;

    double last_cantp_ms = -1.0;
    double min_cantp_gap_ms = 999999.0;
    int cantp_count = 0;

    while (fgets(line, sizeof(line), f)) {
        if (strstr(line, "BRIDGE_V50_LOADED")) saw_banner = 1;
        if (strstr(line, "CANTP_WORKER_STARTED")) saw_worker = 1;
        if (strstr(line, "TX_VERSION_REQ 1.6 active=1 chan=0")) saw_ver16 = 1;
        if (strstr(line, "SUPPRESSED_UNEXPECTED_MSG chan=7")) saw_supp = 1;
        if (strstr(line, "TX_BOOT_COMPLETE ok=1 app_id=0x02")) { saw_boot = 1; boot_complete_cnt++; }
        if (strstr(line, "TX_CAN ID=0x1e5")) saw_1e5 = 1;
        if (strstr(line, "TX_CAN ID=0x506")) {
            /* Parse exact DATA byte[3] (compass heading): must NEVER be hardcoded 0x2e or 0x2f */
            const char *dp = strstr(line, "DATA=");
            if (dp) {
                unsigned int d0=0, d1=0, d2=0, d3=0;
                if (sscanf(dp + 5, "%2x %2x %2x %2x", &d0, &d1, &d2, &d3) == 4) {
                    if (d3 == 0x2eU || d3 == 0x2fU) {
                        saw_hardcoded_2e_2f = 1;
                    }
                }
            }
            if (strstr(line, "DATA=ff ff ff ff ff ff 0f 00")) saw_idle_ff = 1;
            if (strstr(line, "DATA=1f 02 2f 17 00 ce 06 00") ||
                strstr(line, "DATA=ff ff ff 17 ff ff 0f 00")) saw_idle_cached_17 = 1;
        }
        if (strstr(line, "TX_0x49B_F0 ok=1 len=10 DATA=04 9b 07 f0 b0 c6 8c d6 04 c8")) saw_f0_right = 1;
        /* "도착 예정 01:03" -> 30 00 31 00 3a 00 30 00 33 00 */
        if (strstr(line, "TX_0x49B_F4 ok=1 len=27 DATA=04 9b 18 f4 00 c4 b3 29 cc 20 00 08 c6 15 c8 20 00 30 00 31 00 3a 00 30 00 33 00")) saw_f4_eta0103 = 1;
        /* "도착 예정 01:25" -> 30 00 31 00 3a 00 32 00 35 00 */
        if (strstr(line, "TX_0x49B_F4 ok=1 len=27 DATA=04 9b 18 f4 00 c4 b3 29 cc 20 00 08 c6 15 c8 20 00 30 00 31 00 3a 00 32 00 35 00")) {
            saw_f4_eta0125 = 1;
            f4_eta0125_count++;
        }
        if (strstr(line, "TX_0x49B_F0 ok=1 len=22 DATA=04 9b 13 f0 55 b3 c0 c9 32 00 50 ad 28 cc 5c b8 20 00 29 bc 74 ba")) saw_f0_deokji = 1;
        if (strstr(line, "TX_0x49B_F4 ok=1 len=11 DATA=04 9b 08 f4 00 15 ac a8 b0 ed c5")) saw_f4_real = 1;
        if (strstr(line, "TX_0x49B_F0 ok=1 len=6 DATA=04 9b 03 f0 00 00")) saw_f0_clear = 1;
        if (strstr(line, "TX_0x49B_F4 ok=1 len=6 DATA=04 9b 03 f4 00 00")) saw_f4_clear = 1;
        if (strstr(line, "TX_0x49B_F4_RECONFIRM")) saw_f4_reconfirm = 1;
        if (strstr(line, "RX_0x8003_DUP_ACTIVE_IGNORED")) saw_dup_ignored = 1;
        if (strstr(line, "CANCEL_PENDING_CLEAR_ON_ACTIVE")) saw_cancel_pending = 1;
        if (strstr(line, "SKIP_CLEAR_OEM_NAVI_ACTIVE")) saw_skip_oem = 1;
        if (strstr(line, "CLEAR_ON_0x8003_INACTIVE_DEBOUNCED")) saw_debounced_clear = 1;
        if (strstr(line, "OEM_NAVI_TAKEOVER_REQ enable=1")) saw_oem_req = 1;
        if (strstr(line, "SUPPRESS_AA_GUIDANCE_START sid=7")) saw_sup_guid_start = 1;
        if (strstr(line, "SUPPRESS_AA_GUIDANCE_STOP sid=7")) saw_sup_guid_stop = 1;
        if (strstr(line, "OEM_SEARCH_START_DETECTED")) saw_srch_start = 1;
        if (strstr(line, "RESTORE_AA_TBT_AFTER_OEM_SEARCH")) saw_srch_restore = 1;
        /* "밤양갱 - 비비" -> 04 8f 11 01 24 bc 91 c5 31 ac 20 00 2d 00 20 00 44 be 44 be */
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=20 DATA=04 8f 11 01 24 bc 91 c5 31 ac 20 00 2d 00 20 00 44 be 44 be")) saw_48f_title = 1;
        /* "9Lana" -> 04 8f 0b 01 39 00 4c 00 61 00 6e 00 61 00 */
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=14 DATA=04 8f 0b 01 39 00 4c 00 61 00 6e 00 61 00")) saw_48f_9lana = 1;
        /* "Android Auto 미디어" -> 04 8f 21 01 41 00 6e 00 64 00 72 00 6f 00 69 00 64 00 20 00 41 00 75 00 74 00 6f 00 20 00 f8 bb 14 b5 b4 c5 */
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=36 DATA=04 8f 21 01 41 00 6e 00 64 00 72 00 6f 00 69 00 64 00 20 00 41 00 75 00 74 00 6f 00 20 00 f8 bb 14 b5 b4 c5")) saw_48f_aa_fallback = 1;
        if (strstr(line, "RX_MEDIA_META ") && strstr(line, "disp=[Android Auto \xeb\xaf\xb8\xeb\x94\x94\xec\x96\xb4]")) saw_aa_fallback_meta = 1;
        if (strstr(line, "RX_MEDIA_META dur=289 ") && strstr(line, "disp=[Uchiagehanabi]")) saw_uchiage_only = 1;
        if (strstr(line, "RX_MEDIA_META dur=215 ") && strstr(line, "disp=[Android Auto \xeb\xaf\xb8\xeb\x94\x94\xec\x96\xb4]")) saw_mixed_reject_aa = 1;
        if (strstr(line, "RX_MEDIA_META dur=220 ") && strstr(line, "scr=1 ") && strstr(line, "disp=[Lost One's Weeping - Neru]")) saw_curly_norm = 1;
        if (strstr(line, "RX_MEDIA_META dur=236 ") && strstr(line, "scr=0 ") && strstr(line, "disp=[Baukl\xc3\xb6tze - \xec\x82\xac\xec\x99\x80\xeb\x85\xb8 \xed\x9e\x88\xeb\xa1\x9c\xec\x9c\xa0\xed\x82\xa4]")) saw_baukl_noscroll = 1;
        if (strstr(line, "RX_MEDIA_META dur=196 ") && strstr(line, "scr=1 ")) saw_sicha_scroll = 1;
        if (strstr(line, "RX_MEDIA_META dur=171 ") && strstr(line, "scr=1 ")) saw_brain_scroll = 1;
        if (strstr(line, "RX_MEDIA_META dur=184 ") && strstr(line, "scr=0 ") && strstr(line, "disp=[Chu\xe2\x99\xa1" "Chu\xe2\x99\xa1" "Chu (feat. task)]")) saw_chu_noscroll = 1;
        if (strstr(line, "CLEAR_ON_AA_DEINIT")) saw_clear_aa_deinit = 1;
        if (strstr(line, "RECLEAR_ON_NAV_RECONNECT")) saw_reclear_reconnect = 1;
        if (strstr(line, "TX_0x49B_F0 ok=1 len=12 DATA=04 9b 09 f0 4c d1 e4 d5 80 b7 5c b8")) saw_f0_teheran = 1;
        if (strstr(line, "RX_MEDIA_META dur=199 ") && strstr(line, "disp=[\xec\x8a\xa4\xed\x8e\x98\xec\x85\x9c\xec\x95\x84\xec\x9d\xb4\xeb\x8f\x8c\xcb\x9a\xcb\x9a\xe2\x99\xa1\xcb\x9a\xcb\x9a - DAOKO \xc3\x97 Kenshi]")) saw_symbols_ok = 1;
        if (strstr(line, "RX_MEDIA_KEY prev=1")) saw_prev_key = 1;
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=66 DATA=04 8f 3f 01 43 00 75 00 74 00 69 00 65 00")) cutie_48f_cnt++;
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=66 DATA=04 8f 3f 01")) saw_cap31 = 1;
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=68 ") || strstr(line, "DATA=04 8f 41 01")) saw_48f_bad_len = 1;
        if (strstr(line, "TX_0x48F_MEDIA ok=1 len=6 DATA=04 8f 03 01 00 00")) saw_48f_clear = 1;
        if (strstr(line, "TX_0x48F_MARQUEE_ARMED")) saw_marquee_armed = 1;
        if (strstr(line, "REWRITE_0x114_TO_IPOD state=2 trk=1 pos=112")) saw_rewrite_114 = 1;
        if (strstr(line, "INTERCEPT_0x490_TO_0x48F")) saw_intercept_490 = 1;
        if (strstr(line, "INTERCEPT_0x490_FALLBACK")) saw_bad_fallback = 1;
        if (strstr(line, "RX_MEDIA_META dur=234 trk=2 ") && strstr(line, "disp=[9Lana]")) saw_9lana_meta = 1;
        if (strstr(line, "RX_MEDIA_META dur=197 trk=3 ") && strstr(line, "disp=[Electric Angel (feat. Hatsune Miku)]")) saw_ea_meta = 1;
        if (strstr(line, "RX_MEDIA_META_DROP")) saw_meta_drop = 1;

        if (strstr(line, "TX_0x49B_F0 ") || strstr(line, "TX_0x49B_F4 ")) {
            double t = 0.0;
            if (parse_ts_ms(line, &t)) {
                if (last_cantp_ms >= 0.0) {
                    double gap = t - last_cantp_ms;
                    if (gap < min_cantp_gap_ms) min_cantp_gap_ms = gap;
                }
                last_cantp_ms = t;
                cantp_count++;
            }
        }
    }
    fclose(f);

    printf("Checks1: banner=%d worker=%d ver16=%d supp=%d boot=%d no_1e5=%d no_2e2f=%d\n",
           saw_banner, saw_worker, saw_ver16, saw_supp, saw_boot, !saw_1e5, !saw_hardcoded_2e_2f);
    printf("Checks2: f0_right=%d f4_0103=%d f4_0125=%d(cnt=%d) f0_deokji=%d f4_real=%d f0_clr=%d f4_clr=%d reconf=%d\n",
           saw_f0_right, saw_f4_eta0103, saw_f4_eta0125, f4_eta0125_count, saw_f0_deokji, saw_f4_real, saw_f0_clear, saw_f4_clear, saw_f4_reconfirm);
    printf("Checks3: dup_ign=%d cancel_pend=%d skip_oem=%d deb_clr=%d oem_req=%d sup_s=%d sup_e=%d srch_s=%d srch_r=%d idle_ff=%d idle_17=%d\n",
           saw_dup_ignored, saw_cancel_pending, saw_skip_oem, saw_debounced_clear, saw_oem_req, saw_sup_guid_start, saw_sup_guid_stop, saw_srch_start, saw_srch_restore, saw_idle_ff, saw_idle_cached_17);
    printf("Checks4(iPod): t48f=%d 9lana=%d m9=%d mea=%d cap31=%d marq=%d cutie=%d aafb=%d aam=%d prev=%d uchi=%d mixrej=%d curly=%d bauk0=%d sym=%d sicha1=%d brain1=%d chu0=%d badfb=%d badlen=%d drop=%d c48f=%d rw114=%d ic490=%d\n",
           saw_48f_title, saw_48f_9lana, saw_9lana_meta, saw_ea_meta, saw_cap31, saw_marquee_armed, cutie_48f_cnt,
           saw_48f_aa_fallback, saw_aa_fallback_meta, saw_prev_key,
           saw_uchiage_only, saw_mixed_reject_aa, saw_curly_norm, saw_baukl_noscroll, saw_symbols_ok, saw_sicha_scroll, saw_brain_scroll, saw_chu_noscroll,
           saw_bad_fallback, saw_48f_bad_len, saw_meta_drop, saw_48f_clear, saw_rewrite_114, saw_intercept_490);
    printf("Checks5(Teardown): deinit=%d reclear=%d teheran=%d boot_cnt=%d\n",
           saw_clear_aa_deinit, saw_reclear_reconnect, saw_f0_teheran, boot_complete_cnt);
    printf("CAN-TP: count=%d min_gap=%.1f ms (must be >= 240ms)\n", cantp_count, min_cantp_gap_ms);

    if (!saw_banner || !saw_worker || !saw_ver16 || !saw_supp || !saw_boot ||
        saw_1e5 || saw_hardcoded_2e_2f ||
        !saw_f0_right || !saw_f4_eta0103 || !saw_f4_eta0125 || f4_eta0125_count < 2 ||
        !saw_f0_deokji || !saw_f4_real || !saw_f0_clear || !saw_f4_clear || !saw_f4_reconfirm ||
        !saw_dup_ignored || !saw_cancel_pending || !saw_skip_oem || !saw_debounced_clear ||
        !saw_oem_req || !saw_sup_guid_start || !saw_sup_guid_stop ||
        !saw_srch_start || !saw_srch_restore ||
        !saw_48f_title || !saw_48f_9lana || !saw_9lana_meta || !saw_ea_meta || !saw_cap31 || !saw_marquee_armed ||
        cutie_48f_cnt != 2 || !saw_48f_aa_fallback || !saw_aa_fallback_meta || !saw_prev_key ||
        !saw_uchiage_only || !saw_mixed_reject_aa || !saw_curly_norm || !saw_baukl_noscroll || !saw_symbols_ok || !saw_sicha_scroll || !saw_brain_scroll || !saw_chu_noscroll ||
        !saw_clear_aa_deinit || !saw_reclear_reconnect || !saw_f0_teheran || boot_complete_cnt < 3 ||
        saw_bad_fallback || saw_48f_bad_len || saw_meta_drop ||
        !saw_48f_clear || !saw_rewrite_114 || !saw_intercept_490 ||
        !saw_idle_ff || !saw_idle_cached_17 || min_cantp_gap_ms < 240.0) {
        printf("FAIL: v48 bridge log invariant violated!\n");
        return 1;
    }
    return 0;
}

int main(void) {
    unlink("/tmp/oem_compass");
    unlink("/tmp/oem_searching");

    /* 1. AAP v1.6 sendVersionRequest + unexpected msg suppression */
    int fake_router_obj = 0x1234;
    struct FakeController ctrl = { NULL, 1, 0, {0, 0}, &fake_router_obj };
    static const u8 exp_vreq[6] = { 0x00, 0x01, 0x00, 0x01, 0x00, 0x06 };
    if (_ZN10Controller18sendVersionRequestEv(&ctrl) != 0 ||
        memcmp(fake_get_queue_unenc_buf(), exp_vreq, 6) != 0) {
        printf("FAIL: sendVersionRequest mismatch!\n"); return 1;
    }
    if (_ZN13MessageRouter21sendUnexpectedMessageEh(&fake_router_obj, 7) != 0 ||
        fake_get_real_unexpected_calls() != 0) {
        printf("FAIL: sendUnexpectedMessage not suppressed!\n"); return 1;
    }

    struct FakeNavEp ep;
    memset(&ep, 0, sizeof(ep));
    ep.chan = 8; ep.min_ms = 1000; ep.img_w = 200; ep.img_h = 200; ep.depth = 16; ep.ctype = 2;
    _ZN24NavigationStatusEndpoint16addDiscoveryInfoEP24ServiceDiscoveryResponse(&ep, NULL);
    _ZN20ProtocolEndpointBase15onChannelOpenedEh(&ep, 8);
    usleep(100000);

    u8 b[256]; i32 bl = 0;

    /* Test 1: Naver/TMAP single-shot 0x8006 + 0x8007 -> auto F0 then F4 220ms later, <5ms hook return! */
    printf("--- Test 1: Single-shot Naver/TMAP async F0 + F4 ---\n");
    int c_start = mock_dbus_get_cantp_calls();
    hex_to_bytes("0801", b, &bl); send_msg(&ep, 0x8003, b, bl);
    double t0 = now_ms();
    hex_to_bytes("0a1e0a020808120b0a09ec9ab0ed9a8ceca084220b0a09ec9ab0ed9a8ceca084", b, &bl);
    send_msg(&ep, 0x8006, b, bl); /* mtype=8 road="우회전" dest=[] */
    usleep(1000);
    hex_to_bytes("0a0c0a080838120235361801103a12170a0b08e8dd0d12033232351802120530313a303318aa48", b, &bl);
    send_msg(&ep, 0x8007, b, bl); /* dest_m=225000 dest_s=9258 eta="01:03" */
    double dt = now_ms() - t0;
    printf("Single-shot hook dt=%.2f ms\n", dt);
    if (dt >= 100.0) { printf("FAIL: hook blocked (%.2f ms)!\n", dt); return 1; } /* well below 260ms CAN-TP pacing; tolerates shared CI jitter */
    usleep(600000);
    if (mock_dbus_get_cantp_calls() - c_start != 2) {
        printf("FAIL: expected 2 async CAN-TP calls (F0+F4), got %d\n", mock_dbus_get_cantp_calls() - c_start);
        return 1;
    }

    /* Test 1b: 1.5s F4 reconfirm fires cleanly */
    printf("--- Test 1b: 1.5s F4 reconfirm ---\n");
    usleep(1400000);
    if (mock_dbus_get_cantp_calls() - c_start < 3) {
        printf("FAIL: expected F4 reconfirm call after 1.5s, got total=%d\n", mock_dbus_get_cantp_calls() - c_start);
        return 1;
    }

    /* Test 2: Duplicate 0x8003 ACTIVE ignored */
    printf("--- Test 2: Duplicate 0x8003 ACTIVE ignored ---\n");
    int c_dup = mock_dbus_get_cantp_calls();
    hex_to_bytes("0801", b, &bl); send_msg(&ep, 0x8003, b, bl);
    usleep(100000);
    if (mock_dbus_get_cantp_calls() != c_dup) {
        printf("FAIL: duplicate ACTIVE triggered CAN-TP!\n"); return 1;
    }

    /* Test 3: Kakao 0x8003 INACTIVE -> 150ms -> ACTIVE recalc glitch debounced (400ms) */
    printf("--- Test 3: 400ms INACTIVE debounce ---\n");
    int c_deb = mock_dbus_get_cantp_calls();
    hex_to_bytes("0802", b, &bl); send_msg(&ep, 0x8003, b, bl);
    usleep(150000);
    hex_to_bytes("0801", b, &bl); send_msg(&ep, 0x8003, b, bl);
    usleep(500000);
    if (mock_dbus_get_cantp_calls() != c_deb) {
        printf("FAIL: debounced INACTIVE->ACTIVE emitted clear!\n"); return 1;
    }

    /* Test 3b: Normal AA cancel followed 5ms later by Controller::setNavigationFocus(1) MUST STILL CLEAR! */
    printf("--- Test 3b: Normal AA cancel + trailing setNavigationFocus(1) clears HUD/cluster ---\n");
    int c_norm_clr = mock_dbus_get_cantp_calls();
    hex_to_bytes("0802", b, &bl); send_msg(&ep, 0x8003, b, bl);
    usleep(5000);
    _ZN10Controller18setNavigationFocusE12NavFocusType(&ctrl, 1); /* normal AA phone release, NOT appRequestNaviFocusChange! */
    usleep(1050000); /* wait >400ms debounce + F0 clear + 260ms + F4 clear */
    if (read_active_flag() != '0') {
        printf("FAIL: normal AA cancel + setNavigationFocus(1) left /tmp/aa_nav_active=%c!\n", read_active_flag());
        return 1;
    }
    if (mock_dbus_get_cantp_calls() - c_norm_clr < 2) {
        printf("FAIL: normal AA cancel did not emit F0+F4 clear! delta=%d\n", mock_dbus_get_cantp_calls() - c_norm_clr);
        return 1;
    }

    /* Test 4: Kakao delayed first road name -> F0 clear -> F4(01:25) -> F0(덕지2교차로 방면) -> re-emits F4(01:25)! */
    printf("--- Test 4: Delayed first road name refreshes F4 ---\n");
    write_compass_byte(0x17);
    hex_to_bytes("0801", b, &bl); send_msg(&ep, 0x8003, b, bl);
    hex_to_bytes("0a040a020824", b, &bl);
    send_msg(&ep, 0x8006, b, bl); /* mtype=36 road=[] */
    hex_to_bytes("0a070a05120130180112170a0b08b0c90c12033230361802120530313a323518c14e", b, &bl);
    send_msg(&ep, 0x8007, b, bl); /* dest_m=206000 dest_s=10049 eta="01:25" */
    usleep(750000);
    /* Now delayed road="덕지2교차로 방면" arrives! */
    hex_to_bytes("0a1f0a02082412190a17eb8d95eca78032eab590ecb0a8eba19c20ebb0a9eba9b4", b, &bl);
    send_msg(&ep, 0x8006, b, bl);
    usleep(750000);

    /* Test 5: Real 0x8006 destination "강남역" takes priority over ETA */
    printf("--- Test 5: Real 0x8006 destination priority ---\n");
    u8 man[16]; i32 manl = 0; pb_u32(man, &manl, 1, 8);
    u8 ri[64]; i32 ril = 0; pb_str(ri, &ril, 1, "\xec\x9a\xb0\xed\x9a\x8c\xec\xa0\x84");
    u8 step[128]; i32 stepl = 0; pb_bytes(step, &stepl, 1, man, manl); pb_bytes(step, &stepl, 4, ri, ril);
    u8 dst[64]; i32 dstl = 0; pb_str(dst, &dstl, 1, "\xea\xb0\x95\xeb\x82\xa8\xec\x97\xad"); /* 강남역 */
    u8 n06[256]; i32 n06l = 0; pb_bytes(n06, &n06l, 1, step, stepl); pb_bytes(n06, &n06l, 2, dst, dstl);
    send_msg(&ep, 0x8006, n06, n06l);
    usleep(750000);
    int c_after_real = mock_dbus_get_cantp_calls();
    hex_to_bytes("0a0d0a09086912033130351801101d12170a0b0898d10c12033230371802120532333a333118ef46", b, &bl);
    send_msg(&ep, 0x8007, b, bl);
    usleep(350000);
    if (mock_dbus_get_cantp_calls() != c_after_real) {
        printf("FAIL: ETA overwrote real 0x8006 destination!\n"); return 1;
    }

    /* Test 5b: OEM Route Search pause (/tmp/oem_searching=1) & auto-restore on route options (=0) */
    printf("--- Test 5b: OEM route search pause & auto-restore ---\n");
    write_oem_searching(1);
    usleep(120000);
    int c_srch = mock_dbus_get_cantp_calls();
    hex_to_bytes("0a0d0a09086912033130351801101d12170a0b0898d10c12033230371802120532333a333118ef46", b, &bl);
    send_msg(&ep, 0x8007, b, bl);
    usleep(120000);
    if (mock_dbus_get_cantp_calls() != c_srch) {
        printf("FAIL: CAN-TP sent while /tmp/oem_searching=1!\n"); return 1;
    }
    write_oem_searching(0);
    usleep(750000);
    if (mock_dbus_get_cantp_calls() - c_srch < 2) {
        printf("FAIL: AA F0+F4 not restored after /tmp/oem_searching=0 (delta=%d)!\n",
               mock_dbus_get_cantp_calls() - c_srch);
        return 1;
    }

    /* Test 6: Stock Navi takeover via appRequestNaviFocusChange(true) cancels pending clear & queued CAN-TP */
    printf("--- Test 6: Stock Navi takeover via appRequestNaviFocusChange(true) ---\n");
    hex_to_bytes("0802", b, &bl); send_msg(&ep, 0x8003, b, bl); /* schedules debounced clear */
    int c_handoff = mock_dbus_get_cantp_calls();
    _ZN21CAndroidAutoInterface25appRequestNaviFocusChangeEb(&ctrl, 1);
    _ZN10Controller18setNavigationFocusE12NavFocusType(&ctrl, 1);
    if (read_active_flag() != '0') { printf("FAIL: flag not cleared on handoff!\n"); return 1; }
    hex_to_bytes("0802", b, &bl); send_msg(&ep, 0x8003, b, bl); /* trailing INACTIVE */
    usleep(550000);
    if (mock_dbus_get_cantp_calls() != c_handoff) {
        printf("FAIL: clear leaked during stock Navi handoff!\n"); return 1;
    }

    /* Test 7: AA GUIDANCE audio suppressed on takeover; MEDIA untouched; restored on FOCUS_PROJECTED(2) */
    printf("--- Test 7: Guidance audio suppression & media pass-through ---\n");
    int fake_msink = 0x5678;
    struct MockLinuxAudioSink gsink; memset(&gsink, 0, sizeof(gsink));
    gsink.media_sink = &fake_msink; gsink.stream_type = 1; gsink.playing_flag = 1;
    struct MockAudioSinkCb gcb = { NULL, &gsink };

    struct MockLinuxAudioSink msink; memset(&msink, 0, sizeof(msink));
    msink.media_sink = &fake_msink; msink.stream_type = 3; msink.playing_flag = 1;
    struct MockAudioSinkCb mcb = { NULL, &msink };

    u8 pcm[64]; memset(pcm, 0x11, sizeof(pcm));
    _ZN18AudioSinkCallbacks21playbackStartCallbackEi(&gcb, 7);
    _ZN18AudioSinkCallbacks21dataAvailableCallbackEiyPhj(&gcb, 7, 12345ULL, pcm, 64);
    _ZN18AudioSinkCallbacks20playbackStopCallbackEi(&gcb, 7);
    if (fake_get_real_audio_start_calls() != 0 ||
        fake_get_real_audio_data_calls() != 0 ||
        fake_get_real_audio_stop_calls() != 0) {
        printf("FAIL: trailing AA guidance audio was NOT suppressed during OEM takeover!\n");
        return 1;
    }
    if (fake_get_real_ack_frames_calls() != 1 || fake_get_last_ack_sid() != 7 || fake_get_last_ack_cnt() != 1 || gsink.playing_flag != 0) {
        printf("FAIL: suppressed guidance frame did not ackFrames or clear playing flag!\n");
        return 1;
    }

    /* MEDIA stream (3) MUST pass through normally! */
    _ZN18AudioSinkCallbacks21playbackStartCallbackEi(&mcb, 9);
    _ZN18AudioSinkCallbacks21dataAvailableCallbackEiyPhj(&mcb, 9, 22222ULL, pcm, 64);
    _ZN18AudioSinkCallbacks20playbackStopCallbackEi(&mcb, 9);
    if (fake_get_real_audio_start_calls() != 1 ||
        fake_get_real_audio_data_calls() != 1 ||
        fake_get_real_audio_stop_calls() != 1) {
        printf("FAIL: MEDIA audio was wrongly suppressed during OEM takeover!\n");
        return 1;
    }

    /* Restoring PROJECTED(2) MUST re-enable AA guidance audio immediately */
    _ZN10Controller18setNavigationFocusE12NavFocusType(&ctrl, 2);
    _ZN18AudioSinkCallbacks21playbackStartCallbackEi(&gcb, 8);
    if (fake_get_real_audio_start_calls() != 2) {
        printf("FAIL: AA guidance audio did not resume after NAV_FOCUS_PROJECTED(2)!\n");
        return 1;
    }

    /* Test 7b: Ensure Test 4/5 cached compass 0x17 is ALSO emitted on idle clear (Wait: test already ended via OEM takeover!) */
    /* We verify cached compass 0x17 in active 0x506 (Test 4) AND idle 0x506 (below, wait not needed after channel closed). */
    /* Test 8: AA Media -> Cluster iPod v42 (time norm, 0x8003 auth, printable filter, history, playlist reset, marquee) */
    printf("--- Test 8: iPod v42 media bridge (time norm, history, printable filter, marquee) ---\n");
    int fake_media_ep = 0x4321;
    u8 meta[256]; i32 metal = 0;
    pb_str(meta, &metal, 1, "\xeb\xb0\xa4\xec\x96\x91\xea\xb0\xb1"); /* 밤양갱 */
    pb_str(meta, &metal, 2, "\xeb\xb9\x84\xeb\xb9\x84");             /* 비비 */
    pb_str(meta, &metal, 5, "MyMix");
    pb_u32(meta, &metal, 6, 146);
    send_media_msg(&fake_media_ep, 0x8003, meta, metal);

    u8 mst[64]; i32 mstl = 0;
    pb_u32(mst, &mstl, 1, 2);   /* PLAYING */
    pb_u32(mst, &mstl, 3, 113); /* AA sends floor(t)+1=113 -> normalized to 112 (01:52)! */
    send_media_msg(&fake_media_ep, 0x8001, mst, mstl);
    if (fake_get_real_media_route_calls() != 2) {
        printf("FAIL: MediaPlaybackStatusEndpoint::routeMessage not forwarded (%d)!\n",
               fake_get_real_media_route_calls());
        return 1;
    }

    int can_fd = socket(29 /* PF_CAN */, SOCK_RAW, 1);
    if (can_fd < 0) { printf("FAIL: mock PF_CAN socket failed!\n"); return 1; }
    struct FakeCanFrame cfr, cout;
    static const u8 usb_114[8] = { 0x65, 0xff, 0xff, 0xff, 0xff, 0xff, 0xe0, 0x0f };
    static const u8 exp_112[8] = { 0x61, 0xff, 0x00, 0x01, 0xd0, 0x08, 0x1f, 0xff };
    static const u8 exp_113[8] = { 0x61, 0xff, 0x00, 0x01, 0xd4, 0x08, 0x1f, 0xff };
    static const u8 exp_t2[8]  = { 0x61, 0xff, 0x00, 0x02, 0xd4, 0x08, 0x1f, 0xff };
    static const u8 exp_t3[8]  = { 0x61, 0xff, 0x00, 0x03, 0xd4, 0x08, 0x1f, 0xff };

    memset(&cfr, 0, sizeof(cfr));
    cfr.can_id = 0x114; cfr.can_dlc = 8;
    memcpy(cfr.data, usb_114, 8);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_112, 8) != 0) {
        printf("FAIL: 0x114 rewrite mismatch (got %02x %02x %02x %02x %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3],
               cout.data[4], cout.data[5], cout.data[6], cout.data[7]);
        return 1;
    }

    /* Intercept AppProjection 0x490 "밤양갱" -> emits 0x48F "밤양갱 - 비비" */
    int blk_before = mock_dbus_get_block_calls();
    static const u8 p490[] = { 0x04, 0x90, 0x06, 0x24, 0xbc, 0x91, 0xc5, 0x31, 0xac };
    if (send_mock_cantp_block(p490, (int)sizeof(p490)) != mock_dbus_get_fake_reply_ptr() ||
        mock_dbus_get_block_calls() != blk_before) {
        printf("FAIL: 0x490 was not intercepted!\n"); return 1;
    }

    /* v44: Wait 1.65s WITHOUT sending another 0x8001 -> MUST stay 01:52 (NO ghost counting when stalled!) */
    usleep(1650000);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write2(0x114) failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_112, 8) != 0) {
        printf("FAIL: ghost ticker counted up without 0x8001 (got %02x %02x %02x %02x %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3],
               cout.data[4], cout.data[5], cout.data[6], cout.data[7]);
        return 1;
    }
    /* Genuine AA 0x8001 pos=114 (PLAYING) -> normalizes to 01:53! */
    mstl = 0;
    pb_u32(mst, &mstl, 1, 2);
    pb_u32(mst, &mstl, 3, 114);
    send_media_msg(&fake_media_ep, 0x8001, mst, mstl);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write2b(0x114) failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_113, 8) != 0) {
        printf("FAIL: genuine 0x8001 did not advance to 01:53 (got %02x %02x %02x %02x %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3],
               cout.data[4], cout.data[5], cout.data[6], cout.data[7]);
        return 1;
    }

    /* Pause at 01:53 (AA sends floor(t)=113) -> must stay at 01:53 (NO -1s drop)! */
    mstl = 0;
    pb_u32(mst, &mstl, 1, 3);   /* PAUSED */
    pb_u32(mst, &mstl, 3, 113); /* 01:53 */
    send_media_msg(&fake_media_ep, 0x8001, mst, mstl);
    usleep(1150000);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write3(0x114) failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_113, 8) != 0) {
        printf("FAIL: ticker drifted while PAUSED!\n"); return 1;
    }

    /* Resume at 01:53 (AA sends floor(t)+1=114) -> normalizes to 01:53 (NO +1s jump)! */
    mstl = 0;
    pb_u32(mst, &mstl, 1, 2);   /* PLAYING */
    pb_u32(mst, &mstl, 3, 114); /* normalized -> 113 */
    send_media_msg(&fake_media_ep, 0x8001, mst, mstl);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) resume failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_113, 8) != 0) {
        printf("FAIL: resume jumped +1s!\n"); return 1;
    }

    /* Test 8b: >70KB album_art + Japanese-only song "プロポーズ" + printable artist "9Lana" -> disp=[9Lana], trk=2 */
    {
        i32 art_len = 72000;
        u8 *big_meta = (u8 *)malloc(80000);
        if (!big_meta) { printf("FAIL: malloc(80000)\n"); return 1; }
        i32 bl = 0;
        pb_str(big_meta, &bl, 1, "\xe3\x83\x97\xe3\x83\xad\xe3\x83\x9d\xe3\x83\xbc\xe3\x82\xba"); /* プロポーズ */
        big_meta[bl++] = (u8)((4U << 3) | 2U); /* field 4, wire type 2 */
        {
            u32 v = (u32)art_len;
            while (v >= 0x80U) { big_meta[bl++] = (u8)((v & 0x7FU) | 0x80U); v >>= 7; }
            big_meta[bl++] = (u8)v;
        }
        memset(big_meta + bl, 0xAB, (size_t)art_len);
        bl += art_len;
        pb_str(big_meta, &bl, 2, "9Lana");
        pb_str(big_meta, &bl, 5, "MyMix");
        pb_u32(big_meta, &bl, 6, 234);
        send_media_msg(&fake_media_ep, 0x8003, big_meta, bl);
        free(big_meta);
        usleep(350000);
    }

    /* Immediately send TWO delayed stale 0x490 frames -> MUST NOT clobber 9Lana or jump trk! */
    if (send_mock_cantp_block(p490, (int)sizeof(p490)) != mock_dbus_get_fake_reply_ptr()) {
        printf("FAIL: stale 0x490 #1 not intercepted!\n"); return 1;
    }
    static const u8 p490_prop[] = { 0x04, 0x90, 0x0a, 0xd7, 0x30, 0xed, 0x30, 0xdd, 0x30, 0xfc, 0x30, 0xba, 0x30 };
    if (send_mock_cantp_block(p490_prop, (int)sizeof(p490_prop)) != mock_dbus_get_fake_reply_ptr()) {
        printf("FAIL: stale 0x490 #2 not intercepted!\n"); return 1;
    }
    usleep(350000);

    /* Re-pin pos=113 PAUSED to assert exact trk=2 byte sequence */
    mstl = 0; pb_u32(mst, &mstl, 1, 3); pb_u32(mst, &mstl, 3, 113);
    send_media_msg(&fake_media_ep, 0x8001, mst, mstl);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) trk=2 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_t2, 8) != 0) {
        printf("FAIL: stale 0x490 jumped trk (got %02x %02x %02x %02x %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3],
               cout.data[4], cout.data[5], cout.data[6], cout.data[7]);
        return 1;
    }

    /* Test 8c: History PREV (song 1 -> trk=1) and NEXT (song 2 -> trk=2) */
    send_media_msg(&fake_media_ep, 0x8003, meta, metal);
    usleep(320000);
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) prev trk=1 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_113, 8) != 0) {
        printf("FAIL: PREV did not decrement trk 2->1 (got %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3]);
        return 1;
    }
    {
        u8 m9[128]; i32 m9l = 0;
        pb_str(m9, &m9l, 1, "\xe3\x83\x97\xe3\x83\xad\xe3\x83\x9d\xe3\x83\xbc\xe3\x82\xba");
        pb_str(m9, &m9l, 2, "9Lana");
        pb_str(m9, &m9l, 5, "MyMix");
        pb_u32(m9, &m9l, 6, 234);
        send_media_msg(&fake_media_ep, 0x8003, m9, m9l);
        usleep(320000);
    }
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) next trk=2 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_t2, 8) != 0) {
        printf("FAIL: NEXT did not increment trk 1->2!\n"); return 1;
    }

    /* Test 8d: Printable song + unreadable artist "ヤスオ" -> drops artist, trk=3 */
    {
        u8 mea[128]; i32 meal = 0;
        pb_str(mea, &meal, 1, "Electric Angel (feat. Hatsune Miku)");
        pb_str(mea, &meal, 2, "\xe3\x83\xa4\xe3\x82\xb9\xe3\x82\xaa"); /* ヤスオ */
        pb_str(mea, &meal, 5, "MyMix");
        pb_u32(mea, &meal, 6, 197);
        send_media_msg(&fake_media_ep, 0x8003, mea, meal);
        usleep(320000);
    }
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) trk=3 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || memcmp(cout.data, exp_t3, 8) != 0) {
        printf("FAIL: trk=3 mismatch (got %02x %02x %02x %02x %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3],
               cout.data[4], cout.data[5], cout.data[6], cout.data[7]);
        return 1;
    }

    /* Test 8e: Playlist change ("PlaylistB") resets trk -> 1, AND marquee scrolls silently after ~3.2s while PLAYING */
    mstl = 0; pb_u32(mst, &mstl, 1, 2); pb_u32(mst, &mstl, 3, 114);
    send_media_msg(&fake_media_ep, 0x8001, mst, mstl);
    {
        u8 long_meta[256]; i32 ll = 0;
        pb_str(long_meta, &ll, 1, "Cutie Mew Mew Magic (feat. Camellia)");
        pb_str(long_meta, &ll, 2, "\xed\x86\xa0\xeb\xb9\x84 \xed\x8f\xad\xec\x8a\xa4"); /* 토비 폭스 */
        pb_str(long_meta, &ll, 5, "PlaylistB");
        pb_u32(long_meta, &ll, 6, 184);
        send_media_msg(&fake_media_ep, 0x8003, long_meta, ll);
        usleep(350000);
    }
    int cantp_before_marq = mock_dbus_get_cantp_calls();
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) playlist reset trk=1 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || cout.data[2] != 0x00 || cout.data[3] != 0x01) {
        printf("FAIL: PlaylistB did not reset trk to 1 (got %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3]);
        return 1;
    }
    /* Wait 3.4s while PLAYING with 1Hz 0x490 heartbeats mid-scroll (Test 8h: must NOT snap back!) */
    usleep(2900000);
    if (send_mock_cantp_block(p490, (int)sizeof(p490)) != mock_dbus_get_fake_reply_ptr()) {
        printf("FAIL: mid-scroll 0x490 #1 not intercepted!\n"); return 1;
    }
    usleep(550000);
    if (send_mock_cantp_block(p490, (int)sizeof(p490)) != mock_dbus_get_fake_reply_ptr()) {
        printf("FAIL: mid-scroll 0x490 #2 not intercepted!\n"); return 1;
    }
    usleep(200000);
    int cantp_after_marq = mock_dbus_get_cantp_calls();
    printf("Marquee CAN-TP calls delta=%d (must be >= 2)\n", cantp_after_marq - cantp_before_marq);
    if (cantp_after_marq - cantp_before_marq < 2) {
        printf("FAIL: marquee did not scroll while PLAYING!\n"); return 1;
    }

    /* Test 8g: At trk=1, sendKey(88=PREV) + mixed-CJK artist "DAOKO×米津玄師" -> rejected, disp=[Uchiagehanabi], stays trk=1! */
    int fake_input = 0x5555;
    _ZN11InputSource7sendKeyEyjbbj(&fake_input, 1000ULL, 88U, 1, 0, 0);
    {
        u8 mu[128]; i32 mul = 0;
        pb_str(mu, &mul, 1, "Uchiagehanabi");
        pb_str(mu, &mul, 2, "DAOKO\xc3\x97\xe7\xb1\xb3\xe6\xb4\xa5\xe7\x8e\x84\xe5\xb8\xab"); /* DAOKO×米津玄師 */
        pb_str(mu, &mul, 5, "PlaylistB");
        pb_u32(mu, &mul, 6, 289);
        send_media_msg(&fake_media_ep, 0x8003, mu, mul);
        usleep(320000);
    }
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) prev-prepend trk=1 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || cout.data[2] != 0x00 || cout.data[3] != 0x01) {
        printf("FAIL: PREV at trk=1 incremented track (got %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3]);
        return 1;
    }
    {
        u8 long_meta[256]; i32 ll = 0;
        pb_str(long_meta, &ll, 1, "Cutie Mew Mew Magic (feat. Camellia)");
        pb_str(long_meta, &ll, 2, "\xed\x86\xa0\xeb\xb9\x84 \xed\x8f\xad\xec\x8a\xa4");
        pb_str(long_meta, &ll, 5, "PlaylistB");
        pb_u32(long_meta, &ll, 6, 184);
        send_media_msg(&fake_media_ep, 0x8003, long_meta, ll);
        usleep(320000);
    }
    if (write(can_fd, &cfr, 16) != 16) { printf("FAIL: write(0x114) next after prepend trk=2 failed!\n"); return 1; }
    memset(&cout, 0, sizeof(cout));
    if (mock_read_can_pipe(&cout, 16) != 16 || cout.data[2] != 0x00 || cout.data[3] != 0x02) {
        printf("FAIL: NEXT back after prepend did not become trk=2 (got %02x %02x %02x %02x)!\n",
               cout.data[0], cout.data[1], cout.data[2], cout.data[3]);
        return 1;
    }
    if (fake_get_real_send_key_calls() != 1) {
        printf("FAIL: InputSource::sendKey not forwarded (%d)!\n", fake_get_real_send_key_calls()); return 1;
    }

    /* Test 8f: Unprintable song + artist -> "Android Auto 미디어" (NO lone '-') */
    {
        u8 mjp[128]; i32 mjpl = 0;
        pb_str(mjp, &mjpl, 1, "\xe3\x83\xad\xe3\x82\xb9\xe3\x83\x88\xe3\x82\xa2\xe3\x83\xb3\xe3\x83\x96\xe3\x83\xac\xe3\x83\xa9"); /* ロストアンブレラ */
        pb_str(mjp, &mjpl, 2, "\xe7\xa8\xb2\xe8\x91\x89\xe6\x9b\x87"); /* 稲葉曇 */
        pb_str(mjp, &mjpl, 5, "PlaylistB");
        pb_u32(mjp, &mjpl, 6, 204);
        send_media_msg(&fake_media_ep, 0x8003, mjp, mjpl);
        usleep(350000);
    }
    /* Test 8h: Mixed Katakana+ASCII song + Kanji artist -> BOTH rejected -> "Android Auto 미디어" */
    {
        u8 mmix[128]; i32 mmixl = 0;
        pb_str(mmix, &mmixl, 1, "\xe3\x82\xb8\xe3\x82\xa7\xe3\x83\xa9\xe3\x82\xb7\xe3\x82\xb9 (feat. Kafu)");
        pb_str(mmix, &mmixl, 2, "\xe7\x85\xae\xe3\x83\xab\xe6\x9e\x9c\xe5\xae\x9f"); /* 煮ル果実 */
        pb_str(mmix, &mmixl, 5, "PlaylistB");
        pb_u32(mmix, &mmixl, 6, 215);
        send_media_msg(&fake_media_ep, 0x8003, mmix, mmixl);
        usleep(300000);
    }
    /* Test 8i: Curly apostrophe U+2019 normalized to ASCII '\'' -> accepted! */
    {
        u8 mc[128]; i32 mcl = 0;
        pb_str(mc, &mcl, 1, "Lost One\xe2\x80\x99s Weeping");
        pb_str(mc, &mcl, 2, "Neru");
        pb_str(mc, &mcl, 5, "PlaylistB");
        pb_u32(mc, &mcl, 6, 220);
        send_media_msg(&fake_media_ep, 0x8003, mc, mcl);
        usleep(300000);
    }
    /* Test 8j: Real-car confirmed fit "Bauklötze - 사와노 히로유키" (w=208 <= 230) -> scr=0 */
    {
        u8 mb[128]; i32 mbl = 0;
        pb_str(mb, &mbl, 1, "Baukl\xc3\xb6tze");
        pb_str(mb, &mbl, 2, "\xec\x82\xac\xec\x99\x80\xeb\x85\xb8 \xed\x9e\x88\xeb\xa1\x9c\xec\x9c\xa0\xed\x82\xa4"); /* 사와노 히로유키 */
        pb_str(mb, &mbl, 5, "PlaylistB");
        pb_u32(mb, &mbl, 6, 236);
        send_media_msg(&fake_media_ep, 0x8003, mb, mbl);
        usleep(300000);
    }
    /* Test 8k: Cluster-supported symbols (˚, ♡, ×) accepted in both song and artist */
    {
        u8 ms[128]; i32 msl = 0;
        pb_str(ms, &msl, 1, "\xec\x8a\xa4\xed\x8e\x98\xec\x85\x9c\xec\x95\x84\xec\x9d\xb4\xeb\x8f\x8c\xcb\x9a\xcb\x9a\xe2\x99\xa1\xcb\x9a\xcb\x9a"); /* 스페셜아이돌˚˚♡˚˚ */
        pb_str(ms, &msl, 2, "DAOKO \xc3\x97 Kenshi"); /* DAOKO × Kenshi */
        pb_str(ms, &msl, 5, "PlaylistB");
        pb_u32(ms, &msl, 6, 199);
        send_media_msg(&fake_media_ep, 0x8003, ms, msl);
        usleep(300000);
    }
    /* Test 8l: Borderline titles scroll cleanly all the way down to END_WIDTH (196) */
    {
        u8 msi[128]; i32 msil = 0;
        pb_str(msi, &msil, 1, "\xec\x8b\x9c\xec\xb0\xa8 (feat. \xeb\xa1\x9c\xea\xbc\xac & \xea\xb7\xb8\xeb\xa0\x88\xec\x9d\xb4)"); /* 시차 (feat. 로꼬 & 그레이) */
        pb_str(msi, &msil, 2, "\xec\x9a\xb0\xec\x9b\x90\xec\x9e\xac"); /* 우원재 */
        pb_str(msi, &msil, 5, "PlaylistB");
        pb_u32(msi, &msil, 6, 196);
        send_media_msg(&fake_media_ep, 0x8003, msi, msil);
        usleep(320000);
    }
    {
        u8 mbr[128]; i32 mbrl = 0;
        pb_str(mbr, &mbrl, 1, "BRAINWASHED");
        pb_str(mbr, &mbrl, 2, "DECO*27");
        pb_str(mbr, &mbrl, 5, "PlaylistB");
        pb_u32(mbr, &mbrl, 6, 171);
        send_media_msg(&fake_media_ep, 0x8003, mbr, mbrl);
        usleep(320000);
    }
    {
        u8 mcu[128]; i32 mcul = 0;
        pb_str(mcu, &mcul, 1, "Catcher in the Ui");
        pb_str(mcu, &mcul, 2, "Shigure Ui");
        pb_str(mcu, &mcul, 5, "PlaylistB");
        pb_u32(mcu, &mcul, 6, 224);
        send_media_msg(&fake_media_ep, 0x8003, mcu, mcul);
        usleep(350000);
    }
    int cantp_before_8l = mock_dbus_get_cantp_calls();
    usleep(3950000);
    int cantp_after_8l = mock_dbus_get_cantp_calls();
    printf("Test 8l Catcher marquee steps delta=%d (must be == 3)\n", cantp_after_8l - cantp_before_8l);
    if (cantp_after_8l - cantp_before_8l != 3) {
        printf("FAIL: Catcher marquee step count mismatch (got %d != 3)!\n", cantp_after_8l - cantp_before_8l);
        return 1;
    }

    /* Test 8m: "Chu♡Chu♡Chu (feat. task)" + "ガネメ" -> Katakana artist dropped, w=210 <= 214 -> scr=0 */
    {
        u8 mch[128]; i32 mchl = 0;
        pb_str(mch, &mchl, 1, "Chu\xe2\x99\xa1" "Chu\xe2\x99\xa1" "Chu (feat. task)");
        pb_str(mch, &mchl, 2, "\xe3\x82\xac\xe3\x83\x8d\xe3\x83\xa1"); /* ガネメ */
        pb_str(mch, &mchl, 5, "PlaylistB");
        pb_u32(mch, &mchl, 6, 184);
        send_media_msg(&fake_media_ep, 0x8003, mch, mchl);
        usleep(320000);
    }

    /* Empty 0x490 clear -> queues 0x48F clear (04 8f 03 01 00 00) */
    static const u8 p490_clr[] = { 0x04, 0x90, 0x02, 0x00, 0x00 };
    if (send_mock_cantp_block(p490_clr, (int)sizeof(p490_clr)) != mock_dbus_get_fake_reply_ptr()) {
        printf("FAIL: 0x490 clear was not intercepted!\n"); return 1;
    }
    usleep(450000);

    /* Test 9: ACC-off warm standby teardown (stopProjection + GalReceiver::shutdown) without onChannelClosed */
    printf("--- Test 9: ACC-off warm standby teardown + reconnect + new AA route ---\n");
    hex_to_bytes("0801", b, &bl); send_msg(&ep, 0x8003, b, bl);
    hex_to_bytes("0a1e0a020808120b0a09ec9ab0ed9a8ceca084220b0a09ec9ab0ed9a8ceca084", b, &bl);
    send_msg(&ep, 0x8006, b, bl);
    usleep(1000);
    hex_to_bytes("0a0c0a080838120235361801103a12170a0b08e8dd0d12033232351802120530313a303318aa48", b, &bl);
    send_msg(&ep, 0x8007, b, bl);
    usleep(350000);
    if (read_active_flag() != '1') {
        printf("FAIL: Test 9 expected /tmp/aa_nav_active=1 before teardown!\n"); return 1;
    }
    /* Simulate pressing HOME / leaving AA screen: stopProjection() == hideProjection() -> MUST NOT clear! */
    int fake_aa_iface = 0x7777;
    int fake_aa_main = 0x7788;
    int fake_gal_rx = 0x8888;
    _ZN21CAndroidAutoInterface14stopProjectionEv(&fake_aa_iface);
    if (read_active_flag() != '1') {
        printf("FAIL: Test 9 stopProjection (hideProjection) cleared /tmp/aa_nav_active=%c!\n", read_active_flag()); return 1;
    }
    if (fake_get_real_stop_proj_calls() != 1) {
        printf("FAIL: Test 9 real stopProjection not called (%d)!\n", fake_get_real_stop_proj_calls()); return 1;
    }
    /* Simulate real ACC-off / USB disconnect teardown without onChannelClosed(nav_ep) */
    _ZN21CAndroidAutoInterface16deinitProjectionEv(&fake_aa_iface);
    _ZN11GalReceiver8shutdownEv(&fake_gal_rx);
    _ZN16CAndroidAutoMain8shutdownEv(&fake_aa_main);
    if (read_active_flag() != '0') {
        printf("FAIL: Test 9 teardown left /tmp/aa_nav_active=%c!\n", read_active_flag()); return 1;
    }
    if (fake_get_real_deinit_proj_calls() != 1 ||
        fake_get_real_gal_shutdown_calls() != 1 ||
        fake_get_real_aa_main_shutdown_calls() != 1) {
        printf("FAIL: Test 9 real teardown not forwarded (deinit=%d gal=%d main=%d)!\n",
               fake_get_real_deinit_proj_calls(), fake_get_real_gal_shutdown_calls(), fake_get_real_aa_main_shutdown_calls()); return 1;
    }
    /* Wait for teardown F0+F4 clear packets to flush */
    usleep(650000);
    /* Simulate ACC-on reconnect */
    _ZN24NavigationStatusEndpoint16addDiscoveryInfoEP24ServiceDiscoveryResponse(&ep, NULL);
    _ZN20ProtocolEndpointBase15onChannelOpenedEh(&ep, 8);
    usleep(600000);
    /* Brand new AA route with road name "테헤란로" */
    hex_to_bytes("0801", b, &bl); send_msg(&ep, 0x8003, b, bl);
    {
        u8 man[16]; i32 manl = 0; pb_u32(man, &manl, 1, 8);
        u8 ri[64]; i32 ril = 0; pb_str(ri, &ril, 1, "\xed\x85\x8c\xed\x97\xa4\xeb\x9e\x80\xeb\xa1\x9c"); /* 테헤란로 */
        u8 step[128]; i32 stepl = 0; pb_bytes(step, &stepl, 1, man, manl); pb_bytes(step, &stepl, 4, ri, ril);
        u8 n06[256]; i32 n06l = 0; pb_bytes(n06, &n06l, 1, step, stepl);
        send_msg(&ep, 0x8006, n06, n06l);
    }
    usleep(1000);
    hex_to_bytes("0a0c0a080838120235361801103a12170a0b08e8dd0d12033232351802120530313a303318aa48", b, &bl);
    send_msg(&ep, 0x8007, b, bl);
    usleep(650000);

    close(can_fd);

    _ZN20ProtocolEndpointBase15onChannelClosedEh(&ep, 8);
    usleep(100000);

    if (fake_get_real_route_v2_calls() != 0) {
        printf("FAIL: g_real_route_msg called for v2!\n"); return 1;
    }
    if (fake_get_real_app_req_focus_calls() != 1 || fake_get_last_app_req_focus() != 1) {
        printf("FAIL: appRequestNaviFocusChange not forwarded!\n"); return 1;
    }
    if (fake_get_real_nav_focus_calls() != 3) {
        printf("FAIL: setNavigationFocus call count mismatch (%d != 3)!\n", fake_get_real_nav_focus_calls()); return 1;
    }
    if (fake_get_real_set_audio_focus_calls() != 0) {
        printf("FAIL: unsolicited setAudioFocus called (%d != 0)!\n", fake_get_real_set_audio_focus_calls()); return 1;
    }
    /* Test 10: Android Auto DPI override (/tmp/aa_dpi_override.txt) */
    printf("--- Test 10: Android Auto DPI override ---\n");
    {
        int fake_sink = 0x5555;
        unlink("/tmp/aa_dpi_override.txt");
        _ZN9VideoSink25addSupportedConfigurationEiiiii(&fake_sink, 2, 60, 0, 0, 240);
        if (fake_get_last_video_density() != 240) {
            printf("FAIL: Test 10a expected stock 240, got %d\n", fake_get_last_video_density()); return 1;
        }
        int dfd = open("/tmp/aa_dpi_override.txt", O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (dfd < 0) { printf("FAIL: Test 10b open\n"); return 1; }
        (void)write(dfd, "160\n", 4); close(dfd);
        _ZN9VideoSink25addSupportedConfigurationEiiiii(&fake_sink, 2, 60, 0, 0, 240);
        if (fake_get_last_video_density() != 160) {
            printf("FAIL: Test 10b expected override 160, got %d\n", fake_get_last_video_density()); return 1;
        }
        dfd = open("/tmp/aa_dpi_override.txt", O_WRONLY | O_CREAT | O_TRUNC, 0644);
        (void)write(dfd, "# user preset\r\nDPI=140\r\n", 24); close(dfd);
        _ZN9VideoSink25addSupportedConfigurationEiiiii(&fake_sink, 2, 30, 0, 0, 240);
        if (fake_get_last_video_density() != 140 || fake_get_last_video_fps() != 30) {
            printf("FAIL: Test 10c expected override 140/30, got %d/%d\n", fake_get_last_video_density(), fake_get_last_video_fps()); return 1;
        }
        const char *bad_vals[3] = {"50\n", "999\n", "default\n"};
        for (int bi = 0; bi < 3; bi++) {
            dfd = open("/tmp/aa_dpi_override.txt", O_WRONLY | O_CREAT | O_TRUNC, 0644);
            (void)write(dfd, bad_vals[bi], strlen(bad_vals[bi])); close(dfd);
            _ZN9VideoSink25addSupportedConfigurationEiiiii(&fake_sink, 2, 60, 0, 0, 240);
            if (fake_get_last_video_density() != 240) {
                printf("FAIL: Test 10d bad value '%s' was not ignored (%d)\n", bad_vals[bi], fake_get_last_video_density()); return 1;
            }
        }
        unlink("/tmp/aa_dpi_override.txt");
        if (fake_get_real_add_video_cfg_calls() != 6) {
            printf("FAIL: Test 10 call count mismatch (%d != 6)\n", fake_get_real_add_video_cfg_calls()); return 1;
        }
    }

    if (check_log_invariants() != 0) return 1;
    printf("BRIDGE_V50_UNIT_TEST_PASS\n");
    return 0;
}
