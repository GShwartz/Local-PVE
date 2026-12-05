import { useEffect, useId, useRef, useState, type ChangeEvent, type FormEvent } from 'react';
import { KeyRound, Plug } from 'lucide-react';
import type { ConnectParams } from './sshProtocol';

/*
 * The SSH connect form shown in a fresh window (and after "Reconnect"). Nothing is stored:
 * the secrets go to the session once, and this form's fields are emptied on submit.
 */

const MAX_KEY_BYTES = 64 * 1024;

interface ConnectFormProps {
  vmName: string;
  ips: string[];
  initialUsername: string;
  registerFocus: (fn: () => void) => void;
  onSubmit: (params: ConnectParams) => void;
}

const ConnectForm = ({ vmName, ips, initialUsername, registerFocus, onSubmit }: ConnectFormProps) => {
  const id = useId();
  const [host, setHost] = useState(ips[0] ?? '');
  const [port, setPort] = useState('22');
  const [username, setUsername] = useState(initialUsername);
  const [method, setMethod] = useState<'password' | 'key'>('password');
  const [password, setPassword] = useState('');
  const [privateKey, setPrivateKey] = useState('');
  const [passphrase, setPassphrase] = useState('');
  const [fileNote, setFileNote] = useState('');
  const userRef = useRef<HTMLInputElement>(null);
  const passRef = useRef<HTMLInputElement>(null);
  const keyRef = useRef<HTMLTextAreaElement>(null);

  // The VM's addresses can change while the window is open (it's reopened from the menu).
  useEffect(() => {
    if (host && !ips.includes(host)) setHost(ips[0] ?? '');
    else if (!host && ips.length) setHost(ips[0]);
  }, [ips, host]);

  useEffect(() => {
    registerFocus(() => {
      if (!userRef.current?.value) userRef.current?.focus();
      else if (method === 'password') passRef.current?.focus();
      else keyRef.current?.focus();
    });
  }, [registerFocus, method]);

  const onPickFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const input = e.currentTarget;
    const file = input.files?.[0];
    input.value = ''; // the same file can be picked again; no reference kept
    if (!file) return;
    if (file.size > MAX_KEY_BYTES) {
      setFileNote(`"${file.name}" is too big for a private key.`);
      return;
    }
    const text = await file.text();
    if (!/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/.test(text)) {
      setFileNote(`"${file.name}" doesn't look like a private key (no "BEGIN … PRIVATE KEY" line).`);
      return;
    }
    setPrivateKey(text);
    setFileNote(`Loaded "${file.name}".`);
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const params: ConnectParams = {
      host: host || undefined,
      port: Number(port) || 22,
      username: username.trim(),
      ...(method === 'password'
        ? { password }
        : { private_key: privateKey, passphrase: passphrase || undefined }),
    };
    // Empty the fields now: the secrets live only in `params` until the session sends them.
    setPassword('');
    setPrivateKey('');
    setPassphrase('');
    setFileNote('');
    onSubmit(params);
  };

  return (
    <form className="lp-term-form" onSubmit={submit} aria-describedby={`${id}-intro`}>
      <p id={`${id}-intro`} className="lp-term-form-intro">
        Sign in to <strong>{vmName}</strong> over SSH. Credentials are sent once and never stored.
      </p>

      <div className="lp-term-form-row">
        <div className="lp-term-field lp-term-field-grow">
          {ips.length > 0 ? (
            <>
              <label htmlFor={`${id}-host`}>Host</label>
              <select id={`${id}-host`} value={host} onChange={e => setHost(e.target.value)}>
                {ips.map(ip => <option key={ip} value={ip}>{ip}</option>)}
              </select>
            </>
          ) : (
            <p className="lp-term-field-note">
              <span className="lp-term-label">Host</span>
              No address known yet. The server uses the VM's first address from the guest agent.
            </p>
          )}
        </div>
        <div className="lp-term-field lp-term-field-port">
          <label htmlFor={`${id}-port`}>Port</label>
          <input
            id={`${id}-port`}
            type="number"
            inputMode="numeric"
            min={1}
            max={65535}
            required
            value={port}
            onChange={e => setPort(e.target.value)}
          />
        </div>
      </div>

      <div className="lp-term-field">
        <label htmlFor={`${id}-user`}>Username</label>
        <input
          ref={userRef}
          id={`${id}-user`}
          type="text"
          required
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          value={username}
          onChange={e => setUsername(e.target.value)}
        />
      </div>

      <fieldset className="lp-term-field">
        <legend>Sign in with</legend>
        <div className="lp-term-seg">
          <label>
            <input type="radio" name={`${id}-method`} value="password" checked={method === 'password'} onChange={() => setMethod('password')} />
            <span>Password</span>
          </label>
          <label>
            <input type="radio" name={`${id}-method`} value="key" checked={method === 'key'} onChange={() => setMethod('key')} />
            <span>Private key</span>
          </label>
        </div>
      </fieldset>

      {method === 'password' ? (
        <div className="lp-term-field">
          <label htmlFor={`${id}-pass`}>Password</label>
          <input
            ref={passRef}
            id={`${id}-pass`}
            type="password"
            required
            autoComplete="off"
            value={password}
            onChange={e => setPassword(e.target.value)}
          />
        </div>
      ) : (
        <>
          <div className="lp-term-field">
            <div className="lp-term-label-row">
              <label htmlFor={`${id}-key`}>Private key</label>
              <label className="lp-term-file">
                <input type="file" accept=".pem,.key,.ppk,text/plain,application/x-pem-file" onChange={onPickFile} />
                <KeyRound size={13} aria-hidden="true" />
                <span>Load from file…</span>
              </label>
            </div>
            <textarea
              ref={keyRef}
              id={`${id}-key`}
              required
              rows={5}
              spellCheck={false}
              autoComplete="off"
              placeholder="-----BEGIN OPENSSH PRIVATE KEY-----"
              value={privateKey}
              onChange={e => setPrivateKey(e.target.value)}
              aria-describedby={`${id}-filenote`}
            />
            <p id={`${id}-filenote`} className="lp-term-field-note" role="status">{fileNote}</p>
          </div>
          <div className="lp-term-field">
            <label htmlFor={`${id}-phrase`}>Passphrase <span className="lp-term-optional">(optional)</span></label>
            <input
              id={`${id}-phrase`}
              type="password"
              autoComplete="off"
              value={passphrase}
              onChange={e => setPassphrase(e.target.value)}
            />
          </div>
        </>
      )}

      <div className="lp-term-form-actions">
        <button type="submit" className="lp-term-primary">
          <Plug size={14} aria-hidden="true" />
          Connect
        </button>
      </div>
    </form>
  );
};

export default ConnectForm;
