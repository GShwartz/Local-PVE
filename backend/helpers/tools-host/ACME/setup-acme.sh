#!/usr/bin/env bash
# setup-acme.sh - configure the Local-PVE dev ACME CA (step-ca) after its stack has started.
#
# Run on the Docker host that runs the stack from ACME/docker-compose.yml (Portainer), as a
# user who can run `docker`. Safe to run again: it only rewrites ca.json when something changed.
#
# What it does:
#   1. Waits for the CA container to finish its first-run init and answer `step ca health`.
#   2. Edits ca.json (backup kept in the volume):
#        - makes sure --ca-host and localhost are in the CA's own TLS names (dnsNames);
#        - makes sure an ACME provisioner exists and sets its certificate lifetimes;
#        - sets an authority name policy: only --allow-dns names (plus the CA's own names).
#   3. Restarts the CA and waits for it; if it doesn't come back, restores the backup.
#   4. Exports the root certificate, checks the ACME directory over the published port and
#      checks that the CA can resolve --check-name, then prints the next steps.
#
# Needs on the host: docker, jq. Optional: curl (directory check), getent.

set -Eeuo pipefail

# ---------- defaults ----------
CONTAINER="lpve-step-ca"
CA_HOST="ca.home.lab"
HOST_PORT=""                 # empty = read from `docker port`
ALLOW_DNS="*.home.lab"
SET_POLICY=1
CERT_DEFAULT="2160h"         # 90 days: Proxmox renews when < 30 days are left, from a daily job
CERT_MAX="2160h"
CERT_MIN="5m"
CHECK_NAME="pve.home.lab"
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
OUT_DIR="$SCRIPT_DIR/out"
DRY_RUN=0
WAIT_SECONDS=120

STEP_HOME="/home/step"
CA_JSON="$STEP_HOME/config/ca.json"
ROOT_CRT="$STEP_HOME/certs/root_ca.crt"

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]

  --container NAME     CA container name                        (default: $CONTAINER)
  --ca-host NAME       name clients use to reach the CA         (default: $CA_HOST)
  --port N             host port the CA is published on         (default: from docker port)
  --allow-dns LIST     comma list of names the CA may issue for (default: $ALLOW_DNS)
                       Replaces the current x509 allow list. The CA's own names are added.
  --no-policy          leave the name policy as it is
  --cert-default DUR   ACME certificate lifetime                (default: $CERT_DEFAULT)
  --cert-max DUR       longest lifetime a client may ask for    (default: $CERT_MAX)
  --check-name NAME    name the CA must resolve for challenges  (default: $CHECK_NAME)
  --out DIR            where to write root_ca.crt and acme-info.txt (default: $OUT_DIR)
  --dry-run            show the ca.json changes, change nothing
  -h, --help           this help

Durations use Go syntax: 90m, 24h, 2160h.
EOF
}

# ---------- output helpers ----------
if [[ -t 1 ]]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'; else B= G= Y= R= N=; fi
step() { printf '%s==>%s %s\n' "$B" "$N" "$*"; }
ok()   { printf '  %sok%s   %s\n' "$G" "$N" "$*"; }
warn() { printf '  %swarn%s %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '%serror:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }

# ---------- arguments ----------
need_arg() { [[ $# -ge 2 && -n "$2" ]] || die "$1 needs a value"; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --container)    need_arg "$@"; CONTAINER="$2"; shift 2 ;;
    --ca-host)      need_arg "$@"; CA_HOST="$2"; shift 2 ;;
    --port)         need_arg "$@"; HOST_PORT="$2"; shift 2 ;;
    --allow-dns)    need_arg "$@"; ALLOW_DNS="$2"; shift 2 ;;
    --no-policy)    SET_POLICY=0; shift ;;
    --cert-default) need_arg "$@"; CERT_DEFAULT="$2"; shift 2 ;;
    --cert-max)     need_arg "$@"; CERT_MAX="$2"; shift 2 ;;
    --check-name)   need_arg "$@"; CHECK_NAME="$2"; shift 2 ;;
    --out)          need_arg "$@"; OUT_DIR="$2"; shift 2 ;;
    --dry-run)      DRY_RUN=1; shift ;;
    -h|--help)      usage; exit 0 ;;
    *)              usage >&2; die "unknown option: $1" ;;
  esac
done

DUR_RE='^([0-9]+(\.[0-9]+)?(ns|us|ms|s|m|h))+$'
[[ "$CERT_DEFAULT" =~ $DUR_RE ]] || die "--cert-default: not a duration: $CERT_DEFAULT"
[[ "$CERT_MAX" =~ $DUR_RE ]]     || die "--cert-max: not a duration: $CERT_MAX"
[[ "$CA_HOST" =~ ^[A-Za-z0-9.-]+$ ]] || die "--ca-host: not a host name: $CA_HOST"
[[ -z "$HOST_PORT" || "$HOST_PORT" =~ ^[0-9]{1,5}$ ]] || die "--port: not a port: $HOST_PORT"
[[ "$CONTAINER" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || die "--container: not a container name: $CONTAINER"

# ---------- preconditions ----------
command -v docker >/dev/null || die "docker not found (run this on the Docker host)"
command -v jq >/dev/null     || die "jq not found (Debian/Ubuntu: sudo apt-get install -y jq)"
docker info >/dev/null 2>&1  || die "cannot talk to Docker (are you in the docker group, or root?)"

dx() { docker exec "$CONTAINER" "$@"; }

state="$(docker inspect -f '{{.State.Status}}' "$CONTAINER" 2>/dev/null)" \
  || die "no container named $CONTAINER (deploy ACME/docker-compose.yml first, or pass --container)"
[[ "$state" == running ]] || die "$CONTAINER is $state, not running (see: docker logs $CONTAINER)"

wait_healthy() {
  local deadline=$((SECONDS + WAIT_SECONDS)) port
  while (( SECONDS < deadline )); do
    if dx test -s "$CA_JSON" 2>/dev/null; then
      port="$(dx cat "$CA_JSON" 2>/dev/null | jq -r '.address // ":9000"' 2>/dev/null)"; port="${port##*:}"
      if dx step ca health --ca-url "https://localhost:${port:-9000}" --root "$ROOT_CRT" 2>/dev/null | grep -q '^ok'; then
        return 0
      fi
    fi
    sleep 2
  done
  return 1
}

# ---------- 1. wait for the CA ----------
step "Waiting for $CONTAINER to answer (up to ${WAIT_SECONDS}s)"
wait_healthy || die "the CA did not become healthy; see: docker logs $CONTAINER
  (no ca.json means first-run init failed: check DOCKER_STEPCA_INIT_NAME / _DNS_NAMES)"
ok "step ca health: ok"

# ---------- 2. edit ca.json ----------
step "Checking ca.json"
current="$(dx cat "$CA_JSON")"
jq -e . >/dev/null <<<"$current" || die "$CA_JSON is not valid JSON"

IFS=',' read -r -a allow_list <<<"$ALLOW_DNS"
allow_json="$(printf '%s\n' "${allow_list[@]}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' | { grep -v '^$' || true; } | jq -R . | jq -s .)"
[[ "$(jq length <<<"$allow_json")" -gt 0 ]] || die "--allow-dns is empty"

# Policy notes: an allow list denies every other name type, so the CA's own IP names need ip
# rules. *.home.lab does not cover home.lab itself.
desired="$(jq \
  --arg host "$CA_HOST" \
  --arg def "$CERT_DEFAULT" --arg max "$CERT_MAX" --arg min "$CERT_MIN" \
  --argjson allow "$allow_json" \
  --argjson policy "$SET_POLICY" '
  def is_ip: test("^[0-9]+\\.[0-9]+\\.[0-9]+\\.[0-9]+$") or test(":");

  .dnsNames = ((.dnsNames // []) as $d | $d + ((["localhost", $host] | unique) - $d))

  | .authority.provisioners = (
      (.authority.provisioners // [])
      | if any(.[]; .type == "ACME") then . else . + [{"type": "ACME", "name": "acme"}] end
      | map(if .type == "ACME"
            then .claims = ((.claims // {}) + {
                   minTLSCertDuration: $min,
                   defaultTLSCertDuration: $def,
                   maxTLSCertDuration: $max })
            else . end))

  | if $policy == 1 then
      .authority.policy.x509.allow.dns = (($allow + [.dnsNames[] | select(is_ip | not)]) | unique)
      | ([.dnsNames[] | select(is_ip)]) as $ips
      | if ($ips | length) > 0
        then .authority.policy.x509.allow.ip = $ips
        else del(.authority.policy.x509.allow.ip) end
    else . end
' <<<"$current")" || die "could not build the new ca.json"

ACME_NAME="$(jq -r '[.authority.provisioners[] | select(.type == "ACME") | .name][0]' <<<"$desired")"

if [[ "$(jq -S . <<<"$current")" == "$(jq -S . <<<"$desired")" ]]; then
  ok "ca.json already up to date"
  changed=0
else
  changed=1
  echo "  changes:"
  diff -u <(jq -S . <<<"$current") <(jq -S . <<<"$desired") | sed -n '3,$p' | sed 's/^/    /' || true
fi

if (( DRY_RUN )); then
  step "Dry run: nothing written"
  exit 0
fi

if (( changed )); then
  ts="$(date +%Y%m%d-%H%M%S)"
  backup="$CA_JSON.bak-$ts"
  dx cp "$CA_JSON" "$backup"
  ok "backup: $backup (inside the volume)"
  # Write to a temp file in the same folder, then rename, so a half-written ca.json never exists.
  jq . <<<"$desired" | docker exec -i "$CONTAINER" sh -c "cat > '$CA_JSON.new' && mv '$CA_JSON.new' '$CA_JSON'"
  ok "ca.json written"

  step "Restarting $CONTAINER"
  docker restart "$CONTAINER" >/dev/null
  if wait_healthy; then
    ok "the CA is back up"
  else
    warn "the CA did not come back with the new ca.json; restoring $backup"
    image="$(docker inspect -f '{{.Config.Image}}' "$CONTAINER")"
    docker stop "$CONTAINER" >/dev/null || true
    docker run --rm --volumes-from "$CONTAINER" --entrypoint /bin/sh "$image" \
      -c "cp '$backup' '$CA_JSON'"
    docker start "$CONTAINER" >/dev/null
    wait_healthy && warn "restored; the CA runs with its old settings" \
                 || warn "restored, but the CA is still not healthy"
    die "the new settings were rejected; see: docker logs $CONTAINER"
  fi
fi

# ---------- 3. root certificate ----------
step "Exporting the root certificate"
mkdir -p "$OUT_DIR"
dx cat "$ROOT_CRT" >"$OUT_DIR/root_ca.crt"
fingerprint="$(dx step certificate fingerprint "$ROOT_CRT")"
ok "$OUT_DIR/root_ca.crt"
ok "SHA-256 fingerprint: $fingerprint"

# ---------- 4. checks ----------
if [[ -z "$HOST_PORT" ]]; then
  port_in="$(dx cat "$CA_JSON" | jq -r '.address // ":9000"')"; port_in="${port_in##*:}"
  HOST_PORT="$(docker port "$CONTAINER" "${port_in}/tcp" 2>/dev/null | head -n1 | sed 's/.*://')"
  [[ -n "$HOST_PORT" ]] || die "port ${port_in} is not published; check the stack's ports, or pass --port"
fi
DIRECTORY_URL="https://${CA_HOST}:${HOST_PORT}/acme/${ACME_NAME}/directory"

step "Checking the ACME directory"
if command -v curl >/dev/null; then
  # --resolve pins the name to this host, so this checks the CA's certificate for $CA_HOST
  # even before DNS has a record for it.
  if dir_json="$(curl -fsS --max-time 10 --cacert "$OUT_DIR/root_ca.crt" \
        --resolve "${CA_HOST}:${HOST_PORT}:127.0.0.1" "$DIRECTORY_URL")" \
     && jq -e '.newOrder' >/dev/null <<<"$dir_json"; then
    ok "$DIRECTORY_URL"
  else
    warn "could not read $DIRECTORY_URL through port $HOST_PORT on this host"
  fi
else
  warn "curl not found; skipped"
fi

step "Checking names"
if [[ ! "$CA_HOST" =~ ^[0-9.]+$ ]] && command -v getent >/dev/null; then
  if addr="$(getent hosts "$CA_HOST" | awk '{print $1; exit}')" && [[ -n "$addr" ]]; then
    ok "$CA_HOST -> $addr (from this host)"
  else
    warn "$CA_HOST does not resolve here: add a DNS record for it pointing at this host"
  fi
fi
resolved=""
for tool in getent nslookup; do
  if dx sh -c "command -v $tool" >/dev/null 2>&1; then
    if [[ $tool == getent ]]; then
      resolved="$(dx getent hosts "$CHECK_NAME" 2>/dev/null | awk '{print $1; exit}')" || true
    else
      resolved="$(dx nslookup "$CHECK_NAME" 2>/dev/null | awk '/^Name:/ {f=1} f && /^Address/ {print $NF; exit}')" || true
    fi
    if [[ -n "$resolved" ]]; then ok "the CA resolves $CHECK_NAME -> $resolved"
    else warn "the CA cannot resolve $CHECK_NAME: ACME challenges for it will fail (see the dns: note in docker-compose.yml)"; fi
    break
  fi
done

cat >"$OUT_DIR/acme-info.txt" <<EOF
ACME directory:   $DIRECTORY_URL
Root certificate: root_ca.crt
SHA-256:          $fingerprint
Allowed names:    $(jq -r '.authority.policy.x509.allow.dns // ["(no policy)"] | join(", ")' <<<"$desired")
Lifetime:         $CERT_DEFAULT (max $CERT_MAX)
Written:          $(date -Iseconds) by setup-acme.sh
EOF

# ---------- next steps ----------
cat <<EOF

${B}Done.${N} ACME directory: $DIRECTORY_URL
Details saved in $OUT_DIR/acme-info.txt

Next steps (none of these were run):

 1. DNS: $CA_HOST must reach this Docker host (an IP needs nothing).

 2. Trust the root on each machine that talks to the CA or to hosts with its certificates
    (check the fingerprint above first):
      Windows (admin PowerShell):
        Import-Certificate -FilePath root_ca.crt -CertStoreLocation Cert:\\LocalMachine\\Root
      Debian/Ubuntu/Proxmox:
        cp root_ca.crt /usr/local/share/ca-certificates/lpve-dev-ca.crt && update-ca-certificates
      Firefox keeps its own store: set security.enterprise_roots.enabled = true on Windows.

 3. Proxmox (on the node, after step 2; uses HTTP-01, so port 80 on the node must be free):
      pvenode acme account register lpve-dev admin@home.lab --directory $DIRECTORY_URL
      pvenode config set --acme account=lpve-dev,domains=pve.home.lab
      pvenode acme cert order

 4. Any other Linux host, with certbot:
      REQUESTS_CA_BUNDLE=/usr/local/share/ca-certificates/lpve-dev-ca.crt \\
        certbot certonly -n --standalone -d HOST.home.lab --server $DIRECTORY_URL
EOF
