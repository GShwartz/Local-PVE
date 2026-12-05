import React, { useRef, useMemo, useEffect, useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Server, Settings2, ShieldCheck } from 'lucide-react';

// API & Types
import api from '../../../api';
import { Auth, IsoOsInfo, TaskStatus, VMCreate } from '../../../types';

// Sub-components & Hooks
import { useVMFormState } from './useVMFormState';
import OsSourceSection from './OsSourceSection';
import ResourceAllocationCard from './ResourceAllocationCard';
import AdvancedProvisioningModal from './AdvancedProvisioningModal';
import InstanceIdentityCard from './InstanceIdentityCard';
import StorageCard from './StorageCard';
import NetworkingCard from './NetworkingCard';
import { useCloudImages } from './useNodeProvisioning';
import { unattendedPayload, unattendedProblems } from './UnattendedCard';
import { findCiTemplate, templateScript } from '../../../cloudInit/appTemplates';
import { useTemplateVars } from '../../../cloudInit/useTemplateVars';

// ── API helpers ──────────────────────────────────────────────────────────────

const createVM = async ({ node, vmCreate }: { node: string; vmCreate: VMCreate }): Promise<string> => {
  const { data } = await api.post<string>(`/vm/${node}`, vmCreate);
  return data;
};

const saveVMConfig = async (userDir: string, config: unknown) => {
  const { data } = await api.post<{ saved: string; path: string }>(`/user/${userDir}/vm-configs`, config);
  return data;
};

/** Poll a Proxmox task until it stops; throws if it fails. */
const waitForTask = async (node: string, upid: string, intervalMs = 1500) => {
  for (;;) {
    const { data: t } = await api.get<TaskStatus>(`/task/${node}/${upid}`);
    if (t.status === 'stopped') {
      if (t.exitstatus !== 'OK') throw new Error(t.exitstatus || 'task failed');
      return;
    }
    await new Promise(r => setTimeout(r, intervalMs));
  }
};

/** Upload an ISO to the node's local storage; resolves with its volid once Proxmox has stored it. */
const uploadIso = async (node: string, file: File, onProgress: (pct: number | null) => void): Promise<string> => {
  const form = new FormData();
  form.append('file', file);
  const { data } = await api.post<string>(`/vm/${node}/upload-iso`, form, {
    onUploadProgress: e => onProgress(e.total ? Math.round((e.loaded * 100) / e.total) : null),
  });
  onProgress(null); // browser -> backend done; backend -> Proxmox runs now
  if (typeof data === 'string' && data.startsWith('UPID:')) await waitForTask(node, data);
  return `local:iso/${file.name}`;
};

const isValidCiUser = (u: string) => u === '' || /^[a-z_][a-z0-9_-]{0,31}$/.test(u);
const errorText = (error: any) => error?.response?.data?.detail || error?.message || 'Unknown error';

// ── Mutation hook ────────────────────────────────────────────────────────────

const useCreateVMMutation = (queryClient: any, addAlert: (m: string, t: string) => void) => {
  return useMutation<string, any, { vmCreate: VMCreate; node: string }>({
    mutationFn: ({ vmCreate, node }) => createVM({ node, vmCreate }),
    onSuccess: (upid, { node, vmCreate }) => {
      const poll = async () => {
        try {
          const { data: t } = await api.get<TaskStatus>(`/task/${node}/${upid}`);
          if (t.status === 'stopped') {
            if (t.exitstatus !== 'OK') {
              addAlert(`Deployment of ${vmCreate.name} failed: ${t.exitstatus}`, 'error');
            } else {
              addAlert(`${vmCreate.name} deployed successfully.`, 'success');
              queryClient.invalidateQueries({ queryKey: ['vms'] });
            }
            return;
          }
          setTimeout(poll, 1500);
        } catch { 
          addAlert(`Polling failed for ${vmCreate.name}`, 'error'); 
        }
      };
      poll();
    },
    onError: (error: any, { vmCreate }) => {
      addAlert(`Deployment of ${vmCreate.name} failed: ${errorText(error)}`, 'error');
    },
  });
};

// ── Main Modal Component ──────────────────────────────────────────────────────

interface CreateVMModalProps {
  isOpen: boolean;
  closeModal: () => void;
  auth: Auth;
  node: string;
  queryClient: any;
  addAlert: (message: string, type: string) => void;
  onNavigateToCloudInit: () => void;
}

const CreateVMModal = ({ 
  isOpen, 
  closeModal, 
  auth, 
  node, 
  queryClient, 
  addAlert, 
  onNavigateToCloudInit 
}: CreateVMModalProps) => {
  const isoFileRef = useRef<HTMLInputElement>(null);
  const { state, nodeOptions, draggables, resetAll } = useVMFormState(node);
  const createVMMutation = useCreateVMMutation(queryClient, addAlert);
  const cloudImages = useCloudImages(state.selectedNode, isOpen);
  const userDataEnabled = !!cloudImages.data?.user_data_enabled;
  const userDataNote = cloudImages.isError
    ? 'Could not check whether custom scripts work on this node.'
    : cloudImages.data?.user_data_note ?? (cloudImages.data ? undefined : 'Checking the node…');
  /** ISO upload progress: undefined = idle, number = % sent to the backend, null = backend -> Proxmox. */
  const [uploadPct, setUploadPct] = useState<number | null | undefined>(undefined);
  const isUploading = uploadPct !== undefined;
  // Read by the Escape listener and backdrop, whose closures would otherwise see a stale value.
  const uploadingRef = useRef(false);
  uploadingRef.current = isUploading;
  /** What the OS catalog makes of the chosen ISO (set by OsSourceSection). */
  const [isoOs, setIsoOs] = useState<IsoOsInfo | null>(null);
  const unattendedOn = state.isoMode === 'iso' && state.ua.enabled && !!isoOs?.unattended;
  // The chosen Cloud-Init template (the user's own from Integrations, or a built-in example) and its variables.
  const ciScript = useMemo(() => templateScript(findCiTemplate(state.ciTemplateId)), [state.ciTemplateId]);
  const ciVars = useTemplateVars(ciScript);

  // Escape closes only the top-most dialog: the Advanced modal if it is open, otherwise the whole form.
  useEffect(() => {
    if (!isOpen) return;
    const handleEsc = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      if (state.optionalOpen) state.setOptionalOpen(false);
      else handleClose();
    };
    window.addEventListener('keydown', handleEsc);
    return () => window.removeEventListener('keydown', handleEsc);
  }, [isOpen, state.optionalOpen]);

  const isFormValid = useMemo(() => {
    const hasValidName = /^[a-zA-Z0-9_-]{1,40}$/.test(state.vmName);
    const hasSelectedImage = state.isoMode === 'qcow2'
      ? !!state.osVersion
      : !!state.isoFile || !!state.isoVolid;
    // Cloud-Init fields only matter for cloud images.
    const ciOk = state.isoMode === 'iso' || ((state.password === '' || state.isPasswordValid) && isValidCiUser(state.ciUser));
    // Unattended install: the installer's answers must be complete.
    const uaOk = !unattendedOn || Object.keys(unattendedProblems(state.ua, isoOs)).length === 0;
    return hasValidName && hasSelectedImage && ciOk && uaOk && !createVMMutation.isPending && !isUploading;
  }, [state.vmName, state.isoMode, state.osVersion, state.isoFile, state.isoVolid, state.password, state.isPasswordValid, state.ciUser, createVMMutation.isPending, isUploading, unattendedOn, state.ua, isoOs]);

  const handleClose = () => {
    // Closing mid-upload would still create the VMs once the upload finishes, so wait for it.
    if (uploadingRef.current) {
      addAlert('The ISO is still uploading. Wait for it to finish.', 'warning');
      return;
    }
    resetAll();
    closeModal();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isFormValid) return;

    const isCloud = state.isoMode === 'qcow2';
    const node = state.selectedNode;
    let user_data: string | undefined;
    if (isCloud && userDataEnabled && ciScript.trim()) {
      const filled = ciVars.fill();
      if (filled === null) {
        // The fields live in the Optional configuration dialog: open it on them.
        addAlert('Fill in the Cloud-Init template settings under Optional configuration.', 'error');
        state.setOptionalOpen(true);
        window.setTimeout(() => ciVars.formRef.current?.requestSubmit(), 50);
        return;
      }
      user_data = filled;
    }

    // ISO picked from disk: upload it once, then every instance boots from it.
    let isoSource = state.isoVolid;
    if (!isCloud && state.isoFile) {
      try {
        setUploadPct(0);
        uploadingRef.current = true;
        isoSource = await uploadIso(node, state.isoFile, setUploadPct);
        queryClient.invalidateQueries({ queryKey: ['node-isos', node] });
      } catch (err) {
        addAlert(`Uploading ${state.isoFile.name} failed: ${errorText(err)}`, 'error');
        return; // keep the form open so the user can retry
      } finally {
        setUploadPct(undefined);
        uploadingRef.current = false;
      }
    }
    const imageSource = isCloud ? state.osVersion : isoSource;

    const generatedInstances = Array.from({ length: state.instanceCount }, (_, i) => {
      const idx = i + 1;
      return state.instanceCount > 1 ? `${state.vmName}-${idx}` : state.vmName;
    });

    // Deployment history record (no secrets — only whether a password / SSH key was provided)
    const fullConfig = {
      naming: {
        hostnameBase: state.vmName,
        totalInstances: state.instanceCount,
        instances: generatedInstances,
      },
      deploymentTarget: {
        node: state.selectedNode,
        timestamp: new Date().toISOString(),
      },
      computeResources: {
        vCPUs: state.cpus,
        memoryMB: state.ram,
        uefiSecureBoot: state.useUEFI,
        serialPortEnabled: state.serialPort,
        autoStartAfterDeploy: state.powerOn,
      },
      storageConfiguration: {
        primaryController: state.diskController,
        bootDiskSizeGB: state.diskSizeGb,
        additionalDisks: state.extraDisks.map(d => ({ controller: d.controller, sizeGB: d.sizeGb })),
      },
      networkConfiguration: {
        interfaces: state.nics.map((n, idx) => ({ id: `net${idx}`, model: n.model, bridge: n.bridge })),
      },
      osConfiguration: {
        installationMode: state.isoMode,
        imageSource,
        // No secrets: which installer and user only.
        unattended: unattendedOn && isoOs ? { installer: isoOs.installer, os: isoOs.name, user: state.ua.username || null } : null,
      },
      securityAndInit: {
        ciTemplateId: state.ciTemplateId || 'none',
        passwordProvisioned: !!state.password,
        sshKeysProvisioned: !!state.sshKey,
      },
    };

    try {
      const userDir = auth.user_dir || `user_${auth.username}`;
      await saveVMConfig(userDir, fullConfig);
    } catch (err) {
      console.error('Configuration history save failed', err);
    }

    const payloads: VMCreate[] = generatedInstances.map(finalName => ({
      name: finalName,
      cpus: state.cpus,
      ram: state.ram,
      create_mode: state.isoMode,
      source: imageSource,
      uefi: state.useUEFI,
      serial0: state.serialPort ? 'socket' : undefined,
      disk_size: state.diskSizeGb,
      disk_controller: state.diskController,
      extra_disks: state.extraDisks.map(d => ({ controller: d.controller, size: d.sizeGb, storage: 'local-lvm' })),
      nics: state.nics.map(n => ({ model: n.model, bridge: n.bridge })),
      start: state.powerOn,
      ...(isCloud ? {
        ci_user: state.ciUser || undefined,
        password: state.password || undefined,
        ssh_key: state.sshKey.trim() || undefined,
        ...(user_data ? { user_data } : {}),
      } : {}),
      ...(unattendedOn && isoOs ? { unattended: unattendedPayload(state.ua, isoOs), start: true } : {}),
    }));

    // Results arrive per instance through the mutation callbacks (errors, then task outcome),
    // so this only says the work started, not that it succeeded.
    addAlert(
      isCloud
        ? `Deploying ${payloads.length} instance(s) from the cloud image. This takes a minute while the disk is imported.`
        : unattendedOn
          ? `Deploying ${payloads.length} instance(s) with an unattended ${isoOs?.name ?? ''} install. The VM starts now; open its console to watch (usually 5–20 minutes).`
          : `Deploying ${payloads.length} instance(s)…`,
      'info',
    );
    handleClose();

    for (const [i, vmCreate] of payloads.entries()) {
      createVMMutation.mutate({ vmCreate, node });
      // Stagger requests so concurrent creates are less likely to race for the same VMID.
      if (i < payloads.length - 1) await new Promise(r => setTimeout(r, 400));
    }
  };

  if (!isOpen) return null;

  return (
    <div 
      className="fixed inset-0 flex items-start justify-center z-50 overflow-y-auto pt-3 pb-12"
      onClick={handleClose}
    >
      <div 
        className="bg-gray-50 rounded-3xl shadow-2xl border border-gray-300 w-full max-w-7xl mx-4 overflow-hidden relative" 
        style={draggables.main.modalStyle}
        onClick={(e) => e.stopPropagation()}
      >
        <div {...draggables.main.dragHandleProps} className="flex items-center justify-between px-6 py-3 border-b border-gray-100 bg-white/80 cursor-grab active:cursor-grabbing">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-blue-600 to-indigo-700 flex items-center justify-center shadow-lg shadow-blue-500/20">
              <Server size={20} className="text-white" />
            </div>
            <div>
              <h2 className="text-lg font-bold text-gray-900">Deploy New Instance</h2>
              <p className="text-xs text-gray-500 font-medium">Configure virtual machine resources</p>
            </div>
          </div>
          <button type="button" onClick={handleClose} className="p-2 rounded-xl text-gray-400 hover:text-gray-900 hover:bg-gray-100 transition-all">
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
          </button>
        </div>

        <form onSubmit={handleSubmit}>
          <div className="p-6 grid grid-cols-1 lg:grid-cols-12 gap-6">
            <div className="lg:col-span-8 space-y-3">
              <InstanceIdentityCard 
                vmName={state.vmName} setVmName={state.setVmName}
                selectedNode={state.selectedNode} setSelectedNode={state.setSelectedNode}
                instanceCount={state.instanceCount} setInstanceCount={state.setInstanceCount}
                nameError={state.nameError} setNameError={state.setNameError}
                isValidName={(n) => /^[a-zA-Z0-9_-]{1,40}$/.test(n)}
                nodeOptions={nodeOptions}
              />

              <OsSourceSection
                isoMode={state.isoMode} setIsoMode={state.setIsoMode}
                osVersion={state.osVersion} setOsVersion={state.setOsVersion}
                isoFile={state.isoFile} setIsoFile={state.setIsoFile}
                isoVolid={state.isoVolid} setIsoVolid={state.setIsoVolid}
                isoFileRef={isoFileRef} addAlert={addAlert}
                node={state.selectedNode}
                ua={state.ua} setUa={state.setUa}
                vmName={state.vmName} instanceCount={state.instanceCount}
                uefi={state.useUEFI} diskController={state.diskController}
                onIsoOsChange={setIsoOs}
              />

              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                <StorageCard 
                  diskController={state.diskController} setDiskController={state.setDiskController}
                  diskSizeGb={state.diskSizeGb} setDiskSizeGb={state.setDiskSizeGb}
                  extraDisks={state.extraDisks} setExtraDisks={state.setExtraDisks}
                />
                <NetworkingCard nics={state.nics} setNics={state.setNics} node={state.selectedNode} />
              </div>
            </div>

            <div className="lg:col-span-4 space-y-4">
              <ResourceAllocationCard 
                cpus={state.cpus} setCpus={state.setCpus}
                ram={state.ram} setRam={state.setRam}
                useUEFI={state.useUEFI} setUseUEFI={state.setUseUEFI}
                serialPort={state.serialPort} setSerialPort={state.setSerialPort}
                powerOn={state.powerOn} setPowerOn={state.setPowerOn}
              />

              <button 
                type="button" 
                onClick={() => state.setOptionalOpen(true)} 
                className="w-full bg-white rounded-2xl border border-gray-200 p-5 shadow-sm hover:shadow-md transition-all flex items-center justify-between group"
              >
                <div className="flex items-center gap-3">
                  <div className="p-2 rounded-xl bg-gray-50 text-gray-400 group-hover:bg-blue-50 group-hover:text-blue-600 transition-colors">
                    <ShieldCheck size={20} />
                  </div>
                  <div className="text-left">
                    <p className="text-sm font-bold text-gray-900">Optional Configuration</p>
                    <p className="text-xs text-gray-500">Cloud-init, Password, and SSH</p>
                  </div>
                </div>
                <Settings2 size={16} className="text-gray-400 group-hover:text-blue-600" />
              </button>
            </div>
          </div>

          <div className="flex items-center justify-end px-8 py-6 bg-white border-t border-gray-100 gap-3">
            <button type="button" onClick={handleClose} className="px-6 py-2.5 rounded-xl text-sm font-bold text-gray-500 hover:bg-gray-50 transition-all">Discard</button>
            <button type="submit" disabled={!isFormValid} 
              className="px-8 py-2.5 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-100 disabled:text-gray-400 text-white rounded-xl text-sm font-bold transition-all shadow-lg shadow-blue-500/25 active:scale-95">
              {isUploading
                ? (uploadPct === null ? 'Storing ISO on node…' : `Uploading ISO ${uploadPct}%`)
                : createVMMutation.isPending ? 'Deploying...' : `Deploy ${state.instanceCount > 1 ? `${state.instanceCount} Instances` : 'Instance'}`}
            </button>
          </div>
        </form>
      </div>

      <AdvancedProvisioningModal 
        isOpen={state.optionalOpen}
        onClose={() => state.setOptionalOpen(false)}
        draggableProps={draggables.opt.dragHandleProps}
        modalStyle={draggables.opt.modalStyle}
        ciTemplateId={state.ciTemplateId}
        setCiTemplateId={state.setCiTemplateId}
        onNavigateToCloudInit={onNavigateToCloudInit}
        password={state.password}
        setPassword={state.setPassword}
        setIsPasswordValid={state.setIsPasswordValid}
        sshKey={state.sshKey}
        setSshKey={state.setSshKey}
        ciUser={state.ciUser}
        setCiUser={state.setCiUser}
        isoMode={state.isoMode}
        onSwitchToCloudImage={() => state.setIsoMode('qcow2')}
        userDataEnabled={userDataEnabled}
        userDataNote={userDataNote}
        templateVars={ciVars}
      />
    </div>
  );
};

export default CreateVMModal;
