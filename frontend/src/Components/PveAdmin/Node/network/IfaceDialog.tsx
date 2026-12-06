import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Check, Field, FormDialog, Note, inputCls } from '../../ui';
import { errorText } from '../../pveAdminApi';
import { errorField, netApi, netKey, type IfaceBody, type NetIface, type NetOverview } from './networkApi';

/*
 * Add or edit a Linux bridge or a VLAN interface. Proxmox stores the change as pending
 * (/etc/network/interfaces.new) until someone applies it, so saving never touches the live network.
 * Native validation (pattern/required/min/max, :user-invalid) first; the backend checks the rest
 * (gateway inside the subnet, one default gateway per node, ports free…) and its 400 names the field,
 * which gets aria-invalid + the message and focus.
 */

type Mode = { kind: 'create'; type: 'bridge' | 'vlan' } | { kind: 'edit'; iface: NetIface };

const IPV4 = String.raw`(\d{1,3}\.){3}\d{1,3}`;
const PATTERNS = {
  bridge: String.raw`vmbr(0|[1-9]\d{0,3})`,
  vlan: String.raw`[A-Za-z][A-Za-z0-9_]{0,14}(\.\d{1,4})?`,
  cidr: `${IPV4}/\\d{1,2}`,
  gateway: IPV4,
  cidr6: String.raw`[0-9A-Fa-f:.]+/\d{1,3}`,
  gateway6: String.raw`[0-9A-Fa-f:.]+`,
  vids: String.raw`(\d|\s|,|-)+`,
};

const PORT_TYPES = ['eth', 'bond', 'vlan'];

const IfaceDialog = ({
  node, zone, mode, overview, onClose, onSaved,
}: {
  node: string;
  zone: string;
  mode: Mode;
  overview: NetOverview;
  onClose: () => void;
  onSaved: (message: string) => void;
}) => {
  const qc = useQueryClient();
  const editing = mode.kind === 'edit' ? mode.iface : null;
  const type: 'bridge' | 'vlan' = editing ? (editing.type === 'vlan' ? 'vlan' : 'bridge') : (mode as { type: 'bridge' | 'vlan' }).type;
  const errId = useId();
  const bodyRef = useRef<HTMLDivElement>(null);

  const [name, setName] = useState(editing?.iface ?? (type === 'bridge' ? overview.next_bridge : ''));
  const [cidr, setCidr] = useState(editing?.cidr ?? '');
  const [gateway, setGateway] = useState(editing?.gateway ?? '');
  const [cidr6, setCidr6] = useState(editing?.cidr6 ?? '');
  const [gateway6, setGateway6] = useState(editing?.gateway6 ?? '');
  const [autostart, setAutostart] = useState(editing ? editing.autostart : true);
  const [ports, setPorts] = useState<string[]>(editing?.ports ?? []);
  const [vlanAware, setVlanAware] = useState(editing?.vlan_aware ?? false);
  const [vids, setVids] = useState(editing?.vids ?? (editing ? '' : '2-4094'));
  const [rawDevice, setRawDevice] = useState(editing?.vlan_raw_device ?? '');
  const [vlanId, setVlanId] = useState(editing?.vlan_id != null ? String(editing.vlan_id) : '');
  const [mtu, setMtu] = useState(editing?.mtu != null ? String(editing.mtu) : '');
  const [comments, setComments] = useState(editing?.comments ?? '');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ field?: string; message: string } | null>(null);

  const dotted = type === 'vlan' && name.includes('.');
  const others = overview.interfaces.filter((i) => i.iface !== (editing?.iface ?? name));
  const portChoices = useMemo(() => overview.interfaces.filter((i) => PORT_TYPES.includes(i.type) && i.iface !== name), [overview.interfaces, name]);
  const usedBy = (p: string) => overview.interfaces.find((b) => (b.type === 'bridge' || b.type === 'OVSBridge') && b.iface !== editing?.iface && b.ports.includes(p))?.iface;
  const rawChoices = others.filter((i) => i.type !== 'vlan');

  // Focus the field the backend named.
  useEffect(() => {
    if (!err?.field) return;
    const el = bodyRef.current?.querySelector<HTMLElement>(`[name="${err.field}"]`);
    el?.focus();
  }, [err]);

  const inv = (field: string) => (err?.field === field ? { 'aria-invalid': true as const, 'aria-describedby': errId } : {});

  const body = (): IfaceBody => {
    if (editing) {
      const b: IfaceBody = { cidr, gateway, cidr6, gateway6, autostart, mtu, comments };
      if (type === 'bridge') Object.assign(b, { bridge_ports: ports, bridge_vlan_aware: vlanAware, bridge_vids: vlanAware ? vids : '' });
      else if (!dotted) Object.assign(b, { vlan_raw_device: rawDevice, vlan_id: vlanId });
      return b;
    }
    const b: IfaceBody = { iface: name.trim(), type, autostart };
    const put = (k: keyof IfaceBody, v: string) => { if (v.trim()) (b as any)[k] = v.trim(); };
    put('cidr', cidr); put('gateway', gateway); put('cidr6', cidr6); put('gateway6', gateway6); put('mtu', mtu); put('comments', comments);
    if (type === 'bridge') {
      if (ports.length) b.bridge_ports = ports;
      if (vlanAware) { b.bridge_vlan_aware = true; put('bridge_vids', vids); }
    } else if (!dotted) {
      put('vlan_raw_device', rawDevice); put('vlan_id', vlanId);
    }
    return b;
  };

  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      if (editing) await netApi.update(node, editing.iface, body());
      else await netApi.create(node, body());
      await qc.invalidateQueries({ queryKey: ['pve-admin', ...netKey(node, zone)] });
      onSaved(`${editing ? 'Saved' : 'Added'} ${editing?.iface ?? name.trim()}. Apply the configuration to make it live.`);
    } catch (e) {
      setErr({ field: errorField(e), message: errorText(e) });
    } finally {
      setBusy(false);
    }
  };

  const what = type === 'bridge' ? 'Linux bridge' : 'VLAN interface';
  return (
    <FormDialog
      title={editing ? `Edit ${editing.iface}` : `Add a ${what}`}
      submitLabel={editing ? 'Save' : 'Add'}
      onSubmit={submit}
      onClose={onClose}
      busy={busy}
      wide
    >
      <div ref={bodyRef} className="grid gap-3.5">
        <Note>
          Saved as a <strong>pending change</strong> on node {node}. Nothing changes on the network until you choose
          Apply configuration.
        </Note>
        {err && (
          <div id={errId} className="lp-pa-note lp-pa-note-error" role="alert">
            <p><span className="sr-only">Error: </span>{err.message}</p>
          </div>
        )}

        <div className="lp-pa-form">
          <Field
            label="Name"
            hint={type === 'bridge' ? 'vmbrN, N from 0 to 4094' : 'device.tag (e.g. nic0.20), or a custom name with a device and tag below'}
          >
            <input
              className={inputCls} name="iface" value={name} required readOnly={!!editing}
              pattern={type === 'bridge' ? PATTERNS.bridge : PATTERNS.vlan} maxLength={15} autoComplete="off" spellCheck={false}
              onChange={(e) => setName(e.target.value)} {...inv('iface')}
            />
          </Field>
          <Field label="IPv4 address (CIDR)" hint="e.g. 10.0.1.1/24; empty = no address">
            <input className={inputCls} name="cidr" value={cidr} pattern={PATTERNS.cidr} inputMode="decimal" autoComplete="off"
                   spellCheck={false} onChange={(e) => setCidr(e.target.value)} {...inv('cidr')} />
          </Field>
          <Field label="IPv4 gateway" hint="Only one interface on a node has the default gateway">
            <input className={inputCls} name="gateway" value={gateway} pattern={PATTERNS.gateway} inputMode="decimal" autoComplete="off"
                   spellCheck={false} onChange={(e) => setGateway(e.target.value)} {...inv('gateway')} />
          </Field>
          <Field label="IPv6 address (CIDR)" hint="e.g. fd00:1::1/64">
            <input className={inputCls} name="cidr6" value={cidr6} pattern={PATTERNS.cidr6} autoComplete="off" spellCheck={false}
                   onChange={(e) => setCidr6(e.target.value)} {...inv('cidr6')} />
          </Field>
          <Field label="IPv6 gateway">
            <input className={inputCls} name="gateway6" value={gateway6} pattern={PATTERNS.gateway6} autoComplete="off" spellCheck={false}
                   onChange={(e) => setGateway6(e.target.value)} {...inv('gateway6')} />
          </Field>
          <Field label="MTU" hint="1280–65520; empty = default (1500)">
            <input className={inputCls} name="mtu" type="number" min={1280} max={65520} value={mtu}
                   onChange={(e) => setMtu(e.target.value)} {...inv('mtu')} />
          </Field>

          {type === 'vlan' && !dotted && (
            <>
              <Field label="VLAN device" hint="The card or bridge the tagged traffic runs on">
                <select className={inputCls} name="vlan_raw_device" value={rawDevice} required onChange={(e) => setRawDevice(e.target.value)} {...inv('vlan_raw_device')}>
                  <option value="">Choose…</option>
                  {rawChoices.map((i) => <option key={i.iface} value={i.iface}>{i.iface} ({i.type})</option>)}
                </select>
              </Field>
              <Field label="VLAN tag" hint="1–4094">
                <input className={inputCls} name="vlan_id" type="number" min={1} max={4094} required value={vlanId}
                       onChange={(e) => setVlanId(e.target.value)} {...inv('vlan_id')} />
              </Field>
            </>
          )}

          <Field label="Comment" wide>
            <input className={inputCls} name="comments" value={comments} maxLength={256} autoComplete="off"
                   onChange={(e) => setComments(e.target.value)} {...inv('comments')} />
          </Field>
        </div>

        {type === 'bridge' && (
          <fieldset className="lp-pnet-ports" {...inv('bridge_ports')}>
            <legend className="lp-pa-field-label">Bridge ports</legend>
            <p className="lp-pa-field-hint">
              The network cards, bonds or VLANs this bridge connects to. None = an internal bridge (guests only reach each other and the node).
            </p>
            {portChoices.length === 0 ? (
              <p className="text-xs text-gray-500">No network cards, bonds or VLANs on this node.</p>
            ) : (
              <ul className="lp-pnet-port-list">
                {portChoices.map((p) => {
                  const other = usedBy(p.iface);
                  return (
                    <li key={p.iface}>
                      <Check
                        label={p.iface}
                        checked={ports.includes(p.iface)}
                        disabled={!!other}
                        hint={other ? `Already a port of ${other}` : `${p.type}${p.active ? ', active' : ''}${p.altnames.length ? ` · ${p.altnames.join(', ')}` : ''}`}
                        onChange={(v) => setPorts((cur) => (v ? [...cur, p.iface] : cur.filter((x) => x !== p.iface)))}
                      />
                    </li>
                  );
                })}
              </ul>
            )}
            <input type="hidden" name="bridge_ports" value={ports.join(' ')} />
          </fieldset>
        )}

        {type === 'bridge' && (
          <div className="lp-pa-form">
            <Check label="VLAN aware" checked={vlanAware} onChange={setVlanAware}
                   hint="Guests can use VLAN tags on this bridge" />
            {vlanAware && (
              <Field label="Allowed VLANs" hint="e.g. 2-4094 or 10 20 100-200">
                <input className={inputCls} name="bridge_vids" value={vids} pattern={PATTERNS.vids} autoComplete="off" spellCheck={false}
                       onChange={(e) => setVids(e.target.value)} {...inv('bridge_vids')} />
              </Field>
            )}
          </div>
        )}
        <Check label="Start at boot (autostart)" checked={autostart} onChange={setAutostart} />
      </div>
    </FormDialog>
  );
};

export default IfaceDialog;
