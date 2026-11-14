"""The connection to COROS's official MCP server (`mcp.coros.com`).

Signs in with the password OAuth + PKCE flow (the same one as COROS's own
helper, coroslab/COROS-MCP, which keeps the phone app logged in), then lists and
calls the server's tools. Sign-in happens fresh each run: tokens live only on
the session object, never on disk.

Tool replies are data, never instructions: `call_tool` only lets JSON through,
and no error message ever carries the server's text.

Run `python -m backend.coros_official_mcp` to print the tool list and the
layout (key and type names only) of the cycle and sleep replies.
"""

import base64
import hashlib
import http.cookiejar
import json
import secrets as pysecrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

COROS_MCP_GATEWAY = "https://mcp.coros.com"
COROS_MCP_SCOPES = "openid offline_access mcp.tools"
COROS_MCP_REDIRECT = "http://127.0.0.1:43123/callback"  # never opened: the code is read from the redirect
DISCOVERY_NIGHTS = 3
CYCLE_DAYS_BACK, CYCLE_DAYS_AHEAD = 30, 365  # the server's own default window
JSON_UNWRAP_ROUNDS = 3  # replies can arrive as a JSON string holding JSON


class CorosMcpError(RuntimeError):
    """Our own short message (step, HTTP status, tool name), never the server's reply text."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class McpHttp:
    """Cookie-keeping HTTP client that hands redirects back instead of following them."""

    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), _NoRedirect()
        )

    def request(self, method, url, *, form=None, body=None, headers=None):
        headers = dict(headers or {})
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            response = self.opener.open(req, timeout=20)
        except urllib.error.HTTPError as error:
            response = error
        return response.status, response.headers, response.read().decode("utf-8", "replace")


def _mcp_json(headers, raw):
    if "text/event-stream" in (headers.get("Content-Type") or ""):
        events = [line[5:].strip() for line in raw.splitlines() if line.startswith("data:")]
        raw = events[-1] if events else "{}"
    return json.loads(raw) if raw else {}


def _expect(status, wanted, step):
    if status not in wanted:
        raise CorosMcpError(f"{step}: HTTP {status}")


def _query(url):
    return {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(url).query).items()}


def _token_facts(payload):
    """Lifetimes and field names only, never token values."""
    return {
        "expires_in": payload.get("expires_in"),
        "has_refresh_token": bool(payload.get("refresh_token")),
        "fields": sorted(payload),
        **{k: payload[k] for k in payload if k.startswith("refresh") and k.endswith("expires_in")},
    }


def _authorization_code(http, issuer, email, password):
    """Register a client and log in through the COROS form. Returns (client_id, tokens)."""
    status, headers, raw = http.request("POST", f"{issuer}/connect/register", body={
        "client_name": "Cadence", "redirect_uris": [COROS_MCP_REDIRECT],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "scope": COROS_MCP_SCOPES, "token_endpoint_auth_method": "none",
    })
    _expect(status, (200, 201), "register")
    client_id = _mcp_json(headers, raw)["client_id"]

    verifier = pysecrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    state = pysecrets.token_urlsafe(24)
    authorize = f"{issuer}/oauth2/authorize?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": COROS_MCP_REDIRECT,
        "scope": COROS_MCP_SCOPES, "code_challenge": challenge, "code_challenge_method": "S256",
        "resource": f"{issuer}/mcp", "state": state,
    })
    status, headers, _ = http.request("GET", authorize)
    _expect(status, (302, 303), "authorize")
    coros_url = headers["Location"]
    q = _query(coros_url)
    status, headers, _ = http.request("POST", coros_url, form={
        "client_id": q.get("client_id", ""), "redirect_uri": q.get("redirect_uri", ""),
        "state": q.get("state", ""), "scope": q.get("scope", ""), "response_type": q.get("response_type", "code"),
        "activityType": "", "language": "zh", "country": "CN",
        "userName": email, "password": password,
        "checkStatus": "1", "getAllHistoryIn24Hours": "0",
    })
    _expect(status, (302, 303), "coros_login")
    for step in ("callback", "resume"):
        status, headers, _ = http.request("GET", headers["Location"])
        _expect(status, (302, 303), step)
    returned = _query(headers["Location"])
    if returned.get("state") != state or not returned.get("code"):
        raise CorosMcpError("state mismatch or missing code")

    status, headers, raw = http.request("POST", f"{issuer}/oauth2/token", form={
        "grant_type": "authorization_code", "client_id": client_id, "code": returned["code"],
        "redirect_uri": COROS_MCP_REDIRECT, "code_verifier": verifier,
    })
    _expect(status, (200,), "token")
    return client_id, _mcp_json(headers, raw)


class OfficialCorosSession:
    """A signed-in connection to the official server. Tokens stay in memory only."""

    def __init__(self, http, issuer, client_id, tokens):
        self.http = http
        self.issuer = issuer
        self.first_token_facts = _token_facts(tokens)
        self._client_id = client_id
        self._tokens = tokens
        self._initialized = False
        self._next_id = 1

    def __repr__(self):
        return f"OfficialCorosSession(issuer={self.issuer!r})"

    @classmethod
    def sign_in(cls, email, password, http=None):
        http = http or McpHttp()
        status, headers, raw = http.request("GET", f"{COROS_MCP_GATEWAY}/.well-known/openid-configuration")
        _expect(status, (200,), "discover")
        issuer = _mcp_json(headers, raw).get("issuer", COROS_MCP_GATEWAY).rstrip("/")
        client_id, tokens = _authorization_code(http, issuer, email, password)
        return cls(http, issuer, client_id, tokens)

    def refresh(self):
        """Swap in renewed tokens (memory only). Returns facts about them, never values."""
        status, headers, raw = self.http.request("POST", f"{self.issuer}/oauth2/token", form={
            "grant_type": "refresh_token", "client_id": self._client_id,
            "refresh_token": self._tokens["refresh_token"],
        })
        _expect(status, (200,), "refresh")
        renewed = _mcp_json(headers, raw)
        facts = {
            **_token_facts(renewed),
            "refresh_token_rotated": renewed.get("refresh_token") not in (None, self._tokens["refresh_token"]),
        }
        self._tokens = {**self._tokens, **renewed}
        self._initialized = False  # greet the server again with the new token, as the spike proved
        return facts

    def _rpc(self, method, params):
        headers = {"Authorization": f"Bearer {self._tokens['access_token']}",
                   "Accept": "application/json, text/event-stream"}
        request_id, self._next_id = self._next_id, self._next_id + 1
        status, reply_headers, raw = self.http.request(
            "POST", f"{self.issuer}/mcp", headers=headers,
            body={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        )
        _expect(status, (200,), method)
        payload = _mcp_json(reply_headers, raw)
        if "error" in payload:
            raise CorosMcpError(f"{method}: rpc error {payload['error'].get('code')}")
        return payload.get("result", {})

    def _ensure_initialized(self):
        if not self._initialized:
            self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "Cadence", "version": "0.1"}})
            self._initialized = True

    def list_tools(self):
        """Each tool's name, description and input schema only."""
        self._ensure_initialized()
        tools = self._rpc("tools/list", {}).get("tools", [])
        return [{key: tool.get(key) for key in ("name", "description", "inputSchema")} for tool in tools]

    def call_tool_raw(self, name, arguments):
        """The tool's text reply as-is: `{"is_error": bool, "text": str}`."""
        self._ensure_initialized()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        text = "\n".join(part.get("text", "") for part in result.get("content", []) if part.get("type") == "text")
        return {"is_error": bool(result.get("isError")), "text": text}

    def call_tool(self, name, arguments):
        """The tool's reply parsed as JSON. Anything else raises, so free text never travels on."""
        reply = self.call_tool_raw(name, arguments)
        if reply["is_error"]:
            raise CorosMcpError(f"{name}: tool error")
        try:
            data = json.loads(reply["text"])
        except ValueError:
            data = None
        # A quoted sentence is valid JSON too: only objects and lists count as data.
        if not isinstance(data, (dict, list)):
            raise CorosMcpError(f"{name}: reply was not JSON")
        return data


def describe_layout(value):
    """Key names and type names only, each list reduced to its first item's layout. Never values."""
    if isinstance(value, dict):
        return {key: describe_layout(item) for key, item in value.items()}
    if isinstance(value, list):
        return [describe_layout(value[0])] if value else []
    return type(value).__name__


def _decoded(text):
    """The reply decoded as JSON, opening JSON strings that hold more JSON. Text that isn't JSON stays text."""
    value = text
    for _ in range(JSON_UNWRAP_ROUNDS):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except ValueError:
            break
    return value


def sample_reads(today):
    """The cycle and sleep reads the discovery command samples: (tool, arguments)."""
    start = (today - timedelta(days=DISCOVERY_NIGHTS - 1)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")
    cycle_start = int((today - timedelta(days=CYCLE_DAYS_BACK)).strftime("%Y%m%d"))
    cycle_end = int((today + timedelta(days=CYCLE_DAYS_AHEAD)).strftime("%Y%m%d"))
    return (
        ("queryMenstruationCycles", {"startDay": cycle_start, "endDay": cycle_end}),
        ("querySleepOverview", {"startDate": start, "endDate": end}),
        ("querySleepHrv", {"startDate": start, "endDate": end, "days": DISCOVERY_NIGHTS}),
    )


def print_discovery(session, today):
    """Print tool names, their argument names and the reply layouts. No data, no tokens."""
    for tool in session.list_tools():
        arguments = sorted((tool.get("inputSchema") or {}).get("properties") or {})
        print(f"{tool['name']}({', '.join(arguments)})")
    for name, arguments in sample_reads(today):
        reply = session.call_tool_raw(name, arguments)
        if reply["is_error"]:
            print(f"{name}: tool error")
            continue
        data = _decoded(reply["text"])
        if not isinstance(data, (dict, list)):
            print(f"{name}: not data (text, {len(reply['text'])} chars)")
            continue
        print(f"{name}: JSON {json.dumps(describe_layout(data))}")


def main() -> int:
    from backend.coros_client import MELBOURNE
    from backend.secrets import get_secrets

    creds = get_secrets()
    try:
        session = OfficialCorosSession.sign_in(creds["COROS_EMAIL"], creds["COROS_PASSWORD"])
        print_discovery(session, datetime.now(MELBOURNE).date())
    except CorosMcpError as error:
        print(f"failed: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
