# Users and roles

People sign in to Local-PVE with their own **Proxmox user**, so Proxmox itself enforces what each of them may do. Admins manage these users on the **User Management** page, together with **local agent accounts** (for agent management only) and the list of users who may sign in while Proxmox is down.

**User Management** is in the sidebar for admins, in every login mode.

![User Management](images/users.png)

**Contents**

- [Roles](#roles)
- [First-time setup](#first-time-setup)
- [Managing Proxmox users](#managing-proxmox-users)
  - [Add a user](#add-a-user)
  - [Change a user](#change-a-user)
  - [Users in other realms](#users-in-other-realms)
  - [Older app accounts](#older-app-accounts)
- [Local agent accounts](#local-agent-accounts)
- [Sign-in during a Proxmox outage](#sign-in-during-a-proxmox-outage)
- [Signing in as root](#signing-in-as-root)
- [Good practice](#good-practice)

## Roles

| Role | In Proxmox | In Local-PVE |
|---|---|---|
| **Admin** | Administrator on the whole datacenter (group `lpve-admin`) | Everything: users, firewalls, settings, the audit log, every agent action, remote desktop, the console's power menu |
| **Operator** | The `LocalPVEOperator` role (group `lpve-operator`): create, configure, start, stop and snapshot VMs, use storage and networks | The dashboard, VM actions, Create VM, consoles, Remote SSH. Agents: can see them and their details, but agent actions need an admin. |
| **Viewer** | `PVEAuditor`, read only (group `lpve-viewer`) | Sees the dashboard and agents; Proxmox refuses changes |

Your role is worked out at sign-in from your rights in Proxmox: Administrator-level rights make you an admin, the right to power VMs on and off makes you an operator, anything else a viewer. So a Proxmox administrator such as `root@pam` is an admin in Local-PVE too.

Every page except the dashboard and Documentation is for admins only. The documentation is open to everyone.

## First-time setup

The roles rely on three Proxmox groups and one custom role. To create them:

1. Sign in as a Proxmox administrator, for example `root`.
2. Open **User Management**. A banner says the Proxmox groups and permissions aren't set up yet.
3. Click **Set up now**. Local-PVE creates `lpve-admin`, `lpve-operator`, `lpve-viewer`, the `LocalPVEOperator` role and the permissions on `/`.

They are also created automatically before the first user is added.

## Managing Proxmox users

The **Proxmox users** table lists the users of the app's default realm (usually `pve`) with their role, status (**Active** or **Disabled**), comment and last sign-in. Your own row is marked **you**.

### Add a user

1. Click **Add User**.
2. **User name:** letters, digits, `.`, `_` or `-`, starting with a letter or digit; no spaces or `@`. They sign in with exactly this name (`sam`, not `sam@pve`).
3. **Password** (at least 8 characters) and **Confirm password**.
4. **Role.**
5. Click **Create**.

The user is created in Proxmox and added to the group for the role.

### Change a user

The buttons at the end of each row:

- **Edit** (pencil): change the **role** or the **comment**.
- **Change password** (key): enter the new password twice, and **your own** password to confirm (Proxmox asks for it before changing another user's password).
- **Disable** / **Enable**: a disabled user can't sign in. Sessions they already have keep working until their Proxmox ticket expires (at most 2 hours).
- **Delete user** (bin): removes the Proxmox user. This can't be undone; disable the account instead to keep it.

You can't change your own role, disable yourself or delete yourself.

### Users in other realms

Users of other realms (for example `root@pam` or an LDAP realm) can sign in with `name@realm` and get their role from their Proxmox rights in the same way. They aren't listed here; manage them in Proxmox.

### Older app accounts

Installations that started with an older version may have app-only accounts. They're listed under **Older app accounts** until you move them: click the move button, choose a password and the account becomes a Proxmox user (a name with spaces becomes `worker-1`), and the old account is switched off.

## Local agent accounts

Local agent accounts are app accounts for **agent management only**. They don't exist in Proxmox, have no Proxmox access, and work **with or without Proxmox**. Use them for helpdesk staff who only manage agent machines, or as a way in while Proxmox is down.

- **Add local account:** a user name (not the name of a Proxmox user: a Proxmox sign-in is tried first), a password and a role:
  - **Admin:** runs agent actions, changes agent settings and manages local accounts;
  - **Operator:** sees agents and their details; agent actions need an admin;
  - **Viewer:** sees agents and their details, read only.
- Change the role, set a new password, disable or delete an account with the row's buttons. Disabling or deleting signs the person out at once.

A local account always signs in in Agent management mode.

## Sign-in during a Proxmox outage

When Proxmox can't be reached, Proxmox users can still sign in **for agents only**, with their last role, if they signed in successfully here within the last 30 days. Only a salted hash of the password is kept, never the password itself. A password, role or status change in Proxmox makes the app forget it.

The **Sign-in during a Proxmox outage** table lists these users with their last role, last Proxmox sign-in and the date they **work offline until**. The bin button forgets a user: they can't sign in during an outage until they sign in once more while Proxmox is up, and their agents-only sessions end.

Your administrator can change the 30 days, or turn the feature off on the server. The table then says so.

## Signing in as root

A bare `root` signs in as `root@pam` (the Linux root user of the Proxmox host). For that reason `root` can't be used as a name for a new user.

## Good practice

- Give each person their own account; don't share passwords.
- Use the **operator** role for day-to-day VM work, **admin** only for those who manage users, firewalls and agents.
- Disable accounts you no longer need instead of deleting them, so their history in the audit log stays clear.
- Every change on this page is recorded in the [audit log](Audit-Log.md).
