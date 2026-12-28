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
echo "DIAG_DONE rc=$RC"
