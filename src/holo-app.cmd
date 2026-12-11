@echo off
rem Holodeck for Looking Glass: the local app for the Looking Glass Go and Portrait (http://127.0.0.1:7460).
rem Portable: runtime folder from config.json (default runtime\ in the app folder); set PDM_FFMPEG to use another ffmpeg.exe.
setlocal
set "PDM=%~dp0"
call "%PDM%runtime-dir.cmd"
if not exist "%PDM_RT%\python\python.exe" (echo Python not found in "%PDM_RT%\python" - run setup.bat, or check "runtime" in config.json & exit /b 1)
if not defined PDM_FFMPEG if exist "%PDM_RT%\ffmpeg\ffmpeg.exe" set "PDM_FFMPEG=%PDM_RT%\ffmpeg\ffmpeg.exe"
set "HF_HUB_OFFLINE=1"
set "TRANSFORMERS_OFFLINE=1"
"%PDM_RT%\python\python.exe" -I "%PDM%app.py" %*
exit /b %ERRORLEVEL%
