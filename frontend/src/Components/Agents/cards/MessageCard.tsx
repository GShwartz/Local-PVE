import { useId, useState } from 'react';
import { MessageSquare, Send } from 'lucide-react';
import { useAgentJob, jobStateError } from '../useAgentJob';
import { useAgentDefaults, useDefaulted, withValue } from '../agentSettingsApi';
import {
  CardButton, CardHead, ErrorNote, HelpList, HelpP, OfflineNote, Spinner, type AgentCardProps,
} from './common';

interface MessageResult {
  response: 'ok' | 'yes' | 'no' | 'timeout' | 'cancelled' | 'closed' | 'no_user_session';
  shown_at?: string;
  answered_at?: string;
}

const RESPONSE_LABEL: Record<string, string> = {
  ok: 'Acknowledged (OK)',
  yes: 'Answered: Yes',
  no: 'Answered: No',
  timeout: 'Timed out (no response)',
  cancelled: 'Dismissed',
  closed: 'Closed',
  no_user_session: 'Nobody is logged on to show it to',
};

/*
 * Popup with acknowledgement (info.txt): shows a message box in the logged-on user's session and reports which
 * button they pressed, so the server knows the user saw it. Windows only (message.show).
 */
const MessageCard = ({ agent, isAdmin }: AgentCardProps) => {
  const uid = useId();
  // Pre-filled from Settings → Agents (per-agent override, else global).
  const { defaults } = useAgentDefaults(agent.id, isAdmin);
  const [title, setTitle] = useDefaulted<string>(defaults?.message.title, 'Message from IT');
  const [bodyText, setBodyText] = useState('');
  const [buttons, setButtons] = useDefaulted<'ok' | 'yesno'>(defaults?.message.buttons, 'ok');
  const [timeoutS, setTimeoutS] = useDefaulted<number>(defaults?.message.timeout_s, 0);
  const job = useAgentJob<MessageResult>(agent.id);
  const { state, running } = job;
  const titleId = `ag-msg-${agent.id}`;
  const can = isAdmin && agent.online;

  const send = () => {
    if (!can || running || !bodyText.trim()) return;
    void job.start('message.show', {
      title: title.trim() || 'Message', body: bodyText.trim(),
      buttons: buttons === 'yesno' ? ['yes', 'no'] : ['ok'], timeout_s: timeoutS,
    });
  };

  const err = jobStateError(state);
  const r = state.result;

  return (
    <section aria-labelledby={titleId} className="w-full text-left">
      <CardHead id={titleId} title="Popup message"
        help={<>
          <HelpP>Shows a message box on the screen of the user signed in now (<code>message.show</code>) and reports which button they pressed, so you know they saw it.</HelpP>
          <HelpList items={[
            agent.os === 'macos'
              ? 'On a Mac it is a dialog (osascript) in the session of the user signed in at the screen.'
              : 'It appears in the active user session, Remote Desktop sessions included, on top of other windows.',
            'This card waits for the answer. Auto-close dismisses the box after that time and reports "Timed out".',
            'With nobody signed in, nothing is shown and the result says so.',
          ]} />
          <HelpP>Default title, buttons and auto-close: Settings → Agents.</HelpP>
        </>}
        badge={<span className="text-xs text-gray-500">Shown to the logged-on user</span>} />
      {!agent.online && <div className="mb-3"><OfflineNote what="Messages" /></div>}

      <form onSubmit={(e) => { e.preventDefault(); send(); }} className="space-y-2">
        <fieldset disabled={!can || running} className="space-y-2">
          <label className="block text-xs text-gray-600">Title
            <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200}
              className="mt-1 w-full px-3 py-1.5 text-sm border border-gray-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          </label>
          <label className="block text-xs text-gray-600">Message
            <textarea value={bodyText} onChange={(e) => setBodyText(e.target.value)} rows={3} maxLength={4000}
              placeholder="This machine will be updated at 6pm. Please save your work."
              className="mt-1 w-full px-3 py-2 text-sm border border-gray-300 rounded-lg resize-y focus:outline-none focus:ring-2 focus:ring-blue-500/30 focus:border-blue-500" />
          </label>
          <div className="flex flex-wrap items-end gap-3">
            <div className="lp-seg lp-seg-sm" role="radiogroup" aria-label="Buttons" title="The buttons the user can answer with">
              {([['ok', 'OK'], ['yesno', 'Yes / No']] as const).map(([v, label]) => (
                <label key={v}>
                  <input type="radio" name={`${uid}-btns`} value={v} checked={buttons === v} onChange={() => setButtons(v)} />
                  <span>{label}</span>
                </label>
              ))}
            </div>
            <label className="flex items-center gap-2 text-xs text-gray-600"
              title="Close the message by itself after this long if nobody answers">
              Auto-close
              <select value={timeoutS} onChange={(e) => setTimeoutS(Number(e.target.value))}
                className="px-2 py-1 text-xs border border-gray-300 rounded-md">
                <option value={0}>never</option>
                {withValue([30, 60, 120, 300], timeoutS).filter((t) => t > 0).map((t) => <option key={t} value={t}>{t < 60 ? `${t} s` : `${t / 60} min`}</option>)}
              </select>
            </label>
          </div>
        </fieldset>
        <CardButton type="submit" disabled={!can || running || !bodyText.trim()} busy={running}
          title="Show the message on the user's screen and wait for the answer">
          {running ? <Spinner /> : <Send size={13} aria-hidden="true" />} Show message
        </CardButton>
      </form>

      {state.phase !== 'idle' && (
        <div className="mt-3 text-sm" role="status">
          {running && <p className="flex items-center gap-2 text-gray-600"><MessageSquare size={14} aria-hidden="true" /> Waiting for the user…</p>}
          {err && <ErrorNote>{err}</ErrorNote>}
          {!running && !err && r && (
            <p className={`font-semibold ${r.response === 'no_user_session' ? 'text-amber-700' : 'text-emerald-700'}`}>
              {RESPONSE_LABEL[r.response] ?? r.response}
            </p>
          )}
        </div>
      )}
    </section>
  );
};

export default MessageCard;
