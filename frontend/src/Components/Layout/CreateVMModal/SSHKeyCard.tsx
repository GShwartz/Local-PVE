import { useId } from 'react';
import { Key } from 'lucide-react';

interface SSHKeyCardProps {
  sshKey: string;
  onSSHKeyChange: (key: string) => void;
  /** Why the keys are refused ('' when fine). */
  error?: string;
}

const SSHKeyCard = ({ sshKey, onSSHKeyChange, error }: SSHKeyCardProps) => {
  const id = useId();
  return (
    <div className="bg-gray-50/50 rounded-xl border border-gray-200 p-4 space-y-3">
      <div className="flex items-center gap-2 mb-1">
        <Key size={14} className="text-blue-500" />
        <label htmlFor={`${id}-keys`} className="text-xs font-bold text-gray-700 uppercase tracking-tight">Public SSH Key</label>
      </div>
      <textarea
        id={`${id}-keys`}
        value={sshKey}
        onChange={(e) => onSSHKeyChange(e.target.value)}
        spellCheck={false}
        aria-invalid={!!error || undefined}
        aria-describedby={error ? `${id}-keys-err` : undefined}
        className={`w-full h-24 border rounded-lg px-3 py-2 text-[11px] font-mono text-gray-800 bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/20 focus:border-blue-500 transition-all resize-none shadow-sm ${error ? 'border-red-300' : 'border-gray-300'}`}
        placeholder="ssh-ed25519 AAAA... user@host"
      />
      {error ? (
        <p id={`${id}-keys-err`} className="text-[10px] text-red-600 font-bold">{error}</p>
      ) : (
        <p className="text-[10px] text-gray-400 font-medium">
          Paste your public key(s), one per line, for passwordless authentication.
        </p>
      )}
    </div>
  );
};

export default SSHKeyCard;
