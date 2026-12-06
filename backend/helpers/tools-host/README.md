# Tools host: Portainer and its tools (`bootstrap.sh`)

This folder turns a **fresh** Linux host with Docker into a lab tools host. Every tool runs as a
stack that Portainer owns:

| Stack | From | What |
|---|---|---|
| `lpve-portainer` | `docker-compose.yml` | Portainer (`:9443`), the one stack Portainer can't fully control |
| `lpve-dns` | `DNS/docker-compose.yml` | CoreDNS for `<domain>` and its /24 reverse zone; everything else is forwarded |
| `lpve-acme` | `ACME/docker-compose.yml` + `ACME/setup-acme.sh` | step-ca, a private ACME CA for `*.<domain>` (`:9000`) |
| `lpve-silo` | `Silo/deploy-silo.py` | Silo S3 storage over HTTPS (`:9100`, console `:9101`), with a certificate from the CA |
| `lpve-ansible` | `Ansible/deploy-ansible.py` | Semaphore UI `:3000`, Gitea `:3001`, ARA `:3002` |
| `lpve-harbor` | `Harbor/deploy-harbor.py` | **opt-in** (`--with-harbor`): Harbor v2.15.5 registry at `https://harbor.<domain>` (`:443`, Caddy in front with a certificate from the CA), Trivy optional |

## From Local-PVE

Go to **Integrations → Portainer tools host** (admins). The backend runs `bootstrap.sh` on the host
in one of two ways:

- over **SSH**, as root or as a user who can use sudo;
- through an enrolled **Linux agent**, using its `script.run` action (the agent service runs as root).

The page shows the live log and keeps a list of the hosts it set up, with links to each tool, the
CA root and Ansible's SSH key. Each tool gets its own login (Portainer, Silo, Ansible, Harbor). You
type the logins for each run, and Local-PVE never stores them. Harbor is off unless ticked, with a
second box for its Trivy scanner (on by default).

Code:
- `backend/Modules/services/tools_host_*.py`
- `backend/Modules/routes/integrations.py`
- `frontend/src/Components/Integrations/ToolsHost*.tsx`

The backend packs this folder into a tar.gz and normalizes it to LF line endings. It leaves out
`out/`, `.env` and `__pycache__`. The bundle goes to the host inside one bash script and is deleted
when the run ends.

## By hand

```bash
scp -r backend/helpers/tools-host root@NEWHOST:/opt/lpve-tools-src
ssh root@NEWHOST
bash /opt/lpve-tools-src/bootstrap.sh --dry-run          # checks + the plan
LPVE_ADMIN_USER=root LPVE_ADMIN_PASSWORD='…' \
SILO_ROOT_USER=siloroot SILO_ROOT_PASSWORD='…' \
ANSIBLE_ADMIN_USER=ops ANSIBLE_ADMIN_PASSWORD='…' \
  bash /opt/lpve-tools-src/bootstrap.sh --domain lab.test --pve-ip 10.0.0.100 --record "10.0.0.50 web1"
# Harbor too: add --with-harbor and its login (8-128 characters, upper + lower case + a digit):
#   HARBOR_ADMIN_USER=ops HARBOR_ADMIN_PASSWORD='…' bash /opt/lpve-tools-src/bootstrap.sh --with-harbor …
```

`bash bootstrap.sh --help` lists every flag. The main ones:

- `--host-ip`, `--domain` (default `home.lab`), `--lan` (a /24), `--forwarders`, `--pve-ip`,
  `--record "IP NAME"` (repeatable)
- `--only` / `--skip` with `dns,acme,silo,ansible,harbor`, and `--state-dir` (default `/opt/lpve-tools`)
- `--with-harbor` (adds Harbor to the four default tools) and `--no-trivy`
- Ports and image tag: `--portainer-port`, `--portainer-bind-ip`, `--portainer-tag`, `--ca-name`,
  `--ca-port`, `--cert-lifetime`, `--silo-api-port`, `--silo-console-port`
- `--install-docker`, `--no-install-deps`, `--dry-run`
- `--remove`, which keeps the volumes and the state; add `--purge` to delete those too. Both need
  `--yes` when there is no terminal.

**Logins.** The script never makes up a login:

- **Portainer:** `--admin-user` (or `LPVE_ADMIN_USER`) and `LPVE_ADMIN_PASSWORD`.
- **Silo:** `SILO_ROOT_USER` and `SILO_ROOT_PASSWORD` (8 or more characters).
- **Semaphore and Gitea:** `ANSIBLE_ADMIN_USER` and `ANSIBLE_ADMIN_PASSWORD`. Gitea refuses names
  such as `admin`.
- **Harbor:** `HARBOR_ADMIN_USER` and `HARBOR_ADMIN_PASSWORD` (8-128 characters with an upper-case
  letter, a lower-case letter and a digit). Harbor's own `admin` gets the password and the user
  becomes a second administrator.

Silo, Ansible and Harbor use the Portainer login when theirs isn't given. With no login at all, the script
asks on the terminal, or stops if there is none. Running it again with a different login renames
that tool's admin and sets the new password.

**Rules:**
- **Fresh hosts only.** The script refuses a host that has Portainer or any `lpve-*` container it
  didn't create itself, and any port it needs that is already taken.
- **Settings are fixed.** The settings from the first run are saved in `<state>/bootstrap.conf`, and
  a re-run can't change them (only add tools).
- **Re-runs on the same host** resume a half-finished setup, add tools and update the stacks.
- **Requirements.** It runs as root and needs Docker with the Compose plugin. If curl, jq, python3,
  dig or ss are missing, it installs them with apt or apk.

**Result.** The last line of a run is `##LPVE-RESULT## {json}`, which Local-PVE reads. It holds no
secrets: user names, ports, the tools that are set up, and the CA root and its fingerprint.

**State.** The state folder (`<state>`, mode 0700) holds:
- `bootstrap.conf` (the settings)
- `secrets.env` (Portainer's admin password and API token)
- `portainer-admin-password`
- `portainer.env`, `dns/` (Corefile, zones, `<domain>.hosts`), `acme/root_ca.crt` and `summary.txt`
- `harbor/` when Harbor is on: its config, data and logs (see `Harbor/README.md`)

Each folder's README covers that tool. The Ansible playbook settings (`PROXMOX_*`, `LPVE_*`, `AWS_*`,
`WIN_*`) come from the environment; see `Ansible/README.md`.
