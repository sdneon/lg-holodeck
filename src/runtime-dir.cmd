@echo off
rem Sets PDM_ROOT (the app folder, above src\) and PDM_RT (the runtime folder: "runtime" in config.json, else runtime\).
for %%I in ("%~dp0..") do set "PDM_ROOT=%%~fI\"
set "PDM_RT=%PDM_ROOT%runtime"
if not exist "%PDM_ROOT%config.json" exit /b 0
for /f "usebackq delims=" %%R in (`powershell -NoProfile -NonInteractive -Command "$c = Get-Content -Raw -LiteralPath '%PDM_ROOT%config.json' | ConvertFrom-Json; if ($c.runtime) { $r = [Environment]::ExpandEnvironmentVariables($c.runtime); if (-not [IO.Path]::IsPathRooted($r)) { $r = Join-Path '%PDM_ROOT%' $r }; [IO.Path]::GetFullPath($r) }"`) do set "PDM_RT=%%R"
exit /b 0
