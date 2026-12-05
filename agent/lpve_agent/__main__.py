"""``python -m lpve_agent [run|enroll|install-service|uninstall-service|status]`` (contract §2.1).

The Windows exe build (``lpve-agent.exe``, PyInstaller) adds ``install`` / ``uninstall`` (copy the exe to
``%ProgramFiles%\\LocalPVE-Agent``, enroll, register the service) and two internal entry points: ``service`` (what the
Service Control Manager runs) and ``session-helper`` (the screenshot helper in the user's session). ``tray`` is the
system-tray icon the service starts in each logged-on session (Windows). Started with no arguments (a double-click),
the exe asks for the server and the token and installs itself.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from . import __version__
from .config import ConfigError, default_config_path, is_admin, load_config, save_config
from .logsetup import register_secret, setup_logging
from .runtime import EXE_NAME, FROZEN, exe_install_dir, running_exe

IS_WINDOWS = sys.platform == "win32"
IS_MACOS = sys.platform == "darwin"
log = logging.getLogger("lpve_agent")


def _service_module():
    """The service wrapper for this OS: Windows service, launchd LaunchDaemon (macOS) or systemd unit."""
    if IS_WINDOWS:
        from . import service_windows as svc
    elif IS_MACOS:
        from . import service_macos as svc
    else:
        from . import service_linux as svc
    return svc


def _config_path(args: argparse.Namespace) -> Path:
    return Path(args.config) if args.config else default_config_path()


def cmd_run(args: argparse.Namespace) -> int:
    setup_logging(Path(args.log_file) if args.log_file else None, debug=args.debug, console=args.foreground)
    try:
        cfg = load_config(_config_path(args))
    except ConfigError as exc:
        log.error("%s", exc)
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.insecure:
        cfg.insecure = True
    from .agent import run_agent

    try:
        asyncio.run(run_agent(cfg, foreground=args.foreground))
    except ConfigError as exc:
        log.error("%s", exc)
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        log.info("interrupted")
    return 0


def _read_token(args: argparse.Namespace) -> str:
    token = args.token or os.environ.get("LPVE_ENROLL_TOKEN", "")
    if token == "-":
        token = sys.stdin.readline()
    token = token.strip()
    if not token:
        raise ConfigError("an enrollment token is required (--token, --token - for stdin, or LPVE_ENROLL_TOKEN)")
    return token


def cmd_enroll(args: argparse.Namespace) -> int:
    setup_logging(Path(args.log_file) if args.log_file else None, debug=args.debug, console=False)
    from .enroll import EnrollError, enroll

    path = _config_path(args)
    try:
        token = _read_token(args)
        register_secret(token)
        cfg = enroll(args.server, token, verify_tls=not args.no_verify_tls, insecure=args.insecure)
        register_secret(cfg.agent_secret)
        save_config(path, cfg, restrict=not args.no_restrict)
    except (ConfigError, EnrollError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        log.error("enroll failed: %s", exc)
        return 2
    log.info("enrolled as %s; config written to %s", cfg.agent_id, path)
    print(f"Enrolled as agent {cfg.agent_id}. Config: {path}")
    return 0


def _require_admin() -> bool:
    if not is_admin():
        print("error: run this as Administrator / root", file=sys.stderr)
        return False
    return True


def cmd_install_service(args: argparse.Namespace) -> int:
    if not _require_admin():
        return 2
    _service_module().install_service(start=not args.no_start)
    return 0


def cmd_uninstall_service(args: argparse.Namespace) -> int:
    if not _require_admin():
        return 2
    _service_module().uninstall_service()
    return 0


def _relaunch_elevated(argv: list[str]) -> int:
    """Ask for elevation (UAC) and re-run this exe with ``argv`` in a new console; this one exits."""
    import ctypes
    import subprocess

    params = subprocess.list2cmdline([*argv, "--pause"])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
    if rc <= 32:
        print("error: elevation was refused; run this from an Administrator prompt", file=sys.stderr)
        return 2
    print("Continuing in the elevated window.")
    return 0


def _pause(args: argparse.Namespace) -> None:
    if getattr(args, "pause", False):
        try:
            input("\nPress Enter to close...")
        except EOFError:
            pass


def _exe_only() -> bool:
    if not (IS_WINDOWS and FROZEN):
        print("error: install/uninstall are for lpve-agent.exe; use the installer scripts for the Python package",
              file=sys.stderr)
        return False
    return True


def install_exe(args: argparse.Namespace) -> int:
    """Copy the exe into place, enroll (or keep the existing config), register and start the service."""
    import shutil

    from .service_windows import install_exe_service, stop_service

    path = _config_path(args)
    target_dir = exe_install_dir()
    target = target_dir / EXE_NAME
    token = args.token or os.environ.get("LPVE_ENROLL_TOKEN", "")
    if not token:
        try:
            load_config(path)
        except ConfigError:
            print("error: an enrollment token is required (--token): create one on the app's Agents page",
                  file=sys.stderr)
            return 2
        print(f"Keeping the existing enrollment ({path}).")
    if not args.server and token:
        print("error: --server is required with --token", file=sys.stderr)
        return 2

    if stop_service():
        print("Stopped the running service.")
    _stop_trays()  # they run from the installed exe and would keep it from being replaced
    me = running_exe()
    target_dir.mkdir(parents=True, exist_ok=True)
    if me is not None and me != target.resolve():
        shutil.copy2(me, target)
        print(f"Copied the agent to {target}")

    if token:
        setup_logging(None, console=False)
        from .enroll import EnrollError, enroll

        try:
            register_secret(token)
            cfg = enroll(args.server, token.strip(), verify_tls=not args.no_verify_tls, insecure=args.insecure)
            register_secret(cfg.agent_secret)
            save_config(path, cfg, restrict=True)
        except (ConfigError, EnrollError, OSError) as exc:
            print(f"error: enrollment failed: {exc}", file=sys.stderr)
            return 2
        print(f"Enrolled as agent {cfg.agent_id}. Config: {path}")

    install_exe_service(target, start=True)
    print("\nDone. The agent should appear online on the app's Agents page within a few seconds.")
    from .config import default_log_path

    print(f"Log: {default_log_path()}")
    return 0


def _stop_trays() -> None:
    try:
        from .tray_manager import stop_all_trays

        n = stop_all_trays()
    except Exception as exc:  # never block an install on this
        log.debug("could not stop the tray icons: %s", exc)
        return
    if n:
        print(f"Closed {n} tray icon(s).")


def cmd_tray(args: argparse.Namespace) -> int:
    if not IS_WINDOWS:
        print("error: the tray icon is Windows-only", file=sys.stderr)
        return 2
    from .config import user_log_path

    setup_logging(Path(args.log_file) if args.log_file else user_log_path().with_name("tray.log"),
                  debug=args.debug, console=False)
    from .tray import run_tray

    return run_tray(Path(args.status_file) if args.status_file else None,
                    Path(args.shared_dir) if args.shared_dir else None)


def cmd_install(args: argparse.Namespace) -> int:
    if not _exe_only():
        return 2
    if not is_admin():
        return _relaunch_elevated(sys.argv[1:])
    try:
        return install_exe(args)
    finally:
        _pause(args)


def uninstall_exe(args: argparse.Namespace) -> int:
    import shutil
    import subprocess

    from .service_windows import uninstall_service

    uninstall_service()
    _stop_trays()
    from .tray_manager import remove_tray_files

    remove_tray_files()
    if not args.keep_config:
        data_dir = default_config_path().parent
        shutil.rmtree(data_dir, ignore_errors=True)
        print(f"Removed {data_dir}")
    target_dir = exe_install_dir()
    me = running_exe()
    if me is not None and me.parent == target_dir.resolve():
        # This exe is running from the folder: delete it after we exit.
        subprocess.Popen(
            f'cmd.exe /c ping -n 4 127.0.0.1 >nul & rmdir /s /q "{target_dir}"',
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            close_fds=True,
        )
        print(f"{target_dir} will be removed in a few seconds.")
    elif target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
        print(f"Removed {target_dir}")
    print("Uninstalled. Delete the agent on the app's Agents page too.")
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    if not _exe_only():
        return 2
    if not is_admin():
        return _relaunch_elevated(sys.argv[1:])
    try:
        return uninstall_exe(args)
    finally:
        _pause(args)


def interactive_install() -> int:
    """Double-clicked exe: ask for the server and the token, then install (elevating if needed)."""
    print(f"Local-PVE agent {__version__}\n")
    print("This installs the agent as a Windows service. Create an enrollment token on the app's Agents page first.\n")
    try:
        server = input("Server URL (e.g. http://10.0.0.10:8000): ").strip()
        token = input("Enrollment token: ").strip()
    except (EOFError, KeyboardInterrupt):
        return 1
    if not server or not token:
        print("Both are required.")
        input("\nPress Enter to close...")
        return 1
    argv = ["install", "--server", server, "--token", token]
    if not is_admin():
        return _relaunch_elevated(argv)
    args = build_parser().parse_args([*argv, "--pause"])
    return cmd_install(args)


def cmd_status(args: argparse.Namespace) -> int:
    path = _config_path(args)
    kind = f"exe {running_exe()}" if FROZEN else f"Python {sys.version.split()[0]}"
    print(f"lpve-agent {__version__} ({kind}, {sys.platform})")
    try:
        cfg = load_config(path)
        print(f"config:    {path}")
        print(f"server:    {cfg.server_url} (verify_tls={cfg.verify_tls}, insecure={cfg.insecure})")
        print(f"agent_id:  {cfg.agent_id}")
    except ConfigError as exc:
        print(f"config:    {exc}")
    try:
        print(f"service:   {_service_module().service_state()}")
    except Exception as exc:  # pywin32 missing etc.
        print(f"service:   unknown ({exc})")
    from .config import default_log_path

    print(f"log:       {default_log_path()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    prog = EXE_NAME if FROZEN else "python -m lpve_agent"
    parser = argparse.ArgumentParser(prog=prog, description="Local-PVE agent")
    parser.add_argument("--version", action="version", version=__version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="config file (default: the machine-wide one, or $LPVE_AGENT_CONFIG)")
    common.add_argument("--log-file", help="log file (default: the machine-wide one)")
    common.add_argument("--debug", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command")

    run = sub.add_parser("run", parents=[common], help="connect and serve (what the service runs)")
    run.add_argument(
        "--foreground",
        action="store_true",
        help="run by hand in a user console: log to stderr too, screenshot/AnyDesk in this session",
    )
    run.add_argument("--insecure", action="store_true", help="allow plain http:// to a public address")
    run.set_defaults(func=cmd_run)

    enr = sub.add_parser("enroll", parents=[common], help="enroll with a one-time token and write the config")
    enr.add_argument("--server", required=True, help="backend URL, e.g. http://10.0.0.5:8000")
    enr.add_argument("--token", help="enrollment token ('-' reads it from stdin; or set LPVE_ENROLL_TOKEN)")
    enr.add_argument("--no-verify-tls", action="store_true", help="accept a self-signed https certificate")
    enr.add_argument("--insecure", action="store_true", help="allow plain http:// to a public address")
    enr.add_argument("--no-restrict", action="store_true", help=argparse.SUPPRESS)
    enr.set_defaults(func=cmd_enroll)

    if not FROZEN:  # the venv layout of the installer scripts; the exe has install/uninstall instead
        ins = sub.add_parser("install-service", parents=[common], help="register and start the service (admin/root)")
        ins.add_argument("--no-start", action="store_true", help="register only")
        ins.set_defaults(func=cmd_install_service)

        uni = sub.add_parser("uninstall-service", parents=[common], help="stop and remove the service (admin/root)")
        uni.set_defaults(func=cmd_uninstall_service)

    st = sub.add_parser("status", parents=[common], help="show config and service state")
    st.set_defaults(func=cmd_status)

    if IS_WINDOWS:
        tray = sub.add_parser(
            "tray", help="the system-tray icon for the logged-on user (the service starts it in each session)"
        )
        tray.add_argument("--log-file", help="log file (default: tray.log in %%LOCALAPPDATA%%/LocalPVE-Agent)")
        tray.add_argument("--debug", action="store_true", help="debug logging")
        tray.add_argument("--status-file", help=argparse.SUPPRESS)  # tests: a fake service status
        tray.add_argument("--shared-dir", help=argparse.SUPPRESS)
        tray.set_defaults(func=cmd_tray)

    if FROZEN or os.environ.get("LPVE_AGENT_SHOW_EXE_COMMANDS"):
        exe_ins = sub.add_parser(
            "install", parents=[common], help="install this exe as the service: copy, enroll, register, start (admin)"
        )
        exe_ins.add_argument("--server", help="backend URL, e.g. http://10.0.0.10:8000")
        exe_ins.add_argument("--token", help="enrollment token from the Agents page (omit to keep the current enrollment)")
        exe_ins.add_argument("--no-verify-tls", action="store_true", help="accept a self-signed https certificate")
        exe_ins.add_argument("--insecure", action="store_true", help="allow plain http:// to a public address")
        exe_ins.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)
        exe_ins.set_defaults(func=cmd_install)

        exe_uni = sub.add_parser("uninstall", parents=[common], help="remove the service, the exe and its data (admin)")
        exe_uni.add_argument("--keep-config", action="store_true", help="keep the enrollment and the log")
        exe_uni.add_argument("--pause", action="store_true", help=argparse.SUPPRESS)
        exe_uni.set_defaults(func=cmd_uninstall)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # Internal entry points: no argparse (the Service Control Manager and the session helper call these).
    if argv[:1] == ["service"]:
        from .service_windows import run_dispatcher

        run_dispatcher()
        return 0
    if argv[:1] == ["session-helper"]:
        from .session_helper import main as helper_main

        return helper_main(argv[1:])
    if not argv and FROZEN and IS_WINDOWS:
        return interactive_install()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
