// OsSourceSection.tsx — choose a cloud image (qcow2) or an ISO (file picker / drag-drop / path on the node)
import React, { useState } from 'react';
import { FileCode, Upload, Check, Terminal } from 'lucide-react';
import OsDropdown from './OsDropdown';

interface OsSourceSectionProps {
  isoMode: 'qcow2' | 'iso';
  setIsoMode: (mode: 'qcow2' | 'iso') => void;
  osVersion: string;
  setOsVersion: (version: string) => void;
  isoFile: File | null;
  setIsoFile: (file: File | null) => void;
  addAlert: (message: string, type: string) => void;
  isoFileRef: React.RefObject<HTMLInputElement>;
  isoPath: string;
  setIsoPath: (path: string) => void;
}

const fieldBase = 'w-full border rounded-xl px-4 py-2.5 text-sm text-gray-800 bg-white focus:outline-none focus:ring-4 focus:ring-blue-500/10 focus:border-blue-500 transition-all border-gray-200 shadow-sm';
const cardCls = 'bg-white rounded-2xl border border-gray-200 p-5 space-y-4 shadow-sm hover:shadow-md transition-shadow duration-300';
const cardTitle = 'text-[12px] font-bold text-red-800 uppercase tracking-widest mb-2 flex items-center gap-2';

const OsSourceSection = ({
  isoMode,
  setIsoMode,
  osVersion,
  setOsVersion,
  isoFile,
  setIsoFile,
  addAlert,
  isoFileRef,
  isoPath,
  setIsoPath,
}: OsSourceSectionProps) => {
  const [useManualPath, setUseManualPath] = useState(false);
  const [isDragging, setIsDragging] = useState(false);

  // File picker and manual path are mutually exclusive: switching clears the other value
  const toggleManualPath = () => {
    if (useManualPath) setIsoPath('');
    else setIsoFile(null);
    setUseManualPath(!useManualPath);
  };

  const handleDrop = (e: React.DragEvent<HTMLButtonElement>) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.iso')) {
      addAlert(`"${file.name}" is not an .iso file`, 'error');
      return;
    }
    setIsoFile(file);
  };

  return (
    <div className={cardCls}>
      <div className="flex items-center gap-2 mb-1">
        <Upload size={14} className="text-blue-600" />
        <label className={cardTitle.replace('mb-2', 'mb-0')}>Operating System Source</label>
      </div>

      <div className="grid grid-cols-2 gap-4">
        <button
          type="button"
          onClick={() => setIsoMode('qcow2')}
          className={`flex items-center gap-3 p-4 rounded-2xl border-2 transition-all text-left ${isoMode === 'qcow2' ? 'border-blue-600 bg-blue-50 ring-4 ring-blue-500/5' : 'border-gray-100 hover:border-gray-200 bg-gray-50/50'}`}
        >
          <div className={`p-2 rounded-lg ${isoMode === 'qcow2' ? 'bg-blue-600 text-white' : 'bg-white text-gray-400 border border-gray-200'}`}>
            <FileCode size={18} />
          </div>
          <div>
            <p className={`text-sm font-bold ${isoMode === 'qcow2' ? 'text-blue-900' : 'text-gray-700'}`}>Cloud Image</p>
            <p className="text-[10px] text-gray-500 font-medium">Fast-boot qcow2</p>
          </div>
          {isoMode === 'qcow2' && <Check size={16} className="ml-auto text-blue-600" />}
        </button>

        <button
          type="button"
          onClick={() => setIsoMode('iso')}
          className={`flex items-center gap-3 p-4 rounded-2xl border-2 transition-all text-left ${isoMode === 'iso' ? 'border-blue-600 bg-blue-50 ring-4 ring-blue-500/5' : 'border-gray-100 hover:border-gray-200 bg-gray-50/50'}`}
        >
          <div className={`p-2 rounded-lg ${isoMode === 'iso' ? 'bg-blue-600 text-white' : 'bg-white text-gray-400 border border-gray-200'}`}>
            <Upload size={18} />
          </div>
          <div>
            <p className={`text-sm font-bold ${isoMode === 'iso' ? 'text-blue-900' : 'text-gray-700'}`}>ISO File</p>
            <p className="text-[10px] text-gray-500 font-medium">Manual install</p>
          </div>
          {isoMode === 'iso' && <Check size={16} className="ml-auto text-blue-600" />}
        </button>
      </div>

      {isoMode === 'qcow2' ? (
        <div className="relative animate-in fade-in slide-in-from-top-2">
          <OsDropdown value={osVersion} onSelect={setOsVersion} addAlert={addAlert} />
        </div>
      ) : (
        <div className="animate-in fade-in slide-in-from-top-2 space-y-3">
          {!useManualPath ? (
            <button
              type="button"
              onClick={() => isoFileRef.current?.click()}
              onDragOver={(e) => { e.preventDefault(); setIsDragging(true); }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={handleDrop}
              className={`${fieldBase} border-dashed border-2 py-4 flex flex-col items-center justify-center gap-2 group hover:bg-blue-50/50 hover:border-blue-300 ${isDragging ? 'bg-blue-50/50 border-blue-400' : ''}`}
            >
              <div className="w-10 h-10 rounded-full bg-gray-100 flex items-center justify-center group-hover:bg-blue-100 transition-colors">
                <Upload size={20} className="text-gray-400 group-hover:text-blue-600" />
              </div>
              <span className={isoFile ? 'text-sm font-bold text-gray-900' : 'text-sm font-medium text-gray-400'}>
                {isoFile ? isoFile.name : 'Select or drop .iso image'}
              </span>
            </button>
          ) : (
            <div className="relative">
              <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none">
                <Terminal size={18} className="text-gray-400" />
              </div>
              <input
                type="text"
                value={isoPath}
                onChange={(e) => setIsoPath(e.target.value)}
                placeholder="/var/lib/vz/template/iso/image.iso"
                className={`${fieldBase} pl-11`}
              />
            </div>
          )}
          
          <div className="flex justify-end">
            <button
              type="button"
              onClick={toggleManualPath}
              className="text-[10px] font-bold text-blue-600 uppercase tracking-wider hover:text-blue-700 transition-colors"
            >
              {useManualPath ? '← Use File Picker' : 'Enter Local Path (Headless/Linux)'}
            </button>
          </div>

          <input
            ref={isoFileRef}
            type="file"
            accept=".iso,application/x-cd-image"
            className="hidden"
            onChange={(e) => setIsoFile(e.target.files?.[0] ?? null)}
          />
        </div>
      )}
    </div>
  );
};

export default OsSourceSection;
