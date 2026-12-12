"""Fingerprints of what Cadence sent to a device, so a later run can tell whether it changed."""

import hashlib
import json


def plan_hash(plan_json: str) -> str:
    """A workout's fingerprint: the same content gives the same hash, whatever the key order or spacing."""
    canonical = json.dumps(json.loads(plan_json), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
