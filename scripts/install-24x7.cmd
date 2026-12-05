@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-24x7.ps1"
echo.
echo Exit code: %ERRORLEVEL%
echo Log: D:\git008\apps\triallens\logs\install-24x7.log
pause
