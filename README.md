# cannon (Redmi Note 9 5G / M2007J22C) KernelSU-Next 内核打包套件

目标：把 **KernelSU-Next 驱动 v3.4.0-legacy（4.14 非 GKI，manual hook）** 编进
官方 MIUI 12 的 `4.14.141-g602b429` 内核，用原厂 `boot.img` 的 header/ramdisk/dtb
重新打包出可直接 `fastboot flash boot` 的镜像。

- 内核源码：`MiCode/Xiaomi_Kernel_OpenSource` 分支 `cannon-q-oss`（版本 4.14.141，已核对）
- KSU 驱动：`KernelSU-Next` 标签 `v3.4.0-legacy`，编译时 `KSU_VERSION_OVERRIDE=33355`
- 管理器 / ksud：v3.4.2（33355），API 与驱动对齐
- 编译工具链：Android clang 9.0.3（AOSP `clang-r353983c`，与原厂内核同款编译器）+ `aarch64-linux-gnu-` binutils
- 已关闭 `CONFIG_LTO_CLANG` / `CONFIG_CFI_CLANG`（换成 GNU ld 汇编链接，避免 LTO 插件依赖；不影响开机）
- `LOCALVERSION=-g602b429`，`KBUILD_BUILD_USER/HOST` 伪造成原厂值，`uname -r` 仍是 `4.14.141-g602b429`，`/vendor/lib/modules` 里的厂商模块 vermagic 对得上

## 目录

```
build.sh                               一键编译 + 打包（Linux）
repack_boot.py                         boot.img v2 解包/重打包（含 AVB 哈希重算）
cannon-4.14.141-manual-hooks.patch     6 个文件的手动钩子补丁（对 4.14.141 原文件 dry-run 通过）
bootbase/                              原厂 boot.img 拆出的 header/ramdisk/dtb/vbmeta/footer（938K）
prebuilt/                              KernelSU-Next 管理器 APK（随 Release 一起发布）
scripts/flash_boot.bat|.sh             fastboot 刷机脚本（随 Release 一起发布）
.github/workflows/build-kernel.yml     GitHub Actions 云编译 workflow（编译完自动发 Release 供公开下载）
```

## 怎么跑（选一种）

### A. GitHub Actions（不用装 Linux，推荐）

1. 把本目录**所有文件**推到仓库（含 `bootbase/`、`.github/`、`prebuilt/`、`scripts/`）
2. push 到 `main` 或在 Actions 里点 `build-cannon-ksu-next` → Run workflow
3. 约 15~25 分钟，跑完自动发布到 **GitHub Release**（滚动更新，仓库公开后任何人免登录可下）：
   - 发布页：<https://github.com/user1949007/cannon-ksu-next-kit/releases/tag/v3.4.2-cannon>
   - 固定直链：<https://github.com/user1949007/cannon-ksu-next-kit/releases/latest/download/boot_ksu_next_v3.4.2_cannon.img>
   - 每次构建会先删除同名 tag 的旧 release 再重建，重新上传全部附件：
     `boot_ksu_next_v3.4.2_cannon.img`、`vbmeta_disabled.img`、`SHA256SUMS`、
     `KernelSU_Next_v3.4.2_33355-release.apk`、`flash_boot.bat`、`flash_boot.sh`
4. 同时仍保留该次运行的 Artifacts（30 天过期），两边都能下
5. 编译若报错，`build-log` artifact 里有完整日志

### B. 本地 Linux（Ubuntu 20.04 / WSL Ubuntu 20.04 均可）

```bash
sudo apt install -y git make bc bison flex libssl-dev gcc g++ \
  gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu python3 wget
wget -q -O /tmp/clang.tgz "https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86/+archive/refs/heads/android10-release/clang-r353983c.tar.gz"
sudo mkdir -p /opt/clang && sudo tar xzf /tmp/clang.tgz -C /opt/clang
export PATH=/opt/clang/bin:$PATH CLANG_DIR=/opt/clang
bash build.sh
```

产物在 `dist/boot_ksu_next_v3.4.2_cannon.img`。

## 刷机

**前提：BL 必须已解锁。** 官方 MIUI 12 锁 BL + `verifiedbootstate=green` 状态下，
任何改过的 boot 都会被 AVB 拒绝（红字/无法开机），这不是镜像的问题。
解锁走「小米解锁工具（Mi Unlock）」，需要插 SIM、登录小米账号，会清数据。

```bash
adb reboot bootloader
fastboot getvar unlocked          # 必须是 yes
fastboot flash boot  boot_ksu_next_v3.4.2_cannon.img
fastboot reboot
```

刷完开机后：

```bash
adb install KernelSU_Next_v3.4.2_33355-release.apk
# 打开 KernelSU-Next：应显示「已安装 · 版本 33355」，提示授权即 root 生效
adb shell su -c id                # uid=0(root)
```

- 若开机后管理器显示「未安装」：看 `adb shell dmesg | grep -i kernelsu`，
  正常应有 `KernelSU-Next version: 33355`、`Hook mode: Manual`。
- 还原原厂：`fastboot flash boot <原厂boot.img>`（原文件在
  `D:/MTK/ROM-GF/cannon_images_V12.0.3.0.QJECNXM_20201118.0000.00_10.0_cn/images/boot.img`）。

## 说明与边界

- 这个镜像**只含 KernelSU-Next，不含 SUSFS 内核补丁**。SUSFS v2.4.0 的 4.14 补丁在 4.14.141 上
  有 `fs/namespace.c` / `fs/stat.c` / `fs/statfs.c` / `scripts/kallsyms.c` / `security/selinux/avc.c`
  多处需要手改，并且 KSU legacy 的 supercall 里没有 SUSFS 命令转发，得另写桥接，属于下一阶段。
  先把 root 跑通再上伪装。
- 本机（Windows）没有 Linux 交叉编译环境，镜像本身必须在上面 A 或 B 里跑出来；
  当前套件里的补丁、解包、重打包、AVB 摘要回算都已在本机实测/校验（重打包原厂内核可逐字节还原原厂 boot.img）。
- 首次编译若因 4.14.141 与 KSU legacy 的头文件差异报错，把 `build.log`（或 Actions 的 `build-log`）
  贴回来，按报错点补小改即可。
