@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\python.exe" (
  echo Run Setup-Working-Folder.cmd first.
  pause
  exit /b 1
)
"runtime\python.exe" -E -s -m tools.setup_nvidia
set "RRM_SETUP_RESULT=%ERRORLEVEL%"
pause
exit /b %RRM_SETUP_RESULT%
