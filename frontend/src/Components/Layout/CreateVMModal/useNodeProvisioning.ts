// Read-only lookups the Create VM form needs from the selected Proxmox node.
import { useQuery } from '@tanstack/react-query';
import api from '../../../api';
import { CloudImagesInfo, InstallersInfo, IsoOsInfo, NodeIso } from '../../../types';

const STALE = 30_000;

/** ISO images on every storage of the node (ISO dropdown). */
export const useNodeIsos = (node: string, enabled = true) =>
  useQuery({
    queryKey: ['node-isos', node],
    queryFn: async () => (await api.get<NodeIso[]>(`/node/${node}/isos`)).data,
    enabled: enabled && !!node,
    staleTime: STALE,
  });

/** Which cloud images are staged on the node, and whether custom Cloud-Init scripts are configured. */
export const useCloudImages = (node: string, enabled = true) =>
  useQuery({
    queryKey: ['node-cloud-images', node],
    queryFn: async () => (await api.get<CloudImagesInfo>(`/node/${node}/cloud-images`)).data,
    enabled: enabled && !!node,
    staleTime: STALE,
  });

/** Linux bridges on the node (vmbr0, ...). */
export const useNodeBridges = (node: string, enabled = true) =>
  useQuery({
    queryKey: ['node-bridges', node],
    queryFn: async () => (await api.get<{ bridges: string[] }>(`/node/${node}/bridges`)).data.bridges,
    enabled: enabled && !!node,
    staleTime: STALE,
  });

/** Unattended-install descriptions and the server URL a new VM would use (rarely changes). */
export const useInstallers = (enabled = true) =>
  useQuery({
    queryKey: ['autoinstall-installers'],
    queryFn: async () => (await api.get<InstallersInfo>('/autoinstall/installers')).data,
    enabled,
    staleTime: 5 * 60_000,
  });

/** What the OS catalog makes of a file name (an ISO picked for upload, not yet on the node). */
export const useDescribeIso = (name: string | null | undefined) =>
  useQuery({
    queryKey: ['autoinstall-describe', name],
    queryFn: async () => (await api.get<IsoOsInfo>('/autoinstall/describe', { params: { name } })).data,
    enabled: !!name,
    staleTime: Infinity,
  });
