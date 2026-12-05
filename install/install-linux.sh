#!/usr/bin/env bash
# Local-PVE installer for Linux. Debian and Ubuntu are fully supported; RHEL, Rocky, Alma and
# Fedora are best effort. Safe to re-run: it keeps backend/.env and only changes what's needed.
#
# Full guide: docs/wiki/Installation.md
set -Eeuo pipefail

# shellcheck source=lib.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

HOSTS_FILE=/etc/hosts
OS_RELEASE=${LPVE_OS_RELEASE:-/etc/os-release}
UNIT_DIR=/etc/systemd/system
BACKEND_UNIT=local-pve-backend.service
WEB_UNIT=local-pve-web.service
WEB_ROOT=/var/www/local-pve
NODE_MAJOR=24
FAMILY="" PRETTY=""

usage() {
    cat <<'EOF'
Local-PVE installer for Linux (Debian/Ubuntu; RHEL/Rocky/Alma/Fedora best effort)

  sudo bash install/install-linux.sh                  # asks a few questions, installs everything
  sudo bash install/install-linux.sh --docker         # Docker Compose instead (needs Docker)
  sudo bash install/install-linux.sh --uninstall      # remove the services and the nginx site

What it does (native mode): installs Python 3.11+, Node.js 24, git, PostgreSQL (unless you use
an existing server) and nginx; creates backend/.venv and installs backend/requirements.txt;
builds the frontend; writes backend/.env; serves the app with nginx and runs the backend as a
systemd service. Re-running updates everything and keeps your settings.

Proxmox (backend/.env)
  --proxmox-host NAME          Proxmox host name or IP           (default pve.home.lab)
  --proxmox-port N             API port                           (default 8006)
  --proxmox-user USER          user the app signs in as           (default app@pve)
  --proxmox-realm REALM        realm for plain-name sign-ins      (default pve)
  --proxmox-ip IP              Proxmox IP (PROXMOX_IP; used by --add-hosts-entry)
  --proxmox-password-file F    read the password from F (first line). Or set
                               LPVE_PROXMOX_PASSWORD, or answer the prompt (not shown).
                               --proxmox-password P also works but lands in shell history.
  --verify-ssl true|false      verify Proxmox's certificate       (default false)
  --add-hosts-entry            add "<ip> pve.home.lab" to /etc/hosts if it doesn't resolve
                               (parts of the backend still use that name)

Database
  --db local                   install PostgreSQL here, create the database and user (default)
  --db existing                use an existing server: give --database-url-file F (or
                               LPVE_DATABASE_URL, or the prompt). Format:
                               postgresql+asyncpg://USER:PASSWORD@HOST:5432/DATABASE
  --db-name NAME               local database name                (default local_pve)
  --db-user NAME               local database user                (default lpve)
  --db-password-file F         password for the local user (or LPVE_DB_PASSWORD). Without it
                               the script generates one and saves it in backend/.env.
  --reset-db-password          the local user exists already: set its password again

Web and services
  --web nginx|python|none      how to serve the frontend          (default nginx)
                                 nginx:  /api proxied to the backend, same origin, no CORS
                                 python: install/serve_frontend.py; the browser calls the
                                         backend directly (CORS_ORIGINS is set for you)
                                 none:   only build frontend/dist
  --web-port N                 frontend port                      (default 80; python: 8080)
  --backend-port N             backend port                       (default 8000)
  --backend-bind ADDR          backend listen address             (default 0.0.0.0: agents
                                                                   connect to it)
  --public-host NAME           address browsers and agents use    (default: this machine's IP)
  --api-base URL               override VITE_API_BASE for the frontend build
  --agent-server-url URL       AGENT_SERVER_URL (the URL agents dial), if the guess is wrong
  --service / --no-service     register systemd units             (default: yes with systemd)
  --service-user USER          account the services run as        (default: the repo's owner)

Docker mode (--docker)
  Writes .env (from .env.example) and backend/.env, then runs `docker compose up -d --build`.
  POSTGRES_PASSWORD is generated if unset (saved in .env). SILO_ROOT_PASSWORD is required:
  --silo-password-file F, LPVE_SILO_PASSWORD, the prompt, or --generate-silo-password.

General
  --reconfigure                ask again for settings already in backend/.env
  -y, --yes                    never prompt (fail if something required is missing)
  --skip-prereqs               don't install system packages
  --skip-build                 don't build the frontend
  --clean-build                reinstall frontend/node_modules (npm ci) even if up to date
  --python PATH                Python 3.11-3.14 to create the venv with
  --uninstall [--purge]        remove services, nginx site and /var/www/local-pve; --purge
                               also deletes backend/.venv, frontend/node_modules and dist.
                               Never touches backend/.env or the database.
  --dry-run                    show what would happen, change nothing
  -h, --help                   this help
EOF
}

# ── OS-specific plumbing used by lib.sh ─────────────────────────────────────
is_root() { [ "$(id -u)" -eq 0 ]; }
run_root_sh() { run sh -c "$1"; }

RUN_USER="" RUN_HOME=""
as_user() {
    if [ -z "$RUN_USER" ] || [ "$(id -un)" = "$RUN_USER" ] || ! is_root; then "$@"
    else runuser -u "$RUN_USER" -- env HOME="$RUN_HOME" "$@"; fi
}
# shellcheck disable=SC2016  # $1/$@ expand in the inner sh
as_user_in() { local d=$1; shift; as_user sh -c 'cd "$1" && shift && exec "$@"' sh "$d" "$@"; }
chown_to_owner() { [ -z "$RUN_USER" ] || ! is_root || chown "$RUN_USER:" "$@" 2>/dev/null || true; }

has_systemd() { [ -d /run/systemd/system ]; }

detect_os() {
    [ -r "$OS_RELEASE" ] || die "can't read $OS_RELEASE: unsupported system (use --skip-prereqs to install the prerequisites yourself)"
    local id like
    # shellcheck source=/dev/null
    id=$(. "$OS_RELEASE"; printf '%s' "${ID:-}")
    # shellcheck source=/dev/null
    like=$(. "$OS_RELEASE"; printf '%s' "${ID_LIKE:-}")
    # shellcheck source=/dev/null
    PRETTY=$(. "$OS_RELEASE"; printf '%s' "${PRETTY_NAME:-$id}")
    case " $id $like " in
        *" debian "*|*" ubuntu "*) FAMILY=debian ;;
        *" rhel "*|*" fedora "*|*" centos "*|*" rocky "*|*" almalinux "*) FAMILY=rhel ;;
        *) FAMILY="" ;;
    esac
}

APT_UPDATED=0
pkg_install() {
    case "$FAMILY" in
        debian)
            if [ "$APT_UPDATED" -eq 0 ]; then run apt-get update -q; APT_UPDATED=1; fi
            run env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends "$@" ;;
        rhel)
            if command -v dnf >/dev/null 2>&1; then run dnf install -y -q "$@"; else run yum install -y -q "$@"; fi ;;
        *) die "don't know how to install packages here: install $* yourself and use --skip-prereqs" ;;
    esac
}

service_start() { # enable + start (or restart) a system service, with or without systemd
    if has_systemd; then run systemctl enable -q "$1"; run systemctl restart "$1"
    elif command -v service >/dev/null 2>&1; then run service "$1" restart
    else warn "no systemd: start $1 yourself"; fi
}

node_major() { node -v 2>/dev/null | sed -e 's/^v//' -e 's/\..*//' || true; }

install_node() {
    info "installing Node.js $NODE_MAJOR from NodeSource"
    case "$FAMILY" in
        debian)
            pkg_install ca-certificates curl gnupg
            run install -d -m 0755 /etc/apt/keyrings
            run_root_sh "curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg"
            write_file /etc/apt/sources.list.d/nodesource.list \
                "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main"
            APT_UPDATED=0
            pkg_install nodejs ;;
        rhel)
            write_file /etc/yum.repos.d/nodesource-nodejs.repo "[nodesource-nodejs]
name=Node.js ${NODE_MAJOR}.x (NodeSource)
baseurl=https://rpm.nodesource.com/pub_${NODE_MAJOR}.x/nodistro/nodejs/\$basearch
priority=9
enabled=1
gpgcheck=1
gpgkey=https://rpm.nodesource.com/gpgkey/ns-operations-public.key
module_hotfixes=1"
            pkg_install nodejs ;;
    esac
}

install_prereqs() {
    step "Prerequisites"
    detect_os
    if [ "$SKIP_PREREQS" -eq 1 ]; then
        info "--skip-prereqs: not installing system packages"
    else
        [ -n "$FAMILY" ] || die "unsupported distribution ($PRETTY). Install Python 3.11+, Node.js 20+ (24 recommended), git, nginx and PostgreSQL yourself, then re-run with --skip-prereqs."
        info "system: $PRETTY ($FAMILY family)"
        local pk="ca-certificates curl git"
        case "$FAMILY" in debian) pk="$pk gnupg" ;; esac
        # shellcheck disable=SC2086
        pkg_install $pk
        # Python 3.11+ with venv/ensurepip
        if ! find_python; then
            case "$FAMILY" in
                debian) pkg_install python3 python3-venv
                        find_python || pkg_install python3.11 python3.11-venv || true ;;
                rhel)   pkg_install python3.12 || pkg_install python3.11 || pkg_install python3 ;;
            esac
        fi
    fi
    if ! find_python; then
        if [ "$DRY_RUN" -eq 1 ] && command -v python3 >/dev/null 2>&1; then
            PYTHON=$(command -v python3); warn "dry-run: no Python 3.11+ yet (it would be installed); using $PYTHON for the preview"
        else
            die "no Python 3.11-3.14 found. Debian 11 / Ubuntu 22.04 and older: install python3.11 (e.g. from the deadsnakes PPA) and pass --python /usr/bin/python3.11."
        fi
    fi
    if ! "$PYTHON" -c 'import ensurepip' >/dev/null 2>&1; then
        local v; v=$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
        [ "$FAMILY" = debian ] && [ "$SKIP_PREREQS" -eq 0 ] && { pkg_install "python$v-venv" || pkg_install python3-venv; }
        [ "$DRY_RUN" -eq 1 ] || "$PYTHON" -c 'import ensurepip' >/dev/null 2>&1 || die "$PYTHON can't create virtual environments: install python$v-venv"
    fi
    ok "Python: $("$PYTHON" -V 2>&1) ($PYTHON)"

    if [ "$SKIP_PREREQS" -eq 0 ]; then
        local nm; nm=$(node_major); [ -n "$nm" ] || nm=0
        if [ "$nm" -lt 20 ]; then install_node; fi
        [ "$DB_MODE" != local ] || case "$FAMILY" in
            debian) pkg_install postgresql postgresql-client ;;
            rhel)   pkg_install postgresql-server postgresql ;;
        esac
        [ "$WEB" != nginx ] || pkg_install nginx
    fi
    if [ "$DRY_RUN" -eq 0 ] || command -v node >/dev/null 2>&1; then
        local nm2; nm2=$(node_major); [ -n "$nm2" ] || nm2=0
        [ "$nm2" -ge 20 ] || [ "$SKIP_BUILD" -eq 1 ] || die "Node.js 20+ is required (24 recommended); found: $(node -v 2>/dev/null || echo none)"
        ok "Node.js: $(node -v 2>/dev/null || echo 'not needed (--skip-build)')"
    fi
    command -v git >/dev/null 2>&1 && ok "git: $(git --version)" || true
}

# ── local PostgreSQL ─────────────────────────────────────────────────────────
psql_su() { (cd / && runuser -u postgres -- psql -X -q -v ON_ERROR_STOP=1 -d postgres "$@"); }

setup_local_db() {
    step "PostgreSQL: local server, database '$DB_NAME', user '$DB_USER'"
    if [ "$FAMILY" = rhel ] && [ "$DRY_RUN" -eq 0 ]; then
        local data=/var/lib/pgsql/data
        if [ ! -f "$data/PG_VERSION" ]; then run postgresql-setup --initdb; fi
        # RHEL's default is "ident" for TCP from localhost: the backend signs in with a password
        if grep -Eq '^host[[:space:]]+all[[:space:]]+all[[:space:]]+(127\.0\.0\.1/32|::1/128)[[:space:]]+ident' "$data/pg_hba.conf"; then
            run sed -i -E 's#^(host[[:space:]]+all[[:space:]]+all[[:space:]]+(127\.0\.0\.1/32|::1/128)[[:space:]]+)ident#\1md5#' "$data/pg_hba.conf"
            info "pg_hba.conf: password (md5) sign-in for localhost"
        fi
    fi
    service_start postgresql
    if [ "$DRY_RUN" -eq 0 ]; then
        local i=0
        until runuser -u postgres -- pg_isready -q >/dev/null 2>&1 || (cd / && runuser -u postgres -- psql -X -tAc 'select 1' >/dev/null 2>&1); do
            i=$((i + 1)); [ "$i" -lt 30 ] || die "PostgreSQL didn't start (journalctl -u postgresql)"; sleep 1
        done
    fi
    pick_local_db_password

    local role_exists="" db_exists=""
    if [ "$DRY_RUN" -eq 0 ]; then
        role_exists=$(psql_su -tAc "SELECT 1 FROM pg_roles WHERE rolname = '$DB_USER'")
        db_exists=$(psql_su -tAc "SELECT 1 FROM pg_database WHERE datname = '$DB_NAME'")
    fi
    if [ "$role_exists" = 1 ]; then
        if [ "$RESET_DB_PASSWORD" -eq 1 ]; then
            [ "$DRY_RUN" -eq 1 ] || printf 'ALTER ROLE "%s" WITH LOGIN PASSWORD %s;\n' "$DB_USER" "$(sql_literal "$DB_PASSWORD")" | psql_su
            info "set a new password for the existing user '$DB_USER' (--reset-db-password)"
        elif [ "$GENERATED_DB_PASSWORD" -eq 1 ]; then
            die "the database user '$DB_USER' already exists and backend/.env doesn't have its password. Pass it with --db-password-file F, set a new one with --reset-db-password, or pick another --db-user."
        else
            info "user '$DB_USER' exists (password checked at the end)"
        fi
    else
        if [ "$DRY_RUN" -eq 1 ]; then info "[dry-run] CREATE ROLE \"$DB_USER\" LOGIN PASSWORD '****' (unless it exists)"
        else printf 'CREATE ROLE "%s" WITH LOGIN PASSWORD %s;\n' "$DB_USER" "$(sql_literal "$DB_PASSWORD")" | psql_su; fi
        ok "created database user '$DB_USER'"
    fi
    if [ "$db_exists" = 1 ]; then
        info "database '$DB_NAME' exists"
    else
        if [ "$DRY_RUN" -eq 1 ]; then info "[dry-run] CREATE DATABASE \"$DB_NAME\" OWNER \"$DB_USER\" (unless it exists)"
        else printf 'CREATE DATABASE "%s" OWNER "%s";\n' "$DB_NAME" "$DB_USER" | psql_su; fi
        ok "created database '$DB_NAME'"
    fi
    local url="postgresql+asyncpg://$DB_USER:****@127.0.0.1:5432/$DB_NAME"
    [ "$DRY_RUN" -eq 1 ] || url=$(dburl_build "$DB_USER" "$DB_PASSWORD" 127.0.0.1 5432 "$DB_NAME")
    env_set "$BACKEND_ENV" DATABASE_URL "$url"
    [ "$GENERATED_DB_PASSWORD" -eq 0 ] || ok "generated a password for '$DB_USER'; saved in $BACKEND_ENV (DATABASE_URL, mode 600)"
}

configure_database() {
    case "$DB_MODE" in
        local) setup_local_db ;;
        existing) step "Database: existing server"; env_set "$BACKEND_ENV" DATABASE_URL "$DATABASE_URL_IN"; ok "DATABASE_URL written" ;;
        keep) step "Database"; info "keeping DATABASE_URL from backend/.env (--db local|existing or --reconfigure to change it)" ;;
    esac
}

# ── nginx ────────────────────────────────────────────────────────────────────
setup_nginx() {
    step "nginx: frontend on port $WEB_PORT, /api and /ws proxied to 127.0.0.1:$BACKEND_PORT"
    run install -d -m 0755 "$WEB_ROOT"
    run rm -rf "$WEB_ROOT.new"
    run cp -R "$FRONTEND_DIR/dist" "$WEB_ROOT.new"
    run chmod -R a+rX "$WEB_ROOT.new"
    run rm -rf "$WEB_ROOT.old"
    run mv "$WEB_ROOT" "$WEB_ROOT.old"
    run mv "$WEB_ROOT.new" "$WEB_ROOT"
    run rm -rf "$WEB_ROOT.old"
    if command -v restorecon >/dev/null 2>&1; then run restorecon -R "$WEB_ROOT" || true; fi

    local conf extra=""
    if [ -d /etc/nginx/sites-available ]; then
        conf=/etc/nginx/sites-available/local-pve
        if [ "$WEB_PORT" = 80 ] && [ -L /etc/nginx/sites-enabled/default ]; then
            run rm -f /etc/nginx/sites-enabled/default
            info "disabled nginx's default site (it also listens on port 80; --uninstall puts it back)"
            extra="lpve: disabled-default-site"
        elif [ -f "$conf" ] && grep -q 'lpve: disabled-default-site' "$conf"; then
            extra="lpve: disabled-default-site"
        fi
        write_file "$conf" "$(nginx_conf "$WEB_PORT" "$WEB_ROOT" "$BACKEND_PORT" "$extra")"
        run ln -sfn "$conf" /etc/nginx/sites-enabled/local-pve
    else
        conf=/etc/nginx/conf.d/local-pve.conf
        write_file "$conf" "$(nginx_conf "$WEB_PORT" "$WEB_ROOT" "$BACKEND_PORT" "")"
        if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce 2>/dev/null)" = Enforcing ]; then
            run setsebool -P httpd_can_network_connect 1
            info "SELinux: allowed nginx to connect to the backend (httpd_can_network_connect)"
        fi
    fi
    run nginx -t -q || die "nginx -t failed (see above). Another site on port $WEB_PORT? Try --web-port 8081."
    if has_systemd; then run systemctl enable -q nginx; run systemctl reload-or-restart nginx
    elif [ -f /run/nginx.pid ] && kill -0 "$(cat /run/nginx.pid)" 2>/dev/null; then run nginx -s reload
    else run nginx; fi
    ok "nginx serves $WEB_ROOT ($conf)"
}

# ── systemd units ────────────────────────────────────────────────────────────
sd_quote() { local s=${1//%/%%}; printf '"%s"' "$s"; }

setup_services() {
    if [ "$SERVICE" -eq 0 ]; then
        step "Services"
        info "not registering services. Start the backend with:"
        info "  cd $BACKEND_DIR && .venv/bin/python -m uvicorn main:app --host $BACKEND_BIND --port $BACKEND_PORT"
        [ "$WEB" != python ] || info "and the frontend with: $VENV/bin/python $INSTALL_DIR/serve_frontend.py --port $WEB_PORT"
        return 0
    fi
    step "systemd: $BACKEND_UNIT${WEB:+$( [ "$WEB" = python ] && printf ' and %s' "$WEB_UNIT")}"
    local group; group=$(id -gn "$RUN_USER" 2>/dev/null || echo "$RUN_USER")
    write_file "$UNIT_DIR/$BACKEND_UNIT" "[Unit]
Description=Local-PVE backend (FastAPI)
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
Group=$group
WorkingDirectory=$BACKEND_DIR
Environment=PYTHONUNBUFFERED=1
ExecStart=$(sd_quote "$VENV/bin/python") -m uvicorn main:app --host $BACKEND_BIND --port $BACKEND_PORT --timeout-graceful-shutdown 5
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target"
    if [ "$WEB" = python ]; then
        local cap=""
        [ "$WEB_PORT" -ge 1024 ] || cap="AmbientCapabilities=CAP_NET_BIND_SERVICE"
        write_file "$UNIT_DIR/$WEB_UNIT" "[Unit]
Description=Local-PVE frontend (static files)
After=network-online.target

[Service]
Type=simple
User=$RUN_USER
Group=$group
$cap
ExecStart=$(sd_quote "$VENV/bin/python") $(sd_quote "$INSTALL_DIR/serve_frontend.py") --root $(sd_quote "$FRONTEND_DIR/dist") --port $WEB_PORT
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target"
    elif [ -f "$UNIT_DIR/$WEB_UNIT" ]; then
        run systemctl disable --now "$WEB_UNIT" || true
        run rm -f "$UNIT_DIR/$WEB_UNIT"
    fi
    run systemctl daemon-reload
    run systemctl enable -q "$BACKEND_UNIT"
    run systemctl restart "$BACKEND_UNIT"
    if [ "$WEB" = python ]; then run systemctl enable -q "$WEB_UNIT"; run systemctl restart "$WEB_UNIT"; fi
    if [ "$DRY_RUN" -eq 0 ]; then
        if wait_http "http://127.0.0.1:$BACKEND_PORT/lpve-install-probe" 40; then ok "backend is up on port $BACKEND_PORT"
        else warn "the backend didn't answer within 40 s: journalctl -u $BACKEND_UNIT -n 50"; fi
        if [ "$WEB" != none ]; then
            if wait_http "http://127.0.0.1:$WEB_PORT/" 10; then ok "frontend answers on port $WEB_PORT"
            else warn "nothing answers on port $WEB_PORT yet"; fi
        fi
    fi
}

# ── uninstall ────────────────────────────────────────────────────────────────
uninstall() {
    step "Uninstalling Local-PVE services (backend/.env and the database stay)"
    local u
    for u in "$BACKEND_UNIT" "$WEB_UNIT"; do
        if [ -f "$UNIT_DIR/$u" ]; then
            has_systemd && run systemctl disable --now "$u" || true
            run rm -f "$UNIT_DIR/$u"; ok "removed $u"
        fi
    done
    has_systemd && run systemctl daemon-reload || true
    local site=/etc/nginx/sites-available/local-pve changed=0
    if [ -f "$site" ]; then
        if grep -q 'lpve: disabled-default-site' "$site" && [ -f /etc/nginx/sites-available/default ] && [ ! -e /etc/nginx/sites-enabled/default ]; then
            run ln -s /etc/nginx/sites-available/default /etc/nginx/sites-enabled/default; info "re-enabled nginx's default site"
        fi
        run rm -f /etc/nginx/sites-enabled/local-pve "$site"; changed=1
    fi
    [ ! -f /etc/nginx/conf.d/local-pve.conf ] || { run rm -f /etc/nginx/conf.d/local-pve.conf; changed=1; }
    if [ "$changed" -eq 1 ]; then
        ok "removed the nginx site"
        if command -v nginx >/dev/null 2>&1 && { [ "$DRY_RUN" -eq 1 ] || nginx -t -q 2>/dev/null; }; then
            if has_systemd; then run systemctl reload nginx || true; else run nginx -s reload || true; fi
        fi
    fi
    [ ! -d "$WEB_ROOT" ] || { run rm -rf "$WEB_ROOT"; ok "removed $WEB_ROOT"; }
    if [ "$PURGE" -eq 1 ]; then
        run rm -rf "$VENV" "$FRONTEND_DIR/node_modules" "$FRONTEND_DIR/dist"
        ok "removed backend/.venv, frontend/node_modules and frontend/dist"
    fi
    info "Kept: backend/.env, the database and the installed packages (Python, Node.js, PostgreSQL, nginx)."
    info "To drop a local database too:  sudo -u postgres dropdb local_pve && sudo -u postgres dropuser lpve"
    info "Docker install? Run 'docker compose down' in $REPO (add -v to delete its data volumes)."
}

# ── main ─────────────────────────────────────────────────────────────────────
main() {
    parse_args "$@"
    setup_interactive
    [ "$DRY_RUN" -eq 0 ] || info "dry run: nothing will be changed"

    if [ "$MODE" = uninstall ]; then
        is_root || [ "$DRY_RUN" -eq 1 ] || die "run it as root: sudo bash $0 --uninstall"
        uninstall; return 0
    fi

    if [ "$MODE" = docker ]; then
        find_python || PYTHON=$(command -v python3 || true)
        if [ -z "$PYTHON" ]; then
            is_root || die "python3 is needed to write the .env files: install it (or run with sudo)"
            detect_os; pkg_install python3; PYTHON=$(command -v python3) || die "python3 not found"
        fi
        RUN_USER=$(stat -c %U "$REPO")
        docker_mode; return 0
    fi

    is_root || [ "$DRY_RUN" -eq 1 ] || die "run it as root: sudo bash $0 (it installs packages and services)"

    # the account that owns the files and runs the services
    if [ -n "$SERVICE_USER" ]; then RUN_USER=$SERVICE_USER
    else
        RUN_USER=$(stat -c %U "$REPO")
        if [ "$RUN_USER" = root ]; then RUN_USER=localpve; fi
    fi
    if ! id "$RUN_USER" >/dev/null 2>&1; then
        [ "$RUN_USER" = localpve ] || die "user $RUN_USER doesn't exist"
        info "the repo belongs to root: creating the system user 'localpve' to run the app and giving it the repo"
        run useradd --system --user-group --home-dir /var/lib/localpve --create-home --shell /usr/sbin/nologin localpve
        run chown -R localpve: "$REPO"
    fi
    RUN_HOME=$(getent passwd "$RUN_USER" 2>/dev/null | cut -d: -f6 || true); [ -n "$RUN_HOME" ] || RUN_HOME=$REPO
    [ "$RUN_USER" = root ] && warn "the app will run as root; prefer --service-user <someone>"

    [ -n "$WEB" ] || WEB=nginx
    [ -n "$WEB_PORT" ] || { [ "$WEB" = nginx ] && WEB_PORT=80 || WEB_PORT=8080; }
    if [ -z "$SERVICE" ]; then
        if has_systemd; then SERVICE=1; else SERVICE=0; warn "systemd isn't running: no services will be registered"; fi
    fi
    [ "$SERVICE" -eq 0 ] || has_systemd || [ "$DRY_RUN" -eq 1 ] || die "--service needs systemd"

    info "repo: $REPO   runs as: $RUN_USER   web: $WEB (port $WEB_PORT)   backend port: $BACKEND_PORT"
    choose_db_mode
    install_prereqs
    ensure_env_file "$BACKEND_ENV"
    configure_proxmox
    configure_database
    ensure_pve_name
    setup_venv
    configure_web_env
    build_frontend
    [ "$WEB" != nginx ] || setup_nginx
    setup_services
    final_checks
    print_summary
    if has_systemd; then
        info "Logs: journalctl -u $BACKEND_UNIT -f   (and $BACKEND_DIR/local-pve.log)"
        info "Firewall: open TCP $WEB_PORT (app) and $BACKEND_PORT (agents) if ufw/firewalld is on."
    fi
}

main "$@"
