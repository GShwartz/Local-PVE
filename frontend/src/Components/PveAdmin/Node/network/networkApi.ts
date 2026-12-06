import api from '../../../../api';
import { enc, usePveQuery } from '../../pveAdminApi';

/*
 * PVE Management → local network: data for NetworkView (backend routes/pve_network.py).
 * Query keys: ['network', node, zone], ['network-acl', node, zone], ['network-acl-choices', node]
 * (all prefixed with 'pve-admin' by usePveQuery / usePveAction).
 */

export const LOCAL_ZONE = 'localnetwork';

export interface NetIface {
  iface: string;
  type: string;
  active: boolean;
  exists: boolean | null;
  autostart: boolean;
  method?: string | null;
  method6?: string | null;
  cidr?: string | null;
  gateway?: string | null;
  cidr6?: string | null;
  gateway6?: string | null;
  ports: string[];
  slaves: string[];
  vlan_aware: boolean;
  vids?: string | null;
  vlan_id?: number | string | null;
  vlan_raw_device?: string | null;
  mtu?: number | string | null;
  comments?: string | null;
  altnames: string[];
  pending: boolean;
  editable: boolean;
}

export interface GuestPort { port: string; vmid: number | string; index?: string | null; primary_vlan?: number | null; vlans: string[] }

export interface NetBridge extends NetIface {
  guests: GuestPort[];
  live_ports: string[];
  in_config: boolean;
  in_zone: boolean;
  vlan_filtering?: boolean;
}

export interface NetOverview {
  node: string;
  zone: { zone: string; type?: string | null; status?: string | null; local: boolean; config?: Record<string, unknown> | null };
  bridges: NetBridge[];
  bridges_readable: boolean;
  interfaces: NetIface[];
  free_ports: string[];
  vnets: { vnet: string; status?: string | null; statusmsg?: string | null }[];
  pending: { changes: boolean; diff?: string | null; ifaces: string[] };
  next_bridge: string;
  can: { modify_network: boolean; sdn_audit: boolean; modify_permissions: boolean };
}

export interface AclEntry {
  path: string;
  type: 'user' | 'group' | 'token';
  ugid: string;
  roleid: string;
  propagate: boolean;
  inherited: boolean;
}

export interface AclChoices {
  users: string[];
  groups: string[];
  tokens: string[];
  roles: { roleid: string; special: boolean; sdn: string[]; privs: number }[];
  users_readable: boolean;
  groups_readable: boolean;
  roles_readable: boolean;
}

/** A create/update body (strings; '' clears a field on update). */
export interface IfaceBody {
  iface?: string;
  type?: 'bridge' | 'vlan';
  cidr?: string;
  gateway?: string;
  cidr6?: string;
  gateway6?: string;
  autostart?: boolean;
  bridge_ports?: string[];
  bridge_vlan_aware?: boolean;
  bridge_vids?: string;
  vlan_raw_device?: string;
  vlan_id?: string;
  mtu?: string;
  comments?: string;
}

export interface AclBody { kind: 'user' | 'group' | 'token'; ugid: string; roles: string; bridge?: string; vlan?: string; propagate?: boolean }

const base = (node: string) => `/pve/nodes/${enc(node)}/network`;

export const netKey = (node: string, zone: string) => ['network', node, zone];
export const aclKey = (node: string, zone: string) => ['network-acl', node, zone];

export const useNetwork = (node: string, zone: string) =>
  usePveQuery<NetOverview>(netKey(node, zone), base(node), { params: { zone }, refetchInterval: 15_000 });

export const useZoneAcl = (node: string, zone: string) =>
  usePveQuery<{ zone: string; path: string; entries: AclEntry[] }>(aclKey(node, zone), `${base(node)}/acl`, { params: { zone } });

export const useAclChoices = (node: string, enabled: boolean) =>
  usePveQuery<AclChoices>(['network-acl-choices', node], enabled ? `${base(node)}/acl/choices` : null, { staleTime: 60_000 });

export const netApi = {
  create: (node: string, body: IfaceBody) => api.post(`${base(node)}/interfaces`, body),
  update: (node: string, iface: string, body: IfaceBody) => api.put(`${base(node)}/interfaces/${enc(iface)}`, body),
  remove: (node: string, iface: string) => api.delete(`${base(node)}/interfaces/${enc(iface)}`),
  apply: (node: string) => api.put(`${base(node)}/apply`),
  revert: (node: string) => api.delete(`${base(node)}/pending`),
  addAcl: (node: string, zone: string, body: AclBody) => api.post(`${base(node)}/acl`, body, { params: { zone } }),
  removeAcl: (node: string, zone: string, e: AclEntry) => {
    const { bridge, vlan } = splitAclPath(e.path, zone);
    return api.delete(`${base(node)}/acl`, {
      params: { zone, kind: e.type, ugid: e.ugid, roles: e.roleid, ...(bridge ? { bridge } : {}), ...(vlan ? { vlan } : {}) },
    });
  },
};

/** '/sdn/zones/localnetwork/vmbr0/20' → {bridge: 'vmbr0', vlan: '20'} (relative to the zone). */
export const splitAclPath = (path: string, zone: string): { bridge?: string; vlan?: string } => {
  const b = `/sdn/zones/${zone}`;
  if (!path.startsWith(`${b}/`)) return {};
  const [bridge, vlan] = path.slice(b.length + 1).split('/');
  return { bridge: bridge || undefined, vlan: vlan || undefined };
};

/** Where an ACL entry applies, in words. */
export const aclScope = (path: string, zone: string): string => {
  if (path === `/sdn/zones/${zone}`) return 'Whole zone';
  const { bridge, vlan } = splitAclPath(path, zone);
  if (bridge) return vlan ? `${bridge}, VLAN ${vlan}` : bridge;
  return path === '/' ? 'Everything (/)' : path;
};

/** The backend's field for a 400 ({detail: {field, message}}). */
export const errorField = (err: unknown): string | undefined => {
  const d = (err as any)?.response?.data?.detail;
  return d && typeof d === 'object' && typeof d.field === 'string' ? d.field : undefined;
};
