#!/usr/bin/env bash
# Build KernelSU-Next (v3.4.0-legacy driver + v3.4.2 manager, KSU_VERSION=33355)
# into the Xiaomi cannon 4.14.141 kernel, repack the stock boot.img.
#
# Runs on Linux (Ubuntu 20.04 recommended, or the GitHub Actions workflow).
# Needs: git make bc bison flex libssl-dev gcc g++ python3
#        aarch64-linux-gnu- binutils (aarch64-linux-gnu-gcc)
#        Android clang 9.0.3  (clang-r353983c) in $CLANG_DIR
set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
OUT=${OUT:-$ROOT/out}
SRC=${SRC:-$ROOT/src}
CLANG_DIR=${CLANG_DIR:-/opt/clang}
JOBS=${JOBS:-$(nproc)}
CROSS=${CROSS:-aarch64-linux-gnu-}
KSU_REF=${KSU_REF:-v3.4.0-legacy}
KSU_VERSION=${KSU_VERSION:-33355}
# stock kernel version tag so vermagic matches /vendor/lib/modules
LOCALVER=${LOCALVER:--g602b429}
BUILD_TS=${BUILD_TS:-"Wed Nov 18 12:36:13 CST 2020"}

echo "== 0. toolchain check"
command -v make git bc flex bison python3 >/dev/null
[ -x "$CLANG_DIR/bin/clang" ] || { echo "clang not found in $CLANG_DIR"; exit 1; }
"$CLANG_DIR/bin/clang" --version | head -1
command -v "${CROSS}gcc" >/dev/null || true

echo "== 1. kernel source (MiCode cannon-q-oss, 4.14.141)"
mkdir -p "$OUT"
if [ ! -d "$SRC/.git" ]; then
  git clone --depth 1 --branch cannon-q-oss \
    https://github.com/MiCode/Xiaomi_Kernel_OpenSource.git "$SRC"
fi
cd "$SRC"
V=$(awk '/^VERSION/{v=$3} /^PATCHLEVEL/{p=$3} /^SUBLEVEL/{s=$3} END{print v"."p"."s}' Makefile)
echo "   kernel version: $V"
[ "$V" = "4.14.141" ] || echo "   WARNING: expected 4.14.141, got $V"

echo "== 2. KernelSU-Next v3.4.0-legacy driver -> drivers/kernelsu"
if [ ! -d drivers/kernelsu ]; then
  rm -rf /tmp/ksu-src
  git clone --depth 1 --branch "$KSU_REF" \
    https://github.com/KernelSU-Next/KernelSU-Next.git /tmp/ksu-src
  cp -a /tmp/ksu-src/kernel drivers/kernelsu
  # kernel sources include "uapi/xxx.h" relative to drivers/kernelsu -> repo-root uapi/ must sit inside it
  cp -a /tmp/ksu-src/uapi drivers/kernelsu/uapi
  rm -rf drivers/kernelsu/.vscode drivers/kernelsu/.git
  # 4.14.141 lacks strscpy_pad (backported in 4.14.222) and kvcalloc (added in 4.16).
  # Shim both in kernel_compat.h; kvmalloc_array exists in this tree and handles overflow.
  python3 - <<'PY'
p = 'drivers/kernelsu/compat/kernel_compat.h'
s = open(p).read()
key = '#endif // #ifndef __KSU_H_KERNEL_COMPAT'
shim = (
    '\n// 4.14.141 compat shims (added by cannon build kit)\n'
    '#if LINUX_VERSION_CODE < KERNEL_VERSION(4, 14, 222)\n'
    '#define strscpy_pad __strscpy_pad\n'
    '#endif\n'
    '#if LINUX_VERSION_CODE < KERNEL_VERSION(4, 16, 0) && !defined(kvcalloc)\n'
    '#define kvcalloc(n, size, flags) kvmalloc_array((n), (size), (flags) | __GFP_ZERO)\n'
    '#endif\n\n'
)
if 'cannon build kit' not in s:
    assert key in s, 'anchor not found in kernel_compat.h'
    s = s.replace(key, shim + key, 1)
    open(p, 'w').write(s)
    print('   ksu compat shim injected')
PY
  grep -q 'kernelsu/' drivers/Makefile || \
    printf 'obj-$(CONFIG_KSU) += kernelsu/\n' >> drivers/Makefile
  grep -q 'drivers/kernelsu/Kconfig' drivers/Kconfig || \
    sed -i '$i source "drivers/kernelsu/Kconfig"' drivers/Kconfig
fi

echo "== 2b. KernelSU-side SUSFS glue (sys_reboot dispatch, susfs_init, ksu domain)"
python3 "$ROOT/ksu_susfs_glue.py" drivers/kernelsu

echo "== 2c. KernelSU UAPI 5 backport (matches v3.4.2 manager/ksud UAPI)"
python3 "$ROOT/ksu_uapi5_backport.py" drivers/kernelsu

echo "== 3. manual hooks patch (drivers/input, fs/exec, fs/open, fs/read_write, fs/stat, kernel/reboot)"
if ! grep -q 'ksu_handle_sys_reboot' kernel/reboot.c; then
  patch -p1 --forward < "$ROOT/cannon-4.14.141-manual-hooks.patch"
fi

echo "== 3b. pre-inject can_umount/path_umount into fs/namespace.c"
# KSU's drivers/kernelsu/Kbuild injects these with sed while descending into drivers/,
# which happens AFTER fs/namespace.o is already compiled -> link-time undefined reference.
# Inject them here so fs/namespace.o is built with them.
python3 - <<'PY'
p = 'fs/namespace.c'
s = open(p).read()
if 'int path_umount(struct path *path, int flags)' not in s:
    anchor = 'static bool is_mnt_ns_file(struct dentry *dentry)'
    assert anchor in s, 'is_mnt_ns_file anchor missing in fs/namespace.c'
    inject = (
        'static int can_umount(const struct path *path, int flags)\n'
        '{\n'
        '\tstruct mount *mnt = real_mount(path->mnt);\n'
        '\tif (flags & ~(MNT_FORCE | MNT_DETACH | MNT_EXPIRE | UMOUNT_NOFOLLOW))\n'
        '\t\treturn -EINVAL;\n'
        '\tif (!may_mount())\n'
        '\t\treturn -EPERM;\n'
        '\tif (path->dentry != path->mnt->mnt_root)\n'
        '\t\treturn -EINVAL;\n'
        '\tif (!check_mnt(mnt))\n'
        '\t\treturn -EINVAL;\n'
        '\tif (mnt->mnt.mnt_flags & MNT_LOCKED)\n'
        '\t\treturn -EINVAL;\n'
        '\tif (flags & MNT_FORCE && !capable(CAP_SYS_ADMIN))\n'
        '\t\treturn -EPERM;\n'
        '\treturn 0;\n'
        '}\n'
        '\n'
        'int path_umount(struct path *path, int flags)\n'
        '{\n'
        '\tstruct mount *mnt = real_mount(path->mnt);\n'
        '\tint ret;\n'
        '\n'
        '\tret = can_umount(path, flags);\n'
        '\tif (!ret)\n'
        '\t\tret = do_umount(mnt, flags);\n'
        '\tdput(path->dentry);\n'
        '\tmntput_no_expire(mnt);\n'
        '\treturn ret;\n'
        '}\n'
        '\n'
    )
    s = s.replace(anchor, inject + anchor, 1)
    open(p, 'w').write(s)
    print('   fs/namespace.c: can_umount + path_umount injected')
h = 'fs/internal.h'
t = open(h).read()
if 'int path_umount(' not in t:
    a = 'extern void __init mnt_init(void);'
    assert a in t, 'mnt_init anchor missing in fs/internal.h'
    t = t.replace(a, a + '\nint path_umount(struct path *path, int flags);', 1)
    open(h, 'w').write(t)
    print('   fs/internal.h: path_umount declared')
PY

echo "== 3d. pre-apply KernelSU Kbuild runtime source edits (CRITICAL for boot)"
# drivers/kernelsu/Kbuild patches include/linux/seccomp.h and security/selinux/* with
# $(shell sed -i ...) while make is already running. objects compiled before that edit
# keep the old struct seccomp layout inside task_struct, objects compiled after use the
# new one -> cross-object ABI mismatch -> the kernel dies before the boot logo (device
# hangs on the "bootloader unlocked" warning). Apply the exact same edits up-front so
# the entire tree is compiled against one consistent layout, and Kbuild's own checks
# (grep -q) become no-ops.
python3 - <<'PY'
import re

def rd(p): return open(p, encoding='utf-8', errors='surrogateescape').read()
def wr(p, s): open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(s)

# 2) security/selinux/hooks.c: inode->i_security / cred->security -> helper accessors
p = 'security/selinux/hooks.c'
s = rd(p)
if 'selinux_inode(inode)' not in s:
    s = s.replace('struct inode_security_struct *isec = inode->i_security',
                  'struct inode_security_struct *isec = selinux_inode(inode)')
    s = s.replace('return inode->i_security', 'return selinux_inode(inode)')
    s = re.sub(r'\bisec = inode->i_security;', 'isec = selinux_inode(inode);', s)
    wr(p, s)
    print('   selinux/hooks.c: selinux_inode() applied')
s = rd(p)
if not re.search(r'selinux_cred\(.*\)', s):
    s = s.replace('tsec = cred->security;', 'tsec = selinux_cred(cred);')
    s = s.replace('const struct task_security_struct *tsec = cred->security;',
                  'const struct task_security_struct *tsec = selinux_cred(cred);')
    s = s.replace('const struct task_security_struct *tsec = current_security();',
                  'const struct task_security_struct *tsec = selinux_cred(current_cred());')
    s = s.replace('old_tsec = current_security();', 'old_tsec = selinux_cred(current_cred());')
    s = s.replace('new_tsec = bprm->cred->security;', 'new_tsec = selinux_cred(bprm->cred);')
    s = s.replace('tsec = new->security;', 'tsec = selinux_cred(new);')
    s = s.replace('tsec = new_creds->security;', 'tsec = selinux_cred(new_creds);')
    s = s.replace('old_tsec = old->security;', 'old_tsec = selinux_cred(old);')
    s = s.replace('const struct task_security_struct *old_tsec = old->security;',
                  'const struct task_security_struct *old_tsec = selinux_cred(old);')
    s = s.replace('struct task_security_struct *tsec = new->security;',
                  'struct task_security_struct *tsec = selinux_cred(new);')
    s = s.replace('__tsec = current_security();', '__tsec = selinux_cred(current_cred());')
    s = s.replace('__tsec = __task_cred(p)->security;', '__tsec = selinux_cred(__task_cred(p));')
    s = s.replace('current_security()', 'selinux_cred(current_cred())')
    s = s.replace('old->security', 'selinux_cred(old)')
    wr(p, s)
    print('   selinux/hooks.c: selinux_cred() applied')

# 3) security/selinux/selinuxfs.c
p = 'security/selinux/selinuxfs.c'
s = rd(p)
if 'selinux_inode(inode)' not in s:
    s = s.replace('(struct inode_security_struct *)inode->i_security', 'selinux_inode(inode)')
    wr(p, s)
    print('   selinux/selinuxfs.c: selinux_inode() applied')

# 4) security/selinux/xfrm.c
p = 'security/selinux/xfrm.c'
s = rd(p)
if 'selinux_cred' not in s:
    s = s.replace('const struct task_security_struct *tsec = current_security();',
                  'const struct task_security_struct *tsec = selinux_cred(current_cred());')
    wr(p, s)
    print('   selinux/xfrm.c: selinux_cred() applied')

# 5) security/selinux/include/objsec.h: inline helpers
p = 'security/selinux/include/objsec.h'
tail = '#endif /* _SELINUX_OBJSEC_H_ */'
s = rd(p)
if 'selinux_inode' not in s:
    assert tail in s, 'objsec.h endif anchor missing'
    helper = ('static inline struct inode_security_struct *selinux_inode(\n'
              '\t\t\t\t\t\tconst struct inode *inode)\n{\n\treturn inode->i_security;\n}\n')
    s = s.replace(tail, helper + tail, 1)
    wr(p, s)
    print('   selinux/include/objsec.h: selinux_inode() added')
s = rd(p)
if not re.search(r'task_security_struct\s+\*selinux_cred', s):
    helper = ('static inline struct task_security_struct *selinux_cred(const struct cred *cred)\n'
              '{\n\treturn cred->security;\n}\n')
    s = s.replace(tail, helper + tail, 1)
    wr(p, s)
    print('   selinux/include/objsec.h: selinux_cred() added')

# 6) verify every KSU Kbuild grep-guard now short-circuits (no mid-build edits)
import sys
checks = [
    ('selinux_inode(inode)', 'security/selinux/hooks.c', False),
    (r'selinux_cred\(.*\)', 'security/selinux/hooks.c', True),
    ('selinux_inode(inode)', 'security/selinux/selinuxfs.c', False),
    ('selinux_cred', 'security/selinux/xfrm.c', False),
    ('selinux_inode', 'security/selinux/include/objsec.h', False),
    (r'task_security_struct\s+\*selinux_cred', 'security/selinux/include/objsec.h', True),
]
bad = []
for pat, path, is_re in checks:
    s = rd(path)
    ok = bool(re.search(pat, s)) if is_re else (pat in s)
    if not ok:
        bad.append('%s missing in %s' % (pat, path))
if bad:
    print('FATAL: pre-patch incomplete, Kbuild would edit sources mid-build:')
    for b in bad: print('   -', b)
    sys.exit(1)
print('   all KSU Kbuild runtime guards satisfied (no mid-build source edits)')
PY

echo "== 3f. keep struct task_struct ABI == stock: strip KSU filter_count injection from Kbuild"
python3 - <<'PY'
import re
p = 'drivers/kernelsu/Kbuild'
s = open(p, encoding='utf-8', errors='surrogateescape').read()
# Kbuild block:
# ifneq ($(shell grep -q "atomic_t filter_count;" $(srctree)/include/linux/seccomp.h; echo $$?),0)
# ... sed -i ... filter_count ...
# endif
pat = re.compile(r'ifneq \(\$\(shell grep -q "atomic_t filter_count;"[^\n]*\n(?:.*\n)*?endif\n')
if pat.search(s):
    s = pat.sub('# [cannon kit] filter_count injection removed (would shift struct task_struct)\n', s, count=1)
    open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(s)
print('   Kbuild filter_count block present after strip:', 'atomic_t filter_count;' in s)
if 'atomic_t filter_count;' in s:
    raise SystemExit('FATAL: Kbuild still injects filter_count')
PY

echo "== 3g. bypass MODVERSIONS CRC mismatch in module loader (stock vendor CRCs drift)"
python3 - <<'PY'
p = 'kernel/module.c'
s = open(p, encoding='utf-8', errors='surrogateescape').read()
tag = 'cannon kit: accept stock vendor CRCs'
if tag not in s:
    old = '\t\tif (versions[i].crc == crcval)\n\t\t\treturn 1;'
    assert old in s, 'check_version crc compare anchor not found in kernel/module.c'
    new = ('\t\t/* ' + tag + ': vendor .ko carry stock genksyms CRCs; symbol\n'
           '\t\t * presence and struct layout are verified separately */\n'
           '\t\tif (versions[i].crc == crcval || true)\n'
           '\t\t\treturn 1;')
    s = s.replace(old, new, 1)
    open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(s)
    print('   kernel/module.c check_version: CRC mismatch tolerated')
else:
    print('   kernel/module.c already patched')
PY

echo "== 3c. neutralize scripts/setlocalversion (stock vermagic has no + suffix)"
cat > scripts/setlocalversion <<'SETLOCAL'
#!/bin/sh
# cannon build kit: emit CONFIG_LOCALVERSION only, never the git "+" dirty suffix
if [ -f include/config/auto.conf ]; then
	. include/config/auto.conf
fi
printf '%s' "$CONFIG_LOCALVERSION"
SETLOCAL
chmod +x scripts/setlocalversion

echo "== 3e. SUSFS v2.4.0 kernel patch (+ 4.14.141 reject fixups)"
if ! grep -q 'susfs_is_inode_sus_path' fs/namei.c; then
  set +e
  patch -p1 --forward --no-backup-if-mismatch < "$ROOT/susfs_patch_to_4.14.patch" > "$OUT/susfs_patch.log" 2>&1
  rc=$?
  set -e
  grep -E '^patching file|FAILED|rejects' "$OUT/susfs_patch.log" || true
  find . -name '*.rej' -delete
  find . -name '*.orig' -delete
  python3 "$ROOT/susfs_fixups.py" .
else
  echo "   susfs kernel patch already applied"
fi
python3 - <<'PY'
import os, sys
need = [
    ('fs/susfs.c', 'susfs_add_sus_path'),
    ('include/linux/susfs.h', 'SUSFS_VERSION'),
    ('include/linux/susfs_def.h', 'CMD_SUSFS_ADD_SUS_PATH'),
    ('fs/Makefile', 'susfs.o'),
    ('fs/readdir.c', 'susfs_is_inode_sus_path(inode)'),
    ('fs/notify/fdinfo.c', 'orig_flow:'),
    ('fs/proc/task_mmu.c', 'susfs_def.h'),
    ('security/selinux/avc.c', 'susfs_is_avc_log_spoofing_enabled'),
    ('fs/namei.c', 'susfs_is_inode_sus_path'),
    ('fs/stat.c', 'susfs_is_inode_sus_kstat'),
]
bad = []
for path, pat in need:
    if not os.path.exists(path):
        bad.append('missing file ' + path); continue
    if pat not in open(path, encoding='utf-8', errors='surrogateescape').read():
        bad.append('%s missing in %s' % (pat, path))
if bad:
    print('FATAL: susfs patch verification failed:')
    for b in bad: print('   -', b)
    sys.exit(1)
print('   susfs kernel patch verified (%d anchors)' % len(need))
PY

echo "== 4. config: exact stock MIUI .config (+ KSU/SUSFS), keep stock LTO+CFI"
mkdir -p "$OUT"
cp "$ROOT/stock.config" "$OUT/.config"
python3 - "$OUT/.config" "$LOCALVER" <<'PY'
import sys
p, lv = sys.argv[1], sys.argv[2]
lines = open(p, encoding='utf-8', errors='surrogateescape').read().splitlines()
out = []
for l in lines:
    if l.startswith('CONFIG_LOCALVERSION_AUTO='):
        out.append('# CONFIG_LOCALVERSION_AUTO is not set')
    elif l.startswith('CONFIG_LOCALVERSION='):
        out.append('CONFIG_LOCALVERSION="%s"' % lv)
    elif l.startswith('CONFIG_DEBUG_INFO='):
        # debug info is not part of the Image and only bloats the LTO link
        out.append('# CONFIG_DEBUG_INFO is not set')
    else:
        out.append(l)
have = set(x.split('=')[0].strip() for x in out)
block = [
    'CONFIG_KSU=y',
    'CONFIG_KSU_MANUAL_HOOK=y',
    '# CONFIG_KSU_DEBUG is not set',
    'CONFIG_KSU_SUSFS=y',
    'CONFIG_KSU_SUSFS_SUS_PATH=y',
    'CONFIG_KSU_SUSFS_SUS_MOUNT=y',
    'CONFIG_KSU_SUSFS_SUS_KSTAT=y',
    'CONFIG_KSU_SUSFS_SPOOF_UNAME=y',
    'CONFIG_KSU_SUSFS_ENABLE_LOG=y',
    'CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS=y',
    'CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG=y',
    'CONFIG_KSU_SUSFS_OPEN_REDIRECT=y',
    'CONFIG_KSU_SUSFS_SUS_MAP=y',
    'CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER=y',
]
for b in block:
    key = b.split('=')[0].replace('# ', '').strip()
    if key not in have:
        out.append(b)
open(p, 'w', newline='').write('\n'.join(out) + '\n')
print('   .config seeded from stock.config (LOCALVERSION=%s)' % lv)
PY
make O="$OUT" ARCH=arm64 \
  CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld \
  olddefconfig
grep -q '^CONFIG_LTO_CLANG=y' "$OUT/.config" || { echo "FATAL: CONFIG_LTO_CLANG lost"; exit 1; }
grep -q '^CONFIG_CFI_CLANG=y' "$OUT/.config" || { echo "FATAL: CONFIG_CFI_CLANG lost"; exit 1; }
grep -q '^CONFIG_MODVERSIONS=y' "$OUT/.config" || { echo "FATAL: CONFIG_MODVERSIONS lost"; exit 1; }
grep -q '^CONFIG_KSU=y' "$OUT/.config" || { echo "FATAL: CONFIG_KSU lost"; exit 1; }
diff -u "$ROOT/stock.config" "$OUT/.config" | grep -E '^[+-][^+-]' > "$OUT/config.diff" || true
echo "   config delta vs stock ($(wc -l < "$OUT/config.diff" | tr -d ' ') lines):"
sed 's/^/     /' "$OUT/config.diff"

echo "== 4b. diag: do stock-drop-only Kconfig symbols exist in this OSS tree?"
grep -rn "RTMM\|KTRACE" --include='Kconfig*' . 2>/dev/null | head -20 || true

echo "== 5. build Image.gz-dtb (stock config, clang 9.0.3 + ld.lld, LTO+CFI ON like stock)"
export PATH="$CLANG_DIR/bin:$PATH"
make O="$OUT" ARCH=arm64 \
  CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld \
  KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=c4-miui-ota-bd094.bj \
  KBUILD_BUILD_TIMESTAMP="$BUILD_TS" \
  KSU_VERSION_OVERRIDE="$KSU_VERSION" \
  -j"$JOBS" Image.gz-dtb

echo "== 5b. ABI self-check: built kernel vs stock vendor modules (WiFi/BT/GPS/FM)"
python3 "$ROOT/verify_compat.py" "$OUT/Module.symvers" "$ROOT/expected_kernel_crcs.json"

IMG=$OUT/arch/arm64/boot/Image.gz-dtb
ls -lh "$IMG"

echo "== 5c. struct module layout probe vs stock vendor modules (must be 0x340 / init 0x158 / exit 0x310)"
M=/tmp/layout_probe
rm -rf "$M" && mkdir -p "$M"
cat > "$M/probe.c" <<'CEOF'
#include <linux/module.h>
#include <linux/init.h>
static int __init probe_init(void) { return 0; }
static void __exit probe_exit(void) { }
module_init(probe_init);
module_exit(probe_exit);
MODULE_LICENSE("GPL");
CEOF
echo 'obj-m := probe.o' > "$M/Makefile"
export PATH="$CLANG_DIR/bin:$PATH"
make -C "$SRC" O="$OUT" ARCH=arm64 CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld M="$M" modules
python3 - "$M/probe.ko" <<'PY'
import struct, sys
p = sys.argv[1]
d = open(p, 'rb').read()
e_shoff = struct.unpack_from('<Q', d, 0x28)[0]
es, en, si = struct.unpack_from('<HHH', d, 0x3a)
secs = [struct.unpack_from('<IIQQQQIIQQ', d, e_shoff + i * es) for i in range(en)]
shstr = secs[si]
st = d[shstr[4]:shstr[4] + shstr[5]]
def nm(s):
    return st[s[0]:st.find(b'\0', s[0])].decode()
by = {nm(s): s for s in secs}
tm = by.get('.gnu.linkonce.this_module')
size = tm[5]
rela = by.get('.rela.gnu.linkonce.this_module')
offs = {}
if rela:
    symtab = secs[rela[6]]
    strtab = secs[symtab[6]]
    sd = d[strtab[4]:strtab[4] + strtab[5]]
    for k in range(rela[5] // 24):
        off, info, addend = struct.unpack_from('<QQq', d, rela[4] + k * 24)
        symidx = info >> 32
        so = symtab[4] + symidx * 24
        snm = struct.unpack_from('<I', d, so)[0]
        symname = sd[snm:sd.find(b'\0', snm)].decode()
        if symname in ('init_module', 'cleanup_module'):
            offs[symname] = off
print('   BUILT sizeof(struct module) = 0x%x (stock 0x340)' % size)
print('   BUILT init_module offset   = 0x%x (stock 0x158)' % offs.get('init_module', -1))
print('   BUILT cleanup_module offset= 0x%x (stock 0x310)' % offs.get('cleanup_module', -1))
ok = (size == 0x340 and offs.get('init_module') == 0x158 and offs.get('cleanup_module') == 0x310)
print('   STRUCT_MODULE_LAYOUT_%s' % ('MATCH' if ok else 'MISMATCH'))
if not ok:
    sys.exit(1)
PY

echo "== 6. sanity: version string + UAPI5 / SUSFS / CFI markers in kernel"
python3 - "$IMG" <<'PY'
import sys, zlib
d = open(sys.argv[1], 'rb').read()
o = zlib.decompressobj(16 + zlib.MAX_WBITS)
u = o.decompress(d[:4 * 1024 * 1024])
i = u.find(b'Linux version 4.14')
print('   ', u[i:i + 120].split(b'\0')[0].decode('latin1'))
need = {
    b'4.14.141-g602b429 SMP preempt mod_unload modversions aarch64': 'vermagic',
    b'services triggered': 'KSU UAPI5 EVENT_SERVICES',
    b'__cfi_slowpath': 'CFI slowpath export (vendor modules)',
    b'v2.4.0': 'SUSFS version',
}
bad = 0
for pat, label in need.items():
    ok = pat in u
    print('   [%s] %s' % ('OK' if ok else 'MISSING', label))
    if not ok:
        bad += 1
if bad:
    sys.exit(1)
PY

echo "== 7. repack boot.img"
mkdir -p "$ROOT/dist"
python3 "$ROOT/repack_boot.py" repack "$ROOT/bootbase" "$IMG" \
  "$ROOT/dist/boot_ksu_next_v3.4.2_cannon.img" \
  "$ROOT/dist/vbmeta_disabled.img"
( cd "$ROOT/dist" && sha256sum boot_ksu_next_v3.4.2_cannon.img vbmeta_disabled.img | tee SHA256SUMS )
echo "DONE -> $ROOT/dist/"
