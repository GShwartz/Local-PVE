"""Phase 2 Windows actions: firewall profiles, registry, privacy toggles, installed apps (list/install/uninstall/
execute). Admin-only and audited. Firewall and winget go through PowerShell; registry/privacy use winreg.
"""

from __future__ import annotations

import base64
import json
import logging
import subprocess
from typing import Any

from .. import win_session, winreg_util
from ..dispatcher import JobContext
from ..protocol import ActionError

log = logging.getLogger(__name__)

CREATE_NO_WINDOW = 0x08000000


def _ps(script: str, timeout: float = 60) -> str:
    """Run PowerShell with an encoded command (no quoting headaches); return stdout. Raises on failure."""
    full = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'; " + script
    enc = base64.b64encode(full.encode("utf-16-le")).decode("ascii")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", enc],
            capture_output=True, text=True, timeout=timeout, creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ActionError("failed", f"PowerShell failed: {exc}") from None
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-300:]
        raise ActionError("failed", f"PowerShell exited {proc.returncode}: {tail}")
    return proc.stdout


def _ps_json(script: str, timeout: float = 60) -> Any:
    out = _ps(script, timeout).strip()
    if not out:
        return None
    try:
        return json.loads(out)
    except ValueError:
        raise ActionError("failed", "PowerShell did not return JSON") from None


# ── Firewall ──────────────────────────────────────────────────────────────────

def firewall_get_sync() -> dict[str, Any]:
    data = _ps_json(
        "Get-NetFirewallProfile -PolicyStore ActiveStore | "
        "Select-Object Name,@{n='Enabled';e={[bool]$_.Enabled}},"
        "@{n='Inbound';e={\"$($_.DefaultInboundAction)\"}},@{n='Outbound';e={\"$($_.DefaultOutboundAction)\"}} | "
        "ConvertTo-Json -Compress"
    )
    profiles = data if isinstance(data, list) else [data] if data else []
    return {"profiles": [{"name": p.get("Name"), "enabled": bool(p.get("Enabled")),
                          "inbound_default": p.get("Inbound"), "outbound_default": p.get("Outbound")}
                         for p in profiles]}


def firewall_set_sync(params: dict[str, Any]) -> dict[str, Any]:
    profile = params["profile"]
    sets = [f"-Name {profile}" if profile != "All" else "-All"]
    if params.get("enabled") is not None:
        sets.append(f"-Enabled {'True' if params['enabled'] else 'False'}")
    if params.get("inbound"):
        sets.append(f"-DefaultInboundAction {params['inbound']}")
    if params.get("outbound"):
        sets.append(f"-DefaultOutboundAction {params['outbound']}")
    if len(sets) == 1:
        raise ActionError("bad_params", "nothing to change")
    _ps("Set-NetFirewallProfile " + " ".join(sets))
    return firewall_get_sync()


async def firewall_get(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    return await asyncio.to_thread(firewall_get_sync)


def make_firewall_set():
    async def firewall_set(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        import asyncio
        log.warning("firewall.set %s", params)
        return await asyncio.to_thread(firewall_set_sync, params)
    return firewall_set


# ── Registry ──────────────────────────────────────────────────────────────────

async def registry_get(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    return await asyncio.to_thread(winreg_util.read_value, params["hive"], params["path"], params.get("name"))


async def registry_set(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    log.warning("registry.set %s\\%s %s", params["hive"], params["path"], params["name"])
    return await asyncio.to_thread(winreg_util.set_value, params["hive"], params["path"], params["name"],
                                   params["type"], params["value"])


async def registry_delete(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    log.warning("registry.delete %s\\%s %s", params["hive"], params["path"], params.get("name"))
    return await asyncio.to_thread(winreg_util.delete_value, params["hive"], params["path"], params.get("name"))


# ── Privacy toggles (registry-backed) ─────────────────────────────────────────
# Each setting is a boolean "enabled" meaning the data collection / feature is ON.

PRIVACY = {
    "telemetry": {
        "label": "Diagnostic data (telemetry)",
        "hive": "HKLM", "path": r"SOFTWARE\Policies\Microsoft\Windows\DataCollection", "name": "AllowTelemetry",
        "type": "dword", "on": 3, "off": 0,
    },
    "advertising_id": {
        "label": "Advertising ID",
        "hive": "HKLM", "path": r"SOFTWARE\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "name": "Enabled",
        "type": "dword", "on": 1, "off": 0,
    },
    "location": {
        "label": "Location access",
        "hive": "HKLM", "path": r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\location",
        "name": "Value", "type": "string", "on": "Allow", "off": "Deny",
    },
    "activity_history": {
        "label": "Activity history",
        "hive": "HKLM", "path": r"SOFTWARE\Policies\Microsoft\Windows\System", "name": "PublishUserActivities",
        "type": "dword", "on": 1, "off": 0,
    },
    "app_diagnostics": {
        "label": "App diagnostics",
        "hive": "HKLM", "path": r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\appDiagnostics",
        "name": "Value", "type": "string", "on": "Allow", "off": "Deny",
    },
}


def _privacy_state(spec: dict[str, Any]) -> bool | None:
    try:
        res = winreg_util.read_value(spec["hive"], spec["path"], spec["name"])
    except ActionError:
        return None  # not set -> unknown (OS default)
    return res["value"] == spec["on"]


def privacy_get_sync() -> dict[str, Any]:
    return {"settings": [{"key": k, "label": s["label"], "enabled": _privacy_state(s)} for k, s in PRIVACY.items()]}


def privacy_set_sync(params: dict[str, Any]) -> dict[str, Any]:
    spec = PRIVACY[params["setting"]]
    value = spec["on"] if params["enabled"] else spec["off"]
    winreg_util.set_value(spec["hive"], spec["path"], spec["name"], spec["type"], value)
    return privacy_get_sync()


async def privacy_get(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    return await asyncio.to_thread(privacy_get_sync)


async def privacy_set(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    log.warning("privacy.set %s=%s", params["setting"], params["enabled"])
    return await asyncio.to_thread(privacy_set_sync, params)


# ── Applications ──────────────────────────────────────────────────────────────

def apps_list_sync() -> dict[str, Any]:
    script = (
        "$paths=@("
        "'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
        "'HKLM:\\SOFTWARE\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
        "'HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*');"
        "Get-ItemProperty $paths -ErrorAction SilentlyContinue | "
        "Where-Object { $_.DisplayName -and -not $_.SystemComponent } | "
        "Select-Object @{n='name';e={$_.DisplayName}},@{n='version';e={\"$($_.DisplayVersion)\"}},"
        "@{n='publisher';e={\"$($_.Publisher)\"}},@{n='id';e={$_.PSChildName}},"
        "@{n='uninstall';e={\"$($_.UninstallString)\"}} | "
        "Sort-Object name -Unique | ConvertTo-Json -Compress"
    )
    data = _ps_json(script, timeout=90)
    apps = data if isinstance(data, list) else [data] if data else []
    return {"apps": apps, "count": len(apps)}


def apps_install_sync(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    wid = params["id"]
    ctx.emit("progress", f"winget install {wid}\n")
    code = _winget_stream(ctx, ["install", "--id", wid, "--exact", "--silent", "--accept-package-agreements",
                                "--accept-source-agreements", "--disable-interactivity"])
    return {"id": wid, "exit_code": code, "ok": code == 0}


def apps_uninstall_sync(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    wid = params["id"]
    ctx.emit("progress", f"winget uninstall {wid}\n")
    code = _winget_stream(ctx, ["uninstall", "--id", wid, "--exact", "--silent", "--disable-interactivity"])
    return {"id": wid, "exit_code": code, "ok": code == 0}


def _winget_path() -> str:
    """Resolve winget. As the SYSTEM service the per-user WindowsApps shim is not on PATH, so look up the
    machine-wide App Installer under Program Files\\WindowsApps (newest version)."""
    import glob
    import os
    import shutil

    exe = shutil.which("winget")
    if exe and "WindowsApps" not in exe:  # a real exe, not the per-user alias shim
        return exe
    pf = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles", r"C:\Program Files")
    pattern = os.path.join(pf, "WindowsApps", "Microsoft.DesktopAppInstaller_*_x64__*", "winget.exe")
    matches = sorted(glob.glob(pattern))
    if matches:
        return matches[-1]
    if exe:
        return exe  # the shim; better than nothing
    raise ActionError("not_supported", "winget (App Installer) is not installed on this machine")


def _winget_stream(ctx: JobContext, args: list[str]) -> int:
    from .. import procs

    argv = [_winget_path(), *args]
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=CREATE_NO_WINDOW, text=True, encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ActionError("failed", f"could not start winget: {exc}") from None
    ctx.on_cancel(lambda: procs.kill_tree(proc.pid))
    assert proc.stdout is not None
    for line in proc.stdout:
        ctx.emit("stdout", line)
    proc.wait()
    return proc.returncode


def apps_execute_sync(params: dict[str, Any]) -> dict[str, Any]:
    path = params["path"]
    args = params.get("args", [])
    in_session = params.get("in_user_session", True)
    argv = [path, *args]
    if in_session:
        # Start in the logged-on user's session so a GUI app is visible to them.
        win_session.run_in_session(argv, wait=False, cwd=params.get("cwd"))
        return {"started": True, "in_user_session": True, "path": path}
    try:
        proc = subprocess.Popen(argv, creationflags=CREATE_NO_WINDOW, cwd=params.get("cwd"))
    except OSError as exc:
        raise ActionError("failed", f"could not start {path}: {exc}") from None
    return {"started": True, "in_user_session": False, "pid": proc.pid, "path": path}


async def apps_list(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    return await asyncio.to_thread(apps_list_sync)


def make_apps_install():
    async def apps_install(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        import asyncio
        log.warning("apps.install %s", params["id"])
        return await asyncio.to_thread(apps_install_sync, ctx, params)
    return apps_install


def make_apps_uninstall():
    async def apps_uninstall(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
        import asyncio
        log.warning("apps.uninstall %s", params["id"])
        return await asyncio.to_thread(apps_uninstall_sync, ctx, params)
    return apps_uninstall


async def apps_execute(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    log.warning("apps.execute %s", params["path"])
    return await asyncio.to_thread(apps_execute_sync, params)


# ── Security audit (Phase 3, read-only report) ───────────────────────────────

_AUDIT_PS = r"""
function Try-Get($b){ try { & $b } catch { $null } }
$r = [ordered]@{}
$os = Try-Get { Get-CimInstance Win32_OperatingSystem }
$r.os = if($os){ [ordered]@{ name=$os.Caption; version=$os.Version; build=$os.BuildNumber;
    installed=($os.InstallDate); last_boot=($os.LastBootUpTime);
    uptime_hours=[math]::Round(((Get-Date)-$os.LastBootUpTime).TotalHours,1) } } else { $null }
$hf = Try-Get { Get-HotFix | Sort-Object InstalledOn -Descending | Select-Object -First 1 }
$r.patch = if($hf){ [ordered]@{ last_hotfix=$hf.HotFixID; installed_on="$($hf.InstalledOn)" } } else { $null }
$r.firewall = Try-Get { Get-NetFirewallProfile -PolicyStore ActiveStore |
    ForEach-Object { [ordered]@{ name=$_.Name; enabled=[bool]$_.Enabled } } }
$ts = Try-Get { Get-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server' -ErrorAction Stop }
$nla = Try-Get { (Get-ItemProperty 'HKLM:\System\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp' -ErrorAction Stop).UserAuthentication }
$r.rdp = [ordered]@{ enabled = if($ts){ $ts.fDenyTSConnections -eq 0 } else { $null }; nla = if($nla -ne $null){ [bool]$nla } else { $null } }
$mp = Try-Get { Get-MpComputerStatus }
$r.defender = if($mp){ [ordered]@{ antivirus_enabled=[bool]$mp.AntivirusEnabled; realtime=[bool]$mp.RealTimeProtectionEnabled;
    signature_age_days=$mp.AntivirusSignatureAge; tamper_protection=[bool]$mp.IsTamperProtected } } else { $null }
$bl = Try-Get { Get-BitLockerVolume | ForEach-Object { [ordered]@{ mount=$_.MountPoint; protection="$($_.ProtectionStatus)"; encryption="$($_.EncryptionPercentage)" } } }
$r.bitlocker = $bl
$admins = Try-Get { Get-LocalGroupMember -Group 'Administrators' | ForEach-Object { "$($_.Name)" } }
$r.local_admins = $admins
$r.secure_boot = Try-Get { Confirm-SecureBootUEFI }
$ports = Try-Get { Get-NetTCPConnection -State Listen -ErrorAction Stop |
    Where-Object { $_.LocalAddress -notin '127.0.0.1','::1' } |
    Sort-Object LocalPort -Unique |
    ForEach-Object { $p = (Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue).ProcessName
        [ordered]@{ port=$_.LocalPort; address=$_.LocalAddress; process=$p } } | Select-Object -First 100 }
$r.listening_ports = $ports
$cbs = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'
$wu = Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired'
$pfro = $false
try { $pfro = [bool](Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager' -Name PendingFileRenameOperations -ErrorAction Stop).PendingFileRenameOperations } catch {}
$reasons = @(); if($cbs){$reasons+='ComponentBasedServicing'}; if($wu){$reasons+='WindowsUpdate'}; if($pfro){$reasons+='PendingFileRename'}
$r.pending_reboot = [ordered]@{ pending=($reasons.Count -gt 0); reasons=$reasons }
$r | ConvertTo-Json -Depth 5 -Compress
"""


def security_audit_sync() -> dict[str, Any]:
    data = _ps_json(_AUDIT_PS, timeout=120)
    if not isinstance(data, dict):
        raise ActionError("failed", "the audit did not produce a report")
    # Normalise single-item lists that ConvertTo-Json collapses to an object.
    for key in ("firewall", "bitlocker", "local_admins", "listening_ports"):
        v = data.get(key)
        if v is not None and not isinstance(v, list):
            data[key] = [v]
    return data


async def security_audit(ctx: JobContext, params: dict[str, Any]) -> dict[str, Any]:
    import asyncio
    return await asyncio.to_thread(security_audit_sync)
