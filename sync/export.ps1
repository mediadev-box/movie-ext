# Export source tree for cloud sync.
# Usage: powershell -ExecutionPolicy Bypass -File D:\projects\movie-ext\sync\export.ps1
param(
  [string]$Root = "D:\projects\movie-ext",
  [string]$Out  = "D:\projects\_sync"
)
$ErrorActionPreference = "Stop"

$Root = (Resolve-Path $Root).Path
$name = Split-Path -Leaf $Root
if (!(Test-Path $Out)) { New-Item -ItemType Directory -Force $Out | Out-Null }
$pkg = Join-Path $Out "$name-src.tar.gz"
$ver = (Get-Content (Join-Path $Root "VERSION") -First 1).Trim()

if (Test-Path $pkg) { Remove-Item $pkg -Force }
$parent = Split-Path -Parent $Root
Push-Location $parent
try {
  $tarArgs = @(
    "-czf", $pkg,
    "--exclude=__pycache__", "--exclude=*.pyc",
    "--exclude=*.bak*", "--exclude=*.orig", "--exclude=*.rej",
    "--exclude=.build", "--exclude=.pytest_cache",
    "--exclude=dist", "--exclude=temp",
    "--exclude=wheelhouse", "--exclude=state",
    $name
  )
  & tar.exe @tarArgs
  if ($LASTEXITCODE -ne 0) { throw "tar failed, exit $LASTEXITCODE" }
} finally { Pop-Location }

$sha = (Get-FileHash $pkg -Algorithm SHA256).Hash.ToLower()
$size = [math]::Round((Get-Item $pkg).Length / 1MB, 2)
$sha | Out-File ($pkg + ".sha256") -Encoding ascii -NoNewline

Write-Host ""
Write-Host "  VERSION : $ver"
Write-Host "  package : $pkg ($size MB)"
Write-Host "  sha256  : $sha"
Write-Host ""
Write-Host "  Next: upload the package, then run on cloud:"
Write-Host "    ./sync/import.sh URL $sha"
Write-Host ""
