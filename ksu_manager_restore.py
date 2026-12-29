#!/usr/bin/env python3
"""Restore the KernelSU-Next manager identity on every boot (legacy manual-hook).

Problem
-------
On the legacy (non-GKI) driver, ksu_manager_appid starts every boot as
KSU_INVALID_APPID and is only discovered when /data/system/packages.list
is written after boot:

  * pkg_observer (fsnotify on /data/system for packages.list)
  * ksu_inode_rename LSM hook (packages.list rename, only when
    ksu_boot_completed is already true)

on_boot_completed() only calls track_throne(true) (prune-only, never
searches for the manager). On a plain reboot where no package is installed
or removed, both events may never fire -> ksu_manager_appid stays invalid ->
is_manager() is false for the manager app -> allowed_for_su() denies
KSU_IOCTL_GRANT_ROOT -> the manager loses its root shell and the
Superuser / Module pages on every reboot until some package changes.
(Same symptom class as KernelSU-Next issue #1133.)

Fix
---
1. on_post_fs_data(): track_throne(false) - the previous boot's
   packages.list is already on disk, so the manager apk can be located and
   crowned as soon as /data is usable (prune is skipped because
   ksu_boot_completed is still false).
2. on_boot_completed(): track_throne(false) instead of track_throne(true) -
   always (re)scan at boot completion instead of prune-only.

Idempotent; run after ksu_susfs_glue.py (which edits the same file).
"""
import sys

root = sys.argv[1].rstrip('/') if len(sys.argv) > 1 else 'drivers/kernelsu'
p = root + '/runtime/boot_event.c'
s = open(p, encoding='utf-8', errors='surrogateescape').read()

TAG = '/* cannon: restore manager identity at boot */'

# 1) post-fs-data: scan for the manager right after /data is ready
if ('track_throne(false); ' + TAG) not in s:
    anchor = '\tksu_selinux_hide_handle_post_fs_data();\n'
    assert s.count(anchor) == 1, 'boot_event.c post_fs_data anchor missing/duplicated'
    s = s.replace(anchor, anchor + '\ttrack_throne(false); ' + TAG + '\n', 1)

# 2) boot completed: search, don't just prune
if 'track_throne(true);' in s:
    old = '    track_throne(true);'
    assert old in s, 'boot_event.c track_throne(true) line missing'
    s = s.replace(old, '    track_throne(false); ' + TAG, 1)

open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='').write(s)

# verify
c_post = s.count('track_throne(false); ' + TAG)
assert c_post == 2, 'expected 2 patched track_throne(false) call sites, got %d' % c_post
assert 'track_throne(true);' not in s, 'track_throne(true) still present'
print('   ksu manager identity restore patched (%d call sites)' % c_post)
