/*
 * The IronRDP implementation of the engine seam (rdpEngine.ts). The only file that imports
 * @devolutions/*: DesktopPage loads it with `await import('./ironEngine')` when the user clicks
 * Connect, so the ~5.9 MB (2.2 MB gzip) WASM chunk never loads for a pre-flight card or a
 * console fallback. Pinned: iron-remote-desktop 0.12.0, iron-remote-desktop-rdp 0.8.0.
 */
import '@devolutions/iron-remote-desktop'; // registers <iron-remote-desktop>
import type { IronError, IronErrorKind, UserInteraction } from '@devolutions/iron-remote-desktop';
import { Backend, clientName, displayControl, init, legacyGraphics } from '@devolutions/iron-remote-desktop-rdp';
import { RDP_ERROR_KIND, type CreateEngine, type RdpConnectError, type RdpEngine } from './rdpEngine';

// The enum isn't exported at run time: check our numbers against its typings (a mismatch fails tsc).
const kindsMatch: {
  [K in keyof typeof RDP_ERROR_KIND]: K extends keyof typeof IronErrorKind ? (typeof IronErrorKind)[K] : never
} = RDP_ERROR_KIND;
void kindsMatch;

/** The client name our viewer gives Windows; the agent's session detector treats it as ours. */
const CLIENT_NAME = 'LPVE-WEB';
// UserInteraction.setScale takes the package's ScreenScale enum (not exported): Fit = 1, Real = 3.
const SCALE = { fit: 1, real: 3 } as const;

// WASM init once per page (React StrictMode runs effects twice).
let initPromise: Promise<void> | null = null;
const initOnce = () => {
  initPromise ??= init('INFO').catch((e) => { initPromise = null; throw e; });
  return initPromise;
};

const isIronError = (e: unknown): e is IronError =>
  typeof e === 'object' && e !== null && typeof (e as IronError).kind === 'function';

const toConnectError = (e: unknown): RdpConnectError => {
  if (isIronError(e)) {
    const d = e.rdcleanpathDetails?.();
    let message = '';
    try { message = e.backtrace(); } catch { /* no backtrace */ }
    return {
      kind: e.kind(),
      message,
      ...(d ? {
        rdcleanpath: {
          errorCode: d.errorCode, httpStatusCode: d.httpStatusCode, wsaErrorCode: d.wsaErrorCode, tlsAlertCode: d.tlsAlertCode,
        },
      } : {}),
    };
  }
  return { kind: RDP_ERROR_KIND.General, message: e instanceof Error ? e.message : String(e) };
};

export const createEngine: CreateEngine = async (host) => {
  await initOnce();
  // Created imperatively: React 18 would set `module` as a string attribute, but the component needs the
  // Backend object as a property, set before the element connects.
  const el = document.createElement('iron-remote-desktop') as HTMLElement & { module?: unknown };
  el.module = Backend;
  el.setAttribute('scale', 'fit');
  el.setAttribute('verbose', 'false');
  el.setAttribute('flexcenter', 'true');
  const ui = await new Promise<UserInteraction>((resolve) => {
    el.addEventListener('ready', (e) => resolve((e as CustomEvent).detail.irgUserInteraction as UserInteraction), { once: true });
    host.appendChild(el);
  });

  let disposed = false;
  const engine: RdpEngine = {
    async connect(o) {
      ui.setEnableClipboard(window.isSecureContext);
      const config = ui.configBuilder()
        .withUsername(o.username)
        .withPassword(o.password)
        .withDestination(o.destination)
        .withProxyAddress(o.wsUrl)
        .withServerDomain(o.domain)
        .withAuthToken(o.token)
        .withDesktopSize({ width: o.width, height: o.height })
        .withExtension(displayControl(true))
        .withExtension(clientName(CLIENT_NAME))
        // GFX stalls on Windows build 26300 (design §11): always the legacy pipeline.
        .withExtension(legacyGraphics(true))
        .build();
      let info;
      try {
        info = await ui.connect(config);
      } catch (e) {
        throw toConnectError(e);
      }
      ui.setVisibility(true);
      const ended = info.run().then(
        (term) => ({ reason: term.reason() }),
        (e) => ({ reason: toConnectError(e).message || 'The session failed.' }),
      );
      return { width: info.initialDesktopSize.width, height: info.initialDesktopSize.height, ended };
    },
    ctrlAltDel: () => ui.ctrlAltDel(),
    metaKey: () => ui.metaKey(),
    setScale: (mode) => ui.setScale(SCALE[mode] as unknown as Parameters<UserInteraction['setScale']>[0]),
    setClipboard: (on) => ui.setEnableClipboard(on),
    focus: () => {
      // The component's focusable canvas lives in its shadow root.
      const target = (el.shadowRoot?.querySelector('canvas') as HTMLElement | null) ?? el;
      target.focus({ preventScroll: true });
    },
    shutdown: () => {
      try { ui.shutdown(); } catch { /* not connected */ }
    },
    dispose: () => {
      if (disposed) return;
      disposed = true;
      try { ui.shutdown(); } catch { /* not connected */ }
      el.remove();
    },
  };
  return engine;
};
