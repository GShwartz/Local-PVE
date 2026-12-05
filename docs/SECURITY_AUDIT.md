# Local-PVE: Security and Dependency Audit

**Date:** 2026-12-03, updated 2026-12-04 (see §7) · **Branch:** `NewLook`, now `Upgrade-dec-26` · **Scope:** `backend/`, `frontend/`, Dockerfiles, `docker-compose.yml`, helper scripts

**Method:**
- `npm audit` and `npm outdated`
- OSV.dev batch queries for every Python pin and every installed version
- `pip-audit` against the updated `requirements.txt`
- Manual review of all backend and frontend source

---

## 1. Summary

| Area | Before | After safe fixes | Remaining (needs a major upgrade) |
|---|---|---|---|
| npm (frontend) | 29 (1 critical, 19 high, 7 moderate, 2 low) | 5 (0 critical, 1 high, 4 moderate) | Vite 4 → 8; glob/minimatch via tailwind 3 → sucrase |
| Python (pinned `requirements.txt`) | 27+ advisories (incl. FastAPI 0.100 / Starlette 0.27, python-multipart, certifi **critical**, anyio **critical**) | 5 unique Starlette advisories | Starlette 1.x (FastAPI ≥ 0.164) |
| Leaked secrets in git | 1 password in 2 tracked files | 0 in the working tree | **Still in git history: rotate it** |
| Application-level issues | see §5 | unchanged (report only) | require code work |

---

## 2. Urgent actions (owner: you)

1. **Rotate the leaked password now.**
   - A plaintext password was committed in `install_postgres.sh` (`DB_PASS`) and pre-filled in `frontend/src/Components/Login.tsx` (login form default). Both are pushed to `origin` (GitHub).
   - The same value is used for the **Proxmox `app@pve` account** and the **PostgreSQL `gil` role** (`backend/.env`).
   - Rotate both, then update `backend/.env`.
   - The working tree no longer contains the value, but git history does. Rewriting history (`git filter-repo`) is optional and was **not** done.
   - Any old `frontend/dist` build also contains it; rebuild.
2. **The backend has no authentication or authorization.** Every endpoint is callable by anyone who can reach port 8000 (see §5.1). Until this is fixed, do not expose port 8000 beyond a trusted host.
3. **`POST /auth/refresh` gives an admin Proxmox ticket to any caller.** No credentials are needed (`backend/main.py:260-273`). This is the single most dangerous endpoint.

---

## 3. Dependency vulnerabilities

### 3.1 Python (`backend/requirements.txt`)

| Package | Was | Now | Advisories fixed (severity) |
|---|---|---|---|
| fastapi | 0.100.0 | 0.132.1 | CVE-2024-24762 (multipart ReDoS) |
| starlette (transitive, now explicit) | 0.27.0 | 0.52.1 | CVE-2024-47874 (high, multipart DoS), CVE-2025-54121, CVE-2025-62727 (high, Range header DoS) |
| python-multipart | 0.0.24 | 0.0.34 | CVE-2026-53539 (high), CVE-2026-42561 (high), CVE-2026-40347, CVE-2026-53537/53538/53540 |
| pydantic | 2.0.3 | 2.14.4 | CVE-2024-3772 (ReDoS) |
| requests | 2.31.0 | 2.34.2 | CVE-2024-35195 (`verify=False` sticks to the session; relevant here), CVE-2024-47081, CVE-2026-25645 |
| python-dotenv | 1.0.0 | 1.2.4 | CVE-2026-28684 |
| urllib3 (floor) | 2.4.0 installed | ≥ 2.8.0 | CVE-2025-66471, CVE-2025-66418, CVE-2026-21441, CVE-2026-44431, CVE-2026-97687, CVE-2026-97689 (all high), plus 2 moderate |
| certifi (floor) | 2025.1.31 installed | ≥ 2026.11.20 | **CVE-2026-144304 (critical)**: compromised emSign roots |
| anyio (floor) | 4.8.0 installed | ≥ 4.14.2 | **CVE-2026-63374 (critical)**: TLS hostname spoofing; CVE-2026-64847 |
| idna (floor) | 3.10 installed | ≥ 3.15 | CVE-2026-45409 |
| mako (floor, via alembic) | 1.3.10 installed | ≥ 1.4.3 | CVE-2026-41205 (high), CVE-2026-44307 (high), CVE-2026-102991 |
| uvicorn | 0.22.0 | 0.55.0 | none known; brought up to date |
| sqlalchemy / asyncpg / alembic | 2.0.36 / 0.30.0 / 1.13.1 | 2.0.58 / 0.32.0 / 1.20.1 | none known; brought up to date (asyncpg 0.32 has wheels for current Python) |
| **httpx** | *missing* | 0.28.1 | It was imported by `vm_service`, `agent_service` and `Disk/*` but not declared |
| **websockets** | *missing* | 13.1 | It was imported by `main.py` but not declared. See note below |

**websockets note:** the console relay in `main.py` (`/ws/console/{node}/{vmid}`) calls `websockets.connect(..., extra_headers=...)`. websockets 14+ removed that keyword, so on the 15.0.1 version installed locally the VNC WebSocket proxy raises `TypeError`. Pinning 13.1 (no known advisories) restores it. Migrating to `additional_headers` plus websockets ≥ 14 is a deferred change.

**Remaining (deferred, need Starlette ≥ 1.3.1, i.e. FastAPI ≥ 0.164):**

| Advisory | Severity | Exposure in this app |
|---|---|---|
| CVE-2026-54283: `request.form()` limits ignored for urlencoded bodies | High | Low. No endpoint reads urlencoded forms; only multipart (`/upload-iso`) and JSON |
| CVE-2026-48710: Host header poisons `request.url.path` | Moderate | Low. No path-based security checks exist (there is no auth at all) |
| CVE-2026-48817: arbitrary method dispatch in `HTTPEndpoint` | Moderate | None. `HTTPEndpoint` is not used |
| CVE-2026-48818: SSRF/NTLM via UNC paths in `StaticFiles` (Windows) | High | None. `StaticFiles` is not used |
| CVE-2026-54282: path concatenated into authority | Low | Low |

**Local dev environment:** your global Python 3.13 install still has older versions (fastapi 0.115.11, urllib3 2.4.0, certifi 2025.1.31, websockets 15.0.1, …). Run `pip install -r backend/requirements.txt`, ideally in a venv.

### 3.2 npm (`frontend/`)

**Changes in `package.json`:**
- `axios` ^1.4.0 (1.11.0 installed) → ^1.22.0. Fixes 33 axios advisories, including prototype-pollution credential theft and header injection (several high).
- `postcss` ^8.5.6 → ^8.5.34. Fixes the high-severity sourceMappingURL path traversal and arbitrary file read.
- `@novnc/novnc` ^1.3.0 → `1.3.0` exact. Newer versions break the CommonJS `lib/rfb` import.
- **Removed (unused):**
  - `react-router-dom`: no imports anywhere. Clears the react-router / @remix-run/router advisories (high).
  - `css-loader` and `style-loader`: webpack loaders, which mean nothing under Vite. They pulled in webpack, terser and serialize-javascript (RCE advisory, high).
  - `@types/axios`: an obsolete stub, since axios ships its own types.
- After `npm install` and `npm audit fix` (no `--force`), the transitive dependencies were fixed:
  - cross-spawn 7.1.2, which fixes the **critical** Windows command injection
  - brace-expansion, js-yaml, flatted, nanoid, picomatch, rollup 3.30, source-map-js, fast-uri, browserslist, form-data, follow-redirects, ajv, @babel/core

**Remaining (5):**

| Package | Severity | Why not fixed | Fix |
|---|---|---|---|
| vite 4.5.14 (direct) | High | 12 dev-server advisories (path traversal, `server.fs.deny` bypasses on Windows, launch-editor command injection). They affect `npm run dev` only, not the nginx-served build | Upgrade to Vite 8 with `@vitejs/plugin-react` 6 (major). Until then, never run the dev server with `--host` |
| esbuild 0.18 (via vite) | Moderate | Same as above | Comes with the Vite upgrade |
| glob, minimatch, sucrase (via tailwindcss 3) | Moderate | Upstream version ranges | Tailwind 4 migration, or wait for a sucrase release |

### 3.3 Container images

| Image | Status | Action |
|---|---|---|
| `node:20-alpine` (frontend build) | **EOL** (April 2026) | **Changed** to `node:24-alpine` (LTS) |
| `nginx:1.27-alpine` (frontend) | Unsupported mainline branch | **Changed** to `nginx:1.30-alpine` (current stable) |
| `python:3.11-slim` (backend) | Supported until October 2027 | OK. Rebuild regularly for Debian patches |
| `postgres:16-alpine` | Supported | OK |
| `postgres:14-alpine` (harbor-db) | **EOL** (November 2026) | Upgrade to 16/17. This needs a dump and restore, so it is not done automatically |
| `goharbor/*:v2.10.0` | Out of support | Upgrade to a current Harbor release (follow Harbor's migration guide) |
| `minio/minio:latest` | Community images are no longer published; `latest` is stale | Pin a release ≥ `RELEASE.2025-10-15T17-29-55Z` (CVE-2025-62506 privilege escalation), or move to a maintained S3 alternative |
| `redis:7-alpine` | Floating tag | Re-pull. The patched 7.x has the fix for CVE-2025-49844 (critical, Lua use-after-free) |

---

## 4. Deprecated and end-of-life packages

| Package | Status | Remediation |
|---|---|---|
| eslint 8.57.1 | **Deprecated / EOL** | Migrate to ESLint 9+ with flat config (`eslint.config.js`) and add `typescript-eslint`. The current `npm run lint` checks only `js,jsx`, and there is no config file at all |
| @humanwhocodes/config-array, @humanwhocodes/object-schema | Deprecated (via eslint 8) | Removed by the ESLint 9 migration |
| inflight 1.0.6 | Deprecated (memory leak) (via eslint 8 → rimraf 3 → glob 7) | Same |
| rimraf 3.0.2, glob 7.2.3, glob 10.4.5 | Deprecated | Same / Tailwind 4 |
| vite 4 | Out of support | Vite 8 |
| React 18, Tailwind 3, lucide-react 0.x, TypeScript 5.8 | Superseded (19 / 4 / 1.x / 7), still functional | Plan as separate upgrades |
| `docker-compose.yml` `version: "3.9"` | Obsolete key; Compose ignores it with a warning | Remove the line |
| python-multipart import name `multipart` | Renamed to `python_multipart` | Handled inside Starlette; no app change needed |

---

## 5. Application security findings (not changed; code work required)

### 5.1 Critical

| # | Finding | Location | Fix |
|---|---|---|---|
| A1 | **No authentication or authorization on any backend endpoint.** Proxmox tickets are passed by the client, but DB-backed endpoints need nothing at all: `GET/POST/PATCH/DELETE /users`, `GET /audit-log`, VM and disk metadata, `POST /user/{dir}/vm-configs`, `/helpers/*` | `backend/main.py` (all routes) | Issue a server-side session (the `user_sessions` table already exists but its `session_id` is never returned) in an HttpOnly cookie. Add a `get_current_user` dependency and `require_role("admin")` on the admin routes |
| A2 | **`POST /auth/refresh` mints an admin Proxmox ticket for anyone** | `main.py:260-273`; called from `frontend/src/api.ts:47` | Require a valid app session and refresh only that session's ticket |
| A3 | **Roles are enforced only in the client.** `role` comes from localStorage, defaults to `'admin'` when missing, and `MachinesTable` never receives the role, so viewers see every action | `App.tsx:61,87`, `Login.tsx`, `Sidebar.tsx:29`, `App.tsx:204`, `Console/ConsolePage.tsx` (power controls shown to admins only, 2026-12-04) | Enforce roles on the backend (A1). Default to `viewer` in the UI |
| A4 | **App-user passwords use unsalted SHA-256** | `main.py:919-920` | Use argon2id (`argon2-cffi`) or bcrypt. Re-hash on next login |
| A5 | Leaked password (see §2) | `install_postgres.sh`, `Login.tsx` | **Fixed in the working tree.** Rotation still required |

### 5.2 High

| # | Finding | Location | Fix |
|---|---|---|---|
| B1 | Proxmox ticket and CSRF token are sent as **URL query parameters** on every request, end up in access logs, browser history and Referer headers, and are also stored in localStorage | `api.ts:13-20`, the console relay URL (`/ws/console/...?ticket=&vncticket=`, built in `Console/ConsolePage.tsx`), every backend route signature. `openProxmoxConsole.ts` no longer puts the ticket in a URL (2026-12-04) | Keep tickets server-side, keyed by session (A1). Send the CSRF token as a header |
| B2 | **TLS verification is disabled** for all Proxmox calls (`verify=False`, `CERT_NONE`). `VERIFY_SSL` is honoured only in `disk_expand` and the WebSocket proxy | all services, `main.py` | Honour `VERIFY_SSL` everywhere, or point `verify=` at the Proxmox CA bundle |
| B3 | **Proxmox host is hardcoded** as `https://pve.home.lab:8006` in 9 modules, ignoring `PROXMOX_HOST` | `auth_service.py:9`, `vm_service.py:13`, `snapshot_service.py:8`, `task_service.py:9`, `agent_service.py:5`, `Disk/disk_add.py`, `disk_delete.py`, `disk_activate.py`, `routes/console.py:46` | Build a single `PROXMOX_BASE_URL` from env in one config module |
| B4 | Console redirect sends the VNC ticket over **plain `http://`** | `routes/console.py` (`GET /console/{node}/{vmid}`) | **No longer used** (2026-12-04): the Console button opens the in-app console, which goes through the backend relay. Remove the route, or use `https://` if it is kept |
| B5 | Unauthenticated file write: `POST /user/{user_dir}/vm-configs` writes arbitrary JSON into any `user_*` directory. The filename comes from the user-controlled `name` field (`os.path.join` with a `/` or `..` in the name escapes the directory) | `main.py:520-541` | Auth (A1), plus sanitise `vm_name` (`[A-Za-z0-9_-]`) and check the resolved path |
| B6 | CORS: `allow_credentials=True` with `allow_headers=["*"]` and `expose_headers=["*"]` | `main.py:133-140` | List only the headers that are needed |
| B7 | Debug `print()`s write token prefixes and full Proxmox WebSocket URLs (including `vncticket`) to stdout | `main.py` (WebSocket proxy) | **Fixed** (2026-12-04): the relay was rewritten and logs only node and VM ID through the logger |
| B8 | Default secrets in compose: Harbor `CORE_SECRET`/`JOBSERVICE_SECRET`, `harbor123`, MinIO `minio/minio123`. Postgres is published on `0.0.0.0:5432` | `docker-compose.yml` | Move them to `.env` with no defaults. Bind Postgres to `127.0.0.1` or drop the port mapping |

### 5.3 Medium / Low

| # | Finding | Location |
|---|---|---|
| C1 | Blocking `requests` calls and `time.sleep` inside `async def` endpoints stall the event loop. `disk_expand` loops +1 GB with a 1 s sleep each, up to 80 s | `Disk/disk_expand.py`, `disk_delete.py`, all sync services |
| C2 | ISO upload reads the whole file into memory (`await file.read()`), which is an easy memory DoS. **Fixed** (2026-12-04): it streams the spooled upload to Proxmox (`VMService.upload_iso`) | `main.py` `/vm/{node}/upload-iso` |
| C3 | Raw Proxmox error bodies are echoed to clients (`detail=response.text`) | many services |
| C4 | The `/helpers` file server root resolves to `<repo>/helpers` instead of `backend/helpers` (`dirname(dirname(__file__))`), so the endpoint returns 404. When fixed, make sure `helpers/users` (username → dir map) is not listed | `main.py:970` |
| C5 | Login logs usernames, and `disk_*` logs full VM configs | services |
| C6 | `helpers/cloud-init/postgres.sh` sets the postgres password to `'changeme'` | cloud-init script |
| C7 | `frontend` `react-hot-toast` `<Toaster/>` is never mounted, so login errors are invisible to users. **Fixed for login** (2026-12-04): the login page shows its errors inline | `main.tsx` / `App.tsx` |
| C8 | `install_postgres.sh` has CRLF line endings and will fail under bash on Linux. It also uses the deprecated `apt-key` | script |
| C9 | Cookies set from JavaScript (`PVEAuthCookie`, not HttpOnly) are never cleared on logout and never reach the backend | `Login.tsx:21-22` |
| C10 | No security headers (CSP, X-Frame-Options, etc.) in nginx | `frontend/nginx.conf` |
| C11 | On Windows, startup crashes with `UnicodeEncodeError` when stdout is piped or redirected (cp1252 can't encode the `→`/`✓` in the DB-check messages). Not a security issue; affects running as a service or logging to a file. Workaround: `PYTHONIOENCODING=utf-8` | `Modules/database/connection.py:67,74` |

---

## 6. Applied vs deferred

**Applied on 2026-12-03 (committed in `a04a362`):**
- `backend/requirements.txt`: new pins, the two missing deps, and CVE floors.
  - Verified: fresh venv install, `pip check` clean, `pip-audit` shows only the deferred Starlette items, the app imports, and `/openapi.json` serves 35 paths.
- `frontend/package.json` and `package-lock.json`: upgrades and removals, then `npm audit fix`.
  - Verified: `npm run build` succeeds, the `tsc --noEmit` error count is unchanged at 39 (pre-existing), and the old password is absent from `dist/`.
- `frontend/Dockerfile`: `node:24-alpine`, `nginx:1.30-alpine`. Not build-tested; Docker is not installed on this machine.
- `install_postgres.sh`: `DB_PASS` (and optionally `DB_USER`/`DB_NAME`) now come from the environment.
- `frontend/src/Components/Login.tsx`: no pre-filled credentials.

**Deferred (each needs its own task and testing):**
1. FastAPI ≥ 0.164 / Starlette 1.x, plus websockets ≥ 14 (`extra_headers` → `additional_headers`)
2. Vite 4 → 8 (+ `@vitejs/plugin-react` 6)
3. ESLint 8 → 9+ flat config with typescript-eslint
4. Harbor, harbor-db Postgres 14 → 16+, MinIO pin
5. All of §5 (authentication first: A1–A4)

---

## 7. Changes since the audit (2026-12-04)

Security-relevant changes after the 2026-12-03 audit (branches `Upgrade-dec-26`, `Firewall`, `Agents`). None of §5 A1–A4 is fixed yet. New dependencies on `Agents`: `asyncssh==2.24.2` and `bcrypt==5.1.0` (backend), `@xterm/xterm` 6 and `@xterm/addon-fit` 0.11 (frontend), and the agent's own pins in `agent/requirements.txt` (`websockets==17.4`, `psutil==7.2.2`, `mss==10.2.0`, `pywin32==312`).

| Change | Effect |
|---|---|
| `POST /auth/renew` trades the caller's still-valid ticket for a fresh one; the frontend renews every 25 min | Sessions no longer depend on `/auth/refresh` (A2) during normal use. `/auth/refresh` is still open to anyone |
| Client-side idle logout after 30 min (`src/idleLogout.ts`) | UI only. The ticket stays valid on Proxmox until it expires; real logout needs server sessions (A1) |
| In-app console: `POST /console/{node}/{vmid}/vncproxy` and the `/ws/console/{node}/{vmid}` relay, which adds `PVEAuthCookie` server-side | The browser no longer needs a Proxmox cookie. The relay only works with a valid Proxmox ticket from the caller, but that ticket and the vncticket travel in the WebSocket query string (B1). The relay checks that `port` is numeric |
| Console power controls are hidden for non-admins | UI only (A3). The action routes, including the new `reset`, accept any valid ticket |
| `app@pve` password reset to the `backend/.env` value | Still the shared password from §2 until it is rotated |
| Create VM payload builder (`vm_create_payload.py`) rejects values that could inject extra Proxmox options and redacts `cipassword`/`sshkeys` in logs | Narrows C5 for Create VM |
| ISO upload streams to Proxmox (httpx) | Fixes C2 for that route |
| VM firewall routes (`Modules/routes/firewall.py`: options, rules, per-NIC flag) | Same query-param ticket auth as the rest (B1). Editing is hidden for non-admins in the UI only (A3). `firewall_payload.py` validates every field (ports, addresses, names, single-line comment), so values can't inject extra Proxmox options (narrows C5). Writes pass the Proxmox `digest`, so a concurrent change fails with 409 instead of being overwritten |
| Datacenter, node and security-group firewall routes (`/firewall/*`) behind an admin-only sidebar page | Same query-param ticket auth (B1). The page is hidden for non-admins in the UI only (A3), but Proxmox itself requires `Sys.Audit`/`Sys.Modify` on the caller's ticket, and `app@pve` has neither, so app users can't read or change them unless that account is granted them. Node and group names are validated before they reach a Proxmox URL; rule and option values are validated per scope (narrows C5) |
| Per-user UI preferences (`/user/preferences`, table `user_preferences`) | The only DB route that checks the ticket (a live Proxmox ticket, via `GET /version`). It trusts the client-sent `username`, so anyone with a valid ticket can overwrite another user's layout preferences. Keys and usernames are validated; a value is at most 8 KB and a user has at most 50 keys |
| Sign-in with plain names as real Proxmox users (`gil` → `gil@pve`); User Management creates, re-roles, disables and deletes them in Proxmox (`/proxmox-users*`) | Narrows A3 for these users: their role is a Proxmox group with an ACL, so Proxmox refuses what the role doesn't allow, whatever the browser does. The app's role comes from the user's own privileges, not from the client. User writes run with the caller's ticket, so only Proxmox admins can manage users; the list and setup routes also return 403 to non-admins. Legacy `app_users` accounts still sign in through the shared `PROXMOX_USER` (unsalted SHA-256, A3 unchanged for them) until an admin moves them |
| **Agents** (branch `Agents`): `agent/` runs as LocalSystem/root and dials out to `WS /ws/agent`; routes `/agents*` (design: `docs/AGENTS_DESIGN.md`) | Remote code execution by design: `shell.run` runs any command elevated on every enrolled machine. Mitigations: each agent has its own 32-byte secret (stored as sha256, compared in constant time); enrollment tokens are single-use by default, expire (24 h default, 720 h max) and are stored hashed; **every action, job read and cancel checks the caller's ticket server-side** (`role_for_ticket`, cached 60 s) and requires admin, which is the first backend-enforced role check in the app (narrows A3 for these routes); every action is audited (for `shell.run` the command text, never output or secrets); params are validated on the backend and again on the agent (kill refuses PID 0/1/4, critical processes and the agent itself). Gaps: in development the agent secret and all traffic cross the LAN over plain HTTP/WS (the agent refuses `http://` to a public address unless `--insecure`); `GET /agents/install/*` is unauthenticated (it serves only the installer, no secrets); a stolen `config.json` (ACL'd to SYSTEM/Administrators, or 0600 root) impersonates that agent until it is deleted; `agent.update` installs any package the backend serves, so whoever controls the backend controls every agent; legacy `app_users` accounts come out as operator and can't run actions |
| **Remote SSH relay** `WS /ws/ssh/{node}/{vmid}` (asyncssh) | Any role with a live ticket may open it; the VM's own SSH credentials are the gate. The target must be one of the VM's guest-agent IPv4s (4403 otherwise), so it can't be used to reach arbitrary hosts (no SSRF). Credentials are typed per session, never stored or logged, and wiped from the request after login; the audit log records host, port, SSH user, host-key fingerprint and duration. Gaps: the ticket travels in the WebSocket query string (B1); host keys are not pinned (the fingerprint is shown, MITM on the LAN is possible); keystrokes cross the browser→backend hop unencrypted in development. Idle sessions close after 30 min |
| **Agents settings** (2026-12-05): `GET/PUT /agent-settings`, `GET/PUT /agent-settings/agents/{id}`, table `agent_settings` | Reads need a live ticket (any role); writes are admin-only (server-side `role_for_ticket`), validated per field and audited. Defaults fill only parameters an action is sent without and go through the same `validate_action` as explicit ones. The global screenshot watcher is pushed to every agent without its own |
| ~~**Login modes**~~ (2026-12-05, removed the same day, see the next row): `/login` takes `mode` (`pve`, `agent` or `admin`) | UI scoping only, not a security boundary: the role still decides what a user may do. Admin mode for a non-admin is refused server-side (403, audited). The navbar mode switch goes through `POST /auth/mode-switch` first and is audited (`mode_switch`, refusals too) |
| **Role-based access** (2026-12-05; replaces the login modes): `services/permissions_pure.py`, `permissions_store.py` (table `user_permissions`), `routes/permissions.py`, `PermissionGate` middleware in `main.py` | Narrows A3: roles are now enforced by the **backend**, not only the browser. Admin = everything; operator = per-feature permissions an admin sets in User Management (audited `user_permissions_set`/`_reset`), else the default set (the VM features of `LocalPVEOperator`, no agent actions); viewer = read-only. `PermissionGate` maps every state-changing Proxmox-facing route (and the console/SSH WebSockets) to a permission and refuses with 403 / WS 4403 before the route runs; the agents and desktop routes check per action and per target; a check script asserts every state-changing route is mapped or checks itself. Users, the audit log (`/users`, `/audit-log` now admin-only), tokens, settings, the datacenter/node firewall, local accounts, `POST /storage` and `/auth/refresh` (now admin-only) stay admin-only. Agent status reads (sysinfo, process list, update status…) are open to every role. The `mode` field and `/auth/mode-switch` are gone. Limits: the caller's role and permissions are cached (60 s role, 10 s permissions), so a change can take that long; legacy `app_users` still act through the shared Proxmox account (their role from `legacy_sessions`); a Proxmox user and a local account with the same name share one permissions row. Not live-tested yet |
| **Agent tray icon** (Windows, agent 2.5.0/2.5.1) | Runs per user session with the user's own token. It reads a status file without secrets (admin-only folder, one read ACE on that file) and writes small request files to `C:\Users\Public\LocalPVE-Agent` that the SYSTEM service validates (`check`/`update` only, at most 4 KB, reparse points skipped). **Tray updates are off by default** (`tray.allow_update`, set by an admin globally or per agent and pushed in the config frame); the service enforces it and fails closed until a config has arrived. Every tray update and refusal (refusals at most one a minute) is reported as an `event` frame and audited as `agent_tray_update` with the session's Windows user and the request file's owner; the backend validates fields, drops duplicates and rate-limits events (20/min per agent). Remaining risk while the setting is on: any signed-in user can update the agent, but only to the server's own newer build, at most once per 10 minutes. VM-tested: a request with the setting off is refused and audited |
| **Agents-only sign-in without Proxmox** (2026-12-05): remembered logins (`remembered_logins`), local agent accounts (`local_accounts`), app sessions (`app_sessions`, token `LPVE:<random>`) | A new way in: while Proxmox is **unreachable** (connection error, timeout or a 502/503/504/595/596; never after a 401), a password Proxmox accepted within the last `OFFLINE_LOGIN_DAYS` (default 30; 0 = off) signs in for agents only **with the role it had then** (the user's choice: admins keep admin, so they can run agent actions such as `shell.run` during an outage). Mitigations: salted scrypt (N=2^16, r=8, p=2), constant-time compare and a dummy hash for unknown names; dropped on a Proxmox 401 for that password and on any role/enable/password/delete change in User Management; failures audited and throttled (10 per name per 10 min, then 429). Gap: a password changed or a user disabled directly in Proxmox is only noticed at that user's next Proxmox sign-in (or after the expiry). Local agent accounts are the first app-side accounts with strong hashing; they never reach Proxmox. App sessions are server-side and revocable (logout, disable, delete, password reset), 30 min idle / 12 h max, stored as sha256; `AppSessionGate` refuses them (403 `agents_only`, WebSocket 4403) on every route outside the agents/settings/preferences/audit/local-account list, so they never reach Proxmox. Gaps: the token still travels in the query string (B1); the throttle is in memory and per name, so anyone can lock a name out of offline/local sign-in for 10 min; `GET /auth/status` is unauthenticated and tells anyone whether Proxmox answers |
| **Remote desktop** (2026-12-05, RDP in the browser: IronRDP + the backend's RDCleanPath gateway, agent 2.6.0 `rdp.tunnel`; `routes/desktop.py`, `/ws/desktop/{sid}`, `/ws/agent/tunnel/{sid}`, table `rdp_cert_pins`) | Admin-only on every route (since the role-based access row: admins, or operators with `vm.desktop` / `agent.desktop` for that kind of target; a non-admin can close only their own sessions; enabling RDP also needs `agent.system`); the heartbeat re-checks the caller every 60 s (losing the permission or 180 s without a heartbeat → `revoked`); app-session (`LPVE:`) admins may use the agent path only. Connect and tunnel tokens: 32 random bytes, stored as SHA-256, single use, 30 s, bound to session and agent, never in a URL (connect token inside the first RDCleanPath PDU, tunnel token in a header). No arbitrary forwarding: the agent only dials its own `127.0.0.1:<RDP port>`; the RDCleanPath `destination` is ignored; the direct VM path reaches only guest-agent IPv4s on 3389 and is refused while anyone is signed in (the user's choice). Certificates pinned on first use per target (agent path too); a changed one gets 495 and nothing is relayed until an admin trusts a fingerprint the gateway actually saw (audited). The user's rule "refuse while an Active session exists" relies on the agent's WTS list; the "ours" mark (client name `LPVE-WEB` + 127.0.0.1) is reported by the RDP client itself and can be faked, so it only counts while the backend has a live viewer on that target (VM test finding, fixed). Audit: `desktop_open/close/takeover/cert_trust/pin_delete/enable_rdp` + `agent_action` for `rdp.tunnel`; never passwords, tokens or content; `rdp_user` comes from the client's `mstshash` cookie (unverified). Gaps: the backend terminates RDP's TLS and relays decrypted RDP to the browser, so over plain HTTP from a private address screen and keystrokes travel in clear (warned; plain HTTP from a public address → 403); the CredSSP/NTLM exchange passes through the backend inside that TLS; sessions are in memory (a restart drops them); the agent's last-moment recheck still trusts the self-declared mark (narrow race) |
| **Legacy admins in the backend's own checks** (2026-12-05; table `legacy_sessions`, `pve_lookup.legacy_caller`) | A legacy `app_users` sign-in acts through the shared `PROXMOX_USER` ticket, so the agents, remote desktop, agent settings and `/auth/me` checks used to see the shared account's own role (operator) and refused a legacy admin. `/login` now records the sha256 of that ticket with the app account; `/auth/renew` carries it to the new ticket; `/auth/logout` deletes it (the frontend now calls it for every sign-out); rows expire with the ticket (2 h 5 min). The role and active flag are read from `app_users` on each lookup (cached 60 s), so a demotion applies at once and a deactivated account gets 401. Unrecorded shared-account tickets (e.g. `/auth/refresh`) keep the shared role; if the DB can't be read, the shared role applies. Gap: this gives legacy admins backend admin rights (agent actions as SYSTEM/root, remote desktop) on the strength of an unsalted SHA-256 `app_users` password; moving them to real Proxmox users (User Management) remains the better fix |
| **Settings → Database: sizing, pool, history clean-up** (2026-12-05; `routes/db_settings.py`, `services/db_sizing_pure.py`, `db_settings_store.py`, `db_retention.py`; file `backend/db_settings.json`, gitignored) | Every route is admin-only (`resolve_caller`; app-session admins too, the routes don't call Proxmox). Saves are validated and audited (`db_settings`, before/after). The clean-up deletes audit entries older than the saved `audit_days` (default 0 = keep forever; otherwise at least 30 days, enforced by the backend), and sign-in records that ended more than `sessions_days` ago (default 7) — `user_sessions` used to keep raw Proxmox tickets forever, so this shrinks what a database leak exposes. It runs 2 min after start and every 6 h, in batches of 5,000, and every run that deleted anything is audited (`db_retention_cleanup`, by the admin or `system`). PostgreSQL server settings are only shown (the app's database user isn't a superuser and gets no new rights). Gaps: an admin can shorten the audit log to 30 days and so remove older evidence (the change and the deletion are themselves audited); the settings file is trusted at start, so anyone who can write `backend/` can change the pool (as with `.env`) |
| The frontend no longer calls `/auth/refresh`; a 401 logs out | Narrows A2 in practice: an expired session can no longer be silently replaced by the shared `app@pve` session. The route itself is still open to anyone |
| **Compose: Harbor removed, MinIO → Silo** (2026-12-05) | The Harbor services are gone from `docker-compose.yml` (with them `postgres:14-alpine`, the out-of-support `goharbor/*:v2.10.0` images and their hardcoded `CORE_SECRET`/`JOBSERVICE_SECRET`/`harbor123`; §3.3 and B8). `minio/minio:latest` (stale, CVE-2025-62506) is replaced by **`pgsty/silo`**, a maintained AGPL-3.0 MinIO fork with the same S3 API, `MINIO_*` variables and on-disk format, pinned to `RELEASE.2026-11-12T00-00-00Z` (`SILO_TAG`). Its root password has no default any more: compose refuses to start without `SILO_ROOT_PASSWORD` in `.env` (`minio123` is gone). Still open from B8: Postgres is published on `0.0.0.0:5432`. Silo's API (9000) and console (9001) are published on all interfaces |
| **Docker: same-origin frontend, proxy trust, `.dockerignore`** (2026-12-05) | `backend/.env` (Proxmox and DB secrets) and the local `.venv` were copied into the backend image by `COPY . .`; a `.dockerignore` now keeps them out (secrets arrive only through `env_file` at run time). The Docker frontend calls the backend through its own nginx (`/api`), so no CORS origin is needed; `CORS_ORIGINS` makes the list configurable for direct setups. Behind that proxy the backend would have seen every client as nginx's private address, which silently disabled checks keyed on the client address (remote desktop's "plain HTTP from a public address → 403", audit IPs). uvicorn now trusts `X-Forwarded-For`/`-Proto` **only** from the frontend's fixed address (`FORWARDED_ALLOW_IPS`); a client talking to port 8000 directly can't spoof them. Gap: nginx proxies `/api` with no body-size limit (ISO uploads); the backend's own limits apply |
| **Unattended install answer files** (2026-12-05) | Create VM can now install Debian/Ubuntu/RHEL-family/Windows unattended. Linux passwords go into answer files only as a SHA-512 crypt hash (`$6$`); Windows unattend files carry the password base64-encoded, as Windows requires (not encryption). Debian's preseed is served by a **public, unauthenticated** route `GET /autoinstall/s/{token}/{name}`: a random 128-bit token per VM, held in memory for 6 h and dropped when the VM is deleted; wrong tokens get 404. Seed CDs (`local:iso/lpve-seed-*`) hold the answer file on Proxmox storage until the VM is deleted (plus a 1 h orphan sweep). `GET /autoinstall/describe` and `/autoinstall/installers` are unauthenticated catalog metadata (no secrets). Passwords and product keys are redacted from logs and from the saved vm-configs history |
| **macOS agent, install scripts** (2026-12-05) | Agent 2.7.0 runs on macOS as a root LaunchDaemon (config `0600 root`); the same admin-only action model applies, `processes.kill` refuses core macOS daemons, `message.show` passes title/body as arguments (no AppleScript injection). The app installers (`install/`) take secrets from a file, an env var or a hidden prompt (never argv), write `.env` files user-only (mode 600 / icacls), and save the generated local Postgres password only inside `DATABASE_URL`; on Windows a PostgreSQL superuser password they generate goes to `C:\ProgramData\Local-PVE\postgres-superuser.txt` (Administrators only) |
