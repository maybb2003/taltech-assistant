# Stops the assistant and removes the scheduled task (and the firewall rule).
# Run as administrator:  powershell -ExecutionPolicy Bypass -File service\uninstall.ps1
$TaskName = 'TalTech-Assistant'
$Root = Split-Path -Parent $PSScriptRoot
Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
Get-Process llama-server, python -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
Remove-NetFirewallRule -DisplayName 'TalTech-Assistant 8000' -ErrorAction SilentlyContinue
Write-Host 'The assistant was stopped and the task removed.' -ForegroundColor Green
