"""Serve the case checker and keep its exchange-volume file fresh. One command, any OS:

    python serve.py                         # http://127.0.0.1:8000/  (this computer only)
    python serve.py --host 0.0.0.0 --port 8080   # reachable by others on the network

At startup and then every --hours (default 6) it runs tools/update_volume.py in a separate process to refresh
volume_data/volume.json from Tradovate market data. If a refresh fails (no login set, no internet, Tradovate down)
the server keeps running and the page keeps using the last good file, then the firm-wide fills for dates it lacks.

Needs: Python 3.9+, `pip install playwright tzdata`, `playwright install chromium`, and a Tradovate demo login given as
TRADOVATE_USER / TRADOVATE_PASS environment variables or a tradovate_credentials.json next to this file (see
tradovate_credentials.example.json). Credentials are never served or committed. Use --no-refresh to serve only.
"""
import argparse
import http.server
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
UPDATER = os.path.join(ROOT, "tools", "update_volume.py")
# Never served, whatever the folder contains
BLOCKED = ("/.git", "/tradovate_credentials", "/intercom_token", "/chart_shot", "/tools", "/serve.py", "/volume_data/volume.json.tmp")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def do_GET(self):
        path = self.path.split("?")[0].split("#")[0]
        if path in ("/", ""):
            self.send_response(302)
            self.send_header("Location", "/dashboard.html")
            self.end_headers()
            return
        if any(path.lower().startswith(b) for b in BLOCKED):
            self.send_error(404)
            return
        super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")     # the volume file changes; always serve the current one
        super().end_headers()

    def log_message(self, *args):                          # quiet
        pass


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def refresh_loop(hours):
    while True:
        log("Refreshing exchange volume from Tradovate (a couple of minutes)...")
        try:
            r = subprocess.run([sys.executable, UPDATER], cwd=ROOT, capture_output=True, text=True, timeout=1800)
            tail = (r.stdout.strip().splitlines() or [""])[-1] if r.returncode == 0 else (r.stderr.strip().splitlines() or [r.stdout.strip()])[-1]
            log(("Volume refreshed. " if r.returncode == 0 else "Volume refresh FAILED, keeping the previous file: ") + tail[:300])
        except Exception as e:
            log(f"Volume refresh FAILED, keeping the previous file: {e}")
        time.sleep(hours * 3600)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--hours", type=float, default=6, help="hours between volume refreshes")
    ap.add_argument("--no-refresh", action="store_true")
    a = ap.parse_args()
    if not a.no_refresh:
        threading.Thread(target=refresh_loop, args=(a.hours,), daemon=True).start()
    srv = http.server.ThreadingHTTPServer((a.host, a.port), Handler)
    log(f"Case checker at http://{'localhost' if a.host in ('127.0.0.1', '0.0.0.0') else a.host}:{a.port}/  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
