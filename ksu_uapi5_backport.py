#!/usr/bin/env python3
"""Backport KernelSU-Next UAPI 5 into the v3.4.0-legacy driver.

v3.4.0-legacy reports KERNEL_SU_UAPI_VERSION 4 while the v3.4.2 manager + ksud
require an exact UAPI 5 match:
  * manager isFullFeatured() = isManager && kernelUAPIVersion == managerUAPIVersion
    && rootAvailable()  ->  mismatch hides the SuperUser/Module tabs and cards
  * ksud ensure_uapi_version_matched() aborts post-fs-data / module commands
    with "UAPI version mismatch"  ->  no root, no modules

Two deltas make up UAPI 5: EVENT_SERVICES with a start/skip result, and the
KSU_FEATURE_FLAG_* bitfield in get_feature. This script applies both,
idempotently, to drivers/kernelsu.
"""
import os
import sys

root = sys.argv[1] if len(sys.argv) > 1 else 'drivers/kernelsu'


def edit(rel, fn):
    p = os.path.join(root, rel)
    with open(p, encoding='utf-8', errors='surrogateescape', newline='') as f:
        raw = f.read()
    crlf = '\r\n' in raw
    s = raw.replace('\r\n', '\n')
    s2 = fn(s)
    if crlf:
        s2 = s2.replace('\n', '\r\n')
    if s2 != raw:
        with open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
            f.write(s2)


def patch_uapi(s):
    if '#define KERNEL_SU_UAPI_VERSION 4' in s:
        old = '// 4: add KSU_GET_INFO_FLAG_BUNDLED\n#define KERNEL_SU_UAPI_VERSION 4'
        assert old in s, 'uapi version anchor missing'
        s = s.replace(
            old,
            '// 4: add KSU_GET_INFO_FLAG_BUNDLED\n'
            '// 5: add EVENT_SERVICES with a start/skip result\n'
            '#define KERNEL_SU_UAPI_VERSION 5',
            1,
        )
    if '#define EVENT_SERVICES 4' not in s:
        a = '#define EVENT_MODULE_MOUNTED 3'
        assert a in s, 'EVENT_MODULE_MOUNTED anchor missing'
        s = s.replace(a, a + '\n#define EVENT_SERVICES 4', 1)
    if '#define KSU_FEATURE_FLAG_SUPPORTED' not in s:
        a = 'struct ksu_get_feature_cmd {'
        assert a in s, 'ksu_get_feature_cmd anchor missing'
        s = s.replace(
            a,
            '#define KSU_FEATURE_FLAG_SUPPORTED (1 << 0)\n'
            '/* Value is forced by boot config (force_feature param), SET_FEATURE is refused */\n'
            '#define KSU_FEATURE_FLAG_FORCED (1 << 1)\n\n' + a,
            1,
        )
    return s


def patch_dispatch(s):
    if 'services_started' not in s:
        a = 'static int do_report_event(void __user *arg)\n{\n\tstruct ksu_report_event_cmd cmd;'
        assert a in s, 'do_report_event anchor missing'
        s = s.replace(
            a,
            'static int do_report_event(void __user *arg)\n{\n'
            '\tstatic bool services_started = false;\n'
            '\tstruct ksu_report_event_cmd cmd;',
            1,
        )
        b = '\tcase EVENT_POST_FS_DATA: {\n\t\tstatic bool post_fs_data_lock = false;\n'
        assert b in s, 'post_fs_data anchor missing'
        s = s.replace(
            b,
            b + '\n\t\t/* Reset for emulated soft reboot */\n\t\tservices_started = false;\n',
            1,
        )
        c = ('\tcase EVENT_MODULE_MOUNTED: {\n'
             '\t\tpr_info("module mounted!\\n");\n'
             '\t\ton_module_mounted();\n'
             '\t\tbreak;\n'
             '\t}\n')
        assert c in s, 'module_mounted anchor missing'
        s = s.replace(
            c,
            c +
            '\tcase EVENT_SERVICES: {\n'
            '\t\tif (services_started) {\n'
            '\t\t\tpr_info("services already started, skipping\\n");\n'
            '\t\t\treturn 0;\n'
            '\t\t}\n'
            '\t\tservices_started = true;\n'
            '\t\tpr_info("services triggered\\n");\n'
            '\t\treturn 1;\n'
            '\t}\n',
            1,
        )
    if 'cmd.supported = supported ? KSU_FEATURE_FLAG_SUPPORTED : 0;' not in s:
        a = 'cmd.supported = supported ? 1 : 0;'
        assert a in s, 'get_feature anchor missing'
        s = s.replace(a, 'cmd.supported = supported ? KSU_FEATURE_FLAG_SUPPORTED : 0;', 1)
    return s


edit('uapi/supercall.h', patch_uapi)
edit('kernel/supercall/dispatch.c', patch_dispatch)

# verify
with open(os.path.join(root, 'uapi/supercall.h'), encoding='utf-8', errors='surrogateescape') as f:
    u = f.read().replace('\r\n', '\n')
with open(os.path.join(root, 'kernel/supercall/dispatch.c'), encoding='utf-8', errors='surrogateescape') as f:
    d = f.read().replace('\r\n', '\n')
for pat in ('#define KERNEL_SU_UAPI_VERSION 5', '#define EVENT_SERVICES 4',
            'KSU_FEATURE_FLAG_SUPPORTED', 'KSU_FEATURE_FLAG_FORCED'):
    assert pat in u, 'uapi check failed: ' + pat
for pat in ('services_started', 'case EVENT_SERVICES:', '\t\treturn 1;',
            'cmd.supported = supported ? KSU_FEATURE_FLAG_SUPPORTED : 0;'):
    assert pat in d, 'dispatch check failed: ' + pat
print('   ksu uapi 5 backport applied (EVENT_SERVICES + feature flags)')
