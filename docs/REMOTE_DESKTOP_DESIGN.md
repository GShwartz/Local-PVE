# Remote Desktop in the browser (RDP): design (proposal, not built)

Status: **design for review, 2026-12-05; revised 2026-12-05 after the user chose RDP in the browser.** Nothing here
is built. It answers the to-do "Add an in-house remote desktop feature that will remove dependency on the OS's rdp
app". It extends `docs/AGENTS_DESIGN.md` (the agent, its protocol §3, the old RDP plan §6) and follows the same rules:
admin-only, server-checked, audited. §14 lists the few decisions still open.

Notation: **[verified]** = checked in a primary source (§15) or in this repo; **[estimate]**; **[to verify]** = a
phase 0 check on the test VM.

## 0. Summary

- **What:** the browser speaks **real RDP** to the machine's own Remote Desktop service. No RDP app on the admin's
  PC, nothing new to install on the target, and Windows itself handles UAC prompts, the lock screen, sign-in and
  Ctrl+Alt+Del inside the RDP session.
- **Client (recommended): IronRDP's web client** (Rust compiled to WASM, npm `@devolutions/iron-remote-desktop` +
  `@devolutions/iron-remote-desktop-rdp`, MIT/Apache-2.0). The backend acts as its **RDCleanPath gateway**, written
  in Python inside the FastAPI process: it opens the TCP stream to the target, does the RDP TLS handshake, hands the
  server's certificate to the browser and relays the rest. **No Docker, no extra service**, which matters because the
  user's backend runs on bare Windows Python. Alternative (fallback): a `guacd` container (Apache Guacamole) — §5.
- **Transport:** nothing listens on the network. The agent (already dialling out over WebSocket) opens a **second,
  per-session WebSocket** to the backend and connects it to **127.0.0.1:<RDP port>** on its own machine. So it works
  behind NAT, needs no inbound port and doesn't even need the RDP firewall rule open. The agent refuses any other
  host or port.
- **VMs without an agent:** the backend connects straight to one of the VM's guest-agent IPv4s on 3389 (LAN only,
  same target restriction as the Remote SSH relay). No guest agent IP or port closed → the VM ⋮ item opens the
  Proxmox console instead.
- **What the person at the machine sees (consent: "Nothing"):** we send no notice. But on Windows 10/11 (one
  interactive session) **RDP itself is visible**: connecting as the signed-in user moves their session into RDP and
  their screen goes to the lock screen; connecting as another user disconnects them. The viewer says so before
  connecting (§4.4).
- **MVP:** Windows Pro/Enterprise/Server agents and Windows VMs; credentials typed per session (never stored);
  view + control; text clipboard; Ctrl+Alt+Del button; UAC, lock and sign-in screens working; one viewer per
  machine with an audited takeover; viewer in a new tab; admin-only; audit; certificate pinning on first use.
- **Dropped from the first version:** our own VNC server, the SYSTEM-in-session desktop helper, `SendSAS` and the
  `SoftwareSASGeneration` policy question, Pillow in the exe, the consent prompt/tray notice. RDP does that work.

## 1. The user's decisions (final, 2026-12-05)

| # | Topic | Decision |
|---|---|---|
| 1 | Approach | RDP in the browser (Guacamole or IronRDP relaying real RDP). Other approaches: §13 only |
| 2 | Consent | **Nothing**: no notice to the person at the machine (a per-agent notice can come later) |
| 3 | Secure screens | UAC prompts, lock screen, sign-in screen and Ctrl+Alt+Del work in the MVP |
| 4 | Who | Admins only (backend-enforced) |
| 5 | Viewer | New browser tab, like the Proxmox console page |
| 6 | VM ⋮ menu | Falls back to the Proxmox console when no agent is online (and no direct RDP path) |
| 7 | Recording | None; audit metadata only |
| 8 | Plain HTTP | Allowed on private addresses, with a visible warning |
| 9 | Sharing | One viewer per machine; a second admin may take over (audited) |
| 10 | Linux | Later (xrdp noted, §9); no Wayland |
| 11 | Codecs | Later |

## 2. Goals and non-goals

Goals: (1) control a Windows desktop from the browser with no RDP app; (2) reach agent machines anywhere the agent
reaches (NAT, other hypervisors, physical PCs) with no inbound port; (3) reach Windows VMs without an agent on the LAN;
(4) secure screens work; (5) the same trust model as other agent features.

Non-goals (MVP): Windows Home targets (they can't host RDP, §4.1), audio, printers, drive/USB redirection,
multi-monitor, session recording, shadowing a session without taking it over (§4.4), macOS, Wayland.

## 3. What exists today and what we reuse

| Piece | Where | Reuse |
|---|---|---|
| Console page in a new tab (`/?console=…`, lazy page, status polling, retry) | `frontend/src/Components/Console/ConsolePage.tsx`, `main.tsx` | Pattern for `DesktopPage` (`/?desktop=…`) |
| Binary WebSocket relay with server-side auth | `backend/main.py` `websocket_console` | Relay pattern |
| SSH relay: target limited to the VM's guest-agent IPv4s (4403), credentials typed per session, never logged | `backend/Modules/routes/ssh.py`, `services/pve_lookup.py` (`guest_ipv4s`) | Same rules for the direct VM path and for credentials |
| Agent socket, JSON request/result, capabilities in `hello`, events | `agent/lpve_agent/connection.py`, `routes/agents.py`, `services/agent_hub.py` | Control plane for the tunnel |
| `rdp.status` / `rdp.enable` / `rdp.disable` (Windows) | `agent/lpve_agent/actions/windows.py`, `Agents/cards/RdpCard.tsx` | Pre-flight checks and "Enable Remote Desktop" |
| Session discovery (`user_sessions()`, `console_user()`, `active_session_id()`) | `agent/lpve_agent/win_session.py` | "Who is signed in" before connecting |
| Caller resolution: Proxmox ticket or `LPVE:` app session → `{username, role, session}` | `services/pve_lookup.py` `resolve_caller` | Admin check for every route |
| ⋮ "Remote Desktop — coming soon" on Windows VM rows | `MoreActionsMenu.tsx` | Becomes the entry point |
| Agents settings (global + per agent) | `routes/agent_settings.py` (§14 of the agents doc) | Idle timeout, local-only enable (later options) |

## 4. Windows realities

### 4.1 Editions
- **Home cannot host RDP** at all [verified, Microsoft "allow access"]. Pro, Enterprise, Education and Server can.
  The agent reports the edition (`EditionID` from `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion`: `Core*` =
  Home) as `rdp.status.can_host`. **UI on Home:** the Remote Desktop button is disabled with "Windows Home can't host
  Remote Desktop. For a VM, use the console." The VM ⋮ item opens the Proxmox console.
- **Client editions (10/11) allow one interactive session at a time** (console or RDP) [verified, Microsoft Q&A:
  "only one active session"]. **Server** allows two admin RDP sessions besides the console without RDS licensing
  (RDS "administrative mode"; to verify on a Server VM in phase 2).

### 4.2 Turning RDP on
- `rdp.enable` exists: sets `fDenyTSConnections=0`, enables the "Remote Desktop" firewall group, and with
  `include_current_user` adds the signed-in user to "Remote Desktop Users" (administrators are allowed already).
- **Through the agent tunnel the firewall rule isn't needed**: the agent connects over loopback, which Windows
  Firewall doesn't filter [to verify]. So the MVP adds `rdp.enable {firewall: false}` ("local only": the service
  listens, but the LAN still can't reach 3389). Decision D2.
- Pre-flight (`rdp.status`, extended): `enabled`, `nla`, `port` (`PortNumber`, default 3389), `can_host`,
  `listening` (a 1 s TCP connect to `127.0.0.1:<port>`), `current_user`, `current_user_allowed`.

### 4.3 Credentials and NLA
- NLA (CredSSP) is on by default when Remote Desktop is enabled from Settings. With NLA the credentials are needed
  **before** the session exists, so the viewer asks for them: username (pre-filled with the signed-in user from
  `rdp.status`), domain (optional), password. **Typed per session, kept only in the tab's memory for that
  connection, never sent to our storage or logs** — the Remote SSH rule.
- With IronRDP, CredSSP runs **in the browser**: the password is used inside the WASM client to build NTLM/Kerberos
  messages; the backend never receives it in clear [verified: the RDCleanPath docs say "the client then performs
  CredSSP"; IronRDP uses the `sspi` crate]. The backend does see the NTLM challenge/response, which could be attacked
  offline by whoever controls the backend (the backend already runs `shell.run` as SYSTEM on every agent, so this
  adds no real power).
- Accounts need a password: Windows refuses network logons with a blank password by default. Microsoft accounts sign
  in with their **password**, not the PIN; a "passwordless" account must use its password once [to verify].

### 4.4 One session on client editions: what the person at the machine sees
With consent "Nothing" we add no notice, but Windows makes the connection visible:

| Situation (Windows 10/11) | What happens [to verify on the VM] | Viewer text before "Connect" |
|---|---|---|
| Nobody signed in | A new session starts in RDP. The physical screen stays at the sign-in screen | – |
| **Same user** as the one signed in at the console | Their session moves into RDP: the admin sees their open windows; the **physical screen shows the lock screen**. When the admin disconnects, the session stays signed in but disconnected; the person signs in at the console to get it back | "`<user>` is signed in at the console. Connecting as `<user>` takes over their session and locks their screen." |
| **Different user** while someone is signed in | Windows says "Another user is signed in. If you continue, they'll be disconnected", inside the RDP session (the admin answers it in the viewer). The console user is disconnected (not signed out). On some builds the console user gets a prompt with a ~30 s timeout that allows by default [to verify] | "`<user>` is signed in. Connecting as another user disconnects them (their apps keep running)." |
| Same user, signed in through another RDP connection | That connection is dropped and the session moves to us | "`<user>` is connected over RDP from elsewhere; that connection will drop." |
| Server editions | A separate session; the console user isn't affected (up to the admin-session limit) | – |

"Watch without disturbing" (shadowing) isn't possible with plain RDP: Windows' shadowing needs `mstsc /shadow` and
RPC, which neither IronRDP nor FreeRDP offers. That is the price of decision 1, and it is why the viewer warns.

### 4.5 Secure screens inside RDP
All of these are drawn by Windows inside the RDP session, so a plain RDP client gets them with no work from us
[verified in general RDP behaviour; each one is a phase 0 test]:
- **UAC prompts:** the secure desktop of the RDP session is sent like any other screen; the admin clicks Yes or types
  admin credentials.
- **Lock screen:** locking (from the Ctrl+Alt+Del screen or Start menu) shows the session's lock screen; unlocking
  means typing the password in the viewer.
- **Sign-in screen:** with NLA, the sign-in happens at connect (credentials in the viewer). To see the real Windows
  sign-in screen (to pick another user, or with NLA off), connect with CredSSP disabled
  (`enable_credssp: false`; only works if the target allows non-NLA, `UserAuthentication=0`). Signing out ends the
  RDP connection; the viewer shows "Signed out" with a Reconnect button.
- **Ctrl+Alt+Del:** the browser can't capture the real chord, so the toolbar has a button. IronRDP's web component
  has `ctrlAltDel()` [verified, `UserInteraction.ts`]; it sends the key sequence, which the RDP server turns into the
  secure attention sequence of that session (the same thing `mstsc` does for Ctrl+Alt+End [verified, MS
  `HotKeyCtrlAltDel`]). Guacamole: send the keysyms Ctrl, Alt, Delete [to verify].
- So the first version's **SYSTEM helper following the input desktop, `SendSAS` and the `SoftwareSASGeneration`
  policy (old Q6/Q7) are no longer needed.**

## 5. Client: IronRDP versus guacd

| | **A. IronRDP web client + our RDCleanPath gateway (recommended)** | B. guacd sidecar (Apache Guacamole) |
|---|---|---|
| Licence | MIT OR Apache-2.0 (IronRDP, both npm packages) [verified] | Apache-2.0 (guacd, FreeRDP inside) [verified]; npm `guacamole-common-js` is a **third-party repackaging** ("Apache Guacamole does not publish this library to npm") [verified] |
| Where RDP runs | In the browser (WASM): RDP state, codecs, CredSSP | In `guacd` (C, FreeRDP 2.x); the browser draws Guacamole drawing instructions |
| Server-side piece | ~400–600 lines of Python in the backend [estimate]: DER codec for one PDU, TLS over a memory BIO, byte relay | A Linux daemon: **Docker or a Linux host** (built from source on Linux; Apache ships `guacamole/guacd` images; no Windows build) + a Guacamole-protocol tunnel in Python (handshake `select/args/size/connect/ready` [verified], then relay) |
| Fit with today's dev setup (backend on bare Windows Python, no Docker on this PC) | Fits: one process, nothing to install | Needs Docker Desktop/WSL here, or guacd on another Linux box (then guacd must reach a per-session TCP listener on the backend over the LAN) |
| How it reaches the agent tunnel | The gateway writes the RDP stream straight into the tunnel WebSocket | guacd needs a TCP host:port → the backend opens a **per-session local listener** (`127.0.0.1:<ephemeral>`, or the Docker host address) and pipes it into the tunnel; one-shot, token-checked |
| Credentials | Typed in the browser, used by CredSSP in WASM; the backend never sees them in clear | Typed in the browser, sent to the backend, passed to guacd in `connect` (in clear in our process) |
| TLS to the target | Done by our gateway (Python `ssl`), so **we** pin the certificate | Done by guacd: `ignore-cert`, `cert-tofu`, `cert-fingerprints` [verified] |
| Ctrl+Alt+Del, clipboard, resize | `ctrlAltDel()`, clipboard (text and files), `resize()` [verified] | Keysyms; clipboard through `clipboard` streams; `resize-method` [verified] |
| Recording (not wanted now) | Not built in | Built in (`recording-path`) |
| Browser cost | WASM bundle ~5.9 MB unpacked [verified, npm] (lazy-loaded, only in the desktop tab) | `guacamole-common-js` small; rendering work in guacd |
| Maturity | 0.x packages (0.12.0 / 0.8.0, 2026-11-23) [verified]; used by Devolutions, Cloudflare and NetBird browser RDP [verified]; APIs still move | Mature (1.6.0, 2025-06-22) [verified]; FreeRDP well known |
| Integration risks | WASM loading under Vite 4 [to verify]; the web component is a custom element in React 18 (props via ref); our gateway must match the RDCleanPath version | Docker in the deployment; guacd ↔ backend networking; a third-party npm package |

**Recommendation: A (IronRDP).** It needs no new runtime on the user's Windows backend, keeps the whole data path in
one process we already run, keeps passwords out of the backend, and puts certificate checking in our hands. Its risks
(young library, WASM loading) are front-loaded into the phase 0 spike. **Fallback: B**, if the spike fails (e.g. the
web client can't complete NLA against Windows 11 through our gateway). B is the safer choice if a Docker deployment
becomes the norm or if recording is ever wanted. The agent tunnel (§6.2) is the same for both.

## 6. Architecture

### 6.1 Overview
```
 Browser tab /?desktop=<agentId>            Backend (FastAPI, one process)                 Target (Windows Pro/Server)
 ┌─────────────────────────────┐  REST    ┌───────────────────────────────┐ agent socket  ┌──────────────────────────────┐
 │ DesktopPage                 │─────────▶│ routes/desktop.py             │──────────────▶│ lpve-agent service           │
 │  pre-flight, credentials,   │          │  sessions, tokens, audit,     │ rdp.tunnel    │  (no helper process)         │
 │  toolbar (C-A-D, clipboard, │          │  cert pins                    │ (JSON, §3)    │                              │
 │  scale, full screen)        │  WS bin  │ services/rdp_gateway.py       │  WS bin       │  tunnel: WS ⇄ TCP            │
 │  <iron-remote-desktop> WASM │◀════════▶│  RDCleanPath + TLS to target  │◀═════════════▶│  127.0.0.1:<RDP port> only   │
 │  /ws/desktop/{sid}          │ plain RDP│  (RDP TLS ends here)          │ RDP TLS bytes │        │                     │
 └─────────────────────────────┘ PDUs     └───────────────────────────────┘ /ws/agent/    │  Remote Desktop Services     │
                                                     │ direct path (no agent):  tunnel/{sid} └──────────────────────────────┘
                                                     └── TCP to a guest-agent IPv4 of the VM, port 3389 (LAN only)
```
Three legs: browser ↔ backend (RDP PDUs after TLS, inside the WebSocket), backend ↔ agent (**RDP's own TLS
bytes**, so this leg is encrypted end to end between backend and Windows even over plain `ws://`), agent ↔ RDP
service (loopback TCP).

### 6.2 Transport: the agent tunnel
- **Why a second WebSocket per session, not frames on the agent socket:** the agent socket carries JSON text
  frames ≤ 1 MB (§3.5) and other jobs; RDP is a continuous binary stream (screen updates of several Mbit/s
  [estimate]) that would need base64 (+33 %) and would delay other jobs. A dedicated binary socket gets its own flow
  control, its own close, and no change to the existing protocol.
- **Who runs it:** the **service itself** (asyncio task), no session helper: it only pipes bytes between a WebSocket
  and a loopback TCP socket.
- **Steps:**
  1. Backend → agent on the main socket: `request` `rdp.tunnel {session_id, token}` (§6.3).
  2. Agent reads `PortNumber` from `…\WinStations\RDP-Tcp` (default 3389), connects TCP to `127.0.0.1:<port>`
     (5 s timeout). Fails → result `ok:false`, code `unreachable` ("Remote Desktop isn't listening").
  3. Agent opens `WS <server>/ws/agent/tunnel/{session_id}` with `Authorization: Bearer <id>.<secret>` and
     `X-LPVE-Tunnel: <token>`, `compression=None`, `max_size` 1 MiB. Same origin as its configured server only
     (the `agent.update` rule).
  4. Backend checks agent creds + token (single use, 30 s, bound to this agent and session) → pairs it with the
     session → agent replies `result ok:true {port, connected: true}`.
  5. Bytes flow as binary frames (≤ 64 KiB reads). Either side closing closes the other. Agent cap: 2 tunnels.
- **Close codes** on the tunnel socket: 1000 normal, 4401 bad creds/token, 4404 unknown or closed session,
  4408 token expired, 4409 session already has a tunnel.

### 6.3 Agent changes (agent 2.6.0, Windows)

| Action | Params | Result |
|---|---|---|
| `rdp.status` (W, extended) | – | adds `edition`, `can_host`, `listening`, `sessions: [{id, user, state: active\|disconnected, kind: console\|rdp, client: "127.0.0.1"\|ip\|null}]` |
| `rdp.enable` (W, extended) | `{ include_current_user?: true, firewall?: true }` | unchanged shape; `firewall:false` leaves the firewall group alone ("local only") |
| `rdp.tunnel` (W) | `{ session_id, token }` | `{ connected: true, port }`; errors `not_supported` (Home), `disabled` (RDP off), `unreachable`, `busy` (2 tunnels), `failed` |

- **No host or port parameter exists.** The agent always uses 127.0.0.1 and the registry port, so the tunnel can't
  forward anything else. `validate_action` on the backend rejects unknown params; the agent ignores them.
- `rdp.tunnel` is in `capabilities` only on Windows agents ≥ 2.6.0 whose edition can host; older agents simply
  don't offer the button. Its job is audited like every action (§3 of the agents doc) plus the desktop rows (§7).
- Events (§3.7): none needed for the MVP. Possible later: `rdp_session` (sign-in/out observed in the RDP session).
- Linux (later, §9): the same `rdp.tunnel` to xrdp's port.

### 6.4 Backend: the RDCleanPath gateway and sessions
New files: `Modules/routes/desktop.py` (REST + both WebSockets; included by the agents router like
`agent_settings.py`), `services/rdp_gateway.py` (RDCleanPath + TLS + relay), `services/desktop_sessions.py`
(in-memory sessions, single process like the hub), `services/desktop_pure.py` (DER encode/decode, validation, state
machine, token helpers; offline-testable).

**RDCleanPath, as the gateway does it** (PDU fields [verified, `ironrdp-rdcleanpath` `lib.rs`]: DER, EXPLICIT tags:
`version`[0], `error`[1], `destination`[2], `proxy_auth`[3], `server_auth`[4], `preconnection_blob`[5],
`x224_connection_pdu`[6], `server_cert_chain`[7], `server_addr`[9]):
1. Browser opens `WS /ws/desktop/{sid}` (no token in the URL) and sends the request PDU with `proxy_auth` = the
   single-use **connect token** and `x224_connection_pdu` = its X.224 Connection Request. No PDU within 5 s → close.
2. Gateway checks the token (constant time, single use, 30 s, bound to session + caller). `destination` is
   **ignored**: the target comes from the session (agent tunnel, or the VM IP chosen at creation).
3. Gateway opens the stream (agent tunnel §6.2, or direct TCP §6.5), sends the X.224 request, reads the X.224
   Connection Confirm.
4. TLS client handshake over the stream with `ssl.SSLContext.wrap_bio` (memory BIOs; works on a non-socket stream
   [verified, Python docs]); TLS ≥ 1.2; no CA check (RDP certificates are self-signed) — **pinning instead** (§7).
   `getpeercert(binary_form=True)` returns the leaf certificate even without verification [verified, Python docs].
5. Response PDU: `x224_connection_pdu` = the server's confirm, `server_cert_chain` = [leaf DER], `server_addr`.
   Errors map to the PDU's `error` (codes 103 unreachable, 105 TLS failed [verified]).
6. Relay: browser binary frames → TLS-encrypt → stream; stream → TLS-decrypt → browser. CredSSP then runs between
   browser and Windows through this relay.
- The version constant and error encoding are taken from the crate pinned with the npm package; a test vector
  captured in phase 0 guards against drift.

**Session state machine:** `created` → `connecting` (browser WS up, tunnel requested) → `live` (TLS done) →
`closed` with a reason: `viewer_closed`, `target_closed` (sign-out, RDP dropped), `taken_over`, `idle`,
`max_duration`, `agent_offline`, `revoked` (caller lost admin), `cert_mismatch`, `failed`.

**Routes** (UI-facing: ticket or `LPVE:` app session in the usual `ticket` param; **admin** unless noted):
- `GET /agents/{id}/desktop/preflight` → `{ can_host, rdp_enabled, nla, listening, port, sessions,
  current_user, in_use: {by, since} | null, cert: {sha256, first_seen} | null }` (runs `rdp.status`).
- `POST /agents/{id}/desktop` `{ rdp_user?, takeover?: false }` → `{ session_id, connect_token }`.
  400 without the capability or on Home; 409 offline; 409 `in_use` unless `takeover` (then the old session closes
  with `taken_over`, audited). `rdp_user` is only for the audit line (claimed, not checked).
- `POST /vm/{node}/qemu/{vmid}/desktop` `{ host?, rdp_user? }` → same, for the direct path (§6.5).
- `GET /desktop/{sid}` → `{ state, reason?, target, started_at, bytes_in, bytes_out, cert }` (creator or admin).
- `DELETE /desktop/{sid}` → closes.
- `POST /desktop/{sid}/trust-cert` → accept a changed certificate (admin, audited; §7).
- `GET /agents/{id}/desktop` → current session on that agent (viewer+ may read who is connected).
- WS `/ws/desktop/{sid}` (browser, token in the first PDU), WS `/ws/agent/tunnel/{sid}` (agent creds + tunnel token).

**Limits:** binary frames only, ≤ 1 MiB; bounded queue per direction and the relay stops reading one side while the
other's send is blocked (TCP back-pressure end to end); one session per agent / per VM; per-caller cap 3.

### 6.5 Direct path: VMs without an (online) agent
- `POST /vm/{node}/qemu/{vmid}/desktop`: the caller must be a **Proxmox-ticket** admin (`session: proxmox`; app
  sessions have no VM lookups). `host` must be one of the VM's guest-agent IPv4s (`guest_ipv4s`, link-local and
  loopback excluded; 4403 otherwise), default the first. A 1 s TCP probe to `host:3389` decides whether the ⋮ item
  offers it.
- The gateway connects TCP from the backend host. LAN only, needs the VM's RDP firewall rule open (`rdp.enable` can't
  help: no agent). Same certificate pinning, keyed by `vm:<node>/<vmid>`.
- The ⋮ "Remote Desktop" item on Windows VM rows:

| VM state | ⋮ "Remote Desktop" opens |
|---|---|
| Agent linked (`Agent.vm`) and online, edition can host | The desktop tab, agent path |
| Agent linked but Home edition | Proxmox console, hint "Windows Home can't host Remote Desktop" |
| No agent / agent offline, VM running, guest IP with 3389 open | The desktop tab, direct path |
| Otherwise | Proxmox console, hint "No agent and no RDP: opens the console" |

The Console button stays as it is: it is the tool for boot, BIOS, no network or a broken RDP.

### 6.6 Frontend
- **Entry points:** Agents table row action "Remote desktop" (Windows, online, admin, capability); a button in the
  existing `RdpCard` (renamed "Windows RDP settings" to avoid two things with one name); the VM ⋮ item (§6.5).
- **Tab:** `/?desktop=<agentId>&name=` or `/?desktop=vm&node=&vmid=&name=`, rendered lazily by `main.tsx` like
  `ConsolePage` (`src/Components/Desktop/DesktopPage.tsx`). The IronRDP packages load only in this tab.
- **Flow:** pre-flight card (edition, RDP on/off with an "Enable Remote Desktop (local only)" button, who is signed
  in + the §4.4 warning, in use by another admin + "Take over") → credentials form (username pre-filled, domain,
  password; `autocomplete="off"`; cleared from state once connected) → connecting (status lines) → the remote
  screen.
- **Toolbar:** status and byte rate, Ctrl+Alt+Del, clipboard (automatic with the Clipboard API on `localhost`/HTTPS;
  a text box otherwise), scale (fit / 1:1), full screen (Keyboard Lock to capture Win/Alt+Tab where the browser
  allows it [to verify]), disconnect. Resize-to-window is phase 2.
- **Messages:** one clear text per close reason; a **certificate changed** card (old/new SHA-256, "Trust new
  certificate" for admins); a warning band when the page is plain HTTP and not `localhost` ("Screen and keystrokes
  cross the network unencrypted").
- **Testing hook:** `#desktop-user`, `#desktop-password`, "Connect" button; Playwright mocks the backend with a
  `Proxy` on `window.WebSocket`, as for the console.

## 7. Security
- **Who:** admin only, checked on every route and WebSocket with `resolve_caller` (role from Proxmox for tickets,
  from the session for `LPVE:` tokens). App-session admins (agent-only or offline sign-in) may use the **agent** path
  (it's an agent feature, like `shell.run`); the direct VM path needs a Proxmox ticket. The caller is re-checked
  every 60 s (cache TTL), so a session ends within ~2 min of losing admin or signing out (`revoked`).
- **No arbitrary forwarding:** the agent's tunnel only reaches `127.0.0.1:<registry RDP port>`; the direct path only
  the VM's guest-agent IPv4s on 3389; the RDCleanPath `destination` field is ignored.
- **Tokens:** connect token (browser) and tunnel token (agent): 32 random bytes, stored as SHA-256 in memory, single
  use, 30 s, bound to session + caller / agent. The connect token travels **inside the first PDU** (`proxy_auth`), not
  in the URL, so the WebSocket doesn't add to audit item B1 (the REST calls still carry the ticket in the query, like
  every route).
- **Certificates (TOFU pinning):** RDP servers present a self-signed certificate. The gateway stores its SHA-256 per
  target (new table `rdp_cert_pins`: `target` pk (`agent:<id>` / `vm:<node>/<vmid>`), `sha256`, `first_seen`,
  `trusted_by`) on first use and shows it. A different certificate later → `cert_mismatch`, nothing sent, the admin
  may trust the new one (audited). Through the agent tunnel the target is already authenticated by the agent's
  secret, so pinning mainly protects the direct LAN path. (A new table, because `create_all` doesn't add columns to
  existing ones.)
- **Plain HTTP:** browser ↔ backend carries decrypted RDP (screen, keystrokes typed into the remote session). The
  NLA password is not in it (CredSSP encrypts it). Backend ↔ agent carries RDP's TLS bytes. Rule (decision 8):
  allowed when the page is on a private address, with the warning band; HTTPS (nginx in front) before any wider use.
- **Idle and limits:** close after 30 min with no browser → target bytes [estimate; RDP clients send frame
  acknowledgements, so the viewer also runs its own 30-min no-input timer and closes]; maximum 8 h; Windows' own RDP
  idle policies still apply.
- **Audit** (`audit_log`, acting user = caller): `desktop_open` (agent id/name or VM, target IP for direct, claimed
  RDP user, cert fingerprint), `desktop_close` (duration, bytes each way, reason), `desktop_takeover` (who replaced
  whom), `desktop_cert_trust`, `desktop_enable_rdp`. Plus the usual `rdp.tunnel` / `rdp.enable` action rows. **Never**
  passwords, screen contents, keystrokes or clipboard.
- **No notice to the person at the machine** (decision 2). The audit log is the record. §4.4 explains what Windows
  shows anyway.
- **Blast radius:** smaller than the first design: no new SYSTEM process in the user's session; the agent only pipes
  loopback bytes to the backend it already trusts, and the RDP login is still Windows' own.

## 8. Performance (estimates, to measure in phase 0/1)

| Metric (1920×1080, LAN, Windows 11 VM) | Target |
|---|---|
| Click "Connect" to first frame | ≤ 4 s (NLA + session start) |
| Input → visible change, median | ≤ 100 ms |
| Bandwidth, office work | 0.2–2 Mbit/s (RDP's own codecs) |
| Backend CPU per session (TLS + copy) | ≤ 5 % of a core |
| Agent CPU per session (byte copy) | ≤ 2 % |
| Agent exe growth | ~0 (no new dependency) |
| Browser download, first open | the WASM bundle (≈ 2–6 MB, cached afterwards) |

## 9. Phased plan

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Spike (1–3 days, throwaway, scratchpad)** | IronRDP web component in a scratch page under Vite 4 (WASM loading); a minimal Python RDCleanPath gateway on **port 8001** connecting **directly** to the test VM's 3389; NLA login; Ctrl+Alt+Del; UAC prompt; lock/unlock; §4.4 cases (same user, other user); loopback RDP accepted by Windows and not blocked by its firewall | **Go** if NLA login, UAC, lock and Ctrl+Alt+Del all work. Otherwise try guacd (B) on the DB VM or Docker, and return to the user |
| **1. MVP** | Agent 2.6.0 (`rdp.tunnel`, extended `rdp.status`/`rdp.enable`); backend gateway, sessions, tokens, pins, audit, routes; `DesktopPage` with pre-flight, credentials, toolbar; Agents row + RdpCard entry; VM ⋮ with direct path and console fallback; takeover | Test plan §10 passes; `check_desktop.py` + agent pytest green; `tsc` 0 |
| **2. Comfort** | Resize to the window (display control), file copy through the RDP clipboard, Keyboard Lock in full screen on HTTPS, Server editions (two admin sessions), per-agent "notify the user" option (the later idea of decision 2) | Server VM test; resize sweep |
| **3. Linux (xrdp)** | `rdp.tunnel` on Linux agents to xrdp (Apache-2.0) on loopback; installer hint "install xrdp". xrdp starts its own X session, not the user's screen. Wayland not supported | Debian VM with xrdp |
| Later | Codec tuning; recording (only if wanted; would favour guacd) | – |

## 10. Test plan
Rules: nothing state-changing on the dev workstation; live tests on the **Windows 11 test VM (10.0.0.110, `sandbox`;
it already has RDP on 3389, so it is a Pro-or-better edition — confirm `EditionID` first)** against a **throwaway
backend on port 8001** (never 8000; not 5173 either: the test frontend runs elsewhere, e.g. 5174, pointed at 8001).
8001 isn't open in this PC's firewall: reach it from the VM through an SSH reverse tunnel, as in earlier tests. Check
first that no parallel session uses the VM. Restore everything afterwards (RDP settings, Remote Desktop Users,
sessions signed out or reconnected, pins deleted). Credentials come from the handoff file and are never written into
logs or the doc.

**Offline:**
- `desktop_pure`: DER encode/decode of the PDU against vectors captured in phase 0 (and IronRDP's own test vectors),
  token single use/expiry, state machine, target validation.
- `.claude/scripts/check_desktop.py` (TestClient + fakes): non-admin 403, bad ticket 401, app-session admin allowed
  on the agent path and refused on the VM path, capability/Home/offline checks, in-use 409 and takeover, tunnel
  pairing (wrong agent, reused or late token → 4401/4408), `destination` ignored, relay both ways with a fake TLS
  server (a local `ssl` server with a self-signed cert), pin first use / mismatch / trust, idle and max-duration
  close, caller re-check closing a live session, audit rows without secrets.
- Agent pytest: `rdp.tunnel` refuses params it doesn't know, always dials 127.0.0.1 + registry port, cap of 2, close
  propagation both ways (fake WebSocket + local TCP server), edition detection.
- Playwright (mocked backend): pre-flight states (Home, RDP off, signed-in user warnings, in use), credentials form,
  close-reason texts, cert-changed card, VM ⋮ routing (agent / direct / console).

**Live on the VM (exe 2.6.0 as a service):**
1. RDP off → "Enable Remote Desktop (local only)" → listening on loopback; LAN 3389 still closed (probe from the PC).
2. Connect through the agent tunnel as the signed-in user: console session moves into RDP; type, click, scroll.
3. Connect as a second local user: the prompts of §4.4; note exactly what each side shows.
4. UAC: start an elevated program; approve it in the viewer; type in the elevated window.
5. Lock from the Ctrl+Alt+Del screen; unlock by typing the password.
6. Ctrl+Alt+Del button → security options screen; Task Manager opens.
7. Sign out → "Signed out" in the viewer; Reconnect → NLA sign-in again.
8. NLA off (registry, restored after) + CredSSP disabled in the client → the Windows sign-in screen in the viewer.
9. Clipboard text both ways (ASCII, Hebrew, emoji).
10. Takeover by a second admin; idle close; agent service restart mid-session (clean `agent_offline`).
11. Direct path: agent stopped, RDP firewall rule on → ⋮ opens the direct path; rule off → console fallback.
12. Certificate: first use pinned; regenerate the RDP certificate on the VM → `cert_mismatch` → trust → connects.
13. Audit rows in the throwaway store; no passwords in the backend or agent logs; measure §8.

## 11. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| IronRDP web client is 0.x; API or RDCleanPath version changes | Breakage on upgrade | Pin exact npm versions; DER test vectors; upgrade deliberately |
| WASM loading under Vite 4 (`npm run build` doesn't type-check either) | Blank viewer | Phase 0 first item; a `?url` import or a Vite WASM plugin; the viewer is lazy, so the rest of the app is unaffected |
| Our gateway's TLS/CredSSP interplay with a given Windows build (TLS 1.3, cipher choices) | Connect fails on some targets | Phase 0 on the VM; TLS settings as wide as safe; clear `tls_failed` error |
| Single-session client editions disturb the person at the machine | Surprise, lost focus, "my screen locked" | The §4.4 warning before connecting; audit; later per-agent notice |
| Home edition can't host | Feature unavailable on many home PCs | Clear UI text; console for VMs; out of scope by decision 1 |
| Loopback RDP refused or filtered on some setups [to verify] | Agent path fails | Phase 0 test; fallback: the agent dials the machine's own LAN address (still no inbound port from outside) |
| Plain HTTP on the LAN | Screen and keystrokes readable on the network | Warning band; HTTPS before wider use |
| One backend process holds the sessions | A restart drops them | Same as the agent hub; accepted for a lab app |
| guacd fallback needs Docker/Linux | Extra moving part | Only if phase 0 fails |

## 12. Files the build would touch (for scale)
- Agent: `actions/windows.py` (`rdp.status`/`rdp.enable` extensions, `rdp.tunnel`), new `tunnel.py`, capability
  list, tests. No new dependency.
- Backend: `routes/desktop.py`, `services/rdp_gateway.py`, `services/desktop_sessions.py`, `services/desktop_pure.py`,
  `db_models.py` (`rdp_cert_pins`), `agents_pure.py` (validate `rdp.*` params), check script.
- Frontend: `Desktop/DesktopPage.tsx` (+ pre-flight, credentials, toolbar), `main.tsx` (`?desktop=`),
  `MoreActionsMenu.tsx`, Agents table row, `RdpCard.tsx`, `package.json` (two IronRDP packages, exact versions).
- Docs: `AGENTS_DESIGN.md` (§3.3 rows, a new section), `SECURITY_AUDIT.md` §7, `CLAUDE.md`, `README.md`.

## 13. Considered and rejected
- **Own VNC (RFB) server in the agent + noVNC** (the first version's recommendation): fully ours and works on Home,
  but means writing capture, diff, JPEG encoding, input injection and a SYSTEM helper that follows the secure
  desktop in Python, with performance risk. Rejected by the user in favour of real RDP.
- **Bundled VNC server (UltraVNC/TightVNC) tunnelled:** GPL third-party binary to ship and patch; often flagged as a
  remote-admin tool.
- **WebRTC (aiortc + PyAV):** heavy (~30 MB, GPL x264 in PyAV's wheels), pays off only over the internet.
- **`.rdp` file download for `mstsc`** (old §6 plan): still needs the OS's RDP app, the thing this feature removes.
  Can stay as a small extra for people who prefer `mstsc`.

## 14. Decisions (answered by the user 2026-12-05)

**Answered:** D1 = (a) IronRDP + our gateway (guacd only as the phase 0 fallback). D2 = (a). **D3 = (c) refuse while
anyone is signed in at the machine** (not the recommended "warn and connect"): the viewer's pre-flight shows who is
signed in and does not connect; it connects only when no interactive session is active (or on a multi-session
Server SKU, where a new session disturbs no one — to confirm in phase 0). D4 = (a). D5 = (a). D6 = (a).

The options as they were put to the user:

**D1. Confirm the client.** (a) IronRDP web client + our Python RDCleanPath gateway (recommended: no Docker, one
process, passwords stay out of the backend, our own certificate pinning); (b) guacd in Docker (mature, built-in
recording, but needs Docker or a Linux host next to the Windows backend). *Recommended: (a), with (b) as the phase 0
fallback.*

**D2. When RDP is off on an agent machine.** (a) The viewer offers "Enable Remote Desktop (local only)": turns RDP on
without opening the firewall, audited (recommended: the tunnel doesn't need the LAN port); (b) use today's
`rdp.enable` (also opens 3389 to the network); (c) never change it from the viewer: the admin uses the RDP card.
*Recommended: (a).*

**D3. Someone else is signed in at the machine (Windows 10/11).** (a) Warn in the viewer (§4.4 texts) and let the
admin connect (recommended, matches "Nothing"); (b) only allow connecting as the signed-in user; (c) refuse while
anyone is signed in at the console. *Recommended: (a).*

**D4. Direct path for VMs without an agent.** (a) Allowed: backend → guest-agent IP:3389 on the LAN, admin with a
Proxmox ticket, pinned certificate (recommended); (b) agent path only; everything else opens the console.
*Recommended: (a).*

**D5. Certificate policy.** (a) Pin on first use, block on change until an admin trusts the new one (recommended);
(b) accept any certificate (simplest, no protection on the direct path). *Recommended: (a).*

**D6. App-session admins (`LPVE:` agent-only or offline sign-in).** (a) May use the agent path (recommended: it is an
agent feature and these sessions exist for running agents while Proxmox is away); (b) Proxmox-ticket admins only.
*Recommended: (a).*

## 15. References
- IronRDP (MIT OR Apache-2.0; web component `@devolutions/iron-remote-desktop`; NLA via CredSSP; RDCleanPath):
  https://github.com/Devolutions/IronRDP
- RDCleanPath PDU fields and errors: https://github.com/Devolutions/IronRDP/blob/master/crates/ironrdp-rdcleanpath/src/lib.rs,
  https://github.com/Devolutions/IronRDP/blob/master/crates/ironrdp-rdcleanpath/README.md ("the client then performs CredSSP")
- Web client `SessionBuilder` (`proxy_address`, `auth_token`, `enable_credssp`, clipboard):
  https://github.com/Devolutions/IronRDP/blob/master/crates/ironrdp-web/src/session.rs
- `UserInteraction` (`ctrlAltDel()`, `resize()`, clipboard):
  https://github.com/Devolutions/IronRDP/blob/master/web-client/iron-remote-desktop/src/interfaces/UserInteraction.ts
- Demo client needs a gateway speaking RDCleanPath ("a middleware service to unpack the WebSocket payload and forward it
  over a plain TCP transport"): https://github.com/Devolutions/IronRDP/blob/master/web-client/iron-svelte-client/README.md
- npm: https://registry.npmjs.org/@devolutions/iron-remote-desktop (0.12.0), https://registry.npmjs.org/@devolutions/iron-remote-desktop-rdp
  (0.8.0, ~5.9 MB unpacked), both 2026-11-23
- Devolutions Gateway (Apache-2.0/MIT; the reference RDCleanPath gateway, token-based): https://github.com/Devolutions/devolutions-gateway
- Others running IronRDP + their own RDCleanPath server: Cloudflare https://blog.cloudflare.com/browser-based-rdp/,
  NetBird https://docs.netbird.io/about-netbird/browser-client-architecture
- Apache Guacamole releases (1.6.0, 2025-06-22): https://guacamole.apache.org/releases/; RDP parameters (`security`,
  `ignore-cert`, `cert-tofu`, `cert-fingerprints`, `console`, `resize-method`): https://guacamole.apache.org/doc/gug/configuring-guacamole.html;
  protocol handshake: https://guacamole.apache.org/doc/gug/guacamole-protocol.html; native build (FreeRDP ≥ 2.0.0,
  Linux packages): https://guacamole.apache.org/doc/gug/guacamole-native.html; Ctrl+Alt+Del hotkey request:
  https://issues.apache.org/jira/browse/GUACAMOLE-113
- npm `guacamole-common-js` (third-party repackaging, Apache-2.0): https://registry.npmjs.org/guacamole-common-js
- Python `ssl` memory BIO and `getpeercert(binary_form=True)`: https://docs.python.org/3/library/ssl.html#memory-bio-support
- Windows Home can't host RDP: https://learn.microsoft.com/windows-server/remote/remote-desktop-services/clients/remote-desktop-allow-access
- One active session on client editions: https://learn.microsoft.com/en-us/answers/questions/518800/number-of-connections-to-this-computer-are-limited;
  "Another user is signed in…" prompt: https://learn.microsoft.com/en-us/answers/questions/1374499/remote-desktop-connection
- `mstsc` Ctrl+Alt+End sends Ctrl+Alt+Del: https://learn.microsoft.com/en-us/windows/win32/termserv/imsrdpclientadvancedsettings-hotkeyctrlaltdel
- xrdp (Apache-2.0): https://github.com/neutrinolabs/xrdp
