#!/usr/bin/env python3
"""Apply the KernelSU-side glue needed by the SUSFS v2.4.0 kernel patch
(fs/susfs.c) to a KernelSU-Next v3.4.0-legacy driver tree (drivers/kernelsu).

Idempotent: every edit is guarded by a marker string and asserts its anchor.
"""
import sys

root = sys.argv[1].rstrip('/')


def rd(p):
    return open(root + '/' + p, encoding='utf-8', errors='surrogateescape').read()


def wr(p, s):
    open(root + '/' + p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(s)


# ------------------------------------------------------------ Kconfig
p = 'Kconfig'
s = rd(p)
if 'config KSU_SUSFS\n' not in s:
    block = '''
config KSU_SUSFS
	bool "KernelSU addon - SUSFS"
	depends on KSU
	default y
	help
	  Enable SUSFS (Suspicious File System) support for KernelSU.

config KSU_SUSFS_SUS_PATH
	bool "SUSFS: hide suspicious paths"
	depends on KSU_SUSFS
	default y
	help
	  Hide suspicious paths from app processes.

config KSU_SUSFS_SUS_MOUNT
	bool "SUSFS: hide suspicious mounts"
	depends on KSU_SUSFS
	default y
	help
	  Hide suspicious mount points from app processes.

config KSU_SUSFS_SUS_KSTAT
	bool "SUSFS: spoof kstat"
	depends on KSU_SUSFS
	default y
	help
	  Spoof inode statistics for suspicious paths.

config KSU_SUSFS_SPOOF_UNAME
	bool "SUSFS: spoof uname"
	depends on KSU_SUSFS
	default y
	help
	  Spoof kernel uname strings.

config KSU_SUSFS_ENABLE_LOG
	bool "SUSFS: enable log"
	depends on KSU_SUSFS
	default y
	help
	  Enable SUSFS kernel logging (can be toggled at runtime).

config KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS
	bool "SUSFS: hide KernelSU/SUSFS symbols"
	depends on KSU_SUSFS
	default y
	help
	  Strip KernelSU and SUSFS symbols from kallsyms at build time.

config KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG
	bool "SUSFS: spoof cmdline / bootconfig"
	depends on KSU_SUSFS
	default y
	help
	  Spoof /proc/cmdline and bootconfig contents.

config KSU_SUSFS_OPEN_REDIRECT
	bool "SUSFS: open redirect"
	depends on KSU_SUSFS
	default y
	help
	  Redirect opening of suspicious paths to a dummy file.

config KSU_SUSFS_SUS_MAP
	bool "SUSFS: hide suspicious maps"
	depends on KSU_SUSFS
	default y
	help
	  Hide suspicious maps from /proc/self/maps.

config KSU_SUSFS_PRIORITY_UID_FILTER
	bool "SUSFS: priority uid filter"
	depends on KSU_SUSFS
	default y
	help
	  Filter ioprio/setpriority calls to the app uid range.

'''
    anchor = 'endmenu'
    i = s.rfind(anchor)
    assert i >= 0, 'Kconfig endmenu missing'
    s = s[:i] + block + anchor + s[i + len(anchor):]
    wr(p, s)
    print('   [ksu] Kconfig: KSU_SUSFS options added')

# ------------------------------------------------- supercall/supercall.c
p = 'supercall/supercall.c'
s = rd(p)
if 'CONFIG_KSU_SUSFS' not in s:
    inc_anchor = '#include "sulog/event.h"\n'
    assert inc_anchor in s, 'supercall.c sulog/event.h include missing'
    s = s.replace(inc_anchor, inc_anchor + '\n#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs.h>\n#endif\n', 1)

    call_anchor = '\tif (magic1 != KSU_INSTALL_MAGIC1)\n\t\treturn 0;\n'
    assert call_anchor in s, 'supercall.c magic1 check missing'
    dispatch = '''
#ifdef CONFIG_KSU_SUSFS
	if (magic2 == SUSFS_MAGIC) {
		if (current_uid().val != 0)
			return 0;

		switch (cmd) {
#ifdef CONFIG_KSU_SUSFS_SUS_PATH
		case CMD_SUSFS_ADD_SUS_PATH:
			susfs_add_sus_path(arg);
			return 0;
		case CMD_SUSFS_ADD_SUS_PATH_LOOP:
			susfs_add_sus_path_loop(arg);
			return 0;
		case CMD_SUSFS_SET_SUS_PATH_UID_FILTER:
			susfs_set_sus_path_uid_filter(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_SUS_PATH
#ifdef CONFIG_KSU_SUSFS_SUS_MOUNT
		case CMD_SUSFS_HIDE_SUS_MNTS_FOR_NON_SU_PROCS:
			susfs_set_hide_sus_mnts_for_non_su_procs(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_SUS_MOUNT
#ifdef CONFIG_KSU_SUSFS_SUS_KSTAT
		case CMD_SUSFS_ADD_SUS_KSTAT:
		case CMD_SUSFS_ADD_SUS_KSTAT_STATICALLY:
			susfs_add_sus_kstat(arg);
			return 0;
		case CMD_SUSFS_UPDATE_SUS_KSTAT:
			susfs_update_sus_kstat(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_SUS_KSTAT
#ifdef CONFIG_KSU_SUSFS_SPOOF_UNAME
		case CMD_SUSFS_SET_UNAME:
			susfs_set_uname(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_SPOOF_UNAME
#ifdef CONFIG_KSU_SUSFS_ENABLE_LOG
		case CMD_SUSFS_ENABLE_LOG:
			susfs_enable_log(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_ENABLE_LOG
#ifdef CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG
		case CMD_SUSFS_SET_CMDLINE_OR_BOOTCONFIG:
			susfs_set_cmdline_or_bootconfig(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG
#ifdef CONFIG_KSU_SUSFS_OPEN_REDIRECT
		case CMD_SUSFS_ADD_OPEN_REDIRECT:
			susfs_add_open_redirect(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_OPEN_REDIRECT
#ifdef CONFIG_KSU_SUSFS_SUS_MAP
		case CMD_SUSFS_ADD_SUS_MAP:
			susfs_add_sus_map(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_SUS_MAP
#ifdef CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER
		case CMD_SUSFS_SET_PRIORITY_UID_FILTER:
			susfs_set_priority_uid_filter(arg);
			return 0;
#endif // CONFIG_KSU_SUSFS_PRIORITY_UID_FILTER
		case CMD_SUSFS_ENABLE_AVC_LOG_SPOOFING:
			susfs_set_avc_log_spoofing(arg);
			return 0;
		case CMD_SUSFS_SHOW_VERSION:
			susfs_show_version(arg);
			return 0;
		case CMD_SUSFS_SHOW_ENABLED_FEATURES:
			susfs_get_enabled_features(arg);
			return 0;
		case CMD_SUSFS_SHOW_VARIANT:
			susfs_show_variant(arg);
			return 0;
		default:
			return 0;
		}
	}
#endif // CONFIG_KSU_SUSFS
'''
    s = s.replace(call_anchor, call_anchor + dispatch, 1)
    wr(p, s)
    print('   [ksu] supercall.c: SUSFS sys_reboot dispatch added')

# ------------------------------------------------------------ core/init.c
p = 'core/init.c'
s = rd(p)
if 'CONFIG_KSU_SUSFS' not in s:
    inc_anchor = '#include "feature/adb_root.h"\n'
    assert inc_anchor in s, 'init.c adb_root.h include missing'
    s = s.replace(inc_anchor, inc_anchor + '\n#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs.h>\n#endif\n', 1)

    call_anchor = '\tksu_supercalls_init();\n'
    assert s.count(call_anchor) == 1, 'init.c ksu_supercalls_init() anchor missing'
    s = s.replace(call_anchor, call_anchor + '\n#ifdef CONFIG_KSU_SUSFS\n\tsusfs_init();\n#endif\n', 1)
    wr(p, s)
    print('   [ksu] core/init.c: susfs_init() call added')

# -------------------------------------------------- runtime/boot_event.c
p = 'runtime/boot_event.c'
s = rd(p)
if 'CONFIG_KSU_SUSFS' not in s:
    inc_anchor = '#include "manager/throne_tracker.h"\n'
    assert inc_anchor in s, 'boot_event.c throne_tracker.h include missing'
    s = s.replace(inc_anchor, inc_anchor + '\n#ifdef CONFIG_KSU_SUSFS\n#include <linux/susfs.h>\n#endif\n', 1)

    call_anchor = '\tksu_selinux_hide_handle_post_fs_data();\n'
    assert s.count(call_anchor) == 1, 'boot_event.c post_fs_data anchor missing'
    s = s.replace(call_anchor, call_anchor + '\n#ifdef CONFIG_KSU_SUSFS\n\tsusfs_start_sdcard_monitor_fn();\n#endif\n', 1)
    wr(p, s)
    print('   [ksu] runtime/boot_event.c: susfs_start_sdcard_monitor_fn() added')

# ---------------------------------------------------- selinux/selinux.c
p = 'selinux/selinux.c'
s = rd(p)
if 'susfs_is_current_ksu_domain' not in s:
    s = s.rstrip('\n') + '''

#ifdef CONFIG_KSU_SUSFS
u32 susfs_ksu_sid = 0;
u32 susfs_priv_app_sid = 0;

static void susfs_cache_sids(void)
{
	u32 sid = 0;

	if (!security_secctx_to_secid(KERNEL_SU_CONTEXT, strlen(KERNEL_SU_CONTEXT), &sid))
		susfs_ksu_sid = sid;

	if (!security_secctx_to_secid("u:r:priv_app:s0:c512,c768",
				      strlen("u:r:priv_app:s0:c512,c768"), &sid))
		susfs_priv_app_sid = sid;

	pr_info("susfs: ksu_sid=%u priv_app_sid=%u\\n", susfs_ksu_sid, susfs_priv_app_sid);
}

bool susfs_is_current_ksu_domain(void)
{
	return is_ksu_domain();
}
#endif // CONFIG_KSU_SUSFS
'''
    wr(p, s)
    print('   [ksu] selinux.c: susfs SIDs + susfs_is_current_ksu_domain() added')

# call susfs_cache_sids() at the end of cache_sid()
if 'susfs_cache_sids();' not in s:
    anchor = '''        pr_info("Cached ksu_file SID: %u\\n", ksu_file_sid);
    }
}
'''
    assert anchor in s, 'cache_sid() tail anchor missing'
    s = s.replace(anchor, '''        pr_info("Cached ksu_file SID: %u\\n", ksu_file_sid);
    }

#ifdef CONFIG_KSU_SUSFS
    susfs_cache_sids();
#endif
}
''', 1)
    # prototype at top (function defined at file end)
    decl_anchor = '#include "ksu.h"\n'
    assert decl_anchor in s, 'selinux.c ksu.h include missing'
    s = s.replace(decl_anchor, decl_anchor + '''
#ifdef CONFIG_KSU_SUSFS
static void susfs_cache_sids(void);
#endif
''', 1)
    wr(p, s)
    print('   [ksu] selinux.c: susfs_cache_sids() wired into cache_sid()')

print('   [ksu] SUSFS glue done')
