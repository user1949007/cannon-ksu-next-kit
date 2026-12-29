#!/usr/bin/env python3
"""cannon: persist allowlist synchronously.

Why
---
Upstream ksu_persistent_allow_list() defers the write to init's task_work
(task_work_add(init_task, cb, TWA_RESUME)). init only services task_work
when it next returns to userspace, which on this device can take 30+
seconds (seen in dmesg: grant at 158s, "save allow list" at 191s).
The grant is already live in memory, so if the user taps the manager's
Reboot right after granting, the file has not been written yet and the
allowlist is empty after reboot.

Fix
---
Write directly in the caller context: all callers (do_set_app_profile
ioctl, ksu_prune_allowlist from track_throne, ksu_load_allow_list
migration) run in process context and already use override_creds, so a
synchronous filp_open/write is safe. The ioctl returns only after the
file is on disk.
"""
import sys

root = sys.argv[1].rstrip('/') if len(sys.argv) > 1 else 'drivers/kernelsu'
p = root + '/policy/allowlist.c'
s = open(p, encoding='utf-8', errors='surrogateescape').read()

if 'cannon: sync persist' not in s:
    old = (
        'void ksu_persistent_allow_list()\n'
        '{\n'
        '\tstruct task_struct *tsk;\n'
        '\n'
        '\trcu_read_lock();\n'
        '\ttsk = get_pid_task(find_vpid(1), PIDTYPE_PID);\n'
        '\tif (!tsk) {\n'
        '\t\trcu_read_unlock();\n'
        '\t\tpr_err("save_allow_list find init task err\\n");\n'
        '\t\treturn;\n'
        '\t}\n'
        '\trcu_read_unlock();\n'
        '\n'
        '\tstruct callback_head *cb =\n'
        '\t\tkzalloc(sizeof(struct callback_head), GFP_KERNEL);\n'
        '\tif (!cb) {\n'
        '\t\tpr_err("save_allow_list alloc cb err\\b");\n'
        '\t\tgoto put_task;\n'
        '\t}\n'
        '\tcb->func = do_persistent_allow_list;\n'
        '\tif (task_work_add(tsk, cb, TWA_RESUME)) {\n'
        '\t\tkfree(cb);\n'
        '\t\tpr_warn("save_allow_list add task_work failed\\n");\n'
        '\t}\n'
        '\n'
        'put_task:\n'
        '\tput_task_struct(tsk);\n'
        '}'
    )
    new = (
        '/* cannon: sync persist -- upstream defers this write to init task_work,\n'
        ' * which can land 30s+ after the grant; a reboot in that window drops\n'
        ' * the allowlist. All callers are process context, so write it here. */\n'
        'void ksu_persistent_allow_list()\n'
        '{\n'
        '\tdo_persistent_allow_list(NULL);\n'
        '}'
    )
    assert old in s, 'allowlist.c: ksu_persistent_allow_list anchor missing'
    s = s.replace(old, new, 1)
    with open(p, 'w', encoding='utf-8', errors='surrogateescape', newline='') as f:
        f.write(s)

s2 = open(p, encoding='utf-8', errors='surrogateescape').read()
assert 'cannon: sync persist' in s2, 'allowlist.c: sync persist missing after patch'
assert 'task_work_add(tsk, cb, TWA_RESUME)' not in s2, 'allowlist.c: task_work path still present'
assert 'do_persistent_allow_list(NULL);' in s2, 'allowlist.c: sync call missing'
print('   allowlist.c: ksu_persistent_allow_list is synchronous now')
