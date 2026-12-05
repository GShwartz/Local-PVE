import { useEffect, useRef, type KeyboardEvent, type ReactNode } from 'react';
import { ClipboardCheck, ClipboardX, Command, Expand, Keyboard, LogOut, Maximize2, Minimize2, Monitor, Shrink } from 'lucide-react';

/*
 * The desktop tab's top bar (docs/REMOTE_DESKTOP_DESIGN.md §16.6.7): machine name + state dot, then a
 * toolbar: Ctrl+Alt+Del, Windows key, Fit / 1:1, clipboard indicator, full screen, Disconnect.
 *
 * The toolbar is one tab stop (focusgroup="toolbar", with a roving-tabindex fallback where focusgroup
 * isn't native). Unavailable buttons use aria-disabled so arrow keys still reach them.
 */

export type DotState = 'idle' | 'connecting' | 'connected' | 'ended' | 'error';

const DOT_TEXT: Record<DotState, string> = {
  idle: 'Not connected', connecting: 'Connecting', connected: 'Connected', ended: 'Disconnected', error: 'Error',
};

interface DesktopToolbarProps {
  name: string;
  dot: DotState;
  connected: boolean;
  canDisconnect: boolean;
  scale: 'fit' | 'real';
  onScale: (s: 'fit' | 'real') => void;
  onCtrlAltDel: () => void;
  onMetaKey: () => void;
  fullscreen: boolean;
  onFullscreen: () => void;
  onDisconnect: () => void;
  /** Clipboard sync needs a secure context (HTTPS or localhost). */
  clipboardAvailable: boolean;
  clipboardOn: boolean;
  onClipboard: (on: boolean) => void;
}

const supportsFocusgroup = typeof HTMLElement !== 'undefined' && 'focusGroup' in HTMLElement.prototype;

const ToolButton = ({
  label, title, onClick, disabled, pressed, children, tone, showLabel,
}: {
  label: string; title?: string; onClick: () => void; disabled?: boolean; pressed?: boolean; children: ReactNode;
  tone?: 'danger'; showLabel?: boolean;
}) => (
  <button
    type="button"
    className="lp-desktop-tool"
    data-tone={tone}
    aria-label={label}
    title={title ?? label}
    aria-disabled={disabled || undefined}
    aria-pressed={pressed}
    onClick={() => { if (!disabled) onClick(); }}
  >
    {children}
    {showLabel && <span className="lp-desktop-tool-label" aria-hidden="true">{label}</span>}
  </button>
);

const DesktopToolbar = ({
  name, dot, connected, canDisconnect, scale, onScale, onCtrlAltDel, onMetaKey, fullscreen, onFullscreen,
  onDisconnect, clipboardAvailable, clipboardOn, onClipboard,
}: DesktopToolbarProps) => {
  const barRef = useRef<HTMLDivElement>(null);

  // Roving tabindex where focusgroup isn't native.
  useEffect(() => {
    const bar = barRef.current;
    if (supportsFocusgroup || !bar) return;
    const items = () => Array.from(bar.querySelectorAll<HTMLButtonElement>('button'));
    const list = items();
    if (!list.some((b) => b.tabIndex === 0)) list.forEach((b, i) => { b.tabIndex = i ? -1 : 0; });
    const onFocusIn = (e: FocusEvent) => {
      const all = items();
      if (all.includes(e.target as HTMLButtonElement)) all.forEach((b) => { b.tabIndex = b === e.target ? 0 : -1; });
    };
    bar.addEventListener('focusin', onFocusIn);
    return () => bar.removeEventListener('focusin', onFocusIn);
  });

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (supportsFocusgroup) return;
    const list = Array.from(barRef.current?.querySelectorAll<HTMLButtonElement>('button') ?? []);
    const i = list.indexOf(document.activeElement as HTMLButtonElement);
    if (i < 0) return;
    const rtl = getComputedStyle(e.currentTarget).direction === 'rtl';
    const step: Record<string, number> = { ArrowRight: rtl ? -1 : 1, ArrowLeft: rtl ? 1 : -1 };
    let next = -1;
    if (e.key in step) next = (i + step[e.key] + list.length) % list.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = list.length - 1;
    if (next < 0) return;
    e.preventDefault();
    list[next].focus();
  };

  return (
    <header className="lp-desktop-bar">
      <Monitor size={16} className="lp-desktop-bar-icon" aria-hidden="true" />
      <h1 className="lp-desktop-title" title={name}>{name}</h1>
      <span className="lp-desktop-dot" data-state={dot}>
        <span className="lp-desktop-dot-mark" aria-hidden="true" />
        <span className="lp-desktop-dot-text">{DOT_TEXT[dot]}</span>
      </span>

      <div
        ref={barRef}
        role="toolbar"
        aria-label="Remote desktop"
        aria-controls="desktop-screen"
        className="lp-desktop-tools"
        onKeyDown={onKeyDown}
        {...({ focusgroup: 'toolbar wrap' } as Record<string, string>)}
      >
        <div role="group" aria-label="Keys" className="lp-desktop-group">
          <ToolButton label="Send Ctrl+Alt+Del" onClick={onCtrlAltDel} disabled={!connected} showLabel>
            <Keyboard size={16} aria-hidden="true" />
          </ToolButton>
          <ToolButton label="Windows key" onClick={onMetaKey} disabled={!connected}>
            <Command size={16} aria-hidden="true" />
          </ToolButton>
        </div>
        <span role="separator" aria-orientation="vertical" className="lp-desktop-sep" />
        <div role="group" aria-label="Scale" className="lp-desktop-group">
          <ToolButton label="Fit to window" onClick={() => onScale('fit')} pressed={scale === 'fit'} disabled={!connected}>
            <Shrink size={16} aria-hidden="true" />
          </ToolButton>
          <ToolButton label="Actual size (1:1)" onClick={() => onScale('real')} pressed={scale === 'real'} disabled={!connected}>
            <Expand size={16} aria-hidden="true" />
          </ToolButton>
        </div>
        <span role="separator" aria-orientation="vertical" className="lp-desktop-sep" />
        <div role="group" aria-label="View" className="lp-desktop-group">
          <ToolButton
            label="Clipboard sync"
            title={!clipboardAvailable ? 'Clipboard sync needs HTTPS or localhost' : clipboardOn ? 'Clipboard sync on' : 'Clipboard sync off'}
            onClick={() => onClipboard(!clipboardOn)}
            pressed={clipboardAvailable && clipboardOn}
            disabled={!clipboardAvailable}
          >
            {clipboardAvailable && clipboardOn ? <ClipboardCheck size={16} aria-hidden="true" /> : <ClipboardX size={16} aria-hidden="true" />}
          </ToolButton>
          <ToolButton label="Full screen" onClick={onFullscreen} pressed={fullscreen}>
            {fullscreen ? <Minimize2 size={16} aria-hidden="true" /> : <Maximize2 size={16} aria-hidden="true" />}
          </ToolButton>
          <ToolButton label="Disconnect" onClick={onDisconnect} disabled={!canDisconnect} tone="danger" showLabel>
            <LogOut size={16} aria-hidden="true" />
          </ToolButton>
        </div>
      </div>
    </header>
  );
};

export default DesktopToolbar;
