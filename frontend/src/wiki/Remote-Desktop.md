# Remote desktop

Remote desktop shows a Windows machine's desktop in a browser tab and lets you work on it with your keyboard and mouse, using Windows' own Remote Desktop (RDP). There is no app to install on your computer and nothing extra on the Windows machine.

**Admins only.** Every connection is recorded in the [audit log](Audit-Log.md).

![Signing in to a remote desktop](images/remote-desktop-connect.png)

**Contents**

- [Two ways to reach a machine](#two-ways-to-reach-a-machine)
- [Requirements](#requirements)
- [Opening a remote desktop](#opening-a-remote-desktop)
- [Signing in](#signing-in)
- [The toolbar](#the-toolbar)
- [When the viewer refuses or stops](#when-the-viewer-refuses-or-stops)
- [One viewer per machine](#one-viewer-per-machine)
- [Good to know](#good-to-know)

## Two ways to reach a machine

| | Through the agent | Directly (VMs without an agent) |
|---|---|---|
| For | Any Windows machine with the [agent](Agents.md) 2.6.0 or newer: VMs, physical PCs, machines behind NAT | Windows VMs on the Proxmox node, on the local network |
| How | The agent opens a tunnel from the machine to the server and connects it to Remote Desktop on the machine itself. No port needs to be open on the network. | The server connects to the VM's IP address (as reported by the QEMU guest agent) on port 3389. |
| Someone is using the machine | Refused only while someone is **actively** using it; a disconnected session is fine | Refused while **anyone** is signed in, or when it can't tell |

Local-PVE picks the path for you: the agent when the machine has one online, otherwise the direct path for a VM.

## Requirements

- **Windows Pro, Enterprise, Education or Server.** Windows **Home** can't host Remote Desktop at all; the viewer says so (for a VM, use the [console](Console.md)).
- **Remote Desktop enabled** on the machine. Through the agent, the viewer can turn it on for you (below).
- **An account that may sign in over Remote Desktop:** an administrator, or a member of "Remote Desktop Users", **with a password** (Windows refuses network sign-ins with an empty password). Microsoft accounts use their **password**, not the PIN.

## Opening a remote desktop

- From the **VM table**: **⋮ → Remote Desktop** on a running Windows VM. On a stopped or paused VM the same item opens the console instead.
- From the **Agents table**: **⋮ → Remote desktop…** on an online Windows agent ("Needs agent 2.6.0 on Windows Pro or later" when the agent is too old, "Agent offline" when it isn't connected).
- From the agent's **Windows RDP settings** card: **Open remote desktop**.

The viewer opens in a **new tab**. It first checks the machine, then shows one of the cards below.

## Signing in

When everything is ready, the viewer asks for:

- **User name**, such as `dana` or `Administrator`;
- **Domain** (optional), such as `EXAMPLE` for a domain account;
- **Password.**

Above the form you may see:

- "EXAMPLE\dana has a disconnected session; signing in as EXAMPLE\dana resumes it."
- **Certificate** with the start of its fingerprint, "trusted by" the admin who accepted it, or "First connection: the certificate will be remembered."

Click **Connect**. The status goes through "Creating session…", "Opening the tunnel…" and "Signing in…", and the desktop appears.

**Your credentials are never stored.** The sign-in to Windows happens inside your browser; the server only relays the encrypted connection and never receives your password in clear. The password field is cleared after every attempt (the user name stays for Reconnect).

## The toolbar

| Control | Does |
|---|---|
| Name and state dot | The machine and whether you're connected. |
| **Send Ctrl+Alt+Del** | Opens Windows' security screen (lock, sign out, Task Manager). Your own Ctrl+Alt+Del would go to your computer. |
| **Windows key** (⌘) | Presses the Windows key on the remote machine. |
| **Fit to window** / **Actual size (1:1)** | Scale the desktop to the window, or show it pixel for pixel (scroll to move around). |
| **Clipboard sync** | Text copy and paste between your computer and the remote desktop. It needs HTTPS (or `localhost`); over plain HTTP it is off and says "Clipboard sync needs HTTPS or localhost". |
| **Full screen** | Fills your screen; **Esc** leaves. |
| **Disconnect** | Ends the connection. The Windows session stays signed in, disconnected, and the next connect resumes it. |

UAC prompts, the lock screen and Ctrl+Alt+Del screens work like on a real PC: answer them in the viewer.

When the connection isn't encrypted end to end (the app runs over plain HTTP on another machine), a band above the toolbar warns: "This connection isn't encrypted: the screen and your keystrokes cross the network in clear text." Ask your administrator for HTTPS if you use remote desktop outside a trusted network.

## When the viewer refuses or stops

![Remote desktop refused while someone is working](images/remote-desktop-refused.png)

| Card or message | Meaning and what to do |
|---|---|
| **Someone is using …** ("… is active at the console", "… is connected over RDP from …") | Connecting would lock their screen or disconnect them. Try again when they're done (**Retry**). |
| **… is viewing this machine** with **Take over** | Another admin's Local-PVE viewer is connected. **Take over** disconnects their viewer (asks first and is recorded in the audit log). |
| **Remote Desktop is off on …** with **Enable Remote Desktop (local only)** | Turns on the Remote Desktop service without opening the firewall: only the agent's tunnel can reach it. Then the viewer checks again. |
| "Remote Desktop is on but not listening" | The Remote Desktop Services service isn't running on the machine. Start it or restart the machine, then **Retry**. |
| "Windows Home can't host Remote Desktop." | Use the console (VMs) or another tool. |
| "Update the agent to 2.6.0 or later to use Remote Desktop." | [Update the agent](Agents.md#updating-agents). |
| "The agent is offline." | Wait for it to reconnect, then **Retry**. |
| Direct path: someone is signed in, or it can't tell | Install the agent on the VM for the precise check, or use the console. |
| "Wrong user name or password, or this account may not sign in over Remote Desktop." | Check the password; add the account to Remote Desktop Users. |
| "This account isn't allowed to use Remote Desktop (add it to Remote Desktop Users)." | As it says, on the machine or with the agent's RDP card (**Also allow**). |
| **Certificate changed** dialog | The machine presents a different certificate than the one remembered. If you expect it (Windows renewed it, the machine was reinstalled), compare the fingerprints and choose **Trust new certificate**. If not, don't connect: something may be in between. |
| "The remote session ended" with **Reconnect** | Someone signed out, the machine restarted, or another client took the session. |

The viewer also ends the connection after **30 minutes without input**, when you close the tab, and when your Local-PVE session ends.

## One viewer per machine

Only one Local-PVE viewer can be connected to a machine at a time. A second admin sees who is viewing and can take over. Because Windows 10 and 11 allow only one interactive session, connecting as the same user resumes that user's session, and connecting as another user may sign the first one out; the checks above exist to avoid surprising someone who is working.

## Good to know

- The person at the machine isn't notified when you connect (except that their console session locks if it was theirs).
- Nothing is recorded except the audit entries (who connected, to what, when, and why it ended).
- Each machine's certificate is remembered the first time you connect and checked every time after.
