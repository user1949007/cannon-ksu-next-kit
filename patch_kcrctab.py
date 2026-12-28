#!/usr/bin/env python3
"""Patch exported-symbol CRCs (__kcrctab) inside a linked vmlinux ELF so they
match the stock MIUI vendor modules.

Context: stock vendor .ko files in /vendor/lib/modules hard-code the CRC of
every kernel symbol they import.  With CONFIG_MODVERSIONS=y the kernel refuses
to load a module whose expected CRC differs from the kernel's __kcrctab value.
If our rebuilt kernel's genksyms CRCs drift from the stock values (different
source drop / config / patches), modules fail to load.  This tool overwrites
the CRC table entries only - it does NOT change any code or struct layout.
Use it only after confirming that the drifted CRCs are caused by type-signature
drift that does not affect the structs the vendor modules actually touch.

Usage:
  patch_kcrctab.py vmlinux expected_kernel_crcs.json [--apply] [--report out.txt]

Layout facts (4.14 arm64, CONFIG_MODVERSIONS, no CONFIG_MODULE_REL_CRCS):
  __ksymtab            : N entries * 16 bytes { unsigned long value; const char *name; }
  __kcrctab            : N entries *  4 bytes (u32 crc), same order as __ksymtab
  (same for _gpl / _gpl_future / _unused families)
Order inside both arrays is SORT(___ksymtab+<sym>) vs SORT(___kcrctab+<sym>),
i.e. sorted by symbol name, so entry i corresponds 1:1.
"""
import json
import struct
import sys

FAMILIES = ['', '_gpl', '_gpl_future']


class Elf:
    def __init__(self, data):
        self.d = data
        assert data[:4] == b'\x7fELF' and data[4] == 2, 'not ELF64'
        self.e_shoff = struct.unpack_from('<Q', data, 0x28)[0]
        self.e_shentsize, self.e_shnum, self.e_shstrndx = struct.unpack_from('<HHH', data, 0x3a)
        self.e_phoff = struct.unpack_from('<Q', data, 0x20)[0]
        self.e_phentsize, self.e_phnum = struct.unpack_from('<HH', data, 0x36)
        self.loads = []
        for i in range(self.e_phnum):
            off = self.e_phoff + i * self.e_phentsize
            p_type, p_flags = struct.unpack_from('<II', data, off)
            p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align = struct.unpack_from('<QQQQQQ', data, off + 8)
            if p_type == 1:  # PT_LOAD
                self.loads.append((p_vaddr, p_offset, p_filesz))
        self.syms = self._read_symtab()

    def _shdr(self, i):
        off = self.e_shoff + i * self.e_shentsize
        vals = struct.unpack_from('<IIQQQQIIQQ', self.d, off)
        return dict(zip('name type flags addr offset size link info align entsize'.split(), vals))

    def _read_symtab(self):
        syms = {}
        for i in range(self.e_shnum):
            s = self._shdr(i)
            if s['type'] != 2:  # SHT_SYMTAB
                continue
            strtab = self._shdr(s['link'])
            st = self.d[strtab['offset']:strtab['offset'] + strtab['size']]
            n = s['size'] // 24
            for k in range(n):
                o = s['offset'] + k * 24
                nm, info, other, shndx, val, sz = struct.unpack_from('<IBBHQQ', self.d, o)
                e = st.find(b'\0', nm)
                name = st[nm:e].decode('utf-8', 'replace')
                syms[name] = val
        return syms

    def va2off(self, va):
        for p_vaddr, p_offset, p_filesz in self.loads:
            if p_vaddr <= va < p_vaddr + p_filesz:
                return p_offset + (va - p_vaddr)
        raise ValueError('vaddr 0x%x not in any PT_LOAD' % va)

    def read(self, va, n):
        o = self.va2off(va)
        return self.d[o:o + n]

    def read_u32(self, va):
        return struct.unpack('<I', self.read(va, 4))[0]

    def read_u64(self, va):
        return struct.unpack('<Q', self.read(va, 8))[0]

    def read_cstr(self, va):
        o = self.va2off(va)
        e = self.d.find(b'\0', o)
        return self.d[o:e].decode('utf-8', 'replace')


def main():
    args = sys.argv[1:]
    if len(args) < 2:
        print(__doc__)
        return 2
    vmlinux_path, expected_path = args[0], args[1]
    apply_changes = '--apply' in args
    report_path = None
    if '--report' in args:
        report_path = args[args.index('--report') + 1]

    d = bytearray(open(vmlinux_path, 'rb').read())
    elf = Elf(bytes(d))
    expected = json.load(open(expected_path, encoding='utf-8'))
    need = {}
    for mod, tbl in expected.items():
        for name, crc in tbl.items():
            need[name] = crc & 0xffffffff

    patched = []
    already_ok = []
    seen = set()
    missing = []
    for fam in FAMILIES:
        ks_start = elf.syms.get('__start___ksymtab' + fam)
        ks_stop = elf.syms.get('__stop___ksymtab' + fam)
        kc_start = elf.syms.get('__start___kcrctab' + fam)
        kc_stop = elf.syms.get('__stop___kcrctab' + fam)
        if not ks_start or not ks_stop or not kc_start or not kc_stop:
            continue
        n = (ks_stop - ks_start) // 16
        m = (kc_stop - kc_start) // 4
        if n != m:
            print('WARN family %r: ksymtab %d entries vs kcrctab %d entries' % (fam, n, m))
        for i in range(min(n, m)):
            e_va = ks_start + i * 16
            _value = elf.read_u64(e_va)
            name_ptr = elf.read_u64(e_va + 8)
            name = elf.read_cstr(name_ptr)
            if name not in need:
                continue
            seen.add(name)
            want = need[name]
            crc_va = kc_start + i * 4
            off = elf.va2off(crc_va)
            got = struct.unpack_from('<I', d, off)[0]
            if got != want:
                patched.append((name, got, want, off))
                struct.pack_into('<I', d, off, want)
            else:
                already_ok.append(name)

    for name in sorted(need):
        if name not in seen:
            missing.append(name)

    print('expected symbols: %d, found in ksymtab: %d' % (len(need), len(seen)))
    print('already matching: %d, would patch: %d, not exported: %d'
          % (len(already_ok), len(patched), len(missing)))
    for name, got, want, _off in patched[:40]:
        print('  patch %-36s %08x -> %08x' % (name, got, want))
    if len(patched) > 40:
        print('  ... %d more' % (len(patched) - 40))
    if missing:
        print('  missing: %s%s' % (', '.join(missing[:20]),
                                   ' ...' if len(missing) > 20 else ''))

    if report_path:
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write('expected=%d found=%d ok=%d patched=%d missing=%d\n'
                    % (len(need), len(seen), len(already_ok), len(patched), len(missing)))
            for name, got, want, _off in patched:
                f.write('%s %08x -> %08x\n' % (name, got, want))
            for name in missing:
                f.write('%s NOT_EXPORTED\n' % name)

    if apply_changes:
        open(vmlinux_path, 'wb').write(bytes(d))
        print('APPLIED %d CRC fixes to %s' % (len(patched), vmlinux_path))
    else:
        print('dry-run only; add --apply to write')
    return 0


if __name__ == '__main__':
    sys.exit(main())
