# Troubleshooting

Common problems and what to do about them, by area. When something here says "ask your administrator", it means the person who runs the Local-PVE server; [Installation](Installation.md) has the server-side details.

**Contents**

- [Signing in](#signing-in)
- [Virtual machines](#virtual-machines)
- [Console](#console)
- [Remote SSH](#remote-ssh)
- [Firewall](#firewall)
- [Agents](#agents)
  - [An agent stays offline](#an-agent-stays-offline)
  - [Other agent problems](#other-agent-problems)
- [Remote desktop](#remote-desktop)
- [The app itself](#the-app-itself)

## Signing in

| Message or symptom | What to do |
|---|---|
| "Can't reach the Local-PVE server. Check that the backend is running, then try again." | The browser can't reach the backend. Check your network; ask your administrator whether the server runs. |
| "The user name or password is wrong." | Check the name (a plain name such as `dana`; `name@realm` for users outside the default realm) and Caps Lock (the form warns when it's on). |
| **Proxmox is unreachable — agents only** | Proxmox is down or can't be reached. You can still sign in to manage agents with a local agent account, or as a Proxmox user who signed in here recently. See [Sign-in during a Proxmox outage](Users-and-Roles.md#sign-in-during-a-proxmox-outage). |
| "You were signed out after 30 minutes without activity." | Sign in again. Activity in any Local-PVE tab keeps you signed in. |
| "Your session expired. Sign in again to continue." | Your session ended (expired on the server, or your account was disabled). Sign in again. |
| A page you expect is missing from the sidebar | User Management and the Audit Log are for admins; the VM pages need a Proxmox session. See [What you can see and do](Getting-Started.md#what-you-can-see-and-do). |
| A button is greyed out, or a card is missing | Your role or permissions don't allow it. Ask an admin to tick the [permission](Users-and-Roles.md#operator-permissions), then reload the page. |
| "You don't have the “…” permission. Ask an administrator." | The server refused the action for your role or permissions (for example after an admin removed one). Reload the page; ask an admin if you need it. |

## Virtual machines

| Symptom | What to do |
|---|---|
| The VM table stays empty or shows an error | The backend can't reach Proxmox, or your Proxmox user can't see any VMs. Check with your administrator. |
| A button does nothing, or the action fails with "permission denied" | Your Proxmox role doesn't allow it. Viewers can't change VMs; some actions are admin-only. |
| An action stays "pending" for a long time | Proxmox is still working (large disks, clones and imports take a while). The status updates by itself when the Proxmox task ends. |
| The IP address column is empty | The VM has no QEMU guest agent running, or it isn't enabled in the VM's options in Proxmox. Install `qemu-guest-agent` (Linux) or the VirtIO guest tools (Windows) in the VM. |
| Create VM: "image not staged" or a 400 error for a cloud image | The cloud image must be prepared on the node first; see [Create VM](Create-VM.md#common-problems). |
| An ISO has no **Unattended** tag | Only some ISOs are supported (for example Debian netinst/DVD, Ubuntu *live-server*, Rocky/Alma DVD, Windows install media), and the OS is recognised from the file name. Keep the original file name; see [Which ISOs](Create-VM.md#which-isos). |
| Unattended Debian install stops at the network or shows the installer menu | The VM couldn't download its answers from the server, or the typed boot keys came too early. Check that the VM network reaches the Local-PVE server; install by hand in the console, or delete the VM and try again. See [Limits](Create-VM.md#limits-and-good-to-know). |
| Ubuntu asks "Continue with autoinstall? (yes\|no)" | The boot keys missed the menu. Type `yes` in the console. |
| "The server can't build seed CDs…" | The backend lacks the `pycdlib` package; your administrator installs the backend requirements and restarts it. |
| Windows Setup stops at the product key or can't find a disk | Enter a product key in the card (Windows 10/11) or finish that page in the console; for the disk, upload `virtio-win.iso` to the node or choose SATA. |
| Snapshot fails | The VM's storage must support snapshots (for example LVM-thin, ZFS, Ceph or qcow2 files). |

## Console

| Symptom | What to do |
|---|---|
| "VM is stopped" | Start the VM (admins can do it from the card); the console connects by itself. |
| "The console connection keeps dropping." | After a reboot the console reconnects by itself a few times; if it keeps failing, reload the tab. |
| Keys like Ctrl+Alt+Del go to your own computer | Use the toolbar's **Ctrl+Alt+Del** button. |

More in [Console](Console.md).

## Remote SSH

| Message | What to do |
|---|---|
| "The VM reports no IP address. Is the QEMU guest agent running?" | Install and start `qemu-guest-agent` in the VM, and enable the QEMU Guest Agent option for the VM in Proxmox. |
| "That address isn't one of this VM's IP addresses" | The relay only connects to addresses the VM itself reports. Pick one from the list. |
| "Authentication failed" for `root` | Most Linux servers refuse password sign-ins for root. Use a normal user, or a key for root. |
| "Couldn't reach the VM over SSH…" or "The SSH connection timed out." | Start the SSH server in the VM (`sudo systemctl enable --now ssh`), check the port, and check the firewalls between the server and the VM (including the [VM firewall](Firewall.md)). |
| "Couldn't reach the backend's SSH relay…" | The server lacks its SSH support; ask your administrator. |

More in [Remote SSH](Remote-SSH.md).

## Firewall

| Symptom | What to do |
|---|---|
| Rules don't seem to do anything | All four switches must be on: the datacenter firewall, the node firewall, the VM's firewall, and the firewall flag of the VM's network interface. See [How the Proxmox firewall works](Firewall.md#how-the-proxmox-firewall-works). |
| "… firewall was changed elsewhere; reloaded. Try again." | Someone changed the same firewall since you loaded it. The card reloads; check and redo your change. |
| The Firewall page says you lack permission, or datacenter state shows "unknown" | Your Proxmox user needs the Sys.Audit and Sys.Modify rights. Sign in as an admin. |
| You locked yourself out of a VM | Open the VM's [console](Console.md) (it doesn't go through the VM firewall), or turn the VM firewall off from its card. |

## Agents

### An agent stays offline

1. **Is the agent running?** Windows: `Get-Service LPVEAgent` should say Running (`Start-Service LPVEAgent`). Linux: `systemctl status lpve-agent`. macOS: `sudo launchctl print system/com.localpve.agent` should show `state = running`.
2. **Can the machine reach the server?** Open the server's address (for example `http://lpve.example.lan:8000`) in a browser on the machine, or in PowerShell: `Test-NetConnection lpve.example.lan -Port 8000`. A firewall or proxy may block it.
3. **Read the agent's log:** `C:\ProgramData\LocalPVE-Agent\agent.log` (Windows), `/var/log/lpve-agent.log` (Linux) or `/Library/Logs/LocalPVE-Agent/agent.log` (macOS).
   - "credentials rejected": the agent was removed or disabled in Local-PVE. Enable it again, or (after a removal) reinstall with a new enrollment token.
   - "token" errors at install time: the enrollment token expired, was revoked or is used up. Create a new one.
4. A machine that was asleep or restarting reconnects by itself within a minute.

### Other agent problems

| Symptom | What to do |
|---|---|
| An agent card or menu item is missing | The machine's OS or the agent's version doesn't support it. [Update the agent](Agents.md#updating-agents). |
| Buttons are disabled | The agent is offline, or you aren't an admin. |
| An action times out | Raise the time limit in the card or in [Settings → Agents](Settings.md#agents). |
| Screenshot: "nobody is logged on" or a black picture | With nobody signed in you get the sign-in screen (Windows) or a "nobody signed in" answer (macOS). On Linux a screenshot needs a graphical display. |
| Mac screenshot shows only the wallpaper | Give the agent's Python the **Screen Recording** permission (System Settings → Privacy & Security → Screen Recording); see [Install on macOS](Agents.md#2-or-install-on-macos). |
| macOS installer: no suitable Python | Install Python 3.11 or newer from python.org or Homebrew; macOS's own `python3` is too old. |
| Software Update fails for a macOS update on Apple silicon | Those updates need a volume owner's password, which the card can't give. Install them at the Mac, in System Settings. |
| Popup: "Nobody is logged on to show it to" | The message needs a signed-in user. |
| Windows SmartScreen blocks `lpve-agent.exe` | The exe isn't code-signed. Check its SHA-256 against the server's install page, then **More info → Run anyway**. |
| Tray: "ask an administrator" | Tray updates are off; an admin can update the agent from its card, or allow tray updates in [Settings → Agents](Settings.md#tray-icon-updates). |

## Remote desktop

The viewer explains every refusal on its own card. The most common ones:

- **Someone is using the machine:** try again when they're done.
- **Windows Home:** it can't host Remote Desktop.
- **Remote Desktop is off:** use **Enable Remote Desktop (local only)** (needs the agent).
- **Wrong user name or password:** use the account's password (not a PIN), and make sure the account may use Remote Desktop.
- **Certificate changed:** only trust the new certificate if you know why it changed.

All messages and their meaning are in [Remote desktop](Remote-Desktop.md#when-the-viewer-refuses-or-stops).

## The app itself

| Symptom | What to do |
|---|---|
| The page looks wrong after an update | Reload with Ctrl+F5 to fetch the new version. |
| Settings you saved are gone | The general settings are stored in your browser; another browser or a cleared browser starts from the defaults. (The Database and Agents settings are on the server.) |
| The card layout is odd | Use **Reset layout** in a card's grip menu; see [Arranging the cards](Dashboard.md#arranging-the-cards). |
| Text is hard to read in dark mode | Switch theme with the sun/moon button, and report the page to your administrator. |
