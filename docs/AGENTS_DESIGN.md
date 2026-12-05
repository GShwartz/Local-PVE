# Local-PVE agents, Remote SSH and RDP: design and contract

Status: **built on branch `Agents`** (2026-12-04). The parts are `agent/` (the program that runs on a machine),
`backend/` (hub, REST, SSH relay) and `frontend/` (tables, pages, terminal windows). §8 lists where the build differs from
or adds to the contract below; when they disagree, §8 wins.

The old client (`docs/HandsOffWeb-Client/`, read-only reference, gitignored) was a Windows-only reverse TCP client with
no auth. Its commands map to the new actions as follows:

| Old command | New action | Notes |
|---|---|---|
| `alive` | `ping` | plus WebSocket ping/pong |
| `si` | `sysinfo` | structured JSON; Windows also returns the raw `systeminfo` text |
| `lr` | part of `hello` and `sysinfo` (`boot_time`) | |
| `tasks` (+ kill) | `processes.list`, `processes.kill` | |
| `screen` | `screenshot` | Windows: captured in the active user session (see §2.4) |
| `restart` | `power.reboot` | |
| `anydesk` | `anydesk.launch` (Windows) | launches in the active user session; installs only when `install: true` |
| `update` (`updater.exe`) | `agent.update` | self-update from the backend's package (§3.6) |
| `maintenance` | not ported | its module and `maintenance.ps1` are missing from the clone |
| `exit` | connection close | |

## 1. Decisions (made by the user, 2026-12-04)
- Agent code lives in `agent/` at the repo root. The clone stays a read-only reference.
- **Agent actions are admin-only.** The backend checks the caller's ticket and role on every action. Operators and viewers
  may read the agents list and the agent detail (`sysinfo` results cached from `hello`), nothing else.
- **Remote SSH** asks for credentials each time (username + password, or a pasted private key with optional passphrase).
  Nothing is stored. The backend relays SSH over a WebSocket (asyncssh ↔ xterm.js).
- **RDP button: plan only.** The ⋮ menu shows a disabled "Remote Desktop" item for Windows VMs with a "coming soon"
  tooltip. The design for the build-out is §6.

## 2. The agent (`agent/`)
### 2.1 Layout
```
agent/
  README.md                    install, config, uninstall, security notes
  requirements.txt             pinned; pywin32 only on Windows (environment marker)
  lpve_agent/
    __init__.py                __version__ = "2.0.0"
    __main__.py                python -m lpve_agent [run|enroll|install-service|uninstall-service|status]
    config.py                  load/save config (see 2.2)
    connection.py              WebSocket client, reconnect with backoff (1 s → 60 s, jitter)
    protocol.py                message types (§3.3)
    dispatcher.py              action name → handler, capability list, job/streaming plumbing
    actions/common.py          ping, sysinfo, processes.*, power.reboot, shell.run, agent.update
    actions/windows.py         winupdate.*, rdp.*, startup.*, screenshot, anydesk.launch
    actions/linux.py           Linux variants (sysinfo extras, screenshot only if a display exists)
    win_session.py             run a helper process in the active console session (WTSQueryUserToken + CreateProcessAsUser)
    service_windows.py         pywin32 Windows service wrapper (runs as LocalSystem → elevated)
  install/
    install-windows.ps1        needs admin; Python 3.11+ (installs via winget if missing), venv in C:\Program Files\LocalPVE-Agent,
                               enrolls, registers + starts the service
    install-linux.sh           needs root; venv in /opt/lpve-agent, systemd unit, enrolls, enables + starts
    lpve-agent.service         systemd unit (runs as root)
  tests/                       offline tests (fake server), no real system changes
```
Python 3.11+ on the target. Drop PySimpleGUI (commercial now), `wget`, `pystray`. Use `websockets` (current major),
`psutil` (current), `mss` (screenshots), `pywin32` (Windows only). No GUI — except the Windows tray icon the user
asked for on 2026-12-05 (§13), which is plain pywin32 (`Shell_NotifyIcon`), still without pystray.

### 2.2 Config
`C:\ProgramData\LocalPVE-Agent\config.json` (ACL: SYSTEM + Administrators only) or `/etc/lpve-agent/config.json` (0600 root).
```json
{ "server_url": "http://10.0.0.5:8000", "agent_id": "…uuid…", "agent_secret": "…", "verify_tls": true }
```
Logs: `C:\ProgramData\LocalPVE-Agent\agent.log` / `/var/log/lpve-agent.log`, rotating (5 × 1 MB). Never log the secret,
SSH data or command output beyond the first 200 chars.

### 2.3 Enrollment and connection
1. `python -m lpve_agent enroll --server URL --token ENROLL_TOKEN` → `POST {server}/agents/enroll` (§4.1).
   The reply's `agent_id` + `agent_secret` are written to the config. The token is not stored.
2. `run`: connect `ws(s)://{server}/ws/agent` with header `Authorization: Bearer {agent_id}.{agent_secret}`.
   `http` → `ws`, `https` → `wss`. A 4401 close or a 401 at handshake → back off 5 min and log "credentials rejected"
   (the agent was revoked). Send `hello` first, then serve requests.
3. Ping every 20 s (WebSocket ping); the backend marks the agent offline after 60 s of silence.

### 2.4 Elevation and the user session
The agent runs as **LocalSystem** (Windows service) or **root** (systemd), so `shell.run` is elevated already.
Session 0 can't see the desktop, so `screenshot` and `anydesk.launch` run a short helper (`python -m lpve_agent.session_helper …`)
in the active console session through `WTSGetActiveConsoleSessionId` → `WTSQueryUserToken` → `CreateProcessAsUser`.
The screenshot helper writes a PNG to a temp file the service reads and deletes. No logged-on user → error
`no_user_session`, except for `screenshot`: with no user token it duplicates the service's own token into the console
session (`SetTokenInformation(TokenSessionId)`) and runs the helper as SYSTEM on `winsta0\Winlogon` with `--input-desktop`
(`OpenInputDesktop` + `SetThreadDesktop`), so it captures the sign-in screen. That PNG goes to the admin-only data dir.
A UAC prompt (or another secure-desktop screen) in a signed-in session is on that desktop too, which a user token can't open:
the user's helper checks `OpenInputDesktop` first and exits 4, and the service retries as SYSTEM in the same session (agent
2.6.2). A plain lock on Windows 11 build 26300 doesn't need it: the user's helper still opens `Default` and its capture is
byte-identical to a SYSTEM capture of the input desktop (VM test 2026-12-05).
When the agent is started by hand in a user console (`run --foreground`), the helpers run in-process.

## 3. Protocol (agent ↔ backend), JSON text frames
### 3.1 `hello` (agent → backend, first frame)
```json
{ "type": "hello", "agent_version": "2.0.0", "os": "windows|linux|macos", "os_name": "Windows 11 Pro", "os_version": "10.0.26100",
  "hostname": "WIN-01", "fqdn": "…", "current_user": "gil" , "users": ["gil"], "boot_time": "2026-12-04T08:00:00Z",
  "macs": ["bc:24:11:aa:bb:cc"], "ips": ["10.0.0.51"], "capabilities": ["ping","sysinfo", "…"] }
```
MACs lower-case colon form; loopback and link-local excluded from `ips`. `current_user` may be `null`.
Backend replies `{ "type": "welcome", "agent_id": "…", "name": "…" }`.
The agent re-sends `hello` (same shape) when `current_user` or the IPs change, at most once a minute.

### 3.2 Requests and replies
- backend → agent: `{ "type": "request", "id": "<job_id>", "action": "processes.list", "params": {…} }`
- agent → backend, zero or more: `{ "type": "output", "id": "…", "stream": "stdout|stderr|progress", "data": "text" }`
- agent → backend, exactly one: `{ "type": "result", "id": "…", "ok": true, "result": {…} }`
  or `{ "type": "result", "id": "…", "ok": false, "error": { "code": "unknown_action|bad_params|not_supported|no_user_session|timeout|failed", "message": "…" } }`
- backend → agent: `{ "type": "cancel", "id": "…" }` (the agent kills the job's process if it can; then sends a `result` with `ok:false, code:"cancelled"`).
- Handlers run concurrently (one asyncio task each; blocking work in threads). Output frames are batched (≤ 10/s, ≤ 64 KB each).
- Unknown fields are ignored on both sides.

### 3.3 Actions
`params` → `result`. "W" = Windows only, "L" = Linux only. macOS (agent 2.7.0): see §15.

| Action | Params | Result |
|---|---|---|
| `ping` | – | `{ "pong": true, "time": iso }` |
| `sysinfo` | – | `{ hostname, os_name, os_version, kernel, arch, cpu: {model, cores, threads, percent}, memory: {total, used, percent}, disks: [{mount, fs, total, used, percent}], boot_time, uptime_s, users: [{name, terminal, host, started}], ips, macs, raw?: "systeminfo text" (W) }` |
| `processes.list` | – | `{ processes: [{pid, name, user, cpu_percent, memory_rss, status, cmdline}] }` (cmdline ≤ 300 chars) |
| `processes.kill` | `{pid}` or `{name}` | `{ killed: [pid…] }` (refuse pid 0/1/4, the agent's own pid and its parent: `bad_params`) |
| `power.reboot` | `{ delay_s?: 5 }` | `{ scheduled: true, delay_s }` |
| `shell.run` | `{ shell: "powershell|cmd" (W) / "bash|sh" (L), command, timeout_s?: 300 (max 3600) }` | streams `output`; result `{ exit_code, timed_out, duration_s }` |
| `screenshot` | `{ format?: "png" }` | `{ mime: "image/png", data_b64, width, height }` (L: only if `$DISPLAY`/Wayland is present, else `not_supported`) |
| `agent.update` | `{ url, sha256, version }` | `{ restarting: true }` (§3.6) |
| `winupdate.status` (W) | – | `{ pending: [{id, title, kb, severity, size, is_downloaded, reboot_required}], reboot_pending, last_search, last_install }` (COM `Microsoft.Update.Session`; search `IsInstalled=0 and Type='Software' and IsHidden=0`) |
| `winupdate.run` (W) | `{ kb_ids?: [] (all if empty) }` | streams `progress`; result `{ installed: [...], failed: [...], reboot_required }` |
| `rdp.status` (W) | – | `{ enabled, nla, port, firewall_enabled, rdp_users: [..], current_user, current_user_allowed }` |
| `rdp.enable` (W) | `{ include_current_user?: true }` | same shape as `rdp.status` after the change. Sets `fDenyTSConnections=0`, enables the "Remote Desktop" firewall group, adds the logged-on user to "Remote Desktop Users" (Administrators are allowed already). |
| `rdp.disable` (W) | – | same shape |
| `startup.list` (W) | – | `{ items: [{id, name, command, location: "HKLM_Run|HKCU_Run|HKLM_Run32|Startup_User|Startup_Common", user?, enabled}] }` (enabled from the `StartupApproved` keys, like Task Manager; HKCU = the logged-on user's hive under HKU\<SID>) |
| `startup.set` (W) | `{ id, enabled }` | the updated item |
| `anydesk.launch` (W) | `{ install?: false }` | `{ launched: true }` or error `not_installed` (installs from `https://download.anydesk.com/AnyDesk.exe` only when `install: true`) |

`capabilities` in `hello` lists the actions this agent supports on this machine.

### 3.4 Timeouts
The backend gives each request a deadline (default 30 s, `shell.run` its `timeout_s` + 30, `winupdate.run` 2 h,
`winupdate.status` 5 min). Past it the job ends with `timeout` and the backend sends `cancel`.

### 3.5 Connection limits
Backend: one live socket per agent id (a new one closes the old with 4409). Frames over 1 MB are rejected
(the screenshot is the only big one; the agent scales it down to ≤ 1920 px wide if needed).

### 3.6 Self-update
`GET /agents/package` (backend) serves a zip of `agent/lpve_agent/` + `requirements.txt`, its `sha256` and version from
`GET /agents/package/info`. `agent.update` downloads it with its own credentials (Bearer header), verifies the hash,
unpacks next to the current install, swaps directories and restarts the service. Same-or-older version → `bad_params`.

### 3.7 Events (agent 2.5.1+, backend from 2026-12-05)
Things the agent reports on its own, not as a reply to a request. Today one kind: `tray_update`.
- backend → agent: `welcome` gains `"features": ["events"]`. The agent sends events **only** on a connection whose
  welcome lists it, so an older backend never gets one (it would ignore the unknown type anyway).
- agent → backend: `{ "type": "event", "event_id": "<32 lower-case hex>", "kind": "tray_update", "ts": <epoch s>,
  "outcome": "updated|failed|refused", "from_version", "to_version" (null when refused), "session_id",
  "session_user" (the WTS user of the session the request file names, `DOMAIN\user`), "requested_by" (the owner of
  the request file), "message" (≤ 500 chars, null when updated), "suppressed" (refusals not reported separately) }`.
- backend → agent: `{ "type": "event_ack", "event_id" }` once stored (audit `agent_tray_update`: username = the Windows
  user, details = agent id/name/hostname, outcome, versions, session, event id; status `success` for `updated`, else
  `failure` with the message). Duplicates (same id, a re-send after a lost ack) are acked without a second entry; an
  unknown kind is acked and dropped; a malformed id is ignored; over 20 events/min per agent, or when the audit write
  fails, there is no ack.
- Until acked, the agent keeps each event in a bounded queue (50, oldest dropped) that is also on disk
  (`C:\ProgramData\LocalPVE-Agent\pending-events.json`, admin-only; memory only for `run --foreground`), and sends it
  again after every reconnect. So an event survives a lost connection and the restart after an update; before that
  restart the service waits up to 3 s for the ack.
- `config` (§9) gains `tray: {allow_update: bool}` (§14). Older agents ignore it.

## 4. Backend
New files: `Modules/routes/agents.py` (REST + agent WS), `Modules/services/agent_hub.py` (in-memory connections and jobs),
`Modules/services/agents_pure.py` (pure helpers: token/secret hashing, MAC normalising, VM matching, param validation),
`Modules/routes/ssh.py` (SSH relay), DB models in `db_models.py`. Mounted in `main.py` like the firewall router.
**Single process assumed** (uvicorn, one worker): the hub is in memory.

### 4.1 DB tables (created by `create_all`)
- `agents`: `id` uuid pk, `name` (defaults to hostname), `hostname`, `os`, `os_name`, `os_version`, `agent_version`,
  `secret_hash` (sha256 hex of the 32-byte random secret), `macs` JSONB, `ips` JSONB, `current_user`, `boot_time`,
  `capabilities` JSONB, `info` JSONB (last `hello`), `enabled` bool, `created_at`, `last_seen`, `enrolled_by`.
- `agent_enrollment_tokens`: `id` uuid pk, `token_hash` unique, `note`, `created_by`, `created_at`, `expires_at`,
  `max_uses`, `uses`, `revoked` bool.
- Audit log entries (existing `audit_log`) for: token create/revoke, enroll, agent rename/disable/delete, **every action
  request** (action name + agent id; for `shell.run` the command text; never output), SSH session open/close (host, ssh user).

### 4.2 Auth for UI routes
Every UI route takes the usual `ticket` and `csrf_token` query params. The backend resolves the caller with
`UserAdminService.role_for_ticket` (cached per ticket for 60 s; a bad ticket → 401). Viewer+ may read; **admin** for
everything that writes or runs an action. The acting user for audit = the ticket's Proxmox user
(legacy `app_users` accounts sign in as `app@pve`, which comes out as operator, so they can't run actions: accepted).

### 4.3 Routes
Agent-facing (no ticket):
- `POST /agents/enroll` `{ token, hostname, os, macs }` → `{ agent_id, agent_secret }`. 401 bad/expired/used-up token.
- `WS /ws/agent` (Bearer `agent_id.secret`; 4401 if wrong or the agent is disabled).
- `GET /agents/package`, `GET /agents/package/info` (Bearer agent creds).

UI-facing (ticket):
- `GET /agents` → `{ agents: [Agent] }` where
  `Agent = { id, name, hostname, os, os_name, os_version, agent_version, online, last_seen, connected_since, current_user,
  boot_time, ips, macs, capabilities, enabled, vm: {node, vmid, name} | null }`.
  `vm` comes from matching the agent's MACs with the Proxmox VM NIC MACs (`netN` `virtio=…`/`e1000=…`), read with the
  caller's ticket, cached 60 s.
- `GET /agents/{id}` → `Agent` plus `info` (last hello).
- `PATCH /agents/{id}` `{ name?, enabled? }` (admin). Disabling closes its socket.
- `DELETE /agents/{id}` (admin): closes the socket, deletes the row (the agent then gets 4401 and backs off).
- `POST /agents/{id}/actions` `{ action, params, wait_s?: 0..25 }` (admin) → `{ job_id, status, result?, error? }`.
  Validates the action is in the agent's capabilities (400) and the agent is online (409). Waits up to `wait_s` for the
  result so short actions return in one call.
- `GET /agents/{id}/jobs/{job_id}?since=<int>` → `{ job_id, action, status: "running|ok|error|cancelled|timeout",
  output: [{seq, stream, data}] (seq > since), result?, error?, started_at, ended_at? }`. Jobs live in memory 15 min
  after the end; output buffer capped at 2 MB per job (oldest dropped, `truncated: true`).
- `POST /agents/{id}/jobs/{job_id}/cancel` (admin).
- `GET /agents/enrollment-tokens` (admin) → list without the secret. `POST /agents/enrollment-tokens`
  `{ note?, expires_hours?: 24 (max 720), max_uses?: 1 (max 100) }` → includes `token` **once**. `DELETE …/{id}` revokes.
- `GET /agents/install-info` (admin) → `{ server_url_hint, windows_command, linux_command }`: copy-paste one-liners that
  download the installer from `GET /agents/install/{windows|linux}` (served without auth, contains no secrets) and run it
  with `-Server … -Token …`.

### 4.4 Remote SSH relay
- `WS /ws/ssh/{node}/{vmid}?ticket=&csrf_token=`; any role with a live ticket (the VM's own credentials are the gate).
- First client frame: `{ "type": "connect", "username", "password"? , "private_key"?, "passphrase"?, "host"?, "port"?: 22, "cols", "rows" }`.
  `host` must be one of the VM's guest-agent IPv4s (else 4403); default = the first non-loopback one. Without a guest agent IP
  → `{ "type": "error", "code": "no_ip" }` and close.
- Then: client → `{ "type": "data", "data": "…" }`, `{ "type": "resize", "cols", "rows" }`; server → binary frames (terminal
  bytes, UTF-8) and text control frames `{ "type": "status", "state": "connecting|connected|closed", "host", "fingerprint"? }`,
  `{ "type": "error", "code": "auth_failed|unreachable|host_key|timeout|failed", "message" }`.
- asyncssh, `known_hosts=None` (no host-key store yet; the SHA256 fingerprint is sent in `status` and shown in the
  modal). Keepalive 30 s; idle close after 30 min without input. Credentials are never logged.

## 5. Frontend
- **Dashboard switch** above the table: a two-option segmented control "Virtual machines | Agents"
  (radio-group semantics, persisted in localStorage `lpve-dashboard-view`).
- **Agents table** (`src/Components/Agents/`): online dot, name (+ hostname), OS, IPs, linked VM, logged-on user,
  agent version, last seen / uptime, and the row actions. Same responsive rules as `.lp-vmtable` (no sideways scroll,
  stacked cards when narrow). The expanded row reuses `ExpandedCards` with its own card list and its own saved order key:
  System info, Processes (list + kill), Command shell (cmd / PowerShell / bash, streamed output, cancel), Windows Update
  (W: status + install with progress), Remote Desktop (W: status + enable/disable), Startup apps (W: list + toggle),
  Screenshot, Power (reboot with confirm), Agent (version, update, rename, disable, remove). Actions disabled while offline;
  admin-only controls follow `role`.
- **Agents page** (sidebar, admin-only): enrollment tokens (create with note/expiry/uses; the token shown once with a
  copy button; list; revoke), install commands for Windows and Linux (copy buttons), and the agents list with rename,
  enable/disable, remove.
- **⋮ menu on VM rows** (`MoreActionsMenu`, above Remove):
  - "Remote SSH": only when `os === 'Linux'`, enabled only while running. Opens the SSH terminal window.
  - "Remote Desktop": only when `os === 'Windows'`; disabled with "coming soon" (plan only, §6).
- **SSH terminal window**: `@xterm/xterm` + `@xterm/addon-fit`. A non-modal floating window (several may be open),
  draggable by its title bar (pointer events, kept inside the viewport), resizable (corner handle; fit + `resize` frame),
  minimise/close. A connect form first (host picker from the VM's IPs, username, password or key). Copy button (selection,
  or the whole buffer when nothing is selected) with feedback; paste with Ctrl+Shift+V, Ctrl+V and right-click/menu
  (uses the Clipboard API, falls back to the browser paste event). Closing asks only if the session is live.

## 6. RDP (planned, not built)
1. `GET /vm/{node}/qemu/{vmid}/rdp-status` → `{ running, ips, port_open }`: guest-agent IPs + a 1 s TCP connect to 3389,
   cached 15 s. The menu item becomes enabled when `running && port_open`.
2. Click → `GET /vm/{node}/qemu/{vmid}/rdp-file?host=` returns a `.rdp` file (`full address:s:<ip>:3389`, `prompt for credentials:i:1`)
   that Windows' own client opens. No credentials pass through the app.
3. If an agent is linked to the VM and RDP is off, the item offers "Enable RDP via agent" (`rdp.enable`).
4. Later option: in-browser RDP through Apache Guacamole (`guacd` container + guacamole-common-js), only if wanted.

## 7. Security notes
- The agent is remote code execution by design. It authenticates with a per-agent secret, actions are admin-only and
  audited, and the enrollment token is single-use by default and stored hashed.
- In dev the backend is plain HTTP, so the agent secret and SSH keystrokes cross the LAN unencrypted. Use `https`/`wss`
  (nginx in front) for anything beyond the lab. The agent refuses `http://` to a non-private address unless `--insecure`.
- SSH host keys are not pinned yet (fingerprint is shown).

## 8. As built (2026-12-04)
### 8.1 Differences from the contract above
- **Liveness:** uvicorn answers the agent's WebSocket pings itself, so the app never sees them. The hub sends an internal
  `ping` request (id `probe-…`, not a job, not audited) after 45 s of silence; the agent is offline after 60 s and
  dropped with 1011 after 75 s.
- **Close codes:** 4400 when the first agent frame isn't `hello` (besides 4401 and 4409).
- **Installers enroll themselves:** `/agents/package` needs agent credentials, which don't exist before enrollment, so
  `install-windows.ps1` / `install-linux.sh` call `POST /agents/enroll`, download the package with the new credentials,
  check it against `/agents/package/info` and write `config.json`. Flags: `-Server -Token` (ps1), `--server --token`
  (sh); extras `-Source/--source`, `-NoVerifyTls/--no-verify-tls`, `-Insecure/--insecure`, `-Uninstall/--uninstall`.
- **Install commands** (`GET /agents/install-info`) also return `token_placeholder` (`<TOKEN>`); the Agents page fills
  in a freshly created token. `server_url_hint` replaces a loopback Host header with the host's LAN address.
- **`agent.update`:** the UI sends empty params; the backend fills `url` (the relative `/agents/package`), `sha256`
  and `version` from its own package. The agent resolves the URL against its configured server and refuses any other
  origin (the download carries its credentials). Offered only by a service install with the standard layout, not in
  `run --foreground`. Package info is `{version, sha256, size, filename}`.
- **`screenshot`** takes an optional `monitor` (1 = primary, default; 0 = all).
- **`processes.kill`** also refuses critical processes by name (csrss, lsass, wininit, smss, services, winlogon /
  systemd, init); the backend already refuses PID 0, 1 and 4 with a 400 before the agent sees the request.
- **`winupdate.run` `kb_ids`** accept KB numbers (`KB5030219`, `5030219`) or update GUIDs; the UI sends the KB, or the
  GUID when an update has none.
- **`anydesk.launch` with `install: true`** checks the installer's Authenticode signature, installs silently and
  launches AnyDesk in the user session.
- **Progress output** (`winupdate.run`, `agent.update`, `anydesk.launch`) is plain text lines.
- **On disconnect** the agent cancels its running jobs; a UI cancel marks the job `cancelled` at once and ignores the
  agent's later result.
- **Jobs:** job output and cancel are admin-only; job dicts also carry `agent_id` and `truncated`; `shell.run`
  commands are capped at 8000 characters. Token rows carry `active`.
- **Config:** optional `insecure` field; `config.json` may carry a UTF-8 BOM (Windows PowerShell 5.1 writes one).
- **SSH relay:** link-local addresses are excluded too. After a failed login it sends `error`, then
  `status: closed`, then closes with 1000; the UI keeps the error on screen. `asyncssh` is an optional import: without
  it the relay answers with an error frame and closes with 1011.
- **SSH window:** a pick list of the VM's IPv4s (no free-text host, since the relay would refuse it); keys typed before
  `connected` are dropped; right-click always pastes.
- **Frontend:** the dashboard switch lives in `App.tsx` (so it shows with no VMs); the agent expanded row saves its card
  order under `agent-card-order`; cards that run actions are hidden from non-admins.

### 8.1a The Windows exe (added 2026-12-04, the user's choice: "a real exe file")
- `agent/build_exe.ps1` builds `agent/dist/lpve-agent.exe` (PyInstaller 6.22, one file, console, Python 3.13 inside,
  ~10 MB, version resource, the old client's icon) and the sidecar `lpve-agent.exe.json` (`{version, sha256, size,
  built_at}`). Both are gitignored build output. Agent version 2.1.0.
- CLI in the exe: `install` (copy to `%ProgramFiles%\LocalPVE-Agent`, enroll unless a config exists and no token is
  given, register `LPVEAgent` as `"…\lpve-agent.exe" service`, start), `uninstall [--keep-config]`, `run`, `enroll`,
  `status`; internal `service` and `session-helper`; no arguments = interactive install (prompts, then UAC).
- `hello` carries `packaging: "exe" | "source"`; `Agent` has `packaging`.
- Backend: `GET /agents/download/lpve-agent.exe` (no auth, like the installers; 503 unless the sidecar matches the
  exe), `/agents/package/info` adds `exe`, `/agents/install-info` adds `windows_exe` (null if not built),
  `windows_exe_url`, `windows_exe_args`, `windows_exe_command`. `agent.update` for an exe agent fills
  `url=/agents/download/lpve-agent.exe` with the exe's sha256 and version (503 without a build).
- Exe self-update: download → sha256 → `new --version` must match → rename the running exe to `.exe.old` → move the
  new one in → `Restart-Service`; the next start deletes `.old`.
- **Open risk:** a one-file exe runs as launcher + child; whether the service starts reliably that way is unverified
  (reports of error 1053). Fallback if the VM test fails: an installer exe that unpacks a one-folder build.

### 8.2 Verified
- Offline: agent `pytest` (99), `.claude/scripts/check_agents.py` (175), `check_ssh_relay.py` (28), Playwright with a
  mocked backend (agents views 71, SSH window 51), `tsc` 0.
- The real agent ↔ the real router over a socket on this workstation (read-only actions, in-memory store).
- Live 2026-12-04 (17/17, cleaned up): the Linux agent in foreground on Debian 12 (the DB VM, user without root)
  against the real Postgres store, and the SSH relay against a real sshd. The user then used Remote SSH to `pve-vm-01`
  through the running app.
- **Not yet verified:** the Windows service and both installers end to end, a Windows agent on a VM, root-only Linux
  actions, the agents UI against the real backend, `agent.update`.

## 9. Phase 1 — files, scripts, popup, screenshot watcher (2026-12-05, built and VM-tested)
Decisions: file transfer through the backend (chunked/HTTP); per-agent action config stored server-side and pushed
to the agent (survives restarts). All admin-only and audited.

### 9.1 Actions (added to §3.3)
- `fs.list {path}` → `{path, entries:[{name,is_dir,size,mtime}], truncated}` (every OS).
- `fs.read {path, max_bytes?}` → the agent uploads the file to the backend, returns `{transfer_id,name,size,sha256}`.
- `fs.write {path, url, sha256, overwrite?}` → the agent downloads the staged file (same-origin, hash-checked) and writes it.
- `script.run {interpreter: powershell|cmd|bash|sh|python, url, sha256, args[], timeout_s}` → download, run, stream, delete.
- `message.show {title, body, buttons:["ok"]|["yes","no"], timeout_s}` (Windows) → a MessageBox in the user session →
  `{response: ok|yes|no|timeout|cancelled|closed|no_user_session, shown_at, answered_at}`. Audited as the acknowledgement.

### 9.2 File transfer (backend-mediated, reuses the agent.update download path)
- UI→agent: `POST /agents/{id}/files` (multipart, admin) → `{transfer_id, url, sha256, size, name}`; the agent
  downloads `GET /agents/files/{transfer_id}` with its Bearer creds (`fs.write`/`script.run`).
- agent→UI: the agent streams to `POST /agents/files` (Bearer) → `{transfer_id,...}`; the UI downloads
  `GET /agents/{id}/files/{transfer_id}` (admin). Store: a temp dir, 200 MB cap, TTL sweep, scoped per agent id
  (`Modules/services/agent_transfers.py`).

### 9.3 Per-agent config store
- Column `agents.config` (JSONB). `GET/PUT /agents/{id}/config` (admin). On connect the hub sends
  `{type:"config", config}` after `welcome`; a PUT pushes it to the live agent and persists it. The agent applies it
  and writes a state file the session helper reads. Validated by `agents_pure.validate_agent_config`
  (`screenshot_watcher`: enabled, thresholds_s 1–8 of 5–3600, active_delay_s 1–60, min_interval_s, dir).

### 9.4 Screenshot idle-watcher
- `agent/lpve_agent/watcher.py` (`ShotPlanner` + idle via `GetLastInputInfo` + capture). In service mode a persistent
  `session_helper watch` runs in the console/RDP session (supervised by `watcher_manager.py` via a heartbeat); in
  `--foreground` it runs in a thread. Shots → `C:\lpve-agent\screenshots` (broad ACL), named
  `pointer-static-<T>sec-<datetime>.png` and `pointer-active-<d>sec-<datetime>.png`.
- **Session detail:** `win_session.active_session_id()` now picks the active *user* session (so RDP sessions work,
  not just the physical console — most VMs are RDP'd). The watcher state/heartbeat and the screenshot hand-off live
  under `C:\Users\Public\LocalPVE-Agent` so the **non-elevated** session helper can read/write them (the machine-wide
  `C:\ProgramData\LocalPVE-Agent` is admin-only).

### 9.5 Exe self-update restart (fixed)
A one-file exe service can't restart itself via a child process (it's in the service's job object). The frozen exe
now exits abnormally (`os._exit(1)`) after swapping, so the SCM's failure action restarts it on the new exe.

### 9.6 Frontend
Cards in `frontend/src/Components/Agents/cards/`: `FilesCard` (browse/download/upload), `ScriptCard` (interpreter +
args, streamed), `MessageCard` (popup + acknowledgement), `ScreenshotWatcherCard` (enable/thresholds/dir, list+download
shots). API + types in `agentsApi.ts` (`uploadAgentFile`, `downloadAgentFile`, `get/putAgentConfig`). Registered in
`AgentExpandedRow.tsx` (ids `files`, `scripts`, `message`, `watcher`), admin-only, capability-gated.

### 9.7 Verified
Offline: agent pytest (122), `check_agents.py` (207), `tsc` 0, `vite build`, Playwright cards 8/8.
Live on the Windows 11 VM (service, exe) 2026-12-05 — **10/10**: fs.write/read/list, script.run as SYSTEM, screenshot
via WTS, message.show in the RDP session, winupdate COM, watcher (correct thresholds, no relaunch storm); plus the exe
installs as a service (no error 1053) and self-updates (2.2.4→2.2.5). Cleaned up after.

## 10. Phase 2 — system control (2026-12-05, built and VM-tested)
Scope (agreed): firewall profiles, registry edit, privacy toggles (full set), add/uninstall/execute apps. Windows
only, admin-only, audited.

### 10.1 Actions (added to §3.3)
- `firewall.get` → `{profiles:[{name,enabled,inbound_default,outbound_default}]}` (Get-NetFirewallProfile).
- `firewall.set {profile: Domain|Private|Public|All, enabled?, inbound?: Allow|Block, outbound?}` → set + return get.
- `registry.get {hive, path, name?}` → one value, or `{values,subkeys}` for a key. `registry.set {hive,path,name,type,value}`
  (`winreg_util.py`: hives HKLM/HKCU/HKCR/HKU/HKCC; types string/expand/dword/qword/multi/binary; binary is base64).
  `registry.delete {hive,path,name?}` (value, or an empty key).
- `privacy.get` → `{settings:[{key,label,enabled}]}`; `privacy.set {setting, enabled}`. Registry-backed toggles
  (`windows_system.PRIVACY`): telemetry, advertising_id, location, activity_history, app_diagnostics. `enabled=true`
  means the data collection/feature is on; `null` = not set (OS default).
- `apps.list` → installed apps from the uninstall registry keys `[{name,version,publisher,id,uninstall}]`.
  `apps.install {id}` / `apps.uninstall {id}` stream winget; `apps.execute {path,args?,in_user_session?}` runs a program
  (in the logged-on user's session by default, so a GUI is visible).

### 10.2 Notes
- **winget as SYSTEM:** the per-user `winget` shim isn't on SYSTEM's PATH; `_winget_path()` resolves the machine-wide
  App Installer under `C:\Program Files\WindowsApps\Microsoft.DesktopAppInstaller_*\winget.exe`. Install/uninstall then
  work from the service. An app not in winget reports a non-zero exit (surfaced, not an error).
- Frontend cards (`cards/`): `FirewallCard`, `PrivacyCard`, `AppsCard`, `RegistryCard` — admin-only, capability-gated,
  registered in `AgentExpandedRow.tsx` (ids `firewall`, `privacy`, `apps`, `registry`).

### 10.3 Verified
Offline: agent pytest (test_phase2), `check_agents.py` (212), `tsc` 0, `vite build`, Playwright cards 16/16.
Live on the Windows 11 VM (service, exe 2.3.1) 2026-12-05 — **13/13**: firewall inbound change + restore; registry
create/retype/read/delete (value and key); privacy flip + restore; apps.execute (notepad in the user session) + kill;
apps.install/uninstall of a real package (jq) via winget, plus a graceful miss. All changes restored; VM cleaned up.

## 11. Phase 3 — network scan, security audit (2026-12-05, built and VM-tested)
### 11.1 Actions
- `net.scan {resolve_names?}` (every OS, `agent/lpve_agent/netscan.py`) → `{subnet, self_ip, scanned, count,
  devices:[{ip, mac, reachable, hostname, is_self}]}`. Pings the /24 around the agent's primary IPv4 (64 concurrent,
  500 ms), then reads the ARP/neighbor table (`arp -a` / `ip neigh`); devices seen only in the ARP cache are listed
  with `reachable:false`. Bounded to 254 hosts.
- `security.audit` (Windows, read-only, `windows_system.security_audit`) → one PowerShell pass returning `os`
  (name/build/uptime), `patch` (last hotfix), `firewall` (per profile), `rdp` (enabled, NLA), `defender` (AV,
  realtime, signature age, tamper), `bitlocker` (per volume), `local_admins`, `secure_boot`, `listening_ports`
  (non-loopback TCP listeners + process), `pending_reboot` (CBS / WindowsUpdate / PendingFileRename). Each section is
  guarded, so a missing cmdlet yields `null` instead of failing the report; single-item lists are re-wrapped.
  BitLocker and Secure Boot need admin, so they're `null` when run unelevated and populate as SYSTEM.
- Cards: `NetworkScanCard` (Scan → table of IP/MAC/hostname, reachable dot), `SecurityAuditCard` (Run audit → two
  columns with ok/warn/bad tones). The global `th, td { text-align: center }` rule in `index.css` is overridden with
  `text-left` on the data cells.

### 11.2 Verified
Offline: agent pytest (`test_phase3`), `check_agents.py` (214), `tsc` 0, Playwright cards 20/20. Locally on the dev
PC (read-only): `net.scan` found 17 devices on 10.0.0.0/24 with MACs in 2 s; `security.audit` returned every section.
**VM run interrupted:** while the 2.4.0 agent was mid-scan on the VM, the VM's agent was re-enrolled into the real
backend on port 8000 (new agent id `3507e8af`, 03:20:00), which stopped the test service. Testing stopped there to
leave that enrollment intact.

**VM run completed (2026-12-05, exe 2.4.0, a second foreground agent on the VM → throwaway backend on 8001 through an
SSH reverse tunnel; the installed service was left alone):** `net.scan` as the elevated user and as **SYSTEM** (a
one-off scheduled task): 12 devices on 10.0.0.0/24 in ~5 s, matching the VM's `arp -a`; with `resolve_names` 11/12
named. `security.audit` as both: all 10 sections populated (BitLocker and Secure Boot included) and checked against the
VM directly. Backend: 4 concurrent jobs, cancel → `cancelled` at once, bad `resolve_names` → 400. `net.scan` always
scans the agent's own /24 (no `subnet` parameter, by design). Two fixes from the run, in 2.5.0: the agent's own entry
now gets its MAC from the local interface (`own_mac()`; its own IP is never in its ARP table), and `reverse_dns` no
longer sets the process-wide `socket.setdefaulttimeout`. Known limit: under an AppLocker/WDAC ConstrainedLanguage
policy the audit's `os` section would be `null`.

## 12. Backend landing page (GET /, 2026-12-05)
A browser pointed at the server URL gets an install page instead of a 404 (`landing` in `routes/agents.py`, no auth,
no secrets): the server URL; a token box whose JavaScript fills the commands in the page (the token is never sent);
the exe download with version/size/build time/SHA-256 and a `Get-FileHash` check; three Windows exe options
(double-click, the plain `lpve-agent.exe install …` command, the download-and-install one-liner), the Python and
Linux installers with their prerequisites; how to check the install worked; uninstall. Copy buttons use
`navigator.clipboard` in a secure context and fall back to a selected textarea + `execCommand('copy')` over plain
http (the usual case from another machine). Check: `.claude/scripts/check_landing.py` (TestClient + Playwright, 28).

## 13. Windows tray icon (2026-12-05, built; partly VM-tested)
The user asked for a tray icon on Windows agents with **About**, **Help** and **Check for updates**. Agent 2.5.0.
- **Process:** `lpve-agent.exe tray` (source installs: `pythonw -m lpve_agent tray`), one per logged-on session (a
  `Local\LPVEAgentTray` mutex), running with the user's own token (no admin). Plain pywin32: a hidden window,
  `Shell_NotifyIcon`, a popup menu, message boxes, balloons; the icon is drawn in code at the size Windows asks for
  (`tray_icon.py`: blue square + monitor + a status dot: green connected, amber not connected, grey service not
  running). No pystray/Pillow, so the exe grows by ~0.1 MB only. Log: `%LOCALAPPDATA%\LocalPVE-Agent\tray.log`.
- **Started by the service** (`tray_manager.py`, service mode only, not `run --foreground`): every 5 s it lists the
  Active user sessions (console and RDP, `win_session.user_sessions()`) and starts a tray through
  `WTSQueryUserToken` + `CreateProcessAsUser` (`run_in_session(..., session_id=…)`) where no fresh heartbeat exists.
  Polling covers logon, unlock, RDP connect and a crashed tray without session-change notifications. Relaunches back
  off (20 s grace, doubling to 5 min) so a crashing tray doesn't spawn a process every tick; a hung tray (stale
  heartbeat, live pid that really is a tray in that session) is killed first.
- **Files** (`tray_shared.py`):
  - status `C:\ProgramData\LocalPVE-Agent\tray-status.json`, written by the service every 5 s (or at once on a
    change): `state` (running/stopped), `ts`, `agent_version`, `agent_id`, `agent_name` (from `welcome`), `server_url`,
    `connected`, `connected_since`, `last_error`, `packaging`, `can_update`, `log_path`, `replies`. **No secret.** The
    folder stays admin-only; the file gets one extra ACE (Authenticated Users: read), so users open it by its full
    path (bypass traverse checking) but can't list, change or replace anything there. It is rewritten in place to
    keep that ACE.
  - heartbeat `C:\Users\Public\LocalPVE-Agent\tray-alive-<session>.json` (tray → service; `exiting: true` when it
    quits for a new version, so the service relaunches at once).
  - request `…\tray-request-<session>.json` (tray → service): only `{id, action: check|update}` is read (≤ 4 KB,
    reparse points skipped, deleted after reading). The reply lands in the status file's `replies[id]`.
- **Check for updates:** the service (it holds the credentials) calls the existing `GET /agents/package/info` and
  compares the build for its packaging (`exe` → `info.exe`, source → the package) with its own version → `up_to_date`
  / `available` (+ `can_update`) / `unavailable` / `error`; answers are cached 10 s. **Update now** sends an `update`
  request; the service re-asks the server (the tray never says what to install), then runs the same
  `apply_exe_update` / `apply_update` + `restart_service` as `agent.update`. A lock in `update.py` keeps a tray update
  and a backend `agent.update` from running at once; at most one tray-started update per 10 minutes. ~~Not audited
  by the backend; any logged-on user may trigger it~~ — **changed in 2.5.1:**
  - **Gated per agent:** `tray.allow_update` (Settings → Agents, global default **off** + per-agent override, §14),
    pushed in the `config` frame. The **service** enforces it: an `update` request is refused (`state: "refused"`,
    nothing fetched or installed) unless the last pushed config said `true`; until a config arrives (fresh start) it
    counts as off. The status file mirrors it as `update_allowed`. "Check for updates" still reports a new version;
    when not allowed the reply has `allowed: false, can_update: false` and the tray says "ask an administrator"
    instead of asking "Update now?".
  - **Audited:** every tray-started update that runs (`updated`), fails (`failed`) or is refused (`refused`, at most
    one event a minute; the rest are counted in `suppressed`) is sent to the backend as an `event` (§3.7) → audit
    `agent_tray_update` with the agent and the Windows user (the session's WTS user and the request file's owner).
    A check is not audited.
- **Stop / update:** on stop the service writes `state: "stopped"` and the trays quit. After an update the new service
  reports another version; the old trays quit (leaving a notice the new tray shows as a balloon), and the manager
  starts the new exe's tray and then deletes `lpve-agent.exe.old`. `install` / `uninstall` also end every tray
  process (they hold the exe open) and `uninstall` removes the tray files.
- **Help:** a short text, then offers to open the server's landing page (`GET /`, §12) in the browser.
- **Backend:** none in 2.5.0; 2.5.1 adds the `tray` setting and the `event` frame (§3.7, §14).
- **Verified (2.5.1, offline):** agent pytest 191 (21 new in `test_tray_policy.py`: texts, request names, event
  shape, the persistent queue, refused/updated/failed events with who asked, the refusal rate limit, the config
  wiring, events over a real local WebSocket: not sent to a backend without the feature, acked, re-sent after a
  reconnect); `check_agent_settings.py` 166 (54 new); the real agent connection + TrayManager (fakes for WTS and the
  update itself) against the real agents router on a throwaway 127.0.0.1:8001 backend: config pushed `allow_update`,
  update → `updated` audited and acked (queue emptied), policy off → `refused` audited.
- **Verified (2.5.0):** agent pytest 168 (33 tray tests with fakes: file formats, planner, manager check/update/supervise,
  controller flows); on the dev workstation the real tray process (source and the built exe) against a fake status
  file, 11/11: window + icon, heartbeat, second instance exits, About text, Check → request → answer box, menu items,
  quits on `stopped`. The ACL trick was checked in a scratch folder (read by path works, listing and writing refused).
  **On the VM (2026-12-05):** the real service was upgraded in place 2.4.0 → 2.5.0 (`lpve-agent.exe install
  --server …` without `--token` keeps the enrollment); it reconnected to the real backend and started the tray in the
  RDP session (`tray started in session 1 (sandbox\gil)`), and `tray-status.json` was written (connected, no secret).
  **Not yet verified:** the menu clicked by a user, a standard (non-admin) user, a second session, update from the
  tray, stop/uninstall closing the trays.

## 14. Phase 4 — Agents settings (2026-12-05, built; tested offline)
Settings → **Agents** (`frontend/src/Components/Settings/AgentsSettings.tsx`, `CSS/agent-settings.css`; shown to every role
since the role-based access change, read only for non-admins). Two levels: **global defaults** and sparse **per-agent overrides** ("Inherit" per field).
- **Storage:** new table `agent_settings` (`scope` PK, `value` JSONB, `updated_at`, `updated_by`): `scope = "global"`
  holds the full defaults plus an optional global `screenshot_watcher`; `scope = <agent id>` holds an override (an
  empty override deletes the row; deleting the agent removes it). The per-agent watcher stays in `agents.config`.
  10 s in-process cache; built-in defaults if the DB is unreachable (writes then 503).
- **Code:** `services/agent_settings_pure.py` (spec, validation, merging, `apply_action_defaults`),
  `agent_settings_store.py` (SQL, cache, `apply_defaults`, `config_for_push`), `routes/agent_settings.py` (included by
  the agents router): `GET /agent-settings`, `PUT /agent-settings` (admin), `GET /agent-settings/agents/{id}`,
  `PUT /agent-settings/agents/{id}` (admin; `{}` clears). Writes audited (`agent_settings`, `agent_settings_agent`).
- **Settings:** shell (Windows/Linux shell, timeout), script.run (interpreters, timeout), message.show (title, buttons,
  auto-close), files (start folders, overwrite on upload), power.reboot delay, screenshot monitor, net.scan
  resolve_names, apps.execute on the user's desktop, rdp.enable also for the signed-in user, global screenshot watcher,
  and (2026-12-05, agent 2.5.1) **`tray.allow_update`**: may a signed-in user update the agent from its tray icon
  (Windows; built-in **off**, because any user of the machine could start it; not an action default). It is pushed
  as `config.tray` (`pushed_config` = own config + global watcher fallback + effective tray policy) on connect, on
  `PUT /agents/{id}/config` (with the agent's own override), on a global save to every online agent whose pushed
  config changed, and on a per-agent save to that agent when online (`pushed` in the reply). A DB error → built-ins
  (off).
- **Effect:** `run_action` fills missing params with `apply_defaults` before `validate_action` (explicit params win);
  cards pre-fill through `useAgentDefaults`/`useDefaulted` (`Agents/agentSettingsApi.ts`); agents without their own
  watcher get the global one (on connect, and pushed to online agents when the global settings are saved).
- **Also fixed:** `action_deadline_s` now follows the agent's own deadline + 30 s (before, `script.run`,
  `message.show`, `apps.install`, `fs.*`, `net.scan` … timed out after the 30 s default); `screenshot` passes `monitor`.
- **Verified offline:** `.claude/scripts/check_agent_settings.py` 112, `check_agents.py` 214, Playwright (mocked) 28/28.
  **Not yet live:** the real Postgres table, a real agent receiving defaults and the global watcher.

## 15. macOS agent (2026-12-05, agent 2.7.0; built and tested offline, **not run on a real Mac**)
The user asked for macOS support "with whatever options you think should be in place, including screenshots". Same
Python package as Linux (`agent/lpve_agent`, Python 3.11+); `sys.platform == "darwin"` selects the macOS paths.
`hello.os` is `"macos"` (backend: `AGENT_OSES`; `/agents/enroll` accepts it).

### 15.1 Install and layout
- `agent/install/install-macos.sh --server URL --token T` (root via `sudo`; LF; also `--source`, `--python PATH`,
  `--no-verify-tls`, `--insecure`, `--uninstall`). Served at `GET /agents/install/macos` (CRLF stripped like Linux);
  `/agents/install-info` adds `macos_command`; the landing page (§12) and the Agents page show it.
- Needs Python 3.11+ from python.org or Homebrew (macOS's own `/usr/bin/python3` is 3.9, and without the Command
  Line Tools it is a stub that opens an install dialog, so the installer never runs it).
- Program `/usr/local/lpve-agent/{app,venv}`; config `/Library/Application Support/LocalPVE-Agent/config.json`
  (0600 root); log `/Library/Logs/LocalPVE-Agent/agent.log` (+ `launchd.log` for launchd's stdout/stderr);
  LaunchDaemon `/Library/LaunchDaemons/com.localpve.agent.plist` (root:wheel 0644; `RunAtLoad`, `KeepAlive`,
  `ThrottleInterval` 10 s) written by `python -m lpve_agent install-service` (`service_macos.py`: `launchctl
  bootstrap system`, `bootout`, `print` for `status`).
- Enrollment sends the MACs of the `en*` hardware ports only. `hello`/`sysinfo` skip AirDrop (`awdl`), `llw`,
  `utun`, `bridge`, `ap*` and similar virtual interfaces (`macos_pure.skip_interface`).
- `agent.update` (Python install only, no exe on macOS): the same package swap; the restart is `os._exit(1)` and
  launchd's `KeepAlive` starts the new files (about 10 s later).

### 15.2 Actions on macOS
| Action | How | Notes |
|---|---|---|
| `ping`, `processes.*`, `fs.*`, `net.scan` | as on Linux | `processes.kill` also refuses launchd, kernel_task, WindowServer, loginwindow, opendirectoryd, configd, securityd, logd. `net.scan` uses BSD `ping -W <ms>` and `arp -an` (MACs padded: macOS prints `0:11:22:3:44:55`). |
| `sysinfo` | psutil + `sw_vers`, `system_profiler SPHardwareDataType -json`, `sysctl hw.model / kern.hv_vmm_present` | extra keys `macos {product, version, build, name}`, `hardware {model_name, model_id, chip, cpu, memory, serial_number, processors}`, `model`, `virtual_machine`. APFS helper volumes (`/System/Volumes/*` except Data) are left out of `disks`. `os_name` = "macOS Sonoma 14.2.1". |
| `shell.run` | `zsh` (default) / `bash` (3.2) / `sh` | backend `SHELLS["macos"]`; Settings → Agents uses the *Linux* defaults for Macs (bash). |
| `script.run` | interpreters as before plus `zsh` | `python` runs the agent's own Python on macOS (not the CLT stub). |
| `power.reboot` | `/sbin/shutdown -r now` after `delay_s` | |
| `screenshot` | `launchctl asuser <uid> sudo -n -u <user> screencapture -x -t png [-D n] <file>` in the console user's session; `sips --resampleWidth` scales it under the 1 MB frame | Nobody at the screen (login window: `/dev/console` owned by root) → `no_user_session`. A refused capture → `failed` with how to grant **Screen Recording** to the real Python binary (the installer prints its path). Without the permission macOS may still return an image of only the wallpaper: when `CGPreflightScreenCaptureAccess()` says no, the result carries a `warning`. `monitor` 0 = the main display. |
| `message.show` | `osascript` `display dialog` (title/body passed as arguments, never inside the script) in the console user's session | same params/result as Windows; nobody signed in → `response: "no_user_session"`; a cancel kills the dialog. |
| `startup.list` / `startup.set` | launchd jobs in `/Library/LaunchDaemons` (`LaunchDaemons`), `/Library/LaunchAgents` (`LaunchAgents`, switched for the signed-in user) and each user's `~/Library/LaunchAgents` (`LaunchAgents_User`) | Windows item shape plus `path`, `run_at_load`, `keep_alive`. Ids `LaunchDaemons:<label>`, `LaunchAgents:<label>`, `LaunchAgents_User:<user>:<label>`. `enabled` = the `launchctl print-disabled` override, else the plist's `Disabled`. `startup.set` = `launchctl enable|disable system/<label>` or `gui/<uid>/<label>`: persistent, takes effect at the next boot/sign-in (a running job keeps running). Apple's own jobs in `/System` are not listed. |
| `firewall.get` / `firewall.set` | `socketfilterfw` (application firewall) | one profile `{name: "Application", enabled, inbound_default: Block (= block all incoming) / Allow, outbound_default: "Allow"}` so the Firewall card works, plus `block_all`, `stealth`, `allow_signed`, `allow_signed_downloaded`. `firewall.set {profile: "Application" (or "All"), enabled?, inbound?, stealth?}`; `outbound: Block` is refused (it never filters outbound). |
| `security.audit` | read-only | shared keys in the Windows shape: `os`, `patch` (newest Apple update from `/Library/Receipts/InstallHistory.plist`, plus `security_data` = newest XProtect/Gatekeeper data), `firewall`, `local_admins` (`dscl` admin group), `listening_ports` (psutil). macOS keys: `filevault` (`fdesetup status`), `gatekeeper` (`spctl --status`), `sip` (`csrutil status`), `auto_updates` (SoftwareUpdate + App Store prefs; `null` = macOS default), `xprotect {version}`, `remote_login` / `screen_sharing` (launchd overrides of sshd / screensharing), `firewall_detail`, `platform: "macos"`. `pending_reboot`, `secure_boot`, `rdp` are `null`. |
| `softwareupdate.list` (macOS only) | `softwareupdate --list` (asks Apple: can take minutes; agent 900 s) | `{updates: [{label, title, version, size, recommended, restart}], count, restart_required, checked_at}` |
| `softwareupdate.install` (macOS only) | `{labels?: [] , all?: false, restart?: false}` → `softwareupdate --install <labels…> \| --recommended \| --all [--restart]`, streamed | labels can't start with `-` (no option injection); 2 h limit (agent 2 h 5 min, backend +30 s). **Apple silicon:** macOS updates themselves need a volume owner's password (`--user/--stdinpass`), which this action doesn't take, so they fail with softwareupdate's own message; other updates install. |

Not on macOS: `winupdate.*`, `rdp.*`, `registry.*`, `privacy.*`, `apps.*` (no winget; Homebrew refuses to run as
root), `anydesk.launch`, the screenshot watcher, the tray icon, the exe.

### 15.3 Backend and frontend
- `agents_pure.ACTION_OSES` maps each OS-limited action to its OSes (Windows only / Windows + macOS / macOS only);
  `WINDOWS_ONLY` is derived from it (only the Windows-only ones now). `validate_action` refuses e.g. `message.show` on
  Linux ("… is Windows and macOS only"). `firewall.set` on macOS takes `Application|All` and `stealth`; `stealth` on
  Windows is refused. Deadlines: `softwareupdate.list` 930 s, `softwareupdate.install` 7530 s.
- Frontend: cards were already capability-gated, so a Mac gets Power, Command shell, Processes, Startup apps,
  Screenshot, Files, Run a script, Popup message, Firewall, Network scan and Security audit. `AgentOs` includes
  `macos`; `osLabel` says "macOS"; Settings → Agents shows the Linux fields for a Mac's override and labels it macOS;
  the Agents page shows the macOS install command.
- **Not done (cards belong to the card work running in parallel):** the Security audit card shows only the shared
  rows for a Mac (FileVault, Gatekeeper, SIP, auto-updates, XProtect, Remote Login/Screen Sharing are in the result
  but not drawn; its "Pending reboot" row reads "no" for `null`); the Startup card's texts say "with Windows"; the
  Files card starts in `/home` (use `/Users`); no card for `softwareupdate.*` (use the API or the shell).

### 15.4 Verified
Offline only (no Mac available): agent pytest 286 (51 new in `tests/test_macos.py`: every parser, argv builder and
action with fake runners and monkeypatched platform switches, the LaunchDaemon plist, the installer's LF/flags),
`check_agents.py` 214, `check_agent_settings.py` 166, `check_landing.py` 29/29 (macOS block), a scratch backend
check (29: validation per OS, enroll `os=macos`, `/agents/install/macos`, `macos_command`, landing), `tsc` 0,
`bash -n install-macos.sh`.
**Untested on real macOS:** everything that touches the OS — the installer and LaunchDaemon, `launchctl asuser` +
`sudo -u` for screenshots and dialogs, how TCC attributes Screen Recording to a root daemon's Python, `osascript`
dialogs from a daemon, `socketfilterfw` writes (wording differs between releases; the parsers accept the known
variants), `softwareupdate` output on current releases, `launchctl print-disabled` for `gui/<uid>` of a user who isn't
signed in, the self-update restart through `KeepAlive`, psutil `net_connections` as root.
