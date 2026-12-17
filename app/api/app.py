import json
import os
import socket
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
POD = socket.gethostname()   # in Kubernetes, this is the name of this copy of the app
LOG_FILE = "/data/requests.log"   # on a 20Mi in-memory volume (see api.yaml)

# Chaos switch for Phase 4: if FAIL_MODE is "crash", quit on purpose
if os.environ.get("FAIL_MODE") == "crash":
    print("FAIL_MODE=crash, exiting", flush=True)
    sys.exit(1)


class Handler(BaseHTTPRequestHandler):
    def send_json(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # /health never writes to disk, so Kubernetes keeps the pod Ready even
        # when the disk is full: up, but broken.
        if self.path == "/health":
            self.send_json(200, {"status": "ok"})
            return

        client = self.headers.get("X-Real-IP", self.client_address[0])

        # Every other request adds one line to the log. If that fails
        # (e.g. the disk is full), answer 500 with the error.
        try:
            with open(LOG_FILE, "a") as f:
                now = datetime.now(timezone.utc).isoformat(timespec="seconds")
                f.write(f"{now} {client} {self.path}\n")
        except OSError as e:
            self.send_json(500, {"error": f"can't write {LOG_FILE}: {e}"})
            return

        if self.path == "/api/status":
            self.send_json(200, {"app": "netmedic-demo", "pod": POD, "client": client})
        else:
            self.send_json(404, {"error": "not found"})


if __name__ == "__main__":
    print(f"api listening on :{PORT}", flush=True)
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()