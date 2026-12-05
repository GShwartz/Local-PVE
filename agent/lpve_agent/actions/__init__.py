"""The action table for this machine (contract §3.3)."""

from __future__ import annotations

import sys
from typing import Any

from .. import params as P
from ..dispatcher import ActionSpec
from ..runtime import Runtime
from . import common

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"


def _shell_timeout(params: dict[str, Any]) -> float:
    # shell.run kills on its own timeout; this is only the safety net behind it.
    return float(params.get("timeout_s", P.SHELL_TIMEOUT_DEFAULT)) + 30


def _script_timeout(params: dict[str, Any]) -> float:
    return float(params.get("timeout_s", P.SHELL_TIMEOUT_DEFAULT)) + 60


def _softwareupdate_install_timeout(params: dict[str, Any]) -> float:
    from .macos import SOFTWAREUPDATE_INSTALL_TIMEOUT_S

    return SOFTWAREUPDATE_INSTALL_TIMEOUT_S + 300


def _message_timeout(params: dict[str, Any]) -> float:
    # A popup with no timeout (0) waits for the user; cap the agent-side net at a day.
    return float(params.get("timeout_s") or 86400) + 60


# The job ends once the tunnel is paired; the tunnel itself outlives it (remote desktop design §16.4.1).
RDP_TUNNEL_TIMEOUT_S = 25


def _can_host_rdp(windows_module: Any) -> bool:
    from ..rdp_pure import can_host

    try:
        return can_host(windows_module.edition_info().get("edition"))
    except Exception:
        return True  # unknown edition: offer it; rdp.tunnel checks again and answers not_supported on Home


def build_actions(runtime: Runtime, *, windows: bool = IS_WINDOWS, macos: bool | None = None) -> dict[str, ActionSpec]:
    """The actions this machine offers (they become ``capabilities`` in ``hello``). ``macos`` defaults to "this is a
    Mac" when ``windows`` is false; the tests pass both to build another OS's table."""
    macos = (IS_MACOS if macos is None else macos) and not windows
    specs = [
        ActionSpec("ping", common.ping, P.no_params, 10),
        ActionSpec("processes.list", common.processes_list, P.no_params, 60),
        ActionSpec("processes.kill", common.processes_kill, P.processes_kill, 30),
        ActionSpec("power.reboot", common.power_reboot, P.power_reboot, 30),
        ActionSpec("shell.run", common.shell_run, P.make_shell_run(windows, macos), _shell_timeout),
        # Phase 1: files and scripts (every OS; transfers go through the backend).
        ActionSpec("fs.list", common.fs_list, P.fs_list, 60),
        ActionSpec("fs.read", common.make_fs_read(runtime), P.fs_read, 300),
        ActionSpec("fs.write", common.make_fs_write(runtime), P.fs_write, 300),
        ActionSpec("script.run", common.make_script_run(runtime), P.script_run, _script_timeout),
        # Phase 3: network device scan (every OS)
        ActionSpec("net.scan", common.net_scan, P.net_scan, 120),
    ]
    if runtime.can_self_update:
        specs.append(ActionSpec("agent.update", common.make_agent_update(runtime), P.agent_update, 900))

    if windows:
        from . import windows as W

        specs += [
            ActionSpec("sysinfo", common.make_sysinfo(W.sysinfo_extra), P.no_params, 150),
            ActionSpec("screenshot", W.make_screenshot(runtime), P.screenshot, 60),
            ActionSpec("winupdate.status", W.winupdate_status, P.no_params, 600),
            ActionSpec("winupdate.run", W.winupdate_run, P.winupdate_run, 2 * 3600 + 300),
            ActionSpec("rdp.status", W.rdp_status, P.no_params, 60),
            ActionSpec("rdp.enable", W.rdp_enable, P.rdp_enable, 60),
            ActionSpec("rdp.disable", W.rdp_disable, P.no_params, 60),
            ActionSpec("startup.list", W.startup_list, P.no_params, 60),
            ActionSpec("startup.set", W.startup_set, P.startup_set, 60),
            ActionSpec("anydesk.launch", W.make_anydesk(runtime), P.anydesk_launch, 600),
            # Phase 1: popup with acknowledgement (user session)
            ActionSpec("message.show", W.make_message_show(runtime), P.message_show, _message_timeout),
        ]
        # Remote desktop tunnel (agent 2.6.0): only where the edition can host RDP (not Home), read once at start.
        if _can_host_rdp(W):
            specs.append(ActionSpec("rdp.tunnel", W.make_rdp_tunnel(runtime), P.rdp_tunnel, RDP_TUNNEL_TIMEOUT_S))
        from . import windows_system as WS
        specs += [
            # Phase 2: system control
            ActionSpec("firewall.get", WS.firewall_get, P.no_params, 60),
            ActionSpec("firewall.set", WS.make_firewall_set(), P.firewall_set, 60),
            ActionSpec("registry.get", WS.registry_get, P.registry_get, 60),
            ActionSpec("registry.set", WS.registry_set, P.registry_set, 60),
            ActionSpec("registry.delete", WS.registry_delete, P.registry_delete, 60),
            ActionSpec("privacy.get", WS.privacy_get, P.no_params, 60),
            ActionSpec("privacy.set", WS.privacy_set, P.privacy_set, 60),
            ActionSpec("apps.list", WS.apps_list, P.no_params, 120),
            ActionSpec("apps.install", WS.make_apps_install(), P.apps_install, 1800),
            ActionSpec("apps.uninstall", WS.make_apps_uninstall(), P.apps_uninstall, 1800),
            ActionSpec("apps.execute", WS.apps_execute, P.apps_execute, 60),
            # Phase 3: security audit (read-only report)
            ActionSpec("security.audit", WS.security_audit, P.no_params, 150),
        ]
    elif macos:
        from . import macos as M

        specs += [
            ActionSpec("sysinfo", common.make_sysinfo(M.sysinfo_extra), P.no_params, 150),
            # screencapture / osascript in the console user's session (launchctl asuser); no_user_session otherwise.
            ActionSpec("screenshot", M.make_screenshot(runtime), P.screenshot, 60),
            ActionSpec("message.show", M.make_message_show(runtime), P.message_show, _message_timeout),
            # Same names and result shapes as on Windows, so the existing cards work.
            ActionSpec("startup.list", M.startup_list, P.no_params, 60),
            ActionSpec("startup.set", M.startup_set, P.startup_set, 60),
            ActionSpec("firewall.get", M.firewall_get, P.no_params, 60),
            ActionSpec("firewall.set", M.firewall_set, P.firewall_set_macos, 60),
            ActionSpec("security.audit", M.security_audit, P.no_params, 150),
            # macOS only
            ActionSpec("softwareupdate.list", M.softwareupdate_list, P.no_params, 900),
            ActionSpec("softwareupdate.install", M.softwareupdate_install, P.softwareupdate_install,
                       _softwareupdate_install_timeout),
        ]
    else:
        from . import linux as L

        specs.append(ActionSpec("sysinfo", common.make_sysinfo(L.sysinfo_extra), P.no_params, 60))
        if L.has_display():
            specs.append(ActionSpec("screenshot", L.screenshot, P.screenshot, 60))
    return {spec.name: spec for spec in specs}
