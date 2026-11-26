from __future__ import annotations

"""Conversational AI & Chat Service for MD Studio.

Orchestrates multi-turn chat sessions, evidence retrieval, context assembly,
citation validation, and configurable execution providers (Extractive, Local LLM, Enterprise).
"""

from dataclasses import dataclass
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from fastapi import HTTPException

from md_generator.chat import (
    ChatMessage,
    ChatResponse,
    ChatSession,
    ChatTurnRequest,
    ExecutionMode,
    MessageRole,
    ChatManager,
    FileSessionStore,
    InMemorySessionStore,
    ExtractiveChatProvider,
    LocalLLMChatProvider,
    EnterpriseChatProvider,
    LocalLLMUnavailableError,
    EnterpriseProviderError,
)
from md_generator.context import ContextManager, AssembledContext
from md_generator.retrieval import EnterpriseHybridRetriever
from md_generator.security.policy import SecurityPolicy
from md_generator.security.redactor import SecurityRedactor
from services.document_service import document_service
from config import STORAGE_DIR
import uuid

STUDIO_PII_PATTERNS = [
    {
        "name": "INDIAN_PAN",
        "regex": r"\b[A-Z]{5}[0-9]{4}[A-Z]\b",
        "replacement": "[REDACTED_PAN]",
    },
    {
        "name": "AADHAAR_NUMBER",
        "regex": r"\b\d{4}\s\d{4}\s\d{4}\b",
        "replacement": "[REDACTED_AADHAAR]",
    },
    {
        "name": "PHONE_NUMBER",
        "regex": r"(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b",
        "replacement": "[MASKED_PHONE]",
    },
    {
        "name": "JWT_TOKEN",
        "regex": r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b",
        "replacement": "[REDACTED_JWT]",
    },
    {
        "name": "GENERIC_API_KEY",
        "regex": r"\b(?:sk-[A-Za-z0-9_-]{16,}|key-[A-Za-z0-9_-]{16,})\b",
        "replacement": "[REDACTED_API_KEY]",
    },
    {
        "name": "PASSWORD_ASSIGN",
        "regex": r"(?i)\b(?:password|passwd|secret)\s*[:=]\s*[\'\"][^\'\"]+[\'\"]",
        "replacement": "password=[REDACTED_PASSWORD]",
    },
]


def create_studio_security_redactor() -> SecurityRedactor:
    policy = SecurityPolicy(
        enable_secret_redaction=True,
        enable_credential_masking=True,
        enable_pii_masking=True,
        mask_financial_data=True,
        custom_patterns=STUDIO_PII_PATTERNS,
    )
    return SecurityRedactor(policy=policy)


class RedactingContextManager(ContextManager):
    """Wraps ContextManager to ensure zero PII or credentials reach LLM providers."""

    def __init__(self, redactor: SecurityRedactor, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.redactor = redactor

    def assemble_context(
        self,
        retrieved_items: List[Any],
        tenant_id: str,
        **kwargs: Any,
    ) -> AssembledContext:
        assembled = super().assemble_context(retrieved_items=retrieved_items, tenant_id=tenant_id, **kwargs)
        # 1. Sanitize the synthesized context text before submission to LLMs
        if assembled.context_text:
            assembled.context_text = self.redactor.redact(assembled.context_text).sanitized_content

        # 2. Sanitize included chunk contents
        for chk in assembled.included_chunks:
            if hasattr(chk, "sanitized_content") and isinstance(chk.sanitized_content, str):
                chk.sanitized_content = self.redactor.redact(chk.sanitized_content).sanitized_content

        # 3. Sanitize citations
        for c in assembled.citations:
            if getattr(c, "preview_text", None):
                c.preview_text = self.redactor.redact(c.preview_text).sanitized_content

        return assembled


class PersistentChatSessionStore(FileSessionStore):
    """File-backed session store guaranteeing conversation history survives application restarts."""

    def create_or_get_session(
        self,
        conversation_id: Optional[str],
        session_id: Optional[str],
        tenant_id: str,
        user_id: str = "default_user",
    ) -> ChatSession:
        if session_id:
            existing = self.get_session(session_id, tenant_id)
            if existing:
                return existing
        new_sess_id = session_id or f"sess_{uuid.uuid4().hex[:16]}"
        new_conv_id = conversation_id or f"conv_{uuid.uuid4().hex[:16]}"
        sess = ChatSession(
            session_id=new_sess_id,
            conversation_id=new_conv_id,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        return self.create_session(sess)


class ChatService:
    """Manages conversational chat sessions and turn interactions."""

    def __init__(self) -> None:
        self.session_store = PersistentChatSessionStore(base_dir=STORAGE_DIR / "sessions")
        self.redactor = create_studio_security_redactor()
        self.context_manager = RedactingContextManager(redactor=self.redactor)
        self._managers: Dict[str, ChatManager] = {}

    def redact_text(self, text: str) -> str:
        """Sanitizes text removing PAN, Aadhaar, phone, emails, credentials, and API keys."""
        if not text:
            return ""
        return self.redactor.redact(text).sanitized_content

    def _get_chat_manager(self, tenant_id: str) -> ChatManager:
        document_service._ensure_tenant_resources(tenant_id)
        vstore = document_service.vector_stores.get(tenant_id)
        bm25 = document_service.bm25_indices.get(tenant_id)
        retriever: Optional[EnterpriseHybridRetriever] = None
        if vstore is not None and bm25 is not None:
            retriever = EnterpriseHybridRetriever(
                vector_store=vstore,
                embedding_provider=document_service.embedding_provider,
                tenant_id=tenant_id,
                bm25_index=bm25,
                top_k=8,
            )

        return ChatManager(
            session_store=self.session_store,
            context_manager=self.context_manager,
            retriever=retriever,
        )

    def create_or_get_session(
        self,
        conversation_id: Optional[str],
        session_id: Optional[str],
        tenant_id: str,
        user_id: str = "default_user",
    ) -> ChatSession:
        return self.session_store.create_or_get_session(
            conversation_id=conversation_id,
            session_id=session_id,
            tenant_id=tenant_id,
            user_id=user_id,
        )

    def list_sessions(self, tenant_id: str) -> List[ChatSession]:
        return self.session_store.list_sessions(tenant_id=tenant_id)

    def delete_session(self, session_id: str, tenant_id: str) -> bool:
        return self.session_store.delete_session(session_id=session_id, tenant_id=tenant_id)

    def execute_turn(
        self,
        query: str,
        tenant_id: str,
        session_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        document_id: Optional[str] = None,
        mode: str = "EXTRACTIVE",
        user_id: str = "default_user",
    ) -> ChatResponse:
        """Executes a multi-turn query with explicit provider error handling."""
        exec_mode = ExecutionMode.EXTRACTIVE
        if mode.upper() == "LOCAL_LLM":
            exec_mode = ExecutionMode.LOCAL_LLM
        elif mode.upper() == "ENTERPRISE":
            exec_mode = ExecutionMode.ENTERPRISE

        mgr = self._get_chat_manager(tenant_id)
        doc_ids = {document_id} if document_id and document_id.strip() else None
        request = ChatTurnRequest(
            query=query,
            session_id=session_id,
            conversation_id=conversation_id,
            tenant_id=tenant_id,
            user_id=user_id,
            mode=exec_mode,
            document_ids=doc_ids,
            top_k=8,
        )

        start_time = time.perf_counter()
        try:
            resp = mgr.chat(request)
            # Attach measured latency dynamically
            resp.latency_ms = (time.perf_counter() - start_time) * 1000.0

            # Redact generated response answer to guarantee zero residual secret leakage
            if resp.answer:
                resp.answer = self.redact_text(resp.answer)

            # Enrich citations with human-readable filename, location type, and slide number
            for c in resp.citations:
                if getattr(c, "preview_text", None):
                    c.preview_text = self.redact_text(c.preview_text)
                doc = document_service.get_document(c.document_id, tenant_id)
                if doc:
                    c.source_uri = doc.filename
                    c.source_path = f"/uploads/{doc.filename}"
                    if doc.filename.endswith((".pptx", ".ppt")):
                        c.location_type = "pptx"
                    if c.slide is None:
                        if c.chunk_id:
                            chunks = document_service.get_chunks(c.document_id, tenant_id)
                            for chk in chunks:
                                if chk.chunk_id == c.chunk_id:
                                    loc = getattr(getattr(chk, "lineage", None), "location", None) or getattr(chk, "location", None)
                                    if loc and getattr(loc, "slide", None):
                                        c.slide = loc.slide
                                    break
                        if c.slide is None and c.preview_text:
                            m_slide = re.search(r"##\s*Slide\s*(\d+)", c.preview_text)
                            if m_slide:
                                c.slide = int(m_slide.group(1))

            return resp
        except LocalLLMUnavailableError as e:
            raise HTTPException(
                status_code=503,
                detail=f"Local LLM service unavailable: {str(e)}",
            )
        except EnterpriseProviderError as e:
            raise HTTPException(
                status_code=502,
                detail=f"Enterprise cloud provider error: {str(e)}",
            )
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Chat execution error: {str(e)}",
            )


# Global singleton instance
chat_service = ChatService()
