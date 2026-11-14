"""A fake of COROS's official MCP server (`mcp.coros.com`) over HTTP.

Shared by the spike tests and the backend tests. It answers the OAuth + PKCE
sign-in, `initialize`, `tools/list` and `tools/call`. By default a tool replies
with the plain text `data for <tool>`; pass `reply_text` to reply with anything
else (e.g. JSON), and `error_tools` to mark a tool's reply as `isError`.
"""

import json
from email.message import Message

ISSUER = "https://mcpus.coros.com"

TOOLS = [
    {
        "name": "queryMenstruationCycles",
        "description": "Menstrual cycles and predictions",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True},
    },
    {
        "name": "querySleepHrv",
        "description": "Nightly sleep HRV",
        "inputSchema": {
            "type": "object",
            "properties": {"startDate": {"type": "string"}, "endDate": {"type": "string"}, "days": {"type": "integer"}},
        },
        "outputSchema": {"type": "object"},
    },
]


def headers(**values):
    message = Message()
    for key, value in values.items():
        message[key.replace("_", "-")] = value
    return message


class FakeHttp:
    def __init__(self, fail_at=None, reply_text=None, error_tools=(), tools=None):
        self.calls = []
        self.fail_at = fail_at
        self.reply_text = reply_text or (lambda name: f"data for {name}")
        self.error_tools = set(error_tools)
        self.tools = TOOLS if tools is None else tools

    def request(self, method, url, *, form=None, body=None, headers=None):
        self.calls.append((method, url, form, body, headers))
        path = url.split("?")[0]
        if self.fail_at and self.fail_at in path:
            return 401, _h(), "secret server text: Sunday Long Run"
        if path.endswith("/.well-known/openid-configuration"):
            return 200, _h(), json.dumps({"issuer": ISSUER})
        if path.endswith("/connect/register"):
            return 201, _h(), json.dumps({"client_id": "client-1"})
        if path.endswith("/oauth2/authorize"):
            state = url.split("state=")[1].split("&")[0]
            self.state = state
            return 302, _h(Location=f"https://accounts.coros.com/login?client_id=c&state={state}"), ""
        if path == "https://accounts.coros.com/login":
            return 302, _h(Location=f"{ISSUER}/callback-1"), ""
        if path.endswith("/callback-1"):
            return 302, _h(Location=f"{ISSUER}/resume-1"), ""
        if path.endswith("/resume-1"):
            return 302, _h(Location=f"http://127.0.0.1:43123/callback?code=abc&state={self.state}"), ""
        if path.endswith("/oauth2/token"):
            if form["grant_type"] == "authorization_code":
                return 200, _h(), json.dumps(
                    {"access_token": "AT-1", "refresh_token": "RT-1", "expires_in": 3600, "token_type": "Bearer"}
                )
            return 200, _h(), json.dumps(
                {"access_token": "AT-2", "refresh_token": "RT-2", "expires_in": 3600, "refresh_expires_in": 2592000}
            )
        if path.endswith("/mcp"):
            if body["method"] == "initialize":
                return 200, _h(Content_Type="application/json"), json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": {}})
            if body["method"] == "tools/list":
                reply = {"jsonrpc": "2.0", "id": body["id"], "result": {"tools": self.tools}}
                return 200, _h(Content_Type="application/json"), json.dumps(reply)
            name = body["params"]["name"]
            result = {"content": [{"type": "text", "text": self.reply_text(name)}]}
            if name in self.error_tools:
                result["isError"] = True
            reply = {"jsonrpc": "2.0", "id": body["id"], "result": result}
            return 200, _h(Content_Type="text/event-stream"), "event: message\ndata: " + json.dumps(reply) + "\n\n"
        raise AssertionError(f"unexpected call {method} {url}")


_h = headers
