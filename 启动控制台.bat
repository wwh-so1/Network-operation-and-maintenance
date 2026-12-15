@echo off
REM ============================================================
REM One-click launcher for the NetOps handbook console.
REM
REM The Chinese messages and all launch logic live in
REM scripts\start_console.ps1. This shell stays ASCII-only on
REM purpose: cmd.exe cannot reliably parse UTF-8 batch files
REM that contain Chinese text, which corrupts command lines.
REM
REM Usage:
REM   - Double-click: start on default port 8501
REM   - Command line: <this script> 8602
REM ============================================================

REM Switch console code page to UTF-8 so the Chinese messages
REM printed by start_console.ps1 are displayed correctly.
chcp 65001 >nul
REM Change to this script's own directory, so relative paths
REM (scripts\...) work no matter where it was launched from.
cd /d "%~dp0"
REM Set the command window title.
title NetOps Console Launcher

REM Check that PowerShell exists before calling it.
where powershell >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PowerShell was not found on this system.
    echo         Windows 10/11 normally includes PowerShell 5.1.
    echo.
    REM Keep the window open so the user can read the error.
    pause
    exit /b 1
)

REM Hand over to the PowerShell script which contains all real
REM logic (Python detection, venv, dependencies, launch).
REM   -NoLogo            hide the PowerShell banner
REM   -NoProfile         do not load user profile scripts
REM   -ExecutionPolicy Bypass  allow running the local .ps1
REM   %*                 forward the optional port argument
powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "scripts\start_console.ps1" %*
if errorlevel 1 (
    echo.
    REM Launch failed: pause so error output stays readable.
    pause
    exit /b 1
)
exit /b 0
