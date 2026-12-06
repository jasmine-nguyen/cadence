"""A fake Turso server speaking Hrana-over-HTTP (`POST /v2/pipeline`), backed by in-memory SQLite.

Shared by the database tests. It runs on 127.0.0.1 (plain http, which `backend.db`
allows only for localhost), checks the bearer token (wrong token -> 401), records
every request body, supports `execute`, `batch` (with ok/error/not/and/or
conditions) and `close`, starts every pipeline with foreign keys off (a fresh stream,
like Turso), and sends blobs as unpadded base64 like a lenient server might.

Use the `fake_turso` fixture: `url, server = fake_turso("token")`.
"""

import base64
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


def _decode_arg(value):
    kind = value.get("type")
    if kind == "null":
        return None
    if kind == "integer":
        return int(value["value"])
    if kind == "float":
        return float(value["value"])
    if kind == "text":
        return value["value"]
    if kind == "blob":
        text = value["base64"]
        return base64.b64decode(text + "=" * (-len(text) % 4))
    raise ValueError(f"unknown value type {kind!r}")


def _encode_value(value):
    if value is None:
        return {"type": "null"}
    if isinstance(value, int):
        return {"type": "integer", "value": str(value)}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, bytes):
        return {"type": "blob", "base64": base64.b64encode(value).decode().rstrip("=")}
    return {"type": "text", "value": str(value)}


class FakeTursoServer:
    def __init__(self, token):
        self.token = token
        self.requests = []  # decoded JSON bodies, in order
        self.reply_html = False  # True: answer every request with a 200 HTML page
        self.redirect_to = None  # a URL: answer every POST with a 302 to it
        self.authorizations = []  # the Authorization header of every request, any method
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self._thread = threading.Thread(
            target=lambda: self._httpd.serve_forever(poll_interval=0.01), daemon=True
        )  # the 0.5 s default poll made every close() wait ~0.5 s
        self._thread.start()

    def close(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._conn.close()

    # --- Hrana ---------------------------------------------------------------

    def _run_stmt(self, stmt):
        args = [_decode_arg(a) for a in stmt.get("args", [])]
        try:
            cursor = self._conn.execute(stmt["sql"], args)
            rows = cursor.fetchall()
        except sqlite3.Error as exc:
            return None, {"message": str(exc), "code": "SQLITE_ERROR"}
        cols = [{"name": d[0], "decltype": None} for d in (cursor.description or [])]
        return {
            "cols": cols,
            "rows": [[_encode_value(v) for v in row] for row in rows],
            "affected_row_count": max(cursor.rowcount, 0),
            "last_insert_rowid": str(cursor.lastrowid) if cursor.lastrowid is not None else None,
        }, None

    def _cond_holds(self, cond, results, errors):
        kind = cond["type"]
        if kind == "ok":
            return results[cond["step"]] is not None
        if kind == "error":
            return errors[cond["step"]] is not None
        if kind == "not":
            return not self._cond_holds(cond["cond"], results, errors)
        if kind == "and":
            return all(self._cond_holds(c, results, errors) for c in cond["conds"])
        if kind == "or":
            return any(self._cond_holds(c, results, errors) for c in cond["conds"])
        if kind == "is_autocommit":
            return self._conn.in_transaction is False
        raise ValueError(f"unknown condition {kind!r}")

    def _run_request(self, request):
        kind = request.get("type")
        if kind == "close":
            return {"type": "ok", "response": {"type": "close"}}
        if kind == "execute":
            result, error = self._run_stmt(request["stmt"])
            if error:
                return {"type": "error", "error": error}
            return {"type": "ok", "response": {"type": "execute", "result": result}}
        if kind == "batch":
            steps = request["batch"]["steps"]
            results, errors = [None] * len(steps), [None] * len(steps)
            for i, step in enumerate(steps):
                cond = step.get("condition")
                if cond is not None and not self._cond_holds(cond, results, errors):
                    continue
                results[i], errors[i] = self._run_stmt(step["stmt"])
            return {
                "type": "ok",
                "response": {"type": "batch", "result": {"step_results": results, "step_errors": errors}},
            }
        return {"type": "error", "error": {"message": f"unknown request {kind!r}", "code": "BAD_REQUEST"}}

    def _handler_class(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body, content_type="application/json"):
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fake.authorizations.append(self.headers.get("Authorization"))
                self._send(404, json.dumps({"error": "Not found"}))

            def do_POST(self):
                fake.authorizations.append(self.headers.get("Authorization"))
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length)
                if fake.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", fake.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if fake.reply_html:
                    self._send(200, "<html><body>not turso</body></html>", "text/html")
                    return
                if self.headers.get("Authorization") != f"Bearer {fake.token}":
                    self._send(401, json.dumps({"error": "Unauthorized"}))
                    return
                if self.path != "/v2/pipeline":
                    self._send(404, json.dumps({"error": "Not found"}))
                    return
                body = json.loads(raw)
                with fake._lock:
                    fake.requests.append(body)
                    # Each Turso pipeline is a fresh stream, so foreign keys start off (SQLite's default).
                    fake._conn.execute("PRAGMA foreign_keys = OFF")
                    results = [fake._run_request(r) for r in body.get("requests", [])]
                self._send(200, json.dumps({"baton": None, "base_url": None, "results": results}))

        return Handler


@pytest.fixture
def fake_turso():
    """Factory: `url, server = fake_turso(token)` starts a fake Turso; all are shut down afterwards."""
    servers = []

    def start(token="fake-turso-token"):
        server = FakeTursoServer(token)
        servers.append(server)
        return server.url, server

    yield start
    for server in servers:
        server.close()
