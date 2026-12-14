"""Local server for the UI harness pages (tests/ui/).

  /tests/ui/<name>.html    static harness pages from the repo
  /harness/<page>?stub=X   the REAL app page (/app/<page>) rendered by the
                           Flask test client, with tests/ui/X.js injected
                           before app.js so the page's fetch can be stubbed
  /api/* and /static/*     GET only, answered by the Flask test client so
                           the real page renders with live read-only data.
                           Any other method is refused: a harness can never
                           trigger a backend action.
  POST /result             the page reports its results here; written to
                           .scratch/ui-harness/result.txt

Usage: python scripts/harness_server.py PORT
"""
import http.server
import os
import sys
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)
os.environ.setdefault("WINDOWZEN_DATA_DIR", os.path.join(ROOT, ".scratch", "harness-data"))
OUT = os.path.join(ROOT, ".scratch", "ui-harness", "result.txt")
_flask = None


def flask_client():
    global _flask
    if _flask is None:
        import app
        _flask = app.app.test_client()
    return _flask


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=ROOT, **k)

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path.startswith("/harness/"):
            page = url.path.split("/", 2)[2]
            stub = (parse_qs(url.query).get("stub") or [""])[0]
            r = flask_client().get(f"/app/{page}")
            html = r.get_data(as_text=True)
            if stub:
                tag = f'<script src="/tests/ui/{stub}.js"></script>\n    <script src="/static/js/app.js"></script>'
                html = html.replace('<script src="/static/js/app.js"></script>', tag, 1)
            return self._send(r.status_code, html.encode("utf-8"), "text/html; charset=utf-8")
        if url.path.startswith("/api/") or url.path.startswith("/static/"):
            r = flask_client().get(self.path)
            return self._send(r.status_code, r.get_data(), r.content_type or "application/octet-stream")
        return super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path != "/result":
            return self._send(405, b"harness: backend actions are disabled", "text/plain")
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "wb") as f:
            f.write(body)
        self._send(204, b"", "text/plain")

    def log_message(self, *a):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
