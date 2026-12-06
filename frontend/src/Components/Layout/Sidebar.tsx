import { useState } from 'react';
import { useAccess } from '../../access';
import SidebarPveGroups from './SidebarPveGroups';
import { LayoutDashboard, Users, ClipboardList, Settings, Plus, Github, Linkedin, Globe, ChevronDown, Monitor, Box, Layers, Plug, Rocket, Bot, BookOpen, type LucideIcon } from 'lucide-react';

export type Page = 'dashboard' | 'users' | 'audit' | 'settings' | 'integrations' | 'firewall' | 'agents' | 'docs' | 'pveadmin';
export type Role = 'admin' | 'operator' | 'viewer';

interface SidebarProps {
  activePage: Page;
  onNavigate: (page: Page) => void;
  onCreateClick: () => void;
  onCreateLXCClick?: () => void;
  onCreateK8sClick?: () => void;
  onDeployAppClick?: () => void;
  isOpen: boolean;
  /** Narrow window: the sidebar floats over the content instead of taking space from it. */
  overlay?: boolean;
  pageTitle: string;
  /** Agents-only session (no Proxmox ticket): pages and VM Management that need Proxmox are hidden. */
  agentsOnly?: boolean;
}

// User Management and the Audit log are admin-only; every other page is open to every role (read-only where the
// role can't act). `pve`: needs Proxmox, so hidden in an agents-only session.
const allNavItems: { page: Page; label: string; icon: LucideIcon; adminOnly?: boolean; pve?: boolean }[] = [
  { page: 'users',        label: 'User Management', icon: Users,           adminOnly: true },
  { page: 'audit',        label: 'Audit Log',        icon: ClipboardList,   adminOnly: true },
  { page: 'agents',       label: 'Agents',           icon: Bot                              },
  { page: 'integrations', label: 'Integrations',     icon: Plug,            pve: true       },
  { page: 'settings',     label: 'Settings',         icon: Settings                         },
  { page: 'docs',         label: 'Documentation',    icon: BookOpen                         },
];

const Sidebar = ({ activePage, onNavigate, onCreateClick, onCreateLXCClick, onCreateK8sClick, onDeployAppClick, isOpen, overlay = false, agentsOnly = false }: SidebarProps) => {
  const [vmMenuOpen, setVmMenuOpen] = useState(true);
  const { isAdmin, can } = useAccess();

  const visibleNavItems = allNavItems.filter(item => (isAdmin || !item.adminOnly) && (!agentsOnly || !item.pve));
  // Everything in VM Management creates VMs, apps or containers on Proxmox: each item follows its permission.
  const mayVm = can('vm.create');
  const mayCt = can('ct.create');
  const showVmManagement = (mayVm || mayCt) && !agentsOnly;

  return (
    <aside
      // Collapsed: inert, so its links can't be tabbed to while invisible.
      {...(!isOpen ? { inert: '' } : {})}
      className={`flex flex-col bg-white border-r border-gray-200 h-full overflow-hidden
                  transition-[width,min-width,opacity,visibility] duration-300 ease-[cubic-bezier(0.4,0,0.2,1)]
                  ${overlay ? 'absolute inset-y-0 left-0 z-40 shadow-xl' : ''}
                  ${isOpen ? 'w-60 min-w-[240px] opacity-100' : 'invisible w-0 min-w-0 opacity-0'}`}>

      {/* ── Navigation ── */}
      <nav className="flex-1 px-3 py-3 overflow-y-auto sidebar-scroll space-y-4">

        {/* Dashboard — standalone top item */}
        <div>
          <button
            onClick={() => onNavigate('dashboard')}
            className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium
                       transition-all duration-150 group focus:outline-none
                       ${activePage === 'dashboard'
                         ? 'bg-blue-50 text-blue-700'
                         : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900'
                       }`}
          >
            <LayoutDashboard
              size={17}
              strokeWidth={activePage === 'dashboard' ? 2.2 : 1.8}
              className={activePage === 'dashboard' ? 'text-blue-600' : 'text-gray-400 group-hover:text-gray-600'}
            />
            Dashboard
            {activePage === 'dashboard' && (
              <span className="ml-auto w-1.5 h-1.5 rounded-full bg-blue-600" />
            )}
          </button>
        </div>

        {/* VM Management collapsible section */}
        {showVmManagement && (
          <div>
            <button
              onClick={() => setVmMenuOpen(v => !v)}
              className="w-full flex items-center justify-between px-3 py-1 text-[10px] font-semibold text-gray-400 uppercase tracking-widest hover:text-gray-600 transition-colors focus:outline-none"
            >
              <span className="flex items-center gap-1.5">
                <Monitor size={11} />
                VM Management
              </span>
              <ChevronDown
                size={12}
                className={`transition-transform duration-300 ease-[cubic-bezier(0.4,0,0.2,1)] ${vmMenuOpen ? '' : '-rotate-90'}`}
              />
            </button>

            <div className={`overflow-hidden transition-all duration-300 ease-[cubic-bezier(0.4,0,0.2,1)]
                             ${vmMenuOpen ? 'max-h-64 opacity-100' : 'max-h-0 opacity-0'}`}>
              <ul className="mt-1 space-y-0.5">
                {mayVm && (
                  <li>
                    <button
                      onClick={onCreateClick}
                      className="w-full flex items-center gap-3 pl-6 pr-3 py-2 rounded-lg text-sm font-medium
                                 text-gray-600 hover:bg-gray-100 hover:text-gray-900
                                 transition-all duration-150 group focus:outline-none"
                    >
                      <Plus size={16} strokeWidth={2} className="text-gray-400 group-hover:text-gray-600 flex-shrink-0" />
                      Create VM
                    </button>
                  </li>
                )}
                {mayVm && (
                  <li>
                    <button
                      onClick={onDeployAppClick}
                      className="w-full flex items-center gap-3 pl-6 pr-3 py-2 rounded-lg text-sm font-medium
                                 text-gray-600 hover:bg-gray-100 hover:text-gray-900
                                 transition-all duration-150 group focus:outline-none"
                    >
                      <Rocket size={16} strokeWidth={2} className="text-gray-400 group-hover:text-gray-600 flex-shrink-0" />
                      Deploy App
                    </button>
                  </li>
                )}
                {mayCt && (
                  <li>
                    <button
                      onClick={onCreateLXCClick}
                      className="w-full flex items-center gap-3 pl-6 pr-3 py-2 rounded-lg text-sm font-medium
                                 text-gray-600 hover:bg-gray-100 hover:text-gray-900
                                 transition-all duration-150 group focus:outline-none"
                    >
                      <Box size={16} strokeWidth={2} className="text-gray-400 group-hover:text-gray-600 flex-shrink-0" />
                      Create LXC Container
                    </button>
                  </li>
                )}
                {mayVm && (
                  <li>
                    <button
                      onClick={onCreateK8sClick}
                      className="w-full flex items-center gap-3 pl-6 pr-3 py-2 rounded-lg text-sm font-medium
                                 text-gray-600 hover:bg-gray-100 hover:text-gray-900
                                 transition-all duration-150 group focus:outline-none"
                    >
                      <Layers size={16} strokeWidth={2} className="text-gray-400 group-hover:text-gray-600 flex-shrink-0" />
                      Create K8s Cluster
                    </button>
                  </li>
                )}
              </ul>
            </div>
          </div>
        )}

        {/* Datacenter Management + PVE Management drop-downs (Firewall lives in PVE Management) */}
        {!agentsOnly && <SidebarPveGroups activePage={activePage} onNavigate={onNavigate} />}

        {/* Navigate section */}
        <div>
          <p className="text-[10px] font-semibold text-gray-400 uppercase tracking-widest px-3 mb-2 mt-1">
            Navigate
          </p>
          <ul className="space-y-0.5">
            {visibleNavItems.map(({ page, label, icon: Icon }) => {
              const isActive = activePage === page;
              return (
                <li key={page}>
                  <button
                    onClick={() => onNavigate(page)}
                    aria-current={isActive ? 'page' : undefined}
                    className={`w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium
                               transition-all duration-150 group focus:outline-none
                               ${isActive
                                 ? 'bg-blue-50 text-blue-700'
                                 : 'text-gray-600 hover:bg-gray-100 hover:text-gray-900'
                               }`}
                  >
                    <Icon
                      size={17}
                      strokeWidth={isActive ? 2.2 : 1.8}
                      className={isActive ? 'text-blue-600' : 'text-gray-400 group-hover:text-gray-600'}
                    />
                    {label}
                    {isActive && (
                      <span className="ml-auto w-1.5 h-1.5 rounded-full bg-blue-600" />
                    )}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>

      </nav>

      {/* ── Footer ── */}
      <div className="flex-shrink-0 px-5 py-4 border-t border-gray-100">
        <div className="flex items-center justify-center gap-4 mb-2">
          <a href="https://gilshwartz.vercel.app/" target="_blank" rel="noopener noreferrer"
             title="About" className="text-gray-400 hover:text-blue-500 transition-colors">
            <Globe size={15} />
          </a>
          <a href="https://www.linkedin.com/in/gilshwartz/" target="_blank" rel="noopener noreferrer"
             title="LinkedIn" className="text-gray-400 hover:text-blue-500 transition-colors">
            <Linkedin size={15} />
          </a>
          <a href="https://github.com/GShwartz" target="_blank" rel="noopener noreferrer"
             title="GitHub" className="text-gray-400 hover:text-gray-700 transition-colors">
            <Github size={15} />
          </a>
        </div>
        <p className="text-[11px] text-gray-400 text-center">© 2025 Gil Shwartz</p>
      </div>
    </aside>
  );
};

export default Sidebar;
