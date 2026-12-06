# Firewall

Local-PVE manages the **Proxmox VE firewall** at every level: each VM's own firewall (in the VM's expanded row) and, for admins, the datacenter, each node and the security groups (on the **Firewall** page). The rules are Proxmox's own; the app is a friendlier editor with safety checks.

**Contents**

- [How the Proxmox firewall works](#how-the-proxmox-firewall-works)
- [The VM firewall card](#the-vm-firewall-card)
  - [Turning the VM firewall on or off](#turning-the-vm-firewall-on-or-off)
  - [Interfaces](#interfaces)
  - [Options](#options)
  - [Rules](#rules)
  - [Adding or editing a rule](#adding-or-editing-a-rule)
  - [When someone else changed the rules](#when-someone-else-changed-the-rules)
- [The Firewall page (admins)](#the-firewall-page-admins)
  - [Datacenter](#datacenter)
  - [Nodes](#nodes)
  - [Security groups](#security-groups)
  - [Permissions](#permissions)
- [Good practice](#good-practice)

## How the Proxmox firewall works

A VM's rules filter traffic only when **all four** of these are on:

1. the **datacenter** firewall,
2. the **node** firewall (on by default),
3. the **VM**'s firewall,
4. the firewall flag on the VM's **network card** (`firewall=1`).

Inside one level, rules are checked **from top to bottom** and the first rule that matches wins. Traffic that no rule matches gets the level's **policy**: by default inbound traffic is **dropped** and outbound traffic is **accepted**.

A **security group** is a named set of rules. A rule whose direction is "Security group" pulls the whole group into a VM, a node or the datacenter, so the same rules can be shared.

**Macros** are Proxmox's presets for common services (SSH, HTTPS, RDP, Ping…), so you don't have to know the ports.

## The VM firewall card

Open a VM's row on the dashboard. The **Firewall** card is full width.

![A VM's Firewall card](images/vm-firewall-card.png)

- The header shows **On** or **Off**, the **Firewall** switch, a reload button and **Add rule**.
- Notes above the options warn when something else stops the rules from working, for example "The Datacenter firewall is off, so no VM rules apply" or "No network interface has its firewall flag on".
- Only **admins** can change anything. Everyone else sees the card read only.

### Turning the VM firewall on or off

Use the **Firewall** switch in the card header.

- Turning it **off** asks first: all traffic to and from the VM is then allowed. The rules are kept and apply again when you turn it back on.
- Turning it **on** while the inbound policy drops traffic and there is **no rule that accepts inbound traffic** warns you that you may lock yourself out (for example out of SSH or RDP). Add an accept rule first, or choose **Turn on anyway**.

### Interfaces

**Interfaces** lists the VM's network cards with a switch for each card's firewall flag (`net0 firewall`). This changes only that flag; the card's MAC address, bridge, VLAN and other settings stay as they are.

### Options

| Option | Meaning |
|---|---|
| **Inbound policy** / **Outbound policy** | What happens to traffic no rule matches: ACCEPT, DROP (silently) or REJECT (with an error back). |
| **Inbound log** / **Outbound log** | Log level for that traffic (default: no logging). |
| **Advanced options** | **DHCP** (allow DHCP traffic), **NDP** (IPv6 neighbour discovery), **Router advertisement** (let the VM send IPv6 router advertisements), **MAC filter** (drop traffic from MAC addresses other than the card's), **IP filter** (drop traffic from addresses not in the `ipfilter-netX` IP set). |

Change the values, then click **Save options**. Choosing "default" for a switch removes the setting so Proxmox's default applies.

### Rules

The table shows each rule's position (**#**), an **On** switch, **Dir** (IN, OUT or GROUP), **Action**, **Service** (macro, or protocol and ports), **Source**, **Destination**, **Iface** and **Comment**. On a narrow card each rule becomes a small labelled block.

At the end of each row:

- **Edit** (pencil) opens the rule form.
- **Move up** / **Move down** change the order (remember: first match wins).
- **Delete** (bin) asks first.

The **On** switch enables or disables a rule without deleting it.

### Adding or editing a rule

Click **Add rule**. The form has:

| Field | Notes |
|---|---|
| **Direction** | In, Out or **Security group**. |
| **Action** | ACCEPT, DROP or REJECT. For a security group: the group. |
| **Macro** | A preset service (SSH, HTTPS, RDP…), or none to set protocol and ports yourself. |
| **Protocol** | tcp, udp, icmp… With icmp you can pick an **ICMP type**. |
| **Source** / **Destination** | An address (`192.0.2.10`), a network (`192.0.2.0/24`), an alias or an IP set (`+admins`). Empty means any. |
| **Source port** / **Destination port** | A port (`443`), a range (`8000:8100`) or a list (`80,443`). |
| **Interface** | Limit the rule to one network card (`net0`). |
| **Log level** | Log matching traffic. |
| **Comment** | Free text, shown in the table. |
| **Rule on** | Off keeps the rule but doesn't apply it. |

New rules go to the **top** of the list. Click **Save rule**.

**Example: allow SSH from the admin network only.** Direction **In**, Action **ACCEPT**, Macro **SSH**, Source `192.0.2.0/24`, Comment `Admins`. With the default inbound policy DROP, SSH from anywhere else is then blocked.

### When someone else changed the rules

Every change is sent together with a fingerprint of what you last loaded. If someone changed the same firewall in the meantime (in another tab, in Proxmox, or another admin), Proxmox refuses the change instead of overwriting theirs, and the card reloads so you can try again on the current rules.

## The Firewall page (admins)

**Firewall** under **PVE Management** in the sidebar manages the levels above the VMs. Everyone with a Proxmox session can open it; only admins can change it. It has a tab for the **Datacenter**, one for **Security groups** and one for **each node**.

![The Firewall page, Datacenter tab](images/firewall-admin.png)

### Datacenter

- The **Firewall** switch turns the whole Proxmox firewall on or off.
  - Turning it **on** asks first and explains the risk: with the default inbound policy DROP only the Proxmox web interface (port 8006) and SSH (port 22) stay reachable from the local network. Make sure you have the accept rules you need.
  - Turning it **off** asks first: no node or VM firewall filters anything while it is off. Rules and settings are kept.
- **Options:** **Inbound policy**, **Outbound policy** ("For traffic to the nodes that no rule matches") and **ebtables** (bridge-level filtering). Choosing a policy other than ACCEPT while the firewall is on asks for confirmation. Click **Save options**.
- **Rules:** the datacenter-wide rules, edited like VM rules. They apply to all nodes.

### Nodes

Each node's tab has its own **Firewall** switch (turning a node off asks first: its host rules stop applying, and so do the firewalls of the VMs on it), node options (**NDP**, **SMURF filter** and log, **TCP flags filter** and log, logging) and the node's rules. Rules on a node can name a host interface such as `vmbr0`.

### Security groups

The **Security groups** tab lists the groups ("Named rule sets"). **New group** creates one with a name and a comment; select a group to edit its rules. Use a group in a VM, node or datacenter with a rule whose direction is **Security group**.

To delete a group, delete its rules first (Proxmox only deletes an empty group), then **Delete group**. Rules elsewhere that use the group stop doing anything.

### Permissions

The datacenter and node firewall need the Proxmox privileges **Sys.Audit** (to read) and **Sys.Modify** (to change). An account without them gets a short explanation instead of the settings, and on the VM card the datacenter and node state show as "unknown".

## Good practice

- Add the accept rules you need (SSH, RDP, your application) **before** you turn a firewall on or switch the inbound policy to DROP.
- Put specific rules above general ones; the first match wins.
- Use comments: they show in the table and help the next person.
- Use security groups for rule sets you need on many VMs ("webservers", "monitoring").
- Every firewall change is recorded in the [audit log](Audit-Log.md).
