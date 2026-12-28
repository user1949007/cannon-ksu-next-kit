#!/usr/bin/env python3
"""Regenerate the KSU-Next (v3.4.0-legacy) manual-hook patch against the
official cannon 4.14.141 source (MiCode/Xiaomi_Kernel_OpenSource, branch
cannon-q-oss).

Usage: python3 make_hooks_patch.py <ref_dir> <out.patch>
"""
import os
import subprocess
import sys
import tempfile

REF = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), 'ref')
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), 'cannon-4.14.141-manual-hooks.patch')

FILES = [
    'drivers/input/input.c',
    'fs/exec.c',
    'fs/open.c',
    'fs/read_write.c',
    'fs/stat.c',
    'kernel/reboot.c',
]

EXEC_HOOK = '''\t#ifdef CONFIG_KSU
\tif (unlikely(ksu_execveat_hook))
\t\tksu_handle_execveat(&fd, &filename, &argv, &envp, &flags);
\telse
\t\tksu_handle_execveat_sucompat(&fd, &filename, &argv, &envp, &flags);
\t#endif
'''

INPUT_HOOK = '''\t#ifdef CONFIG_KSU
\tif (unlikely(ksu_input_hook))
\t\tksu_handle_input_handle_event(&type, &code, &value);
\t#endif
'''

EDITS = {
    'drivers/input/input.c': [
        ('static void input_handle_event(struct input_dev *dev,\n',
         '#ifdef CONFIG_KSU\n'
         'extern bool ksu_input_hook __read_mostly;\n'
         'extern int ksu_handle_input_handle_event(unsigned int *type, unsigned int *code, int *value);\n'
         '#endif\n'
         'static void input_handle_event(struct input_dev *dev,\n'),
        ('\tint disposition = input_get_disposition(dev, type, code, &value);\n',
         '\tint disposition = input_get_disposition(dev, type, code, &value);\n' + INPUT_HOOK),
    ],
    'fs/exec.c': [
        ('/*\n * sys_execve() executes a new program.\n */\nstatic int do_execveat_common(',
         '/*\n * sys_execve() executes a new program.\n */\n'
         '#ifdef CONFIG_KSU\n'
         'extern bool ksu_execveat_hook __read_mostly;\n'
         'extern int ksu_handle_execveat(int *fd, struct filename **filename_ptr, void *argv,\n'
         '\t\t\tvoid *envp, int *flags);\n'
         'extern int ksu_handle_execveat_sucompat(int *fd, struct filename **filename_ptr,\n'
         '\t\t\t\t void *argv, void *envp, int *flags);\n'
         '#endif\n'
         'static int do_execveat_common('),
        ('\t\t\t      int flags)\n{\n\tchar *pathbuf = NULL;\n',
         '\t\t\t      int flags)\n{\n' + EXEC_HOOK + '\tchar *pathbuf = NULL;\n'),
    ],
    'fs/open.c': [
        ('SYSCALL_DEFINE3(faccessat, int, dfd, const char __user *, filename, int, mode)\n',
         '#ifdef CONFIG_KSU\n'
         'extern int ksu_handle_faccessat(int *dfd, const char __user **filename_user, int *mode,\n'
         '\t\t\t int *flags);\n'
         '#endif\n'
         'SYSCALL_DEFINE3(faccessat, int, dfd, const char __user *, filename, int, mode)\n'),
        ('\tunsigned int lookup_flags = LOOKUP_FOLLOW;\n\n\tif (mode & ~S_IRWXO)',
         '\tunsigned int lookup_flags = LOOKUP_FOLLOW;\n'
         '\t#ifdef CONFIG_KSU\n'
         '\tksu_handle_faccessat(&dfd, &filename, &mode, NULL);\n'
         '\t#endif\n\n\tif (mode & ~S_IRWXO)'),
    ],
    'fs/read_write.c': [
        ('ssize_t vfs_read(struct file *file, char __user *buf, size_t count, loff_t *pos)\n{\n\tssize_t ret;\n',
         '#ifdef CONFIG_KSU\n'
         'extern bool ksu_vfs_read_hook __read_mostly;\n'
         'extern int ksu_handle_vfs_read(struct file **file_ptr, char __user **buf_ptr,\n'
         '\t\t\tsize_t *count_ptr, loff_t **pos);\n'
         '#endif\n'
         'ssize_t vfs_read(struct file *file, char __user *buf, size_t count, loff_t *pos)\n{\n\tssize_t ret;\n'
         '\t#ifdef CONFIG_KSU\n'
         '\tif (unlikely(ksu_vfs_read_hook))\n'
         '\t\tksu_handle_vfs_read(&file, &buf, &count, &pos);\n'
         '\t#endif\n'),
    ],
    'fs/stat.c': [
        ('int vfs_statx(int dfd, const char __user *filename, int flags,\n\t      struct kstat *stat, u32 request_mask)\n{\n\tstruct path path;\n\tint error = -EINVAL;\n\tunsigned int lookup_flags = LOOKUP_FOLLOW | LOOKUP_AUTOMOUNT;\n',
         '#ifdef CONFIG_KSU\n'
         'extern int ksu_handle_stat(int *dfd, const char __user **filename_user, int *flags);\n'
         '#endif\n'
         'int vfs_statx(int dfd, const char __user *filename, int flags,\n\t      struct kstat *stat, u32 request_mask)\n{\n\tstruct path path;\n\tint error = -EINVAL;\n\tunsigned int lookup_flags = LOOKUP_FOLLOW | LOOKUP_AUTOMOUNT;\n'
         '\t#ifdef CONFIG_KSU\n'
         '\tksu_handle_stat(&dfd, &filename, &flags);\n'
         '\t#endif\n'),
    ],
    'kernel/reboot.c': [
        ('SYSCALL_DEFINE4(reboot, int, magic1, int, magic2, unsigned int, cmd,\n',
         '#ifdef CONFIG_KSU\n'
         'extern int ksu_handle_sys_reboot(int magic1, int magic2, unsigned int cmd,\n'
         '\t\t\t\t void __user **arg);\n'
         '#endif\n'
         'SYSCALL_DEFINE4(reboot, int, magic1, int, magic2, unsigned int, cmd,\n'),
        ('\tchar buffer[256];\n\tint ret = 0;\n',
         '\tchar buffer[256];\n\tint ret = 0;\n'
         '\t#ifdef CONFIG_KSU\n'
         '\tksu_handle_sys_reboot(magic1, magic2, cmd, &arg);\n'
         '\t#endif\n'),
    ],
}


def main():
    tmp = tempfile.mkdtemp(prefix='ksu_hooks_')
    chunks = []
    for path in FILES:
        src = open(os.path.join(REF, path), 'r', encoding='utf-8', errors='surrogateescape').read()
        new = src
        for old, rep in EDITS[path]:
            if old not in new:
                raise SystemExit('anchor not found in %s:\n%r' % (path, old[:120]))
            new = new.replace(old, rep, 1)
        a = os.path.join(tmp, 'a', path)
        b = os.path.join(tmp, 'b', path)
        for f in (a, b):
            os.makedirs(os.path.dirname(f), exist_ok=True)
        open(a, 'w', encoding='utf-8', errors='surrogateescape').write(src)
        open(b, 'w', encoding='utf-8', errors='surrogateescape').write(new)
        r = subprocess.run(['diff', '-u', '--label', 'a/' + path, '--label', 'b/' + path, a, b],
                           capture_output=True, text=True)
        if r.returncode != 1:
            raise SystemExit('diff failed for %s: %s' % (path, r.stderr))
        chunks.append(r.stdout)
    open(OUT, 'w', encoding='utf-8').write(''.join(chunks))
    print('wrote %s (%d bytes, %d files)' % (OUT, os.path.getsize(OUT), len(FILES)))


if __name__ == '__main__':
    main()
