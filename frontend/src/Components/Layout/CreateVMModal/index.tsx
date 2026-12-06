import React, { useRef, useMemo, useEffect, useState } from 'react';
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
import { useCloudImages, useInstallers, useNodeIsos } from './useNodeProvisioning';
import { unattendedPayload, unattendedProblems } from './UnattendedCard';
import { LIMITS, VM_NAME_HINT, busLimits, inRange, isValidVmName, overfullBuses, sshKeysProblem } from './vmFormRules';
import { findCiTemplate, templateScript } from '../../../cloudInit/appTemplates';
import { useTemplateVars } from '../../../cloudInit/useTemplateVars';

// ── API helpers ──────────────────────────────────────────────────────────────

const createVM = async (node: string, vmCreate: VMCreate): Promise<string> => {
  const { data } = await api.post<string>(`/vm/${node}`, vmCreate);
  return data;
};

/** The backend runs every check the create would (node, name, disks, cloud image, unattended answers) without creating anything. */
const checkVM = async (node: string, vmCreate: VMCreate) => {
  try {
    await api.post(`/vm/${node}/check`, vmCreate);
  } catch (err: any) {
    // A backend from before the check route answers 404: deploy as before rather than refuse everything.
    if (err?.response?.status === 404 && err?.response?.data?.detail === 'Not Found') {
      console.warn('POST /vm/{node}/check is missing (backend not restarted?): deploying without the pre-flight check.');
      return;
    }
    throw err;
  }
};

const saveVMConfig = async (userDir: string, config: unknown) => {
  const { data } = await api.post<{ saved: string; path: string }>(`/user/${userDir}/vm-configs`, config);
  return data;
};

const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));

/** Poll a Proxmox task until it stops; throws if it fails. */
const waitForTask = async (node: string, upid: string, intervalMs = 1500) => {
  for (;;) {
    const { data: t } = await api.get<TaskStatus>(`/task/${node}/${upid}`);
    if (t.status === 'stopped') {
      if (t.exitstatus !== 'OK') throw new Error(t.exitstatus || 'task failed');
      return;
    }
    await sleep(intervalMs);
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
const errorText = (error: any) => {
  const d = error?.response?.data?.detail;
  if (typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map((x: any) => x?.msg ?? String(x)).join('; '); // FastAPI 422
  return error?.message || 'Unknown error';
};

const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type=hidden]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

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

/** What the form is busy with after Deploy (closing is refused meanwhile). */
type Phase = 'checking' | 'uploading' | 'deploying' | null;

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
  const dialogRef = useRef<HTMLDivElement>(null);
  const { state, nodeOptions, draggables, resetAll } = useVMFormState(node);
  const cloudImages = useCloudImages(state.selectedNode, isOpen);
  const installers = useInstallers(isOpen && state.isoMode === 'iso');
  const nodeIsos = useNodeIsos(state.selectedNode, isOpen);
  const userDataEnabled = !!cloudImages.data?.user_data_enabled;
  const userDataNote = cloudImages.isError
    ? 'Could not check whether custom scripts work on this node.'
    : cloudImages.data?.user_data_note ?? (cloudImages.data ? undefined : 'Checking the node…');
  const [phase, setPhase] = useState<Phase>(null);
  /** ISO upload progress: undefined = idle, number = % sent to the backend, null = backend -> Proxmox. */
  const [uploadPct, setUploadPct] = useState<number | null | undefined>(undefined);
  /** The server's refusal, shown in the form (the form stays open so nothing typed is lost). */
  const [formError, setFormError] = useState('');
  // Read by the Escape listener and the backdrop, whose closures would otherwise see a stale value.
  const busyRef = useRef<Phase>(null);
  busyRef.current = phase;
  /** What the OS catalog makes of the chosen ISO (set by OsSourceSection). */
  const [isoOs, setIsoOs] = useState<IsoOsInfo | null>(null);
  const unattendedOn = state.isoMode === 'iso' && state.ua.enabled && !!isoOs?.unattended;
  // The chosen Cloud-Init template (the user's own from Integrations, or a built-in example) and its variables.
  const ciScript = useMemo(() => templateScript(findCiTemplate(state.ciTemplateId)), [state.ciTemplateId]);
  const ciVars = useTemplateVars(ciScript);

  // Slots the unattended install's extra CDs take (backend: seed CD on ide3, virtio-win on sata5).
  const delivery = isoOs?.installer ? installers.data?.installers[isoOs.installer]?.delivery : undefined;
  const isWindowsUa = unattendedOn && isoOs?.installer === 'windows';
  const nodeHasVirtio = !!nodeIsos.data?.some(i => i.os?.role === 'drivers');
  const overfull = overfullBuses(state.diskController, state.extraDisks,
    busLimits({ seedCd: unattendedOn && delivery === 'seed_iso', virtioCd: isWindowsUa && nodeHasVirtio }));
  const sshKeyError = state.isoMode === 'qcow2' ? sshKeysProblem(state.sshKey) : '';
  const cloudNeedsLogin = state.isoMode === 'qcow2' && !state.password && !state.sshKey.trim();

  /** Everything that keeps Deploy disabled, in form order; the first one is shown next to the button. */
  const blockers = useMemo(() => {
    const b: string[] = [];
    if (!state.vmName) b.push('Enter a base hostname.');
    else if (!isValidVmName(state.vmName)) b.push(`Base hostname: ${VM_NAME_HINT}`);
    if (!inRange(state.instanceCount, LIMITS.qty)) b.push(`Qty: ${LIMITS.qty.min} to ${LIMITS.qty.max}.`);
    if (state.isoMode === 'qcow2' ? !state.osVersion : !(state.isoFile || state.isoVolid)) {
      b.push(state.isoMode === 'qcow2' ? 'Choose an OS image.' : 'Choose an ISO on the node, or one to upload.');
    }
    if (unattendedOn) {
      if (Object.keys(unattendedProblems(state.ua, isoOs)).length) b.push('Complete the unattended install answers.');
      if (delivery === 'seed_iso' && installers.data && !installers.data.seed_iso_available) b.push('The server can’t build the unattended seed CD (pycdlib missing).');
      if (delivery === 'http' && installers.data && !installers.data.http_base_url) b.push('The server doesn’t know its address on the VM network (AUTOINSTALL_BASE_URL).');
      if (isWindowsUa && !nodeHasVirtio && ['VirtIO SCSI', 'VirtIO Block'].includes(state.diskController)) {
        b.push('Windows can’t see a VirtIO disk without virtio-win.iso on the node: choose SATA under Storage.');
      }
    }
    if (overfull.length) b.push(`Too many disks on ${overfull.join(', ')}.`);
    if (!inRange(state.cpus, LIMITS.cpus)) b.push(`vCPUs: ${LIMITS.cpus.min} to ${LIMITS.cpus.max}.`);
    if (!inRange(state.ram, LIMITS.ram)) b.push(`RAM: ${LIMITS.ram.min} to ${LIMITS.ram.max} MB.`);
    if (state.isoMode === 'qcow2') {
      // Cloud-Init settings live in Optional Configuration.
      if (!isValidCiUser(state.ciUser)) b.push('Optional Configuration: fix the login user.');
      if (state.password && !state.isPasswordValid) b.push('Optional Configuration: confirm the password.');
      if (sshKeyError) b.push('Optional Configuration: fix the SSH key.');
      if (cloudNeedsLogin) b.push('Optional Configuration: set a password or an SSH key (cloud images have no default password).');
    }
    return b;
  }, [state.vmName, state.instanceCount, state.isoMode, state.osVersion, state.isoFile, state.isoVolid, unattendedOn,
      state.ua, isoOs, delivery, installers.data, isWindowsUa, nodeHasVirtio, state.diskController, overfull.join(),
      state.cpus, state.ram, state.ciUser, state.password, state.isPasswordValid, sshKeyError, cloudNeedsLogin]);
  const isFormValid = blockers.length === 0 && phase === null;

  // A refusal is about what was sent: drop it once the user changes something.
  useEffect(() => { setFormError(''); }, [state.vmName, state.instanceCount, state.selectedNode, state.isoMode, state.osVersion,
    state.isoFile, state.isoVolid, state.ua, state.diskController, state.diskSizeGb, state.extraDisks, state.nics,
    state.cpus, state.ram, state.useUEFI, state.ciUser, state.password, state.sshKey, state.ciTemplateId]);

  const refuseWhileBusy = () => {
    const p = busyRef.current;
    if (!p) return false;
    addAlert(p === 'uploading' ? 'The ISO is still uploading. Wait for it to finish.'
      : p === 'checking' ? 'Still checking the settings with the server. Wait a moment.'
      : 'The first VM is being created. Wait a moment.', 'warning');
    return true;
  };

  const handleClose = () => {
    // Closing mid-deploy would still upload/create once the work finishes, so wait for it.
    if (refuseWhileBusy()) return;
    resetAll();
    setFormError('');
    closeModal();
  };

  // "New template" leaves for the Cloud-Init page and keeps the form as it is (reopening resumes it).
  const navigateToCloudInit = () => {
    if (refuseWhileBusy()) return;
    state.setOptionalOpen(false);
    onNavigateToCloudInit();
  };

  // Escape closes only the top-most dialog: the Advanced modal if it is open, otherwise the whole form.
  // Pickers inside the form (OS list, ISO picker) stop Escape themselves while they are open.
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

  // Give focus back to whatever opened the form when it closes.
  const openerRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (isOpen) {
      openerRef.current = document.activeElement as HTMLElement | null;
      return;
    }
    const opener = openerRef.current;
    openerRef.current = null;
    if (opener?.isConnected) opener.focus();
  }, [isOpen]);

  /** Keep Tab inside the top-most dialog (Advanced Provisioning when open, else this form). */
  const trapTab = (e: React.KeyboardEvent) => {
    if (e.key !== 'Tab') return;
    const root = state.optionalOpen
      ? (dialogRef.current?.parentElement?.querySelector<HTMLElement>('[data-lpve-dialog=advanced]') ?? null)
      : dialogRef.current;
    if (!root) return;
    const items = Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(el => el.getClientRects().length > 0);
    if (!items.length) return;
    const first = items[0], last = items[items.length - 1];
    const active = document.activeElement as HTMLElement | null;
    if (!active || !root.contains(active)) { e.preventDefault(); first.focus(); }
    else if (e.shiftKey && active === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && active === last) { e.preventDefault(); first.focus(); }
  };

  // A click on the backdrop closes the form only when the press started on the backdrop too: a text selection
  // dragged out of a field (or a drag that ends outside the form) ends with a click on the backdrop.
  const downOnBackdrop = useRef(false);

  /** Follow one create task in the background and report how it ended. Brief network errors don't end it. */
  const trackTask = async (taskNode: string, upid: string, name: string) => {
    let misses = 0;
    for (;;) {
      try {
        const { data: t } = await api.get<TaskStatus>(`/task/${taskNode}/${upid}`);
        misses = 0;
        if (t.status === 'stopped') {
          if (t.exitstatus !== 'OK') addAlert(`Deployment of ${name} failed: ${t.exitstatus}`, 'error');
          else addAlert(`${name} deployed successfully.`, 'success');
          queryClient.invalidateQueries({ queryKey: ['vms'] });
          return;
        }
      } catch {
        if (++misses >= 6) {
          addAlert(`Lost track of ${name}'s deployment (the server didn't answer). Check the dashboard.`, 'warning');
          queryClient.invalidateQueries({ queryKey: ['vms'] });
          return;
        }
      }
      await sleep(misses ? 3000 : 1500);
    }
  };

  /** Create one VM after the form closed; the result arrives as an alert. */
  const createInBackground = async (taskNode: string, vmCreate: VMCreate) => {
    try {
      const upid = await createVM(taskNode, vmCreate);
      await trackTask(taskNode, upid, vmCreate.name);
    } catch (err) {
      addAlert(`Deployment of ${vmCreate.name} failed: ${errorText(err)}`, 'error');
      queryClient.invalidateQueries({ queryKey: ['vms'] });
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!isFormValid) return;
    setFormError('');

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

    const generatedInstances = Array.from({ length: state.instanceCount }, (_, i) =>
      state.instanceCount > 1 ? `${state.vmName}-${i + 1}` : state.vmName);

    const payloadsFor = (source: string): VMCreate[] => generatedInstances.map(finalName => ({
      name: finalName,
      cpus: state.cpus,
      ram: state.ram,
      create_mode: state.isoMode,
      source,
      uefi: state.useUEFI,
      serial0: state.serialPort ? 'socket' : undefined,
      disk_size: state.diskSizeGb,
      disk_controller: state.diskController,
      // No storage: the backend puts extra disks where it puts the boot disk.
      extra_disks: state.extraDisks.map(d => ({ controller: d.controller, size: d.sizeGb })),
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

    // 1. Ask the server whether it would create these, before uploading anything or closing the form. The
    //    instances differ only in their "-N" suffix, so the first and the last cover them all.
    const upload = !isCloud && state.isoFile ? state.isoFile : null;
    const planned = payloadsFor(isCloud ? state.osVersion : upload ? upload.name : state.isoVolid);
    setPhase('checking');
    try {
      for (const p of planned.length > 1 ? [planned[0], planned[planned.length - 1]] : planned) await checkVM(node, p);
    } catch (err) {
      setFormError(errorText(err));
      setPhase(null);
      return;
    }

    // 2. ISO picked from disk: upload it once, then every instance boots from it.
    let isoSource = state.isoVolid;
    if (upload) {
      try {
        setPhase('uploading');
        setUploadPct(0);
        isoSource = await uploadIso(node, upload, setUploadPct);
        queryClient.invalidateQueries({ queryKey: ['node-isos', node] });
      } catch (err) {
        setFormError(`Uploading ${upload.name} failed: ${errorText(err)}`);
        setPhase(null);
        return; // keep the form open so the user can retry
      } finally {
        setUploadPct(undefined);
      }
    }
    const imageSource = isCloud ? state.osVersion : isoSource;
    const payloads = payloadsFor(imageSource);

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
        uefi: state.useUEFI,
        serialPortEnabled: isCloud || state.serialPort,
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

    if (auth.user_dir) {
      try {
        await saveVMConfig(auth.user_dir, fullConfig);
      } catch (err) {
        console.error('Configuration history save failed', err);
      }
    } else {
      console.warn('No user folder in this session: the deployment history record was not saved.');
    }

    // 3. ISO mode: Proxmox answers at once, so wait until it has accepted the first VM before closing. (Cloud mode
    //    answers only after the disk import, minutes later; the check above already covered its refusals.)
    let rest = payloads;
    if (!isCloud) {
      setPhase('deploying');
      try {
        const upid = await createVM(node, payloads[0]);
        void trackTask(node, upid, payloads[0].name);
      } catch (err) {
        setFormError(`Proxmox refused ${payloads[0].name}: ${errorText(err)}`);
        setPhase(null);
        return;
      }
      rest = payloads.slice(1);
    }

    addAlert(
      isCloud
        ? `Deploying ${payloads.length} instance(s) from the cloud image. This takes a minute while the disk is imported.`
        : unattendedOn
          ? `Deploying ${payloads.length} instance(s) with an unattended ${isoOs?.name ?? ''} install. The VM starts now; open its console to watch (usually 5–20 minutes).`
          : `Deploying ${payloads.length} instance(s)…`,
      'info',
    );
    setPhase(null);
    busyRef.current = null;
    handleClose();

    // Results arrive per instance as alerts. Stagger requests so concurrent creates are less likely to race for
    // the same VMID (the backend retries that too).
    for (const [i, vmCreate] of rest.entries()) {
      if (i > 0 || !isCloud) await sleep(400);
      void createInBackground(node, vmCreate);
    }
  };

  if (!isOpen) return null;

  const busy = phase !== null;
  const deployLabel = phase === 'checking' ? 'Checking…'
    : phase === 'uploading' ? (uploadPct === null || uploadPct === undefined ? 'Storing ISO on node…' : `Uploading ISO ${uploadPct}%`)
    : phase === 'deploying' ? 'Deploying…'
    : `Deploy ${state.instanceCount > 1 ? `${state.instanceCount} Instances` : 'Instance'}`;

  return (
    <div
      className="fixed inset-0 flex items-start justify-center z-50 overflow-y-auto pt-3 pb-12"
      onMouseDown={(e) => { downOnBackdrop.current = e.target === e.currentTarget; }}
      onClick={(e) => {
        if (downOnBackdrop.current && e.target === e.currentTarget) handleClose();
        downOnBackdrop.current = false;
      }}
      onKeyDown={trapTab}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="lpve-createvm-title"
        className="bg-gray-50 rounded-3xl shadow-2xl border border-gray-300 w-full max-w-7xl mx-4 overflow-hidden relative"
        style={draggables.main.modalStyle}
      >
        <div {...draggables.main.dragHandleProps} className="flex items-center justify-between px-6 py-3 border-b border-gray-100 bg-white/80 cursor-grab active:cursor-grabbing">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-gradient-to-br from-blue-600 to-indigo-700 flex items-center justify-center shadow-lg shadow-blue-500/20">
              <Server size={20} className="text-white" />
            </div>
            <div>
              <h2 id="lpve-createvm-title" className="text-lg font-bold text-gray-900">Deploy New Instance</h2>
              <p className="text-xs text-gray-500 font-medium">Configure virtual machine resources</p>
            </div>
          </div>
          <button type="button" onClick={handleClose} aria-label="Close" className="p-2 rounded-xl text-gray-400 hover:text-gray-900 hover:bg-gray-100 transition-all">
            <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" aria-hidden="true"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /></svg>
          </button>
        </div>

        <form onSubmit={handleSubmit} noValidate>
          <div className="p-6 grid grid-cols-1 lg:grid-cols-12 gap-6">
            <div className="lg:col-span-8 space-y-3">
              <InstanceIdentityCard
                vmName={state.vmName} setVmName={state.setVmName}
                selectedNode={state.selectedNode} setSelectedNode={state.setSelectedNode}
                instanceCount={state.instanceCount} setInstanceCount={state.setInstanceCount}
                nameError={state.nameError} setNameError={state.setNameError}
                isValidName={isValidVmName}
                nodeOptions={nodeOptions}
              />

              <OsSourceSection
                isoMode={state.isoMode} setIsoMode={state.setIsoMode}
                osVersion={state.osVersion} setOsVersion={state.setOsVersion}
                isoFile={state.isoFile} setIsoFile={state.setIsoFile}
                isoVolid={state.isoVolid} setIsoVolid={state.setIsoVolid}
                uploadNew={state.isoUploadNew} setUploadNew={state.setIsoUploadNew}
                isoFileRef={isoFileRef} addAlert={addAlert}
                node={state.selectedNode}
                ua={state.ua} setUa={state.setUa}
                vmName={state.vmName} instanceCount={state.instanceCount}
                uefi={state.useUEFI} diskController={state.diskController}
                diskSizeGb={state.diskSizeGb}
                onIsoOsChange={setIsoOs}
              />

              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                <StorageCard
                  diskController={state.diskController} setDiskController={state.setDiskController}
                  diskSizeGb={state.diskSizeGb} setDiskSizeGb={state.setDiskSizeGb}
                  extraDisks={state.extraDisks} setExtraDisks={state.setExtraDisks}
                  overfull={overfull}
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
                isoMode={state.isoMode}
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

          {formError && (
            <div className="mx-8 mb-4 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800" role="alert" data-testid="create-vm-error">
              <b>Not deployed.</b> {formError}
            </div>
          )}

          <div className="flex items-center justify-end px-8 py-6 bg-white border-t border-gray-100 gap-3">
            {!busy && blockers.length > 0 && (
              <p className="mr-auto text-[11px] font-medium text-gray-500" role="status" data-testid="create-vm-blocker">
                {blockers[0]}{blockers.length > 1 ? ` (+${blockers.length - 1} more)` : ''}
              </p>
            )}
            <button type="button" onClick={handleClose} className="px-6 py-2.5 rounded-xl text-sm font-bold text-gray-500 hover:bg-gray-50 transition-all">Discard</button>
            <button type="submit" disabled={!isFormValid} aria-busy={busy || undefined}
              className="px-8 py-2.5 bg-blue-600 hover:bg-blue-700 disabled:bg-gray-100 disabled:text-gray-400 text-white rounded-xl text-sm font-bold transition-all shadow-lg shadow-blue-500/25 active:scale-95">
              {deployLabel}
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
        onNavigateToCloudInit={navigateToCloudInit}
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
        sshKeyError={sshKeyError}
        needsLogin={cloudNeedsLogin}
      />
    </div>
  );
};

export default CreateVMModal;
