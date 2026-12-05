import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { RefreshCw, WifiOff } from 'lucide-react';
import styles from '../../../CSS/ExpandedArea.module.css';
import HelpTip from '../../common/HelpTip';
import { Spinner } from '../../TableComponents/ExpandedRow/Firewall/FirewallControls';
import { agentActionKey, agentErrorText, runActionResult, type Agent } from '../agentsApi';

export { Spinner };
export { HelpP, HelpList } from '../../common/HelpTip';

export interface AgentCardProps {
  agent: Agent;
  /** May run this card's actions (role-based access: admins, or an operator with the card's permission). */
  canAct: boolean;
  /** May load what the card shows. Every role for cards that only read status (permissions_pure.STATUS_READS);
   *  else the same as canAct. Defaults to canAct. */
  canRead?: boolean;
  addAlert: (msg: string, type: string) => void;
}

/**
 * A card's header: title (an h5, like the VM cards), an optional "i" help button (HelpTip: what the
 * card does, where and as whom it runs, side effects), optional badge and controls on the right.
 */
export const CardHead = ({
  id, title, badge, help, children,
}: { id: string; title: string; badge?: ReactNode; help?: ReactNode; children?: ReactNode }) => (
  <div className={styles.cardHeader}>
    <div className="flex items-center gap-2 flex-wrap min-w-0">
      <h5 id={id} className={styles.cardTitle}>{title}</h5>
      {help && <HelpTip label={title}>{help}</HelpTip>}
      {badge}
    </div>
    {children && <div className="flex items-center gap-2 flex-wrap justify-end">{children}</div>}
  </div>
);

export const ReloadButton = ({ label, onClick, spinning, disabled }: {
  label: string; onClick: () => void; spinning?: boolean; disabled?: boolean;
}) => (
  <button
    type="button"
    onClick={onClick}
    disabled={disabled}
    title={label}
    aria-label={label}
    className="p-2 rounded-lg text-gray-500 hover:bg-gray-200 hover:text-gray-900 transition-colors disabled:opacity-40 disabled:cursor-not-allowed disabled:hover:bg-transparent"
  >
    <RefreshCw size={15} className={spinning ? 'animate-spin' : ''} aria-hidden="true" />
  </button>
);

export const OfflineNote = ({ what = 'Actions' }: { what?: string }) => (
  <p className="flex items-center gap-2 text-sm text-gray-600 bg-gray-100 border border-gray-200 rounded-lg px-3 py-2">
    <WifiOff size={15} aria-hidden="true" className="shrink-0" />
    {what} need the agent online.
  </p>
);

export const ErrorNote = ({ children }: { children: ReactNode }) => (
  <p className="text-sm text-red-700 bg-red-50 border border-red-200 rounded-lg px-3 py-2">{children}</p>
);

export const Loading = ({ children }: { children: ReactNode }) => (
  <p className="flex items-center gap-2 text-sm text-gray-500" role="status"><Spinner /> {children}</p>
);

/** Small primary/neutral/danger button in the cards' style. */
export const CardButton = ({
  children, onClick, disabled, tone = 'blue', type = 'button', busy, title,
}: {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  tone?: 'blue' | 'red' | 'gray' | 'amber';
  type?: 'button' | 'submit';
  busy?: boolean;
  title?: string;
}) => {
  const tones = {
    blue: 'bg-blue-600 text-white hover:bg-blue-700',
    red: 'bg-red-600 text-white hover:bg-red-700',
    amber: 'bg-amber-600 text-white hover:bg-amber-700',
    gray: 'border border-gray-300 text-gray-700 hover:bg-gray-100',
  };
  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      title={title}
      aria-busy={busy || undefined}
      className={`inline-flex items-center justify-center gap-1.5 h-8 px-3 rounded-lg text-xs font-semibold transition-colors
                  disabled:opacity-45 disabled:cursor-not-allowed ${tones[tone]}`}
    >
      {busy && <Spinner />}
      {children}
    </button>
  );
};

/**
 * A read-type action (processes.list, rdp.status, …) as a query: runs only while `enabled`
 * (admin and online), never retried, kept until reloaded. `params` must be stable.
 */
export const useAgentRead = <R,>(
  agent: Agent, action: string, enabled: boolean, opts: { params?: Record<string, unknown>; waitS?: number } = {},
) => useQuery({
  queryKey: agentActionKey(agent.id, action),
  queryFn: ({ signal }) => runActionResult<R>(agent.id, action, opts.params ?? {}, { waitS: opts.waitS ?? 10, signal }),
  enabled,
  retry: false,
  staleTime: Infinity,
  refetchOnWindowFocus: false,
});

export const readError = (err: unknown) => agentErrorText(err);

/** "label  value" line for definition-style info. */
export const InfoLine = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="lp-ag-info-line">
    <dt>{label}</dt>
    <dd>{children}</dd>
  </div>
);
