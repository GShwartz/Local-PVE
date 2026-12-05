# Settings

**Settings** (sidebar) holds the app's own preferences, the database settings and the defaults for agents, one tab each:

| Tab | What's in it |
|---|---|
| **General** | [Appearance](#appearance), [Dashboard](#dashboard), [About](#about) |
| **Proxmox** | [Proxmox Connection](#proxmox-connection), [Infrastructure](#infrastructure), [Save and Export](#saving-and-exporting) |
| **Agents** | [Defaults for the agents' actions](#agents) |
| **Database** | [The database and its history](#database) (admins only) |

Everyone can open it: **Appearance** is yours to change; the rest is read only for operators and viewers. A session without Proxmox has no **Proxmox** tab and no **Dashboard** section.

Settings opens on the tab you used last (remembered in this browser). Switching tabs keeps unsaved edits in the other tabs. With the keyboard, the arrow keys (and Home/End) move between tabs and Enter or Space opens one. Your browser's **Find in page** also searches the hidden tabs and opens the one with the match.

![Settings](images/settings.png)

**Contents**

- [Appearance](#appearance)
- [Proxmox Connection](#proxmox-connection)
- [Dashboard](#dashboard)
- [Infrastructure](#infrastructure)
- [About](#about)
- [Saving and exporting](#saving-and-exporting)
- [Database](#database)
  - [The database now](#the-database-now)
  - [Expected size](#expected-size)
  - [Backend connection pool](#backend-connection-pool)
  - [History](#history)
  - [PostgreSQL server settings](#postgresql-server-settings)
- [Agents](#agents)
  - [Per-agent overrides](#per-agent-overrides)
  - [Tray icon updates](#tray-icon-updates)
  - [Global screenshot watcher](#global-screenshot-watcher)

## Appearance

**Theme:** **Light**, **Dark** or **System** (follows your operating system, the default). The sun/moon button in the top bar switches between light and dark as well. The choice is stored in this browser only.

## Proxmox Connection

![Settings → Proxmox](images/settings-proxmox.png)

**Proxmox Host**, **Proxmox Port** (8006 by default) and **Verify SSL Certificate** (off for a self-signed certificate) show which Proxmox server the app talks to.

These fields are saved in your browser only. The server the backend actually uses is set by your administrator in the backend's configuration; see [Installation](Installation.md).

## Dashboard

**VM Refresh Interval:** how often the VM table asks Proxmox for fresh status, in milliseconds (2000 = every 2 seconds). Saved in this browser.

## Infrastructure

Lists of **PVE Nodes** (**Add PVE Node**) and **Datastores** (**Add Datastore**) for your reference. They are kept in this browser only and don't change anything in Proxmox.

## About

The app's version.

## Saving and exporting

At the top of the **Proxmox** tab:

- **Save Changes** stores the Proxmox host and port in this browser ("Saved" confirms it).
- **Export Settings** downloads them, with the node and datastore lists, as a JSON file, for example to keep a copy or set up another browser the same way.

The **Database** and **Agents** tabs have their own save buttons and are stored on the server, for everyone.

## Database

![Settings → Database](images/settings-database.png)

The Local-PVE database keeps the app's users, sessions, VM notes, agent records and the audit log. This section shows how it's doing, estimates what it will need, and sets the backend's connection pool and how long history is kept.

### The database now

PostgreSQL version, database size, agents enrolled, audit log entries, server connections, the backend's pool, and the size of each table.

### Expected size

Fill in what you expect:

| Field | Example |
|---|---|
| Virtual machines | 40 |
| Agents | 120 |
| People using the app at once | 5 |
| Database machine RAM (GB) | 4 |
| Database machine CPU cores | 2 |
| The database is on SSD storage | on |

The **Estimate** updates as you type: audit entries a day, growth a month, the size after one year (and after three years, or where it stops growing when history is limited), and the database machine it suggests (RAM, CPU cores, disk). Warnings point out a machine that is too small. **How this is estimated** lists the assumptions; once the audit log has a couple of hundred entries, its real average entry size replaces the assumed one.

### Backend connection pool

| Field | Means |
|---|---|
| **Pool size** | Connections the backend keeps open. |
| **Extra connections at peaks** | Opened when the pool is busy, closed afterwards. |
| **Wait for a free connection** (s) | Then the request fails. |
| **Replace connections after** (s) | Connections are renewed after this time. |

**Use recommended pool** fills in the estimate's values. The pool **applies when the backend starts next**: ask your administrator to restart it after saving. (Values set in the backend's environment take precedence over these.)

### History

| Field | Default | Means |
|---|---|---|
| **Keep the audit log for** (days) | 0 = keep forever | Older audit entries are deleted. If you set a limit, it is at least 30 days. |
| **Keep ended sign-ins for** (days) | 7 | Sign-in records that ended longer ago are deleted. They hold nothing useful once ended. |

**Use recommended history** fills in the estimate's values. Old rows are removed a few minutes after the backend starts and then every 6 hours, with the **saved** values. **Clean up now** runs it at once (asks first, and needs saved changes); the line above it shows the last clean-up, who ran it and what it removed. Each clean-up is recorded in the [audit log](Audit-Log.md).

### PostgreSQL server settings

A table of the PostgreSQL settings that matter (memory, connections, …) with their current value, the recommended one, when a change takes effect (reload or restart) and why. Below it, ready-to-copy commands:

- **On the database machine (PostgreSQL installed directly):** `ALTER SYSTEM` statements for `psql`;
- **Docker Compose (the postgres service):** the `command:` lines for the compose file.

The app doesn't change PostgreSQL itself; give these to whoever runs the database.

**Save database settings** stores the section on the server; **Revert** drops unsaved edits. "Last saved … by …" shows the last change.

## Agents

![Settings → Agents](images/settings-agents.png)

Defaults for the agents' actions, and whether users may update an agent from its tray icon. An action sent without a value uses these, and the [agent cards](Agent-Cards.md) start with them; a value typed in a card always wins.

**Settings for:** choose **All agents (global defaults)** or one agent ("· has overrides" marks agents with their own values). Macs use the Linux fields.

| Group | Settings |
|---|---|
| **Command shell** | Windows shell (PowerShell or cmd), Linux shell (bash or sh), time limit |
| **Run a script** | Windows interpreter (PowerShell, Batch, Python), Linux interpreter (bash, sh, Python), time limit |
| **Popup message** | Title, buttons (OK or Yes / No), auto-close after (0 = wait for the user) |
| **Files** | Windows and Linux start folders (Macs start in `/Users`); whether uploads replace an existing file |
| **Power** | Reboot delay |
| **Screenshot** | Monitor (primary, all, or monitor 2–4) |
| **Network scan** | Look up host names (slower) |
| **Applications** | Run programs on the user's desktop (off = hidden, as SYSTEM) |
| **Remote Desktop** | Also allow the signed-in user when enabling Remote Desktop |
| **Tray icon updates** | Users may update the agent from the tray icon (**off** by default) |
| **Screenshot watcher** (Windows) | See below |

### Per-agent overrides

With one agent picked, every field shows **Inherit (…)** with the global value. Set a field to override it for that machine only; it's marked **Overridden**. **Inherit everything** drops all of that agent's overrides. For the global defaults, **Built-in defaults** restores the factory values.

### Tray icon updates

Off by default, because anyone signed in to the machine could start an update from the tray. When on, a user who sees "Update available" in the tray menu can install the server's newer agent. Each tray update, failure and refusal is recorded in the audit log. The setting reaches online agents as soon as you save. See [The Windows tray icon](Agents.md#the-windows-tray-icon).

### Global screenshot watcher

In the global defaults, **Give agents without their own watcher this one** sets a [screenshot watcher](Agent-Cards.md#screenshot-watcher) for every Windows agent that has none of its own: **Take screenshots on idle**, **Idle thresholds** (seconds, comma-separated, e.g. 30, 60, 120), **After activity, wait**, **Minimum gap between shots** and the **Save folder (on the machine)**. It's pushed to those agents now and whenever they connect.

**Save agents settings** stores the section; **Discard changes** drops unsaved edits.
