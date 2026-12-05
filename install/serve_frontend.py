#!/usr/bin/env python3
"""Serve the built Local-PVE frontend (frontend/dist) with Python's standard library.

Used by the install scripts' "--web python" mode (the default on Windows), where nginx isn't
used. The frontend was built with VITE_API_BASE=http://<host>:<backend port>, so the browser
calls the backend directly and the backend's CORS_ORIGINS must list this page's origin (the
installer sets it).

    python serve_frontend.py --root ../frontend/dist --port 8080 [--bind 0.0.0.0]

Meant for a trusted LAN, like the backend itself. For anything else put nginx (or another real
web server) in front: see docs/wiki/Installation.md.
"""
import argparse
import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

# Windows can map .js to text/plain through the registry, which breaks ES modules: pin them.
TYPES = {
    ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
    ".html": "text/html", ".json": "application/json", ".svg": "image/svg+xml",
    ".wasm": "application/wasm", ".png": "image/png", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".map": "application/json",
}


class Handler(SimpleHTTPRequestHandler):
    extensions_map = dict(SimpleHTTPRequestHandler.extensions_map, **TYPES)

    def send_head(self):
        # The app has no client-side routes (pages switch on state, the console and remote
        # desktop use ?query on "/"), but serve index.html for unknown extension-less paths anyway.
        path = self.translate_path(self.path)
        if not os.path.exists(path) and "." not in os.path.basename(path):
            self.path = "/index.html"
        return super().send_head()

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.path.split("?", 1)[0] in ("/", "/index.html"):
            self.send_header("Cache-Control", "no-cache")
        elif self.path.startswith("/assets/"):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        super().end_headers()

    def list_directory(self, path):  # no directory listings
        self.send_error(404)
        return None

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    here = os.path.dirname(os.path.abspath(__file__))
    ap.add_argument("--root", default=os.path.join(here, "..", "frontend", "dist"))
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="0.0.0.0")
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    if not os.path.isfile(os.path.join(root, "index.html")):
        sys.exit("error: %s has no index.html; build the frontend first (npm run build)" % root)
    server = ThreadingHTTPServer((a.bind, a.port), partial(Handler, directory=root))
    server.daemon_threads = True
    print("Serving %s on http://%s:%d/" % (root, a.bind, a.port), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
