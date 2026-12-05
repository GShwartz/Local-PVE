# Agent cards

Click the chevron in an agent's row (dashboard → **Agents**) to open its cards. Each card is one thing you can see or do on that machine. Cards appear only when the agent supports them on that system: Windows, Linux and macOS each get their own set, and an older agent version may lack newer cards.

![An agent's expanded row](images/agent-expanded.png)

**Contents**

- [Before you start](#before-you-start)
- [System info](#system-info)
- [Agent](#agent)
- [Power](#power)
- [Command shell](#command-shell)
- [Processes](#processes)
- [Files](#files)
- [Run a script](#run-a-script)
- [Screenshot](#screenshot)
- [Network scan](#network-scan)
- [Windows Update](#windows-update)
- [Software Update](#software-update)
- [Windows RDP settings](#windows-rdp-settings)
- [Startup apps](#startup-apps)
- [Popup message](#popup-message)
- [Screenshot watcher](#screenshot-watcher)
- [Firewall](#firewall)
- [Privacy](#privacy)
- [Applications](#applications)
- [Registry](#registry)
- [Security audit](#security-audit)

## Before you start

- **Admins only.** Every card that runs something on the machine is for admins. Operators and viewers see **System info** (from the agent's last report) and the **Agent** card, read only.
- **Online only.** Actions need the agent online; on an offline agent the buttons are disabled.
- **Everything is audited.** Each action is recorded in the [audit log](Audit-Log.md) with your user name.
- **Defaults** for many cards (shell, time limits, start folders, popup title…) come from [Settings → Agents](Settings.md#agents), globally or for this one agent. A card's own fields always win.
- **Help in every card:** the **(i)** button next to a card's title opens a short explanation of what the card does, how, and what to watch out for on that machine's OS. Press **Esc** or click elsewhere to close it.
- **Order:** by default the cards come in this order: System info, Agent, Screenshot, Windows Update (Software Update on a Mac), Command shell, Run a script, Files, Processes, Power, Windows RDP settings, Startup apps, Popup message, Screenshot watcher, then Firewall, Privacy, Applications, Registry, Network scan and Security audit. Cards a machine doesn't support are skipped.
- The cards can be moved, resized and minimized like the VM cards, with their own saved arrangement (shared by all agents); see [Arranging the cards](Dashboard.md#arranging-the-cards).

| Card | Windows | Linux | macOS | What for |
|---|---|---|---|---|
| [System info](#system-info) | ✓ | ✓ | ✓ | Hardware, OS, load, disks, users, addresses |
| [Agent](#agent) | ✓ | ✓ | ✓ | Version, update, rename, disable, remove |
| [Screenshot](#screenshot) | ✓ | display only | ✓ | What's on the screen now |
| [Windows Update](#windows-update) | ✓ | | | Pending updates, install them |
| [Software Update](#software-update) | | | ✓ | Apple updates, install them |
| [Command shell](#command-shell) | ✓ | ✓ | ✓ | Run a command and see its output |
| [Run a script](#run-a-script) | ✓ | ✓ | ✓ | Send a script file and run it |
| [Files](#files) | ✓ | ✓ | ✓ | Browse, download, upload |
| [Processes](#processes) | ✓ | ✓ | ✓ | Running programs, end one |
| [Power](#power) | ✓ | ✓ | ✓ | Reboot |
| [Windows RDP settings](#windows-rdp-settings) | ✓ | | | Remote Desktop on or off, sessions |
| [Startup apps](#startup-apps) | ✓ | | ✓ | What starts at sign-in or boot |
| [Popup message](#popup-message) | ✓ | | ✓ | A message box for the user |
| [Screenshot watcher](#screenshot-watcher) | ✓ | | | Screenshots when the user is idle |
| [Firewall](#firewall) | ✓ | | ✓ | Windows Defender Firewall, or the macOS application firewall |
| [Privacy](#privacy) | ✓ | | | Windows data-collection switches |
| [Applications](#applications) | ✓ | | | Installed programs, install, uninstall, run |
| [Registry](#registry) | ✓ | | | Read and change registry values |
| [Network scan](#network-scan) | ✓ | ✓ | ✓ | Devices on the machine's network |
| [Security audit](#security-audit) | ✓ | | ✓ | A read-only security report |

## System info

![System info](images/agent-card-system-info.png)

Hostname, operating system and version, kernel, architecture, CPU model with cores and current load, memory use, boot time and uptime, signed-in users, IP and MAC addresses, and each disk's use. Admins get a live reading (the reload button asks again); others, or an offline agent, see what the agent reported when it last connected ("Last reported"). Nothing changes on the machine.

## Agent

![The Agent card](images/agent-card-agent.png)

The agent's version, how it's installed (**lpve-agent.exe** or **Python package**), its status and **Connected since**, its ID, the **Linked VM** (matched by MAC address) and its **Capabilities** (the actions it reported it can run; click to show them). Admin buttons:

- **Update:** installs the server's newer agent version (needs the agent online). See [Updating agents](Agents.md#updating-agents).
- **Rename:** the name shown in Local-PVE; the hostname doesn't change.
- **Disable** / **Enable:** disconnects and refuses the agent until enabled again.
- **Remove:** deletes the agent's record (asks first). See [Removing an agent](Agents.md#removing-an-agent).

## Power

![The Power card](images/agent-card-power.png)

Restarts the machine after a delay (default from Settings → Agents), with a confirmation. The agent goes offline during the restart and reconnects by itself when the machine is back. Windows users see "Restart requested by the Local-PVE agent".

## Command shell

![The Command shell card](images/agent-card-command-shell.png)

Runs one command and shows its output as it arrives.

1. Pick the shell: **PowerShell** or **cmd** on Windows, **bash** or **sh** on Linux, **zsh** (the default), **bash** or **sh** on a Mac.
2. Set the **Time limit** (the command is stopped after it).
3. Type the command and click **Run** (or press **Ctrl+Enter**).

The command runs **as SYSTEM** (Windows) or **root** (Linux, macOS), not as the signed-in user, and without a window. Output appears live, errors in red, and the result line shows the exit code and duration. **Cancel** stops a running command; **Clear** empties the output.

Examples:

```powershell
Get-Service LPVEAgent, Spooler, TermService
Get-CimInstance Win32_LogicalDisk | Select DeviceID, FreeSpace, Size
```

```bash
df -h && uptime
journalctl -u ssh --since "1 hour ago" --no-pager | tail -n 50
```

Each command is a fresh process: `cd` in one command doesn't carry over to the next. Interactive programs (ones that wait for input) wait until the time limit.

## Processes

![The Processes card](images/agent-card-processes.png)

Every process running on the machine with its PID, user, CPU and memory use, and command line. Click a column heading to sort; the filter matches name, PID, user and command line. **End process** stops a process (asks first). The system's own core processes and the agent itself can't be ended.

## Files

![The Files card](images/agent-card-files.png)

Browse folders on the machine, download files from it and upload files to it.

- Type a folder in the path box and press **Enter**, click a folder to open it, or use **Parent directory** to go up. The start folder comes from Settings → Agents; on a Mac it starts in `/Users`.
- Click a file's download button to save it on your computer.
- **Upload here** sends a file from your computer into the folder shown. An existing file with the same name is replaced (you can turn that off in Settings → Agents).

Files go through the Local-PVE server (up to 200 MB each) and are kept there only briefly. The agent reads and writes as SYSTEM or root, so it can reach every folder.

## Run a script

![The Run a script card](images/agent-card-run-a-script.png)

Sends a script to the machine and runs it with the agent's rights.

1. Choose the interpreter: **PowerShell**, **Batch (cmd)** or **Python** on Windows; **bash**, **sh** or **Python** on Linux; **zsh**, **bash**, **sh** or **Python** on a Mac (Python is the agent's own there).
2. Paste the script into the box.
3. Optional: **Arguments (flags)** (split on spaces; quote one that contains spaces) and a **time limit**. Python scripts need Python installed on the machine.
4. Click **Run script**.

The output streams in like the command shell. The script file is deleted from the machine afterwards. Use it for anything longer than one command: setup scripts, clean-ups, collecting information.

## Screenshot

![The Screenshot card](images/agent-card-screenshot.png)

**Take screenshot** captures what is on the machine's screen right now: the signed-in user's session (Remote Desktop sessions included), or the sign-in screen when nobody is signed in, and the secure screens Windows shows for UAC prompts. Click the picture to see it full size; **Download** saves it. The user isn't told.

On Linux a screenshot needs a graphical display; a server without one reports that it isn't supported.

On a **Mac** the card captures the screen of the user signed in at the Mac; at the login window it says nobody is signed in. macOS needs the **Screen Recording** permission for the agent's Python (System Settings → Privacy & Security → Screen Recording; see [Install on macOS](Agents.md#2-or-install-on-macos)). Without it the picture may show only the wallpaper, and the card shows a warning.

## Network scan

![The Network scan card](images/agent-card-network-scan.png)

**Scan** lists the devices on the machine's own network (the /24 around its main address): IP address, MAC address and host name, with a dot for devices that answered a ping (grey for ones known only from the ARP table). The machine itself is marked. Looking up host names makes the scan slower; turn it off in Settings → Agents if you don't need them.

Useful to find a printer's address, check what is on a remote site's network, or spot an unknown device.

## Windows Update

![The Windows Update card](images/agent-card-windows-update.png)

The updates Windows Update offers this machine, with their KB number, size and whether they need a restart. Searching can take a few minutes.

- **Install selected** installs the ticked updates, **Install all** every pending one. Progress shows as it goes.
- **Cancel** stops after the update being installed; updates already installed stay installed.
- The machine is **not** restarted automatically. When an update needs a restart, use the [Power](#power) card at a good moment.

## Software Update

![The Software Update card](images/agent-card-software-update.png)

The Mac version of Windows Update: the updates Apple's Software Update offers this Mac, with their version, size, whether they are recommended and whether they need a restart. Checking asks Apple's servers and can take a few minutes; **↻** checks again.

- **Install selected** installs the ticked updates, **Install recommended** every recommended one. You confirm first; the output streams into the card. An install may take up to 2 hours.
- **Restart when needed:** lets Software Update restart the Mac at the end if an update requires it. Unsaved work in open apps is lost. Off, the Mac isn't restarted; use the [Power](#power) card later.
- **Cancel** stops the install; what is already installed stays installed.
- On **Apple silicon**, installing a **macOS update itself** needs the password of a volume owner, which this card doesn't take: those updates fail with Apple's own message. App and security updates install normally.

## Windows RDP settings

![The Windows RDP settings card](images/agent-card-windows-rdp-settings.png)

Shows whether **Remote Desktop** is enabled, **Network Level Auth**, the port, whether it is **Listening**, the **Firewall rule** state, the Windows **Edition** (Home can't host Remote Desktop), the **Allowed users** and the current **Sessions** (who, active or disconnected, from where).

- **Allow Remote Desktop** turns it on (optionally adding the signed-in user to the allowed users: **Also allow**). **Turn off** refuses new connections and closes the firewall rule; anyone connected may be disconnected.
- **Open remote desktop** opens the [remote desktop](Remote-Desktop.md) viewer for this machine.

## Startup apps

![The Startup apps card](images/agent-card-startup-apps.png)

The programs Windows starts when someone signs in, from the Run registry keys and the Startup folders, for **All users** or the **Signed-in user**. A switch turns an entry on or off, the same way Task Manager does. It takes effect at the next sign-in; a program already running keeps running.

On a **Mac** the card lists the launchd jobs macOS starts by itself: **system daemons** in `/Library/LaunchDaemons` (at boot, as root), **agents** in `/Library/LaunchAgents` (for every user at sign-in) and each user's `~/Library/LaunchAgents`. Apple's own jobs in `/System` aren't listed. A switch enables or disables a job the way `launchctl` does; it takes effect at the next boot or sign-in, and a running job keeps running.

## Popup message

![The Popup message card](images/agent-card-popup-message.png)

Shows a message box on the screen of the user signed in now (Remote Desktop sessions included), on top of other windows. On a Mac it is a dialog in the session of the user signed in at the screen.

1. Enter the **title** (default "Message from IT") and the **message**, for example "This machine will be updated at 6pm. Please save your work."
2. Pick the **buttons**: **OK** or **Yes / No**.
3. Optional: auto-close after a time.
4. Click **Show message**. The card waits for the answer: "Acknowledged (OK)", "Answered: Yes", "Answered: No", "Timed out (no response)" or "Nobody is logged on to show it to".

The answer is recorded in the audit log, so it doubles as an acknowledgement.

## Screenshot watcher

![The Screenshot watcher card](images/agent-card-screenshot-watcher.png)

The watcher takes screenshots on the machine by itself: when the mouse and keyboard have been **idle** for each selected number of seconds (for example 30, 60 and 120), and once shortly after the user becomes **active** again.

- Tick the **Idle thresholds**, pick the delay after activity, set the save folder (default `C:\lpve-agent\screenshots`) and turn on **Take screenshots on idle**. **Save** stores the settings and sends them to the agent, which keeps them across restarts.
- The pictures stay **on the machine** (names like `pointer-static-60sec-…png` and `pointer-active-1sec-…png`). **View saved shots** lists them so you can download them. Nothing deletes old shots.
- An agent without its own settings uses the global watcher from Settings → Agents, if one is set.

## Firewall

![The Firewall card](images/agent-card-firewall.png)

The **Windows Defender Firewall** of the machine, per network profile (**Domain**, **Private**, **Public**): turn a profile on or off, and choose what happens to incoming connections no rule allows (**Block**, the safe default, or **Allow**). The outbound default stays Allow. The agent's own connection goes out to the server, so these changes don't cut it off.

On a **Mac** the card shows the macOS **application firewall** as one profile, **Application**: turn it on or off, and choose **Block all incoming** or **Allow (per-app rules)**. **Stealth mode** makes the Mac ignore pings and probes on closed ports. The card also shows whether signed apps are allowed automatically. The application firewall never filters outgoing connections, so there is no outbound setting.

![The Firewall card on a Mac](images/agent-card-firewall-mac.png)

This is the firewall inside the machine's OS. A VM's Proxmox firewall is a different one, in the VM's row; see [Firewall](Firewall.md).

## Privacy

![The Privacy card](images/agent-card-privacy.png)

Switches for Windows data collection on the whole machine: **telemetry**, **advertising ID**, **location**, **activity history** and **app diagnostics**. **Enabled** means the data collection is on; **Not set** means Windows' own default applies. Turning a switch off turns that collection off.

## Applications

![The Applications card](images/agent-card-applications.png)

- **Installed applications:** the installed programs with version and publisher; filter by name.
- **Install:** enter a **winget** package id (for example `Mozilla.Firefox`) and install it silently for the whole machine. The output streams in.
- **Uninstall:** removes a program through winget by its id, silently and without a confirmation. Programs that winget doesn't know report an error.
- **Run a program:** starts a program on the machine, such as `C:\Windows\notepad.exe`, with optional arguments (**Run**). By default it starts on the signed-in user's desktop, so they see it.

## Registry

![The Registry card](images/agent-card-registry.png)

Read a registry key's values and subkeys, set a value, or delete one.

1. Pick the **hive** (HKLM for the machine, HKCU, HKCR, HKU for every user, HKCC) and type the **key path**, such as `SOFTWARE\Microsoft\Windows\CurrentVersion`. Press **Enter** or **Read key**.
2. Click a subkey to open it.
3. To create or change a value, enter its **name**, **type** (string, expandable string, DWORD, QWORD, multi-string, binary) and **data**, then save.

Writes and deletes run as SYSTEM and apply at once, with no confirmation and no undo. A wrong value can break Windows or a program, so read the key first and note the old value. (HKCU here is the SYSTEM account's own hive; to change a user's settings use HKU and their SID.)

## Security audit

![The Security audit card](images/agent-card-security-audit.png)

**Run audit** produces a read-only report of the machine's security state, coloured green (fine), amber (worth a look) or red:

- **OS** and build, **uptime**, **last hotfix**, **pending reboot**;
- **Firewall** per profile, **RDP** (on, with or without Network Level Auth);
- **Defender** antivirus and real-time protection, signature age, tamper protection;
- **BitLocker** per drive, **Secure Boot**;
- **Local admins** and **listening ports**.

On a **Mac** the report covers:

- **OS** and uptime, the **last Apple update** and the **security data** version (**XProtect**);
- the application **firewall**;
- **FileVault** (disk encryption), **Gatekeeper**, **System Integrity Protection (SIP)**;
- **Automatic updates** (check, download, security responses, system data files, macOS updates, App Store apps; "(default)" means the setting isn't set, so macOS uses its default);
- **Remote Login (SSH)** and **Screen Sharing** (amber when on);
- **administrators** and **listening ports**.

"unknown" means a macOS tool gave no answer. Macs have no pending-restart flag.

![The Security audit card on a Mac](images/agent-card-security-audit-mac.png)

Nothing changes on the machine. Run it after setting up a machine, or now and then to spot drift.
