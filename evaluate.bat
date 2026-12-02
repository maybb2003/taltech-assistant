@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Runs the test questions from data\kb.xlsx and recommends a threshold.
rem Needs the search model running: run start.bat first (in another window).
python\python.exe app\evaluate.py
pause
