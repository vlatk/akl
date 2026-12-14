@echo off
setlocal
cd /d "%~dp0"
py -3 -m tools.build_portable %*
set "RRM_BUILD_RESULT=%ERRORLEVEL%"
pause
exit /b %RRM_BUILD_RESULT%
