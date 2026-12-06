import { useState, useEffect, lazy, Suspense } from 'react';
import { useQuery, useQueryClient, keepPreviousData } from '@tanstack/react-query';
import api, { startTicketRenewal } from './src/api';
import { startIdleLogout, clearActivity } from './src/idleLogout';
import Navbar from './src/Components/Layout/Navbar';
import Sidebar, { Page } from './src/Components/Layout/Sidebar';
import MachinesTable from './src/Components/TableComponents/MachinesTable';
import LoginError from './src/Components/LoginError';
import Login from './src/Components/Login';
import CreateVMModal from './src/Components/Layout/CreateVMModal';
import CreateK8sModal from './src/Components/Layout/CreateK8sModal';
import CreateLXCModal from './src/Components/Layout/CreateLXCModal';
import DeployAppModal from './src/Components/Layout/DeployAppModal';
import { Alert } from './src/Components/Alerts';
import UserManagementView from './src/Components/UserManagement/UserManagementView';
import AuditLogView from './src/Components/AuditLog/AuditLogView';
import SettingsView from './src/Components/Settings/SettingsView';
import IntegrationsView from './src/Components/Integrations/IntegrationsView';
import FirewallAdminView from './src/Components/Firewall/FirewallAdminView';
import AgentsPage from './src/Components/Agents/AgentsPage';
// Lazy: markdown-it and the pages load only when the Documentation page opens.
const DocsPage = lazy(() => import('./src/Components/Docs/DocsPage'));
const PveAdminRouter = lazy(() => import('./src/Components/PveAdmin/PveAdminRouter'));
import AgentsTable from './src/Components/Agents/AgentsTable';
import ContainersTable from './src/Components/Containers/ContainersTable';
import DashboardViewSwitch, { useDashboardView } from './src/Components/Agents/DashboardViewSwitch';
import './src/CSS/agents.css';
import { Auth, VM } from './src/types';
import { isAgentsOnly, SESSION_KEY, sessionKind } from './src/mode';
import { ADMIN_PAGES, clearAccess, PERMISSIONS_KEY, refreshAccess, useAccess } from './src/access';
import './src/CSS/offline-login.css';

/** Sign out on the server too: an app session token (agents-only sign-in) is revoked; for a Proxmox ticket
 *  (which can't be revoked) the server forgets a legacy sign-in's record of it. */
const revokeSession = () => {
  if (localStorage.getItem('ticket')) void api.post('/auth/logout').catch(() => undefined);
};
const AUTH_KEYS = ['ticket', 'csrf_token', 'username', 'role', 'user_dir', SESSION_KEY, PERMISSIONS_KEY];

// Pages that need Proxmox: hidden in an agents-only session (no Proxmox ticket).
const PVE_PAGES: Page[] = ['firewall', 'integrations', 'pveadmin'];

const NODE = 'pve';

// Below this width the sidebar starts collapsed and opens over the content instead of
// taking space from it.
const NARROW_QUERY = '(width < 1024px)';
const isNarrowNow = () => typeof window !== 'undefined' && window.matchMedia(NARROW_QUERY).matches;

const pageTitles: Record<Page, string> = {
  dashboard:    'Dashboard',
  users:        'User Management',
  audit:        'Audit Log',
  integrations: 'Integrations',
  settings:     'Settings',
  firewall:     'Firewall',
  agents:       'Agents',
  docs:         'Documentation',
  pveadmin:     'PVE Management',
};

const fetchVMs = async (node: string): Promise<VM[]> => {
  const { data } = await api.get<VM[]>(`/vms/${node}`);
  return data;
};

function App() {
  const [auth, setAuth] = useState<Auth | null>(null);
  const [logoutNotice, setLogoutNotice] = useState<string | null>(null);
  const [loginError, setLoginError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);
  const [isCreateK8sModalOpen, setIsCreateK8sModalOpen] = useState(false);
  const [isCreateLXCOpen, setIsCreateLXCOpen] = useState(false);
  const [isDeployAppModalOpen, setIsDeployAppModalOpen] = useState(false);

  const closeAllModals = () => {
    setIsCreateModalOpen(false);
    setIsCreateK8sModalOpen(false);
    setIsCreateLXCOpen(false);
    setIsDeployAppModalOpen(false);
  };

  const [alerts, setAlerts] = useState<Alert[]>([]);
  const [alertHistory, setAlertHistory] = useState<Alert[]>([]);
  const [_selectedVMId, setSelectedVMId] = useState<number | null>(null);
  // `?doc=<page>` (a Documentation link opened in a new tab, or a reload there) opens the Documentation page.
  const [activePage, setActivePage] = useState<Page>(() => (new URLSearchParams(window.location.search).has('doc') ? 'docs' : 'dashboard'));
  const [dashboardView, setDashboardView] = useDashboardView();
  const [isNarrow, setIsNarrow] = useState(isNarrowNow);
  // Agents-only session (local account, or a remembered login while Proxmox was down): no Proxmox ticket.
  const [session, setSession] = useState(sessionKind);
  const agentsOnly = isAgentsOnly(session);
  const [proxmoxBack, setProxmoxBack] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(() => !isNarrowNow());

  // Crossing the breakpoint (e.g. dragging the window edge) collapses or restores the sidebar.
  useEffect(() => {
    const mq = window.matchMedia(NARROW_QUERY);
    const onChange = (e: MediaQueryListEvent) => { setIsNarrow(e.matches); setSidebarOpen(!e.matches); };
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  // Overlay sidebar: Esc closes it.
  const sidebarOverlay = isNarrow && sidebarOpen;
  useEffect(() => {
    if (!sidebarOverlay) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') setSidebarOpen(false); };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [sidebarOverlay]);
  // After picking something in the overlay sidebar, get it out of the way.
  const closeOverlay = () => { if (isNarrow) setSidebarOpen(false); };

  // Restore auth from localStorage on mount
  useEffect(() => {
    const ticket = localStorage.getItem('ticket');
    const csrf_token = localStorage.getItem('csrf_token');
    if (ticket && csrf_token) {
      const username = localStorage.getItem('username') ?? undefined;
      const role = (localStorage.getItem('role') as Auth['role']) ?? 'viewer';
      const user_dir = localStorage.getItem('user_dir') ?? undefined;
      setAuth({ ticket, csrf_token, username, role, user_dir });
    }
  }, []);

  // Listen for auth events from the API interceptor
  useEffect(() => {
    const onLogout = (e: Event) => {
      revokeSession();
      AUTH_KEYS.forEach(k => localStorage.removeItem(k));
      clearAccess();
      clearActivity();
      setAuth(null);
      const idle = (e as CustomEvent).detail?.reason === 'idle';
      const msg = idle ? 'You were signed out after 30 minutes without activity.' : 'Your session expired. Sign in again to continue.';
      setLogoutNotice(msg); // the login page shows it; the navbar alert line isn't on screen then
      addAlert(msg, 'warning');
    };
    const onRefreshed = (e: Event) => {
      const { ticket, csrf_token, silent } = (e as CustomEvent).detail;
      setAuth(prev => prev ? { ...prev, ticket, csrf_token } : prev);
      if (!silent) addAlert('Session refreshed automatically.', 'info');
    };
    window.addEventListener('auth:logout', onLogout);
    window.addEventListener('auth:refreshed', onRefreshed);
    return () => {
      window.removeEventListener('auth:logout', onLogout);
      window.removeEventListener('auth:refreshed', onRefreshed);
    };
  }, []);

  // Keep the Proxmox ticket fresh while logged in (tickets expire after 2 hours).
  const isLoggedIn = !!auth;
  // Role and permissions: ask the backend again at start (an admin may have changed them since the sign-in).
  useEffect(() => {
    if (isLoggedIn) void refreshAccess();
  }, [isLoggedIn]);
  useEffect(() => (isLoggedIn ? startTicketRenewal() : undefined), [isLoggedIn]);
  // Log out after 30 minutes without any interaction (in any open tab).
  useEffect(() => (isLoggedIn
    ? startIdleLogout(() => window.dispatchEvent(new CustomEvent('auth:logout', { detail: { reason: 'idle' } })))
    : undefined), [isLoggedIn]);

  // An offline session (Proxmox was down at sign-in): notice when Proxmox answers again.
  useEffect(() => {
    if (!isLoggedIn || session !== 'offline') { setProxmoxBack(false); return; }
    const probe = () => api.get<{ proxmox: string }>('/auth/status')
      .then(({ data }) => setProxmoxBack(data.proxmox === 'up')).catch(() => undefined);
    void probe();
    const timer = window.setInterval(probe, 60_000);
    return () => window.clearInterval(timer);
  }, [isLoggedIn, session]);

  // What the user may do comes from the role (src/access.ts): admins everything, operators their permissions,
  // viewers read-only. Every page is open to every role except User Management and the Audit log.
  const { role, isAdmin } = useAccess();
  // An agents-only session has no Proxmox ticket, so nothing that needs Proxmox is shown.
  const pve = !agentsOnly;

  // Redirect to dashboard if current page is inaccessible
  useEffect(() => {
    const restricted: Page[] = isAdmin ? [] : [...ADMIN_PAGES];
    if (!pve) restricted.push(...PVE_PAGES);
    if (restricted.includes(activePage)) setActivePage('dashboard');
  }, [isAdmin, activePage, pve]);

  // The dashboard switch picks VMs, containers, agents or all three; agents-only sessions show the agents.
  const effectiveDashboardView = !pve ? 'agents' : dashboardView;
  const showVms = effectiveDashboardView === 'vms' || effectiveDashboardView === 'all';
  const showContainers = effectiveDashboardView === 'containers' || effectiveDashboardView === 'all';
  const showAgentsTable = effectiveDashboardView === 'agents' || effectiveDashboardView === 'all';
  const allView = effectiveDashboardView === 'all';

  const sessionNote = session === 'offline'
    ? (proxmoxBack
      ? { text: 'Proxmox is back — sign in again for PVE', tone: 'info' as const }
      : { text: 'Proxmox is unreachable — agents only', tone: 'warning' as const })
    : session === 'local' ? { text: 'Agent-only account', tone: 'neutral' as const } : undefined;

  const addAlert = (message: string, type: string): void => {
    const id = `${Date.now()}-${Math.random()}`;
    const newAlert = { id, message, type, read: false, timestamp: Date.now() };
    setAlerts(prev => [...prev, newAlert]);
    setAlertHistory(prev => [...prev, newAlert]);
    setTimeout(() => setAlerts(prev => prev.filter(a => a.id !== id)), 5000);
  };

  const markAsRead = (id: string) => setAlertHistory(prev => prev.map(a => a.id === id ? { ...a, read: true } : a));
  const markAllAsRead = () => setAlertHistory(prev => prev.map(a => ({ ...a, read: true })));
  const dismissAlert = (id: string) => setAlerts(prev => prev.filter(a => a.id !== id));

  const openConsole = (vmid: number) => {
    setSelectedVMId(vmid);
    addAlert(`Opening console for VM ${vmid}`, 'info');
  };

  const { data: vms, error: vmsError, isLoading } = useQuery({
    queryKey: ['vms', NODE],
    queryFn: () => fetchVMs(NODE),
    // An agents-only session skips Proxmox: no VM list polling.
    enabled: !!auth && pve,
    refetchInterval: 2000,
    placeholderData: keepPreviousData,
  });

  if (loginError) return <LoginError error={loginError} onRetry={() => setLoginError(null)} />;

  if (!auth) {
    return (
      <Login notice={logoutNotice} onLoginSuccess={authData => {
        setLogoutNotice(null);
        setSession(sessionKind());
        setAuth(authData);
      }} />
    );
  }

  // UI state for modals
  // Not Create LXC: its native <dialog> has its own ::backdrop and makes the page inert.
  const anyModalOpen = isCreateModalOpen || isCreateK8sModalOpen || isDeployAppModalOpen;

  return (
    <div className="relative flex flex-col h-screen bg-gray-50 overflow-hidden">
      
      {/* ── SHARED BACKDROP ── */}
      {/* Darkens background but NO blur to keep dashboard clear */}
      {anyModalOpen && (
        <div 
          className="fixed inset-0 z-[40] bg-slate-900/40 transition-opacity duration-300 animate-in fade-in"
          onClick={closeAllModals}
        />
      )}

      {/* ── TopBar ── */}
      <div className={`flex-shrink-0 transition-all duration-500 ${anyModalOpen ? 'opacity-50 pointer-events-none' : 'opacity-100'}`}>
        <Navbar
          username={auth.username}
          role={role}
          sessionNote={sessionNote}
          onLogout={() => {
            revokeSession();
            AUTH_KEYS.forEach(k => localStorage.removeItem(k));
            clearAccess();
            clearActivity();
            setAuth(null);
          }}
          alertHistory={alertHistory}
          liveAlerts={alerts}
          dismissAlert={dismissAlert}
          markAsRead={markAsRead}
          markAllAsRead={markAllAsRead}
          sidebarOpen={sidebarOpen}
          onToggleSidebar={() => setSidebarOpen(v => !v)}
          onNavigateDashboard={() => setActivePage('dashboard')}
        />
      </div>

      {/* ── Body: sidebar + main ── */}
      <div className="relative flex flex-1 overflow-hidden">
        <Sidebar
          activePage={activePage}
          onNavigate={page => { closeAllModals(); closeOverlay(); setActivePage(page); }}
          onCreateClick={() => { closeAllModals(); closeOverlay(); setIsCreateModalOpen(true); }}
          onCreateLXCClick={() => { closeAllModals(); closeOverlay(); setIsCreateLXCOpen(true); }}
          onCreateK8sClick={() => { closeAllModals(); closeOverlay(); setIsCreateK8sModalOpen(true); }}
          onDeployAppClick={() => { closeAllModals(); closeOverlay(); setIsDeployAppModalOpen(true); }}
          agentsOnly={agentsOnly}
          isOpen={sidebarOpen}
          overlay={isNarrow}
          pageTitle={pageTitles[activePage]}
        />
        {sidebarOverlay && (
          <div
            className="absolute inset-0 z-30 bg-black/30"
            aria-hidden="true"
            onClick={() => setSidebarOpen(false)}
          />
        )}

        {/* Main content with scale-down effect */}
        <main className={`min-w-0 flex-1 overflow-y-auto bg-gray-50 relative transition-all duration-500 ease-out ${anyModalOpen ? 'scale-[0.985]' : 'scale-100'}`}>
          <div className="p-3 sm:p-6 min-h-full">
            {activePage === 'dashboard' && pve && (
              <div className="mb-4">
                <DashboardViewSwitch value={dashboardView} onChange={setDashboardView} />
              </div>
            )}

            {activePage === 'dashboard' && showVms && (
              <section className="lp-dash-section" aria-labelledby={allView ? 'dash-vms-title' : undefined}>
                {allView && <h2 id="dash-vms-title" className="lp-dash-heading">Virtual machines</h2>}
                {vmsError && (
                  <div className="mb-4 p-4 rounded-xl border border-red-200 bg-red-50 text-red-600 text-sm">
                    Error fetching machines: {vmsError.message}
                  </div>
                )}
                {isLoading && !vms && (
                  <div className="flex justify-center items-center py-20">
                    <div className="animate-spin rounded-full h-10 w-10 border-b-2 border-blue-500" />
                  </div>
                )}
                {!isLoading && !vms?.length && (
                  <div className="flex flex-col items-center justify-center py-24 text-gray-400">
                    <p className="text-sm">No machines available. Create one to get started.</p>
                  </div>
                )}
                {vms && vms.length > 0 && (
                  <div className="animate-fade-in-up">
                    <MachinesTable
                      vms={vms}
                      auth={auth}
                      queryClient={queryClient}
                      node={NODE}
                      addAlert={addAlert}
                      openConsole={openConsole}
                    />
                  </div>
                )}
              </section>
            )}

            {activePage === 'dashboard' && showContainers && (
              <section className="lp-dash-section animate-fade-in-up" aria-labelledby={allView ? 'dash-cts-title' : undefined}>
                {allView && <h2 id="dash-cts-title" className="lp-dash-heading">LXC Containers</h2>}
                <ContainersTable node={NODE} addAlert={addAlert} />
              </section>
            )}

            {activePage === 'dashboard' && showAgentsTable && (
              <section className="lp-dash-section animate-fade-in-up" aria-labelledby={allView ? 'dash-agents-title' : undefined}>
                {allView && <h2 id="dash-agents-title" className="lp-dash-heading">Agents</h2>}
                <AgentsTable addAlert={addAlert} onOpenAgentsPage={() => setActivePage('agents')} />
              </section>
            )}

            {activePage === 'users' && isAdmin && (
              <UserManagementView addAlert={addAlert} agentsOnly={agentsOnly} />
            )}

            {activePage === 'audit' && isAdmin && (
              <AuditLogView />
            )}

            {/* Every role opens these; the pages themselves are read-only for whoever can't act. */}
            {activePage === 'firewall' && pve && (
              <FirewallAdminView addAlert={addAlert} />
            )}

            {activePage === 'pveadmin' && pve && (
              <Suspense fallback={null}>
                <PveAdminRouter addAlert={addAlert} />
              </Suspense>
            )}

            {activePage === 'agents' && (
              <AgentsPage addAlert={addAlert} />
            )}

            {activePage === 'integrations' && pve && (
              <IntegrationsView addAlert={addAlert} />
            )}

            {/* Documentation: every role, every session (no backend calls). */}
            {activePage === 'docs' && (
              <Suspense fallback={<p className="text-sm text-gray-500" role="status">Loading documentation…</p>}>
                <DocsPage />
              </Suspense>
            )}

            {activePage === 'settings' && (
              <SettingsView addAlert={addAlert} auth={auth} />
            )}
          </div>
        </main>
      </div>

      {/* ── Modals ── (need Proxmox: not even mounted in an agents-only session) */}
      {pve && (<>
      <CreateVMModal
        isOpen={isCreateModalOpen}
        closeModal={() => setIsCreateModalOpen(false)}
        auth={auth}
        node={NODE}
        queryClient={queryClient}
        addAlert={addAlert}
        onNavigateToCloudInit={() => { 
          setIsCreateModalOpen(false); 
          setActivePage('integrations'); 
        }}
      />
      {isCreateLXCOpen && (
        <CreateLXCModal node={NODE} onClose={() => setIsCreateLXCOpen(false)} addAlert={addAlert} />
      )}
      <CreateK8sModal
        isOpen={isCreateK8sModalOpen}
        closeModal={() => setIsCreateK8sModalOpen(false)}
        node={NODE}
        addAlert={addAlert}
      />
      <DeployAppModal
        isOpen={isDeployAppModalOpen}
        closeModal={() => setIsDeployAppModalOpen(false)}
        node={NODE}
        auth={auth}
        queryClient={queryClient}
        addAlert={addAlert}
      />
      </>)}
    </div>
  );
}

export default App;
