#!/usr/bin/env bash
# Local-PVE installer for macOS (Homebrew). Run it as your normal user, not with sudo:
# Homebrew refuses root, and the app runs as launchd agents of your account.
# Safe to re-run: it keeps backend/.env and only changes what's needed.
#
# Full guide: docs/wiki/Installation.md
set -Eeuo pipefail

# shellcheck source=lib.sh
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"

HOSTS_FILE=/etc/hosts
LA_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/Library/Logs"
BACKEND_LABEL=com.local-pve.backend
WEB_LABEL=com.local-pve.web
PG_FORMULA=postgresql@16
NODE_FORMULA=node@24
PY_FORMULA=python@3.12
BREW="" BREW_PREFIX=""

usage() {
    cat <<'EOF'
Local-PVE installer for macOS (Homebrew)

  bash install/install-macos.sh                       # asks a few questions, installs everything
  bash install/install-macos.sh --docker              # Docker Compose instead (Docker Desktop)
  bash install/install-macos.sh --uninstall           # remove the launchd agents and nginx site

Run it as your normal user (not sudo). It needs Homebrew (https://brew.sh).

What it does (native mode): brew-installs Python 3.12, Node.js 24, git, PostgreSQL 16 (unless
you use an existing server) and nginx; creates backend/.venv and installs
backend/requirements.txt; builds the frontend; writes backend/.env; serves the app with nginx
on port 8081 and runs the backend as a launchd agent (starts when you log in).

Proxmox (backend/.env)
  --proxmox-host NAME          Proxmox host name or IP           (default pve.home.lab)
  --proxmox-port N             API port                           (default 8006)
  --proxmox-user USER          user the app signs in as           (default app@pve)
  --proxmox-realm REALM        realm for plain-name sign-ins      (default pve)
  --proxmox-ip IP              Proxmox IP (PROXMOX_IP; used by --add-hosts-entry)
  --proxmox-password-file F    read the password from F (first line). Or set
                               LPVE_PROXMOX_PASSWORD, or answer the prompt (not shown).
  --verify-ssl true|false      verify Proxmox's certificate       (default false)
  --add-hosts-entry            add "<ip> pve.home.lab" to /etc/hosts (asks for sudo)

Database
  --db local                   brew-install PostgreSQL 16, create the database and user (default)
  --db existing                use an existing server: --database-url-file F (or
                               LPVE_DATABASE_URL, or the prompt)
  --db-name NAME / --db-user NAME   local names                  (default local_pve / lpve)
  --db-password-file F         password for the local user (or LPVE_DB_PASSWORD); otherwise
                               generated and saved in backend/.env
  --reset-db-password          the local user exists already: set its password again

Web and services
  --web nginx|python|none      how to serve the frontend          (default nginx)
  --web-port N                 frontend port                      (default 8081; python: 8080)
  --backend-port N             backend port                       (default 8000)
  --public-host NAME           address browsers and agents use    (default: this Mac's IP)
  --api-base URL / --agent-server-url URL    overrides (see the guide)
  --service / --no-service     register launchd agents            (default: yes)

Docker mode (--docker): writes .env and backend/.env, runs `docker compose up -d --build`.
  SILO_ROOT_PASSWORD: --silo-password-file F, LPVE_SILO_PASSWORD, the prompt, or
  --generate-silo-password.

General: --reconfigure, -y/--yes, --skip-prereqs, --skip-build, --clean-build, --python PATH,
  --uninstall [--purge], --dry-run, -h/--help (same meaning as in install-linux.sh)
EOF
}

# ── OS plumbing used by lib.sh ───────────────────────────────────────────────
# on macOS everything runs as you (as_user is a no-op)
# shellcheck disable=SC2034
RUN_USER=""
as_user() { "$@"; }
# shellcheck disable=SC2016  # $1/$@ expand in the inner sh
as_user_in() { local d=$1; shift; sh -c 'cd "$1" && shift && exec "$@"' sh "$d" "$@"; }
chown_to_owner() { :; }
run_root_sh() { info "sudo is needed to change $HOSTS_FILE"; run sudo sh -c "$1"; }

find_brew() {
    BREW=$(command -v brew 2>/dev/null || true)
    [ -n "$BREW" ] || for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && BREW=$b && break; done
    [ -n "$BREW" ] || return 1
    BREW_PREFIX=$("$BREW" --prefix)
    case ":$PATH:" in *":$BREW_PREFIX/bin:"*) ;; *) PATH="$BREW_PREFIX/bin:$PATH" ;; esac
    export PATH
}

brew_install() { # formula...
    local f
    for f in "$@"; do
        if "$BREW" list --formula "$f" >/dev/null 2>&1; then info "$f is installed"
        else run "$BREW" install "$f"; fi
    done
}

keg_bin() { printf '%s/opt/%s/bin' "$BREW_PREFIX" "$1"; }
node_major() { node -v 2>/dev/null | sed -e 's/^v//' -e 's/\..*//' || true; }

install_prereqs() {
    step "Prerequisites"
    if [ "$SKIP_PREREQS" -eq 0 ]; then
        find_brew || die "Homebrew is required: install it from https://brew.sh, open a new terminal, then re-run (or use --skip-prereqs)."
        info "Homebrew: $BREW_PREFIX"
        command -v git >/dev/null 2>&1 || brew_install git
        if ! find_python; then
            brew_install "$PY_FORMULA"
            PYTHON="$(keg_bin "$PY_FORMULA")/python3.12"
            [ -x "$PYTHON" ] || PYTHON="$BREW_PREFIX/bin/python3.12"
        fi
        local nm; nm=$(node_major); [ -n "$nm" ] || nm=0
        if [ "$nm" -lt 20 ]; then
            brew_install "$NODE_FORMULA"
            PATH="$(keg_bin "$NODE_FORMULA"):$PATH"; export PATH
        fi
        [ "$DB_MODE" != local ] || brew_install "$PG_FORMULA"
        [ "$WEB" != nginx ] || brew_install nginx
    else
        find_brew || true
    fi
    if ! find_python; then
        if [ "$DRY_RUN" -eq 1 ] && command -v python3 >/dev/null 2>&1; then
            PYTHON=$(command -v python3); warn "dry-run: no Python 3.11+ yet (it would be installed); using $PYTHON for the preview"
        else
            die "no Python 3.11-3.14 found (brew install $PY_FORMULA, or pass --python PATH)"
        fi
    fi
    ok "Python: $("$PYTHON" -V 2>&1) ($PYTHON)"
    if [ "$DRY_RUN" -eq 0 ] || command -v node >/dev/null 2>&1; then
        local nm2; nm2=$(node_major); [ -n "$nm2" ] || nm2=0
        [ "$nm2" -ge 20 ] || [ "$SKIP_BUILD" -eq 1 ] || die "Node.js 20+ is required (24 recommended): brew install $NODE_FORMULA"
        ok "Node.js: $(node -v 2>/dev/null || echo 'not needed (--skip-build)')"
    fi
}

# ── local PostgreSQL (Homebrew: your macOS user is the superuser) ──────────
psql_su() { "$(keg_bin "$PG_FORMULA")/psql" -X -q -v ON_ERROR_STOP=1 -d postgres "$@"; }

setup_local_db() {
    step "PostgreSQL ($PG_FORMULA): database '$DB_NAME', user '$DB_USER'"
    [ -n "$BREW" ] || die "--db local needs Homebrew"
    run "$BREW" services start "$PG_FORMULA" || true
    if [ "$DRY_RUN" -eq 0 ]; then
        local i=0
        until "$(keg_bin "$PG_FORMULA")/pg_isready" -q -h localhost >/dev/null 2>&1; do
            i=$((i + 1)); [ "$i" -lt 30 ] || die "PostgreSQL didn't start (brew services info $PG_FORMULA)"; sleep 1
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
            info "set a new password for the existing user '$DB_USER'"
        elif [ "$GENERATED_DB_PASSWORD" -eq 1 ]; then
            die "the database user '$DB_USER' already exists and backend/.env doesn't have its password. Use --db-password-file F, --reset-db-password or another --db-user."
        else
            info "user '$DB_USER' exists (password checked at the end)"
        fi
    else
        if [ "$DRY_RUN" -eq 1 ]; then info "[dry-run] CREATE ROLE \"$DB_USER\" LOGIN PASSWORD '****' (unless it exists)"
        else printf 'CREATE ROLE "%s" WITH LOGIN PASSWORD %s;\n' "$DB_USER" "$(sql_literal "$DB_PASSWORD")" | psql_su; fi
        ok "created database user '$DB_USER'"
    fi
    if [ "$db_exists" = 1 ]; then info "database '$DB_NAME' exists"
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

# ── nginx (Homebrew's runs as you; its own default server keeps 8080) ──────
web_root() { printf '%s/var/www/local-pve' "$BREW_PREFIX"; }
nginx_site() { printf '%s/etc/nginx/servers/local-pve.conf' "$BREW_PREFIX"; }

setup_nginx() {
    step "nginx: frontend on port $WEB_PORT, /api and /ws proxied to 127.0.0.1:$BACKEND_PORT"
    [ -n "$BREW_PREFIX" ] || die "--web nginx needs Homebrew's nginx (or use --web python)"
    local root; root=$(web_root)
    run mkdir -p "$root" "$BREW_PREFIX/etc/nginx/servers"
    run rm -rf "$root.new"
    run cp -R "$FRONTEND_DIR/dist" "$root.new"
    run rm -rf "$root"
    run mv "$root.new" "$root"
    write_file "$(nginx_site)" "$(nginx_conf "$WEB_PORT" "$root" "$BACKEND_PORT" "")"
    run nginx -t -q || die "nginx -t failed (see above). Port $WEB_PORT taken? Try --web-port 8082."
    run "$BREW" services restart nginx
    ok "nginx serves $root"
}

# ── launchd agents ───────────────────────────────────────────────────────────
xml() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

plist() { # label workdir logfile arg...
    local label=$1 wd=$2 log=$3 a; shift 3
    printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">' \
        '<plist version="1.0">' '<dict>' \
        "  <key>Label</key><string>$label</string>" \
        '  <key>ProgramArguments</key>' '  <array>'
    for a in "$@"; do printf '    <string>%s</string>\n' "$(xml "$a")"; done
    printf '%s\n' '  </array>' \
        "  <key>WorkingDirectory</key><string>$(xml "$wd")</string>" \
        '  <key>EnvironmentVariables</key><dict><key>PYTHONUNBUFFERED</key><string>1</string></dict>' \
        '  <key>RunAtLoad</key><true/>' \
        '  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>' \
        '  <key>ThrottleInterval</key><integer>5</integer>' \
        "  <key>StandardOutPath</key><string>$(xml "$log")</string>" \
        "  <key>StandardErrorPath</key><string>$(xml "$log")</string>" \
        '</dict>' '</plist>'
}

la_load() { # label
    local f="$LA_DIR/$1.plist" dom; dom="gui/$(id -u)"
    run launchctl bootout "$dom/$1" >/dev/null 2>&1 || true
    run launchctl bootstrap "$dom" "$f"
}

setup_services() {
    if [ "$SERVICE" -eq 0 ]; then
        step "Services"
        info "not registering launchd agents. Start the backend with:"
        info "  cd $BACKEND_DIR && .venv/bin/python -m uvicorn main:app --host $BACKEND_BIND --port $BACKEND_PORT"
        return 0
    fi
    step "launchd: $BACKEND_LABEL$( [ "$WEB" = python ] && printf ' and %s' "$WEB_LABEL" )"
    run mkdir -p "$LA_DIR" "$LOG_DIR"
    write_file "$LA_DIR/$BACKEND_LABEL.plist" "$(plist "$BACKEND_LABEL" "$BACKEND_DIR" "$LOG_DIR/local-pve-backend.log" \
        "$VENV/bin/python" -m uvicorn main:app --host "$BACKEND_BIND" --port "$BACKEND_PORT" --timeout-graceful-shutdown 5)"
    la_load "$BACKEND_LABEL"
    if [ "$WEB" = python ]; then
        write_file "$LA_DIR/$WEB_LABEL.plist" "$(plist "$WEB_LABEL" "$FRONTEND_DIR" "$LOG_DIR/local-pve-web.log" \
            "$VENV/bin/python" "$INSTALL_DIR/serve_frontend.py" --root "$FRONTEND_DIR/dist" --port "$WEB_PORT")"
        la_load "$WEB_LABEL"
    elif [ -f "$LA_DIR/$WEB_LABEL.plist" ]; then
        run launchctl bootout "gui/$(id -u)/$WEB_LABEL" >/dev/null 2>&1 || true
        run rm -f "$LA_DIR/$WEB_LABEL.plist"
    fi
    if [ "$DRY_RUN" -eq 0 ]; then
        if wait_http "http://127.0.0.1:$BACKEND_PORT/lpve-install-probe" 40; then ok "backend is up on port $BACKEND_PORT"
        else warn "the backend didn't answer within 40 s: see $LOG_DIR/local-pve-backend.log"; fi
        if [ "$WEB" != none ]; then
            if wait_http "http://127.0.0.1:$WEB_PORT/" 10; then ok "frontend answers on port $WEB_PORT"
            else warn "nothing answers on port $WEB_PORT yet"; fi
        fi
    fi
}

uninstall() {
    step "Uninstalling Local-PVE launchd agents and nginx site (backend/.env and the database stay)"
    find_brew || true
    local l
    for l in "$BACKEND_LABEL" "$WEB_LABEL"; do
        if [ -f "$LA_DIR/$l.plist" ]; then
            run launchctl bootout "gui/$(id -u)/$l" >/dev/null 2>&1 || true
            run rm -f "$LA_DIR/$l.plist"; ok "removed $l"
        fi
    done
    if [ -n "$BREW_PREFIX" ] && [ -f "$(nginx_site)" ]; then
        run rm -f "$(nginx_site)"; run rm -rf "$(web_root)"
        run "$BREW" services restart nginx || true
        ok "removed the nginx site"
    fi
    if [ "$PURGE" -eq 1 ]; then
        run rm -rf "$VENV" "$FRONTEND_DIR/node_modules" "$FRONTEND_DIR/dist"
        ok "removed backend/.venv, frontend/node_modules and frontend/dist"
    fi
    info "Kept: backend/.env, the database and the Homebrew packages."
    info "To drop a local database too:  $(keg_bin "$PG_FORMULA")/dropdb local_pve && $(keg_bin "$PG_FORMULA")/dropuser lpve"
    info "Docker install? Run 'docker compose down' in $REPO (add -v to delete its data volumes)."
}

main() {
    parse_args "$@"
    setup_interactive
    [ "$DRY_RUN" -eq 0 ] || info "dry run: nothing will be changed"
    [ "$(id -u)" -ne 0 ] || die "run it as your normal user, not root/sudo (Homebrew refuses root; it asks for sudo itself when needed)"
    [ "$(uname -s)" = Darwin ] || [ "$DRY_RUN" -eq 1 ] || die "this is the macOS installer; on Linux use install/install-linux.sh"

    if [ "$MODE" = uninstall ]; then uninstall; return 0; fi
    if [ "$MODE" = docker ]; then
        find_brew || true
        find_python || PYTHON=$(command -v python3 || true)
        [ -n "$PYTHON" ] || die "python3 is needed to write the .env files (xcode-select --install, or brew install $PY_FORMULA)"
        docker_mode; return 0
    fi

    [ -n "$WEB" ] || WEB=nginx
    [ -n "$WEB_PORT" ] || { if [ "$WEB" = nginx ]; then WEB_PORT=8081; else WEB_PORT=8080; fi; }
    [ -n "$SERVICE" ] || SERVICE=1
    info "repo: $REPO   web: $WEB (port $WEB_PORT)   backend port: $BACKEND_PORT"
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
    info "Logs: $LOG_DIR/local-pve-backend.log (and $BACKEND_DIR/local-pve.log)"
    info "macOS may ask to allow incoming connections for Python: allow it, or agents can't connect."
}

main "$@"
