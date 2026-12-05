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
- **keyctl:** for Docker inside an unprivileged container. Not available for privileged containers.

## Login

The container's `root` user gets the **root password** (8 or more characters), the **SSH public keys** (one per line, such as the contents of `~/.ssh/id_ed25519.pub`), or both. One of them is required. Local-PVE passes them to Proxmox and doesn't store them.

## After you click Create

- With **Qty** above 1 the containers are named `<hostname>-1`, `<hostname>-2`, … and created one after another. Proxmox picks the next free ID for each.
- If Proxmox refuses the first one (a name or setting it doesn't accept), the form stays open and shows why.
- Otherwise the form closes and the navbar says "Creating N container(s) on node…". When a container is ready the navbar says so, with its ID; a failure is reported there too.
- The new containers show up in the dashboard's [Containers](Containers.md) list (switch at the top: **Containers** or **All**).

## Common problems

| What you see | Why, and what to do |
|---|---|
| "No container templates on pve yet" | Open **Download more templates** and download one. |
| The catalog is empty | Run `pveam update` on the node. |
| "Proxmox didn't create …" | The reason from Proxmox follows; usually a hostname or storage problem. Fix it and click **Create** again. |
| The container has no address | DHCP on that bridge/VLAN didn't answer. Check the VLAN tag, or use a static address. |
| Docker doesn't start inside | Turn on **Nesting** (and **keyctl** for an unprivileged container). |
