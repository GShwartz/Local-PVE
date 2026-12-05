# Audit log

The **Audit Log** (sidebar, admins only) records every action that changes something: VM operations, firewall changes, user changes, agent actions, remote sessions, sign-ins and settings. Use it to answer "who did what, and when?".

![The audit log](images/audit-log.png)

**Contents**

- [Reading the log](#reading-the-log)
- [Filtering](#filtering)
- [What is recorded](#what-is-recorded)
- [How long entries are kept](#how-long-entries-are-kept)

## Reading the log

The newest entries come first, 100 per page (**← Previous**, **Next →**).

| Column | Shows |
|---|---|
| **Time** | When it happened, in your browser's time zone. |
| **Action** | What happened, such as `vm_start` or `agent_action` (see the list below). |
| **Node** / **VM ID** | The Proxmox node and VM, when the action concerns one. |
| **User** | Who did it: the Local-PVE user name (or the Windows user, for tray updates). Entries recorded without a user show *anonymous*. |
| **Status** | **success** or **failure**. Failed sign-ins and refused actions are recorded too. |

Click a row (or its chevron) to see the **details**: the parameters of the action, the result, the agent and command, the reason for a failure, and so on. Passwords, keys and tokens are never recorded.

## Filtering

1. Type an **Action** (for example `vm_create`, or `agent_action`) and/or a **VM ID**.
2. Click **Apply**. **Clear** removes the filter.

**Refresh** loads the newest entries.

Examples:

- Everything that happened to VM 104: VM ID `104`.
- Every sign-in: action `login`.
- Every remote desktop session: action `desktop_open`, then `desktop_close` for when they ended.

## What is recorded

| Area | Actions |
|---|---|
| Sign-in | `login` (success or failure) |
| Permissions | `user_permissions_set`, `user_permissions_reset` (an operator's [permissions](Users-and-Roles.md#operator-permissions) saved or reset) |
| VMs | `vm_create`, `vm_clone`, `vm_delete`, `vm_config_update`, `vm_start`, `vm_stop`, `vm_shutdown`, `vm_reboot`, `vm_reset`, `vm_suspend`, `vm_resume` |
| Snapshots | `snapshot_create`, `snapshot_revert`, `snapshot_delete` |
| Disks and storage | `disk_add`, `disk_delete`, `disk_activate`, `disk_expand`, `disk_clone`, `storage_create` |
| Networking | `nic_update`, `nic_remove` |
| Firewall | `firewall_options`, `firewall_rule_add`, `firewall_rule_update`, `firewall_rule_move`, `firewall_rule_enable`, `firewall_rule_disable`, `firewall_rule_delete`, `firewall_nic`, `firewall_group_create`, `firewall_group_delete` |
| Proxmox users | `user_setup`, `user_create`, `user_update`, `user_password`, `user_delete` |
| Local accounts and offline sign-in | `local_account_create`, `local_account_update`, `local_account_password`, `local_account_delete`, `remembered_login_forget` |
| Agents | `agent_token_create`, `agent_token_revoke`, `agent_enroll`, `agent_action` (every action, with its parameters and result), `agent_action_cancel`, `agent_rename`, `agent_disable`, `agent_enable`, `agent_delete`, `agent_config`, `agent_tray_update` |
| Remote desktop | `desktop_open`, `desktop_close` (with the reason it ended), `desktop_takeover`, `desktop_cert_trust`, `desktop_pin_delete`, `desktop_enable_rdp` |
| Remote SSH | `ssh_open`, `ssh_close` |
| Settings | `db_settings`, `db_retention_cleanup`, `agent_settings`, `agent_settings_agent` |

## How long entries are kept

By default the audit log is kept **forever**. An admin can limit it (at least 30 days) in [Settings → Database](Settings.md#history). Recording never blocks an action: if the database can't store an entry, the action still goes ahead.
