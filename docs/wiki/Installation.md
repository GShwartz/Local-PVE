# Installation

This page explains how to install Local-PVE with the install scripts in the `install/` folder: what you need first, what each script does, every option, how to run it again, how to fix common problems and how to uninstall. Once it's installed, go on to [Getting started](Getting-Started.md).

**Contents**

- [The short version](#the-short-version)
- [Before you start](#before-you-start)
  - [What you need](#what-you-need)
  - [The `pve.home.lab` name](#the-pvehomelab-name)
  - [Ports](#ports)
- [What the installer does](#what-the-installer-does)
  - [Linux in detail](#linux-in-detail)
  - [Windows in detail](#windows-in-detail)
  - [macOS in detail](#macos-in-detail)
- [How the app is served](#how-the-app-is-served)
- [Options](#options)
  - [Proxmox](#proxmox)
  - [Database](#database)
  - [Web server and services](#web-server-and-services)
  - [Docker](#docker)
  - [General](#general)
- [Passwords](#passwords)
- [Run it without questions](#run-it-without-questions)
- [Docker instead](#docker-instead)
- [Update or change settings](#update-or-change-settings)
- [Managing the services](#managing-the-services)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)
- [Installing by hand](#installing-by-hand)

## The short version

1. Get the code:

   ```bash
   git clone https://github.com/GShwartz/Local-PVE.git
   cd Local-PVE
   ```

2. Run the installer for your system and answer its questions:

   | System | Command |
   |---|---|
   | Linux (Debian, Ubuntu) | `sudo bash install/install-linux.sh` |
   | Windows (PowerShell **as administrator**) | `powershell -ExecutionPolicy Bypass -File .\install\install-windows.ps1` |
   | macOS (Homebrew) | `bash install/install-macos.sh` (as your normal user, not `sudo`) |

3. Open the address it prints at the end and sign in with a Proxmox administrator (for example `root@pam`). Open **User Management** and click **Set up now** (see [Users and roles](Users-and-Roles.md)).

The installer asks for:

- the Proxmox host (default `pve.home.lab`), port (`8006`), the user the app signs in as (`app@pve`) and its password;
- whether to install PostgreSQL on this machine (the default) or use a database server you already have.

Everything else has a sensible default. You can run the script again at any time: it keeps your settings and only changes what's needed.

## Before you start

### What you need

- **A Proxmox VE server** (developed against 9.1) and a Proxmox user for the app, by default `app@pve`, with rights on VMs, storage and the console. The installer only stores its password; it doesn't create the user.
- **A machine for Local-PVE**:
  - Linux: Debian 12/13 or Ubuntu 22.04/24.04 (fully supported). RHEL, Rocky, AlmaLinux 9 and Fedora work on a best-effort basis.
  - Windows 10/11 or Windows Server 2019+, with `winget` (App Installer).
  - macOS 13 or newer with [Homebrew](https://brew.sh).
  - Or any machine with Docker (see [Docker instead](#docker-instead)).
- **Internet access** while installing (packages from your OS, Python packages from PyPI, npm packages).
- **Administrator rights**: `sudo` on Linux, an elevated PowerShell on Windows. On macOS, run as your own user; it asks for `sudo` only to edit `/etc/hosts`.

The scripts install the rest when it's missing:

| | Linux | Windows | macOS |
|---|---|---|---|
| Python 3.11-3.14 | distro packages (`python3`, `python3-venv`) | `winget` Python 3.12 | `brew` python@3.12 |
| Node.js 20+ (24 recommended) | NodeSource repository, Node 24 | `winget` Node.js LTS | `brew` node@24 |
| git | distro package | `winget` Git | already there or `brew` |
| PostgreSQL (local database only) | distro package | `winget` PostgreSQL 16 | `brew` postgresql@16 |
| Web server | nginx | Python (`install/serve_frontend.py`) | nginx |

### The `pve.home.lab` name

Some parts of the backend still use the fixed address `https://pve.home.lab:8006`, even if you enter another Proxmox host. That name must resolve to your Proxmox server on the Local-PVE machine, through your DNS or the hosts file. The installer checks it and warns you if it doesn't resolve. Add `--add-hosts-entry` (Windows: `-AddHostsEntry`) together with `--proxmox-ip 192.0.2.10` and it adds the line `192.0.2.10 pve.home.lab` to the hosts file for you.

### Ports

| Port | What | Who needs it |
|---|---|---|
| 80 (Linux nginx), 8081 (macOS nginx), 8080 (Python web server) | the app in the browser | everyone who uses the app |
| 8000 | the backend | the browser (Python web server only) and **every agent** |
| 5432 | PostgreSQL (local, listens on `127.0.0.1` only) | nobody else |

The backend listens on all addresses (`0.0.0.0`) because agents connect to it directly. Open the ports in your firewall if other machines need them: the scripts don't change `ufw` or `firewalld`; on Windows, `-OpenFirewall` adds the rules.

> **Security:** the backend enforces roles and permissions, but its API still has known weak spots (sign-in tickets travel in URLs, and some routes need no sign-in). Install it on a trusted network only, and don't expose the backend's port 8000.

## What the installer does

Every script runs the same steps, in this order:

1. **Prerequisites.** Installs what's missing (see the table above). `--skip-prereqs` skips this if you installed them yourself.
2. **Proxmox settings.** Writes `PROXMOX_HOST`, `PROXMOX_PORT`, `PROXMOX_API`, `PROXMOX_USER`, `PROXMOX_USER_REALM`, `PROXMOX_PASSWORD`, `VERIFY_SSL` and, if you gave one, `PROXMOX_IP` into `backend/.env`.
3. **Database.** Either installs PostgreSQL, creates the database `local_pve` and the user `lpve`, and writes `DATABASE_URL`; or writes the `DATABASE_URL` you gave it; or keeps the one already in `backend/.env`.
4. **Backend.** Creates `backend/.venv` and installs `backend/requirements.txt` into it. (This includes `pycdlib`, which [unattended installs](Create-VM.md#unattended-installs) of Ubuntu, the Red Hat family and Windows need to build their seed CDs. If you install by hand, run `pip install -r backend/requirements.txt` too.)
5. **Frontend.** Runs `npm ci` (skipped when `node_modules` is already up to date) and `npm run build` into `frontend/dist`, with `VITE_API_BASE` set for the chosen web server.
6. **Web server.** Serves `frontend/dist` (see [How the app is served](#how-the-app-is-served)).
7. **Services.** Starts the backend (and the Python web server, if used) at boot and restarts it if it stops.
8. **Checks.** Connects to the database and signs in to Proxmox with the saved settings, then prints the address to open.

### Linux in detail

- Must run as root (`sudo`). Files in the repo (the venv, `node_modules`, `frontend/dist`, `backend/.env`) belong to the **owner of the repo folder**, and the services run as that user. If root owns the repo, the script creates a system user `localpve` and gives it the folder. `--service-user NAME` picks someone else.
- PostgreSQL comes from the distribution. The role and database are created with `psql` as the `postgres` user; on RHEL-like systems the script first initialises the cluster and switches local TCP sign-in from `ident` to `md5` in `pg_hba.conf`.
- nginx serves a copy of `frontend/dist` from `/var/www/local-pve` and proxies `/api/` and `/ws/` to the backend on `127.0.0.1:8000`, the same rules as the Docker image. The site is `/etc/nginx/sites-available/local-pve` (Debian/Ubuntu) or `/etc/nginx/conf.d/local-pve.conf` (RHEL/Fedora). On port 80, Debian's default site is switched off; `--uninstall` switches it back on. With SELinux enforcing, the script allows nginx to connect to the backend (`httpd_can_network_connect`).
- systemd units: `local-pve-backend.service` (and `local-pve-web.service` with `--web python`). Without systemd (for example in a container) no services are registered; the script prints the command to start the backend by hand.

### Windows in detail

- Must run in an elevated PowerShell (Windows PowerShell 5.1 or PowerShell 7). If scripts are blocked, start it with `powershell -ExecutionPolicy Bypass -File .\install\install-windows.ps1`.
- Programs come from `winget`. Open a new PowerShell after the first run if `python` or `node` aren't found in your old one.
- **Local PostgreSQL:** if none is installed, the script installs PostgreSQL 16 with `winget` and gives its `postgres` superuser a generated password, saved in `C:\ProgramData\Local-PVE\postgres-superuser.txt` (readable by Administrators only). If PostgreSQL is already installed, it asks for the `postgres` password (or takes `-PostgresSuperPasswordFile`) to create the app's database and user.
- The frontend is served by `install\serve_frontend.py` (Python's standard library, no extra software). The browser calls the backend directly on port 8000, so the script sets `CORS_ORIGINS` in `backend\.env` to this PC's names and addresses. nginx isn't used on Windows.
- Two scheduled tasks, `\Local-PVE\Backend` and `\Local-PVE\Web`, start 30 seconds after boot (so PostgreSQL is up) and are checked every 2 minutes: a stopped task starts again, a running one is left alone. They run **as you** without storing your password ("S4U"); `-ServiceAccount System` runs them as SYSTEM instead.
- `backend\.env` and `.env` are readable only by you, SYSTEM and Administrators.

### macOS in detail

- Run it as your normal user. Homebrew refuses root, and the app runs as your own launchd agents.
- PostgreSQL 16 from Homebrew runs as your user (`brew services`); your macOS user is its superuser, so no extra password is needed to create the database.
- nginx from Homebrew serves a copy of the app from `$(brew --prefix)/var/www/local-pve` on **port 8081** (Homebrew's own default server keeps 8080). The site is `$(brew --prefix)/etc/nginx/servers/local-pve.conf`.
- launchd agents `com.local-pve.backend` (and `com.local-pve.web` with `--web python`) in `~/Library/LaunchAgents`. They start when you log in and restart if they crash. Logs: `~/Library/Logs/local-pve-backend.log`.
- The first time the backend starts, macOS may ask whether Python may accept incoming connections. Allow it, or agents can't connect.

## How the app is served

| `--web` | Default on | How it works | Notes |
|---|---|---|---|
| `nginx` | Linux, macOS | nginx serves the app and passes `/api/` and `/ws/` to the backend on the same address | No CORS settings. The browser only needs the web port; agents still use port 8000. |
| `python` | Windows (the only server there) | `install/serve_frontend.py` serves the files; the browser calls `http://<host>:8000` directly | The script writes `CORS_ORIGINS`. If you open the app under a name it didn't list, add that origin to `CORS_ORIGINS` in `backend/.env` and restart the backend. |
| `none` | | only builds `frontend/dist` | Serve it with your own web server. Use `--api-base` to say where the browser finds the backend. |

`--public-host NAME` sets the address the Python mode builds into the frontend (default: this machine's main IP address). Use a DNS name if the IP can change.

## Options

Linux and macOS take `--long-options`; Windows takes `-Parameters`. Run the script with `--help` (Windows: `-Help`) to see them.

### Proxmox

| Linux / macOS | Windows | Default | What |
|---|---|---|---|
| `--proxmox-host NAME` | `-ProxmoxHost` | `pve.home.lab` | Proxmox host name or IP |
| `--proxmox-port N` | `-ProxmoxPort` | `8006` | API port |
| `--proxmox-user USER` | `-ProxmoxUser` | `app@pve` | the user the app signs in as |
| `--proxmox-realm REALM` | `-ProxmoxRealm` | `pve` | realm for plain-name sign-ins (`PROXMOX_USER_REALM`) |
| `--proxmox-ip IP` | `-ProxmoxIp` | | `PROXMOX_IP`; also used by `--add-hosts-entry` and, in Docker mode, as `PVE_IP` |
| `--proxmox-password-file F` | `-ProxmoxPasswordFile` | | read the password from the first line of a file |
| `--verify-ssl true\|false` | `-VerifySsl` | `false` | check Proxmox's TLS certificate |
| `--add-hosts-entry` | `-AddHostsEntry` | | add `<ip> pve.home.lab` to the hosts file if the name doesn't resolve |

### Database

| Linux / macOS | Windows | Default | What |
|---|---|---|---|
| `--db local` | `-Database local` | yes | install PostgreSQL here and create the database and user |
| `--db existing` | `-Database existing` | | use a server you already have |
| `--database-url-file F` | `-DatabaseUrlFile` | | the `DATABASE_URL` for an existing server, in a file |
| `--db-name NAME` | `-DbName` | `local_pve` | database name (local) |
| `--db-user NAME` | `-DbUser` | `lpve` | database user (local) |
| `--db-password-file F` | `-DbPasswordFile` | generated | the local user's password |
| `--reset-db-password` | `-ResetDbPassword` | | the local user already exists: set its password again |
| | `-PostgresSuperPasswordFile F` | | Windows: password of `postgres` for a PostgreSQL that was already installed |

`DATABASE_URL` looks like `postgresql+asyncpg://USER:PASSWORD@HOST:5432/DATABASE`. Write special characters in the password URL-encoded (`@` as `%40`, `:` as `%3A`, `/` as `%2F`). A `postgresql://` URL is converted for you. The database must exist and the user must be allowed to create tables in it; the backend creates its tables at start-up.

### Web server and services

| Linux / macOS | Windows | Default | What |
|---|---|---|---|
| `--web nginx\|python\|none` | `-Web python\|none` | nginx (Windows: python) | see [How the app is served](#how-the-app-is-served) |
| `--web-port N` | `-WebPort` | 80 / 8081 (macOS) / 8080 (python) | port of the app |
| `--backend-port N` | `-BackendPort` | `8000` | port of the backend |
| `--backend-bind ADDR` | `-BackendBind` | `0.0.0.0` | address the backend listens on |
| `--public-host NAME` | `-PublicHost` | this machine's IP | address browsers and agents use |
| `--api-base URL` | `-ApiBase` | | override `VITE_API_BASE` for the build |
| `--agent-server-url URL` | `-AgentServerUrl` | worked out | `AGENT_SERVER_URL`, the address agents dial, if the Agents page shows a wrong one |
| `--service` / `--no-service` | `-NoService` | services on | register services (systemd, scheduled tasks, launchd) |
| `--service-user USER` | `-ServiceAccount CurrentUser\|System` | repo owner / you | who the services run as |
| | `-OpenFirewall` | off | Windows Firewall rules for the web and backend ports |

### Docker

| Linux / macOS | Windows | What |
|---|---|---|
| `--docker` | `-Docker` | use Docker Compose instead of a native install |
| `--silo-password-file F` | `-SiloPasswordFile` | password for Silo (S3 storage), 8+ characters |
| `--generate-silo-password` | `-GenerateSiloPassword` | let the script make one up (saved in `.env`) |

### General

| Linux / macOS | Windows | What |
|---|---|---|
| `--reconfigure` | `-Reconfigure` | ask again for settings already in `backend/.env` |
| `-y`, `--yes` | `-Yes` | never ask; fail if something required is missing |
| `--skip-prereqs` | `-SkipPrereqs` | don't install system packages |
| `--skip-build` | `-SkipBuild` | don't build the frontend |
| `--clean-build` | `-CleanBuild` | reinstall `frontend/node_modules` even if it's up to date |
| `--python PATH` | `-PythonPath` | the Python (3.11-3.14) to create the venv with |
| `--uninstall [--purge]` | `-Uninstall [-Purge]` | see [Uninstall](#uninstall) |
| `--dry-run` | `-DryRun` | show what would happen without changing anything |
| `-h`, `--help` | `-Help` | the list of options |

## Passwords

The scripts never show a password, never put one on another program's command line and never write one to a log.

- **Proxmox password:** typed at the prompt (hidden), or from `--proxmox-password-file`, or from the environment variable `LPVE_PROXMOX_PASSWORD`. On Linux and macOS `--proxmox-password VALUE` also works, but the value ends up in your shell history and the process list, so the script warns you.
- **Existing database:** `--database-url-file`, `LPVE_DATABASE_URL` or the prompt (hidden).
- **Local database user:** `--db-password-file` or `LPVE_DB_PASSWORD`. Without one, the script generates a random 32-character password, because it creates this database itself. It's saved only inside `DATABASE_URL` in `backend/.env`, and the script tells you so.
- **Docker:** `POSTGRES_PASSWORD` is generated if `.env` doesn't have a real one yet (saved in `.env`). `SILO_ROOT_PASSWORD` is never made up silently: you type it, give it with `--silo-password-file` / `LPVE_SILO_PASSWORD`, or ask for one with `--generate-silo-password`.
- **Windows PostgreSQL superuser:** generated only when the script installs PostgreSQL itself; saved in `C:\ProgramData\Local-PVE\postgres-superuser.txt`. The PostgreSQL installer receives it as an option for the few seconds it runs.

`backend/.env` and `.env` are readable only by their owner (mode 600 on Linux and macOS; on Windows only you, SYSTEM and Administrators). The script keeps any other lines you added to them. A password can't contain `${` (the backend would treat it as a variable), and one with both `$` and a quote or backslash can't be stored safely; the script stops and tells you to pick another.

## Run it without questions

Everything can come from options, for automation:

```bash
# Linux: local database, Proxmox password from a file only root can read
sudo bash install/install-linux.sh --yes \
  --proxmox-host 192.0.2.10 --proxmox-ip 192.0.2.10 --add-hosts-entry \
  --proxmox-password-file /root/pve-app-password.txt

# Linux: an existing database server, the frontend on port 8080
# (/root/lpve-db-url.txt holds one line: postgresql+asyncpg://lpve:PASSWORD@db.example.lan:5432/local_pve)
sudo bash install/install-linux.sh --yes --db existing --database-url-file /root/lpve-db-url.txt \
  --web-port 8080 --proxmox-password-file /root/pve-app-password.txt
```

```powershell
# Windows: local database, open the firewall
.\install\install-windows.ps1 -Yes -ProxmoxPasswordFile C:\secrets\pve.txt -OpenFirewall
```

Use `--dry-run` (`-DryRun`) first to see what would happen.

## Docker instead

`--docker` (Windows: `-Docker`) doesn't install anything on the machine itself. You need Docker with the Compose plugin (Docker Desktop on Windows and macOS). The script:

1. copies `.env.example` to `.env` if there's none, and sets `POSTGRES_USER` (`lpve` for a new `.env`), `POSTGRES_PASSWORD` (generated if unset) and `SILO_ROOT_PASSWORD`; plus `PVE_IP` and `AGENT_SERVER_URL` if you gave them;
2. writes the Proxmox settings to `backend/.env`;
3. runs `docker compose up -d --build`.

The app is then on `http://<host>/`, the backend on port 8000 and the Silo console on port 9001. More about the Docker setup (DNS, the fixed network, building the agent exe) is in the README's **Docker** section.

Once the database volume exists, the script never changes `POSTGRES_PASSWORD`: PostgreSQL keeps the password it was created with.

## Update or change settings

To update Local-PVE, get the new code and run the installer again:

```bash
git pull
sudo bash install/install-linux.sh      # or the Windows / macOS command
```

It reinstalls the Python packages, rebuilds the frontend and restarts the services. Your settings stay. To change a setting, either pass the option (it wins over what's saved), run with `--reconfigure` to be asked again, or edit `backend/.env` and restart the backend.

## Managing the services

| | Linux | Windows | macOS |
|---|---|---|---|
| Status | `systemctl status local-pve-backend` | `Get-ScheduledTask -TaskPath \Local-PVE\` | `launchctl print gui/$(id -u)/com.local-pve.backend` |
| Restart | `sudo systemctl restart local-pve-backend` | `Stop-ScheduledTask -TaskPath \Local-PVE\ -TaskName Backend; Start-ScheduledTask -TaskPath \Local-PVE\ -TaskName Backend` | `launchctl kickstart -k gui/$(id -u)/com.local-pve.backend` |
| Logs | `journalctl -u local-pve-backend -f` | `backend\local-pve.log` | `~/Library/Logs/local-pve-backend.log` |

The backend also writes its own log to `backend/local-pve.log` on every system.

To see why the backend won't start, stop the service and run it by hand in a terminal:

```bash
cd backend
.venv/bin/python -m uvicorn main:app --host 0.0.0.0 --port 8000     # Windows: .\.venv\Scripts\python.exe -m uvicorn ...
```

## Troubleshooting

**"database: NOT reachable" or the backend stops right after it starts.** The backend exits when it can't reach PostgreSQL. Check that PostgreSQL runs (`systemctl status postgresql`, `Get-Service postgresql*`, `brew services list`) and that `DATABASE_URL` in `backend/.env` is right. Special characters in the password must be URL-encoded.

**"the database user 'lpve' already exists and backend/.env doesn't have its password".** An earlier install created the user, but its password is no longer in `backend/.env`. Pass it with `--db-password-file`, set a new one with `--reset-db-password`, or choose another `--db-user`.

**"proxmox: sign-in ... failed (wrong user or password)".** The `app@pve` password in `backend/.env` doesn't match Proxmox. Run the installer with `--reconfigure` or `--proxmox-password-file`, or reset the user's password in Proxmox.

**"pve.home.lab does not resolve".** See [The pve.home.lab name](#the-pvehomelab-name).

**The browser shows the page but every action fails (Python web server / Windows).** Usually CORS: you opened the app under a name or address that isn't in `CORS_ORIGINS`. Add it (for example `http://lpve.example.lan:8080`) to `CORS_ORIGINS` in `backend/.env` and restart the backend, or re-run the installer with `--public-host lpve.example.lan`.

**nginx shows its own welcome page, or `nginx -t` fails.** Another site already uses the port. Re-run with `--web-port 8081`, or remove the other site. On RHEL/Fedora the default server in `/etc/nginx/nginx.conf` may win on port 80.

**"Node.js 20+ is required" on Windows right after installing it.** `winget` changed `PATH`, but your PowerShell still has the old one. Open a new elevated PowerShell and run the script again.

**`npm ci` fails.** Run with `--clean-build`. If that fails too, delete `frontend/node_modules` and try again. The frontend needs Node.js 20 or newer.

**Ubuntu 22.04 / Debian 11: "no Python 3.11-3.14 found".** These ship an older Python. On Ubuntu 22.04 the script tries the `python3.11` package; otherwise install Python 3.11+ yourself (for example from the deadsnakes PPA) and pass `--python /usr/bin/python3.11`.

**Agents can't connect.** Port 8000 must be reachable from the agent's machine. Open it in the firewall (`sudo ufw allow 8000/tcp`, `-OpenFirewall` on Windows). If the Agents page shows a wrong server address, set `--agent-server-url http://<host>:8000`.

**Unattended installs don't work.** "The server can't build seed CDs" means `pycdlib` is missing: run `pip install -r backend/requirements.txt` in the backend's Python (`backend/.venv`) and restart the backend. Unattended **Debian** installs download their answers from the backend over HTTP, so new VMs must reach port 8000; if the Create VM form says the server doesn't know its address on the VM network, or picks a wrong one, set `AUTOINSTALL_BASE_URL=http://<address the VMs can reach>:8000` in `backend/.env` and restart the backend.

**Docker: "set SILO_ROOT_PASSWORD in .env".** Compose refuses to start without it. Re-run with `--docker` and give the password.

**Docker: the backend can't sign in to the database after you deleted `.env`.** The database volume keeps its first password. Put the old `POSTGRES_PASSWORD` back in `.env`, or delete the volume (`docker compose down -v`, which deletes the data).

## Uninstall

```bash
sudo bash install/install-linux.sh --uninstall          # Linux
bash install/install-macos.sh --uninstall               # macOS
```

```powershell
.\install\install-windows.ps1 -Uninstall                # Windows, elevated
```

This removes the services (systemd units, scheduled tasks or launchd agents), the nginx site and its copy of the app, and on Windows the firewall rules. Add `--purge` (`-Purge`) to also delete `backend/.venv`, `frontend/node_modules` and `frontend/dist`.

It never deletes `backend/.env`, the database or the programs it installed. To remove those too:

- **Local database on Linux:** `sudo -u postgres dropdb local_pve && sudo -u postgres dropuser lpve`, then `sudo apt remove postgresql` if nothing else uses it.
- **Local database on macOS:** `$(brew --prefix postgresql@16)/bin/dropdb local_pve`, then `brew services stop postgresql@16 && brew uninstall postgresql@16`.
- **Local database on Windows:** `winget uninstall PostgreSQL.PostgreSQL.16`; then delete `C:\ProgramData\Local-PVE`.
- **Docker:** `docker compose down` in the repo folder; `docker compose down -v` also deletes the database and Silo data.
- **Settings:** delete `backend/.env` (and `.env` for Docker).
- **The hosts entry**, if the script added one: delete the line ending in `# Local-PVE installer` from `/etc/hosts` (Windows: `C:\Windows\System32\drivers\etc\hosts`).

## Installing by hand

If you'd rather not use the scripts, or want a development setup with live reload, follow **Run it for development** in the README: create `backend/.env`, `pip install -r requirements.txt` in a venv, start `uvicorn`, then `npm install` and `npm run dev` in `frontend`.
