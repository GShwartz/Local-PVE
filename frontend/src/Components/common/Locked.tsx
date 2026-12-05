import type { ReactNode } from 'react';
import '../../CSS/access.css';

/**
 * Read-only area for a user who may not act here (role-based access, src/access.ts). A native
 * `<fieldset disabled>` with `display: contents`: every button, input, select and textarea inside is disabled by the
 * browser (no click, no keyboard, announced as unavailable), and the layout doesn't change. Always rendered, so
 * toggling `locked` never remounts the children. Links and other non-form elements stay usable.
 */
const Locked = ({ locked, reason, children }: { locked: boolean; reason?: string; children: ReactNode }) => (
  <fieldset disabled={locked} className="lp-locked" title={locked ? reason : undefined}>
    {children}
  </fieldset>
);

export default Locked;
