# Dashboard

The dashboard is the first page after you sign in. A switch at the top picks **Virtual machines**, **LXC Containers**, **Agents** or **All** (the three lists, one under the other). A session without Proxmox (a local agent account, or during a Proxmox outage) shows only the agents. What you can do in the tables depends on your [role and permissions](Getting-Started.md#what-you-can-see-and-do): viewers see the same tables with the action buttons greyed out. This page is about the VM table. The containers table is described in [Containers](Containers.md), the agents table in [Agents](Agents.md#the-agents-table).

![The VM table](images/dashboard-vms.png)

**Contents**

- [The VM table](#the-vm-table)
  - [Search](#search)
  - [On a small screen](#on-a-small-screen)
- [Row actions](#row-actions)
  - [Confirmations](#confirmations)
  - [Removing a VM](#removing-a-vm)
  - [What your role allows](#what-your-role-allows)
- [Changing name, CPU and memory](#changing-name-cpu-and-memory)
- [Bulk actions](#bulk-actions)
- [The expanded row](#the-expanded-row)
  - [Arranging the cards](#arranging-the-cards)
- [Other VM Management items](#other-vm-management-items)

## The VM table

Each row is one VM on the node. The table refreshes every two seconds, so states change on their own when something happens in Proxmox.

| Column | What it shows |
|---|---|
| Checkbox | Selects the VM for [bulk actions](#bulk-actions). The checkbox in the header selects every VM shown. |
| Chevron | Opens the VM's [expanded row](#the-expanded-row). Clicking the row does the same. |
| **ID** | The Proxmox VM ID. |
| **Name** | The VM name, with the operating system (Linux or Windows) and the node under it. The pencil renames the VM. |
| **IP address** | The addresses the QEMU guest agent reports. With several, the first is shown with "+N more". The copy button copies them. A stopped VM, or one without the guest agent, shows `N/A`. |
| **Cores**, **RAM** | The pencil changes them ([see below](#changing-name-cpu-and-memory)). |
| **HDD** | The size of each disk. |
| **VM config** | **Apply** saves the name, CPU or memory changes you made in the row. |
| **State** | A green triangle (running), a red square (stopped) or orange bars (paused, also called suspended). |
| **Actions** | The [row actions](#row-actions). |

Click a column heading with arrows (ID, Name, IP address, Cores, RAM, HDD) to sort by it; click again to reverse.

### Search

The search box above the table filters by **name**, **operating system** ("linux", "windows") and **IP address** as you type.

### On a small screen

The table never scrolls sideways. As the window gets narrower, the node and OS move under the name, only the first IP is shown, the HDD column hides and the action buttons wrap. Below about 830 pixels each VM becomes a card.

## Row actions

The action buttons are icons; hover over one (or focus it with the keyboard) to see its name.

| Button | Does | Notes |
|---|---|---|
| **Start** | Starts a stopped VM. | |
| **Force stop** | Stops the VM at once, like pulling the power plug. | Asks first. Unsaved data in the guest is lost. |
| **Shut down** | Asks the guest operating system to shut down cleanly. | Asks first. Needs the guest to react (ACPI or the QEMU guest agent). |
| **Reboot** | Restarts the VM. | The button stays busy a little longer while the guest comes back. |
| **Suspend** / **Resume** | Pauses the VM in memory, or resumes it. | Suspend asks first. The button shows "Suspending…" until Proxmox confirms the VM is paused. |
| **Console** | Opens the VM's screen in a new tab. | See [Console](Console.md). |
| **Clone** ▾ | **VM Clone** copies the whole VM under a new name; **Disk Only Clone** copies one disk. | A small box asks for the new name; **Esc** cancels. |
| **⋮** (more) | **Remote SSH** (Linux VMs), **Remote Desktop** (Windows VMs, admins) and **Remove VM**. | |

Buttons that make no sense in the current state are greyed out (you can't stop a stopped VM). While an action runs, its button shows a spinner until Proxmox reports that the task finished, not just until the request was sent.

![The ⋮ menu of a running Linux VM](images/vm-row-menu.png)

### Confirmations

**Force stop**, **Shut down** and **Suspend** ask before they act, and the dialog says what will happen. **Cancel** has the focus, so pressing Enter by mistake does nothing. Click outside the dialog or press **Esc** to cancel.

![Confirming a force stop](images/confirm-stop.png)

### Removing a VM

**⋮ → Remove VM** is available only while the VM is stopped ("Stop the VM first" otherwise). The dialog asks you to type the VM's name exactly (a copy button next to the name helps). Removing a VM deletes it and its disks in Proxmox; it can't be undone.

### What your role allows

Proxmox decides what each user may do. An operator can run the power actions and open consoles; a viewer can look but Proxmox refuses changes. A few things are admin-only in the app itself: the power menu in the console, Remote Desktop, editing the VM firewall. See [Users and roles](Users-and-Roles.md#roles).

## Changing name, CPU and memory

1. Click the pencil next to the name, the cores or the RAM. Pick a value (cores: 1, 2, 4 or 6; memory: 512 MB to 8 GB) or type a new name.
2. Click **Apply** in the same row.

CPU and memory changes need the VM to be **stopped**; until then **Apply** stays disabled and its tooltip says "VM must be stopped to apply CPU/RAM changes".

## Bulk actions

Select two or more VMs with the checkboxes. A bar appears above the table with **Start All**, **Shutdown All**, **Reboot All** and **Force Stop All**. Each button shows how many of the selected VMs it applies to (for example, Start All counts only the stopped ones) and asks for confirmation. **Clear** removes the selection.

## The expanded row

Click a row (or its chevron) to open it. The expanded row holds the VM's **cards**:

- **Disks:** the VM's disks; add, expand or remove one.
- **Networking:** its network cards; add, edit or remove one.
- **Snapshots:** take, revert to and remove snapshots.
- **Firewall:** the VM's own firewall (full width).

![A VM's expanded row](images/vm-expanded.png)

Each card is described in [Snapshots, disks and networking](Snapshots-Disks-and-Networking.md) and [Firewall](Firewall.md#the-vm-firewall-card).

### Arranging the cards

The cards are yours to arrange, and the arrangement is the same for every VM:

- **Move a card:** drag the grip (the dotted handle at the top of each card). The other cards make room as you drag, and a dashed box shows where it will land. **Esc** cancels the drag. Or click the grip for a menu: **Move earlier**, **Move later**, **Move to first**, **Move to last** and **Reset layout** (this menu is also the keyboard way to move cards).
- **Change a card's width:** drag the handle on its right edge, or focus it and use the arrow keys, Page Up/Down, Home and End. Widths snap to a quarter, a third, a half, two thirds, three quarters or the full line. Double-click the handle (or choose **Automatic width** in the grip menu) to go back to the automatic width. A card too wide for what is left of its line moves to the next line.
- **Minimize a wide card:** wide cards (two thirds of the line or more) have a **–** button that folds them to their title; the content stays loaded. Click again to open it.
- **Reset layout** (grip menu) restores the default order, widths and sizes.

The expanded area is as tall as its first line of cards. More cards scroll inside it, and a pill such as "↓ Firewall" names the cards below the fold; click it to scroll there.

Your arrangement is saved on the server for your user name, so it follows you to another browser or computer.

## Other VM Management items

The sidebar's **VM Management** section (admins, and operators with the **Create VMs** permission) also has:

- **Create VM:** see [Create a VM](Create-VM.md).
- **Deploy App:** creates a VM with an application installed (Nginx, PostgreSQL, Docker, Grafana and more). You fill in a few values, such as a password or a port; see [Ready-made app scripts](Create-VM.md#ready-made-app-scripts).
- **Create LXC Container:** see [Create an LXC container](Create-LXC.md).
- **Create K8s Cluster:** a planning form for a Kubernetes cluster; it doesn't create anything yet.
