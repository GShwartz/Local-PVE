import React from 'react';
import { HardDrive } from 'lucide-react';
import NumberField from './NumberField';
import { LIMITS } from './vmFormRules';

interface ResourceAllocationCardProps {
  cpus: number;
  setCpus: (n: number) => void;
  ram: number;
  setRam: (n: number) => void;
  useUEFI: boolean;
  setUseUEFI: React.Dispatch<React.SetStateAction<boolean>>;
  serialPort: boolean;
  setSerialPort: React.Dispatch<React.SetStateAction<boolean>>;
  powerOn: boolean;
  setPowerOn: React.Dispatch<React.SetStateAction<boolean>>;
  /** Cloud images always get a serial console (the backend adds it), so the switch is locked on there. */
  isoMode: 'qcow2' | 'iso';
}

interface ToggleProps {
  label: string;
  sub: string;
  value: boolean;
  onChange: (v: boolean) => void;
  color?: string;
  /** Shown on, not changeable (sub explains why). */
  locked?: boolean;
}

// Defined at module level: a component declared inside render is a new type each render, so React
// would remount the button on every click (losing keyboard focus).
const Toggle = ({ label, sub, value, onChange, color = 'bg-blue-600', locked }: ToggleProps) => (
  <div className="flex items-center justify-between">
    <div>
      <p className="text-sm font-bold text-gray-800">{label}</p>
      <p className="text-[10px] text-gray-400 font-medium">{sub}</p>
    </div>
    <button
      type="button"
      role="switch"
      aria-checked={value}
      aria-label={label}
      aria-disabled={locked || undefined}
      onClick={() => { if (!locked) onChange(!value); }}
      className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${
        value ? color : 'bg-gray-200'
      } ${locked ? 'opacity-60 cursor-not-allowed' : ''}`}
    >
      <span
        className={`inline-block h-4 w-4 transform rounded-full bg-[#fff] transition-transform ${
          value ? 'translate-x-6' : 'translate-x-1'
        }`}
      />
    </button>
  </div>
);

const ResourceAllocationCard = ({
  cpus,
  setCpus,
  ram,
  setRam,
  useUEFI,
  setUseUEFI,
  serialPort,
  setSerialPort,
  powerOn,
  setPowerOn,
  isoMode,
}: ResourceAllocationCardProps) => {
  const cloud = isoMode === 'qcow2';
  const cpuPresets = [1, 2, 4, 8];
  const ramPresets = [2048, 4096, 8192, 16384];


  return (
    <div className="bg-white rounded-2xl border border-gray-200 p-5 space-y-6 shadow-sm">
      <p className="text-[12px] font-bold text-red-800 uppercase tracking-widest flex items-center gap-2">
        <HardDrive size={12} /> Resource Allocation
      </p>

      <div className="space-y-4">
        {/* CPU Section */}
        <div className="space-y-2">
          <div className="flex justify-between items-end">
            <label className="text-[10px] font-bold text-gray-400 uppercase ml-1">vCPUs</label>
            <div className="w-20">
               <NumberField
                aria-label="vCPUs"
                min={LIMITS.cpus.min}
                max={LIMITS.cpus.max}
                value={cpus}
                onChange={setCpus}
                className="w-full text-right bg-transparent border-none text-sm font-bold text-blue-600 focus:outline-none aria-[invalid=true]:text-red-600"
              />
            </div>
          </div>
          <div className="grid grid-cols-4 gap-2">
            {cpuPresets.map((o) => (
              <button
                key={o}
                type="button"
                onClick={() => setCpus(o)}
                className={`py-2 text-xs font-bold rounded-xl border transition-all ${
                  cpus === o ? 'bg-blue-600 text-white border-blue-600' : 'bg-white border-gray-200 text-gray-600 hover:bg-gray-50'
                }`}
              >
                {o}
              </button>
            ))}
          </div>
        </div>

        {/* RAM Section */}
        <div className="space-y-2">
          <div className="flex justify-between items-end">
            <label className="text-[10px] font-bold text-gray-400 uppercase ml-1">RAM (MB)</label>
            <div className="w-24">
               <NumberField
                aria-label="RAM (MB)"
                min={LIMITS.ram.min}
                max={LIMITS.ram.max}
                value={ram}
                onChange={setRam}
                title={`${LIMITS.ram.min} to ${LIMITS.ram.max} MB`}
                className="w-full text-right bg-transparent border-none text-sm font-bold text-blue-600 focus:outline-none aria-[invalid=true]:text-red-600"
              />
            </div>
          </div>
          <div className="grid grid-cols-4 gap-2">
            {ramPresets.map((o) => (
              <button
                key={o}
                type="button"
                onClick={() => setRam(o)}
                className={`py-2 text-[10px] font-bold rounded-xl border transition-all ${
                  ram === o ? 'bg-blue-600 text-white border-blue-600' : 'bg-white border-gray-200 text-gray-600 hover:bg-gray-50'
                }`}
              >
                {o >= 1024 ? `${o / 1024}GB` : `${o}M`}
              </button>
            ))}
          </div>
        </div>

        {/* Toggles */}
        <div className="pt-4 border-t border-gray-100 space-y-4">
          <Toggle label="UEFI (OVMF)" sub="Modern OS boot; Secure Boot stays off" value={useUEFI} onChange={setUseUEFI} />
          <Toggle label="Serial Port (0)" sub={cloud ? 'Always on for cloud images' : 'Enable xterm.js console'}
            value={cloud || serialPort} onChange={setSerialPort} locked={cloud} />
          <Toggle label="Auto-Start" sub="Power on after deploy" value={powerOn} onChange={setPowerOn} color="bg-emerald-500" />
        </div>
      </div>
    </div>
  );
};

export default ResourceAllocationCard;
