# Getting started

This page covers signing in, the three login modes, the layout of the app, and how sessions, themes and notifications work. If Local-PVE isn't installed yet, start with [Installation](Installation.md).

**Contents**

- [Signing in](#signing-in)
  - [The very first sign-in](#the-very-first-sign-in)
  - [When Proxmox is unreachable](#when-proxmox-is-unreachable)
- [Login modes](#login-modes)
- [The screen](#the-screen)
- [Light and dark themes](#light-and-dark-themes)
- [Sessions and signing out](#sessions-and-signing-out)
- [Where to go next](#where-to-go-next)

## Signing in

Open the address your administrator gave you (for example `http://lpve.example.lan/`). The sign-in page asks for three things:

![The sign-in page](images/login.png)

1. **User name.** Just your name, such as `dana` or `root`. Local-PVE turns it into a Proxmox user for you:
   - a plain name means a user in the app's default realm (usually `pve`), so `dana` signs in as `dana@pve`;
   - `root` on its own means `root@pam`;
   - a name with a realm (`dana@ldap`) is used as typed.
2. **Password.** Your Proxmox password (or the password of a [local agent account](Users-and-Roles.md#local-agent-accounts)). The eye button shows what you typed.
3. **Sign in for.** The [login mode](#login-modes) for this session.

Click **Sign in**. If something is wrong, the reason appears in a box above the button; a field you left empty is marked when you leave it.

Your role (admin, operator or viewer) comes from your rights in Proxmox, not from a setting in the app. See [Users and roles](Users-and-Roles.md).

### The very first sign-in

On a new installation sign in with a Proxmox administrator, for example `root` and the Proxmox root password. Then open **User Management**, click **Set up now** and add the people who will use the app. See [Users and roles](Users-and-Roles.md#first-time-setup).

### When Proxmox is unreachable

If the backend can't reach Proxmox, the sign-in page says **Proxmox is unreachable — agents only**. You can still sign in, for the agents only, with:

- a **local agent account** (an app account that never needs Proxmox), or
- your **Proxmox user name and the last password that worked**, if you signed in successfully within the last 30 days (your administrator can change or turn off that period).

These sessions always open in Agent management mode. The navbar shows a note, and when Proxmox answers again it says **Proxmox is back — sign in again for PVE**. Details: [Sign-in during a Proxmox outage](Users-and-Roles.md#sign-in-during-a-proxmox-outage).

## Login modes

| Mode | Shows | Who |
|---|---|---|
| **PVE management** | Virtual machines, the VM firewall, the Firewall and Integrations pages, Create VM | Everyone |
| **Agent management** | The agents only. The app doesn't load any Proxmox data in this mode. | Everyone |
| **Admin** | Everything, and the dashboard can show VMs and agents together (**All**) | Admin role only |

Pages that belong to the other mode are hidden in the sidebar. User Management, Audit Log, Settings and Documentation are shown in every mode (the first three to admins only).

To change mode without signing out, use the **mode menu** in the navbar (it shows the current mode, for example **Admin**). The switch is recorded in the [audit log](Audit-Log.md). The app remembers the last mode you used for each user name and preselects it at the next sign-in.

Choosing **Admin** with an account that isn't an administrator is refused with "Admin mode needs an administrator account".

## The screen

![The dashboard in light mode](images/dashboard-vms.png)

- **Navbar (top):** the sidebar button, the Local-PVE logo (click it to return to the dashboard), the mode menu, your user name, the light/dark switch, the notification bell and **Logout**. Messages from the app ("Snapshot created", "Switched to Admin") appear as one line in the middle of the navbar; click it to open the history.
- **Sidebar (left):**
  - **Dashboard**.
  - **VM Management** (PVE and Admin modes, not for viewers): **Create VM**, **Deploy App**, **Create LXC Container** (coming soon) and **Create K8s Cluster**.
  - **Navigate:** **User Management**, **Audit Log**, **Firewall**, **Agents**, **Integrations**, **Settings** (admins) and **Documentation** (everyone).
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
