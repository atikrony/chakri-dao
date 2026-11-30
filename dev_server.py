"""Run the Chakri Khuji web app locally – the exact same app Vercel runs (api/index.py).

    .venv\\Scripts\\python dev_server.py        then open http://localhost:8000

- Stores data in .localdata/ instead of Upstash Redis.
- Set GOOGLE_CLIENT_ID to test real Google sign-in (add http://localhost:8000 as an authorised
  JavaScript origin in Google Cloud). Without it, a local-only "dev sign-in" with any email is offered.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("DEV_LOGIN", "0" if os.environ.get("GOOGLE_CLIENT_ID") else "1")

from api.index import app  # noqa: E402


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        if self.path.startswith("/api/"):
            super().log_request(code, size)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"Chakri Khuji running at http://localhost:{port}  (Ctrl+C to stop)")
    if os.environ.get("DEV_LOGIN") == "1":
        print("GOOGLE_CLIENT_ID not set: local 'dev sign-in' is enabled (any email, this computer only).")
    make_server("127.0.0.1", port, app, server_class=ThreadingWSGIServer, handler_class=QuietHandler).serve_forever()
