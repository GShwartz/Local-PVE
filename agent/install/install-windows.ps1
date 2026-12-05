#Requires -Version 5.1
<#
.SYNOPSIS
  Installs the Local-PVE agent as a Windows service (LocalSystem).

.DESCRIPTION
  1. Finds Python 3.11+ (installs Python 3.12 machine-wide through winget if none is found).
  2. Enrolls with the one-time token: POST <Server>/agents/enroll -> agent_id + agent_secret.
  3. Downloads the agent package with those credentials (GET /agents/package) and checks its sha256
     against GET /agents/package/info. With -Source a local agent folder is used instead.
  4. Creates C:\Program Files\LocalPVE-Agent\{venv,app}, installs requirements, writes
     C:\ProgramData\LocalPVE-Agent\config.json (SYSTEM + Administrators only), registers and starts the service.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install-windows.ps1 -Server http://10.0.0.5:8000 -Token <token>

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File install-windows.ps1 -Uninstall
#>
[CmdletBinding(DefaultParameterSetName = 'Install')]
param(
    [Parameter(ParameterSetName = 'Install', Mandatory = $true)][string]$Server,
    [Parameter(ParameterSetName = 'Install', Mandatory = $true)][string]$Token,
    # A local agent folder (containing lpve_agent\ and requirements.txt) instead of downloading the package.
    [Parameter(ParameterSetName = 'Install')][string]$Source,
    # Accept a self-signed https certificate.
    [Parameter(ParameterSetName = 'Install')][switch]$NoVerifyTls,
    # Allow plain http:// to a public address.
    [Parameter(ParameterSetName = 'Install')][switch]$Insecure,
    [Parameter(ParameterSetName = 'Uninstall', Mandatory = $true)][switch]$Uninstall
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$InstallRoot = Join-Path $env:ProgramFiles 'LocalPVE-Agent'
$DataDir     = Join-Path $env:ProgramData 'LocalPVE-Agent'
$ServiceName = 'LPVEAgent'
$VenvPython  = Join-Path $InstallRoot 'venv\Scripts\python.exe'

function Write-Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

function Assert-Admin {
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Run this script in an elevated PowerShell (Run as administrator).'
    }
}

function Stop-AgentService {
    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($svc -and $svc.Status -ne 'Stopped') {
        Write-Step "Stopping service $ServiceName"
        Stop-Service -Name $ServiceName -Force
        $svc.WaitForStatus('Stopped', (New-TimeSpan -Seconds 30))
    }
}

if ($Uninstall) {
    Assert-Admin
    if (Test-Path $VenvPython) {
        & $VenvPython -m lpve_agent uninstall-service
    } elseif (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
        Stop-AgentService
        & sc.exe delete $ServiceName | Out-Null
    }
    if (Test-Path $InstallRoot) { Remove-Item -Recurse -Force $InstallRoot }
    if (Test-Path $DataDir) { Remove-Item -Recurse -Force $DataDir }
    Write-Host 'Local-PVE agent removed. (Revoke or delete the agent in Local-PVE as well.)'
    return
}

function Get-PythonVersion([string]$Exe, [string[]]$Prefix) {
    try {
        $out = & $Exe @Prefix -c 'import sys; print(''%d.%d'' % sys.version_info[:2])' 2>$null
        if ($LASTEXITCODE -eq 0 -and $out -match '^(\d+)\.(\d+)$') { return [version]$out }
    } catch { }
    return $null
}

function Find-Python {
    # Returns the full path of a Python 3.11+ interpreter, or $null.
    $candidates = @()
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        foreach ($v in '3.13', '3.12', '3.11') { $candidates += ,@('py.exe', @("-$v")) }
    }
    foreach ($dir in @("$env:ProgramFiles\Python313", "$env:ProgramFiles\Python312", "$env:ProgramFiles\Python311")) {
        $candidates += ,@((Join-Path $dir 'python.exe'), @())
    }
    $onPath = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($onPath -and $onPath.Source -notlike '*WindowsApps*') { $candidates += ,@($onPath.Source, @()) }

    foreach ($c in $candidates) {
        $exe, $prefix = $c[0], $c[1]
        if (($exe -ne 'py.exe') -and -not (Test-Path $exe)) { continue }
        $ver = Get-PythonVersion $exe $prefix
        if ($ver -and $ver -ge [version]'3.11') {
            # Resolve to the real interpreter path (the service must not depend on py.exe).
            return (& $exe @prefix -c 'import sys; print(sys.executable)').Trim()
        }
    }
    return $null
}

function Get-Macs {
    Get-NetAdapter -ErrorAction SilentlyContinue | Where-Object { $_.Status -eq 'Up' -and $_.MacAddress } |
        ForEach-Object { $_.MacAddress.ToLower().Replace('-', ':') } | Select-Object -Unique
}

function Set-RestrictedAcl([string]$Path, [switch]$Directory) {
    $grant = if ($Directory) { '(OI)(CI)F' } else { 'F' }
    & icacls.exe $Path /inheritance:r /grant:r "*S-1-5-18:$grant" "*S-1-5-32-544:$grant" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "icacls failed on $Path" }
}

# ---------------------------------------------------------------------------------------------------------
Assert-Admin
$Server = $Server.Trim().TrimEnd('/')
if ($Server -notmatch '^https?://[^/\s]+') { throw "-Server must look like http://10.0.0.5:8000" }

[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
if ($NoVerifyTls) {
    # Windows PowerShell 5.1 has no -SkipCertificateCheck.
    [Net.ServicePointManager]::ServerCertificateValidationCallback = { $true }
}

Write-Step 'Looking for Python 3.11+'
$Python = Find-Python
if (-not $Python) {
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw 'Python 3.11+ is not installed and winget is not available. Install Python 3.12 (all users) and re-run.'
    }
    Write-Step 'Installing Python 3.12 with winget (machine-wide)'
    & winget.exe install --id Python.Python.3.12 --exact --scope machine --silent --accept-package-agreements --accept-source-agreements
    $Python = Find-Python
    if (-not $Python) { throw 'Python was installed but could not be found; open a new PowerShell and re-run.' }
}
Write-Host "    $Python"

Write-Step "Enrolling with $Server"
$body = @{ token = $Token; hostname = $env:COMPUTERNAME; os = 'windows'; macs = @(Get-Macs) } | ConvertTo-Json -Compress
try {
    $enroll = Invoke-RestMethod -Method Post -Uri "$Server/agents/enroll" -ContentType 'application/json' -Body $body -UseBasicParsing
} catch {
    $code = $null
    if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
    if ($code -eq 401) { throw 'The enrollment token was rejected (wrong, expired or used up).' }
    throw "Enrollment failed: $($_.Exception.Message)"
}
if (-not $enroll.agent_id -or -not $enroll.agent_secret) { throw 'Unexpected enrollment reply.' }
$auth = @{ Authorization = "Bearer $($enroll.agent_id).$($enroll.agent_secret)" }
Write-Host "    agent id $($enroll.agent_id)"

Stop-AgentService
New-Item -ItemType Directory -Force -Path $InstallRoot | Out-Null
$staging = Join-Path $InstallRoot 'app.new'
if (Test-Path $staging) { Remove-Item -Recurse -Force $staging }

if ($Source) {
    Write-Step "Copying the agent from $Source"
    if (-not (Test-Path (Join-Path $Source 'lpve_agent\__init__.py'))) { throw "$Source has no lpve_agent package" }
    New-Item -ItemType Directory -Force -Path $staging | Out-Null
    Copy-Item -Recurse -Path (Join-Path $Source 'lpve_agent') -Destination $staging
    Copy-Item -Path (Join-Path $Source 'requirements.txt') -Destination $staging
    Get-ChildItem -Path $staging -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
} else {
    Write-Step 'Downloading the agent package'
    $info = Invoke-RestMethod -Uri "$Server/agents/package/info" -Headers $auth -UseBasicParsing
    $zip = Join-Path $env:TEMP "lpve-agent-$([guid]::NewGuid().ToString('N')).zip"
    try {
        Invoke-WebRequest -Uri "$Server/agents/package" -Headers $auth -OutFile $zip -UseBasicParsing
        $hash = (Get-FileHash -Algorithm SHA256 -Path $zip).Hash.ToLower()
        if ($hash -ne ([string]$info.sha256).ToLower()) { throw 'Package sha256 mismatch: refusing to install.' }
        Expand-Archive -Path $zip -DestinationPath $staging -Force
    } finally {
        Remove-Item -Force $zip -ErrorAction SilentlyContinue
    }
    Write-Host "    version $($info.version)"
}

$app = Join-Path $InstallRoot 'app'
if (Test-Path $app) { Remove-Item -Recurse -Force $app }
Rename-Item -Path $staging -NewName 'app'

Write-Step 'Creating the virtual environment'
if (-not (Test-Path $VenvPython)) { & $Python -m venv (Join-Path $InstallRoot 'venv') }
if ($LASTEXITCODE -ne 0) { throw 'python -m venv failed' }
& $VenvPython -m pip install --disable-pip-version-check --no-input --quiet -r (Join-Path $app 'requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
# Make the package importable from anywhere in this venv (the service host and session helpers rely on it).
$sitePackages = (& $VenvPython -c 'import sysconfig; print(sysconfig.get_path(''purelib''))').Trim()
[IO.File]::WriteAllText((Join-Path $sitePackages 'lpve_agent.pth'), "$app`r`n", (New-Object Text.UTF8Encoding $false))

Write-Step "Writing $DataDir\config.json"
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Set-RestrictedAcl -Path $DataDir -Directory
$config = [ordered]@{
    server_url   = $Server
    agent_id     = [string]$enroll.agent_id
    agent_secret = [string]$enroll.agent_secret
    verify_tls   = (-not $NoVerifyTls)
    insecure     = [bool]$Insecure
} | ConvertTo-Json
$configPath = Join-Path $DataDir 'config.json'
[IO.File]::WriteAllText($configPath, $config, (New-Object Text.UTF8Encoding $false))
Set-RestrictedAcl -Path $configPath

Write-Step 'Registering and starting the service'
& $VenvPython -m lpve_agent install-service
if ($LASTEXITCODE -ne 0) { throw 'install-service failed' }
& $VenvPython -m lpve_agent status
Write-Host ''
Write-Host "Done. Log: $DataDir\agent.log" -ForegroundColor Green
