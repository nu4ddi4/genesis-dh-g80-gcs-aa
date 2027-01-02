import os

NAME = "recovery-low-space"
INTERFACE = 1

def run(ctx):
    rc, out = ctx.run("test ! -e /usr_data/dh_gcs_v1 && test ! -e /usr_data/dh_gcs_v1_new", timeout=30)
    ctx.check("clean starting state", rc == 0, out)
    if rc != 0:
        return
    rc, out = ctx.run("mkdir -p /usr_data/qemu-sd", timeout=30)
    ctx.check("test SD directory", rc == 0, out)
    if rc != 0:
        return
    ctx.push([(os.path.join(ctx.build_dir, "install_gcs_v1.sh"), "/usr_data/qemu-sd/install_gcs_v1.sh", 0o755)])
    rc, out = ctx.run("/bin/sh /usr_data/qemu-sd/install_gcs_v1.sh /usr_data/qemu-sd", timeout=180)
    ctx.check("low space rejects staging", rc != 0 and "FATAL: insufficient free space" in out, out)
    rc, out = ctx.run("test ! -e /usr_data/dh_gcs_v1_new && test ! -e /usr_data/dh_gcs_v1", timeout=30)
    ctx.check("no candidate or activation", rc == 0, out)
