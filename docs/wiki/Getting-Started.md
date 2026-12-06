# Getting started

This page covers signing in, what your role lets you see and do, the layout of the app, and how sessions, themes and notifications work. If Local-PVE isn't installed yet, start with [Installation](Installation.md).

**Contents**

- [Signing in](#signing-in)
  - [The very first sign-in](#the-very-first-sign-in)
  - [When Proxmox is unreachable](#when-proxmox-is-unreachable)
- [What you can see and do](#what-you-can-see-and-do)
- [The screen](#the-screen)
- [Light and dark themes](#light-and-dark-themes)
- [Sessions and signing out](#sessions-and-signing-out)
- [Where to go next](#where-to-go-next)

## Signing in

Open the address your administrator gave you (for example `http://lpve.example.lan/`). The sign-in page asks for two things:

![The sign-in page](images/login.png)

1. **User name.** Just your name, such as `dana` or `root`. Local-PVE turns it into a Proxmox user for you:
   - a plain name means a user in the app's default realm (usually `pve`), so `dana` signs in as `dana@pve`;
   - `root` on its own means `root@pam`;
   - a name with a realm (`dana@ldap`) is used as typed.
2. **Password.** Your Proxmox password (or the password of a [local agent account](Users-and-Roles.md#local-agent-accounts)). The eye button shows what you typed.

Click **Sign in**. If something is wrong, the reason appears in a box above the button; a field you left empty is marked when you leave it.

Your role (admin, operator or viewer) comes from your rights in Proxmox, not from a choice at sign-in. See [What you can see and do](#what-you-can-see-and-do) and [Users and roles](Users-and-Roles.md).

### The very first sign-in

On a new installation sign in with a Proxmox administrator, for example `root` and the Proxmox root password. Then open **User Management**, click **Set up now** and add the people who will use the app. See [Users and roles](Users-and-Roles.md#first-time-setup).

### When Proxmox is unreachable

If the backend can't reach Proxmox, the sign-in page says **Proxmox is unreachable — agents only**. You can still sign in, for the agents only, with:

- a **local agent account** (an app account that never needs Proxmox), or
- your **Proxmox user name and the last password that worked**, if you signed in successfully within the last 30 days (your administrator can change or turn off that period).

These sessions show the agents only: the VM pages are hidden, and the app loads no Proxmox data. The navbar shows a note, and when Proxmox answers again it says **Proxmox is back — sign in again for PVE**. Details: [Sign-in during a Proxmox outage](Users-and-Roles.md#sign-in-during-a-proxmox-outage).

## What you can see and do

What the app offers depends on your **role**, which comes from your rights in Proxmox:

| Role | Pages | Actions |
|---|---|---|
| **Admin** | Every page | Everything |
| **Operator** | Every page except User Management and the Audit Log | What an admin allowed for you ([operator permissions](Users-and-Roles.md#operator-permissions)); the rest is read only |
| **Viewer** | Every page except User Management and the Audit Log | None: you can look at everything, and buttons that would change something are greyed out |

The navbar shows **Operator** or **Viewer** next to your name; hover over it for a reminder. Settings pages that only admins change are shown read only, with a note.

Everyone, viewers included, can see the agents' status: system information, the process list, pending updates, startup apps, firewall and privacy settings, installed apps. The actions on them need a permission.

A session signed in without Proxmox (a [local agent account](Users-and-Roles.md#local-agent-accounts), or during a [Proxmox outage](#when-proxmox-is-unreachable)) shows the agents only.

When an admin changes your permissions, they apply on the server at once; reload the page to see the buttons change.

## The screen

![The dashboard in light mode](images/dashboard-vms.png)

- **Navbar (top):** the sidebar button, the Local-PVE logo (click it to return to the dashboard), your user name and role, the light/dark switch, the notification bell and **Logout**. Messages from the app ("Snapshot created", "Permissions saved for sam") appear as one line in the middle of the navbar; click it to open the history.
- **Sidebar (left):**
  - **Dashboard**.
  - **VM Management** (with Proxmox, for admins and operators allowed to create VMs): **Create VM**, **Deploy App**, **Create LXC Container** and **Create K8s Cluster**.
  - **Datacenter Management** and **PVE Management** (with Proxmox): drop-downs for the datacenter's storage, backup, ACME and permissions, and the node's firewall, updates, network, storages, disks, Ceph and task history. See [Datacenter and PVE Management](PVE-Management.md).
  - **Navigate:** **User Management** and **Audit Log** (admins), **Agents**, [**Integrations**](Integrations.md), **Settings** and **Documentation** (everyone; Integrations needs a Proxmox session).
- **Main area:** the page you picked.

On a window narrower than about 1000 pixels the sidebar starts closed and opens over the page; **Esc**, a click outside it or picking a page closes it. On a phone-sized screen the navbar shows icons only and tables turn into stacked cards, so nothing scrolls sideways.

## Light and dark themes

Click the sun/moon button in the navbar to switch between light and dark. **Settings → Appearance** has a third choice, **System**, which follows your operating system (the default). The choice is kept in your browser.

![The dashboard in dark mode](images/dashboard-dark.png)

## Sessions and signing out

- Your Proxmox sign-in is renewed in the background while the app is open, so you aren't signed out in the middle of your work.
- After **30 minutes without any activity** (in any of your Local-PVE tabs) you're signed out, and the sign-in page says why.
- If your session ends for another reason (the server restarted, your password changed), the next action takes you to the sign-in page with "Your session expired".
- **Logout** signs you out on the server too.

## Where to go next

- [Dashboard](Dashboard.md): working with virtual machines.
- [Agents](Agents.md): managing machines through the agent.
- [Users and roles](Users-and-Roles.md): who can do what.
