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
$app = Join-Path $root "build/nuitka-lto/bakugan_save_editor.dist"
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $dist, $stage | Out-Null

& $Python @PythonArgs -m nuitka --standalone --enable-plugin=tk-inter `
    --windows-console-mode=disable `
    --windows-icon-from-ico="assets/icon.ico" `
    --include-data-files="assets/icon.ico=assets/icon.ico" `
    --output-dir="build/nuitka-lto" --output-filename="BakuganSaveEditor.exe" `
    --company-name="Mauryln" --product-name="Bakugan Save Editor" `
    --file-version="$Version.0.0" --product-version="$Version.0.0" `
    --lto=yes --python-flag=no_docstrings `
    --assume-yes-for-downloads --remove-output "bakugan_save_editor.py"
if ($LASTEXITCODE -ne 0) { throw "Nuitka failed" }

$check = Start-Process -FilePath (Join-Path $app "BakuganSaveEditor.exe") `
    -ArgumentList "--selftest" -PassThru -Wait
if ($check.ExitCode -ne 0) { throw "self-test failed with exit code $($check.ExitCode)" }

New-Item -ItemType Directory -Force (Join-Path $stage "BakuganSaveEditor") | Out-Null
Copy-Item (Join-Path $app "*") (Join-Path $stage "BakuganSaveEditor") -Recurse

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
