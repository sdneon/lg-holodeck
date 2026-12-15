@echo off
rem Picks the depth model that suits this PC (speed test, no photos read) and saves it in config.json.
rem Run once on a new PC, with Holodeck closed (and again after tools\gpu-setup.bat or turning the graphics card on/off). Options: --budget SECONDS, --dry-run (see src\autotune.py).
title Holodeck - autotune
setlocal
set "PDM=%~dp0src\"
call "%PDM%runtime-dir.cmd"
if not exist "%PDM_RT%\python\python.exe" (echo Python not found in "%PDM_RT%\python" - run setup.bat, or check "runtime" in config.json & pause & exit /b 1)
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
"%PDM_RT%\python\python.exe" -I "%PDM%autotune.py" %*
echo.
pause
