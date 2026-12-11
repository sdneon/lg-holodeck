@echo off
rem Starts Holodeck for Looking Glass (http://127.0.0.1:7460) incl. the Go viewer; keep this window open while using it.
title Holodeck for Looking Glass
call "%~dp0src\holo-app.cmd" %*
if errorlevel 1 pause
