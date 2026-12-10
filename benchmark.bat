@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Speed test: start.bat must be running first. Results go to data\benchmark_*_summary.txt
python\python.exe test\benchmark.py
pause
