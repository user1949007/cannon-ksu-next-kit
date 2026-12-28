#!/usr/bin/env bash
# DIAGNOSTIC ONLY: build the OSS cannon-q-oss kernel against the stock MIUI .config
# WITHOUT any KernelSU / SUSFS patches, then check Module.symvers against the stock
# vendor module expectations (expected_kernel_crcs.json).
#
# Purpose: decide whether the CRC drift seen in the patched build comes from
#   (a) our KSU/SUSFS patches, or
#   (b) the OSS tree / config / toolchain vs the Xiaomi internal build tree.
# If this stock-only build passes 5b -> our patches changed the ABI (bisect them).
# If it still fails -> the OSS tree itself differs from the stock build tree.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
OUT=${OUT:-$ROOT/out_stock}
SRC=${SRC:-$ROOT/src_stock}
CLANG_DIR=${CLANG_DIR:-/opt/clang}
JOBS=${JOBS:-$(nproc)}
CROSS=${CROSS:-aarch64-linux-gnu-}
LOCALVER=${LOCALVER:--g602b429}
BUILD_TS=${BUILD_TS:-"Wed Nov 18 12:36:13 CST 2020"}

echo "== [diag] toolchain"
# give the LTO vmlinux.o link some extra headroom if the runner allows swap
if [ ! -e /swapfile ]; then
  (fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile) >/dev/null 2>&1 || echo "   swap setup skipped"
fi
"$CLANG_DIR/bin/clang" --version | head -1

echo "== [diag] kernel source (MiCode cannon-q-oss, 4.14.141) - NO KSU/SUSFS"
mkdir -p "$OUT"
if [ ! -d "$SRC/.git" ]; then
  git clone --depth 1 --branch cannon-q-oss \
    https://github.com/MiCode/Xiaomi_Kernel_OpenSource.git "$SRC"
fi
cd "$SRC"
V=$(awk '/^VERSION/{v=$3} /^PATCHLEVEL/{p=$3} /^SUBLEVEL/{s=$3} END{print v"."p"."s}' Makefile)
echo "   kernel version: $V"

# neutralize git dirty "+" suffix exactly like the main build
cat > scripts/setlocalversion <<'SETLOCAL'
#!/bin/sh
if [ -f include/config/auto.conf ]; then
  . include/config/auto.conf
fi
printf '%s' "$CONFIG_LOCALVERSION"
SETLOCAL
chmod +x scripts/setlocalversion

echo "== [diag] config: stock.config, only LOCALVERSION touched (DEBUG_INFO kept ON)"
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
    else:
        out.append(l)
open(p, 'w', newline='').write('\n'.join(out) + '\n')
PY
export PATH="$CLANG_DIR/bin:$PATH"
make O="$OUT" ARCH=arm64 \
  CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld \
  olddefconfig
grep -q '^CONFIG_LTO_CLANG=y' "$OUT/.config" || { echo "FATAL: LTO lost"; exit 1; }
grep -q '^CONFIG_CFI_CLANG=y' "$OUT/.config" || { echo "FATAL: CFI lost"; exit 1; }
grep -q '^CONFIG_MODVERSIONS=y' "$OUT/.config" || { echo "FATAL: MODVERSIONS lost"; exit 1; }
diff -u "$ROOT/stock.config" "$OUT/.config" > "$OUT/config.diff" || true
echo "   config diff lines: $(grep -cE '^[+-][^+-]' "$OUT/config.diff" || true)"
grep -E '^[+-][^+-]' "$OUT/config.diff" | head -40 || true

echo "== [diag] build Image.gz-dtb (pure stock config + stock clang, LTO+CFI)"
make O="$OUT" ARCH=arm64 \
  CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld \
  KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=c4-miui-ota-bd094.bj \
  KBUILD_BUILD_TIMESTAMP="$BUILD_TS" \
  -j"$JOBS" Image.gz-dtb

echo "== [diag] ABI check vs stock vendor modules (kernel-side expectations) - do not fail the job"
set +e
python3 "$ROOT/verify_compat.py" "$OUT/Module.symvers" "$ROOT/expected_kernel_crcs.json"
RC=$?
set -e
echo "   verify_compat exit code: $RC (0 = stock-only build is ABI-compatible)"

echo "== [diag] struct-module layout probe: build a trivial module and compare with stock .ko"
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
make -C "$SRC" O="$OUT" ARCH=arm64 \
  CC=clang CLANG_TRIPLE=${CROSS} CROSS_COMPILE=${CROSS} \
  HOSTCC=gcc HOSTCXX=g++ LD=ld.lld \
  M="$M" modules || echo "probe module build failed"
python3 - "$M/probe.ko" <<'PY' || true
import struct, sys

def dump(p):
    d = open(p, 'rb').read()
    e_shoff = struct.unpack_from('<Q', d, 0x28)[0]
    es, en, si = struct.unpack_from('<HHH', d, 0x3a)
    secs = []
    for i in range(en):
        secs.append(struct.unpack_from('<IIQQQQIIQQ', d, e_shoff + i * es))
    shstr = secs[si]
    st = d[shstr[4]:shstr[4] + shstr[5]]
    def nm(s):
        return st[s[0]:st.find(b'\0', s[0])].decode()
    by = {nm(s): s for s in secs}
    tm = by.get('.gnu.linkonce.this_module')
    print('BUILT sizeof(struct module) = %d (0x%x)   [stock bt_drv.ko = 0x340]' % (tm[5], tm[5]))
    rela = by.get('.rela.gnu.linkonce.this_module')
    if rela:
        symtab = secs[rela[6]]
        strtab = secs[symtab[6]]
        for k in range(rela[5] // 24):
            off, info, addend = struct.unpack_from('<QQq', d, rela[4] + k * 24)
            symidx = info >> 32
            so = symtab[4] + symidx * 24
            snm = struct.unpack_from('<I', d, so)[0]
            sname = strtab[4] + snm
            symname = d[sname:d.find(b'\0', sname)].decode()
            print('BUILT rela %-14s off 0x%x   [stock: init@0x158 exit@0x310]' % (symname, off))

dump(sys.argv[1])
PY
echo "DIAG_DONE rc=$RC"
