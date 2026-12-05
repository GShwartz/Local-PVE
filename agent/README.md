# Local-PVE agent

A small service for Windows, Linux and macOS machines (usually Local-PVE VMs; macOS since 2.7.0, see
`docs/AGENTS_DESIGN.md` §15). It connects **out** to the Local-PVE
backend over a WebSocket and runs the admin actions the backend sends it: system info, processes, a remote
shell, screenshots, reboot, Windows Update, RDP, startup apps, AnyDesk and self-update.
The protocol and the action list are in `docs/AGENTS_DESIGN.md` §2–§3.

## Install

Create an enrollment token on the Local-PVE **Agents** page; it shows the install command for each OS.
The token is single-use by default and is not stored on the machine.

### Windows: `lpve-agent.exe` (recommended, no Python needed)
One self-contained exe (PyInstaller, Python 3.13 inside, about 10 MB). The backend serves it at
`/agents/download/lpve-agent.exe`, and the Agents page has a download button and the commands.
- **Double-click it:** it asks for the server URL and the token, asks for elevation (UAC) and installs.
- **Or from an administrator prompt:** `lpve-agent.exe install --server http://10.0.0.10:8000 --token <token>`
- **Or in one go** (administrator PowerShell; the Agents page fills in the server and the token):
  ```powershell
  $ProgressPreference = 'SilentlyContinue'; $f = Join-Path $env:TEMP 'lpve-agent.exe'; Invoke-WebRequest -UseBasicParsing -Uri 'http://10.0.0.10:8000/agents/download/lpve-agent.exe' -OutFile $f; & $f install --server 'http://10.0.0.10:8000' --token '<token>'
  ```

`install` copies the exe to `C:\Program Files\LocalPVE-Agent\lpve-agent.exe`, enrolls, and registers the
`LPVEAgent` service as `"…\lpve-agent.exe" service` (LocalSystem, automatic, restarts on failure). Run again
without `--token` it keeps the current enrollment (a reinstall or a manual upgrade). `lpve-agent.exe uninstall
[--keep-config]` removes the service, the folder and (unless kept) the config and log.
`agent.update` downloads the server's exe, checks its sha256 and that `new.exe --version` says the expected
version, renames the running exe to `lpve-agent.exe.old` (Windows allows renaming a running exe), puts the new one
in its place and restarts the service; the next start deletes the `.old` file.

The exe isn't code-signed: SmartScreen may warn on the first run (More info → Run anyway), and some antivirus
products flag PyInstaller one-file exes.

**Build it** (on Windows, from `agent/`): `powershell -ExecutionPolicy Bypass -File .\build_exe.ps1` → 
`dist\lpve-agent.exe` and `dist\lpve-agent.exe.json` (`{version, sha256, size, built_at}`; the backend serves the
exe only while the sidecar matches it). Rebuild after every agent change and bump `__version__` so agents can update.
`-DistPath build\dist-test` builds a test exe elsewhere without replacing the one the backend serves.

> **Not yet verified:** that the one-file exe starts as a service. A one-file PyInstaller exe runs as two processes
> (a launcher and the Python child), and some people report service error 1053 with that. If the first VM test
> fails that way, the plan is an installer exe that unpacks a one-folder build and registers that as the service.

### Windows with Python: `install-windows.ps1`
Elevated PowerShell; Python 3.11+ is installed with winget if missing:
```powershell
powershell -ExecutionPolicy Bypass -File install-windows.ps1 -Server http://10.0.0.5:8000 -Token <token>
```
**Linux** (root; needs `python3` >= 3.11 with `venv`, and systemd):
```bash
sudo bash install-linux.sh --server http://10.0.0.5:8000 --token <token>
```
**macOS** (`sudo`; needs Python 3.11+ from python.org or Homebrew, not Apple's 3.9 `/usr/bin/python3`):
```bash
sudo bash install-macos.sh --server http://10.0.0.5:8000 --token <token>
```
It runs the agent as the LaunchDaemon `com.localpve.agent`. For screenshots, give the Python it names at the end
**Screen Recording** permission (System Settings > Privacy & Security > Screen & System Audio Recording). Not yet
tried on a real Mac.

All three installers enroll, download the agent package from the backend with the new credentials (its sha256 is
checked against `/agents/package/info`), create a venv, write the config and start the service.
Options: `-Source <dir>` / `--source <dir>` installs from a local copy of this folder instead of downloading,
`-NoVerifyTls` / `--no-verify-tls` accepts a self-signed certificate, `-Insecure` / `--insecure` allows plain
`http://` to a public address.

| | Windows | Linux | macOS |
|---|---|---|---|
| Program | `C:\Program Files\LocalPVE-Agent\{app,venv}` | `/opt/lpve-agent/{app,venv}` | `/usr/local/lpve-agent/{app,venv}` |
| Config | `C:\ProgramData\LocalPVE-Agent\config.json` (SYSTEM + Administrators only) | `/etc/lpve-agent/config.json` (0600 root) | `/Library/Application Support/LocalPVE-Agent/config.json` (0600 root) |
| Log | `C:\ProgramData\LocalPVE-Agent\agent.log` (5 x 1 MB) | `/var/log/lpve-agent.log` (5 x 1 MB) | `/Library/Logs/LocalPVE-Agent/agent.log` (5 x 1 MB) |
| Service | `LPVEAgent` ("Local-PVE Agent"), LocalSystem, automatic, restarts on failure | `lpve-agent.service`, root, `Restart=always` | LaunchDaemon `com.localpve.agent`, root, `KeepAlive` |

`app\` holds the `lpve_agent` package; a `lpve_agent.pth` file in the venv's site-packages points at it.

## Uninstall
```powershell
powershell -ExecutionPolicy Bypass -File install-windows.ps1 -Uninstall
```
```bash
sudo bash install-linux.sh --uninstall
sudo bash install-macos.sh --uninstall
```
This removes the service, the program folder, the config and (Linux, macOS) the log. Also delete or disable the agent
in Local-PVE: that revokes its secret.

## Command line
```
python -m lpve_agent run [--foreground] [--config PATH] [--log-file PATH] [--debug] [--insecure]
python -m lpve_agent enroll --server URL --token TOKEN [--no-verify-tls] [--insecure] [--config PATH]
python -m lpve_agent install-service [--no-start]     (admin / root)
python -m lpve_agent uninstall-service                (admin / root)
python -m lpve_agent status
python -m lpve_agent tray [--log-file PATH] [--debug]  (Windows; the service starts it per session)
```
- `run` is what the service runs. `run --foreground` is for a hand-started agent in a user's console: it logs to
  stderr too, and the screenshot and AnyDesk run in that session directly. `agent.update` is not offered then.
- `enroll` writes the config (the token can come from `--token -` on stdin or `LPVE_ENROLL_TOKEN`, which keeps it
  out of the process list).
- `LPVE_AGENT_CONFIG` overrides the config path.
- The exe has the same `run`, `enroll` and `status` commands, plus `install` / `uninstall` instead of
  `install-service` / `uninstall-service`, and two internal ones: `service` (what the Service Control Manager
  starts) and `session-helper` (the screenshot helper started in the user's session). With no arguments it runs
  the interactive install.
- `tray` (Windows, exe and Python) is the system-tray icon; the service starts one in each logged-on session.

## How it works
- Connects to `ws(s)://<server>/ws/agent` with `Authorization: Bearer <agent_id>.<agent_secret>`, sends `hello`
  (OS, users, MACs, IPs, capabilities), then serves `request` frames. WebSocket ping every 20 s.
- Reconnects with backoff (1 s doubling to 60 s, +-20 % jitter). A 401 at the handshake or a 4401 close means the
  agent was revoked: it logs "credentials rejected" and waits 5 minutes.
- `hello` is sent again when the console user or the IPs change (at most once a minute).
- Every request runs as its own task; blocking work runs in threads. Output (`shell.run`, `winupdate.run`,
  `agent.update`, `anydesk.launch`) is streamed in `output` frames, at most 10 per second and 64 KB each.
  `cancel` kills the job's process tree. Each action also has an agent-side time limit behind the backend's deadline.
  When the connection drops, running jobs are cancelled.
- Windows service (session 0): `screenshot` and `anydesk.launch` run in the active console session through
  `WTSQueryUserToken` + `CreateProcessAsUser` (`python -m lpve_agent.session_helper`). No one logged on → `anydesk.launch` fails with
  `no_user_session`; `screenshot` runs the helper as SYSTEM in the console session instead and captures the sign-in
  screen (`Winlogon` desktop). The same SYSTEM retry, in the user's session, covers a UAC prompt or any other
  secure-desktop screen (2.6.2: the user's helper exits 4 when it can't open the input desktop). On Windows 11 a
  plain lock (Win+L) stays capturable from the user's session and shows the real lock screen.
- **Tray icon (Windows, 2.5.0; update policy + audit 2.5.1):** the service starts `lpve-agent.exe tray` (or `pythonw -m lpve_agent tray`) in every
  Active user session, console or RDP, with that user's token, and restarts it if it dies. The icon's dot shows the
  state (green connected, amber not connected, grey service not running); the menu has **About** (version, agent
  name and id, server, connection status), **Help** (a short text, then the server's page in the browser) and
  **Check for updates**. The tray only reads `C:\ProgramData\LocalPVE-Agent\tray-status.json` (the service writes
  it; users may read that one file, nothing else in the folder) and leaves requests in
  `C:\Users\Public\LocalPVE-Agent`; the **service** asks the server for the version and, on "Update now", runs the
  same update as `agent.update`. **2.5.1:** "Update now" is offered, and run, only when the server allows it for this
  agent (Settings → Agents, `tray.allow_update`, off by default; pushed with the config, enforced by the service);
  otherwise the tray says an update is available and to ask an administrator. Every tray-started update (done,
  failed or refused) is reported to the backend as an `event` frame and audited as `agent_tray_update` with the
  Windows user; unacknowledged events wait in `C:\ProgramData\LocalPVE-Agent\pending-events.json` and are re-sent
  after a reconnect (`docs/AGENTS_DESIGN.md` §3.7). The tray never sees the agent secret and never touches the exe. It quits when the
  service stops, and after an update the service starts the new version's tray. Its log:
  `%LOCALAPPDATA%\LocalPVE-Agent\tray.log`. Details: `docs/AGENTS_DESIGN.md` §13.

### Actions
`ping`, `sysinfo`, `processes.list`, `processes.kill`, `power.reboot`, `shell.run`, `screenshot`, `agent.update`,
and on Windows `winupdate.status`, `winupdate.run`, `rdp.status`, `rdp.enable`, `rdp.disable`, `startup.list`,
`startup.set`, `anydesk.launch`. Details beyond the contract:
- `processes.kill` refuses pid 0/1/4, the agent and its parent, and critical system processes by name
  (`csrss.exe`, `lsass.exe`, `wininit.exe`, … / `systemd`, `init`).
- `shell.run`: PowerShell gets the command as `-EncodedCommand` with UTF-8 output; cmd runs `cmd /d /s /c "…"`;
  Linux uses `bash -c` / `/bin/sh -c`. The command is the shell's script by design; `shell=True` is never used.
- `screenshot` takes an optional `monitor` (1 = primary, the default; 0 = all monitors as one image). The PNG is
  scaled to at most 1920 px wide, and further down until it fits the backend's 1 MB frame limit. Linux: X11
  (or XWayland) only; without `$DISPLAY` it is `not_supported` and not listed in `capabilities`.
- `winupdate.run` streams human-readable `progress` lines (`[1/3] KB5030219 …: downloading`).
- `rdp.*` find the "Remote Desktop Users" group by SID `S-1-5-32-555` and the firewall group by its resource
  string `@FirewallAPI.dll,-28752`, so they work on non-English Windows. Enabling opens the firewall group on all
  profiles.
- `startup.*` ids look like `HKCU_Run|<user SID>|OneDrive`; enable/disable writes the `StartupApproved` value the
  way Task Manager does.
- `anydesk.launch` with `install: true` downloads `https://download.anydesk.com/AnyDesk.exe`, checks its
  Authenticode signature (AnyDesk Software GmbH), installs it silently and starts it in the user's session.
- `agent.update` accepts only a same-origin URL (relative URLs resolve against the server), checks the version is
  newer and the sha256, unpacks next to `app\` (`app.new`), installs the requirements, swaps `app` → `app.old`,
  `app.new` → `app` and restarts the service.

## Security notes
- The agent is remote code execution by design, as SYSTEM / root. Only admins can send actions; every action is
  audited by the backend.
- The secret is only in the config file (restricted ACL / 0600) and is never logged; the log keeps at most the
  first 200 characters of a shell command and no command output.
- Use `https://` for anything beyond the lab: with plain `http://` the secret and all traffic cross the network
  unencrypted. The agent refuses `http://` to a public address unless `--insecure`.

## Development
```bash
cd agent
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt     # Linux: .venv/bin/python
.venv/Scripts/python -m pytest
```
The tests are offline: a fake `websockets` backend on a free localhost port, fakes for the registry, COM,
groups, Windows Update and AnyDesk, and a temporary install tree for the self-update. The only real process they
kill is a dummy they start.

`tests/manual_readonly_run.py [--with-winupdate]` runs the real agent in the foreground against a fake backend and
sends only read-only requests (ping, sysinfo, processes.list, startup.list, rdp.status, winupdate.status,
screenshot, harmless shell commands, killing its own dummy process).
