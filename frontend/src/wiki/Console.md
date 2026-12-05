# Console

The console shows a VM's screen in a browser tab and lets you use its keyboard and mouse, as if you sat in front of it. It works for any VM, with or without an operating system or network, because it connects to the VM's virtual display through Proxmox (noVNC). LXC containers have the same console, opened from the [containers table](Containers.md#console).

![The console of a stopped VM](images/console-stopped.png)

**Contents**

- [Opening the console](#opening-the-console)
- [The toolbar](#the-toolbar)
- [A stopped VM](#a-stopped-vm)
- [Reboots and lost connections](#reboots-and-lost-connections)
- [Tips](#tips)

## Opening the console

Click the **Console** button (the `>_` icon) in the VM's row on the [dashboard](Dashboard.md#row-actions). The console opens in a **new tab**, so you can keep the dashboard and several consoles open side by side.

You need to be signed in to Local-PVE in the same browser. If the console tab says "Not logged in", sign in in another tab and reload the console tab.

## The toolbar

The bar at the top shows the VM's name, ID and node, and its state (**Connected**, **Connecting…**, **Stopped**…). On the right:

| Control | Does | Who |
|---|---|---|
| **Power** menu | **Start**, **Shut down**, **Reboot**, **Pause** / **Resume**, **Reset**, **Stop**. | Admins only |
| **Ctrl+Alt+Del** | Sends Ctrl+Alt+Del to the VM (your own keyboard's Ctrl+Alt+Del is caught by your computer). | Everyone |
| **Full screen** | Fills the screen with the console; **Esc** leaves full screen. | Everyone |

**Stop**, **Reset**, **Shut down** and **Pause** ask for confirmation first, with a short explanation of what they do. **Reset** is a hard reset (like the reset button on a PC); **Stop** cuts the power.

## A stopped VM

When the VM isn't running, the console shows a **VM is stopped** card instead of a black screen. Admins get a **Start VM** button there; others see "Its screen shows here once an admin starts it." The page checks the VM's state every few seconds and connects by itself as soon as the VM runs, so you can open the console first and watch the VM boot.

## Reboots and lost connections

When the VM reboots or resets, the console connection drops for a moment. The page reconnects on its own ("Reconnecting…"), a few times in a row. If the connection keeps dropping, it says "The console connection keeps dropping." Reload the tab to try again.

## Tips

- Click inside the screen before typing, so the keystrokes go to the VM.
- Copy and paste between your computer and the VM isn't available in the console. For a Linux VM, use [Remote SSH](Remote-SSH.md); for a Windows machine, [Remote desktop](Remote-Desktop.md) has clipboard sync.
- The console works even when the VM has no network, which makes it the tool for installing an operating system and for fixing a VM that doesn't boot.
