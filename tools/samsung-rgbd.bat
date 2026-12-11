@echo off
rem Samsung Portrait / Live Focus photos -> Looking Glass RGB-D files (photo | depth, near = white), offline.
rem   samsung-rgbd.bat photo.jpg | FOLDER | "C:\Photos\*.jpg"  [--sharp] [--out DIR] [--depth-only] [--force]
rem Drag photos or a folder onto this file to convert them next to the originals.
setlocal
set "PDM=%~dp0..\src\"
call "%PDM%runtime-dir.cmd"
if not exist "%PDM_RT%\python\python.exe" (echo Python not found in "%PDM_RT%\python" - run setup.bat, or check "runtime" in config.json & pause & exit /b 1)
if "%~1"=="" (
  "%PDM_RT%\python\python.exe" -I "%PDM%samsung_rgbd.py" --help
  pause
  exit /b 0
)
"%PDM_RT%\python\python.exe" -I "%PDM%samsung_rgbd.py" %*
set "RC=%ERRORLEVEL%"
rem keep the window open when started by drag-and-drop from Explorer
echo %CMDCMDLINE% | find /i "%~0" >nul && pause
exit /b %RC%
