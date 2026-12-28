#!/usr/bin/env bash
# cannon (Redmi Note 9 5G / M2007J22C) boot flasher — fastboot version
# usage: bash flash_boot.sh
set -euo pipefail
D="$(cd "$(dirname "$0")" && pwd)"
FB="${FASTBOOT:-fastboot}"
command -v "$FB" >/dev/null || FB="$LOCALAPPDATA/Android/Sdk/platform-tools/fastboot.exe"

echo "[1/5] devices";        "$FB" devices
echo "[2/5] unlock state";   "$FB" getvar unlocked 2>&1 | grep -i unlocked || true
echo "[3/5] flash boot";     "$FB" flash boot "$D/boot_ksu_next_v3.4.2_cannon.img"
echo "[4/5] flash vbmeta";   "$FB" flash vbmeta "$D/vbmeta_disabled.img"
echo "[5/5] reboot";         "$FB" reboot
echo "DONE"
