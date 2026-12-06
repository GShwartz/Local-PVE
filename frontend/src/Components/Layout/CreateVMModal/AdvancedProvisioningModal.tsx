import { useRef } from 'react';
import { X, Settings2, Info, User, AlertTriangle, FileCode } from 'lucide-react';
import CloudInitCard from './CloudInitCard';
import type { useTemplateVars } from '../../../cloudInit/useTemplateVars';
import PasswordCard from './PasswordCard';
import SSHKeyCard from './SSHKeyCard';

interface Props {
  isOpen: boolean;
  onClose: () => void;
  draggableProps: any;
  modalStyle: any;
  ciTemplateId: string;
  setCiTemplateId: (id: string) => void;
  onNavigateToCloudInit: () => void;
  password: string;
  setPassword: (p: string) => void;
  setIsPasswordValid: (v: boolean) => void;
  sshKey: string;
  setSshKey: (k: string) => void;
  ciUser: string;
  setCiUser: (u: string) => void;
  /** Cloud-Init only applies to cloud images; in ISO mode these settings are not used. */
  isoMode: 'qcow2' | 'iso';
  /** Switch the Create VM form to Cloud Image mode (shown in the ISO notice). */
  onSwitchToCloudImage?: () => void;
  /** False when the backend has no SNIPPETS_PATH, so custom scripts cannot be delivered. */
  userDataEnabled: boolean;
  /** Server's reason when scripts are unavailable. */
  userDataNote?: string;
  /** Variables of the chosen Cloud-Init template. */
  templateVars?: ReturnType<typeof useTemplateVars>;
  /** Why the SSH keys are refused ('' when fine). */
  sshKeyError?: string;
  /** Cloud images need a password or an SSH key to sign in at all. */
  needsLogin?: boolean;
}

const AdvancedProvisioningModal = ({
  isOpen,
  onClose,
  draggableProps,
  modalStyle,
  ciTemplateId,
  setCiTemplateId,
  onNavigateToCloudInit,
  setPassword,
  setIsPasswordValid,
  password,
  sshKey,
  setSshKey,
  ciUser,
  setCiUser,
  isoMode,
  onSwitchToCloudImage,
  userDataEnabled,
  templateVars,
  userDataNote,
  sshKeyError,
  needsLogin,
}: Props) => {
  const cloudInitApplies = isoMode === 'qcow2';
  // Close on a click on the backdrop only when the press started there too: a text selection dragged out of a
  // field ends with a click on the backdrop, which must not close the dialog.
  const downOnBackdrop = useRef(false);
  // Stay mounted while the Create VM form is open and only hide when closed, so the password and
  // confirmation typed here survive closing and reopening this dialog. The parent form unmounts it
  // (clearing everything) when the whole Create VM modal closes.
  return (
    <div
      className={`fixed inset-0 z-[70] items-center justify-center p-6 bg-black/55 backdrop-blur-[2px] animate-in fade-in duration-200 ${isOpen ? 'flex' : 'hidden'}`}
      aria-hidden={!isOpen}
      onMouseDown={(e) => { downOnBackdrop.current = e.target === e.currentTarget; }}
      onClick={(e) => {
        // Stop the click from reaching the Create VM backdrop, which would close and reset the whole form.
        e.stopPropagation();
        if (downOnBackdrop.current && e.target === e.currentTarget) onClose();
        downOnBackdrop.current = false;
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="lpve-advprov-title"
        data-lpve-dialog="advanced"
        className="bg-surface-raised rounded-[2rem] shadow-2xl border border-gray-300 w-full max-w-4xl overflow-hidden flex flex-col relative"
        style={{ ...modalStyle, maxHeight: '90vh' }}
      >
        {/* Header - More refined with a subtle gradient handle */}
        <div
          {...draggableProps}
          className="px-8 py-5 border-b border-gray-200 flex justify-between items-center cursor-grab active:cursor-grabbing bg-surface-raised sticky top-0 z-10"
        >
          <div className="flex items-center gap-4">
            <div className="w-10 h-10 rounded-xl bg-blue-50 flex items-center justify-center text-blue-600 shadow-inner">
              <Settings2 size={22} />
            </div>
            <div>
              <h3 id="lpve-advprov-title" className="text-lg font-extrabold text-gray-900 tracking-tight">Advanced Provisioning</h3>
              <p className="text-xs text-gray-500 font-medium">Configure authentication and automation</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="p-2.5 hover:bg-gray-100 text-gray-400 hover:text-gray-900 rounded-xl transition-all active:scale-90"
          >
            <X size={20} />
          </button>
        </div>

        {/* Content Area */}
        <div className="p-8 space-y-8 overflow-y-auto custom-scrollbar bg-gray-50">
          
          {/* Info Banner - Optional professional touch */}
          {cloudInitApplies ? (
            <div className="flex items-start gap-3 p-4 bg-blue-50 border border-blue-200 rounded-2xl">
              <Info size={18} className="text-blue-500 mt-0.5" />
              <p className="text-xs text-blue-800 leading-relaxed font-medium">
                These settings will be applied via <b>Cloud-Init</b> during the initial boot process. 
                Ensure your selected OS image supports Cloud-Init for these configurations to take effect.
                {needsLogin && (
                  <b className="block mt-1 text-amber-800" data-testid="ci-needs-login">
                    Set a password or an SSH key: cloud images have no default password, so you couldn't sign in.
                  </b>
                )}
              </p>
            </div>
          ) : (
            <div className="flex items-start gap-3 p-4 bg-amber-50 border border-amber-200 rounded-2xl">
              <AlertTriangle size={18} className="text-amber-600 mt-0.5 flex-shrink-0" />
              <p className="text-xs text-amber-800 leading-relaxed font-medium">
                <b>ISO install:</b> Cloud-Init is not used, so these settings are ignored. Set the user and
                password in the OS installer instead, or switch to a cloud image and pick it under
                Operating System Source.
              </p>
              {onSwitchToCloudImage && (
                <button
                  type="button"
                  onClick={onSwitchToCloudImage}
                  className="ml-auto flex-shrink-0 self-center flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-bold
                             bg-white text-amber-800 border border-amber-300 hover:bg-amber-100 transition-colors
                             focus:outline-none focus:ring-2 focus:ring-amber-400"
                >
                  <FileCode size={14} /> Switch to Cloud Image
                </button>
              )}
            </div>
          )}

          <fieldset disabled={!cloudInitApplies} className="space-y-8">

          <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
            {/* Logic remains identical, but wrapped in consistent spacing */}
            <div className="space-y-2">
              <label className="text-[11px] font-black text-gray-400 uppercase tracking-widest ml-1">Deployment Script</label>
              <CloudInitCard 
                value={ciTemplateId} 
                onChange={setCiTemplateId} 
                onNavigateToCloudInit={onNavigateToCloudInit} 
                disabledReason={userDataEnabled ? undefined : `${userDataNote ?? 'Custom scripts are unavailable.'} The VM is created without one.`}
                templateVars={templateVars}
              />
            </div>
            
            <div className="space-y-2">
              <label className="text-[11px] font-black text-gray-400 uppercase tracking-widest ml-1">System Access</label>
              <div className="bg-gray-50/50 rounded-xl border border-gray-200 p-4 space-y-2">
                <div className="flex items-center gap-2">
                  <User size={14} className="text-blue-500" />
                  <span className="text-xs font-bold text-gray-700 uppercase tracking-tight">Login User</span>
                </div>
                <input
                  type="text"
                  value={ciUser}
                  onChange={(e) => setCiUser(e.target.value.toLowerCase())}
                  placeholder="Image default"
                  maxLength={32}
                  className="w-full border rounded-lg px-3 py-2 text-sm text-gray-800 bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500 transition-all border-gray-300 shadow-sm"
                />
                {ciUser !== '' && !/^[a-z_][a-z0-9_-]{0,31}$/.test(ciUser) && (
                  <p className="text-[10px] text-red-600 font-medium">Use lowercase letters, digits, - or _, starting with a letter or _.</p>
                )}
              </div>
              <PasswordCard
                password={password}
                onPasswordChange={(pass, valid) => { 
                  setPassword(pass); 
                  setIsPasswordValid(valid); 
                }} 
              />
            </div>
          </div>

          <div className="space-y-2">
            <label className="text-[11px] font-black text-gray-400 uppercase tracking-widest ml-1">Identification</label>
            <SSHKeyCard
              sshKey={sshKey}
              onSSHKeyChange={setSshKey}
              error={cloudInitApplies ? sshKeyError : ''}
            />
          </div>
          </fieldset>
        </div>

        {/* Footer - Floating style */}
        <div className="px-8 py-5 bg-surface-raised border-t border-gray-200 flex justify-between items-center">
          <p className="text-[11px] text-gray-400 font-bold uppercase tracking-wider">
            Kept until you deploy or discard
          </p>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="px-6 py-2.5 text-sm font-bold text-gray-600 hover:bg-gray-100 rounded-xl transition-colors"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onClose}
              className="px-8 py-2.5 bg-blue-600 hover:bg-blue-700 text-white rounded-xl font-bold text-sm shadow-lg shadow-blue-500/25 transition-all active:scale-95"
            >
              Confirm Settings
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default AdvancedProvisioningModal;
