@echo off
rem First-time setup: downloads a portable Python, its packages and the depth model into this folder.
rem Nothing is installed system-wide. Re-run any time; finished steps are skipped.
title Holodeck for Looking Glass - setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0src\setup.ps1" %*
echo.
pause
