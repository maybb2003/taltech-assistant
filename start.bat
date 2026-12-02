@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem ===== Settings =====
rem Cores for the language model and for search. Leave cores free for the TalTech system itself.
set CHAT_THREADS=6
set EMBED_THREADS=2
set CHAT_MODEL=models\dicta-1.7b-q8_0.gguf
set EMBED_MODEL=models\bge-m3-f16.gguf
rem ====================

if not exist "bin\llama\llama-server.exe" (echo Missing bin\llama\llama-server.exe & pause & exit /b 1)
if not exist "%CHAT_MODEL%" (echo Missing %CHAT_MODEL% & pause & exit /b 1)
if not exist "%EMBED_MODEL%" (echo Missing %EMBED_MODEL% & pause & exit /b 1)
if not exist "python\python.exe" (echo Missing python\python.exe & pause & exit /b 1)

echo Starting the language model (port 8080)...
start "TalTech-Chat" /min bin\llama\llama-server.exe -m "%CHAT_MODEL%" --host 127.0.0.1 --port 8080 -t %CHAT_THREADS% -c 8192 --jinja

echo Starting the search model (port 8081)...
start "TalTech-Embed" /min bin\llama\llama-server.exe -m "%EMBED_MODEL%" --host 127.0.0.1 --port 8081 -t %EMBED_THREADS% --embeddings --pooling cls -c 8192

echo Starting the assistant (port 8000)...
python\python.exe app\server.py
pause
