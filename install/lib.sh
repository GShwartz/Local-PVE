# shellcheck shell=bash
# Shared code for install-linux.sh and install-macos.sh. Not meant to be run on its own.
# Keep it bash 3.2 compatible (macOS /bin/bash): no associative arrays, no ${x,,}, no mapfile.

# ── paths ────────────────────────────────────────────────────────────────────
INSTALL_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$INSTALL_DIR/.." && pwd)
HELPER="$INSTALL_DIR/lpve_env.py"
BACKEND_DIR="$REPO/backend"
FRONTEND_DIR="$REPO/frontend"
BACKEND_ENV="$BACKEND_DIR/.env"
ROOT_ENV="$REPO/.env"
VENV="$BACKEND_DIR/.venv"
PVE_NAME="pve.home.lab"     # still hard-coded in parts of the backend

# ── options (defaults; the OS script may change some before parse_args) ─────
MODE=native                 # native | docker | uninstall
DRY_RUN=0 YES=0 RECONFIGURE=0 PURGE=0
SKIP_PREREQS=0 SKIP_BUILD=0 CLEAN_BUILD=0
PVE_HOST="" PVE_PORT="" PVE_USER="" PVE_REALM="" PVE_IP="" VERIFY_SSL=""
PVE_PASSWORD="" ADD_HOSTS=0
DB_MODE="" DB_NAME="" DB_USER="" DB_PASSWORD="" DATABASE_URL_IN="" RESET_DB_PASSWORD=0
WEB="" WEB_PORT="" BACKEND_PORT=8000 BACKEND_BIND=0.0.0.0 PUBLIC_HOST="" API_BASE=""
AGENT_SERVER_URL_IN=""
SERVICE="" SERVICE_USER=""
SILO_PASSWORD="" GEN_SILO=0
PYTHON=""
GENERATED_DB_PASSWORD=0

# ── output ───────────────────────────────────────────────────────────────────
if [ -t 1 ]; then B=$'\033[1m' Y=$'\033[33m' R=$'\033[31m' G=$'\033[32m' N=$'\033[0m'; else B="" Y="" R="" G="" N=""; fi
step() { printf '\n%s==> %s%s\n' "$B" "$*" "$N"; }
info() { printf '    %s\n' "$*"; }
ok()   { printf '    %sOK%s %s\n' "$G" "$N" "$*"; }
warn() { printf '    %swarning:%s %s\n' "$Y" "$N" "$*" >&2; }
die()  { printf '\n%serror:%s %s\n' "$R" "$N" "$*" >&2; exit 1; }

# run CMD...: runs it, or prints it in --dry-run. Never pass secrets as arguments.
run() {
    if [ "$DRY_RUN" -eq 1 ]; then printf '    [dry-run] %s\n' "$*"; return 0; fi
    "$@"
}

INTERACTIVE=0
setup_interactive() {
    if [ "$YES" -eq 0 ] && [ -t 0 ] && { : </dev/tty; } 2>/dev/null; then INTERACTIVE=1; fi
}

# ask VAR "Question" DEFAULT
ask() {
    local __v=$1 __q=$2 __d=${3-} __a=""
    if [ "$INTERACTIVE" -eq 1 ]; then
        read -r -p "    $__q [${__d}]: " __a </dev/tty || __a=""
    fi
    [ -n "$__a" ] || __a=$__d
    printf -v "$__v" '%s' "$__a"
}

# ask_yes "Question" default(y|n) -> exit status
ask_yes() {
    local __a="" __d=$2
    if [ "$INTERACTIVE" -eq 1 ]; then
        read -r -p "    $1 [$( [ "$__d" = y ] && echo Y/n || echo y/N )]: " __a </dev/tty || __a=""
    fi
    [ -n "$__a" ] || __a=$__d
    case "$__a" in y|Y|yes|Yes|YES) return 0 ;; *) return 1 ;; esac
}

# ask_secret VAR "Question" [confirm]: hidden input, never echoed
ask_secret() {
    local __v=$1 __q=$2 __c=${3-} __a="" __b=""
    [ "$INTERACTIVE" -eq 1 ] || return 1
    while :; do
        read -r -s -p "    $__q: " __a </dev/tty || true; printf '\n' >&2
        [ -n "$__a" ] || { warn "empty, try again"; continue; }
        if [ -n "$__c" ]; then
            read -r -s -p "    Again, to confirm: " __b </dev/tty || true; printf '\n' >&2
            [ "$__a" = "$__b" ] || { warn "the two entries differ, try again"; continue; }
        fi
        break
    done
    printf -v "$__v" '%s' "$__a"
}

# first line of a file, without CR/LF
read_secret_file() {
    [ -r "$1" ] || die "can't read $1"
    local l=""
    IFS= read -r l <"$1" || true
    printf '%s' "${l%$'\r'}"
}

warn_cli_secret() { warn "$1 on the command line can end up in your shell history and the process list; prefer $2."; }

need_arg() { [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value (see --help)"; }

# ── argument parsing ─────────────────────────────────────────────────────────
parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            -h|--help) usage; exit 0 ;;
            --dry-run) DRY_RUN=1 ;;
            -y|--yes|--non-interactive) YES=1 ;;
            --reconfigure) RECONFIGURE=1 ;;
            --docker) MODE=docker ;;
            --native) MODE=native ;;
            --uninstall) MODE=uninstall ;;
            --purge) PURGE=1 ;;
            --skip-prereqs) SKIP_PREREQS=1 ;;
            --skip-build) SKIP_BUILD=1 ;;
            --clean-build) CLEAN_BUILD=1 ;;
            --proxmox-host) need_arg "$@"; PVE_HOST=$2; shift ;;
            --proxmox-port) need_arg "$@"; PVE_PORT=$2; shift ;;
            --proxmox-user) need_arg "$@"; PVE_USER=$2; shift ;;
            --proxmox-realm) need_arg "$@"; PVE_REALM=$2; shift ;;
            --proxmox-ip) need_arg "$@"; PVE_IP=$2; shift ;;
            --proxmox-password) need_arg "$@"; PVE_PASSWORD=$2; warn_cli_secret --proxmox-password "--proxmox-password-file, LPVE_PROXMOX_PASSWORD or the prompt"; shift ;;
            --proxmox-password-file) need_arg "$@"; PVE_PASSWORD=$(read_secret_file "$2"); shift ;;
            --verify-ssl) need_arg "$@"; VERIFY_SSL=$2; shift ;;
            --add-hosts-entry) ADD_HOSTS=1 ;;
            --db) need_arg "$@"; DB_MODE=$2; shift ;;
            --database-url) need_arg "$@"; DATABASE_URL_IN=$2; warn_cli_secret --database-url "--database-url-file or LPVE_DATABASE_URL"; shift ;;
            --database-url-file) need_arg "$@"; DATABASE_URL_IN=$(read_secret_file "$2"); shift ;;
            --db-name) need_arg "$@"; DB_NAME=$2; shift ;;
            --db-user) need_arg "$@"; DB_USER=$2; shift ;;
            --db-password) need_arg "$@"; DB_PASSWORD=$2; warn_cli_secret --db-password "--db-password-file or LPVE_DB_PASSWORD"; shift ;;
            --db-password-file) need_arg "$@"; DB_PASSWORD=$(read_secret_file "$2"); shift ;;
            --reset-db-password) RESET_DB_PASSWORD=1 ;;
            --web) need_arg "$@"; WEB=$2; shift ;;
            --web-port) need_arg "$@"; WEB_PORT=$2; shift ;;
            --backend-port) need_arg "$@"; BACKEND_PORT=$2; shift ;;
            --backend-bind) need_arg "$@"; BACKEND_BIND=$2; shift ;;
            --public-host) need_arg "$@"; PUBLIC_HOST=$2; shift ;;
            --api-base) need_arg "$@"; API_BASE=$2; shift ;;
            --agent-server-url) need_arg "$@"; AGENT_SERVER_URL_IN=$2; shift ;;
            --service) SERVICE=1 ;;
            --no-service) SERVICE=0 ;;
            --service-user) need_arg "$@"; SERVICE_USER=$2; shift ;;
            --silo-password-file) need_arg "$@"; SILO_PASSWORD=$(read_secret_file "$2"); shift ;;
            --generate-silo-password) GEN_SILO=1 ;;
            --python) need_arg "$@"; PYTHON=$2; shift ;;
            *) die "unknown option: $1 (see --help)" ;;
        esac
        shift
    done
    # secrets from the environment (flags win)
    [ -n "$PVE_PASSWORD" ] || PVE_PASSWORD=${LPVE_PROXMOX_PASSWORD-}
    [ -n "$DB_PASSWORD" ] || DB_PASSWORD=${LPVE_DB_PASSWORD-}
    [ -n "$DATABASE_URL_IN" ] || DATABASE_URL_IN=${LPVE_DATABASE_URL-}
    [ -n "$SILO_PASSWORD" ] || SILO_PASSWORD=${LPVE_SILO_PASSWORD-}

    [ -z "$DATABASE_URL_IN" ] || { [ -z "$DB_MODE" ] || [ "$DB_MODE" = existing ] || die "--database-url goes with --db existing"; DB_MODE=existing; }
    case "$DB_MODE" in ""|local|existing) ;; *) die "--db must be local or existing" ;; esac
    case "$WEB" in ""|nginx|python|none) ;; *) die "--web must be nginx, python or none" ;; esac
    case "$VERIFY_SSL" in ""|true|false) ;; *) die "--verify-ssl must be true or false" ;; esac
    for p in "$BACKEND_PORT" "${WEB_PORT:-1}" "${PVE_PORT:-1}"; do
        case "$p" in ''|*[!0-9]*) die "ports must be numbers" ;; esac
    done
    if [ -n "$DB_NAME" ]; then valid_ident "$DB_NAME" || die "--db-name: letters, digits and _ only, starting with a letter"; fi
    if [ -n "$DB_USER" ]; then valid_ident "$DB_USER" || die "--db-user: letters, digits and _ only, starting with a letter"; fi
    return 0
}

valid_ident() { printf '%s' "$1" | grep -Eq '^[a-z_][a-z0-9_]{0,62}$'; }

# ── helper wrappers (secrets via stdin/stdout only) ─────────────────────────
helper() { "$PYTHON" "$HELPER" "$@"; }
env_get() { [ -f "$1" ] && helper env-get "$1" "$2" 2>/dev/null || true; }

# json_obj KEY VALUE [KEY VALUE ...] -> JSON object on stdout (values may be secrets: no argv to
# external programs; it is built in the shell). An empty-string value with the marker __NULL__
# becomes null (remove the key).
json_escape() {
    local s=$1
    s=${s//\\/\\\\}; s=${s//\"/\\\"}; s=${s//$'\t'/\\t}; s=${s//$'\r'/}; s=${s//$'\n'/\\n}
    printf '"%s"' "$s"
}
json_obj() {
    local out="{" sep=""
    while [ $# -ge 2 ]; do
        if [ "$2" = "__NULL__" ]; then out="$out$sep$(json_escape "$1"):null"
        else out="$out$sep$(json_escape "$1"):$(json_escape "$2")"; fi
        sep=","; shift 2
    done
    printf '%s}' "$out"
}

# env_set FILE KEY VALUE ...  (dry-run: show the keys, mask secrets)
env_set() {
    local file=$1; shift
    if [ "$DRY_RUN" -eq 1 ]; then
        local k
        printf '    [dry-run] update %s:' "$file"
        while [ $# -ge 2 ]; do
            k=$1
            if [ "$2" = "__NULL__" ]; then printf ' %s=(removed)' "$k"; shift 2; continue; fi
            case "$k" in *PASSWORD*|DATABASE_URL) printf ' %s=****' "$k" ;; *) printf ' %s=%s' "$k" "$2" ;; esac
            shift 2
        done
        printf '\n'
        return 0
    fi
    json_obj "$@" | helper env-set "$file" || die "could not write $file"
}

dburl_build() { # user password host port name -> URL on stdout
    json_obj user "$1" password "$2" host "$3" port "$4" name "$5" | helper dburl
}

# ── Python ───────────────────────────────────────────────────────────────────
py_ok() { "$1" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 15) else 1)' >/dev/null 2>&1; }

find_python() {
    if [ -n "$PYTHON" ]; then py_ok "$PYTHON" && return 0; die "--python $PYTHON is not Python 3.11-3.14"; fi
    local c
    for c in python3.12 python3.11 python3.13 python3 python3.14; do
        if command -v "$c" >/dev/null 2>&1 && py_ok "$c"; then PYTHON=$(command -v "$c"); return 0; fi
    done
    return 1
}

# ── Proxmox settings → backend/.env ─────────────────────────────────────────
configure_proxmox() {
    step "Proxmox settings (backend/.env)"
    local e_host e_port e_user e_realm e_ip e_ssl e_pw
    e_host=$(env_get "$BACKEND_ENV" PROXMOX_HOST); e_port=$(env_get "$BACKEND_ENV" PROXMOX_PORT)
    e_user=$(env_get "$BACKEND_ENV" PROXMOX_USER); e_realm=$(env_get "$BACKEND_ENV" PROXMOX_USER_REALM)
    e_ip=$(env_get "$BACKEND_ENV" PROXMOX_IP); e_ssl=$(env_get "$BACKEND_ENV" VERIFY_SSL)
    e_pw=$(env_get "$BACKEND_ENV" PROXMOX_PASSWORD)

    # flag > existing value (kept quietly unless --reconfigure) > question with a default
    pick() { # VAR flagvalue existing question default
        local __v=$1 __f=$2 __e=$3
        if [ -n "$__f" ]; then printf -v "$__v" '%s' "$__f"
        elif [ -n "$__e" ] && [ "$RECONFIGURE" -eq 0 ]; then printf -v "$__v" '%s' "$__e"
        else ask "$__v" "$4" "${__e:-$5}"; fi
    }
    pick PVE_HOST "$PVE_HOST" "$e_host" "Proxmox host name or IP" "$PVE_NAME"
    pick PVE_PORT "$PVE_PORT" "$e_port" "Proxmox API port" 8006
    pick PVE_USER "$PVE_USER" "$e_user" "Proxmox user the app uses" "app@pve"
    pick PVE_REALM "$PVE_REALM" "$e_realm" "Realm for plain-name sign-ins" "pve"
    pick VERIFY_SSL "$VERIFY_SSL" "$e_ssl" "Verify Proxmox's TLS certificate (true/false)" "false"
    case "$PVE_PORT" in ''|*[!0-9]*) die "Proxmox port must be a number" ;; esac
    case "$VERIFY_SSL" in true|false) ;; *) die "VERIFY_SSL must be true or false" ;; esac
    [ -n "$PVE_IP" ] || PVE_IP=$e_ip

    if [ -z "$PVE_PASSWORD" ]; then
        if [ -n "$e_pw" ] && [ "$RECONFIGURE" -eq 0 ]; then
            PVE_PASSWORD=$e_pw; info "keeping the Proxmox password already in backend/.env"
        elif [ "$DRY_RUN" -eq 1 ] && [ "$INTERACTIVE" -eq 0 ]; then
            PVE_PASSWORD="(dry-run)"
        else
            ask_secret PVE_PASSWORD "Password of $PVE_USER (not shown)" ||
                die "the Proxmox password is required: use --proxmox-password-file FILE, LPVE_PROXMOX_PASSWORD or run interactively"
        fi
    fi

    env_set "$BACKEND_ENV" PROXMOX_HOST "$PVE_HOST" PROXMOX_PORT "$PVE_PORT" \
        PROXMOX_API "https://$PVE_HOST:$PVE_PORT/api2/json" PROXMOX_USER "$PVE_USER" \
        PROXMOX_USER_REALM "$PVE_REALM" PROXMOX_PASSWORD "$PVE_PASSWORD" VERIFY_SSL "$VERIFY_SSL"
    [ -z "$PVE_IP" ] || env_set "$BACKEND_ENV" PROXMOX_IP "$PVE_IP"
    ok "Proxmox: $PVE_USER at https://$PVE_HOST:$PVE_PORT (verify TLS: $VERIFY_SSL)"
    [ "$PVE_HOST" = "$PVE_NAME" ] || info "Note: parts of the backend still use $PVE_NAME; that name must resolve to your Proxmox host too."
}

# pve.home.lab must resolve. --add-hosts-entry adds it to HOSTS_FILE (OS script sets it).
ensure_pve_name() {
    if getent_host "$PVE_NAME"; then ok "$PVE_NAME resolves"; return 0; fi
    local ip=$PVE_IP
    if [ -z "$ip" ]; then
        case "$PVE_HOST" in *[!0-9.]*) ip=$(resolve_ip "$PVE_HOST") ;; *) ip=$PVE_HOST ;; esac
    fi
    if [ "$ADD_HOSTS" -eq 1 ]; then
        [ -n "$ip" ] || die "--add-hosts-entry needs --proxmox-ip (can't resolve $PVE_HOST)"
        run_root_sh "printf '%s\\n' '$ip $PVE_NAME   # Local-PVE installer' >> '$HOSTS_FILE'"
        ok "added '$ip $PVE_NAME' to $HOSTS_FILE"
    else
        warn "$PVE_NAME does not resolve here. Parts of the backend still use it: add it to DNS, or re-run with --add-hosts-entry${ip:+ (would add $ip)}."
    fi
}

# hosts: resolve with Python, so it works the same on Linux and macOS
getent_host() { "$PYTHON" -c 'import socket,sys; socket.getaddrinfo(sys.argv[1], None)' "$1" >/dev/null 2>&1; }
resolve_ip() { "$PYTHON" -c 'import socket,sys; print(socket.gethostbyname(sys.argv[1]))' "$1" 2>/dev/null || true; }

# create FILE as the service user (0600) before the helper writes it, so it keeps that owner
ensure_env_file() {
    # shellcheck disable=SC2016  # $1 expands in the inner sh
    [ -f "$1" ] || [ "$DRY_RUN" -eq 1 ] ||
        as_user sh -c 'umask 077 && echo "# Local-PVE settings (written by the installer; safe to edit)." > "$1"' sh "$1" ||
        die "can't create $1"
}

# Database choice. Decided before prerequisites (whether to install PostgreSQL), so it reads
# backend/.env with grep: Python may not be installed yet.
choose_db_mode() {
    local have_url=0
    grep -Eq '^[[:space:]]*DATABASE_URL=.+' "$BACKEND_ENV" 2>/dev/null && have_url=1
    if [ -z "$DB_MODE" ]; then
        if [ "$have_url" -eq 1 ] && [ "$RECONFIGURE" -eq 0 ]; then DB_MODE=keep
        elif ask_yes "Install PostgreSQL on this machine and create the database? (no = use an existing server)" y; then DB_MODE=local
        else DB_MODE=existing; fi
    fi
    if [ "$DB_MODE" = existing ] && [ -z "$DATABASE_URL_IN" ]; then
        if [ "$have_url" -eq 1 ] && [ "$RECONFIGURE" -eq 0 ]; then DB_MODE=keep
        elif [ "$DRY_RUN" -eq 1 ] && [ "$INTERACTIVE" -eq 0 ]; then DATABASE_URL_IN="postgresql+asyncpg://dry:run@db:5432/local_pve"
        else
            info "Format: postgresql+asyncpg://USER:PASSWORD@HOST:5432/DATABASE (special characters in the password URL-encoded)"
            ask_secret DATABASE_URL_IN "DATABASE_URL (not shown)" ||
                die "an existing database needs --database-url-file FILE or LPVE_DATABASE_URL (or run interactively)"
        fi
    fi
    if [ -n "$DATABASE_URL_IN" ]; then
        case "$DATABASE_URL_IN" in
            postgresql+asyncpg://*) ;;
            postgresql://*|postgres://*) DATABASE_URL_IN="postgresql+asyncpg://${DATABASE_URL_IN#*://}" ;;
            *) die "DATABASE_URL must start with postgresql+asyncpg:// (or postgresql://)" ;;
        esac
    fi
    [ -n "$DB_NAME" ] || DB_NAME=local_pve
    [ -n "$DB_USER" ] || DB_USER=lpve
}

# the password for a local database the installer manages: flag > the one in backend/.env (same
# user on this machine) > generated
pick_local_db_password() {
    [ -z "$DB_PASSWORD" ] || return 0
    local u h p
    u=$(helper dburl-part "$BACKEND_ENV" user 2>/dev/null || true)
    h=$(helper dburl-part "$BACKEND_ENV" host 2>/dev/null || true)
    if [ "$u" = "$DB_USER" ]; then
        case "$h" in 127.0.0.1|localhost|::1)
            p=$(helper dburl-part "$BACKEND_ENV" password 2>/dev/null || true)
            if [ -n "$p" ]; then DB_PASSWORD=$p; info "reusing the database password in backend/.env"; return 0; fi ;;
        esac
    fi
    DB_PASSWORD=$(helper genpass); GENERATED_DB_PASSWORD=1
}

# SQL string literal (standard_conforming_strings: only ' needs doubling). Output stays in the
# shell (piped to psql's stdin), never in a command line.
sql_literal() { local q="'"; printf "'%s'" "${1//$q/$q$q}"; }

# nginx site: the same proxy rules as frontend/nginx.conf (Docker), towards 127.0.0.1
nginx_conf() { # WEB_PORT WEB_ROOT BACKEND_PORT [extra comment line]
    cat <<'EOF_CONF' | sed -e "s|@WEB_PORT@|$1|g" -e "s|@WEB_ROOT@|$2|g" -e "s|@BACKEND_PORT@|$3|g" -e "s|@EXTRA@|${4-}|g"
# Local-PVE (written by the Local-PVE installer; re-running it rewrites this file)
# @EXTRA@
map $http_upgrade $lpve_connection_upgrade {
    default upgrade;
    ''      '';
}

server {
    listen @WEB_PORT@;
    server_name _;

    root @WEB_ROOT@;
    index index.html;

    # API and the console/SSH WebSockets on the page's own origin (no CORS): /api/x -> backend /x
    location ^~ /api/ {
        proxy_pass http://127.0.0.1:@BACKEND_PORT@/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $lpve_connection_upgrade;
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Prefix /api;
        client_max_body_size 0;
        proxy_request_buffering off;
        proxy_buffering off;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    # WebSocket URLs the backend builds itself (remote desktop)
    location ^~ /ws/ {
        proxy_pass http://127.0.0.1:@BACKEND_PORT@/ws/;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $lpve_connection_upgrade;
        proxy_set_header Host $http_host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    location = /index.html {
        add_header Cache-Control "no-cache";
    }

    location / {
        try_files $uri $uri/ /index.html;
    }

    location ^~ /assets/ {
        expires 1y;
        add_header Cache-Control "public, immutable";
    }
}
EOF_CONF
}

# write_file PATH CONTENT [MODE]: only when it changed
write_file() {
    if [ -f "$1" ] && [ "$(cat "$1")" = "$2" ]; then return 0; fi
    if [ "$DRY_RUN" -eq 1 ]; then printf '    [dry-run] write %s\n' "$1"; return 0; fi
    printf '%s\n' "$2" >"$1" || die "can't write $1"
    chmod "${3:-644}" "$1"
}

# ── backend venv ─────────────────────────────────────────────────────────────
setup_venv() {
    step "Backend: Python virtual environment and packages"
    if [ -x "$VENV/bin/python" ] && py_ok "$VENV/bin/python"; then
        info "reusing $VENV ($("$VENV/bin/python" -V 2>&1))"
    else
        [ ! -e "$VENV" ] || { warn "$VENV is broken or too old: recreating it"; run as_user rm -rf "$VENV"; }
        run as_user "$PYTHON" -m venv "$VENV"
    fi
    run as_user "$VENV/bin/python" -m pip install --disable-pip-version-check -q --upgrade pip
    run as_user "$VENV/bin/python" -m pip install --disable-pip-version-check -q -r "$BACKEND_DIR/requirements.txt"
    ok "backend packages installed"
}

# ── frontend build ───────────────────────────────────────────────────────────
build_frontend() {
    [ "$SKIP_BUILD" -eq 0 ] || { info "skipping the frontend build (--skip-build)"; return 0; }
    step "Frontend: npm ci and npm run build (VITE_API_BASE=$API_BASE)"
    local lock="$FRONTEND_DIR/package-lock.json" stamp="$FRONTEND_DIR/node_modules/.package-lock.json"
    if [ "$CLEAN_BUILD" -eq 0 ] && [ -f "$stamp" ] && [ "$stamp" -nt "$lock" ]; then
        info "node_modules is up to date with package-lock.json (use --clean-build to reinstall)"
    else
        run as_user_in "$FRONTEND_DIR" npm ci --no-audit --no-fund
    fi
    run as_user_in "$FRONTEND_DIR" env "VITE_API_BASE=$API_BASE" npm run build
    [ "$DRY_RUN" -eq 1 ] || [ -f "$FRONTEND_DIR/dist/index.html" ] || die "the build left no frontend/dist/index.html"
    ok "frontend built into frontend/dist"
}

# ── web mode → API base, CORS and agent URL settings ────────────────────────
configure_web_env() {
    [ -n "$PUBLIC_HOST" ] || PUBLIC_HOST=$(helper primary-ip)
    if [ -z "$API_BASE" ]; then
        case "$WEB" in
            nginx) API_BASE=/api ;;
            *) API_BASE="http://$PUBLIC_HOST:$BACKEND_PORT" ;;
        esac
    fi
    local cors="__NULL__"
    case "$API_BASE" in
        http://*|https://*)
            # the browser calls the backend directly: allow the page's origins + the Vite dev server
            cors="$(helper origins "$WEB_PORT" "$PUBLIC_HOST"),http://localhost:5173,http://localhost:5174" ;;
    esac
    if [ "$cors" = "__NULL__" ]; then
        local e_cors; e_cors=$(env_get "$BACKEND_ENV" CORS_ORIGINS)
        [ -z "$e_cors" ] || cors=$e_cors     # keep a user's own setting
    fi
    env_set "$BACKEND_ENV" CORS_ORIGINS "$cors" BACKEND_PUBLIC_PORT "$BACKEND_PORT"
    [ -z "$AGENT_SERVER_URL_IN" ] || env_set "$BACKEND_ENV" AGENT_SERVER_URL "$AGENT_SERVER_URL_IN"
}

# ── checks after install ─────────────────────────────────────────────────────
final_checks() {
    [ "$DRY_RUN" -eq 0 ] || return 0
    step "Checks"
    as_user "$VENV/bin/python" "$HELPER" check-db "$BACKEND_ENV" | sed 's/^/    /' || warn "the backend exits at start-up while the database is unreachable"
    as_user "$VENV/bin/python" "$HELPER" check-proxmox "$BACKEND_ENV" | sed 's/^/    /' || warn "fix the Proxmox settings with --reconfigure (sign-in needs Proxmox)"
}

wait_http() { # URL seconds: any HTTP answer (even 404) counts, only "can't connect" doesn't
    local i=0
    while [ "$i" -lt "$2" ]; do
        if curl -sS -o /dev/null --max-time 3 "$1" 2>/dev/null; then return 0; fi
        sleep 1; i=$((i + 1))
    done
    return 1
}

# ── Docker mode ──────────────────────────────────────────────────────────────
docker_mode() {
    step "Docker: checking docker and docker compose"
    local problem=""
    if ! command -v docker >/dev/null 2>&1; then
        problem="docker is not installed. Install Docker Engine (https://docs.docker.com/engine/install/) or Docker Desktop, then re-run."
    elif ! docker compose version >/dev/null 2>&1; then
        problem="'docker compose' (v2) is missing. Install the compose plugin, then re-run."
    elif ! docker info >/dev/null 2>&1; then
        problem="can't talk to the Docker daemon (is it running? are you in the docker group, or root?)"
    fi
    if [ -n "$problem" ]; then
        [ "$DRY_RUN" -eq 1 ] || die "$problem"
        warn "$problem (dry-run: continuing)"
    else
        ok "$(docker compose version | head -n1)"
    fi

    step "Docker: root .env (database, Silo)"
    local fresh=0
    if [ ! -f "$ROOT_ENV" ]; then
        fresh=1
        run cp "$REPO/.env.example" "$ROOT_ENV"
        run chmod 600 "$ROOT_ENV"
        [ "$DRY_RUN" -eq 1 ] || chown_to_owner "$ROOT_ENV"
        info "created .env from .env.example"
    fi
    local e_user e_pw e_silo
    e_user=$(env_get "$ROOT_ENV" POSTGRES_USER); e_pw=$(env_get "$ROOT_ENV" POSTGRES_PASSWORD)
    e_silo=$(env_get "$ROOT_ENV" SILO_ROOT_PASSWORD)
    # a new .env gets "lpve" (not the example's user); an existing one keeps its user, because
    # the postgres volume was created with it
    if [ -z "$DB_USER" ]; then
        if [ "$fresh" -eq 1 ] || [ -z "$e_user" ]; then DB_USER=lpve; else DB_USER=$e_user; fi
    fi

    # The database the compose file creates: generate a password if none is set yet. Never change
    # an existing one: the postgres volume keeps the password it was created with.
    if [ -n "$e_pw" ] && [ "$e_pw" != "your_password_here" ]; then
        [ -z "$DB_PASSWORD" ] || [ "$DB_PASSWORD" = "$e_pw" ] || warn "POSTGRES_PASSWORD is already set in .env; leaving it (the database volume keeps its first password)"
        DB_PASSWORD=$e_pw
    elif [ -z "$DB_PASSWORD" ]; then
        DB_PASSWORD=$(helper genpass); GENERATED_DB_PASSWORD=1
    fi

    if [ -z "$SILO_PASSWORD" ] && [ -n "$e_silo" ] && [ "$e_silo" != "change_me_8_or_more_chars" ]; then
        SILO_PASSWORD=$e_silo
    fi
    if [ -z "$SILO_PASSWORD" ]; then
        if [ "$GEN_SILO" -eq 1 ]; then
            SILO_PASSWORD=$(helper genpass); info "generated a Silo root password (--generate-silo-password)"
        elif [ "$DRY_RUN" -eq 1 ] && [ "$INTERACTIVE" -eq 0 ]; then
            SILO_PASSWORD="(dry-run)"
        else
            while :; do
                ask_secret SILO_PASSWORD "Silo (S3) root password, 8+ characters (not shown)" confirm ||
                    die "SILO_ROOT_PASSWORD is required: use --silo-password-file FILE, LPVE_SILO_PASSWORD, --generate-silo-password or run interactively"
                [ "${#SILO_PASSWORD}" -ge 8 ] && break
                warn "at least 8 characters"
            done
        fi
    fi
    [ "$DRY_RUN" -eq 1 ] || [ "${#SILO_PASSWORD}" -ge 8 ] || die "the Silo password needs 8 or more characters"

    env_set "$ROOT_ENV" POSTGRES_USER "$DB_USER" POSTGRES_PASSWORD "$DB_PASSWORD" SILO_ROOT_PASSWORD "$SILO_PASSWORD"
    [ -z "$PVE_IP" ] || env_set "$ROOT_ENV" PVE_IP "$PVE_IP"
    [ -z "$AGENT_SERVER_URL_IN" ] || env_set "$ROOT_ENV" AGENT_SERVER_URL "$AGENT_SERVER_URL_IN"
    [ "$GENERATED_DB_PASSWORD" -eq 0 ] || info "generated a password for the Docker database user '$DB_USER'; it is saved in $ROOT_ENV (POSTGRES_PASSWORD)"

    ensure_env_file "$BACKEND_ENV"
    configure_proxmox

    step "Docker: docker compose up -d --build"
    (cd "$REPO" && run docker compose up -d --build) || die "docker compose failed (see above)"
    local host; host=$(helper primary-ip)
    step "Done"
    info "App:          http://$host/"
    info "Backend:      http://$host:8000  (agents connect here; it also shows the agent install page)"
    info "Silo console: http://$host:9001  (user: $(env_get "$ROOT_ENV" SILO_ROOT_USER || true))"
    info "Logs: docker compose logs -f backend    Stop: docker compose down"
    info "First sign-in: a Proxmox admin (e.g. root@pam), then User Management -> Set up now."
}

print_summary() {
    step "Done"
    local host=${PUBLIC_HOST:-localhost}
    case "$WEB" in
        nginx|python) info "App:      http://$host$( [ "$WEB_PORT" = 80 ] || printf ':%s' "$WEB_PORT" )/" ;;
        none) info "Frontend: built into frontend/dist (API base $API_BASE); serve it with your own web server" ;;
    esac
    info "Backend:  http://$host:$BACKEND_PORT  (agents connect here; also the agent install page)"
    info "Settings: $BACKEND_ENV (mode 600). Re-run this script to apply changes; --reconfigure asks again."
    [ "$GENERATED_DB_PASSWORD" -eq 0 ] || info "The generated database password is saved in $BACKEND_ENV (inside DATABASE_URL)."
    info "First sign-in: a Proxmox admin (e.g. root@pam), then User Management -> Set up now."
    info "Keep it on a trusted network: the backend has no authentication of its own yet (docs/SECURITY_AUDIT.md)."
}
