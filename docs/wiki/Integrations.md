# Integrations

**Integrations** in the sidebar connects Local-PVE with tools outside Proxmox. It needs a Proxmox session; everyone can open it, and what you can change depends on your role.

![The Integrations page](images/integrations.png)

**Contents**

- [Cloud-Init Template Builder](#cloud-init-template-builder)
- [Portainer tools host](#portainer-tools-host)
  - [Before you start](#before-you-start)
  - [Set up a tools host](#set-up-a-tools-host)
  - [Following a run](#following-a-run)
  - [The host's card](#the-hosts-card)
  - [Update, remove or forget a host](#update-remove-or-forget-a-host)
  - [Using Harbor](#using-harbor)
- [Good to know](#good-to-know)

## Cloud-Init Template Builder

Your own Cloud-Init scripts, for **Create VM** (**Optional configuration → Deployment script**) and **Deploy App**. Changing them needs the **Create VMs** permission; without it the page is read-only.

![The Cloud-Init Template Builder with the examples](images/integrations-cloud-init.png)

- **Examples**: one ready script for each app in Deploy App (Nginx, PostgreSQL, Docker, Grafana and more). They can't be changed here; **Copy to my templates** makes your own copy that you can change freely.
- **New** starts a template from a basic Linux `#cloud-config`. Give it a name, a description and a **Target OS** (Linux or Windows), write the script, and **Save**.
- **Phases**: **+ Phase** adds another script tab (double-click a tab to rename it). Create VM and Deploy App use the first phase.
- Your templates are listed at the top: click one to edit it, the copy button duplicates it, and the bin removes it (click it a second time to confirm).
- **Import** reads a JSON file with a list of templates (each with an id, a name and its phases) and adds them to yours.

A template can ask for values when it's used: write `${NAME}` where the value goes and describe it in an `@var` comment line. See [Ready-made app scripts](Create-VM.md#ready-made-app-scripts) for the format and the kinds of values.

Your templates are kept **in this browser** (they aren't saved on the server), so another browser or computer doesn't see them. There is no export button yet: keep a copy of anything you'd miss, and bring it back with **Import**.

## Portainer tools host

Sets up one Linux host with [Portainer](https://www.portainer.io/) and the tools a lab needs around it. Each tool runs as a Docker stack that Portainer owns, so you can look after it in Portainer afterwards:

| Tool | What it gives you | Where |
|---|---|---|
| **DNS (CoreDNS)** | Names in your lab domain (`pve.<domain>`, your own records); every other name is passed on to the upstream DNS servers. | port 53 |
| **Certificate authority (step-ca, ACME)** | Your own certificate authority: tools and servers in the lab get HTTPS certificates for `*.<domain>` automatically (ACME, like Let's Encrypt). | port 9000 |
| **Silo (S3 storage)** | S3-compatible object storage over HTTPS. Needs DNS and the certificate authority. | 9100 (S3 API), 9101 (console) |
| **Ansible (Semaphore, Gitea, ARA)** | Semaphore runs Ansible playbooks from a web page, Gitea holds the playbooks, ARA records every run. Needs the certificate authority. | 3000, 3001, 3002 |
| **Harbor (container registry)** | A private Docker registry with a web page, projects and users, and the optional Trivy scanner that checks pushed images for known vulnerabilities. Not ticked by default. Needs DNS and the certificate authority. | `https://harbor.<domain>` on 443 |

Portainer itself listens on port 9443.

Only **admins** set up, update or remove a tools host; everyone else sees the list read-only.

![Portainer tools host with one deployed host](images/integrations-tools-host.png)

### Before you start

You need a **fresh** Linux VM: Ubuntu or Debian, with 2 GB of RAM or more if you add Ansible, and about 4 GB more for Harbor. Local-PVE reaches it in one of two ways:

- **SSH** as `root`, or as a user that may use `sudo`, with a password or a private key.
- A **Local-PVE Linux agent** on it (see [Agents](Agents.md)). The agent's service runs as root.

The setup refuses a host that already runs Portainer or other `lpve-*` containers, and a port that is already taken. It never touches anything else on the host.

### Set up a tools host

Click **Set up a tools host**.

![The set-up dialog](images/integrations-tools-host-dialog.png)

1. **How to reach the host**: **SSH** (host, port, user, then a password or a private key, which you can paste or load from a file; a `sudo` password for a user other than `root`, if it differs from the SSH password) or **A Linux agent** (only online Linux agents can be picked).
2. **Tools**: Portainer is always set up. Ticking a tool also ticks what it needs; unticking one also unticks the tools that need it. Harbor is the only tool that isn't ticked at first; when you tick it, **Harbor: Trivy vulnerability scanner** appears (ticked; it needs a few hundred MB more RAM and downloads its database from the internet).
3. **Logins**: a user and a password for **Portainer**, **Silo** (8 characters or more), **Ansible** (one login for both Semaphore and Gitea; Gitea refuses some names, such as `admin`) and **Harbor**. Harbor's password needs 8 to 128 characters with an upper-case letter, a lower-case letter and a digit; Harbor's own `admin` gets it too, and your user becomes a second Harbor administrator. DNS and the certificate authority have no login. **Show passwords** shows what you typed.
4. **Network and DNS**: the host's address (empty: the address of its default route), the **DNS domain** (for example `home.lab`), the **LAN** that may use the DNS (empty: the host's /24), the **Upstream DNS** servers, the **Proxmox host** (it gets the name `pve.<domain>`) and **Extra DNS records**, one `IP NAME` per line.
5. **Advanced** (folded): the state folder on the host (`/opt/lpve-tools`), Portainer's port, address and version, the certificate authority's name, port and certificate lifetime (`2160h` = 90 days), Silo's ports, and whether to install Docker and the small tools the setup needs if they are missing.

Then:

- **Dry run** checks the host and shows the plan; nothing is changed.
- **Deploy** sets everything up. It takes 5 to 15 minutes.

### Following a run

The dialog switches to the run's log, which follows along as the setup works. **Cancel the run** (it asks first) stops it at its next step, which may leave the host half set up: **Deploy again** resumes it, **Remove from the host** takes it down.

Closing the dialog doesn't stop the run. **Recent runs** at the bottom of the page lists the runs with a **Log** link; they are kept for a few hours, until the backend restarts.

When a deploy has finished, the dialog lists what is on the host: links to each tool, the certificate authority's root fingerprint and Ansible's SSH public key.

### The host's card

Each host the app has set up gets a card:

- the tools on it, and a link to each one's page, with the user you chose;
- the DNS server's address and domain;
- the certificate authority's **root SHA-256** fingerprint and **Download the root certificate**. Install that certificate as trusted on the computers that should accept the lab's certificates, and compare the fingerprint when you do;
- **Ansible's SSH public key**, with a copy button: add it to `~/.ssh/authorized_keys` on the Linux hosts Ansible should manage;
- how the host was reached, its state folder and the last run.

### Update, remove or forget a host

- **Update or add tools** (or **Deploy again** after a failure) opens the same dialog. Tools already on the host stay; tick more to add them. The network settings were saved on the host by its first run, and a change is refused: remove with purge first to start over. A different login renames that tool's admin and sets the new password.
- **Remove from the host** takes the stacks and Portainer down. Without **Purge** the data and the state folder stay, so a later deploy brings everything back with the same certificate authority. **Purge** also deletes the certificate authority's keys, Silo's data, the playbooks, Harbor's images and Portainer's data, for good. Type `remove` to confirm.
- **Forget** only drops the host from this list; nothing on the host changes. Deploying to it again brings it back.

### Using Harbor

Harbor is at `https://harbor.<domain>` (its link is on the host's card). The computer you use needs the lab's DNS (or a hosts-file line for that name) and the certificate authority's root installed as trusted.

To push and pull with Docker, put the root certificate (**Download the root certificate** on the card) at `/etc/docker/certs.d/harbor.<domain>/ca.crt` on the Docker host, then:

```bash
docker login harbor.<domain>
docker tag alpine:3 harbor.<domain>/library/alpine:3
docker push harbor.<domain>/library/alpine:3
```

`library` is the project Harbor starts with. For scripts and CI, create a robot account in the project instead of using an administrator's login.

## Good to know

- **Logins are never stored** by Local-PVE: you type them for each run, they go to the host once and are not logged. SSH passwords and keys are used for the run only.
- The host's SSH key isn't checked against a known one. The run's log shows its fingerprint so you can compare it.
- Every run is recorded in the [audit log](Audit-Log.md) (`tools_host_deploy`, `tools_host_dry_run`, `tools_host_remove`, `tools_host_forget`), without any password.
- If the backend restarts during a run, the run is lost from the page. The setup picks up where it stopped when you deploy again.
