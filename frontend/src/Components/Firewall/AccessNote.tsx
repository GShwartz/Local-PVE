import { FiLock } from 'react-icons/fi';
import { errorMessage } from '../TableComponents/ExpandedRow/Firewall/firewallUtils';

/**
 * Why a firewall couldn't be loaded. A 403 is the Proxmox account's privileges, not a bug:
 * the datacenter, node and security-group firewalls need Sys.Audit to read and Sys.Modify to
 * change, which the VM-level role of the app's own account doesn't include.
 */
export const LoadError = ({ error, what, path }: { error: unknown; what: string; path: string }) => {
  const status = (error as any)?.response?.status;
  if (status === 403) {
    return (
      <div role="alert" className="flex gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
        <FiLock className="w-4 h-4 mt-0.5 shrink-0" aria-hidden="true" />
        <div className="space-y-1">
          <p className="font-semibold">Your Proxmox account can't read {what}.</p>
          <p>
            It needs the <code className="font-mono text-xs">Sys.Audit</code> privilege on <code className="font-mono text-xs">{path}</code> to
            read it and <code className="font-mono text-xs">Sys.Modify</code> to change it. App users act through the app's own Proxmox
            account, so that account needs them; or sign in with a Proxmox user that has them.
          </p>
        </div>
      </div>
    );
  }
  return <p role="alert" className="text-sm text-red-600">Couldn't load {what}: {errorMessage(error)}</p>;
};
