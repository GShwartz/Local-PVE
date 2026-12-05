# Dev object storage (Silo) on the Portainer VM

S3-compatible storage for the dev LAN: [Silo](https://hub.docker.com/r/pgsty/silo) (`pgsty/silo`),
the MinIO fork by Pigsty (AGPL-3.0). It has the same S3 API, `MINIO_*` variables and data format
as MinIO, and keeps the full web console.

- **Provisioned by Portainer.** `deploy-silo.py` hands `docker-compose.yml` to Portainer's API,
  which creates and owns the stack `lpve-silo`. Unlike ACME/ and DNS/ (started with
  `docker compose` over SSH), Portainer has full control: editor, redeploy, logs, stop and start.
- Runs on the Portainer VM: container `lpve-silo`, named volume `lpve-silo_silo-data`.
- **S3 API** `http://10.0.0.101:9100`, **console** `http://10.0.0.101:9101`. Host port 9000 is
  taken by the dev CA (step-ca), hence 9100/9101. Both ports are on `10.0.0.101` only, so the
  VM's second NIC (192.168.120.x) doesn't get them.
- Plain HTTP for now. S3 clients: path-style addressing, region `us-east-1`.

This is separate from the `silo` service in the repo's root `docker-compose.yml`, which ships with
the app (ports 9000/9001 on whatever host runs the app stack).

## Deploy or update

From this PC (PowerShell, any Python 3.8+, standard library only) or on the VM itself:

```powershell
$env:PORTAINER_API_KEY = '<token>'   # Portainer -> My account -> Access tokens -> Add access token
python docs\in-house-tools\Silo\deploy-silo.py
Remove-Item Env:PORTAINER_API_KEY
```

Without `PORTAINER_API_KEY` it asks for a Portainer user and password (`PORTAINER_USER` /
`PORTAINER_PASSWORD` also work). The password prompt needs a real console: in Git Bash (mintty)
use `winpty python ...` or the environment variables.

What it does:
1. Signs in, picks the Docker environment (or `--endpoint <name|id>` if there are several).
2. Refuses if another container holds 9100/9101 or a Compose project `lpve-silo` exists that
   Portainer doesn't own.
3. Creates the stack, or updates it when the file or a variable changed (`--pull` pulls the image
   again). Re-running with nothing changed does nothing.
4. Tests from where it runs: `health/live`, `health/ready`, the console, a signed `ListBuckets` as
   root, and a throwaway bucket (`lpve-selftest-*`: create, put, get, compare, delete).

**Root (admin) login: `Silo/.env`.** The script reads `SILO_ROOT_USER` and `SILO_ROOT_PASSWORD`
from the `.env` file next to it (git-ignored with the rest of this folder, but `/backup` copies it
to `K:`). Edit it and re-run to change the login. The password needs **8+ characters**, or Silo
won't start. **The login is never made up:** `SILO_ROOT_USER`/`SILO_ROOT_PASSWORD` in the
process environment win, then `LPVE_ADMIN_USER`/`LPVE_ADMIN_PASSWORD` (the shared admin login
`../bootstrap.sh` passes), then `.env`, then the stack's current values. With none of them the
script asks on the terminal, or stops. Since 2026-12-05 `.env` holds the user's login (`root`).
Portainer also keeps the values in the stack's environment
variables, where Portainer admins can read them. For applications, create access keys in the
console instead of using root.

Precedence for every setting: command-line option → process environment → `.env` → the stack's
current value → default.

**Portainer finishes deployments in the background.** Create, update and start return while the
stack's status is still 3 ("deploying"); the script waits for it to settle before testing.

| Option | Default | Stack variable |
|---|---|---|
| `--tag` | `RELEASE.2026-11-12T00-00-00Z` | `SILO_TAG` |
| `--bind-ip` | `10.0.0.101` | `SILO_BIND_IP` |
| `--api-port` / `--console-port` | `9100` / `9101` | `SILO_API_PORT` / `SILO_CONSOLE_PORT` |
| `--root-user`, env, `LPVE_ADMIN_USER`, or `.env` | kept, else asked (no default) | `SILO_ROOT_USER` |
| env, `LPVE_ADMIN_PASSWORD`, or `.env` | kept, else asked (never generated) | `SILO_ROOT_PASSWORD` |

An option you leave out keeps the stack's current value. Variables added by hand in Portainer stay.
Other options: `--check-only` (tests only), `--portainer URL` (default `https://10.0.0.101:9443`),
`--stack`, `--test-host`, `--ca-file`. Portainer's certificate is self-signed and is **not
verified** unless you pass `--ca-file`.

**By hand instead:** Portainer → Stacks → Add stack → Web editor. Paste `docker-compose.yml`,
add `SILO_ROOT_PASSWORD` under "Environment variables", deploy. Then
`deploy-silo.py --check-only` runs the tests.

## Common jobs

- **Upgrade:** read the release notes, then `deploy-silo.py --tag RELEASE.<date> --pull`.
- **Change the file:** edit `docker-compose.yml` here and re-run the script. Don't edit the stack
  in Portainer's editor: the next run would put this file back.
- **Remove:** Portainer → Stacks → `lpve-silo` → Delete. The data volume `lpve-silo_silo-data`
  stays until you delete it under Volumes.
- **Name:** `silo.home.lab` → `10.0.0.101` is in the dev DNS (added 2026-12-05: it's an extra name on
  the `10.0.0.101` line of `DNS/config/home.lab.hosts`, so the reverse lookup stays
  `portainer.home.lab`). Clients that don't use the dev DNS yet need a hosts-file line instead.

## Status

Deployed 2026-12-05 by `deploy-silo.py` from the workstation: Portainer stack id 1 on
environment 3 `local`, image `pgsty/silo:RELEASE.2026-11-12T00-00-00Z`. Every check passed:
health, console, signed `ListBuckets`, and the throwaway bucket round trip. A second run reported
"already up to date" and changed nothing. No buckets yet.

Later the same day the login became `admin` with the password from `Silo/.env` (applied to the
running stack through Portainer). Checked: `admin` gets 200 on the S3 API and signs in to the
console, a wrong password gets 401, and the old `silo` user gets 403. Still plain HTTP:
`http://10.0.0.101:9100` (S3) and `http://10.0.0.101:9101` (console).

Earlier offline checks: the SigV4 signer matches botocore, and the whole Portainer flow ran
against a mock.

**HTTPS, written but not deployed:** `docker-compose.yml` and `deploy-silo.py` in this folder
already hold the HTTPS version. A `certs` service (step-cli) orders `silo.home.lab` from the dev CA
over ACME HTTP-01 on port 80, and Silo runs with `--certs-dir`. Its offline test run still has a
failure to fix. Until it's deployed, a plain `deploy-silo.py` run would switch the live stack to
HTTPS, so use `--check-only` only after the HTTPS deploy.
