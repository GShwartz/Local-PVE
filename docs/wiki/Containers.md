# Containers

The dashboard lists the node's LXC containers when you pick **LXC Containers** in the switch at the top (or **All**, which shows virtual machines, containers and agents one under the other). To create a container, see [Create an LXC container](Create-LXC.md).

Every role sees the list and the details. What you can do with a container follows your [permissions](Users-and-Roles.md#operator-permissions): admins can do everything, operators what an admin ticked under **Containers**, viewers only look.

![The containers table](images/containers.png)

**Contents**

- [The table](#the-table)
- [Row actions](#row-actions)
- [The expanded row](#the-expanded-row)
- [Snapshots](#snapshots)
- [Console](#console)
- [Good to know](#good-to-know)

## The table

| Column | What it shows |
|---|---|
| **Status** | **Running**, **Stopped** or **Template** (a dot plus the word). While an action runs it says what is happening, such as **Starting…**, until Proxmox has finished. A lock (backup, snapshot…) is shown next to it. |
| **Name** | The container's name, its ID (`CT 120`) and tags; on narrower screens also its OS and whether it is unprivileged. |
| **OS** | From the template: Debian, Ubuntu, Alpine… |
| **IP addresses** | What the running container reports (IPv4 first). A stopped container shows the static address from its settings, if it has one. |
| **CPU** | Use now and the number of cores (`3% / 2`); stopped: the cores. |
| **Memory**, **Disk** | Used of total, with a bar (amber above 70 %, red above 90 %); stopped: the size. |
| **Uptime** | How long it has been running. |

Click a column title to sort by it; click again to reverse. The search box matches the name, ID, OS, IP addresses and tags. The list refreshes every few seconds.

On a narrow screen columns move into the line under the name, then each row becomes a card. The table never scrolls sideways.

## Row actions

The buttons at the end of each row (one Tab stop; move between them with the arrow keys):

| Button | What it does | Needs |
|---|---|---|
| **Start** (stopped) / **Shut down** (running) | Starts it, or asks its init system to stop. Shut down asks first. | Power |
| **Reboot** | Restarts it. | Power |
| **Stop** | Kills its processes at once, like pulling the plug. Asks first. | Power |
| **Console** | Opens the console in a new tab (see below). | Console |
| **⋮ → Remove…** | Deletes the container and its disks for good. Only for a **stopped** container; you type its name to confirm. | Remove containers |

Templates have no power or console buttons: Proxmox doesn't run them.

## The expanded row

Click the arrow at the start of a row to open its cards. Like the VM cards, you can drag them by the grip at the top, change their width and minimize wide ones; the arrangement is saved for your user.

- **Summary:** OS, cores, memory and swap, the root disk and other mount points with their sizes, unprivileged or privileged and the features (nesting, keyctl), start at boot, DNS, tags and notes. The container's settings are changed in the Proxmox web interface for now.
- **Network:** each interface with its bridge, VLAN, IPv4 and IPv6 setting, MAC address and firewall flag, and the addresses the container has now.
- **Snapshots:** see below.
- **Docker app** (only for a container created with [Deploy a Dockerfile](Create-LXC.md#deploy-a-dockerfile), and only for the person who created it or an admin): whether the app is still being deployed (and which step), running or failed; the runtime, app name and image; the published ports (a link to the app once it runs); and the deploy log, which keeps scrolling to the end while you're at the bottom. The backend keeps this for 6 hours and forgets it when it restarts; the app itself keeps running.

## Snapshots

The **Snapshots** card lists the container's snapshots, newest first, with their time and description.

- **Take snapshot:** give it a name (starts with a letter; letters, digits, `-` and `_`; 2 to 40 characters) and an optional description. The button shows **Taking…** until Proxmox is done.
- **Revert** goes back to a snapshot after you confirm: everything changed since then is lost.
- The bin icon deletes a snapshot after you confirm. The container itself doesn't change.

You need the container **Snapshots** permission; without it the card only lists them. Snapshots need storage that supports them (LVM-thin, ZFS, Ceph): on a plain directory Proxmox refuses, and the navbar shows its message.

## Console

The console of a container works like a [VM's console](Console.md): it opens in its own tab, waits while the container is stopped, and connects as soon as it runs. What you see is the container's terminal login (`root` and the password or key you set when creating it). A container doesn't redraw its screen when you connect, so if the console stays black, click into it and press **Enter** to bring up the login prompt. The **Power** menu has Start, Shutdown, Reboot and Stop; containers have no Pause, Reset or Ctrl+Alt+Del.

## Good to know

- Operators get the container permissions by default. An operator whose permissions an admin saved before containers existed has none of them until an admin ticks them.
- Proxmox also applies its own rights: an action Local-PVE allows can still be refused by Proxmox for your account, and the navbar shows why.
- Every action is written to the [audit log](Audit-Log.md) (`ct_start`, `ct_stop`, `ct_delete`, `ct_snapshot_create`…).
