from __future__ import annotations

"""Conversational AI Chat API Router."""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import UserContext, get_current_user
from services.chat_service import chat_service


router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatTurnApiRequest(BaseModel):
    query: str
    session_id: Optional[str] = None
    conversation_id: Optional[str] = None
    document_id: Optional[str] = None
    mode: str = "EXTRACTIVE"  # "EXTRACTIVE", "LOCAL_LLM", "ENTERPRISE"


@router.get("/sessions")
def list_chat_sessions(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Lists all active chat sessions for the current tenant."""
    sessions = chat_service.list_sessions(user.tenant_id)
    return {
        "tenant_id": user.tenant_id,
        "total": len(sessions),
        "sessions": [s.to_dict() for s in sessions],
    }


@router.post("/sessions")
def create_session(
    conversation_id: Optional[str] = None,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Creates a new conversational chat session."""
    sess = chat_service.create_or_get_session(
        conversation_id=conversation_id,
        session_id=None,
        tenant_id=user.tenant_id,
        user_id=user.user_id,
    )
    return {
        "message": "Chat session created.",
        "session": sess.to_dict(),
    }


@router.get("/sessions/{session_id}")
def get_session_details(
    session_id: str,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Retrieves session details and turn history."""
    sess = chat_service.session_store.get_session(session_id, user.tenant_id)
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {
        "session": sess.to_dict(),
        "messages": [m.to_dict() for m in sess.messages],
    }


@router.delete("/sessions/{session_id}")
def delete_session(
    session_id: str,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Deletes a chat session."""
    deleted = chat_service.delete_session(session_id, user.tenant_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"message": f"Session '{session_id}' deleted."}


@router.post("/turn")
def execute_chat_turn(
    req: ChatTurnApiRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Executes a multi-turn chat interaction with citation tracking."""
    if not req.query or not req.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    resp = chat_service.execute_turn(
        query=req.query,
        tenant_id=user.tenant_id,
        session_id=req.session_id,
        conversation_id=req.conversation_id,
        document_id=req.document_id,
        mode=req.mode,
        user_id=user.user_id,
    )

    return {
        "session_id": resp.session_id,
        "conversation_id": resp.conversation_id,
        "document_id": req.document_id,
        "mode": resp.execution_mode.value if hasattr(resp.execution_mode, "value") else str(resp.execution_mode),
        "answer": resp.answer,
        "citations": [c.to_dict() for c in resp.citations],
        "latency_ms": round(getattr(resp, "latency_ms", 0.0), 2),
        "token_usage": resp.token_usage,
    }
