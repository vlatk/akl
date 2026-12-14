@echo off
setlocal
cd /d "%~dp0"
if exist "runtime\python.exe" (
  "runtime\python.exe" -E -s -m karaoke %*
) else if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -m karaoke %*
) else (
  py -3 -m karaoke %*
)
if errorlevel 1 pause
