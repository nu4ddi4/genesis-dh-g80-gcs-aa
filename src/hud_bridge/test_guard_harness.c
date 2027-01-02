#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/socket.h>

typedef unsigned char u8;
typedef unsigned int u32;

struct can_frame {
    u32 can_id;
    u8  can_dlc;
    u8  pad[3];
    u8  data[8];
};

struct FakeEvent {
    int id;
    int cmd;
};

/* Event accessors & AppEngineBase::NotifyUISHCommon live in libmock_guard_env.so
 * (mirrors real AppNavi + libDHAVN_AppFramework.so so LD_PRELOAD interposes them). */
extern void _ZN13AppEngineBase16NotifyUISHCommonER5Event(void *this_ptr, void *ev);
extern int mock_get_real_notify_calls(void);
extern int mock_get_last_notify_id(void);
extern int mock_get_last_notify_cmd(void);
extern unsigned char _ZN7iEngine20mnCheckEngineVersionEiPt(void *self, int api_ver, unsigned short *ver);
extern int mock_get_eng_check_calls(void);

extern int mock_read_can_pipe(void *buf, unsigned int len);
extern int dbus_connection_send(void *conn, void *msg, u32 *serial);
extern int dbus_connection_send_with_reply(void *conn, void *msg, void **pending_return, int timeout_ms);
extern void *dbus_connection_send_with_reply_and_block(void *conn, void *msg, int timeout_ms, void *error);
extern int mock_get_dbus_call_count(void);
extern int mock_get_dbus_reply_count(void);
extern int mock_get_dbus_block_count(void);
extern void *mock_get_fake_reply_ptr(void);
extern const char *mock_get_last_dbus_member(void);

static void set_active(int active) {
    int fd = open("/tmp/aa_nav_active", O_WRONLY | O_CREAT | O_TRUNC, 0666);
    if (fd >= 0) {
        const char *s = active ? "1\n" : "0\n";
        (void)write(fd, s, 2);
        close(fd);
    }
}

static char read_flag_file(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return '?';
    char c = '?';
    if (read(fd, &c, 1) != 1) c = '?';
    close(fd);
    return c;
}

static int read_compass_byte(void) {
    int fd = open("/tmp/oem_compass", O_RDONLY);
    if (fd < 0) return -1;
    u8 b = 0;
    ssize_t n = read(fd, &b, 1);
    close(fd);
    return (n == 1) ? (int)b : -1;
}

static int send_and_check_pipe_b0(int fd, u32 id, u8 b0, u8 b3, int expect_pass) {
    struct can_frame fr, out;
    memset(&fr, 0, sizeof(fr));
    fr.can_id = id;
    fr.can_dlc = 8;
    fr.data[0] = b0;
    fr.data[3] = b3;
    ssize_t w = write(fd, &fr, sizeof(fr));
    if (w != 16) {
        printf("FAIL: write(0x%03x) returned %zd (expected 16)\n", id, w);
        return 1;
    }
    memset(&out, 0, sizeof(out));
    int r = mock_read_can_pipe(&out, sizeof(out));
    if (expect_pass) {
        if (r != 16 || out.can_id != id || out.data[0] != b0) {
            printf("FAIL: expected PASS for 0x%03x b0=0x%02x, got r=%d id=0x%03x b0=0x%02x\n",
                   id, b0, r, out.can_id, out.data[0]);
            return 1;
        }
    } else {
        if (r > 0) {
            printf("FAIL: expected DROP for 0x%03x b0=0x%02x, but pipe received %d bytes!\n",
                   id, b0, r);
            return 1;
        }
    }
    return 0;
}

int main(void) {
    char buf[128];
    memset(buf, 0, sizeof(buf));
    ssize_t rl = readlink("/proc/self/exe", buf, sizeof(buf));
    if (rl != 17 || memcmp(buf, "/navi/Bin/AppNavi", 17) != 0) {
        printf("FAIL: readlink(/proc/self/exe) rl=%zd buf=[%s]\n", rl, buf);
        return 1;
    }
    printf("PASS: readlink(/proc/self/exe) -> %.*s\n", (int)rl, buf);

    int can_fd = socket(29 /* PF_CAN */, SOCK_RAW, 1);
    if (can_fd < 0) {
        printf("FAIL: mock PF_CAN socket failed\n");
        return 1;
    }

    unlink("/tmp/oem_compass");

    /* Case A: AA nav ACTIVE */
    set_active(1);
    /* 1. CAN 0x506 with byte[3]=0x14 must cache 0x14 AND still be dropped */
    if (send_and_check_pipe_b0(can_fd, 0x506, 0x1f, 0x14, 0)) return 1;
    int cb = read_compass_byte();
    if (cb != 0x14) {
        printf("FAIL: expected /tmp/oem_compass=0x14, got %d (0x%x)\n", cb, cb);
        return 1;
    }
    printf("PASS: 0x506 cached compass=0x14 even while AA active (and dropped frame)\n");

    /* Invalid compass 0xFF must NOT overwrite valid cached 0x14 */
    if (send_and_check_pipe_b0(can_fd, 0x506, 0xff, 0xff, 0)) return 1;
    cb = read_compass_byte();
    if (cb != 0x14) {
        printf("FAIL: invalid compass 0xFF overwrote cached 0x14 -> 0x%x\n", cb);
        return 1;
    }

    /* 2. CAN 0x115 byte[0]=0x09 ("경로 탐색중") MUST PASS while AA active & set /tmp/oem_searching=1 */
    if (send_and_check_pipe_b0(can_fd, 0x115, 0x09, 0x00, 1)) return 1;
    if (read_flag_file("/tmp/oem_searching") != '1') {
        printf("FAIL: 0x115=0x09 did not set /tmp/oem_searching=1!\n");
        return 1;
    }
    printf("PASS: 0x115=0x09 (route searching) passed through and set /tmp/oem_searching=1\n");

    /* 2b. CAN 0x115 byte[0]=0x08 (route options screen) MUST DROP while AA active & clear /tmp/oem_searching=0 */
    if (send_and_check_pipe_b0(can_fd, 0x115, 0x08, 0x03, 0)) return 1;
    if (read_flag_file("/tmp/oem_searching") != '0') {
        printf("FAIL: 0x115=0x08 did not clear /tmp/oem_searching=0!\n");
        return 1;
    }
    {
        FILE *lf = fopen("/tmp/navi_tbt_guard.log", "r");
        int saw_done = 0;
        char lbuf[256];
        if (lf) {
            while (fgets(lbuf, sizeof(lbuf), lf)) {
                if (strstr(lbuf, "GUARD_OEM_SEARCH_DONE b0=0x08")) saw_done = 1;
            }
            fclose(lf);
        }
        if (!saw_done) {
            printf("FAIL: GUARD_OEM_SEARCH_DONE b0=0x08 not found in log!\n");
            return 1;
        }
    }
    printf("PASS: 0x115=0x08 cleared /tmp/oem_searching=0 and logged GUARD_OEM_SEARCH_DONE\n");

    /* Re-enter searching state before Case B to confirm EVT_SET_ROUTE_GUIDE=1 clears BOTH flags */
    if (send_and_check_pipe_b0(can_fd, 0x115, 0x09, 0x00, 1)) return 1;
    if (read_flag_file("/tmp/oem_searching") != '1') {
        printf("FAIL: second 0x115=0x09 did not set /tmp/oem_searching=1!\n");
        return 1;
    }

    /* Normal 0x115 (0x0d) and 0x123 MUST be dropped */
    if (send_and_check_pipe_b0(can_fd, 0x115, 0x0d, 0x0c, 0)) return 1;
    if (send_and_check_pipe_b0(can_fd, 0x123, 0x00, 0x00, 0)) return 1;

    /* 3. CAN 0x1E5 MUST pass */
    if (send_and_check_pipe_b0(can_fd, 0x1E5, 0xAA, 0x00, 1)) return 1;

    /* D-Bus CANTP dropped when active across send & send_with_reply_and_block */
    u32 serial = 0;
    int c0 = mock_get_dbus_call_count();
    dbus_connection_send(NULL, (void *)"LgeDBus_CANTPSendMsg", &serial);
    if (mock_get_dbus_call_count() != c0 || serial != 1) {
        printf("FAIL: CANTPSendMsg(send) not dropped when active\n");
        return 1;
    }
    int b0 = mock_get_dbus_block_count();
    void *rep = dbus_connection_send_with_reply_and_block(NULL, (void *)"LgeDBus_CANTPSendMsg", 1000, NULL);
    if (mock_get_dbus_block_count() != b0 || rep != mock_get_fake_reply_ptr()) {
        printf("FAIL: CANTPSendMsg(send_with_reply_and_block) not dropped when active!\n");
        return 1;
    }
    printf("PASS: CANTPSendMsg dropped across send / send_with_reply_and_block while active\n");

    dbus_connection_send(NULL, (void *)"LgeDBus_DTCSendMsg", &serial);
    if (mock_get_dbus_call_count() != c0 + 1 || serial != 42) {
        printf("FAIL: DTCSendMsg dropped when active\n");
        return 1;
    }
    rep = dbus_connection_send_with_reply_and_block(NULL, (void *)"LgeDBus_DTCSendMsg", 1000, NULL);
    if (mock_get_dbus_block_count() != b0 + 1 || rep != mock_get_fake_reply_ptr()) {
        printf("FAIL: DTCSendMsg(block) dropped when active\n");
        return 1;
    }

    /* Case B: NotifyUISHCommon hook clears /tmp/aa_nav_active ('1' -> '0') & forwards cleanly */
    struct FakeEvent ev = { 0xAFD, 1 };
    _ZN13AppEngineBase16NotifyUISHCommonER5Event(NULL, &ev);
    if (mock_get_real_notify_calls() != 1 || mock_get_last_notify_id() != 0xAFD || mock_get_last_notify_cmd() != 1) {
        printf("FAIL: NotifyUISHCommon hook did not forward EVT_SET_ROUTE_GUIDE=1\n");
        return 1;
    }
    if (read_flag_file("/tmp/aa_nav_active") != '0') {
        printf("FAIL: EVT_SET_ROUTE_GUIDE=1 did not clear /tmp/aa_nav_active\n");
        return 1;
    }
    if (read_flag_file("/tmp/oem_searching") != '0') {
        printf("FAIL: EVT_SET_ROUTE_GUIDE=1 did not clear /tmp/oem_searching\n");
        return 1;
    }
    {
        FILE *lf = fopen("/tmp/navi_tbt_guard.log", "r");
        int saw_start = 0;
        char lbuf[256];
        if (lf) {
            while (fgets(lbuf, sizeof(lbuf), lf)) {
                if (strstr(lbuf, "GUARD_OEM_ROUTE_START")) saw_start = 1;
            }
            fclose(lf);
        }
        if (!saw_start) {
            printf("FAIL: GUARD_OEM_ROUTE_START not found in /tmp/navi_tbt_guard.log\n");
            return 1;
        }
    }
    printf("PASS: NotifyUISHCommon hook cleared flag, logged GUARD_OEM_ROUTE_START, and forwarded EVT_SET_ROUTE_GUIDE=1\n");

    /* Case C: AA nav INACTIVE -> PASS everything & update compass */
    set_active(0);
    if (send_and_check_pipe_b0(can_fd, 0x115, 0x0d, 0x00, 1)) return 1;
    if (send_and_check_pipe_b0(can_fd, 0x123, 0x00, 0x00, 1)) return 1;
    if (send_and_check_pipe_b0(can_fd, 0x506, 0x1f, 0x22, 1)) return 1;
    cb = read_compass_byte();
    if (cb != 0x22) {
        printf("FAIL: expected updated compass=0x22, got 0x%x\n", cb);
        return 1;
    }
    if (send_and_check_pipe_b0(can_fd, 0x1E5, 0xAA, 0x00, 1)) return 1;

    c0 = mock_get_dbus_call_count();
    dbus_connection_send(NULL, (void *)"LgeDBus_CANTPSendMsg", &serial);
    if (mock_get_dbus_call_count() != c0 + 1 || serial != 42) {
        printf("FAIL: CANTPSendMsg(send) dropped when inactive!\n");
        return 1;
    }
    b0 = mock_get_dbus_block_count();
    rep = dbus_connection_send_with_reply_and_block(NULL, (void *)"LgeDBus_CANTPSendMsg", 1000, NULL);
    if (mock_get_dbus_block_count() != b0 + 1 || rep != mock_get_fake_reply_ptr()) {
        printf("FAIL: CANTPSendMsg(block) dropped when inactive!\n");
        return 1;
    }
    printf("PASS: CANTPSendMsg(block) passed when inactive\n");

    close(can_fd);

    /* Case D: iEngine::mnCheckEngineVersion UTF-16LE handshake bridge */
    {
        unsigned short g80_ver[] = {
            'H','2','0','2','6','0','7','2','7','_','b','b','1','f','d','d','8',0
        };
        unsigned short dh_ver[] = {
            'H','2','0','2','5','0','2','1','4','_','8','7','6','1','b','6','a',0
        };
        int ec0 = mock_get_eng_check_calls();
        unsigned char r1 = _ZN7iEngine20mnCheckEngineVersionEiPt(NULL, 1, g80_ver);
        if (r1 != 1 || mock_get_eng_check_calls() != ec0 + 1) {
            printf("FAIL: Case D1 mismatched engine key did not bridge (r=%u calls=%d)\n",
                   (unsigned)r1, mock_get_eng_check_calls() - ec0);
            return 1;
        }
        unsigned char r2 = _ZN7iEngine20mnCheckEngineVersionEiPt(NULL, 1, dh_ver);
        if (r2 != 1 || mock_get_eng_check_calls() != ec0 + 2) {
            printf("FAIL: Case D2 matching engine key failed (r=%u)\n", (unsigned)r2);
            return 1;
        }
        unsigned char r3 = _ZN7iEngine20mnCheckEngineVersionEiPt(NULL, 2, g80_ver);
        if (r3 != 0 || mock_get_eng_check_calls() != ec0 + 3) {
            printf("FAIL: Case D3 invalid api_ver=2 did not return 0 (r=%u)\n", (unsigned)r3);
            return 1;
        }
        FILE *lf = fopen("/tmp/navi_tbt_guard.log", "r");
        int saw_bridge = 0;
        char lbuf[256];
        if (lf) {
            while (fgets(lbuf, sizeof(lbuf), lf)) {
                if (strstr(lbuf, "GUARD_ENGINE_VER_BRIDGE app=H20260727_bb1fdd8 lib=H20250214_8761b6a api=1")) {
                    saw_bridge = 1;
                }
            }
            fclose(lf);
        }
        if (!saw_bridge) {
            printf("FAIL: Case D GUARD_ENGINE_VER_BRIDGE log line not found!\n");
            return 1;
        }
        printf("PASS: Case D iEngine::mnCheckEngineVersion bridged G80->DH key & rejected api_ver=2\n");
    }

    printf("GUARD_V49_UNIT_TEST_PASS\n");
    return 0;
}
