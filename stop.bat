@echo off
rem Stops the two model servers that start.bat opened.
taskkill /FI "WINDOWTITLE eq TalTech-Chat*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq TalTech-Embed*" /T /F >nul 2>&1
echo Model servers stopped.
pause
