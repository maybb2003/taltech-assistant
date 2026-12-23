# Run on a Windows machine WITH internet, from inside the TalTech-Assistant folder:
#   powershell -ExecutionPolicy Bypass -File prepare\download_tools.ps1
# Only rewrite the hash list (after git pull, or after adding files), no downloads:
#   powershell -ExecutionPolicy Bypass -File prepare\download_tools.ps1 -ManifestOnly
param([switch]$ManifestOnly)
# Downloads llama.cpp (CPU build) and portable Python into the bundle,
# then writes SHA256 hashes of everything so the files can be checked on the closed network.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

if (-not $ManifestOnly) {

# 1) llama.cpp - latest Windows CPU x64 release
# "latest" may point to a milestone release without binaries, so scan recent releases
# and take the newest one that actually has the Windows CPU zip.
Write-Host "Fetching llama.cpp release list..."
$rels = Invoke-RestMethod "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30" -Headers @{ "User-Agent" = "taltech" }
$rel = $null; $asset = $null
foreach ($r in $rels) {
    if ($r.draft) { continue }
    $a = $r.assets | Where-Object { $_.name -like "*win*cpu*x64*.zip" -and $_.name -notlike "*cudart*" } | Select-Object -First 1
    if ($a) { $rel = $r; $asset = $a; break }
}
if (-not $asset) {
    Write-Host "Could not find a Windows CPU zip. Windows assets seen in recent releases:" -ForegroundColor Yellow
    foreach ($r in ($rels | Select-Object -First 5)) {
        Write-Host "  $($r.tag_name) (prerelease=$($r.prerelease)):"
        $r.assets | Where-Object { $_.name -like "*win*" } | ForEach-Object { Write-Host "     $($_.name)" }
    }
    throw "No Windows CPU zip found - send the list above"
}
Write-Host "Found: $($asset.name) in $($rel.tag_name)"
Write-Host "Downloading $($asset.name) ($($rel.tag_name))..."
$zip = Join-Path $env:TEMP $asset.name
Invoke-WebRequest $asset.browser_download_url -OutFile $zip
New-Item -ItemType Directory -Force bin\llama | Out-Null
Expand-Archive $zip -DestinationPath bin\llama -Force
# some releases nest files in a subfolder - flatten so bin\llama\llama-server.exe exists
$srv = Get-ChildItem bin\llama -Recurse -Filter llama-server.exe | Select-Object -First 1
if (-not $srv) { throw "llama-server.exe not found after extract" }
if ($srv.DirectoryName -ne (Resolve-Path bin\llama).Path) {
    Get-ChildItem $srv.DirectoryName | Move-Item -Destination bin\llama -Force
}
Set-Content bin\llama\VERSION.txt $rel.tag_name

# 2) Portable Python 3.12 (embeddable)
$pyUrl = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip"
Write-Host "Downloading portable Python..."
$pyZip = Join-Path $env:TEMP "python-embed.zip"
Invoke-WebRequest $pyUrl -OutFile $pyZip
New-Item -ItemType Directory -Force python | Out-Null
Expand-Archive $pyZip -DestinationPath python -Force

# 2b) Microsoft Visual C++ runtime - llama.cpp Windows builds need it.
#     If the closed-network server doesn't have it, install prepare\vc_redist.x64.exe there (needs admin).
Write-Host "Downloading Visual C++ runtime installer..."
Invoke-WebRequest "https://aka.ms/vs/17/release/vc_redist.x64.exe" -OutFile prepare\vc_redist.x64.exe

}  # end of downloads

# 3) Hash manifest of the bundle. Skips git's own folder and files the assistant
#    writes while running (index, logs), which change by design.
Write-Host "Writing SHA256 manifest..."
#    Also skips what belongs to one installation (real knowledge base, local settings,
#    benchmark results) and update packages, so verify.ps1 passes after an update too.
$skip = '\\\.git\\|\\logs\\|\\__pycache__\\|\\data\\(kb\.xlsx|index\.json|questions_log.*\.csv|evaluation\.csv|benchmark_.*)$|\\app\\config\.local\.json$|\\TalTech-update-.*\.zip$'
Get-ChildItem -Recurse -File -Force |
    Where-Object { $_.Name -ne "MANIFEST-SHA256.txt" -and $_.FullName -notmatch $skip } |
    ForEach-Object {
        $h = (Get-FileHash $_.FullName -Algorithm SHA256).Hash
        "$h  $($_.FullName.Substring($root.Length + 1))"
    } | Set-Content MANIFEST-SHA256.txt -Encoding UTF8

Write-Host ""
$ggufs = Get-ChildItem models -Filter *.gguf -ErrorAction SilentlyContinue
if ($ggufs.Count -ge 2) {
    Write-Host "Done. Models found in models\ - now run prepare\verify.ps1" -ForegroundColor Green
} else {
    Write-Host "Done. Still missing: the .gguf files in models\ (from the Colab notebook)." -ForegroundColor Yellow
    Write-Host "Copy them together with SHA256.txt into models\, run this script again, then prepare\verify.ps1"
}
