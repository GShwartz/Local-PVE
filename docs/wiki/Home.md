# Local-PVE documentation

Local-PVE is a web app for running a small Proxmox VE environment and the machines around it from one place. It shows your virtual machines and lets you start, stop, clone, snapshot and configure them, open their console in the browser, and manage their firewall. With the optional **Local-PVE agent** it also manages Windows, Linux and macOS machines (virtual or physical): system information, a remote shell, files, scripts, screenshots, Windows and macOS settings, a network scan, a security audit and a remote desktop in the browser.

![The dashboard with the virtual machine table](images/dashboard-vms.png)

**Contents**

- [Where to start](#where-to-start)
- [All pages](#all-pages)
- [What Local-PVE can do](#what-local-pve-can-do)
- [Reading this documentation in the app](#reading-this-documentation-in-the-app)
- [Conventions](#conventions)

## Where to start

| If you want to… | Read |
|---|---|
| Install Local-PVE on a server | [Installation](Installation.md) |
| Sign in for the first time and find your way around | [Getting started](Getting-Started.md) |
| Work with virtual machines | [Dashboard](Dashboard.md), then [Create a VM](Create-VM.md) |
| Manage Windows, Linux and macOS machines with the agent | [Agents](Agents.md) and [Agent cards](Agent-Cards.md) |
| Add users and decide what they may do | [Users and roles](Users-and-Roles.md) |
| Fix a problem | [Troubleshooting](Troubleshooting.md) and [FAQ and glossary](FAQ-and-Glossary.md) |

## All pages

**Setting up**

- [Installation](Installation.md): requirements, installing the backend, frontend and database, first start.
- [Getting started](Getting-Started.md): signing in, what your role lets you do, the screen layout, themes, sessions.

**Virtual machines**

- [Dashboard](Dashboard.md): the VM table, row actions, bulk actions, search, the expanded row and its cards.
- [Create a VM](Create-VM.md): from a cloud image, from an ISO, unattended installs, Cloud-Init.
- [Create an LXC container](Create-LXC.md): from a container template; the template catalog, network, login, and an optional Dockerfile to deploy.
- [Containers](Containers.md): the containers table on the dashboard, power actions, snapshots, console.
- [Console](Console.md): the VM's screen in a browser tab, power controls.
- [Snapshots, disks and networking](Snapshots-Disks-and-Networking.md): the VM's own cards.
- [Firewall](Firewall.md): a VM's firewall, and the datacenter, node and security-group firewalls.
- [Remote SSH](Remote-SSH.md): a terminal window to a Linux VM.

**Machines with the agent**

- [Agents](Agents.md): what the agent is, installing it on Windows, Linux and macOS, the Agents table and page, the Windows tray icon.
- [Agent cards](Agent-Cards.md): every card in an agent's expanded row (shell, files, scripts, screenshots, Windows settings, network scan, security audit…).
- [Remote desktop](Remote-Desktop.md): a Windows desktop in the browser, through the agent or directly.

**Administration**

- [Users and roles](Users-and-Roles.md): Proxmox users, roles, local agent accounts, sign-in during a Proxmox outage.
- [Datacenter and PVE Management](PVE-Management.md): storage, backup jobs, ACME certificates, Proxmox permissions; a node's updates, network, storages, disks, Ceph and task history.
- [Integrations](Integrations.md): your own Cloud-Init templates, and a Portainer tools host (DNS, certificate authority, S3 storage, Ansible) set up from the app.
- [Settings](Settings.md): appearance, the database page, agent defaults.
- [Audit log](Audit-Log.md): who did what and when.

**Help**

- [Troubleshooting](Troubleshooting.md)
- [FAQ and glossary](FAQ-and-Glossary.md)

## What Local-PVE can do

- **Virtual machines:** start, stop, shut down, reboot, suspend and resume, clone (full VM or one disk), remove; change CPU and memory inline; bulk actions on several VMs at once; search by name, OS or IP address.
- **In each VM's expanded row:** disks (add, expand, remove), network cards, snapshots (take, revert, remove) and the VM firewall, arranged as cards you can reorder and resize.
- **Create VMs** from a cloud image (with Cloud-Init user, password, SSH keys and custom scripts) or from an ISO, with a searchable ISO picker and unattended installs for Debian, Ubuntu Server, the Red Hat family and Windows.
- **Console** in a new browser tab, also for a stopped VM (admins can start it from there).
- **Firewall** for each VM, plus an admin page for the datacenter, each node and security groups.
- **Remote SSH** to Linux VMs and **Remote desktop** to Windows machines, without any app on your PC.
- **Agents** on Windows, Linux and macOS machines: system information, processes, a command shell, files, scripts, screenshots and a screenshot watcher, popup messages, Windows Update and macOS Software Update, Remote Desktop settings, startup apps, firewall, privacy and registry settings, installed applications, a network scan and a security audit.
- **Users and roles** (admin, operator, viewer) that are real Proxmox users, plus local agent-only accounts.
- **Role-based access:** admins do everything, operators what an admin ticked for them, viewers look without changing anything.
- **Audit log** of every change, **light and dark themes**, and a layout that works on any screen size.

## Reading this documentation in the app

Every user can open this documentation inside Local-PVE: click **Documentation** in the sidebar. The page list is on the left (under **All pages** on a narrow screen), and on a wide screen **On this page** on the right follows the section you're reading. Links to other pages stay in the app, and the address bar keeps the page (`?doc=Agents`), so you can bookmark it, open it in a new tab or use the browser's Back button.

The documentation is bundled with the app, so it matches the version you run and works without an internet connection.

## Conventions

- **Bold** words are buttons, menu items and labels as they appear on screen.
- `Code` is something you type, a file name or a value.
- Example names and addresses (`pve.example.lan`, `192.0.2.21`, `EXAMPLE\dana`) are placeholders: use your own.
- "Admin", "operator" and "viewer" are the app's [roles](Users-and-Roles.md#roles). Some features are admin-only; each page says so.
