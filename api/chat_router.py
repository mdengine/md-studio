from __future__ import annotations

"""Conversational AI Chat API Router."""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Body, Depends, HTTPException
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


class CreateSessionApiRequest(BaseModel):
    conversation_id: Optional[str] = None
    document_id: Optional[str] = None
    title: Optional[str] = None


class UpdateSessionApiRequest(BaseModel):
    title: Optional[str] = None
    document_id: Optional[str] = None


@router.get("/sessions")
def list_chat_sessions(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Lists all active chat sessions for the current tenant."""
    sessions = chat_service.list_sessions(user.tenant_id)
    return {
        "tenant_id": user.tenant_id,
        "total": len(sessions),
        "sessions": [chat_service.serialize_session(s, user.tenant_id) for s in sessions],
    }


@router.post("/sessions")
def create_session(
    conversation_id: Optional[str] = None,
    req: Optional[CreateSessionApiRequest] = Body(default=None),
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Creates a new conversational chat session with optional initial scope and title."""
    conv_id = (req.conversation_id if req and req.conversation_id else None) or conversation_id
    doc_id = req.document_id if req else None
    title = req.title if req else None
    sess = chat_service.create_or_get_session(
        conversation_id=conv_id,
        session_id=None,
        tenant_id=user.tenant_id,
        user_id=user.user_id,
        document_id=doc_id,
        title=title,
    )
    return {
        "message": "Chat session created.",
        "session": chat_service.serialize_session(sess, user.tenant_id),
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
        "session": chat_service.serialize_session(sess, user.tenant_id),
        "messages": [m.to_dict() for m in sess.messages],
    }


@router.patch("/sessions/{session_id}")
def update_session(
    session_id: str,
    req: UpdateSessionApiRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Updates session title (anytime) or document scope (only while unlocked)."""
    fields_set = getattr(req, "model_fields_set", set())
    update_title = "title" in fields_set
    update_scope = "document_id" in fields_set
    sess = chat_service.update_session_settings(
        session_id=session_id,
        tenant_id=user.tenant_id,
        title=req.title,
        update_title=update_title,
        document_id=req.document_id,
        update_scope=update_scope,
    )
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {
        "message": "Chat session updated.",
        "session": chat_service.serialize_session(sess, user.tenant_id),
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
    """Executes a multi-turn chat interaction with locked session scope & citation tracking."""
    if not req.query or not req.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")

    fields_set = getattr(req, "model_fields_set", set())
    scope_explicitly_provided = "document_id" in fields_set

    resp = chat_service.execute_turn(
        query=req.query,
        tenant_id=user.tenant_id,
        session_id=req.session_id,
        conversation_id=req.conversation_id,
        document_id=req.document_id,
        mode=req.mode,
        user_id=user.user_id,
        scope_explicitly_provided=scope_explicitly_provided,
    )

    sess = chat_service.session_store.get_session(resp.session_id, user.tenant_id)
    serialized_sess = chat_service.serialize_session(sess, user.tenant_id) if sess else None
    effective_doc_id = serialized_sess["scope_document_id"] if serialized_sess else req.document_id

    return {
        "session_id": resp.session_id,
        "conversation_id": resp.conversation_id,
        "document_id": effective_doc_id,
        "session": serialized_sess,
        "mode": resp.execution_mode.value if hasattr(resp.execution_mode, "value") else str(resp.execution_mode),
        "answer": resp.answer,
        "citations": [c.to_dict() for c in resp.citations],
        "latency_ms": round(getattr(resp, "latency_ms", 0.0), 2),
        "token_usage": resp.token_usage,
    }
