@echo off
setlocal
cd /d "%~dp0"
if not exist "desktop\AKL.exe" (
  powershell.exe -NoProfile -File "%~dp0desktop\Build-Desktop.ps1"
  if errorlevel 1 (
    pause
    exit /b 1
  )
)
start "" "%~dp0desktop\AKL.exe"
