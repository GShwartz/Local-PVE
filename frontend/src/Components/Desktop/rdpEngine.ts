/*
 * The seam between the desktop page and the RDP client (docs/REMOTE_DESKTOP_DESIGN.md §16.6.3).
 * Types only: nothing here imports IronRDP. `ironEngine.ts` is the one implementation, loaded
 * with a dynamic import when the user clicks Connect; tests replace it with a scripted fake.
 */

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

/**
 * IronRDP's `IronErrorKind` values. The package declares the enum in its typings but doesn't export
 * it at run time, so the numbers live here; `ironEngine.ts` checks them against the 0.12.0 typings
 * at compile time.
 */
export const RDP_ERROR_KIND = {
  General: 0,
  WrongPassword: 1,
  LogonFailure: 2,
  AccessDenied: 3,
  RDCleanPath: 4,
  ProxyConnect: 5,
  NegotiationFailure: 6,
} as const;

export const isRdpConnectError = (e: unknown): e is RdpConnectError =>
  typeof e === 'object' && e !== null && typeof (e as RdpConnectError).kind === 'number';

/** Desktop size at connect: the screen's CSS size, clamped to 800×600 … 3840×2160, width even. */
export const clampDesktopSize = (width: number, height: number) => {
  const w = Math.min(3840, Math.max(800, Math.floor(width)));
  const h = Math.min(2160, Math.max(600, Math.floor(height)));
  return { width: w - (w % 2), height: h };
};
