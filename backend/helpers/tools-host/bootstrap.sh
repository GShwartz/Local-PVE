#!/usr/bin/env bash
# bootstrap.sh - turn a fresh Docker host into the Local-PVE tools host, with every tool managed
# by Portainer.
#
# Run as root on the host, from a copy of this folder (docs/in-house-tools):
#   1. Checks the host is fresh: no Portainer and no lpve-* containers it didn't create itself.
#   2. Starts Portainer (docker-compose.yml here, Compose project "lpve-portainer") with the admin
#      login YOU give it, creates an API token and finds its Docker environment.
#   3. Creates each tool as a Portainer stack, through Portainer's API:
#        dns      lpve-dns      CoreDNS: records for <domain> and its /24 reverse zone, the rest forwarded
#        acme     lpve-acme     step-ca: ACME for *.<domain>, configured by ACME/setup-acme.sh
#        silo     lpve-silo     S3 over HTTPS (Silo/deploy-silo.py), certificate from the CA
#        ansible  lpve-ansible  Semaphore UI + Gitea + ARA (Ansible/deploy-ansible.py)
#        harbor   lpve-harbor   Harbor registry behind HTTPS (Harbor/deploy-harbor.py); only with
#                               --with-harbor or --only ...,harbor (it needs about 4 GB of RAM)
#      and tests each one.
#
# Admin logins, given by the operator; the script never makes one up (without one it stops):
#   Portainer          --admin-user / LPVE_ADMIN_USER + LPVE_ADMIN_PASSWORD (or asked on the terminal)
#   Silo               SILO_ROOT_USER + SILO_ROOT_PASSWORD         (default: the Portainer login)
#   Semaphore + Gitea  ANSIBLE_ADMIN_USER + ANSIBLE_ADMIN_PASSWORD (default: the Portainer login)
#   Harbor             HARBOR_ADMIN_USER + HARBOR_ADMIN_PASSWORD   (default: the Portainer login); Harbor's
#                      built-in 'admin' gets the password, and the user is added as a second administrator
# On a re-run a new login replaces the old one (users renamed, passwords set).
# The last line of a run is "##LPVE-RESULT## <JSON>" (no secrets), read by Local-PVE's Integrations
# page (backend/Modules/services/tools_host_pure.py).
#
# Settings and secrets stay in --state-dir (root only). Running it again on the same host resumes
# or updates (settings can't change, apart from adding components). --remove takes it all down again.

set -Eeuo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ALL_COMPONENTS="dns acme silo ansible harbor"
DEFAULT_COMPONENTS="dns acme silo ansible"   # harbor is opt-in: --with-harbor, or name it in --only
OUR_PROJECTS="lpve-portainer lpve-dns lpve-acme lpve-silo lpve-ansible lpve-harbor"

# ---------- settings (empty = default, or the value saved by an earlier run) ----------
HOST_IP=""; DOMAIN=""; LAN=""; FORWARDERS=""; PVE_IP=""; STATE_DIR="/opt/lpve-tools"
PORTAINER_PORT=""; PORTAINER_BIND_IP=""; PORTAINER_TAG=""; ADMIN_USER=""
CA_NAME=""; CA_PORT=""; CERT_LIFETIME=""; SILO_API_PORT=""; SILO_CONSOLE_PORT=""
RECORDS=(); ONLY=""; SKIP=""; WITH_HARBOR=0; HARBOR_TRIVY=1
INSTALL_DEPS=1; INSTALL_DOCKER=0; DRY_RUN=0; REMOVE=0; PURGE=0; YES=0

usage() {
  cat <<EOF
Usage: $(basename "$0") [options]        (as root, on the Docker host)

Where and what
  --host-ip IP            this host's LAN address; everything is published on it
                          (default: the address of the default route)
  --domain NAME           dev DNS domain                      (default: home.lab)
  --lan CIDR              LAN allowed to query the DNS, a /24  (default: <host-ip>/24)
  --forwarders LIST       upstream DNS servers, comma list     (default: 1.1.1.1,8.8.8.8)
  --pve-ip IP             Proxmox host: record pve.<domain>   (default: 10.0.0.100)
  --record "IP NAME"      extra DNS record, repeatable (NAME with or without .<domain>)
  --only LIST             only these components: dns,acme,silo,ansible,harbor
  --skip LIST             all but these
  --with-harbor           add Harbor to the default components (dns,acme,silo,ansible)
  --state-dir DIR         settings, secrets, DNS records, CA root (default: $STATE_DIR)

Admin logins (required; never made up)
  --admin-user NAME       Portainer's admin user, also the default for Silo and Ansible
                          (or LPVE_ADMIN_USER; else the one saved by an earlier run; else asked)
                          Password: LPVE_ADMIN_PASSWORD, else the saved one, else asked twice.
                          No terminal and nothing given: the script stops.
                          Silo: SILO_ROOT_USER + SILO_ROOT_PASSWORD (3+ / 8+ characters).
                          Semaphore + Gitea: ANSIBLE_ADMIN_USER + ANSIBLE_ADMIN_PASSWORD
                          (Gitea refuses some names, such as admin).
                          Harbor: HARBOR_ADMIN_USER + HARBOR_ADMIN_PASSWORD (8-128 characters with
                          an upper-case letter, a lower-case letter and a digit). Harbor's own
                          'admin' gets that password; the user becomes a second administrator.
                          Changing them on a re-run renames the users and sets the password.

Portainer
  --portainer-port N      HTTPS port                           (default: 9443)
  --portainer-bind-ip IP  address to publish it on             (default: --host-ip)
  --portainer-tag TAG     image tag                            (default: 2.45.4)

Tools
  --ca-name TEXT          CA name (first start only)           (default: Local-PVE Dev CA)
  --ca-port N             CA port                              (default: 9000)
  --cert-lifetime DUR     ACME certificate lifetime            (default: 2160h = 90 days)
  --silo-api-port N       Silo S3 API port                     (default: 9100)
  --silo-console-port N   Silo console port                    (default: 9101)
  --no-trivy              Harbor without its Trivy vulnerability scanner
  Harbor is https://harbor.<domain> on port 443 (fixed: its certificate comes from the CA over
  TLS-ALPN-01, which is checked on 443); it also uses 127.0.0.1:1514 for its logs.
  Ansible uses 3000-3002; its playbook settings come from the environment (PROXMOX_*, LPVE_*,
  AWS_*, WIN_*: see Ansible/README.md).

Run
  --install-docker        install Docker first if missing (get.docker.com)
  --no-install-deps       don't install missing tools (jq, curl, dig, python3, ss) with apt/apk
  --dry-run               check and show the plan, change nothing
  --remove                remove the stacks and Portainer (volumes and state kept)
  --purge                 with --remove: also delete the volumes (CA keys, Silo data,
                          playbooks, Portainer) and the state dir
  --yes                   don't ask before --remove
  -h, --help              this help
EOF
}

if [[ -t 1 ]]; then B=$'\e[1m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'; else B= G= Y= R= N=; fi
step() { printf '\n%s==>%s %s\n' "$B" "$N" "$*"; }
ok()   { printf '  %sok%s   %s\n' "$G" "$N" "$*"; }
warn() { printf '  %swarn%s %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '%serror:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }
FAILS=0
bad()  { printf '  %sFAIL%s %s\n' "$R" "$N" "$*"; FAILS=$((FAILS + 1)); }

# One machine-readable line for Local-PVE's Integrations page: what this host has now. No secrets
# (user names, ports, the CA's public root certificate and fingerprint only).
result() {  # KIND: deploy | dry_run | remove
  local pem=""
  [[ -s "${ROOT_CA:-}" ]] && pem="$(cat "$ROOT_CA")"
  printf '##LPVE-RESULT## %s\n' "$(jq -nc --arg kind "$1" --arg host_ip "${HOST_IP:-}" --arg domain "${DOMAIN:-}" \
    --arg lan "${LAN:-}" --arg components "${COMPONENTS:-}" --arg done "${SAVED_DONE:-}" --arg state_dir "$STATE_DIR" \
    --arg portainer_url "${PURL:-}" --arg portainer_port "${PORTAINER_PORT:-}" --arg ca_port "${CA_PORT:-}" \
    --arg silo_api_port "${SILO_API_PORT:-}" --arg silo_console_port "${SILO_CONSOLE_PORT:-}" \
    --arg ca_fp "${CA_FP:-}" --arg ca_pem "$pem" --arg pve_ip "${PVE_IP:-}" \
    --arg portainer_user "${ADMIN_USER:-}" --arg silo_user "${SILO_USER:-}" --arg ansible_user "${ANSIBLE_USER:-}" \
    --arg harbor_user "${HARBOR_USER:-}" --arg harbor_port "$(has harbor || done_before harbor && echo 443)" \
    --argjson purged "$(( PURGE ))" --argjson bootstrapped "$([[ -f "$MARKER" ]] && echo true || echo false)" \
    '{kind: $kind, host_ip: $host_ip, domain: $domain, lan: $lan, pve_ip: $pve_ip, state_dir: $state_dir,
      components: ($components | split(" ") | map(select(. != ""))), done: ($done | split(" ") | map(select(. != ""))),
      portainer_url: $portainer_url,
      ports: {portainer: $portainer_port, ca: $ca_port, silo_api: $silo_api_port, silo_console: $silo_console_port,
              harbor: $harbor_port},
      ca_fingerprint: $ca_fp, ca_root_pem: $ca_pem,
      users: {portainer: $portainer_user, silo: $silo_user, ansible: $ansible_user, harbor: $harbor_user},
      purged: ($purged == 1), bootstrapped: $bootstrapped}')"
}

need_arg() { [[ $# -ge 2 && -n "$2" ]] || die "$1 needs a value"; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --host-ip)            need_arg "$@"; HOST_IP="$2"; shift 2 ;;
    --domain)             need_arg "$@"; DOMAIN="${2,,}"; shift 2 ;;
    --lan)                need_arg "$@"; LAN="$2"; shift 2 ;;
    --forwarders)         need_arg "$@"; FORWARDERS="$2"; shift 2 ;;
    --pve-ip)             need_arg "$@"; PVE_IP="$2"; shift 2 ;;
    --record)             need_arg "$@"; RECORDS+=("$2"); shift 2 ;;
    --only)               need_arg "$@"; ONLY="$2"; shift 2 ;;
    --skip)               need_arg "$@"; SKIP="$2"; shift 2 ;;
    --state-dir)          need_arg "$@"; STATE_DIR="${2%/}"; shift 2 ;;
    --portainer-port)     need_arg "$@"; PORTAINER_PORT="$2"; shift 2 ;;
    --portainer-bind-ip)  need_arg "$@"; PORTAINER_BIND_IP="$2"; shift 2 ;;
    --admin-user|--portainer-admin) need_arg "$@"; ADMIN_USER="$2"; shift 2 ;;
    --portainer-tag)      need_arg "$@"; PORTAINER_TAG="$2"; shift 2 ;;
    --ca-name)            need_arg "$@"; CA_NAME="$2"; shift 2 ;;
    --ca-port)            need_arg "$@"; CA_PORT="$2"; shift 2 ;;
    --cert-lifetime)      need_arg "$@"; CERT_LIFETIME="$2"; shift 2 ;;
    --silo-api-port)      need_arg "$@"; SILO_API_PORT="$2"; shift 2 ;;
    --silo-console-port)  need_arg "$@"; SILO_CONSOLE_PORT="$2"; shift 2 ;;
    --with-harbor)        WITH_HARBOR=1; shift ;;
    --no-trivy)           HARBOR_TRIVY=0; shift ;;
    --install-docker)     INSTALL_DOCKER=1; shift ;;
    --no-install-deps)    INSTALL_DEPS=0; shift ;;
    --dry-run)            DRY_RUN=1; shift ;;
    --remove)             REMOVE=1; shift ;;
    --purge)              PURGE=1; shift ;;
    --yes)                YES=1; shift ;;
    -h|--help)            usage; exit 0 ;;
    *)                    usage >&2; die "unknown option: $1" ;;
  esac
done
(( PURGE && ! REMOVE )) && die "--purge only goes with --remove"
[[ $EUID -eq 0 ]] || die "run as root (it writes $STATE_DIR and drives Docker)"
[[ "$STATE_DIR" == /* && "$STATE_DIR" != / ]] || die "--state-dir must be an absolute path (not /)"

MARKER="$STATE_DIR/bootstrap.conf"
SECRETS="$STATE_DIR/secrets.env"
TMPD="$(mktemp -d)"; trap 'rm -rf "$TMPD"' EXIT

# ---------- tools ----------
pkg_install() {   # names: apt name / apk name
  local apt=() apk=()
  while [[ $# -gt 0 ]]; do apt+=("${1%%/*}"); apk+=("${1##*/}"); shift; done
  if command -v apt-get >/dev/null; then
    DEBIAN_FRONTEND=noninteractive apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${apt[@]}" >/dev/null
  elif command -v apk >/dev/null; then
    apk add --no-cache -q "${apk[@]}"
  else
    return 1
  fi
}

check_tools() {
  local missing=()
  command -v curl    >/dev/null || missing+=("curl/curl")
  command -v jq      >/dev/null || missing+=("jq/jq")
  command -v python3 >/dev/null || missing+=("python3/python3")
  command -v dig     >/dev/null || missing+=("bind9-dnsutils/bind-tools")
  command -v ss      >/dev/null || missing+=("iproute2/iproute2")
  command -v ip      >/dev/null || missing+=("iproute2/iproute2")
  if (( ${#missing[@]} )); then
    (( INSTALL_DEPS && ! DRY_RUN )) || die "missing tools: ${missing[*]%%/*} (install them, or drop --no-install-deps)"
    pkg_install "${missing[@]}" || die "could not install: ${missing[*]%%/*}"
    ok "installed: ${missing[*]%%/*}"
  fi
  if ! command -v docker >/dev/null; then
    (( INSTALL_DOCKER && ! DRY_RUN )) || die "Docker is not installed (install it, or pass --install-docker)"
    curl -fsSL https://get.docker.com | sh >/dev/null || die "Docker install failed"
    ok "installed Docker"
  fi
  docker info >/dev/null 2>&1 || die "Docker isn't running (systemctl start docker)"
  docker compose version >/dev/null 2>&1 || die "the Docker Compose plugin is missing (docker compose)"
  local py; py="$(python3 -c 'import sys; print(sys.version_info >= (3, 8))')"
  [[ "$py" == True ]] || die "python3 3.8 or newer needed (for Silo/ and Ansible/ deploy scripts)"
}

is_ipv4() { [[ "$1" =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] && (( BASH_REMATCH[1] < 256 && BASH_REMATCH[2] < 256 && BASH_REMATCH[3] < 256 && BASH_REMATCH[4] < 256 )); }
is_port() { [[ "$1" =~ ^[0-9]{1,5}$ ]] && (( $1 > 0 && $1 < 65536 )); }
has() { [[ " $COMPONENTS " == *" $1 "* ]]; }
done_before() { [[ " ${SAVED_DONE:-} " == *" $1 "* ]]; }
save_kv() {  # file key value: set key=value (single-quoted) in a 0600 file
  local f=$1 k=$2 v=$3
  touch "$f"; chmod 600 "$f"
  grep -v "^$k=" "$f" >"$f.tmp" || true
  printf "%s='%s'\n" "$k" "${v//\'/\'\\\'\'}" >>"$f.tmp"
  mv "$f.tmp" "$f"; chmod 600 "$f"
}

# ---------- earlier run? ----------
# The login given now (environment) wins over the one saved by an earlier run.
GIVEN_USER="${ADMIN_USER:-${LPVE_ADMIN_USER:-}}"; GIVEN_PASSWORD="${LPVE_ADMIN_PASSWORD:-}"
SAVED_DONE=""; SAVED_ADMIN_USER=""; SAVED_PORTAINER_ADMIN=""; ADMIN_PASSWORD=""; PORTAINER_ADMIN_PASSWORD=""
if [[ -f "$MARKER" ]]; then
  # shellcheck disable=SC1090
  source "$MARKER"
  for v in HOST_IP DOMAIN LAN FORWARDERS PVE_IP PORTAINER_PORT PORTAINER_BIND_IP PORTAINER_TAG \
           CA_NAME CA_PORT CERT_LIFETIME SILO_API_PORT SILO_CONSOLE_PORT; do
    saved="SAVED_$v"
    if [[ -n "${!saved:-}" ]]; then
      if [[ -n "${!v}" && "${!v}" != "${!saved}" ]]; then
        flag="${v,,}"; die "--${flag//_/-} was ${!saved} when this host was bootstrapped; it can't change now (--remove --purge, then start over)"
      fi
      printf -v "$v" '%s' "${!saved}"
    fi
  done
fi
[[ -f "$SECRETS" ]] && source "$SECRETS"
# Portainer's admin as it is now (before this run): the saved login, or the name and password an
# older version of this script stored (it made them up; a new login replaces them).
OLD_USER="${SAVED_ADMIN_USER:-$SAVED_PORTAINER_ADMIN}"; OLD_PASSWORD="${ADMIN_PASSWORD:-$PORTAINER_ADMIN_PASSWORD}"

# ---------- --remove ----------
if (( REMOVE )); then
  [[ -f "$MARKER" ]] || die "nothing to remove: $MARKER doesn't exist (this script didn't set up this host)"
  command -v docker >/dev/null && command -v jq >/dev/null && command -v curl >/dev/null || die "needs docker, jq, curl"
  echo "This removes the stacks ${SAVED_DONE:-none} and Portainer from this host."
  (( PURGE )) && echo "${R}--purge: their volumes (CA keys, Silo data, playbooks, Portainer) and $STATE_DIR go too.${N}"
  if (( ! YES )); then
    [[ -t 0 ]] || die "pass --yes to confirm (no terminal to ask on)"
    read -r -p "Type 'remove' to go on: " answer; [[ "$answer" == remove ]] || die "cancelled"
  fi
fi

# ---------- settings ----------
check_tools
: "${HOST_IP:=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')}"
: "${DOMAIN:=home.lab}" "${FORWARDERS:=1.1.1.1,8.8.8.8}" "${PVE_IP:=10.0.0.100}"
: "${PORTAINER_PORT:=9443}" "${PORTAINER_BIND_IP:=$HOST_IP}" "${PORTAINER_TAG:=2.45.4}"
: "${CA_NAME:=Local-PVE Dev CA}" "${CA_PORT:=9000}" "${CERT_LIFETIME:=2160h}"
: "${SILO_API_PORT:=9100}" "${SILO_CONSOLE_PORT:=9101}"
is_ipv4 "$HOST_IP" || die "--host-ip: not an IPv4 address: '${HOST_IP}' (couldn't find one; pass --host-ip)"
ip -o -4 addr show | awk '{print $4}' | cut -d/ -f1 | grep -qx "$HOST_IP" || die "$HOST_IP is not an address of this host"
: "${LAN:=${HOST_IP%.*}.0/24}"
[[ "$LAN" =~ ^([0-9]+)\.([0-9]+)\.([0-9]+)\.0/24$ ]] || die "--lan must be a /24 like 10.0.0.0/24 (the reverse zone is built for one /24)"
REV_ZONE="${BASH_REMATCH[3]}.${BASH_REMATCH[2]}.${BASH_REMATCH[1]}.in-addr.arpa"
[[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$ ]] || die "--domain: not a domain name: $DOMAIN"
is_ipv4 "$PVE_IP" || die "--pve-ip: not an IPv4 address: $PVE_IP"
is_ipv4 "$PORTAINER_BIND_IP" || [[ "$PORTAINER_BIND_IP" == 0.0.0.0 ]] || die "--portainer-bind-ip: not an IPv4 address"
for p in PORTAINER_PORT CA_PORT SILO_API_PORT SILO_CONSOLE_PORT; do is_port "${!p}" || die "${p}: not a port: ${!p}"; done
[[ "$CERT_LIFETIME" =~ ^([0-9]+(\.[0-9]+)?(ns|us|ms|s|m|h))+$ ]] || die "--cert-lifetime: not a duration (e.g. 2160h)"
IFS=', ' read -r -a fwd <<<"$FORWARDERS"
for f in "${fwd[@]}"; do is_ipv4 "$f" || die "--forwarders: not an IPv4 address: $f"; done
for r in "${RECORDS[@]}"; do
  read -r rip rname rest <<<"$r"
  is_ipv4 "$rip" && [[ -n "$rname" && -z "$rest" && "$rname" =~ ^[a-z0-9.-]+$ ]] || die "--record: want \"IP NAME\", got \"$r\""
done

COMPONENTS="$DEFAULT_COMPONENTS"
(( WITH_HARBOR )) && COMPONENTS="$COMPONENTS harbor"
if [[ -n "$ONLY" ]]; then COMPONENTS="${ONLY//,/ }"; fi
for s in ${SKIP//,/ }; do COMPONENTS=" $COMPONENTS "; COMPONENTS="${COMPONENTS// $s / }"; done
COMPONENTS="$(echo $COMPONENTS)"
for c in $COMPONENTS ${SKIP//,/ }; do [[ " $ALL_COMPONENTS " == *" $c "* ]] || die "unknown component: $c (have: $ALL_COMPONENTS)"; done
for c in silo harbor; do
  if has "$c" && ! has dns && ! done_before dns; then die "$c needs dns (the CA resolves $c.$DOMAIN through it)"; fi
done
for c in silo ansible harbor; do
  if has "$c" && ! has acme && ! done_before acme; then die "$c needs acme (it trusts the CA's root)"; fi
done
# ---------- admin login (given by the operator; never made up) ----------
ask_login() {
  ADMIN_USER="${GIVEN_USER:-$SAVED_ADMIN_USER}"
  ADMIN_PASSWORD="${GIVEN_PASSWORD:-$ADMIN_PASSWORD}"
  if [[ -n "$GIVEN_USER" && -z "$GIVEN_PASSWORD" && "$GIVEN_USER" != "$SAVED_ADMIN_USER" ]]; then ADMIN_PASSWORD=""; fi
  if [[ -z "$ADMIN_USER" || -z "$ADMIN_PASSWORD" ]]; then
    (( DRY_RUN )) && return 0
    [[ -t 0 ]] || die "no admin login: pass --admin-user NAME (or LPVE_ADMIN_USER) and LPVE_ADMIN_PASSWORD; this script doesn't make one up"
    if [[ -z "$ADMIN_USER" ]]; then read -r -p "Admin user for Portainer, Silo, Semaphore and Gitea: " ADMIN_USER; fi
    if [[ -z "$ADMIN_PASSWORD" ]]; then
      local again
      read -r -s -p "Password for $ADMIN_USER: " ADMIN_PASSWORD; echo
      read -r -s -p "Again: " again; echo
      [[ "$ADMIN_PASSWORD" == "$again" ]] || die "the passwords don't match"
    fi
  fi
  [[ "$ADMIN_USER" =~ ^[A-Za-z0-9._-]{3,}$ ]] || die "admin user: 3+ letters, digits, . _ - (got '$ADMIN_USER')"
  [[ -n "$ADMIN_PASSWORD" ]] || die "empty admin password"
  [[ "$ADMIN_PASSWORD" != *$'\n'* ]] || die "the admin password can't contain a newline"
  # Silo (MinIO) refuses root passwords under 8 characters: don't guess one, ask for Silo's own.
  SILO_USER="${SILO_ROOT_USER:-$ADMIN_USER}"; SILO_PASSWORD="${SILO_ROOT_PASSWORD:-$ADMIN_PASSWORD}"
  if has silo; then
    [[ "$SILO_USER" =~ ^[A-Za-z0-9._-]{3,}$ ]] || die "Silo user: 3+ letters, digits, . _ - (got '$SILO_USER')"
    (( ${#SILO_PASSWORD} >= 8 )) || die "Silo needs a root password of 8+ characters and it has ${#SILO_PASSWORD}: set SILO_ROOT_PASSWORD (and SILO_ROOT_USER if you like) for Silo, or --skip silo"
    [[ "$SILO_PASSWORD" != *$'\n'* ]] || die "the Silo password can't contain a newline"
  fi
  # Semaphore + Gitea: their own login, else the Portainer one.
  ANSIBLE_USER="${ANSIBLE_ADMIN_USER:-$ADMIN_USER}"; ANSIBLE_PASSWORD="${ANSIBLE_ADMIN_PASSWORD:-$ADMIN_PASSWORD}"
  if has ansible; then
    [[ "$ANSIBLE_USER" =~ ^[A-Za-z0-9._-]{3,}$ ]] || die "Ansible (Semaphore/Gitea) user: 3+ letters, digits, . _ - (got '$ANSIBLE_USER')"
    case "${ANSIBLE_USER,,}" in
      admin|api|assets|attachments|avatar|avatars|captcha|commits|debug|error|explore|ghost|gitea-actions|issues|login|metrics|milestones|new|notifications|org|pulls|raw|repo|repo-avatars|search|ssh_info|user|v2)
        die "Gitea refuses the user name '$ANSIBLE_USER' (reserved): pick another one for Ansible" ;;
    esac
    [[ -n "$ANSIBLE_PASSWORD" && "$ANSIBLE_PASSWORD" != *$'\n'* ]] || die "the Ansible password is empty or has a newline"
  fi
  # Harbor: its own login, else the Portainer one. Harbor's password rule is stricter: say so up front.
  HARBOR_USER="${HARBOR_ADMIN_USER:-$ADMIN_USER}"; HARBOR_PASSWORD="${HARBOR_ADMIN_PASSWORD:-$ADMIN_PASSWORD}"
  if has harbor; then
    [[ "$HARBOR_USER" =~ ^[A-Za-z0-9._-]{3,64}$ ]] || die "Harbor user: 3-64 letters, digits, . _ - (got '$HARBOR_USER')"
    if (( ${#HARBOR_PASSWORD} < 8 || ${#HARBOR_PASSWORD} > 128 )) || [[ ! "$HARBOR_PASSWORD" =~ [A-Z] || ! "$HARBOR_PASSWORD" =~ [a-z] || ! "$HARBOR_PASSWORD" =~ [0-9] ]]; then
      die "Harbor needs a password of 8-128 characters with an upper-case letter, a lower-case letter and a digit: set HARBOR_ADMIN_PASSWORD (and HARBOR_ADMIN_USER if you like) for Harbor, or leave harbor out"
    fi
    [[ "$HARBOR_PASSWORD" != *$'\n'* ]] || die "the Harbor password can't contain a newline"
  fi
}
(( REMOVE )) || ask_login

DNS_FOR_CONTAINERS="$HOST_IP"; if ! has dns && ! done_before dns; then DNS_FOR_CONTAINERS="${fwd[0]}"; fi
PURL="https://$([[ "$PORTAINER_BIND_IP" == 0.0.0.0 ]] && echo 127.0.0.1 || echo "$PORTAINER_BIND_IP"):$PORTAINER_PORT"
CA_URL="https://$HOST_IP:$CA_PORT"
HOSTS_FILE="$STATE_DIR/dns/$DOMAIN.hosts"
ROOT_CA="$STATE_DIR/acme/root_ca.crt"

# ---------- Portainer API ----------
AUTH=""
api_raw() {   # METHOD PATH [JSON] -> HTTP code on stdout, body in $TMPD/body
  local args=(-ksS -X "$1" --max-time "${API_TIMEOUT:-60}" -o "$TMPD/body" -w '%{http_code}' -H "Accept: application/json")
  [[ -n "$AUTH" ]] && args+=(-H "$AUTH")
  [[ -n "${EXTRA_HEADER:-}" ]] && args+=(-H "$EXTRA_HEADER")
  if [[ -n "${3:-}" ]]; then
    printf '%s' "$3" >"$TMPD/req"; args+=(-H "Content-Type: application/json" --data-binary "@$TMPD/req")
  fi
  curl "${args[@]}" "$PURL/api$2" 2>/dev/null || echo 000
}
api() {       # METHOD PATH [JSON] -> body; on HTTP >= 400 prints the error and returns 1
  local code; code="$(api_raw "$@")"
  if [[ "$code" == 000 || "$code" -ge 400 ]]; then
    printf '%s %s: HTTP %s: %s\n' "$1" "${2%%\?*}" "$code" \
      "$(jq -r '.details // .message // .' "$TMPD/body" 2>/dev/null | head -c 400 || head -c 400 "$TMPD/body")" >&2
    return 1
  fi
  cat "$TMPD/body"
}

# ---------- 1. fresh host? ----------
step "Checking the host"
ok "Docker $(docker version -f '{{.Server.Version}}'), $(docker compose version --short) ; $(( $(awk '/MemTotal/ {print $2}' /proc/meminfo) / 1024 )) MiB RAM"
ours="" foreign=""
while read -r name image project; do
  [[ -z "$name" ]] && continue
  if [[ " $OUR_PROJECTS " == *" $project "* || "$image" == portainer/* || "$name" == portainer || "$name" == lpve-* ]]; then
    ours+="$name ($project) "
  fi
done < <(docker ps -a --format '{{.Names}} {{.Image}} {{.Label "com.docker.compose.project"}}')
if [[ -n "$ours" && ! -f "$MARKER" ]]; then
  die "not a fresh host: found ${ours}- this script only sets up hosts without Portainer or lpve-* tools"
fi
if (( REMOVE )); then :
elif [[ -f "$MARKER" ]]; then
  ok "bootstrapped here before (${SAVED_DONE:-nothing finished yet}): resuming / updating"
else
  # Ports the new stacks publish; Ansible's are fixed in its stack.
  ports=("$PORTAINER_PORT/tcp")
  has dns && ports+=("53/tcp" "53/udp")
  has acme && ports+=("$CA_PORT/tcp")
  has silo && ports+=("80/tcp" "$SILO_API_PORT/tcp" "$SILO_CONSOLE_PORT/tcp")
  has ansible && ports+=("3000/tcp" "3001/tcp" "3002/tcp")
  has harbor && ports+=("443/tcp")
  taken=()
  for pp in "${ports[@]}"; do
    port="${pp%/*}"; proto="${pp#*/}"
    flag=$([[ $proto == tcp ]] && echo -Hltn || echo -Hlun)
    if ss "$flag" "sport = :$port" | awk '{print $4}' | grep -Eq "^(${HOST_IP//./\\.}|0\.0\.0\.0|\*|\[::\]):$port$"; then
      taken+=("$pp")
    fi
  done
  if has harbor && ss -Hltn "sport = :1514" | awk '{print $4}' | grep -Eq '^(127\.0\.0\.1|0\.0\.0\.0|\*|\[::\]):1514$'; then
    taken+=("127.0.0.1:1514/tcp (Harbor's log service)")
  fi
  (( ${#taken[@]} == 0 )) || die "ports already in use on $HOST_IP: ${taken[*]} (see: ss -tulpn)"
  ok "fresh: no Portainer or lpve-* containers, ports free (${ports[*]})"
fi
if (( ! REMOVE )); then
  ok "host $HOST_IP, domain $DOMAIN, LAN $LAN (reverse zone $REV_ZONE), components: $COMPONENTS"
  free_kb=$(awk '/MemAvailable/ {print $2}' /proc/meminfo)
  if has ansible && (( free_kb < 1200000 )); then warn "only $((free_kb / 1024)) MiB RAM free: the Ansible stack (4 services) may be tight"; fi
  if has harbor && (( free_kb < 3000000 )); then warn "only $((free_kb / 1024)) MiB RAM free: Harbor wants about 4 GB (2 GB at the very least)"; fi
fi

if (( DRY_RUN )); then
  step "Dry run: the plan (nothing changed)"
  cat <<EOF
  state        $STATE_DIR (bootstrap.conf, secrets.env, dns/, acme/)
  Portainer    $PURL  (admin '${ADMIN_USER:-<asked when run>}', Compose project lpve-portainer)
$(has dns && echo "  dns          stack lpve-dns on $HOST_IP:53, records $HOSTS_FILE, forwards to ${fwd[*]}")
$(has acme && echo "  acme         stack lpve-acme, $CA_URL/acme/acme/directory, names *.$DOMAIN, $CERT_LIFETIME")
$(has silo && echo "  silo         stack lpve-silo, https://silo.$DOMAIN:$SILO_API_PORT (console :$SILO_CONSOLE_PORT, ACME on :80)")
$(has ansible && echo "  ansible      stack lpve-ansible, http://$HOST_IP:3000 (Gitea :3001, ARA :3002)")
$(has harbor && echo "  harbor       stack lpve-harbor, https://harbor.$DOMAIN (443; Trivy $( ((HARBOR_TRIVY)) && echo on || echo off); data in $STATE_DIR/harbor)")
EOF
  result dry_run
  exit 0
fi

# ---------- sign in to Portainer ----------
portainer_sign_in() {
  local jwt key uid
  AUTH=""
  jwt="$(api POST /auth "$(jq -nc --arg u "$ADMIN_USER" --arg p "$ADMIN_PASSWORD" '{username:$u, password:$p}')" | jq -r .jwt)" \
    || die "could not sign in to Portainer as $ADMIN_USER"
  AUTH="Authorization: Bearer $jwt"
  key="${PORTAINER_API_KEY:-}"
  if [[ -n "$key" ]]; then
    AUTH="X-API-Key: $key"
    [[ "$(api_raw GET '/endpoints?limit=1')" == 200 ]] || { key=""; AUTH="Authorization: Bearer $jwt"; }
  fi
  if [[ -z "$key" ]]; then
    uid="$(api GET /users | jq -r --arg u "$ADMIN_USER" '.[] | select(.Username == $u) | .Id')" || die "could not list Portainer users"
    key="$(api POST "/users/$uid/tokens" "$(jq -nc --arg p "$ADMIN_PASSWORD" \
            --arg d "lpve-bootstrap $(date +%F)" '{description:$d, password:$p}')" | jq -r .rawAPIKey)" \
      || die "could not create a Portainer API token"
    [[ -n "$key" && "$key" != null ]] || die "Portainer returned no API token"
    save_kv "$SECRETS" PORTAINER_API_KEY "$key"; PORTAINER_API_KEY="$key"
    ok "API token created (kept in $SECRETS)"
    AUTH="X-API-Key: $key"
  fi
  export PORTAINER_API_KEY="$key"
}

find_endpoint() {
  local eps
  for _ in $(seq 1 30); do
    eps="$(api GET /endpoints)" || die "could not list Portainer environments"
    EID="$(jq -r '[.[] | select(.Type == 1)][0].Id // empty' <<<"$eps")"
    [[ -n "$EID" ]] && return 0
    sleep 2
  done
  # Not added by -H: add the local socket by hand.
  curl -ksS --max-time 60 -H "$AUTH" -F Name=local -F EndpointCreationType=1 "$PURL/api/endpoints" -o "$TMPD/body" \
    || die "could not add the local Docker environment"
  EID="$(jq -r '.Id // empty' "$TMPD/body")"
  [[ -n "$EID" ]] || die "could not add the local Docker environment: $(head -c 300 "$TMPD/body")"
}

stack_deploy() {  # NAME COMPOSE_FILE KEY=VALUE...
  local name=$1 file=$2; shift 2
  local content env id body
  content="$(tr -d '\r' <"$file")"
  env="$(printf '%s\n' "$@" | jq -R 'capture("^(?<name>[^=]+)=(?<value>.*)$")' | jq -sc .)"
  id="$(api GET /stacks | jq -r --arg n "$name" --argjson e "$EID" '.[] | select(.Name == $n and .EndpointId == $e) | .Id')" \
    || die "could not list stacks"
  if [[ -z "$id" ]]; then
    body="$(jq -nc --arg n "$name" --arg c "$content" --argjson env "$env" '{name:$n, stackFileContent:$c, env:$env}')"
    API_TIMEOUT=900 api POST "/stacks/create/standalone/string?endpointId=$EID" "$body" >/dev/null || die "could not create stack $name"
    ok "stack $name created (images pulled)"
  else
    body="$(jq -nc --arg c "$content" --argjson env "$env" '{stackFileContent:$c, env:$env, prune:true, pullImage:false}')"
    API_TIMEOUT=900 api PUT "/stacks/$id?endpointId=$EID" "$body" >/dev/null || die "could not update stack $name"
    ok "stack $name ($id) updated"
  fi
}

wait_running() {  # CONTAINER [seconds]
  local s=""
  for _ in $(seq 1 "${2:-90}"); do
    s="$(docker inspect -f '{{.State.Status}}' "$1" 2>/dev/null || true)"
    [[ "$s" == running ]] && return 0
    sleep 1
  done
  die "$1 is ${s:-missing} (docker logs $1)"
}

mark_done() {
  SAVED_DONE="$(echo $(printf '%s\n' $SAVED_DONE "$1" | sort -u))"
  save_kv "$MARKER" SAVED_DONE "$SAVED_DONE"
}

# ---------- --remove ----------
if (( REMOVE )); then
  step "Removing"
  if [[ -n "${PORTAINER_API_KEY:-}" ]] && [[ "$(AUTH="X-API-Key: $PORTAINER_API_KEY" api_raw GET /status)" == 200 ]]; then
    AUTH="X-API-Key: $PORTAINER_API_KEY"
    find_endpoint
    for name in lpve-harbor lpve-ansible lpve-silo lpve-acme lpve-dns; do
      id="$(api GET /stacks | jq -r --arg n "$name" --argjson e "$EID" '.[] | select(.Name == $n and .EndpointId == $e) | .Id')"
      [[ -z "$id" ]] && continue
      API_TIMEOUT=300 api DELETE "/stacks/$id?endpointId=$EID" >/dev/null && ok "stack $name removed" || warn "could not remove stack $name"
    done
  else
    warn "Portainer isn't answering: removing the containers directly"
    for p in lpve-harbor lpve-ansible lpve-silo lpve-acme lpve-dns; do
      ids="$(docker ps -aq --filter "label=com.docker.compose.project=$p")"
      if [[ -n "$ids" ]]; then docker rm -f $ids >/dev/null; ok "$p containers removed"; fi
    done
  fi
  printf 'PORTAINER_BIND_IP=%s\nPORTAINER_PORT=%s\nPORTAINER_TAG=%s\nPORTAINER_ADMIN_PASSWORD_FILE=/dev/null\n' \
    "$PORTAINER_BIND_IP" "$PORTAINER_PORT" "$PORTAINER_TAG" >"$TMPD/p.env"
  docker compose -p lpve-portainer -f "$HERE/docker-compose.yml" --env-file "$TMPD/p.env" down $( ((PURGE)) && echo -v ) >/dev/null 2>&1 \
    && ok "Portainer removed" || warn "Portainer: docker compose down failed"
  if (( PURGE )); then
    for p in lpve-harbor lpve-ansible lpve-silo lpve-acme lpve-dns; do
      vols="$(docker volume ls -q --filter "label=com.docker.compose.project=$p")"
      if [[ -n "$vols" ]]; then docker volume rm $vols >/dev/null; ok "$p volumes deleted"; fi
    done
    docker network prune -f --filter "label=com.docker.compose.project" >/dev/null 2>&1 || true
    rm -rf "$STATE_DIR"; ok "$STATE_DIR deleted"
  else
    save_kv "$MARKER" SAVED_DONE ""
    ok "volumes and $STATE_DIR kept: running this script again brings it all back with the same CA"
  fi
  SAVED_DONE=""
  result remove
  exit 0
fi

# ---------- 2. state + Portainer ----------
step "Portainer"
mkdir -p "$STATE_DIR"; chmod 700 "$STATE_DIR"
if [[ ! -f "$MARKER" ]]; then
  {
    echo "# Written by bootstrap.sh $(date -Iseconds). Settings this host was set up with."
    for v in HOST_IP DOMAIN LAN FORWARDERS PVE_IP PORTAINER_PORT PORTAINER_BIND_IP PORTAINER_TAG \
             CA_NAME CA_PORT CERT_LIFETIME SILO_API_PORT SILO_CONSOLE_PORT; do
      printf "SAVED_%s='%s'\n" "$v" "${!v}"
    done
    echo "SAVED_DONE=''"
  } >"$MARKER"
  chmod 600 "$MARKER"
fi
# The operator's password, for Portainer's --admin-password-file (read only while no admin exists).
PW_FILE="$STATE_DIR/portainer-admin-password"
( umask 077; printf '%s' "$ADMIN_PASSWORD" >"$PW_FILE" )

printf 'PORTAINER_BIND_IP=%s\nPORTAINER_PORT=%s\nPORTAINER_TAG=%s\nPORTAINER_ADMIN_PASSWORD_FILE=%s\n' \
  "$PORTAINER_BIND_IP" "$PORTAINER_PORT" "$PORTAINER_TAG" "$PW_FILE" >"$STATE_DIR/portainer.env"
chmod 600 "$STATE_DIR/portainer.env"
out="$(docker compose -p lpve-portainer -f "$HERE/docker-compose.yml" --env-file "$STATE_DIR/portainer.env" up -d --quiet-pull 2>&1)" \
  || die "docker compose up (Portainer) failed: $out"
up=0
for _ in $(seq 1 60); do
  [[ "$(api_raw GET /system/status)" == 200 || "$(api_raw GET /status)" == 200 ]] && { up=1; break; }
  sleep 2
done
(( up )) || die "Portainer doesn't answer on $PURL (docker logs portainer)"
ok "Portainer answers on $PURL"
[[ "$(api_raw GET /users/admin/check)" == 204 ]] || die "Portainer has no admin (did it read $PW_FILE? docker logs portainer)"

# Make Portainer's admin the operator's login. Sign in as: the login itself (nothing to do);
# "admin" with the operator's password (just created from the file); the old login (a re-run
# with a new one); or the saved API token.
pt_jwt() {  # USER PASSWORD -> a JWT, or nothing (never fails)
  { api POST /auth "$(jq -nc --arg u "$1" --arg p "$2" '{username:$u, password:$p}')" 2>/dev/null || true; }     | jq -r '.jwt // empty' 2>/dev/null || true
}
jwt="$(pt_jwt "$ADMIN_USER" "$ADMIN_PASSWORD")"
if [[ -n "$jwt" ]]; then
  ok "admin '$ADMIN_USER' signs in"
  AUTH="Authorization: Bearer $jwt"
else
  from="" pw_ok=0
  jwt="$(pt_jwt admin "$ADMIN_PASSWORD")"
  if [[ -n "$jwt" ]]; then from=admin; pw_ok=1
  elif [[ -n "$OLD_USER" && -n "$OLD_PASSWORD" ]]; then
    jwt="$(pt_jwt "$OLD_USER" "$OLD_PASSWORD")"
    if [[ -n "$jwt" ]]; then from="$OLD_USER"; fi
  fi
  if [[ -n "$jwt" ]]; then AUTH="Authorization: Bearer $jwt"
  elif [[ -n "${PORTAINER_API_KEY:-}" ]] && [[ "$(AUTH="X-API-Key: $PORTAINER_API_KEY" api_raw GET /users)" == 200 ]]; then
    AUTH="X-API-Key: $PORTAINER_API_KEY"; from="${OLD_USER:-admin}"
  else
    die "can't sign in to Portainer as '$ADMIN_USER' (nor as the old admin): if its password was changed in Portainer, give that one in LPVE_ADMIN_PASSWORD"
  fi
  uid="$(api GET /users | jq -r --arg u "$from" '[.[] | select(.Username == $u and .Role == 1)][0].Id // empty')" || die "could not list Portainer users"
  [[ -n "$uid" ]] || die "Portainer has no admin '$from' to turn into '$ADMIN_USER'"
  if [[ "$from" != "$ADMIN_USER" ]]; then
    api PUT "/users/$uid" "$(jq -nc --arg u "$ADMIN_USER" '{username:$u}')" >/dev/null || die "could not rename Portainer's admin '$from' to '$ADMIN_USER'"
    ok "admin '$from' renamed to '$ADMIN_USER'"
  fi
  if (( ! pw_ok )); then
    # Allow the operator's password if it's shorter than Portainer's rule (default 12).
    len="$(api GET /settings | jq -r '.InternalAuthSettings.RequiredPasswordLength // 12')" || die "could not read Portainer's settings"
    if (( ${#ADMIN_PASSWORD} < len )); then
      api PUT /settings "{\"InternalAuthSettings\":{\"RequiredPasswordLength\":${#ADMIN_PASSWORD}}}" >/dev/null || die "could not lower Portainer's password rule"
      ok "Portainer's minimum password length: $len -> ${#ADMIN_PASSWORD} (your password's)"
    fi
    api PUT "/users/$uid/passwd" "$(jq -nc --arg o "$OLD_PASSWORD" --arg n "$ADMIN_PASSWORD" '{password:$o, newPassword:$n}')" >/dev/null \
      || die "could not set the new password for '$ADMIN_USER'"
    ok "password of '$ADMIN_USER' set"
  fi
  jwt="$(pt_jwt "$ADMIN_USER" "$ADMIN_PASSWORD")"; [[ -n "$jwt" ]] || die "'$ADMIN_USER' still can't sign in to Portainer"
  AUTH="Authorization: Bearer $jwt"
  ok "admin '$ADMIN_USER' signs in"
fi
# Portainer's UI makes the admin change a password shorter than its rule: lower the rule to fit.
len="$(api GET /settings | jq -r '.InternalAuthSettings.RequiredPasswordLength // 12')" || die "could not read Portainer's settings"
if (( ${#ADMIN_PASSWORD} < len )); then
  api PUT /settings "{\"InternalAuthSettings\":{\"RequiredPasswordLength\":${#ADMIN_PASSWORD}}}" >/dev/null || die "could not lower Portainer's password rule"
  ok "Portainer's minimum password length: $len -> ${#ADMIN_PASSWORD} (your password's)"
fi
save_kv "$MARKER" SAVED_ADMIN_USER "$ADMIN_USER"
save_kv "$SECRETS" ADMIN_PASSWORD "$ADMIN_PASSWORD"
grep -q '^PORTAINER_ADMIN_PASSWORD=' "$SECRETS" && { grep -v '^PORTAINER_ADMIN_PASSWORD=' "$SECRETS" >"$SECRETS.tmp"; mv "$SECRETS.tmp" "$SECRETS"; chmod 600 "$SECRETS"; }
grep -q '^PORTAINER_SETUP_TOKEN=' "$SECRETS" && { grep -v '^PORTAINER_SETUP_TOKEN=' "$SECRETS" >"$SECRETS.tmp"; mv "$SECRETS.tmp" "$SECRETS"; chmod 600 "$SECRETS"; }
portainer_sign_in
find_endpoint
ok "Docker environment $EID"
mark_done portainer

# ---------- 3a. DNS ----------
if has dns; then
  step "DNS (stack lpve-dns)"
  mkdir -p "$STATE_DIR/dns"
  if [[ ! -f "$STATE_DIR/dns/Corefile" ]]; then
    serial="$(date +%Y%m%d)01"
    cat >"$STATE_DIR/dns/Corefile" <<EOF
# CoreDNS for the dev LAN $LAN (written by bootstrap.sh).
#   $DOMAIN    names from $DOMAIN.hosts (edit it; reloaded within 10 s)
#   $REV_ZONE    reverse lookups, built from the same file
#   everything else    forwarded to ${fwd[*]}

(lan_only) {
    acl {
        allow net $LAN 127.0.0.0/8 172.16.0.0/12 ::1/128
        block
    }
}

# One block for both zones: the hosts plugin only keeps names inside its block's zones.
$DOMAIN $REV_ZONE {
    import lan_only
    hosts /etc/coredns/$DOMAIN.hosts {
        ttl 60
        reload 10s
        fallthrough
    }
    # SOA/NS, so unknown names get NXDOMAIN (not SERVFAIL).
    file /etc/coredns/db.$DOMAIN $DOMAIN
    file /etc/coredns/db.$REV_ZONE $REV_ZONE
    errors
    log . "{remote} {type} {name} {rcode}"
}

. {
    import lan_only
    reload 30s
    forward . ${fwd[*]}
    cache 300
    loop
    errors
}
EOF
    cat >"$STATE_DIR/dns/db.$DOMAIN" <<EOF
; Zone skeleton only: records live in $DOMAIN.hosts. Bump the serial if you edit this file.
\$ORIGIN $DOMAIN.
\$TTL 60
@    IN SOA dns.$DOMAIN. admin.$DOMAIN. ( $serial 3600 600 86400 60 )
@    IN NS  dns.$DOMAIN.
dns  IN A   $HOST_IP
EOF
    cat >"$STATE_DIR/dns/db.$REV_ZONE" <<EOF
; Reverse zone skeleton for $LAN: PTR records come from $DOMAIN.hosts.
\$ORIGIN $REV_ZONE.
\$TTL 60
@    IN SOA dns.$DOMAIN. admin.$DOMAIN. ( $serial 3600 600 86400 60 )
@    IN NS  dns.$DOMAIN.
EOF
    {
      echo "# $DOMAIN records, hosts-file format: IP  name [more names]. Full names only."
      echo "# CoreDNS reloads this file within 10 s. The first name on a line is the PTR answer."
      echo
      echo "$HOST_IP  portainer.$DOMAIN ca.$DOMAIN silo.$DOMAIN ansible.$DOMAIN harbor.$DOMAIN dns.$DOMAIN"
      echo "$PVE_IP  pve.$DOMAIN"
      for r in "${RECORDS[@]}"; do
        read -r rip rname <<<"$r"; [[ "$rname" == *".$DOMAIN" ]] || rname="$rname.$DOMAIN"
        echo "$rip  $rname"
      done
    } >"$HOSTS_FILE"
    ok "config written to $STATE_DIR/dns"
  else
    ok "config kept ($STATE_DIR/dns; edit $DOMAIN.hosts there)"
    for r in "${RECORDS[@]}"; do
      read -r rip rname <<<"$r"; [[ "$rname" == *".$DOMAIN" ]] || rname="$rname.$DOMAIN"
      grep -Eq "^[^#]*[[:space:]]${rname//./\\.}([[:space:]]|$)" "$HOSTS_FILE" || { echo "$rip  $rname" >>"$HOSTS_FILE"; ok "added $rname"; }
    done
  fi
  chmod 755 "$STATE_DIR/dns"; chmod 644 "$STATE_DIR"/dns/*   # CoreDNS runs as non-root
  stack_deploy lpve-dns "$HERE/DNS/docker-compose.yml" \
    "DNS_BIND_IP=$HOST_IP" "DNS_CONTAINER=lpve-dns" "DNS_CONFIG_DIR=$STATE_DIR/dns"
  wait_running lpve-dns
  docker kill -s SIGUSR1 lpve-dns >/dev/null 2>&1 || true   # re-read a changed Corefile now

  q() { dig +time=2 +tries=1 "@$HOST_IP" "$@" || true; }
  for _ in $(seq 1 30); do [[ "$(q +short "ca.$DOMAIN" A)" == "$HOST_IP" ]] && break; sleep 1; done
  while read -r rip names; do
    for name in $names; do
      got="$(q +short "$name" A | paste -sd, -)"
      [[ ",$got," == *",$rip,"* ]] && ok "$name -> $rip" || bad "$name -> '${got:-nothing}', expected $rip"
    done
  done < <(grep -Ev '^[[:space:]]*(#|$)' "$HOSTS_FILE")
  got="$(q +short -x "$HOST_IP" | head -n1)"
  [[ "$got" == "portainer.$DOMAIN." ]] && ok "$HOST_IP -> portainer.$DOMAIN (PTR)" || bad "PTR $HOST_IP -> '${got:-nothing}'"
  s="$(q +noall +comments "lpve-no-such-$RANDOM.$DOMAIN" A | sed -n 's/.*status: \([A-Z]*\).*/\1/p' | head -n1)"
  [[ "$s" == NXDOMAIN ]] && ok "unknown name -> NXDOMAIN" || bad "unknown name -> ${s:-no answer}"
  got="$(dig +time=5 +tries=2 "@$HOST_IP" +short example.com A | head -n1 || true)"
  [[ -n "$got" ]] && ok "example.com -> $got (forwarded)" || bad "example.com: no answer (forwarding failed)"
  (( FAILS )) && die "DNS checks failed (docker logs lpve-dns)"
  mark_done dns
fi

# ---------- 3b. CA ----------
if has acme; then
  step "CA (stack lpve-acme)"
  stack_deploy lpve-acme "$HERE/ACME/docker-compose.yml" \
    "STEP_CA_PORT=$CA_PORT" "STEP_CA_NAME=$CA_NAME" "STEP_CA_DNS_NAMES=localhost,ca.$DOMAIN,$HOST_IP" \
    "DNS_SERVER=$DNS_FOR_CONTAINERS" "PVE_IP=$PVE_IP" "PORTAINER_IP=$HOST_IP"
  wait_running lpve-step-ca
  if ! bash "$HERE/ACME/setup-acme.sh" --container lpve-step-ca --ca-host "$HOST_IP" --port "$CA_PORT" \
    --allow-dns "*.$DOMAIN" --cert-default "$CERT_LIFETIME" --cert-max "$CERT_LIFETIME" \
    --check-name "ca.$DOMAIN" --out "$STATE_DIR/acme" 2>&1 | awk '/^Next steps/ {skip = 1} !skip {print "  | " $0}'; then
    die "setup-acme.sh failed (see above)"
  fi
  [[ -s "$ROOT_CA" ]] || die "no root certificate in $ROOT_CA"
  mark_done acme
fi
if [[ -s "$ROOT_CA" ]]; then
  CA_FP="$(python3 -c 'import hashlib,ssl,sys; print(hashlib.sha256(ssl.PEM_cert_to_DER_cert(open(sys.argv[1]).read())).hexdigest())' "$ROOT_CA")"
fi

# ---------- 3c. Silo ----------
if has silo; then
  step "Silo (stack lpve-silo, through Silo/deploy-silo.py)"
  if ! SILO_ROOT_USER="$SILO_USER" SILO_ROOT_PASSWORD="$SILO_PASSWORD" \
    python3 -u "$HERE/Silo/deploy-silo.py" --portainer "$PURL" --endpoint "$EID" \
    --bind-ip "$HOST_IP" --api-port "$SILO_API_PORT" --console-port "$SILO_CONSOLE_PORT" \
    --domain "silo.$DOMAIN" --ca-url "$CA_URL" --ca-fingerprint "$CA_FP" --root-ca "$ROOT_CA" \
    2>&1 | awk '{print "  | " $0; fflush()}'; then
    die "deploy-silo.py failed (see above)"
  fi
  mark_done silo
fi

# ---------- 3d. Ansible ----------
if has ansible; then
  step "Ansible (stack lpve-ansible, through Ansible/deploy-ansible.py)"
  if ! LPVE_ADMIN_USER="$ANSIBLE_USER" LPVE_ADMIN_PASSWORD="$ANSIBLE_PASSWORD" \
    python3 -u "$HERE/Ansible/deploy-ansible.py" --portainer "$PURL" --endpoint "$EID" \
    --bind-ip "$HOST_IP" --domain "$DOMAIN" --dns-server "$DNS_FOR_CONTAINERS" --pve-ip "$PVE_IP" \
    --ca-url "$CA_URL" --dns-hosts-file "$HOSTS_FILE" --root-ca "$ROOT_CA" \
    2>&1 | awk '{print "  | " $0; fflush()}'; then
    die "deploy-ansible.py failed (see above)"
  fi
  mark_done ansible
fi

# ---------- 3e. Harbor ----------
if has harbor; then
  step "Harbor (stack lpve-harbor, through Harbor/deploy-harbor.py)"
  # The CA checks harbor.<domain> on port 443: make sure the dev DNS has the name (reloaded within 10 s).
  if [[ -f "$HOSTS_FILE" ]] && ! grep -Eq "^[^#]*[[:space:]]harbor\.${DOMAIN//./\\.}([[:space:]]|$)" "$HOSTS_FILE"; then
    echo "$HOST_IP  harbor.$DOMAIN" >>"$HOSTS_FILE"; ok "added harbor.$DOMAIN to $HOSTS_FILE"
    for _ in $(seq 1 20); do [[ "$(dig +time=2 +tries=1 "@$HOST_IP" +short "harbor.$DOMAIN" A || true)" == "$HOST_IP" ]] && break; sleep 1; done
  fi
  if ! HARBOR_ADMIN_USER="$HARBOR_USER" HARBOR_ADMIN_PASSWORD="$HARBOR_PASSWORD" \
    python3 -u "$HERE/Harbor/deploy-harbor.py" --portainer "$PURL" --endpoint "$EID" \
    --bind-ip "$HOST_IP" --domain "harbor.$DOMAIN" --ca-url "$CA_URL" --root-ca "$ROOT_CA" \
    --dir "$STATE_DIR/harbor" $( ((HARBOR_TRIVY)) || echo --no-trivy) \
    2>&1 | awk '{print "  | " $0; fflush()}'; then
    die "deploy-harbor.py failed (see above)"
  fi
  mark_done harbor
fi

# ---------- summary ----------
summary="$STATE_DIR/summary.txt"
{
  echo "Local-PVE tools host $HOST_IP ($(date -Iseconds)), domain $DOMAIN. Set up: $SAVED_DONE"
  echo "  Portainer  $PURL  user $ADMIN_USER (your password; API token in $SECRETS)"
  if done_before dns; then echo "  DNS        $HOST_IP:53, records $HOSTS_FILE (reloaded within 10 s)"; fi
  if done_before acme; then echo "  CA         $CA_URL/acme/acme/directory  root $ROOT_CA  SHA-256 ${CA_FP:-?}"; fi
  if done_before silo; then echo "  Silo       https://silo.$DOMAIN:$SILO_API_PORT (console :$SILO_CONSOLE_PORT)$(has silo && echo "  user $SILO_USER")"; fi
  if done_before ansible; then echo "  Ansible    http://$HOST_IP:3000 (Semaphore), :3001 (Gitea), :3002 (ARA)$(has ansible && echo "  user $ANSIBLE_USER")"; fi
  if done_before harbor; then echo "  Harbor     https://harbor.$DOMAIN (web + registry)$(has harbor && echo "  user $HARBOR_USER (and admin)")"; fi
} >"$summary"
chmod 600 "$summary"
step "Done"
sed 's/^/  /' "$summary"
cat <<EOF

  Clients: use $HOST_IP as DNS for $DOMAIN (keep their current servers after it), and trust
  $ROOT_CA (check the SHA-256 above). Each tool's README has the details.
  Docker clients of Harbor: copy the root to /etc/docker/certs.d/harbor.$DOMAIN/ca.crt, then docker login.
EOF
result deploy
