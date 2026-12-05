# Snapshots, disks and networking

Open a VM's row on the [dashboard](Dashboard.md#the-expanded-row) to see its cards. This page describes the **Disks**, **Networking** and **Snapshots** cards. The **Firewall** card has [its own page](Firewall.md#the-vm-firewall-card). You can move and resize all of them; see [Arranging the cards](Dashboard.md#arranging-the-cards).

**Contents**

- [Disks](#disks)
  - [Add a disk](#add-a-disk)
  - [Expand a disk](#expand-a-disk)
  - [Remove a disk](#remove-a-disk)
- [Networking](#networking)
- [Snapshots](#snapshots)
  - [Take a snapshot](#take-a-snapshot)
  - [Revert to a snapshot](#revert-to-a-snapshot)
  - [Remove a snapshot](#remove-a-snapshot)
  - [Snapshots are not backups](#snapshots-are-not-backups)

## Disks

![The Disks card](images/vm-disks-card.png)

The card lists the VM's disks by bus and number (**SCSI 0**, **VirtIO 1**, **SATA 0**…) with their size. CD drives aren't listed.

### Add a disk

1. Click **Add Disk**.
2. Pick the size in GB.
3. Confirm. The note on the form says it: **the VM is stopped** to add the disk, and Local-PVE adds it on the next free slot of the same kind.

### Expand a disk

1. Click **Expand** next to the disk.
2. Pick the new, larger size (up to 80 GB in this form).
3. Confirm. If the VM is running, it is shut down, the disk is grown, and the VM is started again.

Growing the disk doesn't grow the partition or file system inside the guest. Do that in the operating system afterwards (for example with `growpart` and `resize2fs` on Linux, or Disk Management on Windows). Cloud images usually grow their root file system by themselves at the next boot.

### Remove a disk

Click **Remove**, then confirm. For a running VM the button asks **Shutdown + Remove?**: the VM is shut down first. The boot disk (**SCSI 0**) can't be removed. Removing a disk deletes its data.

Only one disk operation runs at a time for a VM; the other buttons wait ("Another disk operation is in progress").

## Networking

![The Networking card](images/vm-networking-card.png)

Each network card (**net0**, **net1**…) shows its model, **MAC address** (with a copy button), the **IP address** the guest agent reports, whether the Proxmox **firewall** is enabled on it, and the link state.

- **Add NIC** adds a network card.
- **Edit** changes a card: **MAC address** (a new card gets a random one; you can type your own), **Network model** (`virtio`, `e1000`, `rtl8139` or `vmxnet3`), **VLAN tag** (optional), **Protect this interface** (the Proxmox firewall flag) and **Set link status to down** (unplugs the virtual cable).
- **Remove** deletes the card.
- **Refresh** reloads the list.

Changes are made in Proxmox at once. A VM sees a new or changed network card the way a PC sees a new one being plugged in; some guests need a reboot.

> Editing a card rewrites it on the default bridge. If a VM uses another bridge or special options, change it in Proxmox instead. To switch only the firewall flag, use the [Firewall card](Firewall.md#interfaces), which leaves everything else as it was.

## Snapshots

![The Snapshots card](images/vm-snapshots-card.png)

A snapshot saves the VM's disks (and, for a running VM, its state) at a moment in time, so you can go back to it later.

### Take a snapshot

1. Click **Take Snapshot**.
2. Enter a **name** (letters, digits, `_`, `-`, `.`, `+`; no spaces; `current` is reserved) and, if you like, a description.
3. Confirm. The card shows "Creating…" until Proxmox reports that the snapshot is done.

Good moments for a snapshot: before an upgrade, before changing a configuration, after a clean install.

### Revert to a snapshot

Click **Revert** on the snapshot and confirm (**Confirm revert?**). The VM goes back to exactly that point: everything written since is lost.

### Remove a snapshot

Click **Remove** and confirm (**Confirm removal?**). This deletes only the snapshot; the VM keeps running as it is.

Each snapshot lists its date and time and its description. Long actions show a spinner on that snapshot ("Reverting…", "Removing…") until Proxmox's task has finished, not just until the request was sent.

### Snapshots are not backups

Snapshots live on the same storage as the VM. If that storage fails, the snapshots go with it. Keep real backups (for example Proxmox Backup Server or `vzdump`) as well.
