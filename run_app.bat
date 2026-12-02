@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Restarts only the assistant (app\server.py). Use during development:
rem the two model windows from start.bat keep running, so a restart takes seconds.
python\python.exe app\server.py
pause
