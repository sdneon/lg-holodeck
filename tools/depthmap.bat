@echo off
rem Depth maps from the command line (see src\depthmap.py --help): depthmap.bat photo.jpg [more...] [--out DIR]
rem --download NAME fetches a model into models\ (the only online step). Nothing global is used or changed.
setlocal
set "PDM=%~dp0..\src\"
call "%PDM%runtime-dir.cmd"
if not exist "%PDM_RT%\python\python.exe" (echo Python not found in "%PDM_RT%\python" - run setup.bat, or check "runtime" in config.json & exit /b 1)
"%PDM_RT%\python\python.exe" -I "%PDM%depthmap.py" %*
exit /b %ERRORLEVEL%
