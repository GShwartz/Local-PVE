# Datacenter and PVE Management

Two drop-downs in the sidebar manage Proxmox itself, not just its virtual machines:

- **Datacenter Management**: settings that apply to the whole datacenter (every node): **Storage**, **Backup**, **ACME** and **Permissions**.
- **PVE Management**: one node's own pages: **Firewall**, **Updates**, its network, each of its storages, **Disks**, **Ceph** and **Task History**.

Click a drop-down's title to open or close it; the sidebar remembers which ones are open. The page you're on is marked with a dot.

Everyone with a Proxmox session can open these pages. **Only admins change anything**: viewers and operators see the same pages read-only, with a note at the top. On top of that, Proxmox itself checks every request against your own Proxmox account, so a page may say **"Proxmox refused it for your account"** and name the privilege that's missing (for example `Sys.Audit` to read the storage configuration).

![PVE Management: the node's updates](images/pve-updates.png)

**Contents**

- [One datacenter, several nodes](#one-datacenter-several-nodes)
- [Datacenter: Storage](#datacenter-storage)
- [Datacenter: Backup](#datacenter-backup)
- [Datacenter: ACME](#datacenter-acme)
- [Datacenter: Permissions](#datacenter-permissions)
- [Node: Firewall](#node-firewall)
- [Node: Updates](#node-updates)
- [Node: Local network](#node-local-network)
- [Node: a storage](#node-a-storage)
- [Node: Disks](#node-disks)
- [Node: Ceph](#node-ceph)
- [Node: Task History](#node-task-history)
- [Good to know](#good-to-know)

## One datacenter, several nodes

Local-PVE talks to one Proxmox installation, which is one datacenter. If its nodes form a cluster, the cluster's name is shown under **Datacenter Management**.

With one node, **PVE Management** says which node it is (`Node pve`). With several, a **Node** picker sits at the top of the drop-down and every item below it follows the picked node. Switching nodes keeps you on the same kind of page (a storage the other node doesn't have falls back to its **Updates**).

## Datacenter: Storage

Every storage defined for the datacenter (Proxmox's `storage.cfg`): its type, what it holds (disk images, ISO images, container templates, backups…), which nodes use it, its path, server or volume group, and how full it is on each node.

- **Edit** changes what the storage holds, which nodes use it, whether it's enabled or shared, and for backup storages how many backups to keep (**Backup retention**: keep the last N, hourly, daily, weekly, monthly, yearly, or all).
- **Add storage** adds a **Directory**, an **NFS** export, an **SMB/CIFS** share or a **Proxmox Backup Server** datastore. For NFS and SMB, **List the server's exports/shares** asks the server what it offers. **Add it disabled** keeps it unused until you enable it.
- **Remove** takes the storage out of the configuration (the data on it stays). A storage a backup job writes to can't be removed until the job uses another one.

## Datacenter: Backup

Scheduled backup jobs (Proxmox's vzdump) for VMs and containers.

- The table shows each job's schedule, whether it's enabled, the next run, the storage, which guests it covers, the mode and compression, the node and the retention.
- **Add job** / **Edit**: the schedule (`daily`, `sun 01:00`, `mon..fri 21:00`…), the storage (only storages that hold backups), the node, which guests (all, only these, all except these, or a pool), the mode (**Snapshot** without downtime, **Suspend**, or **Stop** for the cleanest backup), compression, an e-mail address, a note template and retention.
- **Guests** lists which guests the job covers right now and why. **Run now** starts the job at once (it asks first) and the navbar reports when the backup has finished. **Enable**/**Disable** and **Remove** (asks first; backups already made stay on the storage).
- **Guests without a backup job** lists every VM and container no enabled job covers.

## Datacenter: ACME

Automatic certificates (for example from Let's Encrypt) for the nodes' web interface.

- **Accounts**: **Register account** at a certificate authority (Let's Encrypt, its staging server, or a custom directory URL; you accept its terms of service and can add External Account Binding). Change an account's e-mail or **Deactivate** it.
- **Challenge plugins**: how the authority checks that you own a domain. **standalone** (built in) answers on port 80 of the node; **Add plugin** adds a DNS provider's API (Cloudflare, Route 53…) with its credentials as `KEY=value` lines. The page only ever shows the credentials' names, never their values.
- **Each node**: which account to use and up to six domains, each with its challenge plugin. **Save domains**, then **Order certificate** (asks first; the node's web interface restarts with the new certificate). The node's certificates are listed with their expiry date, highlighted when it is close.

## Datacenter: Permissions

Proxmox's own users and access rules, in six tabs:

| Tab | What you can do |
|---|---|
| **Users** | Add a user in any realm (a password for Proxmox VE realm users), set groups, expiry, name, e-mail, enable or disable, remove. `root@pam`, the app's own service account and you yourself can't be removed. |
| **API Tokens** | Add a token for a user (with or without **Separate privileges**, an expiry date). The secret is shown **once**, with a **Copy** button: Proxmox doesn't show it again and Local-PVE doesn't keep it. Remove a token. |
| **Groups** | Add, edit, remove. The `lpve-*` groups belong to [User Management](Users-and-Roles.md) and show **Managed elsewhere**. |
| **Pools** | Add, edit, remove (only an empty pool), and **Members**: add or take out VMs, containers and storages. |
| **Roles** | Add a role from Proxmox's privileges (grouped by area), edit, remove. Built-in roles and the app's `LocalPVE*` roles can't be changed. |
| **Permissions** | Who has which role where (path, user/group/token, role, propagate). Add or remove an entry. |

[User Management](Users-and-Roles.md) is still where you give people a Local-PVE role; this page is for everything else Proxmox can do.

## Node: Firewall

The datacenter, node and security-group firewall, moved here from the sidebar's main list. See [Firewall](Firewall.md#the-firewall-page-admins).

## Node: Updates

- **Status**: how many updates are waiting (and how many are Proxmox's own), when the package lists were last refreshed, and the subscription.
- **Refresh** runs `apt update` on the node (any admin). **Upgrade** opens a terminal on the node running the upgrade, so you can answer its questions. Proxmox allows this only for `root@pam`, so sign in as `root` to use it.
- **Available updates**: each package with its installed and new version; **Changelog** shows what changed.
- **Package versions**: Proxmox's main packages and the running kernel.
- **Repositories**: every APT repository on the node, with **Enable**/**Disable** (asks first), and **Add standard repository** (for example the **No-Subscription** one). Without a subscription the enterprise repository makes **Refresh** fail; the page says so and suggests switching.

## Node: Local network

The node's local network zone (Proxmox shows it as `localnetwork (pve)`), or an SDN zone if you have any:

- **Summary** and **pending changes**: interface changes wait in Proxmox until you **Apply** them (asks first: a wrong bridge can cut the node off) or **Revert** them. The pending lines are shown as a diff of `/etc/network/interfaces`.
- **Bridges**: ports, address and gateway, VLAN awareness, whether it's active, and the guests plugged into it right now. **Add bridge**, **Add VLAN**, **Edit**, remove.
- **Other interfaces**: network cards, bonds and VLANs.
- **Permissions**: who has a role on the zone; add or remove entries.

## Node: a storage

Each of the node's storages has its own item (with its type, for example `local-lvm LVM-thin`). Its tabs follow what the storage holds:

- **Summary**: usage, type, path or volume group, and a **Usage over time** chart (hour to year; **Show as a table** for the numbers).
- **Backups**: notes, **Protect** (a protected backup can't be deleted), **Restore to a new ID**, delete.
- **ISO Images**, **CT Templates**, **Import**: **Upload** a file from your computer (with progress, **Stop upload** while it's sending) or **Download from URL** straight to the node (**Query URL** fills in the name and size). **CT Templates** also offers the template catalog.
- **VM Disks**, **CT Volumes**: each disk with its guest and whether it's in use. Only a disk no guest uses any more (left over) can be deleted; the button says why otherwise.
- **Permissions**: who has a role on this storage; add or remove direct entries (inherited ones are shown read-only).

## Node: Disks

The node's physical disks and what's built on them, in five tabs:

- **Disks**: every disk with its partitions, type, usage (**Unused**, **System**, **Mounted**, **Ceph OSD**…), size and health. **S.M.A.R.T.** shows the disk's health report. **Initialize GPT** and **Wipe** ask you to type the device path (`/dev/sdb`) first, and are refused for a disk the system, a mount, LVM, ZFS or Ceph uses.
- **LVM**, **LVM-Thin**, **Directory**, **ZFS**: what exists (with usage) and **Create**, which offers only unused disks (and says so when there are none). ZFS checks the RAID level against the number of disks. **Remove** asks you to type the name and can also clean up the storage entry and the disks. The system's own volume group, thin pool and `rpool` can't be removed.

## Node: Ceph

What the page shows depends on how far Ceph is set up on the node:

- **Not installed**: what Ceph is (real redundancy needs three or more nodes) and the three steps. Pick the release and the repository, then **Install Ceph…** opens a terminal on the node running the installer, so you can answer its questions. Proxmox allows the install only for `root@pam`.
- **Not initialized**: the public network (and optionally a separate cluster network) and how many copies to keep (**size** / **min_size**). **Configure Ceph** creates the configuration, the first monitor and a manager.
- **No monitor**: a warning, with the **Monitors** tab open so you can add one.
- **Running**: tabs for **Status** (health with the details of each warning, monitors, managers, OSDs, placement groups, usage, I/O), **Monitors**, **Managers**, **OSDs** (create on an unused disk, In/Out (Out asks first), Stop/Start, Scrub, and Destroy once an OSD is down and out, optionally wiping its disk), **Pools** (create, edit, destroy after typing the name), **CephFS** (with its metadata servers), **Configuration** (`ceph.conf`) and **Log**.

## Node: Task History

Every Proxmox task on the node (starts, backups, migrations, updates, ...), newest first. The **Cluster (recent)** tab shows the latest tasks of all nodes.

- Filter by **Type**, **User**, **VM/CT ID**, and **Show** all tasks, only failed ones or only running ones. **Newer** / **Older** page through the list ("1–50 of 363").
- Each row has its start and end, duration, user, what it did (for example "CT 104 - Start") and its status; a failed task shows its error under the status. The list refreshes every few seconds while a task is running.
- Click a task (or **Log**) for its log: the last 1000 lines, **Show earlier lines**, **Copy**, and for a running task the log follows along. Admins can **Stop** a running task (asks first).

## Good to know

- These pages act **as you**: every request carries your own Proxmox sign-in, so what Proxmox allows your account is what works. The app's service account (`app@pve`) can't read most of them.
- Every change is recorded in the [audit log](Audit-Log.md) (never with passwords, token secrets or plugin credentials).
- Things that can lock you out or lose data ask first: removing storages, jobs, users and disks, wiping a disk, running a backup now, ordering a certificate, turning repositories off.
- Long jobs (backups, uploads, disk creation, updates) run as Proxmox tasks. The button keeps spinning until the task has finished, and [Task History](#node-task-history) has the full log.
