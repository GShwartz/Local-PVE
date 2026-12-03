import { X, Settings2, Info } from 'lucide-react';
import CloudInitCard from './CloudInitCard';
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
}: Props) => {
  // Stay mounted while the Create VM form is open and only hide when closed, so the password and
  // confirmation typed here survive closing and reopening this dialog. The parent form unmounts it
  // (clearing everything) when the whole Create VM modal closes.
  return (
    <div
      className={`fixed inset-0 z-[70] items-center justify-center p-6 bg-slate-900/30 animate-in fade-in duration-200 ${isOpen ? 'flex' : 'hidden'}`}
      aria-hidden={!isOpen}
      onClick={(e) => {
        // Stop the click from reaching the Create VM backdrop, which would close and reset the whole form.
        e.stopPropagation();
        onClose();
      }}
    >
      <div
        className="bg-white rounded-[2rem] shadow-2xl border border-gray-100 w-full max-w-4xl overflow-hidden flex flex-col relative"
        style={{ ...modalStyle, maxHeight: '90vh' }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header - More refined with a subtle gradient handle */}
        <div
          {...draggableProps}
          className="px-8 py-5 border-b border-gray-100 flex justify-between items-center cursor-grab active:cursor-grabbing bg-white/50 sticky top-0 z-10"
        >
          <div className="flex items-center gap-4">
            <div className="w-10 h-10 rounded-xl bg-blue-50 flex items-center justify-center text-blue-600 shadow-inner">
              <Settings2 size={22} />
            </div>
            <div>
              <h3 className="text-lg font-extrabold text-gray-900 tracking-tight">Advanced Provisioning</h3>
              <p className="text-xs text-gray-500 font-medium">Configure authentication and automation</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2.5 hover:bg-gray-100 text-gray-400 hover:text-gray-900 rounded-xl transition-all active:scale-90"
          >
            <X size={20} />
          </button>
        </div>

        {/* Content Area */}
        <div className="p-8 space-y-8 overflow-y-auto custom-scrollbar bg-[#fcfdfe]">
          
          {/* Info Banner - Optional professional touch */}
          <div className="flex items-start gap-3 p-4 bg-blue-50/50 border border-blue-100 rounded-2xl">
            <Info size={18} className="text-blue-500 mt-0.5" />
            <p className="text-xs text-blue-800 leading-relaxed font-medium">
              These settings will be applied via <b>Cloud-Init</b> during the initial boot process. 
              Ensure your selected OS image supports Cloud-Init for these configurations to take effect.
            </p>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
            {/* Logic remains identical, but wrapped in consistent spacing */}
            <div className="space-y-2">
              <label className="text-[11px] font-black text-gray-400 uppercase tracking-widest ml-1">Deployment Script</label>
              <CloudInitCard 
                value={ciTemplateId} 
                onChange={setCiTemplateId} 
                onNavigateToCloudInit={onNavigateToCloudInit} 
              />
            </div>
            
            <div className="space-y-2">
              <label className="text-[11px] font-black text-gray-400 uppercase tracking-widest ml-1">System Access</label>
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
            />
          </div>
        </div>

        {/* Footer - Floating style */}
        <div className="px-8 py-5 bg-white border-t border-gray-100 flex justify-between items-center">
          <p className="text-[11px] text-gray-400 font-bold uppercase tracking-wider">
            Kept until you deploy or discard
          </p>
          <div className="flex gap-3">
            <button
              type="button"
              onClick={onClose}
              className="px-6 py-2.5 text-sm font-bold text-gray-500 hover:bg-gray-50 rounded-xl transition-colors"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onClose}
              className="px-8 py-2.5 bg-gray-900 text-white rounded-xl font-bold text-sm shadow-xl shadow-gray-200 hover:bg-black transition-all active:scale-95"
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
