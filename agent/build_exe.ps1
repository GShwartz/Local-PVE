<#
.SYNOPSIS
  Builds dist\lpve-agent.exe: the Windows agent as one self-contained exe (PyInstaller, no Python needed on the
  target machine), plus dist\lpve-agent.exe.json ({version, sha256, size, built_at}) that the backend reads to
  serve the download and the agent.update.

.PARAMETER DistPath
  Output folder (default: dist, the one the backend serves). Another folder builds a test exe without replacing
  the served one, with its own work folder (build\work-<name>). Under build\ it stays out of git.

.EXAMPLE
  cd agent; powershell -NoProfile -ExecutionPolicy Bypass -File .\build_exe.ps1
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\build_exe.ps1 -DistPath build\dist-test
#>
[CmdletBinding()]
param([string]$DistPath = 'dist')
$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) {
    Write-Host '==> Creating .venv' -ForegroundColor Cyan
    python -m venv (Join-Path $Root '.venv')
}
Write-Host '==> Installing build requirements' -ForegroundColor Cyan
& $Py -m pip install --disable-pip-version-check --quiet -r requirements-dev.txt
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }

$Version = (& $Py -c 'import lpve_agent; print(lpve_agent.__version__)').Trim()
$Parts = @($Version.Split('.') | ForEach-Object { [int]($_ -replace '\D.*$', '') })
while ($Parts.Count -lt 4) { $Parts += 0 }
$Tuple = ($Parts[0..3] -join ', ')
Write-Host "==> Building lpve-agent.exe $Version" -ForegroundColor Cyan

$Dist = if ([IO.Path]::IsPathRooted($DistPath)) { $DistPath } else { Join-Path $Root $DistPath }
$Leaf = Split-Path -Leaf $Dist
$Work = if ($Leaf -eq 'dist') { Join-Path $Root 'build' } else { Join-Path $Root "build\work-$Leaf" }
New-Item -ItemType Directory -Force $Work | Out-Null
$VersionFile = Join-Path $Work 'version_info.txt'
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($Tuple), prodvers=($Tuple), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Local-PVE'),
      StringStruct('FileDescription', 'Local-PVE Agent'),
      StringStruct('FileVersion', '$Version'),
      StringStruct('InternalName', 'lpve-agent'),
      StringStruct('OriginalFilename', 'lpve-agent.exe'),
      StringStruct('ProductName', 'Local-PVE Agent'),
      StringStruct('ProductVersion', '$Version')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"@ | Set-Content -Encoding utf8 $VersionFile

& $Py -m PyInstaller --noconfirm --clean --log-level WARN `
    --onefile --console --name lpve-agent `
    --paths $Root `
    --collect-submodules lpve_agent `
    --hidden-import win32timezone `
    --version-file $VersionFile `
    --icon (Join-Path $Root 'packaging\lpve-agent.ico') `
    --distpath $Dist `
    --workpath (Join-Path $Work 'pyinstaller') `
    --specpath $Work `
    (Join-Path $Root 'packaging\entry.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }

$Exe = Join-Path $Dist 'lpve-agent.exe'
$Reported = (& $Exe --version).Trim()
if ($Reported -ne $Version) { throw "the built exe reports '$Reported', expected '$Version'" }

$Item = Get-Item $Exe
$Info = [ordered]@{
    version  = $Version
    sha256   = (Get-FileHash -Algorithm SHA256 $Exe).Hash.ToLowerInvariant()
    size     = $Item.Length
    built_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
}
[IO.File]::WriteAllText("$Exe.json", ($Info | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
Write-Host ("==> {0} ({1:N1} MB, sha256 {2})" -f $Exe, ($Item.Length / 1MB), $Info.sha256) -ForegroundColor Green
