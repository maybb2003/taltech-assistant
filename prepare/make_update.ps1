# Builds a small update package: the whole project WITHOUT the heavy files that never change
# (models, llama.cpp, Python) and without anything belonging to one installation
# (real knowledge base, logs, local settings). Upload it to Drive and carry it to the closed network.
# Usage (from the project folder):  powershell -ExecutionPolicy Bypass -File prepare\make_update.ps1

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

# 1. Fresh fingerprints, so verify.ps1 on the server checks the new files too
& (Join-Path $PSScriptRoot 'download_tools.ps1') -ManifestOnly

# 2. What stays out (paths relative to the project folder)
$skip = '^(\.git|models|bin\\llama|python|logs|__pycache__)(\\|$)|\\__pycache__\\|' +
        '^prepare\\vc_redist\.x64\.exe$|' +
        '^data\\(kb\.xlsx|index\.json|questions_log.*\.csv|evaluation\.csv|benchmark_.*)$|' +
        '^app\\config\.local\.json$|\.pyc$|^TalTech-update-.*\.zip$'

$files = Get-ChildItem -Path $Root -Recurse -File -Force | ForEach-Object {
    $rel = $_.FullName.Substring($Root.Length).TrimStart('\')
    if ($rel -notmatch $skip) { [pscustomobject]@{ Full = $_.FullName; Rel = $rel } }
}

# 3. The zip goes next to the project folder, not inside it
$name = 'TalTech-update-{0}.zip' -f (Get-Date -Format 'yyyy-MM-dd_HHmm')
$zipPath = Join-Path (Split-Path -Parent $Root) $name
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [System.IO.Compression.ZipFile]::Open($zipPath, 'Create')
try {
    foreach ($f in $files) {
        [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $f.Full, $f.Rel.Replace('\', '/'))
    }
} finally { $zip.Dispose() }

$mb = [math]::Round((Get-Item $zipPath).Length / 1MB, 1)
Write-Host ""
Write-Host "Update package: $zipPath" -ForegroundColor Green
Write-Host "$($files.Count) files, $mb MB (no models, llama.cpp or Python)"
Write-Host "Not included: data\kb.xlsx, logs, app\config.local.json - the server keeps its own."
