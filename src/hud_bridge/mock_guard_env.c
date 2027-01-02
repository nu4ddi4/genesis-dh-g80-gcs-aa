#include <unistd.h>
#include <fcntl.h>
#include <string.h>

typedef unsigned int u32;

static int g_pipe_r = -1;
static int g_pipe_w = -1;
static int g_dbus_send_count = 0;
static int g_dbus_reply_count = 0;
static int g_dbus_block_count = 0;
static char g_last_member[64];
static int g_fake_reply_obj = 0x55AA;

int socket(int domain, int type, int protocol) {
    (void)type; (void)protocol;
    if (domain == 29) {
        int p[2];
        if (pipe(p) == 0) {
            fcntl(p[0], F_SETFL, fcntl(p[0], F_GETFL, 0) | O_NONBLOCK);
            g_pipe_r = p[0];
            g_pipe_w = p[1];
            return p[1];
        }
    }
    return -1;
}

int mock_read_can_pipe(void *buf, unsigned int len) {
    if (g_pipe_r < 0) return -1;
    return (int)read(g_pipe_r, buf, len);
}

const char *dbus_message_get_member(void *msg) {
    return (const char *)msg;
}

void *dbus_message_new_method_return(void *msg) {
    (void)msg;
    return &g_fake_reply_obj;
}

int dbus_connection_send(void *conn, void *msg, u32 *serial) {
    (void)conn;
    g_dbus_send_count++;
    strncpy(g_last_member, msg ? (const char *)msg : "", 63);
    g_last_member[63] = '\0';
    if (serial) *serial = 42;
    return 1;
}

int dbus_connection_send_with_reply(void *conn, void *msg, void **pending_return, int timeout_ms) {
    (void)conn; (void)timeout_ms;
    g_dbus_reply_count++;
    strncpy(g_last_member, msg ? (const char *)msg : "", 63);
    g_last_member[63] = '\0';
    if (pending_return) *pending_return = &g_fake_reply_obj;
    return 1;
}

void *dbus_connection_send_with_reply_and_block(void *conn, void *msg, int timeout_ms, void *error) {
    (void)conn; (void)timeout_ms; (void)error;
    g_dbus_block_count++;
    strncpy(g_last_member, msg ? (const char *)msg : "", 63);
    g_last_member[63] = '\0';
    return &g_fake_reply_obj;
}

int mock_get_dbus_call_count(void) { return g_dbus_send_count; }
int mock_get_dbus_reply_count(void) { return g_dbus_reply_count; }
int mock_get_dbus_block_count(void) { return g_dbus_block_count; }
void *mock_get_fake_reply_ptr(void) { return &g_fake_reply_obj; }
const char *mock_get_last_dbus_member(void) { return g_last_member; }

struct FakeEvent {
    int id;
    int cmd;
};

static int g_real_notify_calls = 0;
static int g_last_notify_id = -1;
static int g_last_notify_cmd = -1;

int _ZNK5Event10GetEventIdEv(void *ev) { return ((struct FakeEvent *)ev)->id; }
int _ZNK5Event10GetCommandEv(void *ev) { return ((struct FakeEvent *)ev)->cmd; }
void _ZN13AppEngineBase16NotifyUISHCommonER5Event(void *this_ptr, void *ev) {
    (void)this_ptr;
    g_real_notify_calls++;
    g_last_notify_id = ((struct FakeEvent *)ev)->id;
    g_last_notify_cmd = ((struct FakeEvent *)ev)->cmd;
}

int mock_get_real_notify_calls(void) { return g_real_notify_calls; }
int mock_get_last_notify_id(void) { return g_last_notify_id; }
int mock_get_last_notify_cmd(void) { return g_last_notify_cmd; }

/* Mock iEngine::GetVersionString / mnCheckEngineVersion (DH 2025-02-14 key) */
static unsigned short g_mock_eng_ver[] = {
    'H','2','0','2','5','0','2','1','4','_','8','7','6','1','b','6','a',0
};
static int g_mock_eng_check_calls = 0;

unsigned short *_ZN7iEngine16GetVersionStringEv(void *self) {
    (void)self;
    return g_mock_eng_ver;
}

unsigned char _ZN7iEngine20mnCheckEngineVersionEiPt(void *self, int api_ver, unsigned short *ver) {
    (void)self;
    g_mock_eng_check_calls++;
    if (api_ver != 1 || !ver) return 0;
    int i = 0;
    while (g_mock_eng_ver[i] && ver[i]) {
        if (g_mock_eng_ver[i] != ver[i]) return 0;
        i++;
    }
    return (g_mock_eng_ver[i] == ver[i]) ? 1 : 0;
}

int mock_get_eng_check_calls(void) { return g_mock_eng_check_calls; }
