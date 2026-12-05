# Agents

The **Local-PVE agent** is a small program you install on a Windows, Linux or macOS machine (a VM or a physical PC, Mac or server). It connects out to the Local-PVE server and lets admins manage that machine from the app: system information, processes, a command shell, files, scripts, screenshots, Windows settings, a network scan, a security audit and a remote desktop.

This page covers installing agents and the agent lists. Every card in an agent's row is described in [Agent cards](Agent-Cards.md).

![The dashboard's Agents view](images/dashboard-agents.png)

**Contents**

- [How the agent works](#how-the-agent-works)
  - [Security](#security)
- [Supported systems](#supported-systems)
- [Installing an agent](#installing-an-agent)
  - [1. Create an enrollment token](#1-create-an-enrollment-token)
  - [2. Install on Windows with lpve-agent.exe](#2-install-on-windows-with-lpve-agentexe)
  - [2. Or install on Windows with Python](#2-or-install-on-windows-with-python)
  - [2. Or install on Linux](#2-or-install-on-linux)
  - [2. Or install on macOS](#2-or-install-on-macos)
  - [3. Check that it worked](#3-check-that-it-worked)
  - [The install page on the server](#the-install-page-on-the-server)
- [The Agents table](#the-agents-table)
  - [Linked VMs](#linked-vms)
- [The Agents page](#the-agents-page)
- [Updating agents](#updating-agents)
- [The Windows tray icon](#the-windows-tray-icon)
- [Removing an agent](#removing-an-agent)
- [macOS](#macos)
- [Logs on the machine](#logs-on-the-machine)

## How the agent works

- The agent runs as a **service** (Windows: the `LPVEAgent` service as LocalSystem; Linux: a systemd service as root; macOS: a LaunchDaemon as root), so it starts with the machine and runs even when nobody is signed in.
- It **dials out** to the Local-PVE server over a WebSocket and keeps that connection open. The machine needs no open inbound port, and it works behind NAT, as long as it can reach the server's address.
- It identifies itself with its own secret, received once when it was enrolled with a one-time **enrollment token**.
- Actions run with full rights on the machine (SYSTEM or root). Things that need the signed-in user's desktop (screenshots, popup messages, starting a program for the user) run in that user's session.
- If the connection drops, the agent reconnects by itself. The server shows the agent **Offline** after a minute of silence.

### Security

An agent is remote control of the machine by design. Therefore:

- **Every agent action is admin-only and recorded** in the [audit log](Audit-Log.md). Operators and viewers can see the agents and their system information, nothing more.
- Enrollment tokens are single-use by default and expire (one day by default).
- Treat admin accounts and the Local-PVE server like the keys to every enrolled machine.
- On an untrusted network, have your administrator put the server behind HTTPS, so the agents' traffic is encrypted.

## Supported systems

| System | Install as | Notes |
|---|---|---|
| Windows 10 and 11, Windows Server | `lpve-agent.exe` (recommended, no Python needed) or the Python installer | Most features are Windows-only: Windows Update, Remote Desktop, startup apps, firewall, privacy, registry, applications, popup messages, screenshot watcher, security audit, the tray icon. |
| Linux (systemd), Python 3.11 or newer | The Linux installer | Shell, processes, files, scripts, network scan, reboot, update. Screenshots only where a graphical display exists. |
| macOS (agent 2.7.0 or newer), Python 3.11 or newer from python.org or Homebrew | The macOS installer | Shell (zsh, bash, sh), processes, files, scripts, screenshots, popup messages, startup items (launchd), the application firewall, Software Update, network scan, security audit, reboot, update. See [macOS](#macos) below for what is different. |

## Installing an agent

You need an admin account. Open **Agents** in the sidebar (Agent management or Admin mode).

![The Agents page](images/agents-page.png)

### 1. Create an enrollment token

Under **Enrollment tokens**:

1. **Note:** what the token is for, such as "Accounting PCs" (optional).
2. **Expires after:** how long it stays valid (one day by default).
3. **Machines:** how many machines may use it (1 by default).
4. Click **Create token**.

The token is shown **once**, with a copy button. Copy it now; afterwards only its note and use count are shown. "The install commands further down now include this token", so you can copy a complete command.

The token list shows each token's note, who created it and when, when it expires, how often it was used (**2 / 5**) and its status. **Revoke** ends a token early; machines already enrolled with it keep working.

### 2. Install on Windows with lpve-agent.exe

1. On the Agents page, under **Install commands**, click **Download** (the button shows the version and size) and copy the file to the machine. To check the download, compare its SHA-256 (shown on the server's install page) with `Get-FileHash .\lpve-agent.exe`.
2. Install it, either way:
   - **Double-click** `lpve-agent.exe` and enter the server address and the token when it asks, or
   - in an **administrator** PowerShell or Command Prompt, run the **Arguments for the downloaded exe** command, for example:

     ```
     .\lpve-agent.exe install --server http://lpve.example.lan:8000 --token <TOKEN>
     ```

   - or run the **Or download and install in one go** command in an administrator PowerShell.
3. The agent installs to `C:\Program Files\LocalPVE-Agent`, registers the `LPVEAgent` service and starts it.

The exe isn't code-signed, so Windows SmartScreen may ask you to confirm (**More info → Run anyway**).

### 2. Or install on Windows with Python

Run the **Windows with Python** command in an **administrator** PowerShell. It needs Python 3.11 or newer and installs Python 3.12 through `winget` if none is found. It installs to the same folder and registers the same service.

### 2. Or install on Linux

Run the **Linux (as root)** command, for example:

```
curl -fsSL http://lpve.example.lan:8000/agents/install/linux.sh | sudo bash -s -- --server http://lpve.example.lan:8000 --token <TOKEN>
```

It needs `python3` 3.11 or newer (and installs `python3-venv` through apt if it's missing), installs to `/opt/lpve-agent` and starts a systemd service.

### 2. Or install on macOS

Run the **macOS** command in Terminal (it asks for your password, because it installs as root), for example:

```
curl -fsSL 'http://lpve.example.lan:8000/agents/install/macos' -o /tmp/lpve-agent-install.sh && sudo bash /tmp/lpve-agent-install.sh --server 'http://lpve.example.lan:8000' --token '<TOKEN>'
```

If you already have the installer (`agent/install/install-macos.sh` in the Local-PVE repository), run `sudo bash install-macos.sh --server http://lpve.example.lan:8000 --token <TOKEN>`.

- It needs **Python 3.11 or newer** from [python.org](https://www.python.org/downloads/macos/) or Homebrew. macOS's own `python3` is too old, so the installer never uses it; `--python /path/to/python3` picks a specific one.
- It installs to `/usr/local/lpve-agent`, keeps its settings in `/Library/Application Support/LocalPVE-Agent` (readable by root only) and starts the LaunchDaemon `com.localpve.agent`, which starts the agent at boot and restarts it if it stops.
- For **screenshots**, macOS needs the **Screen Recording** permission for the agent's Python: open **System Settings → Privacy & Security → Screen Recording**, click **+** and add the Python program the installer printed at the end. Without it, screenshots may show only the desktop wallpaper, and the Screenshot card warns you.

### 3. Check that it worked

The machine appears in the Agents table within a few seconds, **Online**. If it doesn't, see [An agent stays offline](Troubleshooting.md#an-agent-stays-offline).

### The install page on the server

Anyone can open the server's agent address in a browser on the machine to install (for example `http://lpve.example.lan:8000`). That page shows the server address, the download with its version, size and SHA-256, the same install commands (paste the token in the box and the commands fill themselves in, without sending the token anywhere), how to check the install and how to uninstall.

## The Agents table

On the dashboard, choose **Agents** in the view switch (Admin mode), or sign in in Agent management mode. The table shows how many agents are online ("5 of 6 online") and a search box that matches name, OS, IP address, signed-in user and VM.

| Column | Shows |
|---|---|
| **Status** | **Online** (green dot), **Offline** or **Disabled**. |
| **Name** | The agent's name (the machine's hostname unless renamed). When the table is narrower, the OS, the signed-in user and the agent version show under the name instead of in their own columns. |
| **OS** | Windows, Linux or macOS, with the version. |
| **IP addresses** | The machine's addresses. |
| **VM** | The Proxmox VM this machine is (VM number and name), see [Linked VMs](#linked-vms). For a VM on another hypervisor it names that hypervisor (for example *VMware*); **—** for a physical machine. |
| **User** | Who is signed in at the machine. |
| **Version** | The agent version. |
| **Last seen / uptime** | For an online agent the machine's uptime, for an offline one when it was last seen. |
| **⋮** | Admins: **Remote desktop…**, **Reboot…**, **Rename…**, **Disable…**, **Remove…** |

![An agent's ⋮ menu](images/agent-row-menu.png)

Click the chevron (**Show details**) to open the agent's cards; see [Agent cards](Agent-Cards.md). The table follows the same rules as the VM table on small screens (no sideways scrolling, stacked cards on a phone).

### Linked VMs

When one of the agent's MAC addresses matches a network card of a Proxmox VM, the agent is linked to that VM: the VM column shows it, and the VM row's Remote Desktop can use the agent's tunnel. When no MAC matches, an IP address the VM's guest agent reports can link them too; hover the VM number to see how it was linked ("Linked by IP address").

The VM column also tells other virtual machines apart: if the machine's network card belongs to another hypervisor (VMware, Hyper-V, VirtualBox and so on), the column names it instead of a VM. A Proxmox-style network card that matches none of the VMs you can see shows **—** with an explanation when you hover it (a deleted VM, another cluster, or a VM you have no access to).

Click a column heading to sort by it.

## The Agents page

Besides tokens and install commands, the **Agents** page lists the **Enrolled agents** with their status, OS, version and last contact, and lets admins:

- **Rename:** the name shown in Local-PVE. The machine's hostname doesn't change.
- **Disable / Enable:** a disabled agent is disconnected and refused until enabled again; its record stays.
- **Remove:** deletes the agent's record. To come back it needs a new enrollment token. Uninstall the agent on the machine as well (below).

## Updating agents

The server offers the newest agent build it has. To update one agent, open its row and use **Update** on the **Agent** card (it needs the agent online). The agent downloads the new version from the server, checks it, swaps itself and restarts; it's back online within seconds ("Update installed; the agent is restarting.").

On Windows, users can also check for updates from the tray icon (below).

## The Windows tray icon

On Windows each signed-in user gets a Local-PVE icon in the notification area. The icon shows the connection state (a green dot when connected, amber when not, grey when the service isn't running). Its menu has:

- **About:** the agent version, its name in Local-PVE, the server and the connection state.
- **Help:** a short explanation, and a link to the server's install page.
- **Check for updates:** asks the server whether a newer version exists.

If an update is available, the user may install it from the tray **only when an admin allowed it** in [Settings → Agents](Settings.md#agents) (**Tray icon updates**, off by default, because anyone signed in to the machine could start it). Otherwise the tray says to ask an administrator. Every tray update, failed update and refusal is recorded in the [audit log](Audit-Log.md) with the Windows user who asked.

## Removing an agent

1. In Local-PVE, **Remove** the agent (⋮ menu or Agents page).
2. On the machine, uninstall it as administrator or root:
   - exe: `"C:\Program Files\LocalPVE-Agent\lpve-agent.exe" uninstall`
   - Windows with Python: `install-windows.ps1 -Uninstall`
   - Linux: `install-linux.sh --uninstall`
   - macOS: `sudo bash install-macos.sh --uninstall`

If you only uninstall on the machine, the agent stays in the list as Offline until you remove it.

## macOS

A Mac runs the same agent as Linux, with macOS-specific cards and actions. The differences:

| Works on a Mac | How |
|---|---|
| Command shell and Run a script | **zsh** (the default), **bash** or **sh**; scripts also in **Python** (the agent's own). |
| Files | Starts in `/Users`. |
| Screenshot | The screen of the user signed in at the Mac. Needs the **Screen Recording** permission (see the install steps). At the login window, with nobody signed in, there is nothing to capture. |
| Popup message | A macOS dialog for the user signed in at the screen. |
| Startup apps | The launchd jobs in `/Library/LaunchDaemons`, `/Library/LaunchAgents` and each user's `~/Library/LaunchAgents`; Apple's own jobs aren't listed. A switch takes effect at the next boot or sign-in. |
| Firewall | The macOS **application firewall**: on or off, block all incoming, and **stealth mode**. It never filters outgoing connections. |
| Software Update | Apple's Software Update: list and install updates, optionally restarting. |
| Security audit | FileVault, Gatekeeper, System Integrity Protection, XProtect, automatic update settings, Remote Login (SSH), Screen Sharing, the firewall, administrators and listening ports. |
| Power, Network scan, Processes, Update | As on Linux. |

**Not on a Mac:** Windows Update, Remote Desktop and the RDP card, Registry, Privacy, Applications (no winget), the screenshot watcher, the tray icon and the `.exe`. [Settings → Agents](Settings.md#agents) applies its Linux fields to Macs (time limits, start folder…); the Command shell and Run a script cards on a Mac start with zsh.

On **Apple silicon**, installing a **macOS update itself** needs the password of a volume owner, which the Software Update card doesn't take: those updates fail with Apple's own message. App and security updates install normally.

macOS support is new and less tested than Windows and Linux; tell your administrator if something behaves differently.

## Logs on the machine

| System | Agent log |
|---|---|
| Windows | `C:\ProgramData\LocalPVE-Agent\agent.log` (the tray: `%LOCALAPPDATA%\LocalPVE-Agent\tray.log`) |
| Linux | `/var/log/lpve-agent.log` |
| macOS | `/Library/Logs/LocalPVE-Agent/agent.log` (plus `launchd.log` for anything printed before the log started) |

The logs never contain the agent's secret.
