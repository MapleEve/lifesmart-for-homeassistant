"""Shared primitive device payload builder for LifeSmart test factories."""

from typing import Any, Dict

from ..helpers import get_hub_id


def _device(me: str, devtype: str, name: str, data: Dict[str, Any]) -> Dict[str, Any]:
    """Create a deterministic Gen2 test device payload."""
    return {
        "agt": get_hub_id(0),
        "me": me,
        "devtype": devtype,
        "name": name,
        "data": data,
        "stat": 1,
        "ver": "0.0.0.7",
    }
