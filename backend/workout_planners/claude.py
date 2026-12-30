"""Claude as the coach's provider: sends one neutral request (`backend/coach_calls.py`) to the Messages API.

Only the Claude-specific settings live here: adaptive thinking, effort, the JSON-schema reply format, and the
server-side refusal fallback with its beta header. The `anthropic` SDK is imported lazily (only in `make_client`), so
the request shape and reply handling can be tested without it.
"""

from backend.coach_calls import CLIENT_TIMEOUT_S

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def make_client(api_key: str):
    """Build an Anthropic client from the CLAUDE_API_KEY value. Never reads ANTHROPIC_API_KEY.

    SDK retries are off: `coach_calls` owns the only retry (bad replies), and the SDK's would repeat a timed-out call.
    So an Anthropic 429, 5xx or connection error now fails that call: the night still syncs the unchanged week and
    the alarm emails.
    """
    import anthropic

    return anthropic.Anthropic(api_key=api_key, timeout=CLIENT_TIMEOUT_S, max_retries=0)


class ClaudeProvider:
    def __init__(self, client, model: str, effort: str = "medium"):
        self.client = client
        self.model = model
        self.effort = effort

    def claude_request(self, request: dict) -> dict:
        """The Messages API arguments for a neutral request; `timeout` only when it has one (else the client's)."""
        sent = {
            "model": self.model,
            "max_tokens": request["max_tokens"],
            "system": request["system"],
            "messages": request["messages"],
            "thinking": {"type": "adaptive"},
            "output_config": {
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": request["schema"]},
            },
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }
        if "timeout" in request:
            sent["timeout"] = request["timeout"]
        return sent

    def send(self, request: dict):
        """Send the request. Returns (status, text, usage, error_type); status is None when text is ready."""
        try:
            response = self.client.beta.messages.create(**self.claude_request(request))
        except Exception as error:
            return "api_error", None, {}, type(error).__name__

        usage = _usage(response)
        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason in ("refusal", "max_tokens"):
            return stop_reason, None, usage, stop_reason

        text = "".join(
            getattr(block, "text", "") for block in getattr(response, "content", None) or []
            if getattr(block, "type", None) == "text"
        )
        return None, text, usage, None


def make_provider(model: str, api_key: str | None, client=None) -> ClaudeProvider:
    """`workout_planners.load_provider`'s hook: `client`, else a real one for `api_key`."""
    return ClaudeProvider(client if client is not None else make_client(api_key), model)


def _usage(response) -> dict:
    usage = getattr(response, "usage", None)
    return {
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
    }
