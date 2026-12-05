# Ansible server (Semaphore UI + Gitea + ARA)

A dev Ansible server on the Portainer VM, as the Portainer stack **`lpve-ansible`**.

| Service | URL | What it does |
|---|---|---|
| Semaphore UI v2.20.24 | http://10.0.0.101:3000 | Runs playbooks: web UI, schedules, REST API. Signs in with your admin login. |
| Gitea 28.4.0 | http://10.0.0.101:3001 | Holds the playbooks: the private repo `<admin>/ansible` (`root/ansible` on 10.0.0.101). |
| ARA 1.8.0 | http://10.0.0.101:3002 | Records every run: tasks, hosts, results, timings. |
| PostgreSQL 16 | internal | Semaphore's database. |

## Deploy or update

From this PC, through Portainer. Portainer then owns the stack.

```powershell
$env:PORTAINER_API_KEY = '<Portainer → My account → Access tokens>'
$env:LPVE_ADMIN_USER = 'root'; $env:LPVE_ADMIN_PASSWORD = '<your password>'   # or it asks
python docs\in-house-tools\Ansible\deploy-ansible.py
```

If you run it on the VM as root instead, with `--local`, it uses Docker and `docker compose`
there and keeps its files in `/opt/lpve-ansible`. The script is safe to run again, and every run
ends with a test.

1. **Image.** It builds `lpve/semaphore:<version>-<hash>` from `image/` plus the dev CA root
   (`../ACME/out/root_ca.crt`). A change in `image/` gives a new tag. If the tag already exists,
   the build is skipped.
2. **Stack.** It checks that ports 3000–3002 are free, then creates or updates the stack.
   - **Admin login (never made up):** Semaphore's and Gitea's admin is yours: `--admin-user` /
     `LPVE_ADMIN_USER` and `LPVE_ADMIN_PASSWORD`, else the stack's current one, else it asks;
     otherwise it stops.
   - A different login on an existing stack renames the old admins (Semaphore through its API,
     Gitea through `admin/users/{name}/rename`, so the repo moves to `<new>/ansible`) and sets the
     password. Gitea's minimum password length is lowered to fit a password under 8 characters.
   - Only internal secrets nobody signs in with are generated, once: the database password and
     the key encryption key.
3. **Gitea.** It makes sure the admin exists with your password and fills the repo from `repo/`.
   - A starter file missing in Gitea is added.
   - A starter file edited in Gitea is kept and reported; `--force-repo` overwrites it.
4. **Semaphore.** It sets up the project **Local-PVE**:
   - keys: `gitea` (a read-only Gitea token) and `ansible-ssh` (a new ed25519 key, or
     `ANSIBLE_SSH_KEY`; its public key goes to `out/ansible-ssh.pub`);
   - the repository;
   - the environment **Local-PVE**;
   - three inventories;
   - 15 templates.

   Items that already exist are kept.
5. **Test.** It checks that all three services answer, runs the **Smoke test** template, and
   checks that ARA recorded the run.

Options: `--check-only` (only step 5), `--rebuild`, `--pull`, `--no-smoke`, `--bind-ip`,
`--semaphore-tag`, `--ssh-user` (login of the `ansible-ssh` key, default `root`), `--endpoint`, `--stack`.

For a host other than 10.0.0.101 / `home.lab` (`../bootstrap.sh` passes these):
- `--domain`, `--dns-server`, `--pve-ip`: the containers' DNS and fixed Proxmox entry.
- `--ca-url`, `--dns-hosts-file`: the playbook defaults below.
- `--root-ca`: the CA root to trust; the default is `../ACME/out/root_ca.crt`.

### Settings for the playbooks

Set these in the shell before you deploy, and the script writes them to the Semaphore
environment. Variables marked * are stored as encrypted secrets. A variable you don't set keeps
its current value in Semaphore. You can also edit them later in the Semaphore UI
(Local-PVE → Environment).

| Variable | Used by |
|---|---|
| `LPVE_DOMAIN`, `LPVE_DNS_SERVER`, `LPVE_CA_URL`, `LPVE_DNS_HOSTS_FILE` | Filled in from the flags above (defaults: `home.lab`, `10.0.0.101`, `https://10.0.0.101:9000`, `/opt/lpve-tools/dns/home.lab.hosts`). The playbooks use them for names, DNS, the ACME directory and DNS records. |
| `PROXMOX_URL`, `PROXMOX_HOST`, `PROXMOX_USER`, `PROXMOX_TOKEN_ID`, `PROXMOX_TOKEN_SECRET`* | Proxmox inventory and modules. Use a token with **PVEAuditor** for reading, plus `VM.Snapshot` for the snapshot template. |
| `LPVE_URL`, `LPVE_USER`, `LPVE_PASSWORD`* | The agents inventory: it signs in to the Local-PVE backend in Agent mode. A local agent account is enough. |
| `LPVE_AGENT_SERVER`, `LPVE_ENROLL_TOKEN`* | The agent install playbook. `LPVE_AGENT_SERVER` is the address agents dial (default: `LPVE_URL`). |
| `AWS_ACCESS_KEY_ID`*, `AWS_SECRET_ACCESS_KEY`*, `AWS_ENDPOINT_URL`, `AWS_CA_BUNDLE` | Backups to Silo. Create an access key in the Silo console (`:9101`). Silo speaks HTTPS: the endpoint defaults to `https://silo.<domain>:9100`, checked against the system store, which holds the dev CA. |
| `WIN_USER`, `WIN_PASSWORD`*, `WIN_CONNECTION` | Windows hosts. The default connection is OpenSSH with PowerShell; set `WIN_CONNECTION=psrp` for WinRM over HTTPS. |

**Linux hosts** need the `ansible-ssh` public key in `~/.ssh/authorized_keys` (for root, or for
the `--ssh-user` account). That includes the Portainer VM if you want to use the DNS-record
template.

## Features and add-ons

**In the image** (`image/`): Ansible 13.5 (ansible-core 2.20) with:
- collections `community.proxmox`, `community.general`, `community.crypto`, `amazon.aws`,
  `ansible.windows`, `community.windows`, `ansible.posix`;
- Python packages proxmoxer, pypsrp + pywinrm, boto3, ara, jmespath, netaddr, dnspython;
- the dev CA root, in both the system store and certifi.

**Integrations:**
- **Proxmox:** a dynamic inventory of every VM.
  - Each VM's address comes from its QEMU guest agent.
  - Groups: `running`, `linux`, `windows`, and `tag_<tag>` from the Proxmox tags.
  - Templates list VMs and take, roll back or delete snapshots.
- **Local-PVE agents:** a dynamic inventory from the backend (`inventory_plugins/lpve_agents.py`).
  - Groups: `windows`, `linux`, `agents_online`, `agents_offline`, `agent_vm` and `protected`.
  - Host variables: `lpve_*` (agent id, OS, IPs, MACs, the matched Proxmox VM, current user).
- **Windows hosts:** connect over OpenSSH or PSRP. Templates install updates, report on a host,
  trust the CA and set the DNS rule.
- **Dev CA + DNS:**
  - the image trusts the CA;
  - a template issues `*.home.lab` certificates (certbot against step-ca);
  - a template adds or removes `home.lab` records in CoreDNS;
  - a template routes only `*.home.lab` to the dev DNS on a host, so its other lookups keep
    their current DNS servers.
- **Silo (S3):** a template backs up folders from a host to a bucket.

**Extras:**
- **ARA** records every run, including runs started from the UI and by schedules.
- **Gitea** holds the playbooks. Change them there (web editor, or clone with
  `lpve-admin`). Semaphore pulls the repo before every run.
- **Semaphore** gives you a UI, schedules, run history, survey prompts, encrypted keys and
  secrets, and a REST API.

### Templates

| Template | Inventory | Changes things? |
|---|---|---|
| Smoke test | Static | no: checks libraries, collections, CA trust, DNS, ARA and Gitea |
| Ping – agents / Ping – Proxmox VMs | agents / Proxmox | no |
| Facts report – agents | agents | no |
| Windows info – agents | agents | no |
| Proxmox VM info | Static (API) | no |
| Proxmox snapshot | Static (API) | yes (`vmid`, `snapname`, `state`) |
| OS updates | agents | yes (`target`, `reboot`) |
| Linux baseline | Proxmox | yes (`target`) |
| Trust the dev CA | agents | yes (`target`) |
| Use the dev DNS for home.lab | agents | yes (`target`, `state`) |
| Install the Local-PVE agent | Proxmox | yes (`target`, `enroll_token`) |
| Dev DNS record | Static (`dns_server`) | yes (`record`, `ip`, `state`) |
| Dev certificate (ACME) | agents | yes (`target`, `cert_name`) |
| Backup to Silo | agents | yes (`target`, `backup_paths`, `backup_bucket`) |

To run a template on hosts from another inventory, copy it in Semaphore and change its inventory.

**Safety:**
- Every template that changes things asks for a `target`; without one it refuses to run.
- Those templates also skip the `protected` group. The agents inventory puts **GIL-DESKTOP**
  (this PC) there, so a run on `windows` or `all` never changes this PC.
- To protect more hosts, add them to `protected_hosts` in `inventories/agents.lpve_agents.yml`,
  or to the `protected` group in `inventories/static.yml`.

## Repo layout (`repo/`, pushed to Gitea)

```
ansible.cfg                      ARA callback, inventory plugins, SSH settings
inventories/static.yml           localhost, the Portainer VM (dns_server), your own hosts, protected
inventories/proxmox.proxmox.yml  Proxmox VMs (community.proxmox)
inventories/agents.lpve_agents.yml  Local-PVE agents (custom plugin)
inventories/group_vars/          all.yml (shared settings), windows.yml (connection)
inventory_plugins/lpve_agents.py the agents inventory plugin
playbooks/*.yml                  the starter playbooks
files/lpve-dev-ca.crt            added by the deploy script from ../ACME/out
```

## Tested (2026-12-05, `--local` on the VM, then removed)

- **First run:** image built, all four services running, Gitea and Semaphore set up, and the
  smoke test passed. Within it:
  - the CA check used verified TLS;
  - `pve.home.lab` resolved to `10.0.0.100` through the dev DNS;
  - ARA recorded the run.
- **Second run:** changed nothing, and the smoke test passed again.
- **Checks inside the container:** 29/29.
  - All 14 playbooks pass `--syntax-check`.
  - The agents plugin, against a stand-in backend: groups, the `protected` group, the first
    IPv4 as the address, disabled agents left out, sign-in in Agent mode and sign-out, and a
    clear error for a wrong password.
  - `os-updates` with `target=windows` skips GIL-DESKTOP, and a changing playbook with no
    target refuses to run.
  - The Proxmox inventory plugin loads.
- **Portainer mode** (through `../bootstrap.sh` on a fresh Docker-in-Docker host, 2026-12-05):
  the image was built through Portainer's Docker API and the stack created by Portainer. Gitea
  and Semaphore were set up, and the smoke test passed and was recorded in ARA. The image check
  had to switch to a filtered image list, because Portainer's proxy refuses
  `/images/<name with />/json` with 403.
- **Not tested live:** the Proxmox inventory and modules (they need a token), the agents
  inventory against the real backend, and any run against real hosts. The image built on
  10.0.0.101 stays there, so a deploy there skips the build.

## Notes

- **Memory:** the VM now has 2.6 GB. On the test host, Portainer + DNS + CA + this stack used
  about 790 MB after a smoke run. The build and the first run under a 900 MB cap thrashed (a
  status request timed out), so give the host 2 GB or more.
- **ARA:** the server image has only rolling tags, so it is pinned by digest. The callback is
  `ara>=1.7` from pip.
- **Remove everything:** delete the stack in Portainer. Its volumes (`db-data`,
  `semaphore-tmp`, `ara-data`, `gitea-data`) hold the Semaphore database, the Gitea repo and the
  ARA history; delete them too for a clean start.
