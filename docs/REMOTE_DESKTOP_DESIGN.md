# Remote Desktop in the browser (RDP): design and build contract

Status: **design 2026-12-05; phase 0 spike done 2026-12-05: GO** (IronRDP web client + our Python RDCleanPath gateway,
spike in `.claude/spikes/rdp/`). **§16 is the build contract for the MVP (phase 1)**: three builders (agent, backend,
frontend) work from it in parallel. Nothing outside the spike is built yet. It answers the to-do "Add an in-house remote
desktop feature that will remove dependency on the OS's rdp app". It extends `docs/AGENTS_DESIGN.md` (the agent, its
protocol §3, the old RDP plan §6) and follows the same rules: admin-only, server-checked, audited.

Notation: **[verified]** = checked in a primary source (§15) or in this repo; **[verified p0]** = measured in the phase 0
spike against the Windows 11 test VM; **[estimate]**; **[to verify]** = a phase 1 check.

## 0. Summary

- **What:** the browser speaks **real RDP** to the machine's own Remote Desktop service. No RDP app on the admin's
  PC, nothing new to install on the target, and Windows itself handles UAC prompts, the lock screen, sign-in and
  Ctrl+Alt+Del inside the RDP session [verified p0].
- **Client: IronRDP's web client**, pinned to **`@devolutions/iron-remote-desktop` 0.12.0** +
  **`@devolutions/iron-remote-desktop-rdp` 0.8.0** (both tagged at IronRDP commit `475e5d5`, crate
  `ironrdp-rdcleanpath` 0.3.1; MIT/Apache-2.0). Always with **`legacyGraphics(true)`**: the GFX pipeline stalls on
  Windows build 26300 (§11; retest GFX on every upgrade). The backend is its **RDCleanPath gateway**, in Python inside
  the FastAPI process (no Docker, no extra service). guacd (§5 B) is no longer needed as a fallback.
- **Transport:** nothing listens on the network. The agent (already dialling out over WebSocket) opens a **second,
  per-session WebSocket** to the backend and connects it to **127.0.0.1:<RDP port>** on its own machine. It works
  behind NAT, needs no inbound port and works with the RDP firewall rules off [verified p0]. The agent refuses any
  other host or port.
- **VMs without an agent:** the backend connects straight to one of the VM's guest-agent IPv4s on 3389 (LAN only,
  same target restriction as the Remote SSH relay) [verified p0]. No guest IP or port closed → the VM ⋮ item opens the
  Proxmox console instead.
- **Someone at the machine (D3, clarified):** only an **Active** session blocks. A Disconnected session doesn't (it
  is resumed or Windows handles it). Our own viewer's Active session may be taken over by another admin (audited);
  any other Active session → refused, with who and where (§4.4, §6.3).
- **MVP:** Windows Pro/Enterprise/Server agents and Windows VMs; credentials typed per session (never stored);
  view + control; text clipboard; Ctrl+Alt+Del button; UAC, lock and sign-in screens; one viewer per machine with an
  audited takeover; viewer in a new tab; admin-only; audit; certificate pinning on first use.
- **Measured (phase 0):** connect 0.24–0.35 s through loopback, 0.49 s over the LAN; key → pixel ~50 ms; the gateway
  used 4 % of a core at ~10 Mbit/s (§8).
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

The design questions D1–D6 and their answers are in §14 (D3 clarified on 2026-12-05).

## 2. Goals and non-goals

Goals: (1) control a Windows desktop from the browser with no RDP app; (2) reach agent machines anywhere the agent
reaches (NAT, other hypervisors, physical PCs) with no inbound port; (3) reach Windows VMs without an agent on the LAN;
(4) secure screens work; (5) the same trust model as other agent features.

Non-goals (MVP): Windows Home targets (they can't host RDP, §4.1), audio, printers, drive/USB redirection,
multi-monitor, session recording, shadowing a session without taking it over (§4.4), resize-to-window, macOS, Wayland.

## 3. What exists today and what we reuse

| Piece | Where | Reuse |
|---|---|---|
| Console page in a new tab (`/?console=…`, lazy page, status polling, retry) | `frontend/src/Components/Console/ConsolePage.tsx`, `main.tsx` | Pattern for `DesktopPage` (`/?desktop=…`) |
| Binary WebSocket relay with server-side auth | `backend/main.py` `websocket_console` | Relay pattern |
| SSH relay: target limited to the VM's guest-agent IPv4s (4403), credentials typed per session, never logged | `backend/Modules/routes/ssh.py`, `services/pve_lookup.py` (`guest_ipv4s`) | Same rules for the direct VM path and for credentials |
| Agent socket, JSON request/result, capabilities in `hello`, events | `agent/lpve_agent/connection.py`, `routes/agents.py`, `services/agent_hub.py` | Control plane for the tunnel (`hub.start_job`) |
| `rdp.status` / `rdp.enable` / `rdp.disable` (Windows) | `agent/lpve_agent/actions/windows.py`, `Agents/cards/RdpCard.tsx` | Pre-flight checks and "Enable Remote Desktop" |
| Session discovery (`user_sessions()` = Active only, `console_user()`, `active_session_id()`) | `agent/lpve_agent/win_session.py` | Extended into the session detector (§6.3) |
| Caller resolution: Proxmox ticket or `LPVE:` app session → `{username, role, session}` | `services/pve_lookup.py` `resolve_caller` | Admin check for every route and the heartbeat |
| App-session gate (`LPVE:` tokens only on listed prefixes) | `main.py` `AppSessionGate`, `app_auth_pure.APP_SESSION_PREFIXES` | Gains `/desktop` (§16.5) |
| ⋮ "Remote Desktop — coming soon" on Windows VM rows | `MoreActionsMenu.tsx` | Becomes the entry point |
| Agents table ⋮ row menu | `AgentsTable.tsx` `menuItems` | Second entry point |
| Spike gateway and codec (throwaway, but the codec ports as is) | `.claude/spikes/rdp/gateway/{rdcleanpath,gateway}.py` | `services/rdcleanpath.py`, `services/desktop_gateway.py` |
| Spike client (imperative web component from React) | `.claude/spikes/rdp/client/src/Desktop.tsx` | `Desktop/ironEngine.ts` |
| Test vectors from a real run | `.claude/spikes/rdp/captures/{request,response,server_leaf}.der` | Codec tests (§16.5.10) |

## 4. Windows realities

### 4.1 Editions
- **Home cannot host RDP** at all [verified, Microsoft "allow access"]. Pro, Enterprise, Education and Server can.
  The agent reports `EditionID` from `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion` (`Core*` = Home) as
  `rdp.status.can_host`. **UI on Home:** "Windows Home can't host Remote Desktop. For a VM, use the console." The VM ⋮
  item opens the Proxmox console. (The test VM: `EditionID=Professional`, 26H2, build 26300.10075; its `ProductName`
  still says "Windows 10 Pro", so display the hello's `os_name`, not `ProductName` [verified p0].)
- **Client editions (10/11) allow one interactive session at a time** (console or RDP) [verified, Microsoft Q&A]
  (`fSingleSessionPerUser=1` on the VM). **Server** allows two admin RDP sessions besides the console without RDS
  licensing (phase 2; the MVP treats Server like a client edition).

### 4.2 Turning RDP on
- `rdp.enable` exists: sets `fDenyTSConnections=0`, enables the "Remote Desktop" firewall group, and with
  `include_current_user` adds the signed-in user to "Remote Desktop Users" (administrators are allowed already).
- **Through the agent tunnel the firewall rule isn't needed** [verified p0: loopback RDP works with the RDP firewall
  rules off; the RDP log shows event 1149 from 127.0.0.1]. So agent 2.6.0 adds `rdp.enable {firewall: false}` ("local
  only": the service listens, but the LAN still can't reach 3389). Decision D2.
- Pre-flight (`rdp.status`, extended, §16.4.3): edition, `can_host`, `enabled`, `nla`, `port` (`PortNumber`, default
  3389), `listening`, firewall group state, the session list.

### 4.3 Credentials and NLA
- NLA (CredSSP) is on by default when Remote Desktop is enabled from Settings. With NLA the credentials are needed
  **before** the session exists, so the viewer asks for them: username, domain (optional), password. **Typed per
  session, kept only in the tab's memory for that connection, never sent to our storage or logs** (the Remote SSH rule).
- CredSSP runs **in the browser** (WASM, `sspi` crate); the backend never receives the password [verified p0: a wrong
  password fails in the client as IronRDP error kind 2 `LogonFailure`; the gateway only relays]. The backend does see
  the NTLM exchange inside the TLS stream it terminates, which whoever controls the backend could attack offline (the
  backend already runs `shell.run` as SYSTEM on every agent, so this adds no real power).
- The username also travels in clear in the X.224 request (`Cookie: mstshash=<user>`) [verified p0]: the gateway logs
  it as the RDP user in the audit (it is what the client claims; Windows checks it).
- Accounts need a password: Windows refuses network logons with a blank password by default. Microsoft accounts sign
  in with their **password**, not the PIN [to verify].

### 4.4 Someone at the machine (client editions) and what we do (D3)
**Rule (D3, clarified 2026-12-05): only an Active session blocks.**

| Situation (Windows 10/11) | What Windows does | What we do |
|---|---|---|
| Nobody signed in (the console session is "Connected" with no user = the sign-in screen) | A new session starts in RDP; the physical screen stays at the sign-in screen | Connect |
| A user's session is **Disconnected** (signed in, nobody connected), same user connects | The session resumes silently [verified p0] | Connect; pre-flight says "Signing in as `<user>` resumes their session" |
| A user's session is Disconnected, a **different** user connects | Single-session SKU: Windows decides (prompt inside the session, or the old session is ended) [to verify] | Connect (not blocking); pre-flight names the disconnected user |
| Someone is **Active** at the console | Connecting would lock their screen (same user) or disconnect them (other user) | **Refuse** `session_active`, naming user, "at the console", locked or not |
| An **Active RDP session that is not ours** (mstsc from elsewhere) | Same user: taken over silently; the other client gets "Another user connected to the server, forcing the disconnection of the current connection" [verified p0] | **Refuse** `session_active`, naming user, client name and address |
| An **Active RDP session that is ours** (another admin's viewer) | Same as above, for our other viewer | `in_use`: another admin may **take over** explicitly (audited); the old viewer ends with `taken_over` |
| Our viewer is closed | The session stays signed in, Disconnected [verified p0] | The next connect resumes it |
| Server editions | Separate sessions | MVP: same rules as client editions (phase 2 relaxes this) |

The check runs at pre-flight, again when the session is created, and once more **inside `rdp.tunnel`** just before
the agent dials loopback. It stays racy (someone can sign in at the console a second later); accepted.

"Watch without disturbing" (shadowing) isn't possible with plain RDP: Windows' shadowing needs `mstsc /shadow` and
RPC, which neither IronRDP nor FreeRDP offers. That is the price of decision 1, and one reason for D3's refusal.

### 4.5 Secure screens inside RDP
All of these are drawn by Windows inside the RDP session, so a plain RDP client gets them with no work from us:
- **UAC prompts:** the secure desktop is sent like any other screen; the admin clicks Yes or types admin credentials
  [verified p0].
- **Lock screen:** lock from the Ctrl+Alt+Del screen; unlock by typing the password in the viewer [verified p0].
- **Sign-in screen:** with NLA, the sign-in happens at connect. To see the real Windows sign-in screen, connect with
  CredSSP disabled (`enableCredssp(false)`; only if the target allows non-NLA, `UserAuthentication=0`) [to verify;
  not in the MVP UI]. Signing out ends the RDP connection; the viewer shows "The remote session ended" with Reconnect.
- **Ctrl+Alt+Del:** the toolbar button calls the web component's `ctrlAltDel()`; Windows shows its security options
  screen [verified p0].
- So the first version's SYSTEM helper following the input desktop, `SendSAS` and the `SoftwareSASGeneration`
  policy (old Q6/Q7) are no longer needed.

## 5. Client: IronRDP versus guacd (decided: A)

| | **A. IronRDP web client + our RDCleanPath gateway (chosen, GO in phase 0)** | B. guacd sidecar (Apache Guacamole) |
|---|---|---|
| Licence | MIT OR Apache-2.0 [verified] | Apache-2.0 (guacd, FreeRDP inside) [verified]; npm `guacamole-common-js` is a third-party repackaging [verified] |
| Where RDP runs | In the browser (WASM): RDP state, codecs, CredSSP | In `guacd` (C, FreeRDP 2.x) |
| Server-side piece | ~210 lines of codec + ~250 lines of gateway in the spike [verified p0] | A Linux daemon (Docker or a Linux host) + a Guacamole-protocol tunnel |
| Fit with the backend on bare Windows Python | Fits: one process, nothing to install | Needs Docker/WSL or another Linux box |
| Credentials | Used by CredSSP in WASM; the backend never sees them in clear | Sent to the backend, passed to guacd in clear |
| TLS to the target | Done by our gateway (Python `ssl`), so **we** pin the certificate | Done by guacd |
| Ctrl+Alt+Del, clipboard | `ctrlAltDel()`, clipboard both ways [verified p0] | Keysyms; clipboard streams |
| Browser cost | Lazy chunk 5.88 MB, **2.2 MB gzip** [verified p0], only in the desktop tab | Small |
| Maturity | 0.x packages, pinned exactly; GFX broken on build 26300 → `legacyGraphics(true)` | Mature (1.6.0) |

## 6. Architecture

### 6.1 Overview
```
 Browser tab /?desktop=…                    Backend (FastAPI, one process)                 Target (Windows Pro/Server)
 ┌─────────────────────────────┐  REST    ┌───────────────────────────────┐ agent socket  ┌──────────────────────────────┐
 │ DesktopPage                 │─────────▶│ routes/desktop.py             │──────────────▶│ lpve-agent service           │
 │  pre-flight, credentials,   │          │  sessions, tokens, audit,     │ rdp.tunnel    │  (no helper process)         │
 │  toolbar (C-A-D, clipboard, │          │  cert pins, heartbeat         │ (JSON, §3)    │                              │
 │  scale, full screen)        │  WS bin  │ services/desktop_gateway.py   │  WS bin       │  rdp_tunnel: WS ⇄ TCP        │
 │  <iron-remote-desktop> WASM │◀════════▶│  RDCleanPath + TLS to target  │◀═════════════▶│  127.0.0.1:<RDP port> only   │
 │  /ws/desktop/{sid}          │ plain RDP│  (RDP TLS ends here)          │ RDP TLS bytes │        │                     │
 └─────────────────────────────┘ PDUs     └───────────────────────────────┘ /ws/agent/    │  Remote Desktop Services     │
                                                     │ direct path (no agent):  tunnel/{sid} └──────────────────────────────┘
                                                     └── TCP to a guest-agent IPv4 of the VM, port 3389 (LAN only)
```
Three legs: browser ↔ backend (RDP PDUs after TLS, inside the WebSocket), backend ↔ agent (**RDP's own TLS
bytes**, so this leg is encrypted between backend and Windows even over plain `ws://`), agent ↔ RDP service
(loopback TCP).

### 6.2 Transport: the agent tunnel
- **A second WebSocket per session, not frames on the agent socket:** the agent socket carries JSON text frames
  ≤ 1 MB (§3.5) and other jobs; RDP is a continuous binary stream (~10 Mbit/s while dragging windows [verified p0])
  that would need base64 and would delay other jobs. A dedicated binary socket has its own flow control and close.
- **Who runs it:** the **service itself** (asyncio task), no session helper: it only pipes bytes between a WebSocket
  and a loopback TCP socket.
- **Steps** (exact contract: §16.3, §16.4): backend → agent `rdp.tunnel {session_id, token}` → the agent rechecks the
  sessions, reads the registry port, connects `127.0.0.1:<port>`, dials `WS /ws/agent/tunnel/{session_id}` with its
  Bearer credentials and the single-use token in a header → the backend answers `{"type":"paired"}` → the agent
  replies `result ok` → binary frames both ways until either side closes.
- The `rdp.tunnel` job ends once the tunnel is paired; the tunnel lives on as a task of the agent's tunnel manager.

### 6.3 The session detector (agent 2.6.0)
- Enumerate WTS sessions; keep **id > 0 with a user** (`WTSUserName` non-empty). Per session: state (`WTSActive` →
  `active`, `WTSDisconnected` → `disconnected`, anything else → `other`), `WTSClientProtocolType` (0 = `console`,
  2 = `rdp`), `WTSClientName`, `WTSClientAddress`, lock state from `WTSSessionInfoEx` (`SessionFlags`;
  null when it can't be read) [verified p0 with `tools/sessions.ps1`].
- The console session in state "Connected" with no user is the **sign-in screen**: nobody is signed in there, so it
  isn't listed.
- **Ours** = client name `LPVE-WEB` (case-insensitive; the viewer sets it with `clientName('LPVE-WEB')`) **and**
  client address `127.0.0.1` or `::1` (our agent tunnel). The spike saw `client=lpve-spike` for its own connection.
- **Blocking** = `state == "active"` and not ours. Same rule in the agent (tunnel recheck) and the backend
  (`desktop_pure.blocking_sessions`).
- The existing `win_session.user_sessions()` returns Active sessions only; the detector is a new function next to it.

### 6.4 Backend: the RDCleanPath gateway
**The PDU** [verified p0 against `ironrdp-rdcleanpath` 0.3.1 at commit 475e5d5; codec in
`.claude/spikes/rdp/gateway/rdcleanpath.py`]: one DER `SEQUENCE`, every field **EXPLICIT**, context-specific,
constructed (`0xA0|n`):

| Tag | Field | Type | Direction |
|---|---|---|---|
| [0] | `version` | INTEGER, **3390** (base 3389 + 1) | both |
| [1] | `error` | SEQUENCE { [0] `error_code` INTEGER (u16), [1] `http_status_code` INTEGER OPT, [2] `wsa_last_error` INTEGER OPT, [3] `tls_alert_code` INTEGER OPT } | gateway → client |
| [2] | `destination` | UTF8String | client → gateway (**ignored**) |
| [3] | `proxy_auth` | UTF8String | client → gateway (our connect token) |
| [4] | `server_auth` | UTF8String | unused |
| [5] | `preconnection_blob` | UTF8String | client → gateway (Hyper-V only; we refuse it, §16.5.6) |
| [6] | `x224_connection_pdu` | OCTET STRING | both (request / confirm) |
| [7] | `server_cert_chain` | SEQUENCE OF OCTET STRING, leaf first | gateway → client |
| [8] | (ocsp_response, commented out in the crate) | – | – |
| [9] | `server_addr` | UTF8String | gateway → client |

- **Never add fields**: the crate's derived decoder rejects unknown ones.
- Error codes: 1 general, 2 negotiation (with the X.224 confirm in [6]), 100–102 certificate, **103 target
  unreachable**, 104 DNS, **105 TLS handshake failed**.
- **The client sends exactly one PDU at the start of the stream.** Read until the DER length is complete (it may
  span WebSocket frames), then reject leftovers (the spike saw none) [verified p0].
- A preconnection blob, when present, goes on the wire **before** the X.224 request; we don't use it.
- Read the X.224 Connection Confirm by its TPKT length (bytes 2–3), cap 512. The test VM answered
  `RDP_NEG_RSP` with protocol 8 (`HYBRID_EX`) [verified p0].
- The response must carry the target's **real leaf certificate**: the client uses its public key for CredSSP's
  `pubKeyAuth` binding. So the gateway pins after TLS and before sending the response.
- How IronRDP shows gateway errors [verified p0]: a bad token (`GENERAL` + http 403) → `IronError` kind 4
  (`RDCleanPath`) with `rdcleanpathDetails()`; unreachable → 103; TLS → 105; negotiation → 2. A wrong password never
  reaches the gateway (kind 2 `LogonFailure`).
- Timing [verified p0]: TLS handshake 2–3 ms (TLS 1.3, `TLS_AES_256_GCM_SHA384`); accept → response 65–215 ms.

Session states, routes, tokens and limits: §16.

### 6.5 Direct path: VMs without an (online) agent
- Only for **Proxmox-ticket** admins (`session: proxmox`; app sessions have no VM lookups). The host must be one of
  the VM's guest-agent IPv4s (`guest_ipv4s`), port 3389 only [verified p0 over the LAN].
- Needs the VM's RDP firewall rule open (`rdp.enable` can't help: no agent). Same certificate pinning, keyed
  `vm:<node>/<vmid>`.
- No agent means no session detector. The backend asks the QEMU guest agent who is signed in
  (`agent/get-users`; it can't tell Active from Disconnected) and the viewer asks for an explicit confirmation when
  anyone is listed or the list is unavailable (§14 D3 note).

| VM state | ⋮ "Remote Desktop" opens |
|---|---|
| Linked agent (`Agent.vm`) online with `rdp.tunnel` | The desktop tab, agent path |
| Linked agent online on Home | The desktop tab with the notice "Windows Home can't host Remote Desktop" and an "Open the console" button |
| No agent / agent offline, VM running, a guest IP answers on 3389 | The desktop tab, direct path |
| VM stopped or paused | The console directly (no desktop tab) |
| Otherwise | The desktop tab with the notice "No agent and no reachable Remote Desktop" and an "Open the console" button |

The route is decided by the backend's pre-flight (the menu can't know it), so the fallback costs one click in the new
tab; the IronRDP chunk is not downloaded for it.

The Console button stays as it is: it is the tool for boot, BIOS, no network or a broken RDP.

### 6.6 Frontend (summary; contract §16.6)
- **Entry points:** Agents table ⋮ "Remote desktop" (Windows, online, `rdp.tunnel`, admin); a button in `RdpCard`
  (renamed "Windows RDP settings"); the VM ⋮ item (§6.5).
- **Tab:** `/?desktop=agent&agent=<id>&name=` or `/?desktop=vm&node=&vmid=&name=`, rendered lazily by `main.tsx` like
  `ConsolePage`. The IronRDP packages load only when a connection starts.
- **Vite 4** [verified p0]: no WASM or top-level-await plugin (the npm `-rdp` bundle inlines the `.wasm` as a
  `data:application/wasm` URL and was built without TLA); `await init(level)` once per page; optional
  `optimizeDeps.exclude: ['@devolutions/iron-remote-desktop-rdp']`.
- **React 18 and the custom element** [verified p0]: React sets unknown props on custom elements as string
  attributes, so create `<iron-remote-desktop>` with `document.createElement`, set `el.module = Backend` as a
  property, then append; the `ready` event's `detail.irgUserInteraction` is the `UserInteraction`.
- **Client-side errors** [verified p0]: wrong credentials → kind 2 `LogonFailure`; gateway refusals → kind 4 with
  `rdcleanpathDetails()` (`errorCode`, `httpStatusCode`, `wsaErrorCode`, `tlsAlertCode`); a takeover ends the run with
  the reason text "Another user connected to the server, forcing the disconnection of the current connection" →
  `taken_over`.
- **Clipboard** both ways worked [verified p0] for ASCII; non-ASCII arrived as `?` [to verify in phase 1: check the
  clipboard format IronRDP announces]. Automatic sync needs the Clipboard API (secure context: `localhost` or HTTPS)
  and the page's clipboard permission.
- **Testing:** Playwright's `keyboard.type` doesn't press Shift for capitals (IronRDP maps `event.code`), so tests
  type with `keyboard.press('Shift+KeyA')` etc. [verified p0].

## 7. Security
- **Who:** admin only, checked on every route and on the heartbeat with `resolve_caller` (role from Proxmox for
  tickets, from the session for `LPVE:` tokens). App-session admins may use the **agent** path (D6); the direct VM
  path needs a Proxmox ticket. The viewer sends a heartbeat every 60 s with the current ticket; the backend closes the
  session (`revoked`) when the caller stops being admin or no heartbeat arrives for 180 s.
- **No arbitrary forwarding:** the agent's tunnel only reaches `127.0.0.1:<registry RDP port>` (no host or port
  parameter exists); the direct path only the VM's guest-agent IPv4s on 3389; the RDCleanPath `destination` is
  ignored.
- **Tokens:** connect token (browser) and tunnel token (agent): 32 random bytes (base64url), kept as SHA-256 in
  memory, single use, 30 s, bound to session + caller / agent. The connect token travels **inside the first PDU**
  (`proxy_auth`), the tunnel token in a request header: neither appears in a URL.
- **Certificates (TOFU pinning, D5):** the gateway stores the leaf SHA-256 per target (`rdp_cert_pins`) on first use.
  A different certificate later → `cert_mismatch`, nothing is relayed, and an admin may trust the new one (only a
  fingerprint the gateway actually saw; audited). Pinned through the agent tunnel too (cheap, and it catches a
  re-imaged machine). Test VM: CN=`sandbox`, self-signed, SHA-256
  `6de88ba799c6efb057e9495be94f78a04d16ec3bbe1f9b260c4878834881cc3e` [verified p0].
- **Plain HTTP (D8):** browser ↔ backend carries decrypted RDP (screen, keystrokes typed into the remote session);
  the NLA password is not in it in clear (CredSSP). Backend ↔ agent carries RDP's TLS bytes. The viewer shows a
  warning band when its WebSocket is `ws:` to a non-loopback host; the backend refuses plain-HTTP requests from a
  non-private client address (`plain_http_public`).
- **Idle and limits:** close after 30 min with no browser → target bytes, and the viewer runs its own 30-min no-input
  timer; maximum 8 h; Windows' own RDP idle policies still apply.
- **Audit:** `desktop_open`, `desktop_close`, `desktop_takeover`, `desktop_cert_trust`, `desktop_pin_delete`,
  `desktop_enable_rdp`, plus `agent_action` rows for `rdp.tunnel` / `rdp.enable` (§16.5.8). **Never** passwords,
  tokens, screen contents, keystrokes or clipboard.
- **No notice to the person at the machine** (D2); the audit log is the record, and D3 refuses while someone is
  Active.
- **CSP:** the app has none today. If one is added: WASM compile needs `'wasm-unsafe-eval'` in `script-src`, and the
  inlined module needs `data:` in `connect-src` [verified p0].
- **Blast radius:** no new SYSTEM process in the user's session; the agent only pipes loopback bytes to the backend
  it already trusts, and the RDP login is still Windows' own.

## 8. Performance

| Metric (Windows 11 VM, LAN) | Target | Measured in phase 0 |
|---|---|---|
| Click "Connect" to first frame | ≤ 4 s | **0.24–0.35 s** loopback path, **0.49 s** LAN path (NLA included) |
| Input → visible change, median | ≤ 100 ms | **~50 ms** key → pixel |
| Bandwidth | 0.2–2 Mbit/s office work | **~10 Mbit/s** while dragging a window at ~57 frames/s (legacy graphics, no GFX codecs); first screen ~6 MB in 5 s |
| Backend CPU per session (TLS + copy) | ≤ 5 % of a core | **4 %** during the drag |
| Gateway setup | – | TLS 2–3 ms; WebSocket accept → response PDU 65–215 ms |
| Agent CPU per session (byte copy) | ≤ 2 % | not measured (the spike used an SSH forward, not the agent) |
| Agent exe growth | ~0 | no new dependency |
| Browser download, first open | 2–6 MB | lazy chunk 5.88 MB, 2.2 MB gzip; WASM init < 1 s |

## 9. Phased plan

| Phase | Scope | Exit criteria |
|---|---|---|
| **0. Spike** — **done 2026-12-05, GO** | IronRDP web component under Vite 4; minimal Python RDCleanPath gateway on 8001; loopback path (SSH forward standing in for the agent) and direct LAN path to the test VM | Met: NLA login, UAC, lock/unlock, Ctrl+Alt+Del, clipboard (ASCII), takeover message, loopback without firewall rules, LAN path, production build |
| **1. MVP** | §16: agent 2.6.0, backend gateway/sessions/pins/audit/routes, `DesktopPage`, entry points | §16.8 done criteria; then the live test §10 |
| **2. Comfort** | Resize to the window (display control), clipboard fallback text box on plain HTTP, file copy through the clipboard, Keyboard Lock in full screen on HTTPS, Server editions (two admin sessions), per-agent "notify the user" option, retest GFX | Server VM test; resize sweep |
| **3. Linux (xrdp)** | `rdp.tunnel` on Linux agents to xrdp on loopback | Debian VM with xrdp |
| Later | Codec tuning; recording (only if wanted) | – |

## 10. Test plan
Rules: nothing state-changing on the dev workstation; live tests on the **Windows 11 test VM (10.0.0.110,
`sandbox`, Pro)** against a **throwaway backend on port 8001** and a test frontend on another port (never 8000 or
5173). Check first that no parallel session uses the VM. Restore everything afterwards (RDP settings, Remote Desktop
Users, sessions signed out or reconnected, pins deleted). Credentials come from the handoff file and are never
written into logs or the doc.

**Offline (each builder, §16.4.7 / §16.5.10 / §16.6.10):** codec against the phase 0 captures; tokens; state
machine; target validation; agent tunnel with fakes; Playwright with a mocked backend and a fake RDP engine.

**Already verified live in phase 0:** NLA login; UAC approve + typing in the elevated window; lock and unlock;
Ctrl+Alt+Del screen; clipboard both ways (ASCII); same-user resume of a Disconnected session; same-user takeover of
an Active session (the second viewer took over, the first got the takeover message); viewer close → Disconnected;
loopback without firewall rules; direct LAN path; production build.

**Live on the VM in phase 1 (exe 2.6.0 as a service):**
1. RDP off → "Enable Remote Desktop (local only)" → listening; LAN 3389 still closed (probe from the PC).
2. Connect through the agent tunnel; type, click, scroll; Ctrl+Alt+Del; full screen; scale fit / 1:1.
3. D3: sign in at the Proxmox console → pre-flight refuses with the user named; sign out (or disconnect an mstsc
   session) → connect resumes.
4. A Disconnected session of a different user, then connect as another user: note exactly what Windows shows.
5. Takeover by a second admin (two browser contexts): audited, the first viewer shows "taken over".
6. Sign out in the viewer → "session ended" + Reconnect.
7. Clipboard: ASCII, Hebrew, emoji (the `?` issue).
8. Idle close (temporarily short limit on the throwaway backend); agent service restart mid-session → `agent_offline`.
9. Direct path: agent stopped, RDP rule on → ⋮ opens the direct path; rule off → console fallback.
10. Certificate: first use pinned; regenerate the RDP certificate → `cert_mismatch` → trust → connects.
11. Audit rows in the throwaway store; no passwords or tokens in backend or agent logs; measure agent CPU (§8).

## 11. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| **GFX stalls on Windows build 26300** ("Waiting for graphics subsystem", RemoteFX error 0x80004005, disconnect reason 4427; `colorDepth(32)` doesn't help) [verified p0] | Black screen then disconnect | Always `legacyGraphics(true)` (higher bandwidth, §8). Retest GFX on every IronRDP upgrade and new Windows build |
| IronRDP web client is 0.x; API or RDCleanPath version changes | Breakage on upgrade | Exact npm pins (0.12.0 / 0.8.0); codec test vectors from phase 0; upgrade deliberately |
| ~~WASM loading under Vite 4~~ | – | **Resolved in phase 0**: no plugin needed; lazy chunk |
| A future CSP blocks WASM | Blank viewer | Add `'wasm-unsafe-eval'` (script-src) and `data:` (connect-src) with the CSP |
| D3 check is racy (someone signs in between check and connect) | We disturb a user once | Three checks incl. inside `rdp.tunnel` right before dialing; audit |
| Direct path can't see Active vs Disconnected | Could disturb someone | Guest-agent user list + explicit confirmation (§6.5) |
| Single-session client editions disturb the person at the machine | "My screen locked" | D3 refuses while someone is Active |
| Non-ASCII clipboard text arrives as `?` | Hebrew/emoji paste broken | Phase 1 check of the announced clipboard formats |
| Home edition can't host | Unavailable on many home PCs | Clear UI text; console for VMs |
| Plain HTTP on the LAN | Screen and keystrokes readable on the network | Warning band; HTTPS before wider use |
| One backend process holds the sessions | A restart drops them | Same as the agent hub; accepted |

## 12. Files the build touches
Per builder: the ownership table in §16.7. After the build the coordinator updates `AGENTS_DESIGN.md` (§3.3 rows),
`SECURITY_AUDIT.md` §7, `CLAUDE.md` and `README.md`.

## 13. Considered and rejected
- **Own VNC (RFB) server in the agent + noVNC** (the first version's recommendation): fully ours and works on Home,
  but means writing capture, diff, encoding, input injection and a SYSTEM helper in Python. Rejected by the user.
- **Bundled VNC server (UltraVNC/TightVNC) tunnelled:** GPL third-party binary to ship and patch.
- **WebRTC (aiortc + PyAV):** heavy (~30 MB, GPL x264 in PyAV's wheels), pays off only over the internet.
- **`.rdp` file download for `mstsc`** (old §6 plan): still needs the OS's RDP app.
- **guacd (Apache Guacamole):** was the phase 0 fallback; not needed after the GO.

## 14. Decisions (answered by the user 2026-12-05)

**User's decision (2026-12-05, overrides any "Connect anyway" text below and in §16):** on the **VM direct LAN path (no agent)**, refuse while anyone is signed in — if the QEMU guest agent lists any signed-in user, or the list can't be read, the preflight refuses (no override). Suggest installing the agent for the precise Active/Disconnected check, and offer the console. The agent path keeps "only an Active non-ours session blocks".

**Answered:** D1 = (a) IronRDP + our gateway. D2 = (a). **D3 = refuse while someone is using the machine,
clarified on 2026-12-05: only an *Active* session blocks.** A Disconnected session (signed in, nobody connected)
doesn't: connecting resumes it (same user) or Windows handles it (different user, single-session SKU). Our own
viewer's Active session (client name `LPVE-WEB` from 127.0.0.1, or a live backend session) may be taken over by
another admin with an explicit, audited takeover; any other Active session → refused with who and where. D4 = (a).
D5 = (a). D6 = (a).

**Assumption to confirm (D3 on the direct path):** without an agent there is no session detector. The MVP asks the
QEMU guest agent who is signed in; if anyone is listed (or the list is unavailable) the viewer needs an explicit
"Connect anyway" confirmation (`ack_unknown_sessions`), else it connects. The alternative is to refuse the direct path
whenever anyone is signed in.

The options as they were put to the user:

**D1. Confirm the client.** (a) IronRDP web client + our Python RDCleanPath gateway (recommended); (b) guacd in Docker.

**D2. When RDP is off on an agent machine.** (a) The viewer offers "Enable Remote Desktop (local only)": turns RDP on
without opening the firewall, audited (recommended); (b) use today's `rdp.enable` (also opens 3389 to the network);
(c) never change it from the viewer.

**D3. Someone else is signed in at the machine (Windows 10/11).** (a) Warn and let the admin connect; (b) only allow
connecting as the signed-in user; (c) refuse while anyone is signed in at the console. (Chosen: (c), clarified above.)

**D4. Direct path for VMs without an agent.** (a) Allowed: backend → guest-agent IP:3389 on the LAN, admin with a
Proxmox ticket, pinned certificate (recommended); (b) agent path only.

**D5. Certificate policy.** (a) Pin on first use, block on change until an admin trusts the new one (recommended);
(b) accept any certificate.

**D6. App-session admins (`LPVE:` agent-only or offline sign-in).** (a) May use the agent path (recommended);
(b) Proxmox-ticket admins only.

## 15. References
- Phase 0 spike (2026-12-05): `.claude/spikes/rdp/README.md` (versions, Vite notes), `gateway/rdcleanpath.py` (codec),
  `gateway/gateway.py`, `client/src/Desktop.tsx`, `tools/sessions.ps1` (session detector), `captures/*.der` (test
  vectors), `logs/` (session states per step, gateway logs, firewall before/after).
- IronRDP (MIT OR Apache-2.0): https://github.com/Devolutions/IronRDP; the pinned packages are tagged
  `npm-iron-remote-desktop-v0.12.0` / `npm-iron-remote-desktop-rdp-v0.8.0` at commit `475e5d5` (2026-11-23).
- RDCleanPath PDU and errors: https://github.com/Devolutions/IronRDP/blob/master/crates/ironrdp-rdcleanpath/src/lib.rs,
  https://github.com/Devolutions/IronRDP/blob/master/crates/ironrdp-rdcleanpath/README.md
- Web client connect flow (`connect_rdcleanpath`), `SessionBuilder`:
  https://github.com/Devolutions/IronRDP/blob/master/crates/ironrdp-web/src/session.rs
- `UserInteraction` (`ctrlAltDel()`, `setScale()`, clipboard):
  https://github.com/Devolutions/IronRDP/blob/master/web-client/iron-remote-desktop/src/interfaces/UserInteraction.ts
- npm: https://registry.npmjs.org/@devolutions/iron-remote-desktop, https://registry.npmjs.org/@devolutions/iron-remote-desktop-rdp
- Devolutions Gateway (reference RDCleanPath gateway): https://github.com/Devolutions/devolutions-gateway
- Others running IronRDP + their own RDCleanPath server: https://blog.cloudflare.com/browser-based-rdp/,
  https://docs.netbird.io/about-netbird/browser-client-architecture
- Python `ssl` memory BIO, `getpeercert(binary_form=True)`, `get_unverified_chain()` (3.13):
  https://docs.python.org/3/library/ssl.html#memory-bio-support
- WTS session info (`WTSClientProtocolType`, `WTSClientName`, `WTSClientAddress`, `WTSSessionInfoEx`):
  https://learn.microsoft.com/windows/win32/api/wtsapi32/ne-wtsapi32-wts_info_class
- QEMU guest agent `guest-get-users` (Proxmox `GET /nodes/{node}/qemu/{vmid}/agent/get-users`):
  https://pve.proxmox.com/pve-docs/api-viewer/#/nodes/{node}/qemu/{vmid}/agent/get-users
- Windows Home can't host RDP: https://learn.microsoft.com/windows-server/remote/remote-desktop-services/clients/remote-desktop-allow-access
- One active session on client editions: https://learn.microsoft.com/en-us/answers/questions/518800/number-of-connections-to-this-computer-are-limited
- `mstsc` Ctrl+Alt+End sends Ctrl+Alt+Del: https://learn.microsoft.com/en-us/windows/win32/termserv/imsrdpclientadvancedsettings-hotkeyctrlaltdel
- Apache Guacamole (the rejected fallback): https://guacamole.apache.org/releases/
- xrdp (Apache-2.0): https://github.com/neutrinolabs/xrdp

---

## 16. Build contract (MVP, phase 1)

Three builders work in parallel from this section without talking to each other: **agent** (`agent/`), **backend**
(`backend/`), **frontend** (`frontend/`). Each may edit only the files §16.7 gives them. When this section and an
earlier section disagree, this section wins. Anything this section doesn't fix is the builder's choice, as long as
the interfaces below don't change.

### 16.1 Versions and constants

| Item | Value |
|---|---|
| Agent version | **2.6.0** (`agent/lpve_agent/__init__.py`) |
| npm packages | `"@devolutions/iron-remote-desktop": "0.12.0"`, `"@devolutions/iron-remote-desktop-rdp": "0.8.0"` (exact, no `^`) |
| RDCleanPath version | 3390 |
| RDP client name (our viewer) | `LPVE-WEB` (≤ 15 chars; compared case-insensitively) |
| "Ours" client addresses | `127.0.0.1`, `::1` |
| Direct-path port | 3389 (fixed) |
| Agent tunnel path | `/ws/agent/tunnel/{session_id}` |
| Browser WS path | `/ws/desktop/{session_id}` |
| Tunnel token header | `X-LPVE-Tunnel` |
| `session_id` format | 22 chars base64url (`secrets.token_urlsafe(16)`); regex `^[A-Za-z0-9_-]{16,64}$` |
| Token format | 43 chars base64url (`secrets.token_urlsafe(32)`); regex `^[A-Za-z0-9_-]{32,128}$` |

**Timeouts and limits** (backend unless noted):

| Name | Value |
|---|---|
| Connect token TTL (POST → browser WS first PDU) | 30 s |
| Tunnel token TTL (job sent → agent WS) | 30 s |
| First PDU after browser WS accept | 5 s; PDU ≤ 8 KiB |
| `rdp.tunnel` job deadline (backend) / agent's own | 30 s / 25 s |
| Wait for the tunnel to pair | 20 s |
| Agent: TCP connect to loopback / WS open / wait for `paired` | 5 s / 10 s / 10 s |
| X.224 Connection Confirm read | 5 s, ≤ 512 bytes |
| TLS handshake | 10 s, TLS ≥ 1.2 |
| `rdp.status` / `rdp.enable` wait inside a route | 20 s |
| Direct-path TCP probe | 1 s per IP, at most 4 IPs, in parallel |
| Idle (no browser → target bytes) | 30 min → `idle` |
| Maximum session length | 8 h → `max_duration` (agent hard cap 8 h 5 min) |
| Heartbeat interval / lost after | 60 s / 180 s → `revoked` |
| Session record kept after close | 15 min |
| Frames | binary only, ≤ 1 MiB each way; relay reads ≤ 64 KiB at a time |
| Live sessions per target / per caller | 1 / 3 |
| Agent tunnels at once | 2 |
| Observed-but-untrusted certificate kept for a trust | 10 min |

### 16.2 Shared vocabulary

**Target object** (REST bodies and query): `{"kind": "agent", "agent_id": "<uuid>"}` or
`{"kind": "vm", "node": "<node>", "vmid": <int>, "host"?: "<ipv4>"}`. **Target key** (pins, one-viewer rule):
`agent:<agent_id>` or `vm:<node>/<vmid>`. A VM that routes through its agent uses the agent's key.

**Route:** `agent` (tunnel through the agent), `direct` (backend → VM guest IP:3389), `console` (no RDP path; the UI
opens the Proxmox console).

**Session states:** `created` (POST done, token unused) → `connecting` (browser PDU accepted, opening the stream) →
`live` (response PDU sent, relaying) → `closed` (with a `reason`). Any state may go to `closed`.

**Close reasons** (`reason` on a closed session; the frontend has one text for each):

| Reason | When | Frontend text (short) |
|---|---|---|
| `viewer_closed` | Browser WS closed / `DELETE` | "Disconnected." |
| `target_closed` | RDP side closed (sign-out, Windows disconnect, logoff) | "The remote session ended." + Reconnect |
| `taken_over` | Another admin took over (or Windows reported another connection) | "Another admin took over this session." |
| `idle` | 30 min without input | "Closed after 30 minutes without input." |
| `max_duration` | 8 h | "Closed after 8 hours." |
| `agent_offline` | The tunnel dropped and the agent is offline | "The agent went offline." |
| `revoked` | Caller no longer admin, or no heartbeat for 180 s | "Your sign-in ended or is no longer an admin." |
| `expired` | The connect token was not used within 30 s | "The connection attempt expired. Try again." |
| `token_rejected` | Wrong/reused connect token | same as `expired` |
| `cert_mismatch` | Pinned SHA-256 differs | Certificate-changed dialog (§16.6.6) |
| `session_active` | The agent's last-moment check found an Active session | Refused card with who (from `sessions`) |
| `unreachable` | Agent: RDP not listening; direct: TCP connect failed | "Remote Desktop isn't reachable on the machine." |
| `tunnel_failed` | The agent couldn't open or pair the tunnel | "The agent couldn't open the tunnel: <message>" |
| `tls_failed` | X.224 or TLS to the target failed | "The secure connection to the machine failed." |
| `negotiation_failed` | The target refused TLS/NLA in X.224 | "The machine refused the security settings (NLA/TLS)." |
| `failed` | Anything else | "The connection failed: <message>" |

**REST error codes.** Every 4xx/5xx from `/desktop/*` has the body
`{"detail": {"code": "<code>", "message": "<English sentence>", ...extra}}`.

| HTTP | `code` | Extra fields | When |
|---|---|---|---|
| 401 | `bad_ticket` | – | `resolve_caller` failed |
| 403 | `not_admin` | – | Caller role ≠ admin |
| 403 | `needs_proxmox` | – | App-session caller and the target is a VM |
| 403 | `bad_host` | – | `host` isn't one of the VM's guest IPv4s |
| 403 | `plain_http_public` | – | Plain HTTP from a non-private client address |
| 400 | `bad_target` | – | Malformed target / sha256 / reason |
| 400 | `not_supported` | – | Agent not Windows, or no `rdp.tunnel` capability (older than 2.6.0) |
| 400 | `home_edition` | – | `can_host` false |
| 404 | `agent_not_found` / `vm_not_found` / `session_not_found` | – | – |
| 409 | `agent_offline` | – | – |
| 409 | `rdp_disabled` | – | `enabled` false (the UI offers enable) |
| 409 | `rdp_not_listening` | – | Enabled but nothing listens |
| 409 | `session_active` | `sessions`: the blocking sessions | D3 |
| 409 | `in_use` | `in_use`: `{session_id, by, since, state}` | One viewer per target, `takeover` not set |
| 409 | `confirm_needed` | `signed_in`: list or null | Direct path, someone may be signed in, `ack_unknown_sessions` not set |
| 409 | `no_route` | `reason`: `vm_not_running` / `no_rdp` / `home_edition` | VM target with no RDP path |
| 409 | `cert_not_observed` | – | Trust request for a fingerprint the gateway didn't just see |
| 429 | `too_many_sessions` | – | Caller has 3 live sessions |
| 502 | `agent_error` | `agent_code` | The agent answered an error (message passed through) |
| 502 | `proxmox_error` | – | A Proxmox lookup failed |

### 16.3 Sequences

**Agent path** (also a VM that routes through its agent):
1. Browser `GET /desktop/preflight?…` → card (§16.6.5). Backend runs `rdp.status` on the agent.
2. Browser `POST /desktop/sessions {target, takeover?}` → backend re-runs `rdp.status` and every check, closes the
   old session if `takeover` (audited), creates the session (`created`) and the connect token → `{session_id, token,
   ws_url, preflight}`.
3. Browser: IronRDP connects to `ws_url` and sends the request PDU (`proxy_auth` = token, `x224_connection_pdu`).
4. Backend: checks the token → `connecting`; creates the tunnel token; `hub.start_job(agent, "rdp.tunnel",
   {session_id, token})` (audited as `agent_action`).
5. Agent: validates, rechecks sessions (`session_active`), reads the port, connects `127.0.0.1:<port>`, dials
   `WS /ws/agent/tunnel/{session_id}` with `Authorization: Bearer <id>.<secret>` and `X-LPVE-Tunnel: <token>`.
6. Backend: checks creds + token, sends text `{"type":"paired"}`, hands the socket to the waiting gateway.
7. Agent: sends `result ok {connected: true, port}`; starts relaying.
8. Gateway: X.224 request → confirm → TLS → pin check → response PDU → `live` → relay; `desktop_open` audited.
9. End: either side closes → the other closes → `closed` with a reason; `desktop_close` audited.

If step 5 or 6 fails, the job's error (or the 20 s pairing timeout) becomes the close reason and the browser gets an
RDCleanPath error PDU (§16.5.6).

**Direct path:** steps 1–3 the same (preflight probes the guest IPs; POST picks `host`); in step 4 the gateway opens
TCP to `host:3389` itself; steps 8–9 the same.

**Takeover:** admin B's `POST` with `takeover: true` while admin A's session on the same target is not closed →
backend closes A's session with `taken_over` (A's browser WS and tunnel close; Windows marks the RDP session
Disconnected), writes `desktop_takeover`, then continues as normal. The agent's recheck allows Active sessions that
are ours, so a session that is still Active for a moment doesn't block B.

### 16.4 Agent contract (agent 2.6.0, Windows)

#### 16.4.1 Action table changes

| Action | Params (after validation; unknown keys dropped) | Result |
|---|---|---|
| `rdp.status` (W, extended) | – | §16.4.3 |
| `rdp.enable` (W, extended) | `{include_current_user: bool = true, firewall: bool = true}` | same as `rdp.status` |
| `rdp.disable` (W) | – | unchanged (also closes the firewall group) |
| `rdp.tunnel` (W, new) | `{session_id: str, token: str}` (formats §16.1; anything else → `bad_params`) | `{connected: true, port: int}` |

- `rdp.enable {firewall: false}` sets `fDenyTSConnections=0` (and the user rule) but **doesn't call**
  `EnableRuleGroup`. `firewall: true` keeps today's behaviour.
- `rdp.tunnel` is registered (and so listed in `capabilities`) only on Windows when the edition can host
  (`EditionID` not starting with `Core`), read once at start-up.
- Agent-side job deadline for `rdp.tunnel`: 25 s (the job ends at pairing; the tunnel outlives it).

#### 16.4.2 `rdp.tunnel` behaviour
1. Validate params (agent `params.py`). The agent builds the URL itself: `ws_url(cfg.server_url,
   f"/ws/agent/tunnel/{session_id}")` (`http` → `ws`, `https` → `wss`, same host and base path as its server). **No
   host, port or URL parameter exists.**
2. Edition can't host → `not_supported`. `fDenyTSConnections` ≠ 0 → `disabled`.
3. Two tunnels already open → `busy`.
4. Session recheck (§6.3): any blocking session → error `session_active` with message
   `"<user> is active at the console"` / `"… over RDP from <client_name> (<client_addr>)"`, plus the extra field
   `"sessions": [<blocking sessions, §16.4.3 shape>]` in the error object.
5. Port = `HKLM\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp\PortNumber` (DWORD; missing or
   outside 1–65535 → 3389). TCP connect to `127.0.0.1:<port>`, 5 s → failure: `unreachable`
   ("Remote Desktop isn't listening on 127.0.0.1:<port>").
6. Dial the WebSocket with `websockets` (`connect(url, additional_headers={"Authorization": cfg.bearer(),
   "X-LPVE-Tunnel": token}, ssl=ssl_context(cfg), compression=None, max_size=1_048_576, open_timeout=10,
   ping_interval=30, ping_timeout=30, proxy=None, user_agent_header=f"lpve-agent/{__version__}")`). Handshake failure,
   a close (4401/4404/4408/4409) or no `{"type":"paired"}` text frame within 10 s → close the TCP socket, error
   `tunnel_refused` with the close code in the message.
7. Send `result ok {connected: true, port}`; hand both sockets to the tunnel manager.
8. Relay: TCP → WS as binary frames (reads ≤ 64 KiB); WS → TCP (binary only; a text frame after `paired` → close
   1003 and end). Back-pressure: await the send/drain before reading more from the other side.
9. Close: TCP EOF or error → close the WS 1000 (`"target closed"`); WS closed (any code) → shut down and close the
   TCP socket. 8 h 5 min after open → close both (WS 1000 `"max duration"`).
10. A `cancel` for the job before step 7 aborts and closes whatever is open (result `cancelled`). After step 7 the job
    is over; the backend ends a tunnel by closing its WebSocket.
11. Service stop: close every tunnel (WS 1001).
12. Logging: one line at open and one at close with the first 8 chars of `session_id`, bytes each way, duration and
    close code. Never the token, never data.

Error codes of `rdp.tunnel`: `bad_params`, `not_supported`, `disabled`, `busy`, `session_active` (+ `sessions`),
`unreachable`, `tunnel_refused`, `failed`, `cancelled`.

#### 16.4.3 `rdp.status` result (2.6.0)

| Field | Type | Notes |
|---|---|---|
| `enabled` | bool | `fDenyTSConnections == 0` (unchanged) |
| `nla` | bool \| null | `UserAuthentication == 1` (unchanged) |
| `port` | int | Registry `PortNumber`, default 3389 (now never null) |
| `firewall_enabled` | bool \| null | "Remote Desktop" rule group currently enabled (unchanged) |
| `rdp_users` | string[] | unchanged |
| `current_user` | string \| null | unchanged |
| `current_user_allowed` | bool \| null | unchanged |
| `edition` | string \| null | `EditionID` (e.g. `Professional`, `Core`, `ServerStandard`) |
| `installation_type` | string \| null | `InstallationType` (`Client` / `Server`) |
| `build` | string \| null | `CurrentBuild.UBR` (e.g. `26300.10075`) |
| `can_host` | bool | `edition` doesn't start with `Core` (null edition → true) |
| `listening` | bool | A TCP LISTEN socket on `port` (psutil `net_connections`; if that fails, a 1 s connect to `127.0.0.1:<port>`) |
| `sessions` | Session[] | §6.3: id > 0 with a user |

**Session** object:

| Field | Type | Notes |
|---|---|---|
| `id` | int | WTS session id |
| `user` | string | `DOMAIN\user` (as `win_session.session_user`) |
| `state` | `"active"` \| `"disconnected"` \| `"other"` | WTS state |
| `protocol` | `"console"` \| `"rdp"` \| `"other"` | `WTSClientProtocolType` 0 / 2 / else |
| `client_name` | string \| null | `WTSClientName`, empty → null |
| `client_addr` | string \| null | `WTSClientAddress` as text, empty → null |
| `locked` | bool \| null | `WTSSessionInfoEx` `SessionFlags`; null when unknown |
| `ours` | bool | §6.3 |

The old fields keep their meaning, so `RdpCard` and older backends keep working.

#### 16.4.4 Files (agent builder)
- `lpve_agent/rdp_pure.py` (new, no Windows imports): `is_ours(client_name, client_addr)`,
  `blocking_sessions(sessions)`, `can_host(edition)`, `valid_port(value)`, `tunnel_url(server_url, session_id)`,
  error-message helpers. Testable on any OS.
- `lpve_agent/rdp_tunnel.py` (new): `TunnelManager` (cap 2, `open(session_id, token) → port`, `close_all()`), the
  dial + `paired` wait + relay. Takes the `Config`, a session-list provider and a port provider as arguments so tests
  inject fakes.
- `lpve_agent/win_session.py`: add `rdp_sessions() -> list[dict]` (the detector; `ctypes` for `WTSSessionInfoEx` if
  pywin32 doesn't decode it). Don't change existing functions.
- `lpve_agent/actions/windows.py`: extend `rdp_status_sync` (new fields), `rdp_set_sync(..., firewall)`, add
  `edition_info()` and `make_rdp_tunnel(runtime)`.
- `lpve_agent/actions/__init__.py`: register `rdp.tunnel` (25 s) when `windows and can_host`.
- `lpve_agent/params.py`: `rdp_enable` gains `firewall`; new `rdp_tunnel`.
- `lpve_agent/agent.py`: close the tunnel manager on shutdown.
- `lpve_agent/__init__.py`: `__version__ = "2.6.0"`.
- `tests/test_rdp.py` (new).
- No new dependency (`websockets`, `psutil`, `pywin32` are already there). The exe is rebuilt only when the coordinator
  asks (a parallel session may use the VM).

#### 16.4.5 Never on the dev workstation
No `rdp.enable/disable`, no tunnel to the workstation's own RDP, no service install. Tests use fakes and local
sockets only.

#### 16.4.6 Agent ↔ backend frames, summary

| Direction | Frame |
|---|---|
| backend → agent (main socket) | `{"type":"request","id":"<job>","action":"rdp.tunnel","params":{"session_id","token"}}` |
| agent → backend (tunnel socket, handshake) | `GET /ws/agent/tunnel/{sid}` + `Authorization: Bearer <id>.<secret>` + `X-LPVE-Tunnel: <token>` |
| backend → agent (tunnel socket, first frame) | text `{"type":"paired"}` |
| agent → backend (main socket) | `{"type":"result","id":"<job>","ok":true,"result":{"connected":true,"port":3389}}` |
| both (tunnel socket) | binary frames: raw RDP bytes (the TLS records between gateway and Windows) |
| either | close: 1000 normal (reason text = close reason), 1001 agent stopping, 1003 text frame, 4401 bad creds/token, 4404 unknown or closed session, 4408 token expired, 4409 session already has a tunnel |

#### 16.4.7 Agent tests expected (`tests/test_rdp.py`, plus the existing suite green)
- params: unknown keys dropped; bad or missing `session_id`/`token` → `bad_params`; `rdp.enable` `firewall` default.
- `tunnel_url`: http → ws, https → wss, base path kept; no way to pass a host or port.
- Always dials `127.0.0.1` with the registry port (fake registry: valid, missing, 0, 70000).
- Cap of 2 → `busy`; a closed tunnel frees its slot.
- Recheck: an Active non-ours session → `session_active` with `sessions`; an Active ours session or a Disconnected one
  → allowed.
- `is_ours` / `blocking_sessions` / `can_host` tables (incl. `Core`, `CoreN`, `CoreSingleLanguage`, `Professional`,
  `ServerStandard`, null).
- With a local asyncio TCP server and a local `websockets` server playing the backend: `paired` → result ok; bytes
  both ways intact (incl. a 1 MiB burst); backend close → TCP closed; TCP close → WS closed 1000; no `paired` → 
  `tunnel_refused`; close 4401 → `tunnel_refused`; a text frame after `paired` → closed 1003; cancel before pairing →
  `cancelled`.
- `rdp.enable {firewall:false}` doesn't call `EnableRuleGroup` (fake COM).
- The headers carry the Bearer and the token; the token never appears in captured log output.

### 16.5 Backend contract

#### 16.5.1 Auth and gate
- Every REST route takes the usual `ticket` (+ `csrf_token`) query params; caller = `pve_lookup.resolve_caller`
  (401 `bad_ticket`); role must be `admin` (403 `not_admin`).
- `app_auth_pure.APP_SESSION_PREFIXES` gains **`"/desktop"`** so `LPVE:` admins reach the routes; each route refuses
  a VM target for them (`needs_proxmox`). The two WebSockets carry no ticket in the URL, so `AppSessionGate` lets
  them through untouched.
- `plain_http_public`: refuse when `request.url.scheme == "http"` and `request.client.host` is neither private nor
  loopback (`ipaddress`).

#### 16.5.2 REST routes (all in `Modules/routes/desktop.py`)

**`GET /desktop/preflight`** — query: `kind=agent&agent_id=` or `kind=vm&node=&vmid=`. Response 200:

| Field | Type | Notes |
|---|---|---|
| `route` | `"agent"` \| `"direct"` \| `"console"` | |
| `console_reason` | `"vm_not_running"` \| `"no_rdp"` \| `"home_edition"` \| null | When `route` is `console` |
| `target` | `{kind, key, name, agent_id?, node?, vmid?, hostname?}` | `name` = agent name or VM name |
| `agent` | `{id, name, online, version, os_name, capable}` \| null | `capable` = has `rdp.tunnel` |
| `rdp` | `rdp.status` result (§16.4.3) \| null | Agent route only; null if offline |
| `blocking` | Session[] | Subset of `rdp.sessions` that blocks (D3) |
| `in_use` | `{session_id, by, since, state}` \| null | Our live session on this target |
| `direct` | `{ips: string[], host: string \| null, port: 3389, signed_in: [{user, domain, login_time}] \| null}` \| null | Direct route (or a VM with no agent route) |
| `cert` | `{sha256, subject, first_seen, trusted_by}` \| null | Pin for `target.key` |
| `can_enable_rdp` | bool | Agent route, `enabled` false, `rdp.enable` capability, can host |
| `verdict` | `"ok"` \| one of the 409/400 codes of §16.2 | What a `POST` would answer now (`rdp_disabled`, `session_active`, `in_use`, `confirm_needed`, `home_edition`, `not_supported`, `agent_offline`, `rdp_not_listening`, `no_route`) |

VM resolution: VM status via Proxmox (`/status/current`, caller's ticket); stopped or paused → `console`
(`vm_not_running`). Linked agent = the enabled agent whose `match_vm(agent.macs, vm_mac_index(ticket))` is this VM;
online with `rdp.tunnel` → `agent` route (Home → `console`, `home_edition`). Else `guest_ipv4s` + 1 s probes on 3389
→ `direct` with the first reachable IP; none → `console` (`no_rdp`). For `direct`, `signed_in` comes from
`GET /nodes/{node}/qemu/{vmid}/agent/get-users` (null on any error).

**`POST /desktop/sessions`** — body `{target, takeover?: false, ack_unknown_sessions?: false}`. Runs the preflight
again (fresh `rdp.status`, no cache) and answers the verdict's error if it isn't `ok`, except: `in_use` passes when
`takeover` is true; `confirm_needed` passes when `ack_unknown_sessions` is true. A VM `target.host` must be in the
guest IPs (`bad_host`). Response **201**:
```json
{ "session_id": "…", "token": "…", "ws_url": "ws://<host>:<port>/ws/desktop/<session_id>",
  "expires_in": 30, "route": "agent", "target": {…}, "preflight": {…} }
```
`ws_url`: scheme `ws`/`wss` from the request scheme, host from the request's `Host` header.

**`GET /desktop/sessions/{session_id}`** → `{session_id, state, reason, message, route, target, created_by,
created_at, connected_at, ended_at, bytes_to_target, bytes_from_target, rdp_user, cert: {pinned_sha256,
presented_sha256} | null, sessions: Session[] | null}` (`sessions` only for `session_active`). 404 after the 15 min
retention.

**`POST /desktop/sessions/{session_id}/heartbeat`** → `{state, reason}`. The caller must be admin and have the same
`username` as the creator (else 403, session untouched); a caller who is no longer admin → the session closes
`revoked` and 403.

**`DELETE /desktop/sessions/{session_id}?reason=viewer_closed|idle`** → 200 `{state: "closed", reason}`;
idempotent. Any admin may close any session.

**`POST /desktop/enable-rdp`** — body `{agent_id}` → runs `rdp.enable {include_current_user: false, firewall:
false}` (wait 20 s) → 200 the new `rdp.status`. 409 `agent_offline`, 400 `not_supported`, 502 `agent_error`.
`include_current_user` is false on purpose: the viewer doesn't change group membership.

**`POST /desktop/pins`** — body `{target_key, sha256}` → trusts a fingerprint the gateway saw for that key in the
last 10 min (else 409 `cert_not_observed`) → 200 `{target_key, sha256, subject, first_seen, trusted_by}`.

**`DELETE /desktop/pins?target_key=`** → 200 `{deleted: bool}` (cleanup after tests; audited).

#### 16.5.3 WebSockets
**`/ws/desktop/{session_id}`** (browser): accept; read the first PDU (§6.4 rules, 5 s, ≤ 8 KiB); decode; then:
1. Unknown session → error PDU `GENERAL` + http 404, close 1000.
2. Token wrong or reused, or the session no longer `created` → `GENERAL` + http 403 (close reason `token_rejected`,
   unless the session already closed with another reason, e.g. `expired` from the 30 s timer, which stays).
3. `preconnection_blob` present → `GENERAL` + http 400 (`failed`).
4. Mark `connecting`; extract `rdp_user` from the X.224 `Cookie: mstshash=` (≤ 64 printable chars, else null).
5. Open the stream (agent tunnel or direct TCP, 5 s); write the X.224 request; read the confirm (§6.4). RDP_NEG_FAILURE
   or a selected protocol without TLS (not 1, 2 or 8) → error PDU 2 with the confirm (`negotiation_failed`).
6. TLS over the stream (memory BIOs, as the spike's `TlsStream`, generalised to read/write any byte stream).
7. Pin: no pin → store it (`trusted_by` null) and go on; same → touch `last_seen`; different → remember the observed
   cert for 10 min, error PDU `GENERAL` + http 495 (`cert_mismatch`).
8. Response PDU: `x224_connection_pdu` = confirm, `server_cert_chain` = the chain as received, leaf first
   (`get_unverified_chain()` on 3.13+, else `[leaf]`), `server_addr` = `127.0.0.1:<port>` (agent) or `<host>:3389`.
9. `live`; relay both ways until a close; then `closed` and the matching reason.

**`/ws/agent/tunnel/{session_id}`** (agent): read `authorization` and `x-lpve-tunnel` headers; accept; agent creds
(`parse_bearer` + `verify_secret` + enabled) bad → close 4401; unknown or closed session → 4404; agent ≠ session's
agent or token wrong/reused → 4401; token older than 30 s → 4408; tunnel already paired → 4409. Else send text
`{"type":"paired"}` and hand the socket to the gateway's waiting future.

#### 16.5.4 Gateway errors → RDCleanPath error PDU (what the browser sees)

| Close reason | Error PDU |
|---|---|
| `token_rejected`, `expired` | `GENERAL` (1) + `http_status_code` 403 |
| unknown session | 1 + 404 |
| `revoked` (before live) | 1 + 401 |
| `session_active` | 1 + 423 |
| `cert_mismatch` | 1 + 495 |
| `unreachable`, `agent_offline`, `tunnel_failed` | `TARGET_UNREACHABLE` (103), `wsa_last_error` when known |
| `tls_failed` | `TLS_HANDSHAKE_FAILED` (105) |
| `negotiation_failed` | `NEGOTIATION_ERROR` (2) + the X.224 confirm |
| `failed` | 1 + 500 |

The frontend treats these as hints only: after any kind-4 error it reads `GET /desktop/sessions/{id}` for the real
`reason`.

#### 16.5.5 Session store (`desktop_store.py`, in memory, single process)
`DesktopSession` fields: `id`, `state`, `reason`, `message`, `route`, `target` (dict), `target_key`, `agent_id`,
`host`, `port`, `created_by` (username), `caller_session` (`proxmox|local|offline`), `created_at`, `connected_at`,
`ended_at`, `last_input` (monotonic), `last_heartbeat`, `bytes_to_target`, `bytes_from_target`, `rdp_user`,
`connect_token_hash`, `tunnel_token_hash`, `tunnel_future`, `cert_pinned`, `cert_presented`, `close_event`.
Indexes: live session by `target_key`, live sessions by creator. A background task (every 15 s) closes `created`
sessions after 30 s (`expired`), idle ones (30 min), 8 h ones, heartbeat-lost ones (180 s), and purges closed ones
after 15 min. Closing is one function `close(session, reason, message=None)` that is idempotent, wakes the relay, and
writes `desktop_close` (only for sessions that reached `connecting`).

#### 16.5.6 Rules the routes enforce
- One live session per `target_key`; `takeover` closes the old one with `taken_over` first.
- Three live sessions per creator → 429.
- D3: `blocking` non-empty → 409 `session_active`; checked at preflight, at POST, and by the agent in `rdp.tunnel`
  (job error `session_active` → close reason `session_active`, `sessions` kept on the session record).
- Direct path: `host` ∈ `guest_ipv4s` (link-local/loopback excluded), port 3389 only, Proxmox-ticket callers only.
- `rdp.tunnel` can't be started from `POST /agents/{id}/actions` (400 "started by the desktop routes only"); only
  `desktop_gateway` starts it with `hub.start_job`.

#### 16.5.7 Table `rdp_cert_pins` (`db_models.py`, created by `create_all`)

| Column | Type | Notes |
|---|---|---|
| `target_key` | String(160), primary key | `agent:<uuid>` / `vm:<node>/<vmid>` |
| `sha256` | String(64), not null | lower-case hex of the leaf DER |
| `subject` | String(256), null | leaf subject CN for display |
| `first_seen` | timestamptz, not null, default now | |
| `last_seen` | timestamptz, null | |
| `trusted_by` | String(128), null | null = first use; else the admin who trusted it |
| `trusted_at` | timestamptz, null | |

`desktop_store.py` offers `get_pin_store()` with a SQL implementation and an in-memory one (for the check script),
methods `get(key)`, `put(key, sha256, subject, trusted_by)`, `touch(key)`, `delete(key)`.

#### 16.5.8 Audit (`store.audit`, username = caller; `node`/`vmid` set for VM targets)

| Action | Details | When |
|---|---|---|
| `desktop_open` | `session_id, route, target_key, agent_id?, agent_name?, host?, port, rdp_user, cert_sha256, takeover` | `live` (success), or failure before `live` (status `failure`, `error_message` = reason) |
| `desktop_close` | `session_id, target_key, reason, duration_s, bytes_to_target, bytes_from_target` | Close of a session that reached `connecting` |
| `desktop_takeover` | `target_key, old_session_id, old_user, new_session_id` | POST with takeover |
| `desktop_cert_trust` | `target_key, old_sha256, new_sha256` | `POST /desktop/pins` |
| `desktop_pin_delete` | `target_key` | `DELETE /desktop/pins` |
| `desktop_enable_rdp` | `agent_id, agent_name, firewall: false, include_current_user: false, job_id` | `POST /desktop/enable-rdp` (status from the result) |
| `agent_action` | `audit_details(agent_id, "rdp.tunnel", {session_id})` (never the token); `rdp.enable` as today | Each tunnel job / enable |

Never: passwords, tokens, PDU contents, screen, keystrokes, clipboard. Audit failures never fail a request.

#### 16.5.9 Files (backend builder)
- `Modules/services/rdcleanpath.py` (new): the spike codec, ported as is (+ `detect`).
- `Modules/services/desktop_pure.py` (new, pure): target parsing/keys, token mint/hash/compare, state transitions,
  `blocking_sessions`, X.224 confirm parsing and `mstshash` extraction, reason → error-PDU table (§16.5.4), private-IP
  check, verdict computation from a preflight dict.
- `Modules/services/desktop_store.py` (new): sessions (§16.5.5) and the pin store.
- `Modules/services/desktop_gateway.py` (new): browser WS handler, stream adapters (agent tunnel socket, direct TCP),
  `TlsStream`, relay, timers.
- `Modules/routes/desktop.py` (new): the REST routes, both WebSockets, preflight assembly, audit.
- `Modules/database/db_models.py`: `RdpCertPin`.
- `Modules/services/agents_pure.py`: `rdp.tunnel` in `WINDOWS_ONLY` + validation (§16.1 regexes); `rdp.enable` accepts
  `firewall` (default true); `_AGENT_DEADLINES_S["rdp.tunnel"]` so the deadline is 30 s; `audit_details` for
  `rdp.tunnel` = `{agent_id, action, session_id}`.
- `Modules/routes/agents.py`: `run_action` refuses `rdp.tunnel`.
- `Modules/services/agent_hub.py`: `handle_frame` keeps an error's `sessions` list (≤ 20 items) in `job.error`.
- `Modules/services/app_auth_pure.py`: `"/desktop"` in `APP_SESSION_PREFIXES`.
- `main.py`: **only** `from Modules.routes.desktop import router as desktop_router` next to the other router imports
  and `app.include_router(desktop_router)  # Remote Desktop (docs/REMOTE_DESKTOP_DESIGN.md §16)` after the
  `app_auth_router` line. Nothing else in `main.py`.
- `.claude/scripts/check_desktop.py` (new) and `.claude/scripts/fixtures/rdp/{request,response,server_leaf}.der`
  (copied from the spike's `captures/`).
- No new dependency.

#### 16.5.10 Backend checks expected (`check_desktop.py`, TestClient + fakes, no Proxmox, no DB, no port 8000)
- Codec: decode `request.der` (version 3390, `proxy_auth` = `spike-token`, X.224 41 bytes); re-encode `response.der`
  byte for byte from its decoded fields; error PDUs round-trip; leftovers and wrong version rejected.
- Auth: no/bad ticket 401; non-admin 403; `LPVE:` admin allowed for agent targets, 403 `needs_proxmox` for VM targets.
- Preflight/POST verdicts with a fake hub and fake `rdp.status`: Home, RDP off, not listening, offline, old agent,
  Active console user, Active non-ours RDP, Active ours (`in_use` → takeover), Disconnected only (ok), direct with and
  without signed-in users, no route.
- Tokens: single use, 30 s expiry, wrong session; tunnel: wrong agent 4401, reused token 4401, late 4408, second
  tunnel 4409, unknown session 4404.
- Gateway end to end with a fake agent (a test client on the tunnel route) and a local `ssl` server with a
  self-signed cert answering X.224: bytes both ways; `destination` ignored; pin first use; mismatch → 495 + no relay;
  trust → next session passes; `cert_not_observed`.
- Closes: idle, max duration, heartbeat lost, caller loses admin, DELETE, agent tunnel drop → `agent_offline`.
- `rdp.tunnel` via `/agents/{id}/actions` → 400.
- Audit rows present with the fields above and no token/password strings anywhere in them.

### 16.6 Frontend contract

#### 16.6.1 Dependencies and build
- `package.json` dependencies: `"@devolutions/iron-remote-desktop": "0.12.0"`,
  `"@devolutions/iron-remote-desktop-rdp": "0.8.0"` (exact); `package-lock.json` updated by `npm install`.
- `vite.config.mjs`: add `optimizeDeps: { exclude: ['@devolutions/iron-remote-desktop-rdp'] }` and
  `build.chunkSizeWarningLimit: 8000`. No WASM plugin.
- `npx tsc --noEmit` stays at 0 errors; `npm run build` succeeds and the IronRDP code is in a separate lazy chunk
  (not in the main entry).

#### 16.6.2 The page and `main.tsx`
- URLs: `/?desktop=agent&agent=<id>&name=<name>` and `/?desktop=vm&node=<node>&vmid=<vmid>&name=<name>`.
- `main.tsx`: next to the console branch, parse `desktop`; when valid render
  `<Suspense fallback={null}><DesktopPage target={…} /></Suspense>` with
  `const DesktopPage = lazy(() => import('./Components/Desktop/DesktopPage'))`. No `QueryClientProvider` (like the
  console). Nothing else changes in `main.tsx`.
- `DesktopPage` calls `startTicketRenewal()` (from `api.ts`) on mount and stops it on unmount; calls `markActive()`
  (from `idleLogout.ts`) on input in the screen, at most every 30 s, so the main tab's idle logout sees the activity.
- Document title: `Desktop · <name>`.

#### 16.6.3 The engine seam
`src/Components/Desktop/rdpEngine.ts` (types only, no IronRDP import):
```ts
export interface RdpConnectOptions {
  wsUrl: string; token: string; username: string; password: string; domain: string;
  destination: string; width: number; height: number;
}
export interface RdpRdcleanpathDetails { errorCode?: number; httpStatusCode?: number; wsaErrorCode?: number; tlsAlertCode?: number }
export interface RdpConnectError { kind: number; message: string; rdcleanpath?: RdpRdcleanpathDetails }
export interface RdpSession { width: number; height: number; ended: Promise<{ reason: string }> }
export interface RdpEngine {
  connect(o: RdpConnectOptions): Promise<RdpSession>;   // rejects with RdpConnectError
  ctrlAltDel(): void; metaKey(): void; setScale(mode: 'fit' | 'real'): void;
  setClipboard(on: boolean): void; focus(): void; shutdown(): void; dispose(): void;
}
export type CreateEngine = (host: HTMLElement) => Promise<RdpEngine>;
```
`src/Components/Desktop/ironEngine.ts` exports `createEngine: CreateEngine` and is the **only** file that imports
`@devolutions/*`. `DesktopPage` loads it with `await import('./ironEngine')` only when the user clicks Connect (so a
console fallback never downloads the 2.2 MB chunk). Inside `createEngine`:
- `import '@devolutions/iron-remote-desktop'` (registers the element) and `Backend, init, displayControl,
  clientName, legacyGraphics` from `-rdp`; `await init('INFO')` once per page (module-level promise; StrictMode runs
  effects twice).
- `document.createElement('iron-remote-desktop')`, `el.module = Backend` **before** `host.appendChild(el)`,
  attributes `scale="fit"`, `verbose="false"`, `flexcenter="true"`; resolve on the `ready` event with
  `detail.irgUserInteraction`.
- `connect`: `ui.setEnableClipboard(window.isSecureContext)`; `ui.configBuilder().withUsername().withPassword()
  .withDestination().withProxyAddress(wsUrl).withServerDomain(domain).withAuthToken(token).withDesktopSize({width,
  height}).withExtension(displayControl(true)).withExtension(clientName('LPVE-WEB'))
  .withExtension(legacyGraphics(true)).build()`; `await ui.connect(config)`; `ui.setVisibility(true)`;
  `ended` = `info.run()` mapped to `{reason: term.reason()}`. An `IronError` maps to `RdpConnectError` with
  `kind()`, `backtrace()` as message, `rdcleanpathDetails?.()`.
- `setScale('fit')` → `ui.setScale(1)`, `'real'` → `ui.setScale(3)` [verified p0].
- `destination` = `<agent hostname or VM name>:<port>` (the gateway ignores it).
- Width/height: the screen host's size in CSS pixels at connect, clamped to 800×600 … 3840×2160, width rounded down to
  an even number. No resize after connect (phase 2).
- `IronErrorKind` (use the package's enum, not numbers): 0 General, 1 WrongPassword, 2 LogonFailure, 3 AccessDenied,
  4 RDCleanPath, 5 ProxyConnect, 6 NegotiationFailure (2 and 4 seen in phase 0; check the rest against the 0.12.0
  typings).

#### 16.6.4 Page states
`loading` (preflight) → `blocked` (a card, §16.6.5) or `credentials` → `connecting` → `connected` → `ended`
(reason text + Reconnect, which goes back to `credentials`). `connecting` shows status lines: "Creating session…",
"Opening the tunnel…", "Signing in…".

#### 16.6.5 Pre-flight card (from `GET /desktop/preflight`)

| `verdict` / data | Card |
|---|---|
| `route: console` | Notice by `console_reason` + "Open the console" (`location.replace('/?console=<vmid>&node=&name=')`) |
| `home_edition` | "Windows Home can't host Remote Desktop." (+ console button for a VM) |
| `not_supported` | "Update the agent to 2.6.0 or later to use Remote Desktop." |
| `agent_offline` | "The agent is offline." + Retry |
| `rdp_disabled` | "Remote Desktop is off on <name>." + **"Enable Remote Desktop (local only)"** (when `can_enable_rdp`) → `POST /desktop/enable-rdp` → preflight again. Text under it: "Turns on the Remote Desktop service without opening the firewall; only the agent's tunnel can reach it." |
| `rdp_not_listening` | "Remote Desktop is on but not listening (is the Remote Desktop Services service running?)." + Retry |
| `session_active` | Refused: one line per blocking session: "<user> is active at the console" / "<user> is connected over RDP from <client_name> (<client_addr>)", "(locked)" when `locked`. "Remote Desktop would take over or disconnect it. Try again when they're done." + Retry |
| `in_use` | "<by> is viewing this machine (since <time>)." + **"Take over"** → `ConfirmActionDialog` ("<by>'s viewer will be disconnected. This is recorded in the audit log.") → POST with `takeover: true` |
| `confirm_needed` | Warning: "Can't tell whether these users are active: <list>" (or "Can't check who is signed in (no agent).") + checkbox "Connect anyway" that sets `ack_unknown_sessions` |
| `ok` | Credentials form; informational lines: Disconnected sessions ("<user> has a disconnected session; signing in as <user> resumes it"), the pinned fingerprint (first 16 hex + full in `title`), or "First connection: the certificate will be remembered." |

#### 16.6.6 Credentials, connect and errors
- Form: `#desktop-user` (username), `#desktop-domain` (optional), `#desktop-password`, button "Connect";
  `autocomplete="off"` on the form; the password field `autocomplete="new-password"`. Note: "Microsoft accounts use
  their password, not the PIN."
- Connect: `POST /desktop/sessions` → `engine.connect({wsUrl: ws_url, token, …})`. The password is cleared from state
  right after `connect` resolves **or** rejects (username and domain stay for Reconnect).
- Heartbeat: `POST /desktop/sessions/{id}/heartbeat` every 60 s from `connecting` until `ended`; a 403/401 → end with
  `revoked`.
- Leaving: on `pagehide` call `engine.shutdown()`; the browser WS closing makes the backend close the session with
  `viewer_closed` (`sendBeacon` can only POST, so no DELETE here). The toolbar's Disconnect calls `engine.shutdown()`
  and also sends `DELETE /desktop/sessions/{id}?reason=viewer_closed`.
- Own idle timer: 30 min without input in the screen → `engine.shutdown()` + `DELETE …?reason=idle`.
- Error mapping:

| Engine outcome | Shown |
|---|---|
| kind LogonFailure / WrongPassword | "Wrong user name or password, or this account may not sign in over Remote Desktop." (stay on the form) |
| kind AccessDenied | "This account isn't allowed to use Remote Desktop (add it to Remote Desktop Users)." |
| kind RDCleanPath | `GET /desktop/sessions/{id}` → the reason's text (§16.2); `cert_mismatch` → `CertTrustDialog` showing pinned vs presented SHA-256 with "Trust new certificate" (`POST /desktop/pins`, then back to the form); `session_active` → the refused card from the record's `sessions`. If the GET fails, map `httpStatusCode`: 403 → `expired`, 423 → `session_active`, 495 → `cert_mismatch`; `errorCode` 103 → `unreachable`, 105 → `tls_failed`, 2 → `negotiation_failed` |
| kind ProxyConnect | "Can't reach the backend's desktop relay." |
| kind NegotiationFailure | `negotiation_failed` text |
| `ended.reason` contains "Another user connected to the server" | `taken_over` text |
| `ended` otherwise | `GET /desktop/sessions/{id}` → reason text; fallback `target_closed` |

#### 16.6.7 Toolbar and screen
- Toolbar (top, one line): name + state dot; Ctrl+Alt+Del (`engine.ctrlAltDel()`); Windows key (`engine.metaKey()`);
  Scale toggle Fit / 1:1; Clipboard indicator: on in a secure context ("Clipboard sync on"), else disabled with title
  "Clipboard sync needs HTTPS or localhost"; Full screen (Fullscreen API on the page's root element); Disconnect.
  Icon buttons with `aria-label` and `title`, like the console page.
- **Plain-HTTP band** above the toolbar when `ws_url` starts with `ws:` and its host isn't `localhost`, `127.0.0.1` or
  `[::1]`: "This connection isn't encrypted: the screen and your keystrokes cross the network in clear text."
- Admin-only: the page itself checks `localStorage.role === 'admin'` and otherwise shows "Remote Desktop is for
  admins" (the backend enforces it anyway).
- CSS: `src/CSS/desktop.css` (imported by `DesktopPage`), class prefix `.lp-desktop-`; theme through the existing
  palette variables (no `dark:` variants); the screen area is black in both themes.

#### 16.6.8 Entry points
- **VM ⋮** (`MoreActionsMenu.tsx`), Windows VMs, **admins only** (hidden otherwise): running → item "Remote Desktop"
  opens `openDesktop({kind:'vm', node, vmid, name})`; stopped or paused → same label, hint "VM is not running: opens
  the console", opens `openProxmoxConsole(node, vmid, name)`. The "coming soon" item goes away.
- **Agents table ⋮** (`AgentsTable.tsx` `menuItems`), admins, Windows agents: "Remote desktop…" enabled when online
  and `hasCap(a, 'rdp.tunnel')`; online without the capability → disabled, hint "Needs agent 2.6.0 on Windows Pro or
  later"; offline → disabled, hint "Agent offline".
- **`RdpCard`**: title "Windows RDP settings" (also its entry in `AgentExpandedRow`); an "Open remote desktop" button
  (admin, online, `rdp.tunnel`); read-only lines for edition, listening and the session list (user, state, protocol,
  client); `RdpStatus` in `agentsApi.ts` gains the §16.4.3 fields as optional.
- `src/Components/Desktop/openDesktop.ts`: `openDesktop(target)` builds the URL and `window.open(url, '_blank',
  'noopener')`, like `openProxmoxConsole`.

#### 16.6.9 Files (frontend builder)
New: `src/Components/Desktop/{DesktopPage.tsx, PreflightCard.tsx, CredentialsForm.tsx, DesktopToolbar.tsx,
CertTrustDialog.tsx, desktopApi.ts, rdpEngine.ts, ironEngine.ts, openDesktop.ts}`, `src/CSS/desktop.css`,
`.claude/scripts/ui_desktop.py`. Edited: `src/main.tsx`, `MoreActionsMenu.tsx`, `Agents/AgentsTable.tsx`,
`Agents/AgentExpandedRow.tsx`, `Agents/cards/RdpCard.tsx`, `Agents/agentsApi.ts`, `package.json`,
`package-lock.json`, `vite.config.mjs`. `desktopApi.ts` holds the types of §16.5.2, the reason and code texts of
§16.2, and the REST calls (through the shared axios `api`).

#### 16.6.10 Playwright plan (`.claude/scripts/ui_desktop.py`, Python Playwright, mocked backend)
- Vite dev server on **5185** (`npx vite --port 5185 --strictPort`; stop it afterwards). Every request to
  `localhost:8000` is fulfilled by `page.route` (like `ui_offline_login.py`). The fake RDP engine: `page.route`
  on `**/src/Components/Desktop/ironEngine.ts*` fulfils a small ES module (content type `text/javascript`)
  exporting `createEngine` with a scripted `RdpEngine` (resolve, reject with a given kind/details, end with a given
  reason), so no WASM loads and nothing is added to the production code.
- One run with the **real** engine: the mocked POST returns a `ws_url` pointing at a tiny WebSocket server started by
  the script (127.0.0.1, a free port ≠ 8000/8001) that answers the first PDU with prepared RDCleanPath error PDUs
  (`GENERAL`+403, 103, 105) → the right texts. (A `Proxy` on `window.WebSocket` worked for noVNC; whether the WASM
  client goes through `window.WebSocket` is unverified, so use the real server.) This also proves the lazy chunk and
  `init()` load under Vite 4.
- Cases: each pre-flight card of §16.6.5; enable-RDP button → preflight reloads; takeover confirm sends
  `takeover: true`; confirm-needed checkbox sends `ack_unknown_sessions`; credentials required; password cleared after
  success and after failure; each error-mapping row of §16.6.6; cert dialog → `POST /desktop/pins` with the presented
  fingerprint; heartbeat every 60 s (clock control) and 403 → `revoked`; Disconnect sends DELETE; plain-HTTP band
  shown for `ws://10.0.0.5:8000/…` and hidden for `ws://localhost:8000/…`; non-admin sees the refusal.
- Entry points on the dashboard (mocked `/vms` and `/agents`): VM ⋮ for running/stopped Windows VMs and for
  non-admins; Agents ⋮ enabled/disabled hints; `RdpCard` button. Check the opened URL (stub `window.open`).
- Keyboard: tab order through the card and the form; Esc closes dialogs. When a test types into the remote screen,
  use `keyboard.press('Shift+KeyA')`, not `keyboard.type`.
- `npx tsc --noEmit` 0 and `npm run build` pass.

### 16.7 Ownership

| Builder | May create or edit | Must not touch |
|---|---|---|
| **Agent** | `agent/lpve_agent/{rdp_pure.py, rdp_tunnel.py, win_session.py, params.py, agent.py, __init__.py}`, `agent/lpve_agent/actions/{windows.py, __init__.py}`, `agent/tests/test_rdp.py` | everything outside `agent/`; the exe build output |
| **Backend** | `backend/Modules/services/{rdcleanpath.py, desktop_pure.py, desktop_store.py, desktop_gateway.py, agents_pure.py, agent_hub.py, app_auth_pure.py}`, `backend/Modules/routes/{desktop.py, agents.py}`, `backend/Modules/database/db_models.py`, `.claude/scripts/check_desktop.py`, `.claude/scripts/fixtures/rdp/*` | everything outside those; in **`backend/main.py` only the two lines of §16.5.9** |
| **Frontend** | the files of §16.6.9 | everything outside `frontend/` except `.claude/scripts/ui_desktop.py`; in **`src/main.tsx` only the lazy import and the `?desktop=` branch** |
| Coordinator (after the build) | `docs/*.md`, `CLAUDE.md`, `README.md`, `.claude/HANDOFF.md`, the live test, the exe build, commits | – |

Shared files: `backend/main.py` (backend: router import + include, nothing else) and `frontend/src/main.tsx`
(frontend: the page branch, nothing else). No file has two owners. Nobody commits; the coordinator stages by path.

### 16.8 Done criteria
- **Agent:** `cd agent && .venv/Scripts/python -m pytest` green (existing + `test_rdp.py`); `pyflakes` clean;
  version 2.6.0; nothing state-changing run on the workstation.
- **Backend:** `check_desktop.py` all OK; `check_agents.py`, `check_agent_settings.py`, `check_ssh_relay.py` still
  pass; import smoke test (`DATABASE_URL=postgresql+asyncpg://u:p@127.0.0.1:1/x python -c "import main"`); nothing
  bound to 8000.
- **Frontend:** `ui_desktop.py` all OK; `tsc` 0; `npm run build` with IronRDP only in a lazy chunk; nothing bound to
  5173.
- **Integration (coordinator):** throwaway backend on 8001 + test frontend + agent 2.6.0 exe on the VM → §10 live list.
