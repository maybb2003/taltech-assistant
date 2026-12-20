@echo off
rem Stops the permanently running assistant and removes it from Windows startup.
rem Right-click -> Run as administrator.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File service\uninstall.ps1
pause
