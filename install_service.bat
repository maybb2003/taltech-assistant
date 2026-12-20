@echo off
rem Makes the assistant start with Windows and keep running (see README, "running permanently").
rem Right-click -> Run as administrator.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File service\install.ps1
pause
