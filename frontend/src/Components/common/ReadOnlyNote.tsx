import { Lock } from 'lucide-react';
import '../../CSS/access.css';

/** One line at the top of a page the user may look at but not change (role-based access). */
const ReadOnlyNote = ({ children }: { children?: React.ReactNode }) => (
  <p className="lp-readonly-note" role="note">
    <Lock size={14} aria-hidden="true" className="shrink-0" />
    <span>{children ?? 'Read-only: only an administrator can change this page.'}</span>
  </p>
);

export default ReadOnlyNote;
