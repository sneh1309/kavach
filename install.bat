@echo off
REM ============================================================
REM  KAVACH one-click installer. Just double-click this file.
REM ============================================================
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\install.ps1"
pause
