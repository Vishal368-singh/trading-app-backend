"""Admin guard. Send the header  X-Admin-Key: <RA_ADMIN_API_KEY>.

Optional header X-Admin-Name is stored as the reviewer on approvals.
Replace this with your real role check once the auth module has admin roles.
"""
import secrets

from fastapi import Header, HTTPException

from app.modules.ra.engine.config import get_engine_settings


async def require_admin(
    x_admin_key: str | None = Header(default=None),
    x_admin_name: str | None = Header(default=None),
) -> str:
    key = get_engine_settings().admin_api_key
    if not key:
        # fail closed: never leave admin endpoints open
        raise HTTPException(503, "Admin access is not configured. Set RA_ADMIN_API_KEY.")
    if not x_admin_key or not secrets.compare_digest(x_admin_key, key):
        raise HTTPException(401, "Invalid admin key.")
    return (x_admin_name or "admin")[:100]
