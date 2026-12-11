@echo off
rem Starts Holodeck for Looking Glass without opening the browser (a slideshow left on the Go resumes there).
rem The control page's link is printed below; copy it into a browser when you want it. Keep this window open.
title Holodeck for Looking Glass
call "%~dp0src\holo-app.cmd" --no-browser %*
if errorlevel 1 pause
