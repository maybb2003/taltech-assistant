@echo off
rem Restarts the permanently running assistant, e.g. after changing data\kb.xlsx or app\config.json.
rem Right-click -> Run as administrator.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File service\restart.ps1
pause
