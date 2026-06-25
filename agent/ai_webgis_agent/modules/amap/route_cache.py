"""Route cache for storing large polyline data."""

import time
import uuid
from typing import Optional

# Simple in-memory cache with TTL
# Key: route_id, Value: {data, created_at}
_route_cache: dict[str, dict] = {}

# Cache TTL in seconds (10 minutes)
CACHE_TTL = 600


def store_route(data: dict) -> str:
    """Store route data and return route_id."""
    route_id = f"route-{uuid.uuid4().hex[:12]}"
    _route_cache[route_id] = {
        "data": data,
        "created_at": time.time(),
    }
    return route_id


def get_route(route_id: str) -> Optional[dict]:
    """Get route data by route_id."""
    entry = _route_cache.get(route_id)
    if not entry:
        return None

    # Check TTL
    if time.time() - entry["created_at"] > CACHE_TTL:
        del _route_cache[route_id]
        return None

    return entry["data"]


def cleanup_expired():
    """Remove expired entries."""
    now = time.time()
    expired = [
        k for k, v in _route_cache.items()
        if now - v["created_at"] > CACHE_TTL
    ]
    for k in expired:
        del _route_cache[k]