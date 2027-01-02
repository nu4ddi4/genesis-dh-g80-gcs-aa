import os

NAME = "recovery-stage-extended"
INTERFACE = 1

def run(ctx):
    rc, out = ctx.run("test ! -e /usr_data/dh_gcs_v1 && test ! -e /usr_data/dh_gcs_v1_new && mkdir -p /usr_data/qemu-sd", timeout=30)
    ctx.check("clean guest and test SD", rc == 0, out)
    if rc != 0:
        return
    files = sorted(n for n in os.listdir(ctx.build_dir) if os.path.isfile(os.path.join(ctx.build_dir, n)))
    for name in files:
        src = os.path.join(ctx.build_dir, name)
        ctx.push([(src, "/usr_data/qemu-sd/" + name, os.stat(src).st_mode & 0o777)])
    ctx.check("payload files transferred", len(files) > 0, "%d files" % len(files))
    rc, out = ctx.run("/bin/sh /usr_data/qemu-sd/install_gcs_v1.sh /usr_data/qemu-sd", timeout=900)
    ctx.check("installer staged candidate", rc == 0 and "STAGED:" in out, out)
    if rc != 0:
        return
    rc, out = ctx.run("cd /usr_data/dh_gcs_v1_new && test -s .ready_v1 && md5sum -c .recovery.md5", timeout=300)
    ctx.check("candidate manifest verifies", rc == 0, out)
    rc, out = ctx.run("cd /usr_data/dh_gcs_v1_new && test \"$(awk 'NR==1 {print $2}' .ready_v1)\" = \"$(md5sum .recovery.md5 | awk '{print $1}')\"", timeout=30)
    ctx.check("ready pin matches manifest", rc == 0, out)
    rc, out = ctx.run("test ! -e /usr_data/dh_gcs_v1 && test -s /usr_data/dh_gcs_v1_new/.ready_v1", timeout=30)
    ctx.check("candidate pending, not active", rc == 0, out)
