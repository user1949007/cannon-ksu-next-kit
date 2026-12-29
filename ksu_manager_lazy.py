#!/usr/bin/env python3
"""Identify the KernelSU-Next manager on demand (legacy manual-hook driver).

Why
---
On this 4.14 manual-hook build the manager app is only recognized when
`ksu_manager_appid` gets set by track_throne() at some boot/runtime event
(ksud post-fs-data / boot-completed / packages.list write / rename hook).
If none of those fire before the user opens the manager, `is_manager()` is
false -> get_info() has no KSU_GET_INFO_FLAG_MANAGER flag -> the manager
shows "不支持 | 未集成" and refuses to grant root, until the APK is
reinstalled (which rewrites packages.list).

There is a second, deeper consequence: `ksu_handle_setresuid()` only calls
disable_seccomp() + ksu_install_fd() for the manager when is_uid_manager()
is true at setresuid time. If the appid is still -1 when the manager
process is forked, the process keeps the zygote seccomp filter (which
blocks the reboot-magic fd install) and never receives the ksu driver fd,
so its get_info() cannot even reach the kernel.

Fix 1 (cannon: setresuid-time lookup, the one that actually matters)
--------------------------------------------------------------------
In `ksu_handle_setresuid()`, before `is_uid_manager(new_uid)` is checked:
if ksu_manager_appid is invalid, resolve the package of `new_uid` from
/data/system/packages.list; when it is the manager package
("com.rifsxd.ksunext"), call ksu_set_manager_appid(appid). The following
is_uid_manager(new_uid) then succeeds and the fresh manager process gets
seccomp disabled + ksu fd installed immediately.

Fix 2 (get_info-time lookup, signed fallback)
---------------------------------------------
In do_get_info() / do_get_info_legacy() / allowed_for_su(): if
ksu_manager_appid is invalid, scan only the calling package's base.apk
(signature-checked by is_manager_apk) and crown it.

Idempotent; run on drivers/kernelsu after ksu_manager_restore.py.
"""
import sys

root = sys.argv[1].rstrip('/') if len(sys.argv) > 1 else 'drivers/kernelsu'


def rd(p):
    return open(p, encoding='utf-8', errors='surrogateescape').read()


def wr(p, s):
    open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(s)


# ---------------------------------------------------------------------------
# 1. manager/throne_tracker.c : lazy per-caller lookup (signature checked)
# ---------------------------------------------------------------------------
p = root + '/manager/throne_tracker.c'
s = rd(p)

if '#include <linux/sched.h>' not in s:
    inc = '#include <linux/version.h>\n'
    assert inc in s, 'throne_tracker.c include anchor missing'
    s = s.replace(inc, inc + '#include <linux/sched.h>\n', 1)
    wr(p, s)
    s = rd(p)

if 'lazy_pkg_filter' not in s:
    anchor = 'static struct list_head apk_path_hash_list = LIST_HEAD_INIT(apk_path_hash_list);\n'
    assert anchor in s, 'apk_path_hash_list anchor missing'
    s = s.replace(
        anchor,
        anchor +
        '\n/* cannon: optional package-name filter for caller-driven manager lookup */\n'
        'static const char *lazy_pkg_filter;\n',
        1,
    )

    base_anchor = ('\t\tif ((namelen == 8) && (strncmp(name, "base.apk", namelen) == 0)) {\n'
                   '\t\t\tstruct apk_path_hash *pos, *n;\n')
    assert base_anchor in s, 'base.apk branch anchor missing'
    s = s.replace(
        base_anchor,
        base_anchor +
        '\t\t\tif (lazy_pkg_filter && !strstr(dirpath, lazy_pkg_filter))\n'
        '\t\t\t\treturn FILLDIR_ACTOR_CONTINUE;\n',
        1,
    )

    lazy_fn = r'''

/* cannon: identify the manager on demand for the calling process.
 * Safe in process context only (called from ioctl / perm checks). */
void track_throne_for_current(void)
{
	const struct cred *old_cred;
	struct file *fp;
	uid_t raw_uid = current_uid().val;
	char pkg[KSU_MAX_PACKAGE_NAME] = { 0 };
	char line[KSU_MAX_PACKAGE_NAME];
	char chr = 0;
	loff_t pos = 0, line_start = 0;

	if (ksu_is_manager_appid_valid())
		return;
	if (raw_uid == 0 || !current->mm)
		return;

	old_cred = override_creds(ksu_cred);

	fp = filp_open(SYSTEM_PACKAGES_LIST_PATH, O_RDONLY, 0);
	if (IS_ERR(fp)) {
		pr_info("%s: open packages.list failed: %ld\n", __func__, PTR_ERR(fp));
		goto out_revert;
	}

	for (;;) {
		ssize_t count = kernel_read(fp, &chr, sizeof(chr), &pos);
		if (count != sizeof(chr))
			break;
		if (chr != '\n')
			continue;
		count = kernel_read(fp, line, sizeof(line) - 1, &line_start);
		if (count <= 0)
			break;
		line[count] = '\0';
		{
			char *tmp = line;
			char *package = strsep(&tmp, " ");
			char *uid_str = strsep(&tmp, " ");
			u32 res;
			if (package && uid_str &&
			    !kstrtou32(uid_str, 10, &res) &&
			    res == (u32)raw_uid) {
				strscpy(pkg, package, sizeof(pkg));
				line_start = pos;
				break;
			}
		}
		line_start = pos;
	}
	filp_close(fp, 0);

	if (pkg[0]) {
		struct list_head uid_list;
		struct uid_data data;

		INIT_LIST_HEAD(&uid_list);
		data.uid = raw_uid;
		strscpy(data.package, pkg, sizeof(data.package));
		list_add_tail(&data.list, &uid_list);

		pr_info("%s: caller uid=%d pkg=%s, checking manager apk\n",
			__func__, raw_uid, pkg);
		lazy_pkg_filter = pkg;
		search_manager("/data/app", 2, &uid_list);
		lazy_pkg_filter = NULL;
		if (ksu_is_manager_appid_valid()) {
			pr_info("%s: manager identified on demand: appid=%d\n",
				__func__, ksu_get_manager_appid());
		}
	}

out_revert:
	revert_creds(old_cred);
}
'''
    s = s + lazy_fn
    wr(p, s)
assert 'void track_throne_for_current(void)' in rd(p)

# ---------------------------------------------------------------------------
# 1b. manager/throne_tracker.c : setresuid-time lookup (package name only)
# ---------------------------------------------------------------------------
s = rd(p)
if 'track_throne_for_uid' not in s:
    uid_fn = r'''

/* cannon: block-read /data/system/packages.list, return the package that
 * owns @appid (packages.list column 2 = appid). 0 on hit, negative else. */
static int lazy_find_pkg_by_uid(u32 appid, char *out, size_t outlen)
{
	struct file *fp;
	char *buf;
	size_t carry = 0;
	const size_t chunk = 4096;
	loff_t pos = 0;
	ssize_t n;
	int ret = -ENOENT;

	fp = filp_open(SYSTEM_PACKAGES_LIST_PATH, O_RDONLY, 0);
	if (IS_ERR(fp))
		return PTR_ERR(fp);
	buf = kmalloc(2 * chunk + KSU_MAX_PACKAGE_NAME, GFP_KERNEL);
	if (!buf) {
		filp_close(fp, 0);
		return -ENOMEM;
	}
	for (;;) {
		char *line;

		n = kernel_read(fp, buf + carry, chunk, &pos);
		if (n <= 0)
			break;
		n += carry;
		buf[n] = '\0';
		line = buf;
		while (line < buf + n) {
			char *nl = strchr(line, '\n');
			char *p, *pkg, *uid_s;
			u32 v;

			if (!nl)
				break;
			*nl = '\0';
			p = line;
			pkg = strsep(&p, " ");
			uid_s = p ? strsep(&p, " ") : NULL;
			if (pkg && uid_s && !kstrtou32(uid_s, 10, &v) && v == appid) {
				strscpy(out, pkg, outlen);
				ret = 0;
				break;
			}
			line = nl + 1;
		}
		if (ret == 0)
			break;
		carry = (size_t)(buf + n - line);
		if (carry >= chunk)
			carry = 0;
		if (carry)
			memmove(buf, line, carry);
	}
	kfree(buf);
	filp_close(fp, 0);
	return ret;
}

/* cannon: identify the manager from the uid being assumed. Called from
 * ksu_handle_setresuid() BEFORE is_uid_manager(new_uid): when the package
 * is the manager's, ksu_set_manager_appid() makes that check succeed so
 * the new manager process gets seccomp disabled and the ksu fd installed
 * before it ever calls get_info(). */
void track_throne_for_uid(uid_t uid)
{
	u32 appid = (u32)uid % 100000;
	char pkg[KSU_MAX_PACKAGE_NAME];
	const struct cred *old_cred;

	if (ksu_is_manager_appid_valid())
		return;
	if (!ksu_cred)
		return;
	if (appid < 10000 || appid > 19999)
		return;

	pkg[0] = '\0';
	old_cred = override_creds(ksu_cred);
	lazy_find_pkg_by_uid(appid, pkg, sizeof(pkg));
	revert_creds(old_cred);

	if (strcmp(pkg, "com.rifsxd.ksunext") != 0)
		return;

	ksu_set_manager_appid(appid);
	pr_info("%s: manager identified by setuid: appid=%u pkg=%s\n",
		__func__, appid, pkg);
}
'''
    s = s + uid_fn
    wr(p, s)
assert 'void track_throne_for_uid(uid_t uid)' in rd(p)
print('   throne_tracker.c: lazy manager lookup + setuid lookup added')

# ---------------------------------------------------------------------------
# 2. manager/throne_tracker.h
# ---------------------------------------------------------------------------
p = root + '/manager/throne_tracker.h'
s = rd(p)
if '#include <linux/uidgid.h>' not in s:
    inc = '#include <linux/types.h>\n'
    assert inc in s, 'h: types include anchor missing'
    s = s.replace(inc, inc + '#include <linux/uidgid.h>\n', 1)
    wr(p, s)
    s = rd(p)
if 'track_throne_for_current' not in s:
    a1 = 'static inline void track_throne(bool prune_only)\n{\n    (void)prune_only;\n}\n'
    assert a1 in s, 'h: disabled-branch anchor missing'
    s = s.replace(a1, a1 + '\nstatic inline void track_throne_for_current(void)\n{\n}\n', 1)
    a2 = 'void track_throne(bool prune_only);\n'
    assert a2 in s, 'h: else-branch anchor missing'
    s = s.replace(a2, a2 + '\nvoid track_throne_for_current(void);\n', 1)
    wr(p, s)
    s = rd(p)
assert 'track_throne_for_current' in rd(p)

if 'track_throne_for_uid' not in s:
    a1 = 'static inline void track_throne_for_current(void)\n{\n}\n'
    assert a1 in s, 'h: disabled track_throne_for_current anchor missing'
    s = s.replace(a1, a1 + '\nstatic inline void track_throne_for_uid(uid_t uid)\n{\n    (void)uid;\n}\n', 1)
    a2 = 'void track_throne_for_current(void);\n'
    assert a2 in s, 'h: else track_throne_for_current anchor missing'
    s = s.replace(a2, a2 + '\nvoid track_throne_for_uid(uid_t uid);\n', 1)
    wr(p, s)
assert 'track_throne_for_uid' in rd(p)
print('   throne_tracker.h: prototypes added')

# ---------------------------------------------------------------------------
# 3. supercall/dispatch.c  (get_info + get_info_legacy)
# ---------------------------------------------------------------------------
p = root + '/supercall/dispatch.c'
s = rd(p)
if '#include "manager/throne_tracker.h"' not in s:
    inc = '#include "manager/manager_identity.h"\n'
    assert inc in s, 'dispatch.c include anchor missing'
    s = s.replace(inc, inc + '#include "manager/throne_tracker.h"\n', 1)

CALL = ('\tif (!ksu_is_manager_appid_valid())\n'
        '\t\ttrack_throne_for_current();\n')

# do_get_info (4-space indented block)
old1 = '    if (is_manager()) {\n        cmd.flags |= KSU_GET_INFO_FLAG_MANAGER;\n    }\n'
if old1 in s and 'track_throne_for_current();\n    if (is_manager())' not in s:
    s = s.replace(old1, CALL.replace('\t', '    ') + old1, 1)

# do_get_info_legacy (tab indented block)
old2 = '\tif (is_manager()) {\n\t\tcmd.flags |= KSU_GET_INFO_FLAG_MANAGER;\n\t}\n'
if old2 in s and 'track_throne_for_current();\n\tif (is_manager())' not in s:
    s = s.replace(old2, CALL + old2, 1)

wr(p, s)
c = rd(p).count('track_throne_for_current();')
assert c >= 2, 'dispatch.c: expected >=2 lazy calls, got %d' % c
print('   dispatch.c: lazy lookup wired into get_info (%d call sites)' % c)

# ---------------------------------------------------------------------------
# 4. supercall/perm.c  (allowed_for_su)
# ---------------------------------------------------------------------------
p = root + '/supercall/perm.c'
s = rd(p)
if 'track_throne_for_current' not in s:
    inc = '#include "manager/manager_identity.h"\n'
    assert inc in s, 'perm.c include anchor missing'
    s = s.replace(inc, inc + '#include "manager/throne_tracker.h"\n', 1)
    a = ('bool allowed_for_su(void)\n{\n'
         '\tbool is_allowed = is_manager() || ksu_is_allow_uid_for_current(current_uid().val);\n'
         '\treturn is_allowed;\n}\n')
    assert a in s, 'perm.c allowed_for_su anchor missing'
    n = ('bool allowed_for_su(void)\n{\n'
         '\tif (!ksu_is_manager_appid_valid())\n'
         '\t\ttrack_throne_for_current();\n'
         '\tbool is_allowed = is_manager() || ksu_is_allow_uid_for_current(current_uid().val);\n'
         '\treturn is_allowed;\n}\n')
    s = s.replace(a, n, 1)
    wr(p, s)
assert 'track_throne_for_current();' in rd(p)
print('   perm.c: allowed_for_su() lazy lookup added')

# ---------------------------------------------------------------------------
# 5. hook/setuid_hook.c : identify the manager on setresuid (the real fix)
# ---------------------------------------------------------------------------
p = root + '/hook/setuid_hook.c'
s = rd(p)
if '#include "manager/throne_tracker.h"' not in s:
    inc = '#include "manager/manager_identity.h"\n'
    assert inc in s, 'setuid_hook.c include anchor missing'
    s = s.replace(inc, inc + '#include "manager/throne_tracker.h"\n', 1)

old = ('    pr_info("handle_setresuid from %d to %d\\n", old_uid, new_uid);\n'
       '\n'
       '    if (unlikely(is_uid_manager(new_uid))) {')
if 'track_throne_for_uid(new_uid);' not in s:
    assert old in s, 'setuid_hook.c setresuid anchor missing'
    new = ('    pr_info("handle_setresuid from %d to %d\\n", old_uid, new_uid);\n'
           '\n'
           '    /* cannon: cold boot leaves ksu_manager_appid unset. Identify the\n'
           '     * manager from the uid being assumed so its process gets seccomp\n'
           '     * disabled + the ksu driver fd installed before it calls get_info(). */\n'
           '    if (!ksu_is_manager_appid_valid())\n'
           '        track_throne_for_uid(new_uid);\n'
           '\n'
           '    if (unlikely(is_uid_manager(new_uid))) {')
    s = s.replace(old, new, 1)
wr(p, s)
assert 'track_throne_for_uid(new_uid);' in rd(p)
print('   setuid_hook.c: setresuid manager lookup added')
print('   ksu manager lazy lookup patch applied')
