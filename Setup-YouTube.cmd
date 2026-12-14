@echo off
setlocal
cd /d "%~dp0"
py -3 -m tools.setup_youtube
pause
