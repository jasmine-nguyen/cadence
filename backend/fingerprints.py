"""Fingerprints of what Cadence sent to a device, so a later run can tell whether it changed."""

import hashlib
import json


def content_hash(value) -> str:
    """The fingerprint of JSON-shaped data: the same content gives the same hash, whatever the key order."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()
