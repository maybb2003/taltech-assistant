# Restarts the running assistant, e.g. after changing kb.xlsx or config.json.
# Run as administrator:  powershell -ExecutionPolicy Bypass -File service\restart.ps1
$TaskName = 'TalTech-Assistant'
$Root = Split-Path -Parent $PSScriptRoot
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Get-Process llama-server, python -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2
Start-ScheduledTask -TaskName $TaskName
Write-Host 'The assistant was restarted. Check: http://localhost:8000' -ForegroundColor Green
