import axios from 'axios';

interface RefreshResponse {
  ticket: string;
  csrf_token: string;
}

// Backend address, set at build time with VITE_API_BASE. `npm run dev` leaves it unset, so it
// stays http://localhost:8000. The Docker build uses `/api`: the page's own nginx proxies it to
// the backend, so the browser sees a single origin (no CORS, works from any machine).
export const API_BASE = (import.meta.env.VITE_API_BASE || 'http://localhost:8000').replace(/\/+$/, '');

/** WebSocket base for API_BASE: absolute ws:// or wss://, also when API_BASE is a relative path. */
export const wsBase = (): string =>
  new URL(API_BASE, window.location.href).href.replace(/\/+$/, '').replace(/^http/, 'ws');

const api = axios.create({
  baseURL: API_BASE,
});

// Request interceptor: inject auth params from localStorage
api.interceptors.request.use((config) => {
  const ticket = localStorage.getItem('ticket');
  const csrf_token = localStorage.getItem('csrf_token');
  if (ticket && csrf_token) {
    config.params = { ...(config.params as Record<string, unknown>), ticket, csrf_token };
  }
  return config;
});

// Several requests can fail together: send one logout.
let logoutSent = false;

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;

    // Skip interceptor for auth endpoints to avoid loops
    if (
      !error.response ||
      error.response.status !== 401 ||
      originalRequest._retry ||
      originalRequest.url === '/login' ||
      originalRequest.url === '/auth/refresh' ||
      originalRequest.url === '/auth/renew'
    ) {
      return Promise.reject(error);
    }

    // The ticket has expired (renewal keeps it fresh while the app is open, so this means the
    // computer slept or the tab was closed past the 2-hour lifetime). Log out: the old
    // /auth/refresh fallback logged in as the shared app account, which silently turned a real
    // Proxmox user (e.g. gil@pve) into someone else with other permissions.
    originalRequest._retry = true;
    if (!logoutSent) {
      logoutSent = true;
      window.dispatchEvent(new CustomEvent('auth:logout', { detail: { reason: 'expired' } }));
      window.setTimeout(() => { logoutSent = false; }, 2000);
    }
    return Promise.reject(error);
  },
);

// ── Ticket renewal ───────────────────────────────────────────────────────────
// Proxmox tickets expire 2 hours after they were issued. Trading a still-valid ticket for a fresh one
// (POST /auth/renew) keeps the session alive without stored admin credentials, the same way the
// Proxmox web UI does. Renew on start, every RENEW_EVERY_MS, and when the tab becomes visible again
// after a while (background timers can be throttled). An agents-only app session token (`LPVE:`, same
// `ticket` slot) is renewed by the same call: the backend keeps it alive and returns it unchanged.

const RENEW_EVERY_MS = 25 * 60 * 1000;

const renewTicket = async (): Promise<void> => {
  if (!localStorage.getItem('ticket')) return;
  try {
    const { data } = await api.post<RefreshResponse>('/auth/renew');
    localStorage.setItem('ticket', data.ticket);
    localStorage.setItem('csrf_token', data.csrf_token);
    window.dispatchEvent(
      new CustomEvent('auth:refreshed', {
        detail: { ticket: data.ticket, csrf_token: data.csrf_token, silent: true },
      }),
    );
  } catch {
    // Expired or offline: the next API call's 401 handling decides what happens.
  }
};

/** Start renewing the Proxmox ticket in the background. Returns a stop function. */
export const startTicketRenewal = (): (() => void) => {
  let last = 0;
  const run = () => {
    last = Date.now();
    void renewTicket();
  };
  const onVisible = () => {
    if (document.visibilityState === 'visible' && Date.now() - last > RENEW_EVERY_MS) run();
  };
  run();
  const timer = window.setInterval(run, RENEW_EVERY_MS);
  document.addEventListener('visibilitychange', onVisible);
  return () => {
    window.clearInterval(timer);
    document.removeEventListener('visibilitychange', onVisible);
  };
};

export default api;
