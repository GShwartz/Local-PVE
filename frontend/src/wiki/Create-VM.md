# Create a VM

**Create VM** (sidebar → VM Management) opens the **Deploy New Instance** form. It creates one or more VMs on the node, either from a **cloud image** (ready-made disk, ready in a minute) or from an **ISO** (an installer you run in the console, or that runs by itself as an [unattended install](#unattended-installs)).

Available to admins, and to operators with the **Create VMs** [permission](Users-and-Roles.md#operator-permissions), in a session with Proxmox. Proxmox also checks that your account may create VMs.

![The Deploy New Instance form](images/create-vm.png)

**Contents**

- [The form at a glance](#the-form-at-a-glance)
- [Name and number of VMs](#name-and-number-of-vms)
- [From a cloud image](#from-a-cloud-image)
- [From an ISO](#from-an-iso)
  - [The ISO picker](#the-iso-picker)
  - [Picking the OS first](#picking-the-os-first)
- [Unattended installs](#unattended-installs)
  - [Which ISOs](#which-isos)
  - [Using it](#using-it)
  - [Limits and good to know](#limits-and-good-to-know)
- [Disks, network and resources](#disks-network-and-resources)
- [After you click Deploy](#after-you-click-deploy)
- [Common problems](#common-problems)

## The form at a glance

| Section | What you set |
|---|---|
| **Instance identity** | **Base hostname** (the VM name), **Qty** (how many VMs), **Target node**. |
| **Operating system source** | **Cloud Image** or **ISO File**, then the image or ISO itself; for supported ISOs, the **Unattended install** card. |
| **Storage resources** | The disk controller and size of the first disk; **Add storage disk** for more. |
| **Networking** | The network card model and bridge; **Add network interface** for more. |
| **Resource allocation** | **vCPUs**, **RAM**, **UEFI (OVMF)**, **Serial Port (0)**, **Auto-Start**. |
| **Optional configuration** | Cloud-Init: login user, password, SSH key and a custom script. |

**Deploy Instance** starts the work; **Discard** closes the form. While Deploy is disabled, the line next to it says what is missing. Esc or a click outside the form also closes it (and clears it); a text selection dragged out of a field doesn't. **New template** under Optional configuration leaves the form as it is, so reopening **Create VM** picks up where you were.

## Name and number of VMs

- **Base hostname** becomes the VM name. Use letters, digits and hyphens, not first or last (`web-03`), up to 40 characters. Proxmox refuses `_` and spaces, so the form does too.
- With **Qty** above 1 (up to 20) the VMs are named `<name>-1`, `<name>-2` and so on. They are created a moment apart so Proxmox isn't flooded.

## From a cloud image

A cloud image is a prepared disk (qcow2) such as the Ubuntu or Debian cloud images. The VM boots straight into a working system, configured by Cloud-Init on first start.

1. Choose **Cloud Image** and pick the image in **Select image**. The list shows the images your administrator has placed on the node; one that isn't there is marked unavailable.
2. Set the disk size. The image's disk is grown to that size after it is imported.
3. Open **Optional configuration** and set a way to sign in (required: a cloud image has no default password):
   - **Login user:** the user Cloud-Init creates (leave it empty for the image's default user, such as `ubuntu`).
   - **Password** (type it twice) and/or **SSH key** (one public key per line, such as `ssh-ed25519 AAAA… you@laptop`).
   - **Deployment script:** a custom script that runs on first boot (for example to install packages). This works only when your administrator has set up snippet storage; otherwise the form says why it isn't available.
4. Click **Deploy Instance**.

The app waits while Proxmox imports the disk, grows it and starts the VM, then reports success. The VM gets its address by DHCP; it appears in the IP column once the QEMU guest agent in the VM reports it (cloud images usually include it).

> Cloud-Init settings apply only to cloud images. An ISO install doesn't use them.

### Ready-made app scripts

The app comes with one ready Cloud-Init script for each app in **Deploy App**: Nginx, Caddy, PostgreSQL, MySQL, MariaDB, Redis, Docker, K3s, GitLab Runner, Grafana, Prometheus, Pi-hole and Nextcloud. You only fill in a few values; the rest of the script is done.

- **Deploy App:** pick an app and set how you sign in under **Login**. The app's values appear under **App settings** with sensible defaults (ports, names, networks). Passwords and tokens are always empty: type your own. **Show the Cloud-Init script** shows the finished script, with passwords hidden.
- **Create VM:** in **Optional configuration → Deployment script**, the scripts are listed under **Examples**. Picking one shows its values under **Script settings**.
- **Integrations → [Cloud-Init Template Builder](Integrations.md#cloud-init-template-builder):** the scripts are listed under **Examples**. **Copy to my templates** makes your own copy that you can change freely.

A value is checked when you leave its field, and again when you deploy: the app won't deploy until every required value is filled in and valid. Quotes, backslashes and line breaks aren't allowed in any value.

Your own templates can ask for values the same way. Write `${NAME}` (capital letters, digits and `_`) where the value goes, and describe it in a comment line near the top:

```yaml
# @var DB_PASSWORD | secret | Database password |      | The user's password (8+ characters).
# @var HTTP_PORT   | port   | HTTP port         | 80   | Port the site listens on.
```

The parts are: the name, the kind, the label, the default and a help text. Kinds: `text`, `host`, `ident`, `int`, `port`, `secret`, `email`, `cidr`, `duration`, `size`, `url`, `list` and `choice:a/b`. Add `?` to the kind (`url?`) for a value that may stay empty. A `${NAME}` without an `@var` line still gets a required text field.

Good to know:

- The scripts are written for Ubuntu Server 24.04 and 22.04 and Debian 12 (MySQL: Ubuntu only). Deploy App says so if you pick another system.
- They are delivered as Cloud-Init *vendor data*, so the login user, password and SSH key still apply. In **Deploy App**, set them under **Login**: a password, an SSH public key, or both (one of them is required, since a cloud image has no other way in). Leave **User** empty for the image's own user (`ubuntu` or `debian`); it gets sudo.
- Inside the VM, each script logs to `/var/log/lpve-app.log`. Scripts that hold a password delete themselves when done; Cloud-Init keeps its own copy, readable by root only.

## From an ISO

1. Choose **ISO File**.
2. Click **Choose an ISO on the node…** to open the ISO picker, **or** click **Upload a new ISO** and choose a file from your computer. With a browser that supports it, you can also scan a folder on your computer for `.iso` files; a file that is already on the node is selected there instead of uploaded again (also when you pick or drop it directly). File names with spaces, commas, `;` or `=` are refused: rename the file first.
3. Set the disk, network and resources, then click **Deploy Instance**.

An uploaded ISO is sent first, with a progress bar; the form can't be closed while it uploads. The VM is created with an empty disk and the ISO in its CD drive and, if **Auto-Start** is on, started. Open its [console](Console.md) to run the installer, or let an [unattended install](#unattended-installs) do it.

ISO names may not contain spaces, commas, semicolons, `=` or path characters.

### The ISO picker

![The ISO picker](images/create-vm-iso-picker.png)

The picker lists every ISO on the node and recognises the operating system from the file name: each entry shows the OS (for example "Debian 12" or "Windows Server 2022"), the file, its storage and size. Tags mark what's special:

- **Unattended:** Local-PVE can install this ISO by itself;
- **Drivers:** a driver disc such as `virtio-win`, not an operating system;
- the architecture, when it isn't 64-bit x86 (for example `arm64`).

Type in the filter box to narrow the list by OS, version or file name (`debian 12`, `server 2022`, `unattended`), move with the arrow keys and press **Enter** to choose; **Esc** closes the picker. Hundreds of ISOs are fine: the list shows the first 200 matches and asks you to type to narrow it.

### Picking the OS first

You can also start from the **Choose an OS image...** list in **Cloud Image** mode. Besides the cloud images, it offers every OS whose ISO is on the node, marked **ISO on node** or **ISO · unattended** with the file it will use. Choosing one switches the form to **ISO File** with that ISO selected. Operating systems that exist only as an ISO and have none on the node are greyed out ("ISO only: none on node").

## Unattended installs

For the ISOs marked **Unattended**, Local-PVE can run the operating system's installer for you: you fill in a user, a password and a few regional settings, and the VM installs itself, reboots and is ready to sign in to. No clicking through the installer in the console.

![The Unattended install card](images/create-vm-unattended.png)

### Which ISOs

| Operating system | ISOs | How the answers reach the installer |
|---|---|---|
| **Debian** 10 and newer | 64-bit (amd64) netinst, CD and DVD images (not the live images) | The server serves a **preseed** file over HTTP. About 15 seconds after the VM starts, Local-PVE types the boot command at the installer's menu (through Proxmox), and the installer downloads the preseed. |
| **Ubuntu Server** 22.04 and newer | 64-bit live-server images (not the desktop images) | A small **seed CD** labelled `CIDATA` (Ubuntu's autoinstall `user-data`) is attached as a second CD drive; about 12 seconds after start, Local-PVE types `autoinstall` at the GRUB menu. |
| **Rocky Linux**, **AlmaLinux** 8 and newer; **CentOS Stream** 9 and newer; **RHEL** and **Oracle Linux** 8 and newer (DVD); **Fedora** 38 and newer (DVD and netinst) | 64-bit DVD, minimal and boot images | A seed CD labelled `OEMDRV` holding a **Kickstart** file. The installer finds it by itself; nothing is typed. |
| **Windows Server** 2016, 2019, 2022, 2025; **Windows 10** and **11** | 64-bit install media | A seed CD with **autounattend.xml**. Windows Setup finds it by itself, partitions the first disk, installs the chosen edition, creates your account and signs in once to finish. If a **virtio-win** ISO is on the node, it is attached too, so Setup can see VirtIO disks and network cards. |

Other ISOs (live images, desktop images, other systems) install the usual way: the card says "No unattended install for …", often with the reason (for example "Live images install through Calamares, which has no unattended mode here. Use a netinst or DVD ISO."), and the installer waits for you in the console.

### Using it

1. Pick a supported ISO (in the picker or through the OS list). The **Unattended install** card appears under the ISO, **off**.
2. Turn the switch on. The card explains **what happens**, what the install **needs** and what to do **if it stalls**, for this kind of ISO.
3. Fill in:

   | Field | Linux | Windows |
   |---|---|---|
   | **Host name** | From the VM name (shown, not editable) | The same, upper case, at most 15 characters |
   | **User** | **User (gets sudo)**: lower-case letters, digits, `-` or `_`, not `root` | **Administrator account** |
   | **Password** | 8 to 128 characters; only a SHA-512 hash goes into the answer file | Three of: lower case, upper case, digits, symbols. It's written to the answer file in Windows' own encoding, which isn't encryption. |
   | **SSH public key (optional)** | One OpenSSH public key per line | |
   | **Edition** | | For example **Standard (Desktop Experience)** or **Datacenter (Server Core)**; **Pro**, **Enterprise** or **Education** for Windows 10 and 11 |
   | **Time zone** | For example `Europe/Berlin` or `Etc/UTC` | The same |
   | **Locale** and **Keyboard** | For example `en_US.UTF-8` and `us` | The same |
   | **Product key (optional)** | | `XXXXX-XXXXX-XXXXX-XXXXX-XXXXX` |
   | **Turn on Remote Desktop** | | On by default |

4. Click **Deploy Instance**. It stays disabled until the user name and password are filled in and every field is valid.

The VM **starts as soon as it is created** and the **whole disk is erased**. Follow the install in the [console](Console.md) if you like; at the end the VM reboots into the new system. Sign in with the user and password you chose (or your SSH key). Passwords aren't kept in the saved deployment history.

The seed CD stays attached as a second CD drive after the install and is deleted with the VM. Debian's preseed is served for 6 hours, or until the VM is deleted.

### Limits and good to know

- **Debian needs to reach the server over HTTP.** The VM gets its address by DHCP and downloads the preseed from the Local-PVE backend (for example `http://lpve.example.lan:8000`) while the installer starts. If the VM network can't reach that address, the install stops at the installer's network step. When the server doesn't know its address on the VM network, the card says so; your administrator sets `AUTOINSTALL_BASE_URL` (see [Installation](Installation.md#troubleshooting)). Debian uses no seed CD.
- **Typed boot keys can miss.** For Debian and Ubuntu, Local-PVE types at the boot menu after a fixed delay. On a very slow start the keys can arrive too early. Debian then shows its normal installer menu (install by hand in the console, or delete the VM and try again); Ubuntu still finds the seed but asks "Continue with autoinstall? (yes|no)" once in the console: type `yes`.
- **Seed CDs need a server package.** Ubuntu, the Kickstart systems and Windows need the backend's Python package `pycdlib`. Without it the card shows "The server can't build seed CDs…"; your administrator installs the backend requirements and restarts the backend.
- **Packages from the internet.** Ubuntu and the netinst/boot images download packages, so the VM needs internet access. DVD images install from the disc.
- **Windows client editions** (10 and 11) may stop at the product-key page unless you enter a key. If Setup stops at any page, finish that page in the console; the rest stays automatic.
- **Windows and VirtIO.** Without a `virtio-win` ISO on the node, Windows Setup can't see a VirtIO disk: the card warns you and Deploy stays disabled. Choose **SATA** under Storage, or upload `virtio-win.iso` to the node.
- **Windows disk size.** Windows Setup needs 32 GB (64 GB for Windows 11); the card warns when the first disk is smaller.
- **Windows computer names** are at most 15 characters. With Qty above 1 the name is shortened before the `-N`, so every VM keeps its own (`WIN-SERVER-20-1`, `WIN-SERVER-20-2`); the card shows them.
- **UEFI Windows** VMs: right after the start, Local-PVE presses Space a few times to answer "Press any key to boot from CD".
- Kickstart installs from the default boot entry, which checks the media first: that adds a minute or two.

## Disks, network and resources

- **Disk controller:** VirtIO SCSI (the default and the fastest for Linux and for Windows with VirtIO drivers), VirtIO Block, SATA or IDE. Choose SATA for a Windows ISO install without VirtIO drivers.
- **Extra disks:** **Add storage disk** adds another disk with its own size and controller. They go to the same storage as the first disk. Each controller has a limited number of slots, counting the first disk: IDE 3 (ide2 is the CD drive; 2 when an unattended install adds its seed CD), SATA 6 (5 when Windows gets the virtio-win CD), VirtIO Block 16, VirtIO SCSI 31. The form says when a controller is full.
- **Network cards:** the model (VirtIO is fastest; e1000 works without drivers) and the bridge (for example `vmbr0`). **Add network interface** adds more.
- **vCPUs** and **RAM:** pick a preset or type a value (vCPUs 1–128, RAM 512 MB–1 TiB). A value out of range is corrected when you leave the field.
- **UEFI (OVMF):** creates a UEFI VM. Secure Boot stays off (no keys are enrolled).
- **Serial Port (0):** adds a serial console. Cloud images always get one, so the switch is locked on for them.
- **Auto-Start:** starts the VM when it has been created.

## After you click Deploy

First the server checks the settings (node, name, disks, cloud image, unattended answers) without creating anything; if it refuses, the reason appears in the form and nothing you typed is lost. Then an ISO picked from your computer is uploaded, and for ISO installs the form waits until Proxmox has accepted the first VM. After that the form closes and the navbar shows one message per VM: success, or the reason it failed. The new VMs appear in the table within a few seconds. A cloud-image VM takes a little longer because the app waits for the disk import and the first start.

Each deployment's settings are also saved for your user, so the app can show what was deployed.

## Common problems

- **"Image not found" or the image is unavailable:** the cloud image isn't on the node. Ask your administrator to place it in the node's import storage.
- **The custom script field is disabled:** snippet storage isn't set up on the server.
- **An unattended install doesn't start:** see [Limits and good to know](#limits-and-good-to-know).
- **The VM has no IP address:** the QEMU guest agent isn't running in the VM, or the VM didn't get a DHCP lease.
- More in [Troubleshooting](Troubleshooting.md#virtual-machines).
