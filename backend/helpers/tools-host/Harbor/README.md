# Harbor (container registry) on the tools host

[Harbor](https://goharbor.io/) **v2.15.5**: a private Docker/OCI registry with a web UI, projects, users
and, optionally, the [Trivy](https://trivy.dev/) vulnerability scanner. It is the fifth tools-host
component and the only **opt-in** one: `bootstrap.sh --with-harbor` (or `--only …,harbor`), or the
**Harbor** tick box in Local-PVE's **Integrations → Portainer tools host**. It needs DNS and the CA.

- Portainer stack **`lpve-harbor`**, containers `lpve-harbor-*`.
- **`https://harbor.<domain>`** on port **443** (web UI and registry). The port is fixed: the CA checks
  the name over TLS-ALPN-01, which always uses 443. Port 80 stays free for Silo's certificate service.
- Harbor's log service listens on `127.0.0.1:1514` (Docker's syslog driver sends the containers' logs
  there). Nothing else is published.
- Needs **about 4 GB of RAM** (2 GB at the very least; `bootstrap.sh` warns below 3 GB free). Trivy
  adds 300-500 MB and downloads its vulnerability database from `ghcr.io`.

## How it is built (`deploy-harbor.py`)

`bootstrap.sh` runs it as root on the host (stdlib Python 3.8+):

1. **`harbor.yml` + Harbor's own `prepare`.** It writes `harbor.yml` (plain HTTP inside, `external_url:
   https://harbor.<domain>`) and runs `goharbor/prepare` (pinned by digest), the step Harbor's
   official installer runs. That generates `common/config/` and a `docker-compose.yml`. `prepare` runs
   again only when `harbor.yml` changed (a fingerprint is kept in the state file).
2. **Rewritten for Portainer.** Portainer runs Compose inside its own container, where the host's files
   don't exist, so:
   - every `env_file` becomes an inline `environment:` block, with `$` written as `$$` so Compose
     doesn't interpolate secrets;
   - every bind path becomes absolute (the Docker daemon resolves those on the host);
   - container names are prefixed `lpve-harbor-`;
   - Harbor's nginx (`proxy`, port 8080) is no longer published;
   - a **`tls` service** ([Caddy](https://caddyserver.com/) `2.11.9-alpine`) is added on
     `<host IP>:443`. It gets the certificate for `harbor.<domain>` from the dev CA over ACME
     (TLS-ALPN-01, HTTP-01 off, the CA's root as its only trusted root), renews it by itself, and
     proxies to Harbor's nginx. Its data lives in the volume `lpve-harbor_harbor-caddy`.

   The result is `<dir>/lpve-harbor.stack.yml`; the script refuses a compose layout it doesn't
   recognise rather than guess.
3. **The stack** is created or updated through Portainer's API (`PORTAINER_API_KEY`, set by
   `bootstrap.sh`), then the script waits for `/api/v2.0/ping` over HTTPS (up to about 10 minutes;
   TLS is checked against the dev root only).
4. **Logins** (see below).
5. **Tests:** every component healthy, `external_url` as expected, both logins, the registry's token
   flow (`/v2/` → 401 with an `https://` realm → token → `/v2/` 200), and, when it is on, Trivy
   registered as a scanner and answering.

Re-running is safe: an unchanged host changes nothing; a new login or the Trivy choice updates it.

## Logins

Never made up. `HARBOR_ADMIN_USER` and `HARBOR_ADMIN_PASSWORD` come from the environment
(`bootstrap.sh` defaults them to the Portainer login; Local-PVE's dialog asks for a Harbor login of its
own):

- Harbor's built-in **`admin`** gets the password.
- The user name (unless it is `admin`) is created, or updated, as a **second Harbor administrator**
  with the same password.
- The password must have **8-128 characters with an upper-case letter, a lower-case letter and a
  digit** (Harbor's rule; checked before anything is deployed).
- A different password on a re-run is set through the API with the previous one, which the state file
  keeps.

## Files on the host (`<state>/harbor`, root only)

| Path | What |
|---|---|
| `harbor.yml` | the input to `prepare` |
| `common/config/` | what `prepare` generated (Harbor's keys, nginx, registry config) |
| `lpve-harbor.stack.yml` | the stack Portainer runs |
| `caddy/Caddyfile`, `caddy/root_ca.crt` | the TLS front's config and the CA root it trusts |
| `lpve-harbor.json` | state (0600): the generated database password, the `prepare` fingerprint, the admin password last set |
| `data/` | images, the database, Redis, Trivy's cache |
| `log/` | Harbor's logs |

`bootstrap.sh --remove` takes the stack down and keeps all of this; `--remove --purge` deletes it with
the rest of the state folder.

## Using it

- **Browser:** `https://harbor.<domain>` (the computer must trust the CA root and resolve the name).
- **Docker clients:** put the CA root at `/etc/docker/certs.d/harbor.<domain>/ca.crt`, then:

  ```bash
  docker login harbor.<domain>
  docker tag alpine:3 harbor.<domain>/library/alpine:3
  docker push harbor.<domain>/library/alpine:3
  ```

- Robot accounts (Harbor → project → Robot Accounts) are better than the admin login for CI.

## Checks (offline)

- `.claude/scripts/check_harbor_deploy.py` renders Harbor v2.15.5's real `prepare` templates (copied to
  `.claude/scripts/fixtures/harbor-v2.15.5/`) and checks the rewrite, `harbor.yml`, the Caddyfile and
  the password rule. Run it with a Python that has jinja2 and PyYAML.
- `.claude/scripts/check_tools_host.py` (flags, logins, result) and `ui_tools_host.py` (the dialog).

**Not run on a real host yet** (2026-12-06, the user's choice): no Docker, no Harbor started.
