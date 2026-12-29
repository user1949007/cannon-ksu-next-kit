#!/usr/bin/env bash
# Quick layout probe: compile a trivial module against cannnon-q-oss + stock.config
# and print sizeof(struct module) and init/exit offsets, to compare with stock
# vendor modules (size 0x340, init 0x158, exit 0x310).
set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
OUT=${OUT:-$ROOT/out_probe}
SRC=${SRC:-$ROOT/src_probe_clone}
CLANG_DIR=${CLANG_DIR:-/opt/clang}
JOBS=${JOBS:-$(nproc)}
CROSS=${CROSS:-aarch64-linux-gnu-}

echo "== [probe] clone source"
if [ ! -d "$SRC/.git" ]; then
  git clone --depth 1 --branch cannon-q-oss \
    https://github.com/MiCode/Xiaomi_Kernel_OpenSource.git "$SRC"
fi
cd "$SRC"
mkdir -p "$OUT"
cp "$ROOT/stock.config" "$OUT/.config"
export PATH="$CLANG_DIR/bin:$PATH"
make O="$OUT" ARCH=arm64 CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld olddefconfig
make O="$OUT" ARCH=arm64 CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld -j"$JOBS" modules_prepare

M=/tmp/layout_probe
rm -rf "$M" && mkdir -p "$M"
cat > "$M/probe.c" <<'CEOF'
#include <linux/module.h>
#include <linux/init.h>
#include <linux/fs.h>
#include <linux/skbuff.h>
#include <linux/device.h>
static int __init probe_init(void) { return 0; }
static void __exit probe_exit(void) { }
module_init(probe_init);
module_exit(probe_exit);
MODULE_LICENSE("GPL");
CEOF
echo 'obj-m := probe.o' > "$M/Makefile"
make O="$OUT" ARCH=arm64 CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld M="$M" modules || echo "probe module build failed"

python3 - "$M/probe.ko" <<'PY' || true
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
print('sizeof(struct module) = 0x%x (stock 0x340)' % tm[5])
rela = by.get('.rela.gnu.linkonce.this_module')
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
        print('rela %-16s off 0x%x' % (symname, off))
PY
echo PROBE_DONE
