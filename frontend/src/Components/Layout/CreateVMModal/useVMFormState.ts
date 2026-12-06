import { useState, useMemo, useEffect } from 'react';
import { useDraggable } from '../../../hooks/useDraggable';
import { defaultUserFor } from './OsDropdown';
import { initialUnattended, UnattendedState } from './UnattendedCard';

export interface NodeOption { id: string; label: string }

const DEFAULT_NICS = [{ model: 'virtio', bridge: 'vmbr0' }];

/** Local node first, then any extra nodes saved from Settings → Add Node (localStorage). Also used by Create LXC. */
export const buildNodeOptions = (node: string): NodeOption[] => {
  try {
    const raw = localStorage.getItem('local-pve-nodes');
    const extraNodes = raw ? JSON.parse(raw) : [];
    const localLabel = localStorage.getItem('proxmox_host') || node;
    const options: NodeOption[] = [{ id: node, label: `${localLabel} (local)` }];
    if (Array.isArray(extraNodes)) {
      extraNodes.forEach((n: any) => {
        if (n && n.name && n.name !== node) options.push({ id: n.name, label: `${n.name} — ${n.host}` });
      });
    }
    return options;
  } catch {
    return [{ id: node, label: `${node} (local)` }];
  }
};

export const useVMFormState = (node: string) => {
  const mainDraggable = useDraggable();
  const optDraggable = useDraggable();

  // State
  const [vmName, setVmName] = useState('');
  const [instanceCount, setInstanceCount] = useState(1);
  const [osVersion, setOsVersion] = useState('');
  const [selectedNode, setSelectedNode] = useState(node);
  const [isoMode, setIsoMode] = useState<'qcow2' | 'iso'>('qcow2');
  const [isoFile, setIsoFile] = useState<File | null>(null);
  /** ISO already on the node, as a Proxmox volid (e.g. local:iso/x.iso). Mutually exclusive with isoFile. */
  const [isoVolid, setIsoVolid] = useState('');
  /** ISO mode: upload a file from this computer (true) or pick one on the node (false). Kept here, not in
   *  OsSourceSection, so it matches isoFile when the form is reopened with its values kept. */
  const [isoUploadNew, setIsoUploadNew] = useState(false);
  const [cpus, setCpus] = useState(1);
  const [ram, setRam] = useState(2048);
  const [useUEFI, setUseUEFI] = useState(false);
  const [serialPort, setSerialPort] = useState(false);
  const [diskController, setDiskController] = useState('VirtIO SCSI');
  const [diskSizeGb, setDiskSizeGb] = useState(20);
  const [extraDisks, setExtraDisks] = useState<{ controller: string; sizeGb: number }[]>([]);
  const [nics, setNics] = useState<{ model: string; bridge: string }[]>(DEFAULT_NICS);
  const [powerOn, setPowerOn] = useState(false);
  const [password, setPassword] = useState('');
  const [isPasswordValid, setIsPasswordValid] = useState(true);
  const [sshKey, setSshKey] = useState('');
  // Cloud-Init login user: follows the chosen image's default user until the user edits it.
  const [ciUser, setCiUserRaw] = useState('');
  const [ciUserTouched, setCiUserTouched] = useState(false);
  const setCiUser = (user: string) => { setCiUserTouched(true); setCiUserRaw(user); };
  const [optionalOpen, setOptionalOpen] = useState(false);
  const [ciTemplateId, setCiTemplateId] = useState('');
  const [nameError, setNameError] = useState(true);
  /** Unattended install answers (ISO mode). */
  const [ua, setUaRaw] = useState<UnattendedState>(initialUnattended);
  const setUa = (patch: Partial<UnattendedState>) => setUaRaw(prev => ({ ...prev, ...patch }));

  const nodeOptions = useMemo(() => buildNodeOptions(node), [node]);

  useEffect(() => {
    if (!ciUserTouched) setCiUserRaw(defaultUserFor(osVersion));
  }, [osVersion, ciUserTouched]);

  // ISOs are listed per node, so a choice from another node is no longer valid.
  useEffect(() => { setIsoVolid(''); }, [selectedNode]);

  /** Restore every field to its initial value (called when the modal closes). */
  const resetAll = () => {
    setVmName('');
    setInstanceCount(1);
    setOsVersion('');
    setSelectedNode(node);
    setIsoMode('qcow2');
    setIsoFile(null);
    setIsoVolid('');
    setIsoUploadNew(false);
    setCpus(1);
    setRam(2048);
    setUseUEFI(false);
    setSerialPort(false);
    setDiskController('VirtIO SCSI');
    setDiskSizeGb(20);
    setExtraDisks([]);
    setNics(DEFAULT_NICS);
    setPowerOn(false);
    setPassword('');
    setIsPasswordValid(true);
    setSshKey('');
    setCiUserRaw('');
    setCiUserTouched(false);
    setOptionalOpen(false);
    setCiTemplateId('');
    setNameError(true);
    setUaRaw(initialUnattended());
    mainDraggable.resetPosition();
    optDraggable.resetPosition();
  };

  return {
    state: {
      vmName, setVmName, instanceCount, setInstanceCount, osVersion, setOsVersion,
      selectedNode, setSelectedNode, isoMode, setIsoMode, isoFile, setIsoFile, isoVolid, setIsoVolid,
      isoUploadNew, setIsoUploadNew,
      cpus, setCpus, ram, setRam, useUEFI, setUseUEFI, serialPort, setSerialPort,
      diskController, setDiskController, diskSizeGb, setDiskSizeGb, extraDisks, setExtraDisks,
      nics, setNics, powerOn, setPowerOn, password, setPassword, isPasswordValid, setIsPasswordValid,
      sshKey, setSshKey, ciUser, setCiUser, optionalOpen, setOptionalOpen, ciTemplateId, setCiTemplateId,
      nameError, setNameError, ua, setUa
    },
    nodeOptions,
    draggables: { main: mainDraggable, opt: optDraggable },
    resetAll
  };
};
