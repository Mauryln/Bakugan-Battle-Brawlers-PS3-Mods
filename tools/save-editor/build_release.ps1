param(
    [string]$Version = "1.1",
    [string]$Python = "py",
    [string[]]$PythonArgs = @("-3.12")
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSCommandPath
Set-Location $root

if (-not (Test-Path "assets/icon.ico")) {
    & $Python @PythonArgs "assets/make_icon.py"
    if ($LASTEXITCODE -ne 0) { throw "icon generation failed" }
}

$dist = Join-Path $root "dist"
$stage = Join-Path $root "build/zip"
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $dist, $stage | Out-Null

& $Python @PythonArgs -m PyInstaller --noconfirm --clean --onefile --windowed --noupx `
    --name BakuganSaveEditor --icon "$root\assets\icon.ico" --version-file "$root\version.txt" `
    --add-data "$root\assets\icon.ico;assets" `
    --distpath "build/app" --workpath "build/work" --specpath "build" "bakugan_save_editor.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }

Copy-Item "build/app/BakuganSaveEditor.exe" $stage
$repo = Split-Path (Split-Path $root -Parent) -Parent
Copy-Item "README.md" $stage
Copy-Item (Join-Path $repo "LICENSE"), (Join-Path $repo "NOTICE.md") $stage
Copy-Item "docs" $stage -Recurse
New-Item -ItemType Directory -Force (Join-Path $stage "source") | Out-Null
Copy-Item "bakugan_save_editor.py", "run.cmd" (Join-Path $stage "source")

$zip = Join-Path $dist "bakugan-save-editor-$Version.zip"
Remove-Item $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip -CompressionLevel Optimal

$hash = (Get-FileHash $zip -Algorithm SHA256).Hash
$size = [math]::Round((Get-Item $zip).Length / 1MB, 1)
Write-Output ""
Write-Output "ZIP:    $zip"
Write-Output "Size:   $size MB"
Write-Output "SHA256: $hash"
exit 0
