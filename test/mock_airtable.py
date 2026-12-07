#!/usr/bin/env python3
"""A mock Airtable Metadata API for tests and demo mode: the one read-only call the tool makes (the tables of a base). Standard library only, fabricated schema.

    python test/mock_airtable.py            # port from MOCK_AT_PORT (9172)

Any other path answers 404. GET /_mock/state lists the requests seen."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = os.environ.get("MOCK_AT_TOKEN", "patMOCK0000000.00000000000000000000000000")
BASE_ID = os.environ.get("MOCK_AT_BASE", "appDemoBase000001")
SEEN = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _reply(self, status, payload):
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/_mock/state":
            return self._reply(200, {"requests": SEEN})
        SEEN.append(path)
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self._reply(401, {"error": {"type": "AUTHENTICATION_REQUIRED", "message": "bad token"}})
        if path != "/v0/meta/bases/%s/tables" % BASE_ID:
            return self._reply(404, {"error": "NOT_FOUND"})
        with open(os.path.join(HERE, "fixtures", "demo", "airtable_schema.json"), encoding="utf-8") as f:
            return self._reply(200, json.load(f))


def main():
    port = int(os.environ.get("MOCK_AT_PORT", "9172"))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    print("mock Airtable metadata on http://127.0.0.1:%d" % port, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
