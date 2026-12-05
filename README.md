# Local-PVE

A web app for managing virtual machines on a Proxmox VE server. A FastAPI backend talks to the Proxmox API; a React frontend shows the VMs and their controls. PostgreSQL stores app users, an audit log and VM metadata.

> **Security:** the agent is remote code execution by design (elevated commands on every enrolled machine). Treat admin accounts and the backend host accordingly.
>
> Roles are enforced by the backend: admins do everything, operators only what an admin allowed them, viewers look without changing anything. The API still has known weak spots (sign-in tickets travel in URLs, and some routes need no sign-in), so run it on a trusted network only and don't expose port 8000. Details and the fix plan are in [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md).

## Documentation

The user guide (installing, signing in, roles and permissions, VMs, agents, remote desktop, troubleshooting) is in the **[Wiki](https://github.com/GShwartz/Local-PVE/wiki)**. The same pages are in [docs/wiki](docs/wiki/Home.md) and inside the app (sidebar → **Documentation**).

To change them, edit `docs/wiki/`, then from `frontend/` run `npm run wiki:sync` (the in-app copy, commit it too) and `npm run wiki:publish` (pushes the pages to the Wiki tab).

## Install
Get the code, then run the installer for your system. It installs what's missing (Python, Node.js, PostgreSQL), asks for your Proxmox address and password, builds the app and starts it as a service. You can run it again at any time; it keeps your settings.

```bash
git clone https://github.com/GShwartz/Local-PVE.git
cd Local-PVE
```

| System | Command |
|---|---|
| Linux (Debian, Ubuntu) | `sudo bash install/install-linux.sh` |
| Windows (PowerShell as administrator) | `powershell -ExecutionPolicy Bypass -File .\install\install-windows.ps1` |
| macOS (with [Homebrew](https://brew.sh)) | `bash install/install-macos.sh` |
| Docker (any system) | add `--docker` (Windows: `-Docker`) to the command above |

When it finishes it prints the address to open. Sign in with a Proxmox admin (for example `root@pam`). Options, uninstalling and troubleshooting: [docs/wiki/Installation.md](docs/wiki/Installation.md).

## Features
- **VM table:** start, stop, shut down, reboot, suspend and resume, clone, remove. Stop, Shutdown and Suspend ask for confirmation; Remove asks you to type the VM name (with a copy button). Inline CPU and RAM edits, search by name, OS or IP.
- **Console:** opens in a new tab inside the app (noVNC through a backend relay). It also works for a stopped VM: admins get a Start button and a Power menu (Start, Shutdown, Reboot, Pause/Resume, Reset, Stop).
- **Create VM:** from an ISO (pick one on the node, or upload one) or from a cloud image staged on the node, with Cloud-Init user, password, SSH keys and custom scripts.
- **Snapshots, disks, network cards and the VM firewall** in each VM's expanded row. The row's cards can be dragged into another order, resized (a quarter of the line up to full width; a card too wide for its line moves down) and, when wide, minimized. The arrangement is saved per user.
- **Users and roles** (admin, operator, viewer): users are real Proxmox users who sign in with a plain name (`gil`, not `gil@pve`). Admins create them, change roles, reset passwords and disable or delete them in User Management. Also an audit log, and settings.
- **Roles and permissions:** there is nothing to choose at sign-in; the role decides. **Admins** do everything. **Operators** do what an admin ticked for them in User Management (per feature: VM power, console, snapshots, agent shell, files, reboot…, on every VM and agent). **Viewers** open every page but User Management and the Audit Log, read only. The backend enforces all of it. Sessions signed in without Proxmox show the agents only.
- **Agents:** a small Python agent (`agent/`, Windows and Linux) that runs as a service on a machine and connects back to the app. The dashboard switches between **Virtual machines** and **Agents**; each agent's expanded row has system info, processes (kill), a command shell (cmd, PowerShell or bash, elevated), file browse/upload/download, run a script, screenshot, reboot, network scan and agent update, plus on Windows: Windows Update, Remote Desktop, startup apps, AnyDesk, a popup message, a screenshot idle-watcher, firewall, privacy and registry settings, installed applications (winget) and a security audit. Agent actions need the matching permission (admins have all) and are audited. Admins create enrollment tokens and copy the install command on the **Agents** page, and set defaults for the actions (globally or per agent) in **Settings → Agents**. On Windows the agent shows a tray icon for each signed-in user (About, Help, Check for updates); updating from the tray is off unless an admin allows it in Settings → Agents, and every tray update is audited.  Opening the backend's address in a browser (`http://<backend>:8000`) shows an install page.
- **Remote SSH:** for a running Linux VM, the ⋮ menu opens a terminal window (draggable, resizable, several at once, copy and paste). The backend relays SSH to the VM's own IP; you type the credentials each time and nothing is stored. 
- **Remote Desktop** (admins, or operators with the Remote desktop permission; Windows Pro/Enterprise/Server): opens in a new tab and shows the machine's desktop in the browser over RDP, without an RDP app. Agent machines are reached through the agent's own outbound connection (no open port needed; Remote Desktop can be switched on "local only"); a Windows VM without an agent is reached directly on the LAN. It refuses while someone is actively using the machine, pins each machine's certificate, and asks for the Windows credentials every time (never stored). Design: [docs/REMOTE_DESKTOP_DESIGN.md](docs/REMOTE_DESKTOP_DESIGN.md).
- **Settings → Database** (admins): enter how many VMs and agents you expect (and the database machine's RAM and cores); the page estimates the database size and growth, recommends the database machine, the backend's connection pool, how long to keep the audit log and sign-in records, and PostgreSQL settings with copy-paste commands (for PostgreSQL installed directly or in Docker Compose). The pool applies at the backend's next start; old rows are cleaned up every 6 hours (the audit log is kept forever unless you set a number of days).
- **Light and dark themes**, and a layout that fits any window size.
- **Sessions:** the Proxmox ticket renews in the background; you're logged out after 30 minutes without activity.

## Tech stack
- **Frontend:** React 18, TypeScript, Vite 4, Tailwind CSS 3, TanStack React Query 5, Axios, noVNC 1.3.0, xterm.js 6
- **Backend:** Python, FastAPI, SQLAlchemy 2 (async, asyncpg), httpx and requests, websockets 13, asyncssh
- **Agent:** Python 3.11+, websockets, psutil, mss, pywin32 (Windows)
- **Database:** PostgreSQL 16

## Prerequisites
- A Proxmox VE server (developed against 9.1) and a Proxmox user for the app (default `app@pve`) with VM, storage and console rights
- PostgreSQL
- Python 3.11 or newer
- Node.js 18 or newer

## Run it for development

### 1. Backend
Create `backend/.env`:

```ini
PROXMOX_HOST=pve.home.lab
PROXMOX_PORT=8006
PROXMOX_API=https://pve.home.lab:8006/api2/json
PROXMOX_USER=app@pve
PROXMOX_PASSWORD=<the app user's password>
VERIFY_SSL=false
DATABASE_URL=postgresql+asyncpg://<user>:<password>@<db-host>:5432/<database>
```

Optional: `PROXMOX_USER_REALM` (the realm for plain-name sign-ins, default `pve`), `PROXMOX_IP`, `ISO_IMAGES_PATH`, `QCOW2_IMAGES_PATH`, `CLOUD_IMAGE_STORAGE`, `CLOUD_IMAGE_<ID>`, `SNIPPETS_PATH`, `SNIPPETS_STORAGE`.

Several services still use the hard-coded address `https://pve.home.lab:8006`, so that name must resolve to your Proxmox server (for example through your hosts file or DNS).

```bash
cd backend
python -m venv .venv
.venv/Scripts/activate          # Windows; on Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

The backend checks the database at startup and exits if it can't reach it. If it won't start, check PostgreSQL first. On Windows, set `PYTHONIOENCODING=utf-8` if you redirect its output to a file.

### 2. Frontend
```bash
cd frontend
npm install
npm run dev
```

Open http://localhost:5173. The frontend expects the backend at `http://localhost:8000`.

Don't start the dev server with `--host`: Vite 4's dev server has known vulnerabilities.

### 3. First sign-in and users
Sign in with a Proxmox administrator (for example `root@pam`), open **User Management** and click **Set up now**. That creates the groups `lpve-admin`, `lpve-operator` and `lpve-viewer`, a `LocalPVEOperator` role and their permissions in Proxmox. Then add users. Each one is a Proxmox user in the `pve` realm and signs in with just their name.

Accounts made with older versions of the app are listed under **Older app accounts** until you move them to Proxmox (pick a password; a name with spaces becomes `worker-1`).

### 4. Agents
The agent must be able to reach the backend, so run the backend on an address the machines can see (`python main.py` listens on `0.0.0.0:8000`; the README's `uvicorn` line above listens on `127.0.0.1` only) and allow port 8000 through the host's firewall. Keep it on a trusted network: in development the agent's secret travels over plain HTTP.

1. Sign in as an admin, open **Agents** and create an enrollment token (single use and 24 hours by default). The token is shown once.
2. Install it on the machine:
   - **Windows, `lpve-agent.exe` (recommended, no Python needed):** download it from the Agents page (the backend serves `agent/dist/lpve-agent.exe`; build it once with `agent\build_exe.ps1`). Double-click it and enter the server and the token, or run `lpve-agent.exe install --server http://<backend>:8000 --token <token>` as administrator. It installs to `C:\Program Files\LocalPVE-Agent` and registers the `LPVEAgent` service (LocalSystem). It isn't code-signed, so SmartScreen may warn.
   - **Windows with Python:** the PowerShell command from the Agents page, in an elevated PowerShell. It needs Python 3.11+ (it installs Python 3.12 through `winget` if none is found), installs to `C:\Program Files\LocalPVE-Agent` and registers the same service.
   - **Linux:** as root (`sudo`). It needs `python3` 3.11+ and installs `python3-venv` through apt if it's missing, then installs to `/opt/lpve-agent` with a systemd unit.
3. The agent shows up in the Agents table within a few seconds. Its row matches a Proxmox VM when a MAC address matches.

To remove an agent, delete it on the Agents page and uninstall it on the machine (`lpve-agent.exe uninstall`, `install-windows.ps1 -Uninstall` or `install-linux.sh --uninstall`). Details: [agent/README.md](agent/README.md); the protocol and API: [docs/AGENTS_DESIGN.md](docs/AGENTS_DESIGN.md).

## Docker
Copy `.env.example` to `.env` in the repo root and fill it in, then:

```bash
docker compose up -d
```

This starts PostgreSQL, the backend (port 8000) and the frontend served by nginx (port 80), plus [Silo](https://github.com/pgsty/silo), an S3-compatible storage server (a maintained MinIO fork; API on 9000, web console on 9001).

- `.env` must set `POSTGRES_PASSWORD`, `SILO_ROOT_USER` and `SILO_ROOT_PASSWORD` (your own; nothing is filled in for you). Compose refuses to start without the Silo login.
- The backend also reads `backend/.env` (Proxmox settings). It is passed in at run time and never copied into the image.
- Open the app at `http://<docker-host>/`. The frontend calls the backend through its own nginx (`/api`), so it works from any machine without CORS settings.
- Agents connect to the backend directly on port 8000. The Agents page shows the address to use. If that address is wrong (for example on a multi-homed host), set `AGENT_SERVER_URL=http://<docker-host>:8000` in `.env`.
- The backend container resolves `pve.home.lab` through `DNS_SERVER` (default `10.0.0.101`, then 1.1.1.1), with a fixed entry (`PVE_IP`, default `10.0.0.100`) for when no DNS answers.
- `./agent` is mounted read-only into the backend, so the agent downloads and self-updates work. Build `agent/dist/lpve-agent.exe` first if you want the Windows exe offered.
- The compose network uses `172.28.0.0/24` so the frontend has a fixed address; the backend trusts forwarded client addresses only from that address. If the subnet is taken on your host, change `COMPOSE_SUBNET` and `FRONTEND_IP` together.

## Scripts
| Command | What it does |
|---|---|
| `npm run dev` | Development server on port 5173 |
| `npm run build` | Production build into `frontend/dist`. It does not type-check |
| `npx tsc --noEmit` | Type check |
| `npm run preview` | Serve the production build locally |

`npm run lint` doesn't do anything useful yet: there is no ESLint configuration.

## Proxmox host setup
To let thin pools grow on their own, edit `/etc/lvm/lvm.conf` on the Proxmox host, uncomment and set:

```
activation {
    thin_pool_autoextend_threshold = 75
    thin_pool_autoextend_percent   = 20
}
```

For cloud-image VMs, copy the images to the node's import storage first (for example `/var/lib/vz/import/ubuntu-24.04.qcow2`). The app doesn't download them.

## Troubleshooting
- **noVNC "top-level await" errors:** `@novnc/novnc` must stay at exactly `1.3.0`; newer versions break the import the console uses. Reinstall it with `npm install @novnc/novnc@1.3.0`.
- **The console tab says "Not Found":** the backend is running old code. Restart it.
- **`TypeError` about `extra_headers` in the console relay:** install the pinned `websockets==13.1` from `requirements.txt`.
- **Remote SSH says the backend lacks asyncssh:** run `pip install -r requirements.txt` in the Python that runs the backend, then restart it.
- **Remote SSH: "Authentication failed" for `root`:** most Linux servers refuse password logins for root (OpenSSH's default `PermitRootLogin prohibit-password`). Use a regular user, or a key for root.
- **Remote SSH: "The VM reports no IP address":** the relay only connects to the IPs the VM's QEMU guest agent reports. Install and start `qemu-guest-agent` in the VM and enable the agent option on the VM in Proxmox.
- **An agent stays offline:** check that the machine can open `http://<backend>:8000` (firewall), then read its log (`C:\ProgramData\LocalPVE-Agent\agent.log` or `/var/log/lpve-agent.log`). "credentials rejected" means the agent was deleted or disabled in the app: enroll it again with a new token.
- **Dependency problems:** delete `frontend/node_modules` and `package-lock.json`, run `npm cache clean --force`, then `npm install`.
