<#
.SYNOPSIS
    Local-PVE installer for Windows 10/11 and Windows Server (Windows PowerShell 5.1 or PowerShell 7).

.DESCRIPTION
    Native mode (default), in an elevated PowerShell:
      - installs Python 3.12, Node.js LTS and Git with winget when they're missing, and
        PostgreSQL 16 when you choose a local database
      - creates backend\.venv and installs backend\requirements.txt
      - writes backend\.env (asks for the Proxmox settings, or takes them from parameters)
      - builds the frontend (frontend\dist)
      - registers two scheduled tasks (\Local-PVE\Backend and \Local-PVE\Web) that start at
        boot, run as you without storing your password, and are restarted if they stop
    The frontend is served by install\serve_frontend.py (Python's standard library); the
    browser calls the backend on port 8000 directly, and CORS_ORIGINS is set for that.

    -Docker: writes .env and backend\.env, then runs "docker compose up -d --build" (Docker
    Desktop). -Uninstall removes the scheduled tasks and firewall rules.

    Re-running is safe: settings already in backend\.env are kept (-Reconfigure asks again).
    Passwords are never shown or put on a command line by this script. Full guide:
    docs\wiki\Installation.md

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install\install-windows.ps1
.EXAMPLE
    .\install\install-windows.ps1 -ProxmoxHost pve.home.lab -ProxmoxPasswordFile C:\secrets\pve.txt -Database local -Yes
.EXAMPLE
    .\install\install-windows.ps1 -Docker
.EXAMPLE
    .\install\install-windows.ps1 -Uninstall -DryRun
#>
[CmdletBinding()]
param(
    # Modes
    [switch]$Docker,
    [switch]$Uninstall,
    [switch]$Purge,
    [switch]$DryRun,
    [Alias('NonInteractive')][switch]$Yes,
    [switch]$Reconfigure,
    [switch]$SkipPrereqs,
    [switch]$SkipBuild,
    [switch]$CleanBuild,
    # Proxmox -> backend\.env
    [string]$ProxmoxHost,
    [int]$ProxmoxPort,
    [string]$ProxmoxUser,
    [string]$ProxmoxRealm,
    [string]$ProxmoxIp,
    [string]$ProxmoxPasswordFile,
    [ValidateSet('', 'true', 'false')][string]$VerifySsl = '',
    [switch]$AddHostsEntry,
    # Database
    [ValidateSet('', 'local', 'existing')][string]$Database = '',
    [string]$DatabaseUrlFile,
    [string]$DbName,
    [string]$DbUser,
    [string]$DbPasswordFile,
    [switch]$ResetDbPassword,
    [string]$PostgresSuperPasswordFile,
    # Web and services
    [ValidateSet('', 'python', 'none')][string]$Web = '',
    [int]$WebPort,
    [int]$BackendPort = 8000,
    [string]$BackendBind = '0.0.0.0',
    [string]$PublicHost,
    [string]$ApiBase,
    [string]$AgentServerUrl,
    [switch]$NoService,
    [ValidateSet('CurrentUser', 'System')][string]$ServiceAccount = 'CurrentUser',
    [switch]$OpenFirewall,
    [string]$PythonPath,
    # Docker
    [string]$SiloPasswordFile,
    [switch]$GenerateSiloPassword,
    [switch]$Help,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
$env:PYTHONIOENCODING = 'utf-8'

$InstallDir = $PSScriptRoot
$Repo = (Resolve-Path (Join-Path $InstallDir '..')).Path
$Helper = Join-Path $InstallDir 'lpve_env.py'
$BackendDir = Join-Path $Repo 'backend'
$FrontendDir = Join-Path $Repo 'frontend'
$BackendEnv = Join-Path $BackendDir '.env'
$RootEnv = Join-Path $Repo '.env'
$Venv = Join-Path $BackendDir '.venv'
$VenvPy = Join-Path $Venv 'Scripts\python.exe'
$PveName = 'pve.home.lab'
$HostsFile = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
$TaskPath = '\Local-PVE\'
$StateDir = Join-Path $env:ProgramData 'Local-PVE'
$PgSuperFile = Join-Path $StateDir 'postgres-superuser.txt'
$script:Python = $null
$script:GeneratedDbPassword = $false
$script:DbNameV = ''; $script:DbUserV = ''; $script:ApiBaseV = ''; $script:DatabaseUrlIn = ''
$script:PveHost = ''; $script:PveIp = ''

# -- output ------------------------------------------------------------------
function Write-Step([string]$m) { Write-Host ''; Write-Host "==> $m" -ForegroundColor Cyan }
function Write-Info([string]$m) { Write-Host "    $m" }
function Write-Ok([string]$m) { Write-Host '    OK ' -ForegroundColor Green -NoNewline; Write-Host $m }
function Write-Warn([string]$m) { Write-Host '    warning: ' -ForegroundColor Yellow -NoNewline; Write-Host $m }
function Stop-Install([string]$m) { throw [System.InvalidOperationException]::new($m) }

function Show-Usage {
    @'
Local-PVE installer for Windows

  .\install\install-windows.ps1                 # elevated PowerShell; asks a few questions
  .\install\install-windows.ps1 -Docker         # Docker Desktop instead
  .\install\install-windows.ps1 -Uninstall      # remove the scheduled tasks (keeps .env and data)

Proxmox (backend\.env)
  -ProxmoxHost NAME           Proxmox host name or IP            (default pve.home.lab)
  -ProxmoxPort N              API port                            (default 8006)
  -ProxmoxUser USER           user the app signs in as            (default app@pve)
  -ProxmoxRealm REALM         realm for plain-name sign-ins       (default pve)
  -ProxmoxIp IP               Proxmox IP (PROXMOX_IP; used by -AddHostsEntry)
  -ProxmoxPasswordFile F      password from F (first line); or $env:LPVE_PROXMOX_PASSWORD;
                              or the prompt (hidden)
  -VerifySsl true|false       verify Proxmox's certificate        (default false)
  -AddHostsEntry              add "<ip> pve.home.lab" to the hosts file if it doesn't resolve

Database
  -Database local                   install PostgreSQL 16 (winget) and create the database (default)
  -Database existing                existing server: -DatabaseUrlFile F or $env:LPVE_DATABASE_URL
                              (postgresql+asyncpg://USER:PASSWORD@HOST:5432/DATABASE)
  -DbName / -DbUser           local names                          (default local_pve / lpve)
  -DbPasswordFile F           local user's password (or $env:LPVE_DB_PASSWORD); otherwise
                              generated and saved in backend\.env
  -ResetDbPassword            the local user exists: set its password again
  -PostgresSuperPasswordFile F   password of "postgres" for a PostgreSQL that was already
                              installed (or $env:LPVE_PG_SUPERPASSWORD, or the prompt)

Web and services
  -Web python|none            serve frontend\dist with Python, or only build it (default python)
  -WebPort N                  frontend port                        (default 8080)
  -BackendPort N              backend port                         (default 8000)
  -PublicHost NAME            address browsers and agents use      (default: this PC's IP)
  -ApiBase URL                override VITE_API_BASE for the build
  -AgentServerUrl URL         AGENT_SERVER_URL (the URL agents dial)
  -NoService                  don't register scheduled tasks
  -ServiceAccount CurrentUser|System   who runs the tasks         (default CurrentUser)
  -OpenFirewall               allow the web and backend ports through Windows Firewall

Docker (-Docker)
  -SiloPasswordFile F / $env:LPVE_SILO_PASSWORD / the prompt / -GenerateSiloPassword
  POSTGRES_PASSWORD is generated if unset (saved in .env).

General
  -Reconfigure  -Yes  -SkipPrereqs  -SkipBuild  -CleanBuild  -PythonPath PATH
  -Uninstall [-Purge]  -DryRun  -Help
'@ | Write-Host
}

# -- small helpers -----------------------------------------------------------
$script:Interactive = (-not $Yes) -and [Environment]::UserInteractive -and (-not [Console]::IsInputRedirected)

function Invoke-Run([string]$What, [scriptblock]$Action) {
    if ($DryRun) { Write-Host "    [dry-run] $What"; return }
    & $Action
}

function Invoke-Native([string]$What, [string]$Exe, [string[]]$Arguments) {
    if ($DryRun) { Write-Host "    [dry-run] $Exe $($Arguments -join ' ')"; return }
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { Stop-Install "$What failed (exit code $LASTEXITCODE)" }
}

# Run a native program quietly and report success. Windows PowerShell 5.1 turns redirected
# stderr into errors (fatal under ErrorActionPreference=Stop), so relax it for the call.
function Test-NativeQuiet([string]$Exe, [string[]]$Arguments) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { & $Exe @Arguments *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false }
    finally { $ErrorActionPreference = $old }
}

function Test-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Read-Answer([string]$Question, [string]$Default) {
    if (-not $script:Interactive) { return $Default }
    $a = Read-Host "    $Question [$Default]"
    if ([string]::IsNullOrWhiteSpace($a)) { return $Default }
    return $a.Trim()
}

function Read-YesNo([string]$Question, [bool]$Default) {
    if (-not $script:Interactive) { return $Default }
    $hint = if ($Default) { 'Y/n' } else { 'y/N' }
    $a = Read-Host "    $Question [$hint]"
    if ([string]::IsNullOrWhiteSpace($a)) { return $Default }
    return $a.Trim() -match '^(y|yes)$'
}

function Read-Secret([string]$Question, [switch]$Confirm) {
    if (-not $script:Interactive) { return $null }
    while ($true) {
        $a = ConvertFrom-Secure (Read-Host "    $Question" -AsSecureString)
        if ([string]::IsNullOrEmpty($a)) { Write-Warn 'empty, try again'; continue }
        if ($Confirm) {
            $b = ConvertFrom-Secure (Read-Host '    Again, to confirm' -AsSecureString)
            if ($a -cne $b) { Write-Warn 'the two entries differ, try again'; continue }
        }
        return $a
    }
}

function ConvertFrom-Secure([Security.SecureString]$s) {
    $p = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s)
    try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($p) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($p) }
}

function Read-SecretFile([string]$Path) {
    if (-not $Path) { return $null }
    if (-not (Test-Path -LiteralPath $Path)) { Stop-Install "can't read $Path" }
    $line = Get-Content -LiteralPath $Path -TotalCount 1 -Encoding UTF8
    if ($null -eq $line) { return '' }
    return ([string]$line).TrimEnd("`r", "`n")
}

function New-Password {
    $chars = [char[]]'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    $bytes = New-Object byte[] 64
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    $out = New-Object System.Text.StringBuilder
    while ($out.Length -lt 32) {
        $rng.GetBytes($bytes)
        foreach ($b in $bytes) { if ($b -lt 248 -and $out.Length -lt 32) { [void]$out.Append($chars[$b % 62]) } }
    }
    return $out.ToString()
}

function Update-PathFromRegistry {
    $m = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $u = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$m;$u"
}

# -- .env files (same rules as install/lpve_env.py) -------------------------
function Format-EnvValue([string]$v) {
    if ($v -match "[`r`n]") { Stop-Install 'line breaks are not allowed in .env values' }
    if ($v.Contains('${')) { Stop-Install "'`${' can't be stored in a .env file (the backend would expand it); choose another password" }
    if ($v -cmatch '^[A-Za-z0-9_./:@%+=,~-]*$') { return $v }
    if (-not $v.Contains("'") -and -not $v.Contains('\\') -and -not $v.EndsWith('\')) { return "'$v'" }
    if (-not $v.Contains('$')) { return '"' + $v.Replace('\', '\\').Replace('"', '\"') + '"' }
    Stop-Install "a value with both `$ and a quote or backslash can't be written safely; choose another password"
}

function ConvertFrom-EnvValue([string]$raw) {
    $raw = $raw.Trim()
    if ($raw.Length -ge 2 -and $raw.StartsWith("'") -and $raw.EndsWith("'")) {
        return [regex]::Replace($raw.Substring(1, $raw.Length - 2), "\\([\\'])", '$1')
    }
    if ($raw.Length -ge 2 -and $raw.StartsWith('"') -and $raw.EndsWith('"')) {
        return [regex]::Replace($raw.Substring(1, $raw.Length - 2), '\\([\\"])', '$1')
    }
    $m = [regex]::Match($raw, '\s#')
    if ($m.Success) { $raw = $raw.Substring(0, $m.Index) }
    return $raw.Trim()
}

$EnvLine = '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$'

function Read-EnvFile([string]$Path) {
    $h = @{}
    if (Test-Path -LiteralPath $Path) {
        foreach ($line in [IO.File]::ReadAllLines($Path)) {
            $m = [regex]::Match($line, $EnvLine)
            if ($m.Success) { $h[$m.Groups[1].Value] = ConvertFrom-EnvValue $m.Groups[2].Value }
        }
    }
    return $h
}

function Get-EnvValue([string]$Path, [string]$Key) {
    $h = Read-EnvFile $Path
    if ($h.ContainsKey($Key)) { return $h[$Key] }
    return ''
}

function Protect-File([string]$Path) {
    # only you, SYSTEM and Administrators can read it
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $Path /inheritance:r /grant:r "*${me}:(F)" '*S-1-5-18:(F)' '*S-1-5-32-544:(F)' | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Warn "couldn't restrict access to $Path" }
}

# Set-EnvValues PATH ordered-hashtable; $null value = remove the key
function Set-EnvValues([string]$Path, [System.Collections.Specialized.OrderedDictionary]$Updates) {
    if ($DryRun) {
        $shown = foreach ($k in $Updates.Keys) {
            if ($null -eq $Updates[$k]) { "$k=(removed)" }
            elseif ($k -like '*PASSWORD*' -or $k -eq 'DATABASE_URL') { "$k=****" }
            else { "$k=$($Updates[$k])" }
        }
        Write-Host "    [dry-run] update ${Path}: $($shown -join ' ')"
        return
    }
    $lines = New-Object System.Collections.Generic.List[string]
    $isNew = -not (Test-Path -LiteralPath $Path)
    if ($isNew) {
        $lines.Add('# Local-PVE settings (written by the installer; safe to edit).')
        $lines.Add('# The installer keeps your other lines and only updates the keys it manages.')
    } else {
        foreach ($l in [IO.File]::ReadAllLines($Path)) { $lines.Add($l) }
    }
    $done = @{}
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($l in $lines) {
        $m = [regex]::Match($l, $EnvLine)
        if ($m.Success -and $Updates.Contains($m.Groups[1].Value)) {
            $k = $m.Groups[1].Value
            if ($done.ContainsKey($k) -or $null -eq $Updates[$k]) { continue }
            $out.Add("$k=$(Format-EnvValue ([string]$Updates[$k]))"); $done[$k] = $true
        } else { $out.Add($l) }
    }
    foreach ($k in $Updates.Keys) {
        if (-not $done.ContainsKey($k) -and $null -ne $Updates[$k]) { $out.Add("$k=$(Format-EnvValue ([string]$Updates[$k]))") }
    }
    $tmp = "$Path.tmp"
    [IO.File]::WriteAllText($tmp, (($out -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
    Protect-File $tmp     # only you, SYSTEM and Administrators (also when replacing a file)
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function New-DatabaseUrl([string]$User, [string]$Password, [string]$DbHost, [int]$Port, [string]$Name) {
    return 'postgresql+asyncpg://{0}:{1}@{2}:{3}/{4}' -f [Uri]::EscapeDataString($User), [Uri]::EscapeDataString($Password), $DbHost, $Port, [Uri]::EscapeDataString($Name)
}

function Get-DatabaseUrlParts([string]$Url) {
    if (-not $Url) { return $null }
    $m = [regex]::Match($Url, '^[a-z+]+://(?<u>[^:@/]*)(?::(?<p>[^@/]*))?@(?<h>\[[^\]]+\]|[^:/]+)(?::(?<port>\d+))?/(?<n>[^?]*)')
    if (-not $m.Success) { return $null }
    return @{ user = [Uri]::UnescapeDataString($m.Groups['u'].Value); password = [Uri]::UnescapeDataString($m.Groups['p'].Value)
              host = $m.Groups['h'].Value; name = [Uri]::UnescapeDataString($m.Groups['n'].Value) }
}

# -- prerequisites -----------------------------------------------------------
function Test-PythonOk([string]$Exe, [string[]]$Pre = @()) {
    # no double quotes in the code: Windows PowerShell 5.1 mangles them in native arguments
    $code = 'import sys; print(sys.executable if (3, 11) <= sys.version_info[:2] < (3, 15) else str())'
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $out = & $Exe @Pre -c $code 2>$null
        if ($LASTEXITCODE -eq 0 -and $out -and (Test-Path -LiteralPath ([string]$out).Trim())) { return ([string]$out).Trim() }
    } catch { } finally { $ErrorActionPreference = $old }
    return $null
}

function Find-Python {
    if ($PythonPath) {
        $p = Test-PythonOk $PythonPath
        if (-not $p) { Stop-Install "-PythonPath $PythonPath is not Python 3.11-3.14" }
        return $p
    }
    if (Get-Command py.exe -ErrorAction SilentlyContinue) {
        foreach ($v in '-3.12', '-3.11', '-3.13', '-3.14') { $p = Test-PythonOk 'py.exe' @($v); if ($p) { return $p } }
    }
    foreach ($c in Get-Command python.exe -All -ErrorAction SilentlyContinue) {
        if ($c.Source -like '*\WindowsApps\*') { continue }      # the Microsoft Store alias
        $p = Test-PythonOk $c.Source; if ($p) { return $p }
    }
    return $null
}

function Get-NodeMajor {
    if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) { return 0 }
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $v = & node.exe -v 2>$null; if ($LASTEXITCODE -eq 0 -and $v -match '^v(\d+)\.') { return [int]$Matches[1] } } catch { }
    finally { $ErrorActionPreference = $old }
    return 0
}

function Install-WingetPackage([string]$Id, [string[]]$Extra = @()) {
    if (-not (Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        Stop-Install "winget is missing (install 'App Installer' from the Microsoft Store), or install $Id yourself and use -SkipPrereqs"
    }
    $a = @('install', '-e', '--id', $Id, '--accept-source-agreements', '--accept-package-agreements', '--disable-interactivity', '--silent') + $Extra
    if ($DryRun) { Write-Host "    [dry-run] winget $(($a -join ' ') -replace '--superpassword \S+', '--superpassword ****')"; return }
    Write-Info "winget install $Id"
    & winget.exe @a
    # 0 = installed; -1978335189 / -1978335135 = already installed / no newer version
    if ($LASTEXITCODE -ne 0 -and $LASTEXITCODE -ne -1978335189 -and $LASTEXITCODE -ne -1978335135) {
        Stop-Install "winget couldn't install $Id (exit code $LASTEXITCODE)"
    }
    Update-PathFromRegistry
}

function Install-Prereqs([string]$DbMode) {
    Write-Step 'Prerequisites'
    if (-not $SkipPrereqs) {
        if (-not (Find-Python)) { Install-WingetPackage 'Python.Python.3.12' @('--scope', 'machine') }
        if ((Get-NodeMajor) -lt 20 -and -not $SkipBuild) { Install-WingetPackage 'OpenJS.NodeJS.LTS' }
        if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) { Install-WingetPackage 'Git.Git' }
    }
    $script:Python = Find-Python
    if (-not $script:Python) {
        if ($DryRun) { $script:Python = 'python.exe'; Write-Warn 'dry-run: no Python 3.11+ yet (it would be installed)' }
        else { Stop-Install 'no Python 3.11-3.14 found: install it (winget install Python.Python.3.12) or pass -PythonPath' }
    } else { Write-Ok "Python: $script:Python" }
    if (-not $SkipBuild) {
        $n = Get-NodeMajor
        if ($n -ge 20) { Write-Ok "Node.js: v$n" }
        elseif (-not $DryRun) { Stop-Install 'Node.js 20+ is required (24 LTS recommended): winget install OpenJS.NodeJS.LTS, then open a new PowerShell' }
    }
}

# -- Proxmox settings --------------------------------------------------------
function Set-ProxmoxConfig {
    Write-Step 'Proxmox settings (backend\.env)'
    $e = Read-EnvFile $BackendEnv
    function Pick([string]$Flag, [string]$Key, [string]$Question, [string]$Default) {
        $existing = if ($e.ContainsKey($Key)) { $e[$Key] } else { '' }
        if ($Flag) { return $Flag }
        if ($existing -and -not $Reconfigure) { return $existing }
        if ($existing) { $Default = $existing }
        return (Read-Answer $Question $Default)
    }
    $portFlag = if ($ProxmoxPort) { [string]$ProxmoxPort } else { '' }
    $script:PveHost = Pick $ProxmoxHost 'PROXMOX_HOST' 'Proxmox host name or IP' $PveName
    $pvePort = Pick $portFlag 'PROXMOX_PORT' 'Proxmox API port' '8006'
    $pveUser = Pick $ProxmoxUser 'PROXMOX_USER' 'Proxmox user the app uses' 'app@pve'
    $pveRealm = Pick $ProxmoxRealm 'PROXMOX_USER_REALM' 'Realm for plain-name sign-ins' 'pve'
    $ssl = Pick $VerifySsl 'VERIFY_SSL' "Verify Proxmox's TLS certificate (true/false)" 'false'
    if ($pvePort -notmatch '^\d+$') { Stop-Install 'the Proxmox port must be a number' }
    if ($ssl -notin @('true', 'false')) { Stop-Install 'VERIFY_SSL must be true or false' }
    $script:PveIp = if ($ProxmoxIp) { $ProxmoxIp } elseif ($e.ContainsKey('PROXMOX_IP')) { $e['PROXMOX_IP'] } else { '' }

    $pw = Read-SecretFile $ProxmoxPasswordFile
    if (-not $pw) { $pw = $env:LPVE_PROXMOX_PASSWORD }
    if (-not $pw) {
        if ($e.ContainsKey('PROXMOX_PASSWORD') -and $e['PROXMOX_PASSWORD'] -and -not $Reconfigure) {
            $pw = $e['PROXMOX_PASSWORD']; Write-Info 'keeping the Proxmox password already in backend\.env'
        } elseif ($DryRun -and -not $script:Interactive) { $pw = '(dry-run)' }
        else {
            $pw = Read-Secret "Password of $pveUser (not shown)"
            if (-not $pw) { Stop-Install 'the Proxmox password is required: -ProxmoxPasswordFile F, $env:LPVE_PROXMOX_PASSWORD, or run interactively' }
        }
    }
    $u = [ordered]@{
        PROXMOX_HOST = $script:PveHost; PROXMOX_PORT = $pvePort
        PROXMOX_API = "https://$($script:PveHost):$pvePort/api2/json"
        PROXMOX_USER = $pveUser; PROXMOX_USER_REALM = $pveRealm
        PROXMOX_PASSWORD = $pw; VERIFY_SSL = $ssl
    }
    if ($script:PveIp) { $u['PROXMOX_IP'] = $script:PveIp }
    Set-EnvValues $BackendEnv $u
    Write-Ok "Proxmox: $pveUser at https://$($script:PveHost):$pvePort (verify TLS: $ssl)"
    if ($script:PveHost -ne $PveName) { Write-Info "Note: parts of the backend still use $PveName; that name must resolve to your Proxmox host too." }
}

function Confirm-PveName {
    try { [void][Net.Dns]::GetHostAddresses($PveName); Write-Ok "$PveName resolves"; return } catch { }
    $ip = $script:PveIp
    if (-not $ip) {
        if ($script:PveHost -match '^\d+\.\d+\.\d+\.\d+$') { $ip = $script:PveHost }
        else { try { $ip = ([Net.Dns]::GetHostAddresses($script:PveHost) | Where-Object { $_.AddressFamily -eq 'InterNetwork' } | Select-Object -First 1).IPAddressToString } catch { } }
    }
    if ($AddHostsEntry) {
        if (-not $ip) { Stop-Install "-AddHostsEntry needs -ProxmoxIp (can't resolve $($script:PveHost))" }
        Invoke-Run "add '$ip $PveName' to $HostsFile" { Add-Content -LiteralPath $HostsFile -Value "$ip $PveName   # Local-PVE installer" -Encoding ASCII }
        Write-Ok "added '$ip $PveName' to the hosts file"
    } else {
        $hint = if ($ip) { " (would add $ip)" } else { '' }
        Write-Warn "$PveName does not resolve here. Parts of the backend still use it: add it to DNS, or re-run with -AddHostsEntry$hint."
    }
}

# -- database ----------------------------------------------------------------
function Resolve-DbMode {
    $haveUrl = [bool](Get-EnvValue $BackendEnv 'DATABASE_URL')
    $mode = $Database
    $script:DatabaseUrlIn = Read-SecretFile $DatabaseUrlFile
    if (-not $script:DatabaseUrlIn) { $script:DatabaseUrlIn = $env:LPVE_DATABASE_URL }
    if ($script:DatabaseUrlIn) {
        if ($mode -eq 'local') { Stop-Install '-DatabaseUrlFile goes with -Database existing' }
        $mode = 'existing'
    }
    if (-not $mode) {
        if ($haveUrl -and -not $Reconfigure) { $mode = 'keep' }
        elseif (Read-YesNo 'Install PostgreSQL on this PC and create the database? (no = use an existing server)' $true) { $mode = 'local' }
        else { $mode = 'existing' }
    }
    if ($mode -eq 'existing' -and -not $script:DatabaseUrlIn) {
        if ($haveUrl -and -not $Reconfigure) { $mode = 'keep' }
        elseif ($DryRun -and -not $script:Interactive) { $script:DatabaseUrlIn = 'postgresql+asyncpg://dry:run@db:5432/local_pve' }
        else {
            Write-Info 'Format: postgresql+asyncpg://USER:PASSWORD@HOST:5432/DATABASE (special characters URL-encoded)'
            $script:DatabaseUrlIn = Read-Secret 'DATABASE_URL (not shown)'
            if (-not $script:DatabaseUrlIn) { Stop-Install 'an existing database needs -DatabaseUrlFile F or $env:LPVE_DATABASE_URL (or run interactively)' }
        }
    }
    if ($script:DatabaseUrlIn) {
        if ($script:DatabaseUrlIn -match '^postgres(ql)?://') { $script:DatabaseUrlIn = 'postgresql+asyncpg://' + ($script:DatabaseUrlIn -replace '^[a-z]+://', '') }
        if ($script:DatabaseUrlIn -notmatch '^postgresql\+asyncpg://') { Stop-Install 'DATABASE_URL must start with postgresql+asyncpg:// (or postgresql://)' }
    }
    if (-not $script:DbNameV) { $script:DbNameV = if ($DbName) { $DbName } else { 'local_pve' } }
    if (-not $script:DbUserV) { $script:DbUserV = if ($DbUser) { $DbUser } else { 'lpve' } }
    foreach ($n in @($script:DbNameV, $script:DbUserV)) {
        if ($n -cnotmatch '^[a-z_][a-z0-9_]{0,62}$') { Stop-Install "database and user names: lowercase letters, digits and _ ($n)" }
    }
    return $mode
}

function Get-PgBin {
    $svc = Get-Service -Name 'postgresql*' -ErrorAction SilentlyContinue | Sort-Object Name -Descending | Select-Object -First 1
    $dirs = @(Get-ChildItem -Path (Join-Path $env:ProgramFiles 'PostgreSQL') -Directory -ErrorAction SilentlyContinue |
              Sort-Object { [int]($_.Name -replace '\D', '0') } -Descending)
    foreach ($d in $dirs) { $b = Join-Path $d.FullName 'bin'; if (Test-Path (Join-Path $b 'psql.exe')) { return @{ bin = $b; service = $svc } } }
    return @{ bin = $null; service = $svc }
}

function Invoke-Psql([string]$PgBin, [string]$SuperPw, [string[]]$Arguments, [string]$Sql) {
    $psql = Join-Path $PgBin 'psql.exe'
    $old = $env:PGPASSWORD; $env:PGPASSWORD = $SuperPw; $env:PGCLIENTENCODING = 'UTF8'
    try {
        $base = @('-X', '-q', '-v', 'ON_ERROR_STOP=1', '-h', '127.0.0.1', '-U', 'postgres', '-d', 'postgres')
        if ($Sql) { $r = $Sql | & $psql @base @Arguments } else { $r = & $psql @base @Arguments }
        if ($LASTEXITCODE -ne 0) { Stop-Install 'psql failed (see above); is the postgres password right?' }
        return $r
    } finally { $env:PGPASSWORD = $old }
}

function Install-LocalDatabase {
    Write-Step "PostgreSQL: local server, database '$($script:DbNameV)', user '$($script:DbUserV)'"
    $pg = Get-PgBin
    $superPw = $null
    if (-not $pg.bin) {
        if ($SkipPrereqs) { Stop-Install 'PostgreSQL is not installed (and -SkipPrereqs was given)' }
        # A server this script installs itself: generate its superuser password and keep it in a file
        $superPw = New-Password
        Write-Info "installing PostgreSQL 16; the generated password of its 'postgres' superuser goes to $PgSuperFile (Administrators only)"
        if (-not $DryRun) {
            New-Item -ItemType Directory -Force -Path $StateDir | Out-Null
            [IO.File]::WriteAllText($PgSuperFile, $superPw + "`n")
            Protect-File $PgSuperFile
        }
        # The EDB installer takes the password as an option; winget passes it through --override.
        Install-WingetPackage 'PostgreSQL.PostgreSQL.16' @('--override', "--mode unattended --unattendedmodeui none --superpassword $superPw --serverport 5432 --disable-components stackbuilder")
        $pg = Get-PgBin
        if (-not $pg.bin -and -not $DryRun) { Stop-Install 'PostgreSQL was installed but psql.exe was not found under Program Files\PostgreSQL' }
        if ($DryRun) { $pg = @{ bin = 'C:\Program Files\PostgreSQL\16\bin'; service = $null } }
    } else {
        Write-Info "PostgreSQL found: $($pg.bin)"
        if ($pg.service -and $pg.service.Status -ne 'Running') { Invoke-Run "start service $($pg.service.Name)" { Start-Service $pg.service.Name } }
        $superPw = Read-SecretFile $PostgresSuperPasswordFile
        if (-not $superPw) { $superPw = $env:LPVE_PG_SUPERPASSWORD }
        if (-not $superPw -and (Test-Path -LiteralPath $PgSuperFile)) { $superPw = Read-SecretFile $PgSuperFile }
        if (-not $superPw) {
            if ($DryRun -and -not $script:Interactive) { $superPw = '(dry-run)' }
            else {
                $superPw = Read-Secret "Password of the PostgreSQL superuser 'postgres' (not shown)"
                if (-not $superPw) { Stop-Install "creating the database needs the 'postgres' password: -PostgresSuperPasswordFile F or `$env:LPVE_PG_SUPERPASSWORD" }
            }
        }
    }

    # the app user's password: parameter > the one in backend\.env (same user, this PC) > generated
    $dbPw = Read-SecretFile $DbPasswordFile
    if (-not $dbPw) { $dbPw = $env:LPVE_DB_PASSWORD }
    if (-not $dbPw) {
        $parts = Get-DatabaseUrlParts (Get-EnvValue $BackendEnv 'DATABASE_URL')
        if ($parts -and $parts.user -eq $script:DbUserV -and $parts.host -in @('127.0.0.1', 'localhost', '[::1]') -and $parts.password) {
            $dbPw = $parts.password; Write-Info 'reusing the database password in backend\.env'
        } else { $dbPw = New-Password; $script:GeneratedDbPassword = $true }
    }

    $lit = "'" + $dbPw.Replace("'", "''") + "'"
    $u = $script:DbUserV; $n = $script:DbNameV
    if ($DryRun) {
        Write-Host "    [dry-run] CREATE ROLE `"$u`" LOGIN PASSWORD '****' and CREATE DATABASE `"$n`" OWNER `"$u`" (if missing)"
    } else {
        $i = 0
        while ($true) {
            if (Test-NativeQuiet (Join-Path $pg.bin 'pg_isready.exe') @('-q', '-h', '127.0.0.1')) { break }
            $i++; if ($i -ge 30) { Stop-Install 'PostgreSQL is not answering on 127.0.0.1:5432' }
            Start-Sleep -Seconds 1
        }
        $roleExists = [string](Invoke-Psql $pg.bin $superPw @('-tAc', "SELECT 1 FROM pg_roles WHERE rolname = '$u'") $null)
        $dbExists = [string](Invoke-Psql $pg.bin $superPw @('-tAc', "SELECT 1 FROM pg_database WHERE datname = '$n'") $null)
        if ($roleExists.Trim() -eq '1') {
            if ($ResetDbPassword) { Invoke-Psql $pg.bin $superPw @() "ALTER ROLE `"$u`" WITH LOGIN PASSWORD $lit;" | Out-Null; Write-Info "set a new password for '$u'" }
            elseif ($script:GeneratedDbPassword) { Stop-Install "the database user '$u' already exists and backend\.env doesn't have its password: use -DbPasswordFile F, -ResetDbPassword or another -DbUser" }
            else { Write-Info "user '$u' exists (password checked at the end)" }
        } else {
            Invoke-Psql $pg.bin $superPw @() "CREATE ROLE `"$u`" WITH LOGIN PASSWORD $lit;" | Out-Null
            Write-Ok "created database user '$u'"
        }
        if ($dbExists.Trim() -eq '1') { Write-Info "database '$n' exists" }
        else { Invoke-Psql $pg.bin $superPw @() "CREATE DATABASE `"$n`" OWNER `"$u`";" | Out-Null; Write-Ok "created database '$n'" }
    }
    Set-EnvValues $BackendEnv ([ordered]@{ DATABASE_URL = (New-DatabaseUrl $u $dbPw '127.0.0.1' 5432 $n) })
    if ($script:GeneratedDbPassword) { Write-Ok "generated a password for '$u'; saved in $BackendEnv (inside DATABASE_URL)" }
}

# -- backend, frontend -------------------------------------------------------
function Install-Backend {
    Write-Step 'Backend: Python virtual environment and packages'
    $ok = $false
    if (Test-Path -LiteralPath $VenvPy) { $ok = [bool](Test-PythonOk $VenvPy) }
    if ($ok) { Write-Info "reusing $Venv" }
    else {
        if (Test-Path -LiteralPath $Venv) { Write-Warn "$Venv is broken or too old: recreating it"; Invoke-Run "remove $Venv" { Remove-Item -Recurse -Force -LiteralPath $Venv } }
        Invoke-Native 'creating the venv' $script:Python @('-m', 'venv', $Venv)
    }
    Invoke-Native 'pip upgrade' $VenvPy @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '--upgrade', 'pip')
    Invoke-Native 'pip install' $VenvPy @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', (Join-Path $BackendDir 'requirements.txt'))
    Write-Ok 'backend packages installed'
}

function Get-PublicHost {
    if ($PublicHost) { return $PublicHost }
    try {
        $r = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction Stop | Sort-Object RouteMetric | Select-Object -First 1
        $ip = Get-NetIPAddress -InterfaceIndex $r.ifIndex -AddressFamily IPv4 -ErrorAction Stop | Select-Object -First 1
        if ($ip) { return $ip.IPAddress }
    } catch { }
    return $env:COMPUTERNAME.ToLower()
}

function Set-WebConfig([string]$WebMode, [int]$Port, [string]$HostName) {
    if (-not $script:ApiBaseV) { $script:ApiBaseV = "http://${HostName}:$BackendPort" }
    $u = [ordered]@{ BACKEND_PUBLIC_PORT = [string]$BackendPort }
    if ($script:ApiBaseV -match '^https?://') {
        $hosts = New-Object System.Collections.Generic.List[string]
        foreach ($h in @('localhost', '127.0.0.1', $env:COMPUTERNAME.ToLower(), $HostName)) { if ($h -and -not $hosts.Contains($h)) { $hosts.Add($h) } }
        try {
            foreach ($a in Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop) {
                if ($a.IPAddress -notlike '169.254.*' -and -not $hosts.Contains($a.IPAddress)) { $hosts.Add($a.IPAddress) }
            }
        } catch { }
        $suffix = if ($Port -eq 80) { '' } else { ":$Port" }
        $origins = @($hosts | ForEach-Object { "http://$_$suffix" }) + @('http://localhost:5173', 'http://localhost:5174')
        $u['CORS_ORIGINS'] = ($origins -join ',')
    }
    if ($AgentServerUrl) { $u['AGENT_SERVER_URL'] = $AgentServerUrl }
    Set-EnvValues $BackendEnv $u
}

function Build-Frontend {
    if ($SkipBuild) { Write-Info 'skipping the frontend build (-SkipBuild)'; return }
    Write-Step "Frontend: npm ci and npm run build (VITE_API_BASE=$($script:ApiBaseV))"
    $lock = Join-Path $FrontendDir 'package-lock.json'
    $stamp = Join-Path $FrontendDir 'node_modules\.package-lock.json'
    Push-Location $FrontendDir
    try {
        if (-not $CleanBuild -and (Test-Path $stamp) -and ((Get-Item $stamp).LastWriteTime -gt (Get-Item $lock).LastWriteTime)) {
            Write-Info 'node_modules is up to date with package-lock.json (-CleanBuild reinstalls it)'
        } else {
            Invoke-Native 'npm ci' 'npm.cmd' @('ci', '--no-audit', '--no-fund')
        }
        $old = $env:VITE_API_BASE; $env:VITE_API_BASE = $script:ApiBaseV
        try { Invoke-Native 'npm run build' 'npm.cmd' @('run', 'build') } finally { $env:VITE_API_BASE = $old }
    } finally { Pop-Location }
    if (-not $DryRun -and -not (Test-Path (Join-Path $FrontendDir 'dist\index.html'))) { Stop-Install 'the build left no frontend\dist\index.html' }
    Write-Ok 'frontend built into frontend\dist'
}

# -- scheduled tasks ---------------------------------------------------------
function Register-LpveTask([string]$Name, [string]$Exe, [string]$Arguments, [string]$WorkDir, [string]$Description) {
    if ($DryRun) { Write-Host "    [dry-run] scheduled task $TaskPath$Name : `"$Exe`" $Arguments"; return }
    $action = New-ScheduledTaskAction -Execute $Exe -Argument $Arguments -WorkingDirectory $WorkDir
    # at boot (30 s later, so PostgreSQL is up), then every 2 minutes: a stopped task starts
    # again; a running one is left alone (IgnoreNew). That is the restart-on-crash.
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT30S'
    $trigger.Repetition = (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 2)).Repetition
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1)
    if ($ServiceAccount -eq 'System') {
        $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    } else {
        # S4U: runs as you whether or not you're signed in, without storing your password
        $principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType S4U -RunLevel Limited
    }
    $existing = Get-ScheduledTask -TaskPath $TaskPath -TaskName $Name -ErrorAction SilentlyContinue
    if ($existing) { Stop-ScheduledTask -TaskPath $TaskPath -TaskName $Name -ErrorAction SilentlyContinue }
    Register-ScheduledTask -TaskPath $TaskPath -TaskName $Name -Action $action -Trigger $trigger -Settings $settings `
        -Principal $principal -Description $Description -Force | Out-Null
    Start-ScheduledTask -TaskPath $TaskPath -TaskName $Name
    Write-Ok "scheduled task $TaskPath$Name (runs as $($principal.UserId))"
}

function Wait-Http([string]$Url, [int]$Seconds) {
    for ($i = 0; $i -lt $Seconds; $i++) {
        # any HTTP answer (even 404) means it's listening
        try { [void](Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 3); return $true }
        catch { if ($_.Exception.PSObject.Properties['Response'] -and $_.Exception.Response) { return $true } }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Install-Services([string]$WebMode, [int]$Port) {
    if ($NoService) {
        Write-Step 'Services'
        Write-Info 'not registering scheduled tasks. Start the backend with:'
        Write-Info "  cd `"$BackendDir`"; .\.venv\Scripts\python.exe -m uvicorn main:app --host $BackendBind --port $BackendPort"
        if ($WebMode -eq 'python') { Write-Info "and the frontend with:  `"$VenvPy`" `"$InstallDir\serve_frontend.py`" --port $Port" }
        return
    }
    Write-Step 'Scheduled tasks'
    Register-LpveTask 'Backend' $VenvPy "-m uvicorn main:app --host $BackendBind --port $BackendPort --timeout-graceful-shutdown 5" $BackendDir 'Local-PVE backend (FastAPI)'
    if ($WebMode -eq 'python') {
        Register-LpveTask 'Web' $VenvPy "`"$InstallDir\serve_frontend.py`" --root `"$FrontendDir\dist`" --port $Port" $FrontendDir 'Local-PVE frontend (static files)'
    } elseif (Get-ScheduledTask -TaskPath $TaskPath -TaskName 'Web' -ErrorAction SilentlyContinue) {
        Invoke-Run 'remove scheduled task Web' { Unregister-ScheduledTask -TaskPath $TaskPath -TaskName 'Web' -Confirm:$false }
    }
    if ($OpenFirewall) {
        foreach ($r in @(@{ n = 'Local-PVE Backend'; p = $BackendPort }, @{ n = 'Local-PVE Web'; p = $Port })) {
            if ($r.n -eq 'Local-PVE Web' -and $WebMode -ne 'python') { continue }
            Invoke-Run "firewall rule $($r.n) (TCP $($r.p))" {
                Get-NetFirewallRule -DisplayName $r.n -ErrorAction SilentlyContinue | Remove-NetFirewallRule
                New-NetFirewallRule -DisplayName $r.n -Direction Inbound -Protocol TCP -LocalPort $r.p -Action Allow -Profile Domain, Private | Out-Null
            }
        }
        Write-Ok 'Windows Firewall: inbound rules for the app (Domain and Private networks)'
    }
    if (-not $DryRun) {
        if (Wait-Http "http://127.0.0.1:$BackendPort/lpve-install-probe" 45) { Write-Ok "backend is up on port $BackendPort" }
        else { Write-Warn "the backend didn't answer within 45 s: run it by hand to see why (see -NoService above), and check $BackendDir\local-pve.log" }
        if ($WebMode -eq 'python') {
            if (Wait-Http "http://127.0.0.1:$Port/" 10) { Write-Ok "frontend answers on port $Port" } else { Write-Warn "nothing answers on port $Port yet" }
        }
    }
}

# -- Docker mode -------------------------------------------------------------
function Install-Docker {
    Write-Step 'Docker: checking docker and docker compose'
    $problem = $null
    if (-not (Get-Command docker.exe -ErrorAction SilentlyContinue)) { $problem = 'docker is not installed: install Docker Desktop (winget install Docker.DockerDesktop), start it, then re-run' }
    elseif (-not (Test-NativeQuiet 'docker.exe' @('compose', 'version'))) { $problem = "'docker compose' is missing: update Docker Desktop" }
    elseif (-not (Test-NativeQuiet 'docker.exe' @('info'))) { $problem = 'Docker is not running: start Docker Desktop and wait until it says "running"' }
    if ($problem) { if ($DryRun) { Write-Warn "$problem (dry-run: continuing)" } else { Stop-Install $problem } }
    else { Write-Ok ((& docker.exe compose version) | Select-Object -First 1) }

    Write-Step 'Docker: root .env (database, Silo)'
    $fresh = -not (Test-Path -LiteralPath $RootEnv)
    if ($fresh) {
        Invoke-Run 'copy .env.example to .env' { Copy-Item -LiteralPath (Join-Path $Repo '.env.example') -Destination $RootEnv; Protect-File $RootEnv }
        Write-Info 'created .env from .env.example'
    }
    $e = Read-EnvFile $RootEnv
    $user = $DbUser
    if (-not $user) { $user = if ($fresh -or -not $e.ContainsKey('POSTGRES_USER')) { 'lpve' } else { $e['POSTGRES_USER'] } }
    $pw = if ($e.ContainsKey('POSTGRES_PASSWORD')) { $e['POSTGRES_PASSWORD'] } else { '' }
    if ($pw -and $pw -ne 'your_password_here') { Write-Info 'keeping POSTGRES_PASSWORD (the database volume keeps its first password)' }
    else {
        $pw = Read-SecretFile $DbPasswordFile
        if (-not $pw) { $pw = $env:LPVE_DB_PASSWORD }
        if (-not $pw) { $pw = New-Password; $script:GeneratedDbPassword = $true }
    }
    $silo = Read-SecretFile $SiloPasswordFile
    if (-not $silo) { $silo = $env:LPVE_SILO_PASSWORD }
    if (-not $silo -and $e.ContainsKey('SILO_ROOT_PASSWORD') -and $e['SILO_ROOT_PASSWORD'] -and $e['SILO_ROOT_PASSWORD'] -ne 'change_me_8_or_more_chars') { $silo = $e['SILO_ROOT_PASSWORD'] }
    if (-not $silo) {
        if ($GenerateSiloPassword) { $silo = New-Password; Write-Info 'generated a Silo root password (-GenerateSiloPassword); it is in .env' }
        elseif ($DryRun -and -not $script:Interactive) { $silo = '(dry-run)' }
        else {
            while ($true) {
                $silo = Read-Secret 'Silo (S3) root password, 8+ characters (not shown)' -Confirm
                if (-not $silo) { Stop-Install 'SILO_ROOT_PASSWORD is required: -SiloPasswordFile F, $env:LPVE_SILO_PASSWORD, -GenerateSiloPassword, or run interactively' }
                if ($silo.Length -ge 8) { break }
                Write-Warn 'at least 8 characters'
            }
        }
    }
    if (-not $DryRun -and $silo.Length -lt 8) { Stop-Install 'the Silo password needs 8 or more characters' }
    $u = [ordered]@{ POSTGRES_USER = $user; POSTGRES_PASSWORD = $pw; SILO_ROOT_PASSWORD = $silo }
    if ($ProxmoxIp) { $u['PVE_IP'] = $ProxmoxIp }
    if ($AgentServerUrl) { $u['AGENT_SERVER_URL'] = $AgentServerUrl }
    Set-EnvValues $RootEnv $u
    if ($script:GeneratedDbPassword) { Write-Info "generated a password for the Docker database user '$user'; it is saved in $RootEnv (POSTGRES_PASSWORD)" }

    Set-ProxmoxConfig

    Write-Step 'Docker: docker compose up -d --build'
    Push-Location $Repo
    try { Invoke-Native 'docker compose' 'docker.exe' @('compose', 'up', '-d', '--build') } finally { Pop-Location }
    $h = Get-PublicHost
    Write-Step 'Done'
    Write-Info "App:          http://$h/"
    Write-Info "Backend:      http://${h}:8000  (agents connect here; it also shows the agent install page)"
    Write-Info "Silo console: http://${h}:9001"
    Write-Info 'Logs: docker compose logs -f backend    Stop: docker compose down'
    Write-Info 'First sign-in: a Proxmox admin (e.g. root@pam), then User Management -> Set up now.'
}

# -- uninstall ---------------------------------------------------------------
function Invoke-Uninstall {
    Write-Step 'Uninstalling Local-PVE scheduled tasks (backend\.env and the database stay)'
    foreach ($n in 'Backend', 'Web') {
        if (Get-ScheduledTask -TaskPath $TaskPath -TaskName $n -ErrorAction SilentlyContinue) {
            Invoke-Run "stop and remove task $TaskPath$n" {
                Stop-ScheduledTask -TaskPath $TaskPath -TaskName $n -ErrorAction SilentlyContinue
                Unregister-ScheduledTask -TaskPath $TaskPath -TaskName $n -Confirm:$false
            }
            Write-Ok "removed $TaskPath$n"
        }
    }
    foreach ($r in 'Local-PVE Backend', 'Local-PVE Web') {
        if (Get-NetFirewallRule -DisplayName $r -ErrorAction SilentlyContinue) {
            Invoke-Run "remove firewall rule $r" { Get-NetFirewallRule -DisplayName $r | Remove-NetFirewallRule }
            Write-Ok "removed firewall rule $r"
        }
    }
    if ($Purge) {
        foreach ($p in @($Venv, (Join-Path $FrontendDir 'node_modules'), (Join-Path $FrontendDir 'dist'))) {
            if (Test-Path -LiteralPath $p) { Invoke-Run "remove $p" { Remove-Item -Recurse -Force -LiteralPath $p } }
        }
        Write-Ok 'removed backend\.venv, frontend\node_modules and frontend\dist'
    }
    Write-Info 'Kept: backend\.env, the database and the installed programs (Python, Node.js, Git, PostgreSQL).'
    Write-Info "To remove a PostgreSQL this script installed: winget uninstall PostgreSQL.PostgreSQL.16 (its superuser password is in $PgSuperFile)."
    Write-Info "Docker install? Run 'docker compose down' in $Repo (add -v to delete its data volumes)."
}

# -- main --------------------------------------------------------------------
function Invoke-Main {
    if ($Rest) {
        if ($Rest | Where-Object { $_ -in @('--help', '-h', '/?', 'help') }) { Show-Usage; return }
        Stop-Install "unknown argument(s): $($Rest -join ' ') (see -Help)"
    }
    if ($Help) { Show-Usage; return }
    if ($DryRun) { Write-Info 'dry run: nothing will be changed' }
    if ($Uninstall) {
        if (-not (Test-Admin) -and -not $DryRun) { Stop-Install 'run it in an elevated PowerShell (Run as administrator)' }
        Invoke-Uninstall; return
    }
    if ($Docker) { Install-Docker; return }

    if (-not (Test-Admin) -and -not $DryRun) {
        Stop-Install 'run it in an elevated PowerShell (Run as administrator): it installs programs and registers scheduled tasks'
    }
    $webMode = if ($Web) { $Web } else { 'python' }
    $port = if ($WebPort) { $WebPort } else { 8080 }
    Write-Info "repo: $Repo   web: $webMode (port $port)   backend port: $BackendPort"
    $script:ApiBaseV = $ApiBase
    $dbMode = Resolve-DbMode
    Install-Prereqs $dbMode
    Set-ProxmoxConfig
    switch ($dbMode) {
        'local' { Install-LocalDatabase }
        'existing' { Write-Step 'Database: existing server'; Set-EnvValues $BackendEnv ([ordered]@{ DATABASE_URL = $script:DatabaseUrlIn }); Write-Ok 'DATABASE_URL written' }
        'keep' { Write-Step 'Database'; Write-Info 'keeping DATABASE_URL from backend\.env (-Database local|existing or -Reconfigure to change it)' }
    }
    Confirm-PveName
    Install-Backend
    $h = Get-PublicHost
    Set-WebConfig $webMode $port $h
    Build-Frontend
    Install-Services $webMode $port
    if (-not $DryRun) {
        Write-Step 'Checks'
        & $VenvPy $Helper check-db $BackendEnv | ForEach-Object { Write-Info $_ }
        if ($LASTEXITCODE -ne 0) { Write-Warn 'the backend exits at start-up while the database is unreachable' }
        & $VenvPy $Helper check-proxmox $BackendEnv | ForEach-Object { Write-Info $_ }
        if ($LASTEXITCODE -ne 0) { Write-Warn 'fix the Proxmox settings with -Reconfigure (sign-in needs Proxmox)' }
    }
    Write-Step 'Done'
    if ($webMode -eq 'python') { Write-Info "App:      http://${h}:$port/" } else { Write-Info "Frontend: built into frontend\dist (API base $($script:ApiBaseV)); serve it with your own web server" }
    Write-Info "Backend:  http://${h}:$BackendPort  (agents connect here; also the agent install page)"
    Write-Info "Settings: $BackendEnv. Re-run this script to apply changes; -Reconfigure asks again."
    if ($script:GeneratedDbPassword) { Write-Info "The generated database password is saved in $BackendEnv (inside DATABASE_URL)." }
    if (-not $OpenFirewall) { Write-Info "Other machines and agents: allow TCP $port and $BackendPort in Windows Firewall (or re-run with -OpenFirewall)." }
    Write-Info 'First sign-in: a Proxmox admin (e.g. root@pam), then User Management -> Set up now.'
    Write-Info 'Keep it on a trusted network: the backend has no authentication of its own yet (docs\SECURITY_AUDIT.md).'
}

try {
    Invoke-Main
} catch {
    Write-Host ''
    Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
