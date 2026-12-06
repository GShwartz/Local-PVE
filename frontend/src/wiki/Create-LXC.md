# Create an LXC container

**Create LXC Container** (sidebar → VM Management) creates one or more Linux containers on the node from a **container template** (a ready-made root file system, such as Debian 12 or Alpine). A container starts in seconds and shares the node's kernel, so it uses less memory than a VM. It can only run Linux.

Available to admins, and to operators with the **Create containers** [permission](Users-and-Roles.md#operator-permissions), in a session with Proxmox. Proxmox also checks that your account may create containers.

![The Create LXC Container form](images/create-lxc.png)

**Contents**

- [The form at a glance](#the-form-at-a-glance)
- [Templates](#templates)
- [Resources and disk](#resources-and-disk)
- [Network](#network)
- [Security](#security)
- [Login](#login)
- [Deploy a Dockerfile](#deploy-a-dockerfile)
- [After you click Create](#after-you-click-create)
- [Common problems](#common-problems)

## The form at a glance

| Card | What you set |
|---|---|
| **Identity** | **Hostname**, **Qty** (1 to 20 containers), **Node**. |
| **Template** | The container template, from the templates already on the node; **Download more templates** opens the Proxmox catalog. |
| **Resources** | **CPU cores**, **Memory** and **Swap** (type a number or click a preset). |
| **Root disk** | The **storage** for the container's disk and its **size** in GB. |
| **Network** | One or more interfaces (`eth0`, `eth1`, …): bridge, VLAN tag, IPv4, IPv6, firewall. |
| **Docker app** | Optional: a Dockerfile to build and run in the new container, with Docker CE or Podman. |
| **Security** | **Unprivileged**, **Nesting**, **keyctl**. |
| **Login** | A **root password**, **SSH public keys**, or both. |
| **Options** | **Start after creating**, **Start at boot**, **DNS servers**, **Search domain**. |

Fields with a problem are marked when you leave them or click **Create**, with the reason under the field. **Cancel**, the ✕ or Esc closes the form without creating anything.

## Templates

The list shows every container template on the node's storages (the "Container template" content type). Pick one; with more than six there is a filter box.

**Download more templates** opens the Proxmox template catalog: operating systems first, then TurnKey appliances, newest first. Pick the storage under **Download to** and click **Download**. When the download finishes, the new template is selected in the list. Templates already on the node say **On the node**.

![The template catalog](images/create-lxc-catalog.png)

If the catalog is empty, the node hasn't downloaded the list yet: run `pveam update` on the node (Proxmox shell) and open the catalog again. If no storage holds container templates, allow the "Container template" content on one in Proxmox (Datacenter → Storage → Edit → Content).

## Resources and disk

- **CPU cores:** 1 to 128. **Memory:** in MiB, at least 64. **Swap:** in MiB, 0 for none.
- **Storage:** storages on the node that can hold container disks (`local-lvm` is picked when it's there). The line below shows the free space; on thin storage (LVM-thin, ZFS) only the space the container really uses counts.
- **Size:** the root disk in GB. You can grow it later in Proxmox; shrinking isn't possible.

## Network

Each interface has:

- **Bridge:** the node's bridges (usually `vmbr0`).
- **VLAN tag:** optional, 1 to 4094.
- **IPv4:** DHCP, Static or None. Static asks for an address **with the prefix** (`10.0.0.50/24`) and an optional gateway, which must be in the same network.
- **IPv6:** Automatic (SLAAC), DHCPv6, Static or None. Static works the same way (`fd00::50/64`).
- **Proxmox firewall on this interface:** on by default. The rules themselves are set in Proxmox.

**Add interface** adds up to 8; the bin icon removes one. A static address fits one container only, so with **Qty** above 1 use DHCP.

## Security

- **Unprivileged** (on by default, recommended): root inside the container is not root on the node. Turn it off only when something in the container really needs it.
- **Nesting** (on by default): needed by systemd in newer distributions, and to run Docker inside.
- **keyctl:** real kernel keyrings inside an unprivileged container (some setups of Docker inside want it; Docker also runs without it). Proxmox lets only `root@pam` set it: for anyone else Proxmox refuses the container. Not available for privileged containers.

## Login

The container's `root` user gets the **root password** (8 or more characters), the **SSH public keys** (one per line, such as the contents of `~/.ssh/id_ed25519.pub`), or both. One of them is required. Local-PVE passes them to Proxmox and doesn't store them.

## Deploy a Dockerfile

Turn on **Deploy a Dockerfile** in the **Docker app** card to get an app running in the new container without signing in to it yourself. After the container's first start, Local-PVE:

1. signs in to it over SSH as `root`, with a one-time key it made for this container only;
2. deletes that key from the container straight away (your own password or keys stay);
3. installs the runtime you picked, builds your Dockerfile and starts the app.

![The Docker app card](images/create-lxc-docker.png)

| Setting | What it does |
|---|---|
| **Runtime** | **Docker CE** (Docker's own packages, from download.docker.com) or **Podman** (the distribution's package, no daemon). With Podman, short image names such as `nginx` come from Docker Hub, as with Docker. |
| **Dockerfile** | Paste it, or **Upload…** the file (at most 64 KB). It needs a `FROM` line. Only single-file builds work: `COPY` and `ADD` can't reach files on your computer, but they can fetch from a URL, and `RUN` can download what it needs. |
| **App name** | The app's container name inside the LXC (letters, digits, `.`, `_`, `-`). |
| **Image tag** | Optional; empty means `lpve/<app name>:latest`. |
| **Restart** | When the app is restarted: **Unless stopped** (recommended), **Always**, **On failure** or **Never**. With Podman, apps with a restart policy also start again after the container reboots. |
| **Published ports** | Optional. **Port on the container** is where you reach the app (the container's address); **App port** is the port the app listens on inside; TCP or UDP. |
| **Environment variables** | Optional names and values for the app. The values are not written to the audit log or to Local-PVE's log. |

What it needs:

- A **Debian, Ubuntu, Rocky Linux, AlmaLinux, CentOS Stream or Fedora** template. Alpine templates have no SSH server, so Local-PVE can't get in; the switch says so and nothing is created.
- An **IPv4 address** the Local-PVE backend can reach (DHCP or static), and **internet access** from the container for the packages and base images.
- Your own root password or SSH key (the one-time key doesn't count).
- The form turns on **Nesting** and **Start after creating** for you; they can't be turned off while a Dockerfile is set. **keyctl** isn't needed.
- Room for the runtime and the images: give the root disk at least 4 to 5 GB.

The deploy takes a few minutes (installing the runtime is most of it). The navbar says when the app is running, with its address on the first published TCP port, or that the deploy failed. The container's **Docker app** card on the dashboard ([Containers](Containers.md#the-expanded-row)) shows the progress and the full log. With **Qty** above 1, every container gets the same app.

Afterwards the app is yours to manage inside the container (`docker ps`, `docker logs app`, or `podman …`). Local-PVE doesn't redeploy or update it.

## After you click Create

- With **Qty** above 1 the containers are named `<hostname>-1`, `<hostname>-2`, … and created one after another. Proxmox picks the next free ID for each.
- If Proxmox refuses the first one (a name or setting it doesn't accept), the form stays open and shows why.
- Otherwise the form closes and the navbar says "Creating N container(s) on node…". When a container is ready the navbar says so, with its ID; a failure is reported there too.
- The new containers show up in the dashboard's [containers](Containers.md) list (switch at the top: **LXC Containers** or **All**).
- With a Dockerfile, its deploy follows; see [Deploy a Dockerfile](#deploy-a-dockerfile).

## Common problems

| What you see | Why, and what to do |
|---|---|
| "No container templates on pve yet" | Open **Download more templates** and download one. |
| The catalog is empty | Run `pveam update` on the node. |
| "Proxmox didn't create …" | The reason from Proxmox follows; usually a hostname or storage problem. Fix it and click **Create** again. |
| The container has no address | DHCP on that bridge/VLAN didn't answer. Check the VLAN tag, or use a static address. |
| Docker doesn't start inside | Turn on **Nesting**. With **Deploy a Dockerfile** it is set for you. |
| "…changing feature flags (except nesting) is only allowed for root@pam" | Turn **keyctl** off, or sign in as `root@pam`. |
| "Couldn't sign in … over SSH" | The template has no SSH server that accepts root's key, or the backend can't reach the container's address. Use a Debian or Ubuntu *standard* template on a network the backend can reach. |
| "The container got no IPv4 address" | DHCP didn't answer within 3 minutes. Check the bridge and VLAN, or use a static address. |
| "…has no working DNS or internet access" | The container needs both to download the runtime and the base image. Check its DNS servers and gateway. |
| The deploy failed while building | Your Dockerfile's build failed; the end of the log on the **Docker app** card shows the error. Fix it and create a new container. |
