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

chcp 65001 >nul
cd /d "%~dp0"
title NetOps Console Launcher

where powershell >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PowerShell was not found on this system.
    echo         Windows 10/11 normally includes PowerShell 5.1.
    echo.
    pause
    exit /b 1
)

powershell -NoLogo -NoProfile -ExecutionPolicy Bypass -File "scripts\start_console.ps1" %*
if errorlevel 1 (
    echo.
    pause
    exit /b 1
)
exit /b 0
