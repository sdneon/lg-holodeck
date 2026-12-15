@echo off
rem Installs the graphics card option (DirectML, any DirectX 12 card): ~30 MB download once, then the models'
rem graphics-card copies. Close Holodeck first. Installing doesn't turn it on: Holodeck -> Settings does.
rem Everything goes into runtime\extras\directml and models\. --from FOLDER uses wheels from FOLDER.
setlocal
set "PDM=%~dp0..\src\"
call "%PDM%runtime-dir.cmd"
if not exist "%PDM_RT%\python\python.exe" (echo Python not found in "%PDM_RT%\python" - run setup.bat, or check "runtime" in config.json & exit /b 1)
"%PDM_RT%\python\python.exe" -I "%PDM%gpu_setup.py" %*
set RC=%ERRORLEVEL%
pause
exit /b %RC%
