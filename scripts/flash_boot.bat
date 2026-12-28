@echo off
rem ---------------------------------------------------------------
rem  cannon (Redmi Note 9 5G / M2007J22C) boot flasher
rem  flashes KernelSU-Next boot + disabled vbmeta in fastboot mode
rem ---------------------------------------------------------------
setlocal enabledelayedexpansion
set DIST=%~dp0

where fastboot >nul 2>nul
if errorlevel 1 (
  set FB="%LOCALAPPDATA%\Android\Sdk\platform-tools\fastboot.exe"
) else (
  set FB=fastboot
)

echo [1/5] fastboot devices
%FB% devices
echo [2/5] bootloader unlock state (expect: unlocked)
%FB% getvar unlocked 2>&1 | findstr /i "unlocked"
echo [3/5] flash boot
%FB% flash boot "%DIST%boot_ksu_next_v3.4.2_cannon.img"
if errorlevel 1 (
  echo BOOT FLASH FAILED
  pause
  exit /b 1
)
echo [4/5] flash vbmeta (verification disabled)
%FB% flash vbmeta "%DIST%vbmeta_disabled.img"
echo [5/5] reboot
%FB% reboot
echo DONE. After boot, install KernelSU_Next_v3.4.2_33355-release.apk and check "Installed".
pause
