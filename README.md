# Local-PVE

A web app for managing virtual machines on a Proxmox VE server. A FastAPI backend talks to the Proxmox API; a React frontend shows the VMs and their controls. PostgreSQL stores app users, an audit log and VM metadata.

> **Security:** the backend has no authentication of its own yet. Users are real Proxmox users, so Proxmox enforces their roles; older app accounts act through the shared app user, and for them roles are enforced only in the browser. Run it on a trusted network only and don't expose port 8000. Details and the fix plan are in [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md).

## Features
- **VM table:** start, stop, shut down, reboot, suspend and resume, clone, remove. Stop, Shutdown and Suspend ask for confirmation; Remove asks you to type the VM name (with a copy button). Inline CPU and RAM edits, search by name, OS or IP.
- **Console:** opens in a new tab inside the app (noVNC through a backend relay). It also works for a stopped VM: admins get a Start button and a Power menu (Start, Shutdown, Reboot, Pause/Resume, Reset, Stop).
- **Create VM:** from an ISO (pick one on the node, or upload one) or from a cloud image staged on the node, with Cloud-Init user, password, SSH keys and custom scripts.
- **Snapshots, disks and network cards** in each VM's expanded row.
- **Users and roles** (admin, operator, viewer): users are real Proxmox users who sign in with a plain name (`gil`, not `gil@pve`). Admins create them, change roles, reset passwords and disable or delete them in User Management. Also an audit log, and settings.
- **Light and dark themes**, and a layout that fits any window size.
- **Sessions:** the Proxmox ticket renews in the background; you're logged out after 30 minutes without activity.

## Tech stack
- **Frontend:** React 18, TypeScript, Vite 4, Tailwind CSS 3, TanStack React Query 5, Axios, noVNC 1.3.0
- **Backend:** Python, FastAPI, SQLAlchemy 2 (async, asyncpg), httpx and requests, websockets 13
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

## Docker
Copy `.env.example` to `.env` in the repo root and fill it in, then:

```bash
docker compose up -d
```

This starts PostgreSQL, the backend (port 8000) and the frontend served by nginx (port 80), plus MinIO and a Harbor registry. The compose file still has default secrets for MinIO and Harbor; change them before using it anywhere shared.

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
- **Dependency problems:** delete `frontend/node_modules` and `package-lock.json`, run `npm cache clean --force`, then `npm install`.
