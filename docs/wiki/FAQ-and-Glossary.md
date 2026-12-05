# FAQ and glossary

**Contents**

- [Frequently asked questions](#frequently-asked-questions)
  - [Do I need a separate account for Local-PVE?](#do-i-need-a-separate-account-for-local-pve)
  - [Why can't I see the User Management or Audit Log pages?](#why-cant-i-see-the-user-management-or-audit-log-pages)
  - [Can I use Local-PVE while Proxmox is down?](#can-i-use-local-pve-while-proxmox-is-down)
  - [Does Local-PVE store my passwords?](#does-local-pve-store-my-passwords)
  - [Is everything recorded?](#is-everything-recorded)
  - [What's the difference between the console and remote desktop?](#whats-the-difference-between-the-console-and-remote-desktop)
  - [Do I need the agent on my VMs?](#do-i-need-the-agent-on-my-vms)
  - [Do agent machines need an open port?](#do-agent-machines-need-an-open-port)
  - [Can Local-PVE install the operating system for me?](#can-local-pve-install-the-operating-system-for-me)
  - [Does the agent work on a Mac?](#does-the-agent-work-on-a-mac)
  - [Which Windows versions can be remote-desktopped?](#which-windows-versions-can-be-remote-desktopped)
  - [Why are some settings lost in another browser?](#why-are-some-settings-lost-in-another-browser)
  - [Can I read this documentation without signing in?](#can-i-read-this-documentation-without-signing-in)
- [Glossary](#glossary)

## Frequently asked questions

### Do I need a separate account for Local-PVE?

No. You sign in with your Proxmox user (for example `dana`, or `dana@pve`), and Proxmox decides what you may do. Only people who manage agents without Proxmox access get a [local agent account](Users-and-Roles.md#local-agent-accounts).

### Why can't I see the User Management or Audit Log pages?

They're for admins. Your role comes from your rights in Proxmox; see [Roles](Users-and-Roles.md#roles). Every other page is open to every role, read only where your role can't act. A session without Proxmox (a local agent account, or during an outage) also hides the VM pages. See [What you can see and do](Getting-Started.md#what-you-can-see-and-do).

### Can I use Local-PVE while Proxmox is down?

Yes, for agents. Local agent accounts always work, and Proxmox users who signed in within the last 30 days can sign in for agent management. See [Sign-in during a Proxmox outage](Users-and-Roles.md#sign-in-during-a-proxmox-outage).

### Does Local-PVE store my passwords?

No. Proxmox passwords are checked by Proxmox. For sign-in during an outage, only a salted hash is kept (never the password itself). Remote SSH and remote desktop credentials are typed for each connection and never stored or logged.

### Is everything recorded?

Every change is recorded in the [audit log](Audit-Log.md), with who did it and when. Viewing pages, the console screen and what you type in a remote session are not recorded.

### What's the difference between the console and remote desktop?

The **console** is the VM's screen as Proxmox sees it (like a monitor plugged into the VM): it works for any VM, even during boot or without a network, but it's slower and has no clipboard sync. **Remote desktop** uses Windows' RDP: smooth, with clipboard and resizing, but only for a running Windows Pro (or higher) machine, through its agent or the network. See [Console](Console.md) and [Remote desktop](Remote-Desktop.md).

### Do I need the agent on my VMs?

No. VMs are managed through Proxmox without it. The agent adds what Proxmox can't see inside the machine (processes, files, Windows settings, screenshots…), and works for physical machines too. For VMs, install the **QEMU guest agent** as well: it reports IP addresses, which Remote SSH and the direct remote desktop path need.

### Do agent machines need an open port?

No. The agent connects out to the server; nothing needs to reach the machine.

### Can Local-PVE install the operating system for me?

Yes, for supported ISOs: Debian, Ubuntu Server, Rocky Linux, AlmaLinux, CentOS Stream, RHEL, Oracle Linux, Fedora and Windows. Pick the ISO, turn on **Unattended install** and fill in a user and password. See [Unattended installs](Create-VM.md#unattended-installs).

### Does the agent work on a Mac?

Yes, from agent 2.7.0, with Python 3.11 or newer. Some cards are Windows-only; see [macOS](Agents.md#macos).

### Which Windows versions can be remote-desktopped?

Windows Pro, Enterprise, Education and Server. Windows Home can't host Remote Desktop.

### Why are some settings lost in another browser?

The general settings (theme, refresh interval, the node and datastore lists) are stored in the browser. The card layout, the Database settings and the Agents settings are stored on the server and follow you.

### Can I read this documentation without signing in?

The in-app **Documentation** page needs a sign-in, but it's open to every role. The same pages can also be published as a wiki.

## Glossary

| Term | Meaning |
|---|---|
| **Agent** | The Local-PVE program installed on a machine so it can be managed from the app. See [Agents](Agents.md). |
| **Agent card** | One panel in an agent's expanded row, such as Processes or Files. See [Agent cards](Agent-Cards.md). |
| **Audit log** | The record of every change made through Local-PVE. |
| **Cloud image** | A ready-made disk image of a Linux distribution, configured at first boot by Cloud-Init. |
| **Cloud-Init** | The tool inside a cloud image that sets the user, password, SSH keys and network on first boot. |
| **Console** | The VM's screen through Proxmox (noVNC), in a browser tab. |
| **Datacenter** | Proxmox's top level, the whole cluster. Its firewall applies to every node and VM. |
| **Enrollment token** | A one-time code that lets a new agent register with the server. |
| **Expanded row** | The area under a VM or agent row with its cards. |
| **Guest agent (QEMU)** | A small service inside a VM that tells Proxmox its IP addresses, who is signed in and more. Not the same as the Local-PVE agent. |
| **ISO** | A CD/DVD image used to install an operating system. |
| **Kickstart** | The answer-file format of the Rocky, Alma, RHEL and Fedora installers. |
| **LaunchDaemon** | How macOS runs a background service as root at boot; the Mac agent is one. |
| **Legacy account** | An app-only account from an older version, to be moved to a Proxmox user. |
| **Local agent account** | An app account for agent management only, which works without Proxmox. |
| **Operator permissions** | What an admin allows a particular operator to do (power VMs, run agent scripts…), on every VM and agent. |
| **Node** | A Proxmox server. VMs run on a node. |
| **Pin (certificate)** | The remembered certificate of a remote desktop target, checked at every connection. |
| **Preseed** | The answer-file format of the Debian installer. |
| **Realm** | Where Proxmox checks a user's password: `pve` (Proxmox's own users), `pam` (the host's Linux users) or a directory such as LDAP. |
| **Role** | Admin, operator or viewer: what a user may do. |
| **Security group** | A named set of firewall rules that several VMs or nodes can use. |
| **Seed CD** | A small CD image with an installer's answer file, attached as a second CD drive for an unattended install. |
| **Snapshot** | A saved state of a VM's disks (and optionally memory) that you can return to. Not a backup. |
| **Tray icon** | The agent's icon in the Windows notification area. |
| **Unattended install** | An operating system installation that answers its own questions, so the VM installs without anyone at the console. |
| **UPID** | Proxmox's ID for a running task; Local-PVE follows it to know when an action has finished. |
| **VirtIO** | Fast virtual hardware (disk, network) for VMs. Windows needs extra drivers for it. |
| **VMID** | A VM's number in Proxmox, such as 104. |
| **Watcher (screenshot)** | The agent feature that takes screenshots when the user is idle. |
