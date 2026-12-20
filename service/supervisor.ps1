# Keeps the assistant running without anyone logged in: starts the two model servers and the
# assistant, and starts again whichever one stops. Run by the scheduled task from install.ps1.
# Settings (threads, models) are read from start.bat, so there is one place to change them.

$ErrorActionPreference = 'Continue'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Logs = Join-Path $Root 'logs'
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$env:PYTHONUTF8 = '1'          # Hebrew output to a log file, not to a console
$env:PYTHONIOENCODING = 'utf-8'

function Log($msg) {
    $line = "{0}  {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $msg
    Add-Content -Path (Join-Path $Logs 'supervisor.log') -Value $line -Encoding UTF8
}

function Setting($name, $default) {
    $m = Select-String -Path (Join-Path $Root 'start.bat') -Pattern "^set $name=(.+)$" | Select-Object -First 1
    if ($m) { return $m.Matches[0].Groups[1].Value.Trim() } else { return $default }
}

$chatThreads  = Setting 'CHAT_THREADS' '6'
$embedThreads = Setting 'EMBED_THREADS' '2'
$chatModel    = Setting 'CHAT_MODEL' 'models\dicta-1.7b-q8_0.gguf'
$embedModel   = Setting 'EMBED_MODEL' 'models\bge-m3-f16.gguf'
$llama  = Join-Path $Root 'bin\llama\llama-server.exe'
$python = Join-Path $Root 'python\python.exe'

$parts = @(
    @{ Name = 'chat';  Exe = $llama;  Args = "-m `"$chatModel`" --host 127.0.0.1 --port 8080 -t $chatThreads -c 8192 --jinja" },
    @{ Name = 'embed'; Exe = $llama;  Args = "-m `"$embedModel`" --host 127.0.0.1 --port 8081 -t $embedThreads --embeddings --pooling cls -c 8192" },
    @{ Name = 'app';   Exe = $python; Args = 'app\server.py' }
)

function Start-Part($p) {
    $out = Join-Path $Logs "$($p.Name).log"
    $err = Join-Path $Logs "$($p.Name).err.log"
    foreach ($f in @($out, $err)) {   # keep logs small: one old copy, then start over
        if ((Test-Path $f) -and (Get-Item $f).Length -gt 20MB) { Move-Item -Force $f "$f.old" }
    }
    $p.Proc = Start-Process -FilePath $p.Exe -ArgumentList $p.Args -WorkingDirectory $Root `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $p.Proc.Handle   # keeps the exit code readable after the process ends
    Log "started $($p.Name) (pid $($p.Proc.Id))"
}

foreach ($f in @($llama, $python, (Join-Path $Root $chatModel), (Join-Path $Root $embedModel))) {
    if (-not (Test-Path -LiteralPath $f)) { Log "missing $f - stopping"; exit 1 }
}

Log '----- supervisor started -----'
foreach ($p in $parts) { Start-Part $p }

$restarts = @{}
while ($true) {
    Start-Sleep -Seconds 15
    foreach ($p in $parts) {
        if ($p.Proc.HasExited) {
            Log "$($p.Name) stopped (exit code $($p.Proc.ExitCode)) - starting it again"
            $restarts[$p.Name] = 1 + [int]$restarts[$p.Name]
            if ($restarts[$p.Name] -gt 20) { Log "$($p.Name) keeps stopping - see logs\$($p.Name).err.log"; Start-Sleep -Seconds 300 }
            Start-Part $p
        }
    }
}
