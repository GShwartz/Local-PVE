import { Component, Suspense, lazy, useEffect, type ErrorInfo, type ReactNode } from 'react';
import { setAdminView, useAdminView, useSelectedNode, type AdminArea, type AdminView } from './adminNav';
import { useOverview, type AddAlert } from './pveAdminApi';
import { Btn, Loading, Note } from './ui';

/*
 * The 'pveadmin' page: one view per Datacenter / PVE Management item (the sidebar's two drop-downs).
 * Each view is its own lazy chunk. Node views get the node from the view (or the sidebar's node choice).
 */
type ViewProps = { view: AdminView; addAlert: AddAlert };

const VIEWS: Record<AdminArea, React.LazyExoticComponent<(p: ViewProps) => JSX.Element>> = {
  'dc-storage': lazy(() => import('./Datacenter/StorageView')),
  'dc-backup': lazy(() => import('./Datacenter/BackupView')),
  'dc-acme': lazy(() => import('./Datacenter/AcmeView')),
  'dc-permissions': lazy(() => import('./Datacenter/PermissionsView')),
  'node-updates': lazy(() => import('./Node/UpdatesView')),
  'node-network': lazy(() => import('./Node/NetworkView')),
  'node-storage': lazy(() => import('./Node/StorageContentView')),
  'node-disks': lazy(() => import('./Node/DisksView')),
  'node-ceph': lazy(() => import('./Node/CephView')),
  'node-tasks': lazy(() => import('./Node/TasksView')),
};

export const AREA_TITLES: Record<AdminArea, string> = {
  'dc-storage': 'Storage',
  'dc-backup': 'Backup',
  'dc-acme': 'ACME',
  'dc-permissions': 'Permissions',
  'node-updates': 'Updates',
  'node-network': 'Network',
  'node-storage': 'Storage',
  'node-disks': 'Disks',
  'node-ceph': 'Ceph',
  'node-tasks': 'Task History',
};

/** Keeps a crash inside one admin page (an unexpected Proxmox answer) instead of the whole app's error screen. */
class ViewBoundary extends Component<{ title: string; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error('PVE Management page failed', error, info.componentStack); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="space-y-3 text-left">
        <h2 className="text-xl font-bold text-gray-900">{this.props.title}</h2>
        <Note tone="error">This page couldn't show what Proxmox answered ({this.state.error.message}). Other pages still work.</Note>
        <Btn size="sm" onClick={() => this.setState({ error: null })}>Try again</Btn>
      </div>
    );
  }
}

const PveAdminRouter = ({ addAlert }: { addAlert: AddAlert }) => {
  const view = useAdminView();
  const selectedNode = useSelectedNode();
  const overview = useOverview();
  const nodes = overview.data?.nodes ?? [];
  const isNodeArea = view.area.startsWith('node-');
  const node = view.node ?? selectedNode ?? nodes[0]?.node;

  // A node view without a node (first visit), or for a node that is gone: use the chosen/first node.
  useEffect(() => {
    if (!isNodeArea || !nodes.length) return;
    if (!view.node || !nodes.some((n) => n.node === view.node)) {
      const pick = nodes.some((n) => n.node === selectedNode) ? selectedNode! : nodes[0].node;
      setAdminView({ ...view, node: pick });
    }
  }, [isNodeArea, nodes, view, selectedNode]);

  const View = VIEWS[view.area];
  if (isNodeArea && !node) return <Loading what="Loading the nodes…" />;
  const key = `${view.area}:${node ?? ''}:${view.storage ?? ''}:${view.zone ?? ''}`;
  return (
    <ViewBoundary key={key} title={AREA_TITLES[view.area]}>
      <Suspense fallback={<Loading />}>
        <View view={isNodeArea ? { ...view, node } : view} addAlert={addAlert} />
      </Suspense>
    </ViewBoundary>
  );
};

export default PveAdminRouter;
