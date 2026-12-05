# Dev ACME CA (step-ca on Portainer)

> **Current deployment (since 2026-12-05 15:02):** the user reverted the Portainer VM to a clean
> snapshot, and `../bootstrap.sh` set it up again.
> - The CA is now the **Portainer stack `lpve-acme`**, owned by Portainer, with no `/opt/lpve-acme` folder.
> - It is a **new CA**: root SHA-256 `a66adc5ec7abf4dcb7fbe67a6dee818999c572a359211fc71167086e30b54c64`
>   (`ACME/out/root_ca.crt` here; `/opt/lpve-tools/acme/` on the VM).
> - The old root `5250756b…` no longer exists; its copy is `ACME/out/root_ca.old-5250756b.crt`.
>   Nothing trusted it yet.
> - The directory URL is unchanged: `https://10.0.0.101:9000/acme/acme/directory`.
>
> The "Status" section below describes the first, hand-run deployment.

A private ACME certificate authority for the `home.lab` dev network. `home.lab` isn't a public
domain, so Let's Encrypt can't issue for it. This CA lets Proxmox (`pve.home.lab`), the backend
and anything else on the LAN get HTTPS certificates through ACME, the same way they would from
Let's Encrypt.

- Server: [Smallstep step-ca](https://smallstep.com/docs/step-ca/), image `smallstep/step-ca:0.30.2`
  (released 2026-03-23), deployed as a Portainer stack.
- ACME directory: `https://ca.home.lab:9000/acme/acme/directory`
- Certificates: 90 days (Proxmox renews when fewer than 30 days are left), names under
  `*.home.lab` only.

## Files

| File | What it is |
|---|---|
| `docker-compose.yml` | The Portainer stack. First start creates the CA (root + intermediate) and an ACME provisioner in the `step-ca-data` volume. |
| `setup-acme.sh` | Runs once after the first start, on the Docker host. Sets lifetimes, the name policy and the CA's own names; exports the root; checks the setup. Safe to re-run. |
| `out/` | Written by the script: `root_ca.crt` and `acme-info.txt`. Git-ignored. |

## Steps

1. **DNS:** `ca.home.lab` → `10.0.0.101` is in the dev DNS (`DNS/config/home.lab.hosts`), or use
   the IP in the directory URL as deployed.
2. **Deploy:** Portainer → Stacks → Add stack → paste `docker-compose.yml`, or copy this folder to
   the host and run `docker compose -p lpve-acme up -d`, which is how it was deployed. Portainer's
   Repository mode can't be used: `docs/in-house-tools/` is git-ignored. Optional variables:

   | Variable | Default | Notes |
   |---|---|---|
   | `STEP_CA_TAG` | `0.30.2` | image tag |
   | `STEP_CA_PORT` | `9000` | host port |
   | `STEP_CA_NAME` | `Local-PVE Dev CA` | issuer name, first start only |
   | `STEP_CA_DNS_NAMES` | `localhost,ca.home.lab` | the CA's own names, first start only (keep `localhost`) |
   | `STEP_CA_CONTAINER` | `lpve-step-ca` | container name; pass `--container` to the script if changed |

   The container log prints a provisioner password once. ACME doesn't need it. The key password
   stays in the volume (`/home/step/secrets/password`), so the CA restarts unattended.
3. **Configure:** copy `setup-acme.sh` to the Docker host, then:
   ```bash
   sudo apt-get install -y jq           # if missing
   bash setup-acme.sh --dry-run         # shows the ca.json changes
   bash setup-acme.sh
   ```
   Options: `--ca-host`, `--port`, `--allow-dns 'a.home.lab,*.lab.example'`, `--no-policy`,
   `--cert-default`, `--cert-max`, `--check-name`, `--out`. See `--help`.
4. **Trust the root** (`out/root_ca.crt`; compare its SHA-256 with the script's output) on
   Windows, on the Proxmox node and on any other client. The script prints the commands.
5. **Issue certificates:** Proxmox with `pvenode acme ...`, other Linux hosts with certbot. The
   script prints both with the right directory URL.

## How it works and what can go wrong

- `DOCKER_STEPCA_INIT_*` variables are read **once**, when the volume has no `ca.json`. To change
  the CA's names later, re-run the script with `--ca-host`. To start over, delete the stack **and**
  its volume. That makes a new root, which every client then has to trust again.
- The script backs up `ca.json` inside the volume (`ca.json.bak-<time>`) before each change and
  restores it if the CA doesn't come back up.
- The name policy is an allow list. Names outside it are refused, and so are IP addresses, except
  the CA's own. `*.home.lab` does not include `home.lab` itself.
- HTTP-01 challenges: the CA connects to port 80 of the name being validated, so the container
  must resolve it. It asks the dev DNS (`DNS/`) first, then 1.1.1.1. The `extra_hosts` entries
  cover `pve`, `pve-db` and `portainer` even while the dev DNS is down. Any other host must be
  in `DNS/config/home.lab.hosts`. The script checks this with `--check-name` (default
  `pve.home.lab`).
- Dev only: the root key sits in the volume, protected only by a password stored next to it.
  Anyone with access to the Docker host can issue trusted certificates for `*.home.lab`.

## Status

**Deployed 2026-12-05** on the Portainer VM `10.0.0.101`:
- Compose project `lpve-acme`, files in `/opt/lpve-acme`.
- Started from the CLI, so Portainer lists it as a stack it can only partly control. A
  Portainer stack named `lpve-acme` made from this file would reuse the same volume.
- First-run names: `localhost,ca.home.lab,portainer.home.lab,10.0.0.101`.
- Directory: `https://10.0.0.101:9000/acme/acme/directory`. The IP is used so clients need no
  DNS for it.
- Root SHA-256: `5250756ba3347e250c421459de10f47adebab98b0829744b880d70b5b2ca87b9`. The root is
  valid until 2036. Copies are in `/opt/lpve-acme/out/` on the VM and in `ACME/out/` here
  (git-ignored).

Tested on the VM:
- `setup-acme.sh`: dry run, real run, re-run with no changes.
- A real ACME HTTP-01 order for `portainer.home.lab` from a throwaway container: 90-day
  certificate issued.
- An order for `example.com`: refused by the name policy.
- Recreating the container keeps the CA.
- With the dev DNS (`DNS/`) stopped, the CA still resolves `pve.home.lab` and public names.

Not done yet: trusting the root on Windows or Proxmox, and the `pvenode acme` order.
