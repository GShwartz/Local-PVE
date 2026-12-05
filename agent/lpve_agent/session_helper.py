"""Short-lived helper started by the service in the user's console session (contract §2.4).

``python -m lpve_agent.session_helper screenshot OUT.png`` writes a PNG and exits 0 (2 on error).
"""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="lpve_agent.session_helper")
    sub = parser.add_subparsers(dest="cmd", required=True)
    shot = sub.add_parser("screenshot")
    shot.add_argument("out")
    shot.add_argument("--monitor", type=int, default=1)
    msg = sub.add_parser("message")
    msg.add_argument("--title", required=True)
    msg.add_argument("--body", required=True)
    msg.add_argument("--buttons", choices=["ok", "yesno"], default="ok")
    msg.add_argument("--timeout", type=int, default=0)
    watch = sub.add_parser("watch")
    watch.add_argument("--state", required=True)
    watch.add_argument("--alive", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "watch":
        import json

        from .watcher import run_watch_loop
        from .watcher_manager import watch_heartbeat

        def read_state() -> dict:
            try:
                with open(args.state, encoding="utf-8") as fh:
                    return json.load(fh)
            except (OSError, ValueError):
                return {"enabled": False}

        run_watch_loop(read_state, heartbeat=watch_heartbeat(args.alive))
        return 0

    if args.cmd == "message":
        # Exit code = the Win32 MessageBox result; the service maps it to a response.
        from .winmsg import show_message

        buttons = ["yes", "no"] if args.buttons == "yesno" else ["ok"]
        return show_message(args.title, args.body, buttons, args.timeout)

    if args.cmd == "screenshot":
        from .protocol import ActionError
        from .screenshot import capture_png

        try:
            png = capture_png(args.monitor)
        except ActionError as exc:
            print(f"screenshot failed: {exc}", file=sys.stderr)
            return 3 if exc.code == "bad_params" else 2
        except Exception as exc:
            print(f"screenshot failed: {exc}", file=sys.stderr)
            return 2
        # Exclusive create: never overwrite something that already sits at that path.
        with open(args.out, "xb") as fh:
            fh.write(png)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
