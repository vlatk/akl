@echo off
setlocal
cd /d "%~dp0"
py -3 -m tools.setup_workspace
set "RRM_SETUP_RESULT=%ERRORLEVEL%"
pause
exit /b %RRM_SETUP_RESULT%
