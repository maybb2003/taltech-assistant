# Installs the assistant as a scheduled task that starts with Windows (no one needs to be logged in),
# opens port 8000 in the Windows firewall, and starts it now.
# Run once, as administrator:  powershell -ExecutionPolicy Bypass -File service\install.ps1
param([switch]$NoFirewall)

$TaskName = 'TalTech-Assistant'
$Root = Split-Path -Parent $PSScriptRoot

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Write-Host 'Run as administrator: right-click PowerShell -> Run as administrator' -ForegroundColor Red; exit 1 }

# Stop anything started by hand with start.bat, so the ports are free
Get-Process llama-server, python -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -like "$Root*" } | Stop-Process -Force -ErrorAction SilentlyContinue

$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Root\service\supervisor.ps1`"" `
    -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal `
    -Settings $settings -Force | Out-Null
Write-Host "Scheduled task registered: $TaskName (starts with Windows)" -ForegroundColor Green

if (-not $NoFirewall) {
    if (-not (Get-NetFirewallRule -DisplayName 'TalTech-Assistant 8000' -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName 'TalTech-Assistant 8000' -Direction Inbound -Protocol TCP `
            -LocalPort 8000 -Action Allow | Out-Null
    }
    Write-Host 'Port 8000 is open in the Windows firewall' -ForegroundColor Green
}

Start-ScheduledTask -TaskName $TaskName
Write-Host 'Starting... (the first start takes a minute or two)'
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 5
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 'http://127.0.0.1:8000/api/health'
        if ($r.StatusCode -eq 200) { Write-Host 'The assistant is running: http://localhost:8000' -ForegroundColor Green; exit 0 }
    } catch {}
}
Write-Host "No answer after 5 minutes. Check the files in $Root\logs" -ForegroundColor Yellow
