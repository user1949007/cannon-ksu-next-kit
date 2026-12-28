#!/usr/bin/env python3
"""Verify the freshly built kernel can load the stock MIUI vendor modules.

Every vendor .ko in /vendor/lib/modules carries a __versions table with the
CRC of each kernel symbol it imports.  With CONFIG_MODVERSIONS=y the module
loader refuses to load a module if any CRC differs, and it also refuses if a
symbol is missing.  We exported the expectations from the stock firmware
modules into expected_module_crcs.json; this script checks the kernel's
Module.symvers against them so we know WiFi/BT/GPS/FM modules will load
before publishing the boot image.
"""
import json
import sys


def main():
    if len(sys.argv) != 3:
        print('usage: verify_compat.py Module.symvers expected_module_crcs.json')
        return 2
    symvers_path, expected_path = sys.argv[1], sys.argv[2]

    syms = {}
    with open(symvers_path, encoding='utf-8', errors='replace') as f:
        for line in f:
            parts = line.rstrip('\n').split('\t')
            if len(parts) < 4:
                continue
            try:
                crc = int(parts[0], 16) & 0xffffffff
            except ValueError:
                continue
            syms.setdefault(parts[1], set()).add(crc)

    with open(expected_path, encoding='utf-8') as f:
        expected = json.load(f)

    print('   Module.symvers symbols: %d' % len(syms))
    for special in ('__cfi_slowpath', 'module_layout', '__cfi_slowpath_diag'):
        print('   kernel exports %-22s: %s' % (special, special in syms))

    failures = []
    total = 0
    for mod in sorted(expected):
        table = expected[mod]
        ok = 0
        for name, crc in sorted(table.items()):
            total += 1
            crc &= 0xffffffff
            got = syms.get(name)
            if not got:
                failures.append((mod, name, '%08x' % crc, 'MISSING'))
            elif crc not in got:
                failures.append((mod, name, '%08x' % crc,
                                 'GOT ' + ','.join('%08x' % g for g in sorted(got))))
            else:
                ok += 1
        print('   %-22s %4d/%4d symbols match' % (mod, ok, len(table)))

    print('   total expectations: %d, failures: %d' % (total, len(failures)))
    if failures:
        print('   --- ABI MISMATCH (vendor modules would fail to load) ---')
        for mod, name, crc, why in failures[:40]:
            print('   %-20s %-32s expect %s  (%s)' % (mod, name, crc, why))
        if len(failures) > 40:
            print('   ... %d more' % (len(failures) - 40))
        return 1
    if '__cfi_slowpath' not in syms:
        print('   FATAL: __cfi_slowpath not exported (CFI off? vendor modules need it)')
        return 1
    print('   OK: stock vendor module ABI fully compatible')
    return 0


if __name__ == '__main__':
    sys.exit(main())
