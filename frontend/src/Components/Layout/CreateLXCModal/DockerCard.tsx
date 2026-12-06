import { useId, useState } from 'react';
import { Package, Plus, Trash2, Upload } from 'lucide-react';
import { ErrorText, Switch, ValidatedInput, useValidity } from './fields';
import {
  DOCKER_LIMITS, DOCKER_NAME_PATTERN, defaultImage, newEnv, newPort,
  type DockerEnvState, type DockerPortState, type DockerProblems, type DockerState, type RestartPolicy,
} from './lxcForm';

/*
 * Create LXC → "Deploy a Dockerfile" (the user's choices, 2026-12-06: only here; SSH with a one-time key; Dockerfile
 * pasted or uploaded plus run options; Docker CE or Podman). After the first start the backend signs in to the new
 * container once over SSH, removes its one-time key, installs the runtime, builds the image and runs it. Progress
 * comes as navbar alerts; the log is on the container's "Docker app" card on the dashboard.
 */

interface Props {
  docker: DockerState;
  setDocker: (patch: Partial<DockerState>) => void;
  problems: DockerProblems;
  count: number;
}

const RESTART: { value: RestartPolicy; label: string }[] = [
  { value: 'unless-stopped', label: 'Unless stopped (recommended)' },
  { value: 'always', label: 'Always' },
  { value: 'on-failure', label: 'On failure' },
  { value: 'no', label: 'Never' },
];

const RUNTIMES = [
  { value: 'docker', label: 'Docker CE', hint: "Docker's own packages (download.docker.com)." },
  { value: 'podman', label: 'Podman', hint: "The distribution's package; no daemon. Short image names come from Docker Hub." },
] as const;

const kb = (n: number) => (n < 1024 ? `${n} bytes` : `${(n / 1024).toFixed(1)} KB`);

const PortRow = ({ port, index, problems, onPatch, onRemove }: {
  port: DockerPortState; index: number; problems: { host?: string; container?: string };
  onPatch: (p: Partial<DockerPortState>) => void; onRemove: () => void;
}) => {
  const id = useId();
  return (
    <li className="lp-lxc-row">
      <ValidatedInput id={`${id}-h`} label="Port on the container" inputMode="numeric" required error={problems.host}
        value={port.host} onChange={(v) => onPatch({ host: v.trim() })} placeholder="8080"
        aria-label={`Port ${index + 1}: port on the container`} />
      <ValidatedInput id={`${id}-c`} label="App port" inputMode="numeric" required error={problems.container}
        value={port.container} onChange={(v) => onPatch({ container: v.trim() })} placeholder="80"
        aria-label={`Port ${index + 1}: the app's port`} />
      <div className="lp-lxc-field lp-lxc-proto">
        <label className="lp-lxc-label" htmlFor={`${id}-p`}>Protocol</label>
        <select id={`${id}-p`} className="lp-lxc-input" value={port.proto}
          onChange={(e) => onPatch({ proto: e.target.value as 'tcp' | 'udp' })}>
          <option value="tcp">TCP</option>
          <option value="udp">UDP</option>
        </select>
      </div>
      <button type="button" className="lp-lxc-icon lp-lxc-row-x" aria-label={`Remove port ${index + 1}`}
        title="Remove" onClick={onRemove}>
        <Trash2 size={14} aria-hidden="true" />
      </button>
    </li>
  );
};

const EnvRow = ({ env, index, problems, onPatch, onRemove }: {
  env: DockerEnvState; index: number; problems: { name?: string; value?: string };
  onPatch: (p: Partial<DockerEnvState>) => void; onRemove: () => void;
}) => {
  const id = useId();
  return (
    <li className="lp-lxc-row lp-lxc-row-env">
      <ValidatedInput id={`${id}-n`} label="Name" required error={problems.name} className="font-mono"
        value={env.name} onChange={(v) => onPatch({ name: v.trim() })} placeholder="DB_HOST"
        aria-label={`Variable ${index + 1}: name`} />
      <ValidatedInput id={`${id}-v`} label="Value" error={problems.value} className="font-mono"
        value={env.value} onChange={(v) => onPatch({ value: v })} aria-label={`Variable ${index + 1}: value`} />
      <button type="button" className="lp-lxc-icon lp-lxc-row-x" aria-label={`Remove variable ${index + 1}`}
        title="Remove" onClick={onRemove}>
        <Trash2 size={14} aria-hidden="true" />
      </button>
    </li>
  );
};

const DockerCard = ({ docker: d, setDocker, problems, count }: Props) => {
  const id = useId();
  const [fileError, setFileError] = useState<string | null>(null);
  const dfRef = useValidity<HTMLTextAreaElement>(problems.dockerfile);
  const bytes = new TextEncoder().encode(d.dockerfile).length;

  const load = async (file: File | undefined) => {
    setFileError(null);
    if (!file) return;
    if (file.size > DOCKER_LIMITS.dockerfileBytes) {
      setFileError(`${file.name} is ${kb(file.size)}; a Dockerfile can be at most ${DOCKER_LIMITS.dockerfileBytes / 1024} KB.`);
      return;
    }
    const text = await file.text();
    if (text.includes('\0')) {
      setFileError(`${file.name} isn't a text file.`);
      return;
    }
    setDocker({ dockerfile: text, fileName: file.name });
  };

  const patchPort = (key: number, p: Partial<DockerPortState>) =>
    setDocker({ ports: d.ports.map((x) => (x.key === key ? { ...x, ...p } : x)) });
  const patchEnv = (key: number, p: Partial<DockerEnvState>) =>
    setDocker({ env: d.env.map((x) => (x.key === key ? { ...x, ...p } : x)) });

  return (
    <div className="lp-lxc-card" data-testid="lxc-docker">
      <p className="lp-lxc-title"><Package size={12} aria-hidden="true" /> Docker app</p>
      <Switch id={`${id}-on`} label="Deploy a Dockerfile" checked={d.enabled} error={problems.template}
        hint="After the first start, Local-PVE signs in over SSH once, installs the runtime, builds your image and runs it."
        onChange={(on) => setDocker({ enabled: on })} />

      {d.enabled && (
        <>
          <p className="lp-lxc-hint">
            The container gets nesting and starts right after it is created. Local-PVE adds a
            one-time SSH key next to yours and deletes it as soon as it is in; your own password or key is still needed.
            {count > 1 ? ` Each of the ${count} containers gets the same app.` : ''}
          </p>

          <fieldset className="lp-lxc-choices">
            <legend className="lp-lxc-label">Runtime</legend>
            {RUNTIMES.map((r) => (
              <label key={r.value} className="lp-lxc-choice">
                <input type="radio" name={`${id}-rt`} value={r.value} checked={d.runtime === r.value}
                  aria-describedby={`${id}-rt-${r.value}`} onChange={() => setDocker({ runtime: r.value })} />
                <span>
                  <span className="lp-lxc-choice-label">{r.label}</span>
                  <span id={`${id}-rt-${r.value}`} className="lp-lxc-hint">{r.hint}</span>
                </span>
              </label>
            ))}
          </fieldset>

          <div className="lp-lxc-field">
            <div className="flex items-end justify-between gap-2 flex-wrap">
              <label className="lp-lxc-label" htmlFor={`${id}-df`}>Dockerfile</label>
              <label className="lp-lxc-btn lp-lxc-file">
                <Upload size={13} aria-hidden="true" /> Upload…
                <input type="file" className="sr-only" aria-describedby={`${id}-df-hint`}
                  onChange={(e) => { void load(e.target.files?.[0]); e.target.value = ''; }} />
              </label>
            </div>
            <span id={`${id}-df-hint`} className="lp-lxc-hint">
              {d.fileName ? `From ${d.fileName}, ${kb(bytes)}. You can still edit it here.` : 'Paste it, or upload the file.'}
              {' '}Single-file builds only: COPY and ADD can't reach files on your computer.
            </span>
            <textarea ref={dfRef} id={`${id}-df`} required className="lp-lxc-input lp-lxc-textarea lp-lxc-dockerfile"
              value={d.dockerfile} spellCheck={false} autoCapitalize="off" autoComplete="off" wrap="off"
              placeholder={'FROM nginx:alpine\nRUN echo "Hello from Local-PVE" > /usr/share/nginx/html/index.html\nEXPOSE 80'}
              aria-describedby={`${id}-df-hint`} data-error={`${id}-df-err`}
              onChange={(e) => setDocker({ dockerfile: e.target.value, fileName: '' })} />
            <ErrorText id={`${id}-df-err`} message={problems.dockerfile} />
            {fileError && <p className="lp-lxc-alert" role="alert">{fileError}</p>}
          </div>

          <div className="lp-lxc-grid">
            <ValidatedInput id={`${id}-name`} label="App name" hint="The container's name inside the LXC." required
              pattern={DOCKER_NAME_PATTERN} error={problems.name} value={d.name}
              onChange={(v) => setDocker({ name: v.trim() })} placeholder="app" />
            <ValidatedInput id={`${id}-img`} label="Image tag" optional hint={`Empty = ${defaultImage(d.name)}`}
              error={problems.image} value={d.image} onChange={(v) => setDocker({ image: v.trim() })}
              placeholder={defaultImage(d.name)} />
            <div className="lp-lxc-field">
              <label className="lp-lxc-label" htmlFor={`${id}-rs`}>Restart</label>
              <span className="lp-lxc-hint">When the app stops or the container reboots.</span>
              <select id={`${id}-rs`} className="lp-lxc-input" value={d.restart}
                onChange={(e) => setDocker({ restart: e.target.value as RestartPolicy })}>
                {RESTART.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
            </div>
          </div>

          <fieldset className="lp-lxc-group">
            <legend className="lp-lxc-label">Published ports<span className="lp-lxc-opt"> (optional)</span></legend>
            <p className="lp-lxc-hint">Reach the app at the container's address on the first port.</p>
            {d.ports.length > 0 && (
              <ul className="lp-lxc-rows">
                {d.ports.map((p, i) => (
                  <PortRow key={p.key} port={p} index={i} problems={problems.ports[i] ?? {}}
                    onPatch={(x) => patchPort(p.key, x)} onRemove={() => setDocker({ ports: d.ports.filter((x) => x.key !== p.key) })} />
                ))}
              </ul>
            )}
            <button type="button" className="lp-lxc-btn lp-lxc-add" disabled={d.ports.length >= DOCKER_LIMITS.ports}
              onClick={() => setDocker({ ports: [...d.ports, newPort()] })}>
              <Plus size={13} aria-hidden="true" /> Add port
            </button>
          </fieldset>

          <fieldset className="lp-lxc-group">
            <legend className="lp-lxc-label">Environment variables<span className="lp-lxc-opt"> (optional)</span></legend>
            <p className="lp-lxc-hint">Passed to the app; not written to the audit log or Local-PVE's own log.</p>
            {d.env.length > 0 && (
              <ul className="lp-lxc-rows">
                {d.env.map((e, i) => (
                  <EnvRow key={e.key} env={e} index={i} problems={problems.env[i] ?? {}}
                    onPatch={(x) => patchEnv(e.key, x)} onRemove={() => setDocker({ env: d.env.filter((x) => x.key !== e.key) })} />
                ))}
              </ul>
            )}
            <button type="button" className="lp-lxc-btn lp-lxc-add" disabled={d.env.length >= DOCKER_LIMITS.env}
              onClick={() => setDocker({ env: [...d.env, newEnv()] })}>
              <Plus size={13} aria-hidden="true" /> Add variable
            </button>
          </fieldset>
        </>
      )}
    </div>
  );
};

export default DockerCard;
