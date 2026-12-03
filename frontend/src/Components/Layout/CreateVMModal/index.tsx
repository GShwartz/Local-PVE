import React, { useRef, useMemo, useEffect } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Server, Settings2, ShieldCheck } from 'lucide-react';

// API & Types
import api from '../../../api';
import { Auth, TaskStatus, VMCreate } from '../../../types';

// Sub-components & Hooks
import { useVMFormState } from './useVMFormState';
import OsSourceSection from './OsSourceSection';
import ResourceAllocationCard from './ResourceAllocationCard';
import AdvancedProvisioningModal from './AdvancedProvisioningModal';
import InstanceIdentityCard from './InstanceIdentityCard';
import StorageCard from './StorageCard';
import NetworkingCard from './NetworkingCard';

// ── API helpers ──────────────────────────────────────────────────────────────

const createVM = async ({ node, vmCreate }: { node: string; vmCreate: VMCreate }): Promise<string> => {
  const { data } = await api.post<string>(`/vm/${node}`, vmCreate);
  return data;
};

const saveVMConfig = async (userDir: string, config: unknown) => {
  const { data } = await api.post<{ saved: string; path: string }>(`/user/${userDir}/vm-configs`, config);
  return data;
};

/** Cloud-Init templates are created on the Integrations page and kept in localStorage. */
const loadCiTemplates = (): any[] => {
  try {
    const raw = localStorage.getItem('local-pve-ci-templates');
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
};

/** The manual path field holds a path like /var/lib/vz/template/iso/x.iso; the backend expects the ISO file name. */
const isoNameFromPath = (path: string) => path.trim().split(/[\\/]/).pop() ?? '';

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
    onError: (error: any) => {
      const msg = error.response?.data?.detail || error.message || 'Unknown error';
      addAlert(`Deployment error: ${msg}`, 'error');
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
      : !!state.isoFile || /\.iso$/i.test(state.isoPath.trim());
    const passwordOk = state.password === '' || state.isPasswordValid;
    return hasValidName && hasSelectedImage && passwordOk && !createVMMutation.isPending;
  }, [state.vmName, state.isoMode, state.osVersion, state.isoFile, state.isoPath, state.password, state.isPasswordValid, createVMMutation.isPending]);

  const handleClose = () => {
    resetAll();
    closeModal();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isFormValid) return;

    const chosenTemplate = state.ciTemplateId ? loadCiTemplates().find(t => t.id === state.ciTemplateId) : null;
    const user_data: string | undefined = chosenTemplate ? (chosenTemplate.phases?.[0]?.userData ?? '') : undefined;
    const isoSource = state.isoFile?.name ?? isoNameFromPath(state.isoPath);
    const imageSource = state.isoMode === 'qcow2' ? state.osVersion : isoSource;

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
        imageSource: imageSource || 'manual_iso',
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

    for (const finalName of generatedInstances) {
      const payload: VMCreate = {
        name: finalName, 
        cpus: state.cpus, 
        ram: state.ram,
        source: imageSource,
        uefi: state.useUEFI,
        serial0: state.serialPort ? 'socket' : undefined,
        disk_size: state.diskSizeGb,
        disk_controller: state.diskController,
        password: state.password || undefined,
        ssh_key: state.sshKey || undefined,
        ...(user_data ? { user_data } : {}),
      };

      createVMMutation.mutate({ vmCreate: payload, node: state.selectedNode });
      if (state.instanceCount > 1) await new Promise(r => setTimeout(r, 400));
    }

    addAlert(`Deployment of ${state.instanceCount} instance(s) initiated`, 'success');
    handleClose();
  };

  if (!isOpen) return null;

  return (
    <div 
      className="fixed inset-0 flex items-start justify-center z-50 overflow-y-auto pt-3 pb-12"
      onClick={handleClose}
    >
      <div 
        className="bg-[#f8fafc] rounded-3xl shadow-2xl border border-white/20 w-full max-w-7xl mx-4 overflow-hidden relative" 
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
                isoPath={state.isoPath} setIsoPath={state.setIsoPath}
                isoFileRef={isoFileRef} addAlert={addAlert}
              />

              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                <StorageCard 
                  diskController={state.diskController} setDiskController={state.setDiskController}
                  diskSizeGb={state.diskSizeGb} setDiskSizeGb={state.setDiskSizeGb}
                  extraDisks={state.extraDisks} setExtraDisks={state.setExtraDisks}
                />
                <NetworkingCard nics={state.nics} setNics={state.setNics} />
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
              {createVMMutation.isPending ? 'Deploying...' : `Deploy ${state.instanceCount > 1 ? `${state.instanceCount} Instances` : 'Instance'}`}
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
      />
    </div>
  );
};

export default CreateVMModal;
