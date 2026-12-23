@echo off
rem Builds a small update package (no models) next to this folder. See README, "updating the code".
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File prepare\make_update.ps1
pause
