param(
    [string]$Version = "1.0.0",
    [string]$Python = "py",
    [string[]]$PythonArgs = @("-3.12"),
    [string]$ClangCl = "clang-cl"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSCommandPath
Set-Location $root

function Find-ClangCl {
    $cmd = Get-Command $ClangCl -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $vsRoots = @(
        (Join-Path ${env:ProgramFiles(x86)} "Microsoft Visual Studio"),
        (Join-Path $env:ProgramFiles "Microsoft Visual Studio")
    ) | Where-Object { $_ -and (Test-Path $_) }
    foreach ($vs in $vsRoots) {
        $hit = Get-ChildItem $vs -Recurse -Filter clang-cl.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "Llvm\\x64\\bin" } |
            Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }
    throw "clang-cl.exe was not found. Install the Visual Studio LLVM/clang-cl component."
}

& $Python @PythonArgs -c "import PIL, nuitka" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $Python @PythonArgs -m pip install --disable-pip-version-check nuitka "pillow>=10"
    if ($LASTEXITCODE -ne 0) { throw "Could not install Nuitka/Pillow" }
}

if (-not (Test-Path "assets/icon.ico")) {
    & $Python @PythonArgs "assets/make_icon.py"
    if ($LASTEXITCODE -ne 0) { throw "icon generation failed" }
}

$clang = Find-ClangCl
& $clang /nologo /O2 /LD "fast_fnv.c" "/Fe:fast_fnv.dll"
if ($LASTEXITCODE -ne 0 -or -not (Test-Path "fast_fnv.dll")) { throw "fast_fnv.dll build failed" }

$parts = @(($Version -split "[.\-+]") | Where-Object { $_ -match '^\d+$' } | Select-Object -First 4)
while ($parts.Count -lt 4) { $parts += "0" }
$ver4 = $parts -join "."

$buildDir = Join-Path $root "build/nuitka"
$distDir = Join-Path $root "dist"
Remove-Item $buildDir -Recurse -Force -ErrorAction SilentlyContinue

& $Python @PythonArgs -m nuitka --standalone --enable-plugin=tk-inter `
    --windows-console-mode=disable `
    --windows-icon-from-ico="assets/icon.ico" `
    --include-data-files="fast_fnv.dll=fast_fnv.dll" `
    --include-data-files="assets/icon.ico=assets/icon.ico" `
    --output-dir="$buildDir" --output-filename="BakuganTextureExtractor.exe" `
    --company-name="Mauryln" --product-name="Bakugan Texture Extractor" `
    --file-version="$ver4" --product-version="$ver4" `
    --lto=yes --python-flag=no_docstrings `
    --assume-yes-for-downloads --remove-output "bakugan_texture_extractor.py"
if ($LASTEXITCODE -ne 0) { throw "Nuitka build failed" }

$appDir = Get-ChildItem $buildDir -Directory -Filter "*.dist" |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $appDir) { throw "Nuitka .dist folder not found" }
$appExe = Get-ChildItem $appDir.FullName -Filter "BakuganTextureExtractor.exe" -File |
    Select-Object -First 1
if (-not $appExe) { throw "BakuganTextureExtractor.exe not found in $($appDir.FullName)" }
$appNative = Join-Path $appDir.FullName "fast_fnv.dll"
if (-not (Test-Path $appNative)) { Copy-Item "fast_fnv.dll" $appNative }

Write-Output "Running --selftest on $($appExe.FullName) ..."
$check = Start-Process -FilePath $appExe.FullName -ArgumentList "--selftest" -PassThru -Wait
if ($check.ExitCode -ne 0) { throw "selftest failed with exit code $($check.ExitCode)" }

$stage = Join-Path $root "build/zip"
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $distDir, $stage | Out-Null
$appStage = Join-Path $stage "BakuganTextureExtractor"
New-Item -ItemType Directory -Force $appStage | Out-Null
Copy-Item (Join-Path $appDir.FullName "*") $appStage -Recurse

Copy-Item "README.md" $stage
$repo = Split-Path (Split-Path $root -Parent) -Parent
foreach ($name in @("LICENSE", "NOTICE.md")) {
    $cand = Join-Path $repo $name
    if (Test-Path $cand) {
        Copy-Item $cand $stage
    } elseif (Test-Path $name) {
        Copy-Item $name $stage
    }
}
$sourceStage = Join-Path $stage "source"
New-Item -ItemType Directory -Force $sourceStage | Out-Null
Copy-Item "bakugan_texture_extractor.py", "fast_fnv.c", "run.cmd", "build_release.ps1", "version.txt", "README.md" $sourceStage
New-Item -ItemType Directory -Force (Join-Path $sourceStage "tests"), (Join-Path $sourceStage "assets") | Out-Null
Copy-Item "tests/test_texture_extractor.py" (Join-Path $sourceStage "tests")
Copy-Item "assets/make_icon.py" (Join-Path $sourceStage "assets")

$zip = Join-Path $distDir "bakugan-texture-extractor-$Version.zip"
Remove-Item $zip -Force -ErrorAction SilentlyContinue
Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $zip -CompressionLevel Optimal

$hash = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLowerInvariant()
$size = [math]::Round((Get-Item $zip).Length / 1MB, 1)
Write-Output ""
Write-Output "ZIP:    $zip"
Write-Output "Size:   $size MB"
Write-Output "SHA256: $hash"
exit 0
