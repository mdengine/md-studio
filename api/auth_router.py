from __future__ import annotations

"""Authentication and Tenant Switching API Router."""

from typing import Any, Dict, List
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import UserContext, get_current_user, switch_user_tenant, token_manager
from config import AVAILABLE_TENANTS, DEFAULT_TOKEN_TTL_SECONDS


router = APIRouter(prefix="/api/auth", tags=["auth"])


class TenantSwitchRequest(BaseModel):
    tenant_id: str


class TokenGenerateRequest(BaseModel):
    user_id: str
    tenant_id: str
    role: str = "analyst"
    ttl_seconds: int = DEFAULT_TOKEN_TTL_SECONDS


class TokenActionRequest(BaseModel):
    token: str


@router.get("/me")
def get_user_session(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Returns current authenticated user session and tenant."""
    return {
        "user_id": user.user_id,
        "username": user.username,
        "tenant_id": user.tenant_id,
        "role": user.role,
        "available_tenants": [
            t for t in AVAILABLE_TENANTS if t["tenant_id"] in user.allowed_tenants
        ],
    }


@router.post("/switch-tenant")
def switch_tenant(
    req: TenantSwitchRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Switches the active session tenant server-side with strict membership verification."""
    new_user = switch_user_tenant(req.tenant_id)
    return {
        "message": f"Successfully switched to tenant '{req.tenant_id}'.",
        "current_tenant": new_user.tenant_id,
        "role": new_user.role,
    }


@router.post("/token/generate")
def generate_token(
    req: TokenGenerateRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Generates an authenticated scoped Bearer token (Admin only)."""
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admin role can issue tokens.")

    token = token_manager.create_token(
        user_id=req.user_id,
        tenant_id=req.tenant_id,
        role=req.role,
        ttl_seconds=req.ttl_seconds,
    )
    return {
        "message": "Token generated successfully.",
        "token": token,
        "user_id": req.user_id,
        "tenant_id": req.tenant_id,
        "role": req.role,
        "ttl_seconds": req.ttl_seconds,
    }


@router.post("/token/revoke")
def revoke_token(
    req: TokenActionRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Revokes an active Bearer token immediately."""
    revoked = token_manager.revoke_token(req.token)
    if not revoked:
        raise HTTPException(status_code=404, detail="Token not found or already revoked.")
    return {"message": "Token revoked successfully."}


@router.post("/token/rotate")
def rotate_token(
    req: TokenActionRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Rotates an active Bearer token, invalidating the old token and returning a fresh one."""
    ok, new_token = token_manager.rotate_token(req.token)
    if not ok or not new_token:
        raise HTTPException(status_code=400, detail="Cannot rotate invalid, expired, or revoked token.")
    return {
        "message": "Token rotated successfully.",
        "new_token": new_token,
    }
