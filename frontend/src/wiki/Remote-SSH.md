# Remote SSH

Remote SSH opens a terminal to a running **Linux VM** in a window inside Local-PVE. The backend relays the SSH connection, so you need no SSH client on your computer and the VM doesn't have to be reachable from where you sit, only from the Local-PVE server.

![Connecting to a VM over SSH](images/ssh-connect.png)

**Contents**

- [Opening a terminal](#opening-a-terminal)
- [Credentials are never stored](#credentials-are-never-stored)
- [Working in the terminal window](#working-in-the-terminal-window)
- [When it doesn't connect](#when-it-doesnt-connect)
- [Windows VMs and agent machines](#windows-vms-and-agent-machines)

## Opening a terminal

1. On the [dashboard](Dashboard.md), open the **⋮** menu of a running Linux VM.
2. Choose **Remote SSH**. (Greyed out with "Start the VM first" or "Resume the VM first" when the VM isn't running.)
3. A terminal window opens with a sign-in form:
   - **Host:** one of the VM's IP addresses, as reported by its QEMU guest agent. **Port** is 22 unless the VM's SSH server uses another one.
   - **Username.**
   - **Sign in with:** **Password**, or **Private key** (paste it, or **Load from file…**, plus its **Passphrase** if it has one).
4. Click **Connect**.

The first time, the window shows the server's **host key fingerprint**. Compare it with the VM's key if you want to be sure you reached the right machine.

## Credentials are never stored

You type the credentials for each connection. They go once to the backend, which uses them to sign in, and are never saved or written to a log. Closing the window ends the session.

For safety, the relay only connects to the IP addresses the VM itself reports; it refuses any other address ("That address isn't one of this VM's IP addresses").

## Working in the terminal window

- **Move** the window by dragging its title bar (or focus the title bar and use the arrow keys). **Resize** it from the bottom-right corner (or Shift+arrow keys). The terminal adapts to the new size.
- **Maximise** fills the screen; **Minimise** sends it to a bar at the bottom of the page, from where you bring it back.
- **Several windows** can be open at once, to the same or different VMs.
- **Copy:** select text and use the copy button (or **Ctrl+Shift+C**). With nothing selected, the button copies the whole terminal.
- **Paste:** **Ctrl+V**, **Ctrl+Shift+V**, right-click in the terminal, or the **Paste** button. If the browser blocks clipboard access, it says so; press Ctrl+V in the terminal instead.
- **Close:** the window asks first while the session is still live. **Reconnect** appears when a session ended.

## When it doesn't connect

| Message | What to do |
|---|---|
| "The VM reports no IP address. Is the QEMU guest agent running?" | Install and start `qemu-guest-agent` in the VM and enable the **QEMU Guest Agent** option for the VM in Proxmox. |
| "Couldn't reach the VM over SSH. Is the SSH server running, and is the port open?" | Start the SSH server (`sudo systemctl enable --now ssh`), check the port and the VM's firewall. |
| "Authentication failed" for `root` | Most Linux servers refuse password sign-ins for root. Use a normal user, or a key for root. |
| "The SSH connection timed out." | A firewall between the server and the VM drops the traffic, or the VM is busy booting. |
| "Couldn't reach the backend's SSH relay…" | The backend isn't running or misses its SSH support; tell your administrator. |
| "Your session has expired. Sign in again." | Your Local-PVE session ended; sign in again. |

More in [Troubleshooting](Troubleshooting.md#remote-ssh).

## Windows VMs and agent machines

- For a **Windows** VM the **⋮** menu offers **Remote Desktop** instead (admins); see [Remote desktop](Remote-Desktop.md).
- A machine with the [agent](Agents.md) has a **Command shell** card that runs commands without SSH; see [Agent cards](Agent-Cards.md#command-shell).
