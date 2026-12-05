import React, { Suspense, lazy } from 'react';
import ReactDOM from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import App from '../App.tsx';
import './CSS/index.css';

const queryClient = new QueryClient();

// `/?console=<vmid>&node=<node>&name=<name>[&kind=lxc]` opens only the VM (or container) console
// (see openProxmoxConsole, openContainerConsole).
// Lazy, so noVNC isn't in the main bundle.
const ConsolePage = lazy(() => import('./Components/Console/ConsolePage'));
const pageParams = new URLSearchParams(window.location.search);
const consoleVmid = Number(pageParams.get('console'));
const consoleTarget = Number.isInteger(consoleVmid) && consoleVmid > 0
  ? {
    vmid: consoleVmid, node: pageParams.get('node') || 'pve', name: pageParams.get('name') || undefined,
    kind: pageParams.get('kind') === 'lxc' ? 'lxc' as const : 'qemu' as const,
  }
  : null;

// `/?desktop=agent&agent=<id>&name=` or `/?desktop=vm&node=&vmid=&name=` opens only the Remote Desktop
// viewer (see openDesktop). Lazy, so it isn't in the main bundle; IronRDP loads later still, on Connect.
const DesktopPage = lazy(() => import('./Components/Desktop/DesktopPage'));
const desktopKind = pageParams.get('desktop');
const desktopAgent = pageParams.get('agent') ?? '';
const desktopVmid = Number(pageParams.get('vmid'));
const desktopName = pageParams.get('name') || undefined;
const desktopTarget = desktopKind === 'agent' && /^[A-Za-z0-9_-]{1,64}$/.test(desktopAgent)
  ? { kind: 'agent' as const, agentId: desktopAgent, name: desktopName }
  : desktopKind === 'vm' && Number.isInteger(desktopVmid) && desktopVmid > 0 && pageParams.get('node')
    ? { kind: 'vm' as const, node: pageParams.get('node')!, vmid: desktopVmid, name: desktopName }
    : null;

// Keep the CSS custom property --vh in sync with the actual visible viewport height.
// This ensures the layout recalculates when DevTools open, the browser chrome
// shows/hides on mobile, or the window is resized.
function syncViewportHeight() {
  document.documentElement.style.setProperty('--vh', `${window.innerHeight * 0.01}px`);
}
syncViewportHeight();
window.addEventListener('resize', syncViewportHeight);

// Error boundary component
class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { hasError: boolean; error?: Error }
> {
  constructor(props: { children: React.ReactNode }) {
    super(props);
    this.state = { hasError: false };
  }

  static getDerivedStateFromError(error: Error) {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    console.error('Error caught by boundary:', error, errorInfo);
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-screen flex items-center justify-center bg-gray-50 text-gray-900">
          <div className="p-8 bg-white border border-gray-300 rounded-lg">
            <h1 className="text-2xl mb-4 text-red-500">Something went wrong</h1>
            <p className="mb-4">The application encountered an error.</p>
            <details className="mb-4">
              <summary className="cursor-pointer text-blue-400">Error details</summary>
              <pre className="mt-2 p-2 bg-gray-100 border border-gray-200 rounded text-sm overflow-auto">
                {this.state.error?.toString()}
              </pre>
            </details>
            <button
              className="px-4 py-2 bg-blue-600 hover:bg-blue-700 rounded"
              onClick={() => window.location.reload()}
            >
              Reload Page
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ErrorBoundary>
      {consoleTarget ? (
        <Suspense fallback={null}>
          <ConsolePage {...consoleTarget} />
        </Suspense>
      ) : desktopTarget ? (
        <Suspense fallback={null}>
          <DesktopPage target={desktopTarget} />
        </Suspense>
      ) : (
        <QueryClientProvider client={queryClient}>
          <App />
        </QueryClientProvider>
      )}
    </ErrorBoundary>
  </React.StrictMode>
);