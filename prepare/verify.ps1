# Run on the closed-network server, from inside the TalTech-Assistant folder:
#   powershell -ExecutionPolicy Bypass -File prepare\verify.ps1
# Re-checks every file against MANIFEST-SHA256.txt (and models\SHA256.txt if present).

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$bad = 0
foreach ($list in @("MANIFEST-SHA256.txt", "models\SHA256.txt")) {
    if (-not (Test-Path $list)) { continue }
    $base = Split-Path -Parent (Resolve-Path $list)
    foreach ($line in Get-Content $list) {
        if ($line -notmatch "^([0-9a-fA-F]{64})\s+\*?(.+)$") { continue }
        $want = $matches[1].ToUpper(); $file = Join-Path $base $matches[2].Trim()
        if (-not (Test-Path $file)) { Write-Host "MISSING  $file" -ForegroundColor Red; $bad++; continue }
        $got = (Get-FileHash $file -Algorithm SHA256).Hash
        if ($got -ne $want) { Write-Host "CHANGED  $file" -ForegroundColor Red; $bad++ }
    }
}
foreach ($need in @("bin\llama\llama-server.exe", "python\python.exe",
                    "models\dicta-1.7b-q8_0.gguf", "models\bge-m3-f16.gguf")) {
    if (-not (Test-Path $need)) { Write-Host "MISSING  $need" -ForegroundColor Red; $bad++ }
}
if ($bad -eq 0) { Write-Host "OK - all files present and unchanged." -ForegroundColor Green }
else { Write-Host "$bad problem(s) found." -ForegroundColor Red; exit 1 }
