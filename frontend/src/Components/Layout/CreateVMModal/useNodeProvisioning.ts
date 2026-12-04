// Read-only lookups the Create VM form needs from the selected Proxmox node.
import { useQuery } from '@tanstack/react-query';
import api from '../../../api';
import { CloudImagesInfo, NodeIso } from '../../../types';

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
