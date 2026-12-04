from __future__ import annotations

"""Conversational AI & Chat Service for MD Studio.

Orchestrates multi-turn chat sessions, evidence retrieval, context assembly,
citation validation, and configurable execution providers (Extractive, Local LLM, Enterprise).
"""

import copy
from dataclasses import dataclass
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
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

logger = logging.getLogger("md-studio.chat")

STUDIO_PII_PATTERNS = [
    {
        "name": "INDIAN_PAN",
        "regex": r"(?<![A-Z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Z0-9])",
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
        "name": "BEARER_TOKEN",
        "regex": r"(?i)\bBearer\s+[A-Za-z0-9._-]{12,}",
        "replacement": "Bearer [REDACTED_TOKEN]",
    },
    {
        "name": "PASSWORD_ASSIGN",
        "regex": r"(?i)\b(?:password|passwd|secret|api_key|token)\s*[:=]\s*[\'\"]?[^\s\'\",;]{4,}[\'\"]?",
        "replacement": "secret=[REDACTED_PASSWORD]",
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


def _redact_structure(value: Any, redact_fn: Callable[[str], str]) -> Any:
    """Recursively redacts sensitive strings inside dictionaries and sequences."""
    if isinstance(value, str):
        return redact_fn(value)
    if isinstance(value, list):
        return [_redact_structure(v, redact_fn) for v in value]
    if isinstance(value, tuple):
        return tuple(_redact_structure(v, redact_fn) for v in value)
    if isinstance(value, dict):
        return {k: _redact_structure(v, redact_fn) for k, v in value.items()}
    return value


class RedactingContextManager(ContextManager):
    """Wraps ContextManager to redact retrieved context, chunk metadata, and citations."""

    def __init__(self, redactor: SecurityRedactor, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.redactor = redactor

    def _redact_str(self, text: str) -> str:
        return self.redactor.redact(text).sanitized_content if text else ""

    def sanitize_assembled_context(self, assembled: AssembledContext) -> AssembledContext:
        if assembled.context_text:
            assembled.context_text = self._redact_str(assembled.context_text)

        for chk in assembled.included_chunks:
            if isinstance(chk, dict):
                for key in ("content", "text", "sanitized_content", "document_title", "section_title", "source_path"):
                    if isinstance(chk.get(key), str):
                        chk[key] = self._redact_str(chk[key])
                if isinstance(chk.get("metadata"), dict):
                    chk["metadata"] = _redact_structure(chk["metadata"], self._redact_str)
            else:
                if hasattr(chk, "sanitized_content") and isinstance(chk.sanitized_content, str):
                    chk.sanitized_content = self._redact_str(chk.sanitized_content)
                for attr in ("document_title", "section_title"):
                    val = getattr(chk, attr, None)
                    if isinstance(val, str):
                        setattr(chk, attr, self._redact_str(val))
                if hasattr(chk, "metadata") and isinstance(chk.metadata, dict):
                    chk.metadata = _redact_structure(chk.metadata, self._redact_str)

        for c in assembled.citations:
            if getattr(c, "preview_text", None):
                c.preview_text = self._redact_str(c.preview_text)
            if getattr(c, "source_uri", None):
                c.source_uri = self._redact_str(c.source_uri)
            if getattr(c, "source_path", None):
                c.source_path = self._redact_str(c.source_path)

        return assembled

    def assemble_context(
        self,
        retrieved_items: List[Any],
        tenant_id: str,
        **kwargs: Any,
    ) -> AssembledContext:
        assembled = super().assemble_context(retrieved_items=retrieved_items, tenant_id=tenant_id, **kwargs)
        return self.sanitize_assembled_context(assembled)


class RedactingChatProviderWrapper:
    """Enforces PII/credential redaction immediately at any chat provider boundary."""

    def __init__(
        self,
        inner_provider: Any,
        context_manager: RedactingContextManager,
        redact_fn: Callable[[str], str],
    ) -> None:
        self.inner_provider = inner_provider
        self.context_manager = context_manager
        self.redact_fn = redact_fn

    def generate_response(
        self,
        query: str,
        context: AssembledContext,
        history: List[ChatMessage],
        system_instructions: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Dict[str, int]]:
        safe_query = self.redact_fn(query) if isinstance(query, str) else query
        safe_sys = self.redact_fn(system_instructions) if isinstance(system_instructions, str) else system_instructions
        safe_params = _redact_structure(params, self.redact_fn) if params else params

        safe_context = copy.deepcopy(context) if context is not None else context
        if safe_context is not None:
            self.context_manager.sanitize_assembled_context(safe_context)

        safe_history: List[ChatMessage] = []
        for msg in history or []:
            msg_copy = copy.deepcopy(msg)
            if getattr(msg_copy, "content", None):
                msg_copy.content = self.redact_fn(msg_copy.content)
            if getattr(msg_copy, "metadata", None):
                msg_copy.metadata = _redact_structure(msg_copy.metadata, self.redact_fn)
            for cit in getattr(msg_copy, "citations", []) or []:
                if getattr(cit, "preview_text", None):
                    cit.preview_text = self.redact_fn(cit.preview_text)
            safe_history.append(msg_copy)

        try:
            answer, usage = self.inner_provider.generate_response(
                query=safe_query,
                context=safe_context,
                history=safe_history,
                system_instructions=safe_sys,
                params=safe_params,
            )
            return self.redact_fn(answer) if isinstance(answer, str) else answer, usage
        except LocalLLMUnavailableError as e:
            safe_msg = self.redact_fn(str(e))
            logger.warning("Local LLM provider error (redacted): %s", safe_msg)
            raise LocalLLMUnavailableError(safe_msg) from None
        except EnterpriseProviderError as e:
            safe_msg = self.redact_fn(str(e))
            logger.warning("Enterprise LLM provider error (redacted): %s", safe_msg)
            raise EnterpriseProviderError(safe_msg) from None
        except Exception as e:
            safe_msg = self.redact_fn(str(e))
            logger.error("Chat provider unexpected failure (redacted): %s", safe_msg)
            raise RuntimeError(safe_msg) from None


class PersistentChatSessionStore(FileSessionStore):
    """File-backed session store guaranteeing conversation history survives application restarts."""

    @staticmethod
    def _deserialize_session(data: Dict[str, Any]) -> ChatSession:
        # Strip serialized read-only 'link' field from Citation dicts before ChatMessage.from_dict
        for msg in data.get("messages", []):
            for cit in msg.get("citations", []):
                if isinstance(cit, dict):
                    cit.pop("link", None)
        return ChatSession.from_dict(data)

    def get_session(self, session_id: str, tenant_id: str) -> Optional[ChatSession]:
        sess = super().get_session(session_id, tenant_id)
        if sess is not None:
            return sess
        # Retry deserialization stripping derived citation fields if Cit(**c) rejected 'link'
        import json as _json
        with self._lock:
            file_path = self._tenant_dir(tenant_id) / f"{session_id}.json"
            if not file_path.exists():
                return None
            try:
                data = _json.loads(file_path.read_text(encoding="utf-8"))
                return self._deserialize_session(data)
            except Exception as e:
                logger.warning("Failed to deserialize chat session '%s': %s", session_id, e)
                return None

    def list_sessions(self, tenant_id: str, user_id: Optional[str] = None) -> List[ChatSession]:
        import json as _json
        with self._lock:
            tdir = self._tenant_dir(tenant_id)
            sessions: List[ChatSession] = []
            for f in tdir.glob("*.json"):
                try:
                    data = _json.loads(f.read_text(encoding="utf-8"))
                    sess = self._deserialize_session(data)
                    if user_id is None or sess.user_id == user_id:
                        sessions.append(sess)
                except Exception:
                    continue
            sessions.sort(key=lambda s: -s.updated_at)
            return sessions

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

    def __init__(
        self,
        local_llm_provider: Optional[Any] = None,
        enterprise_provider: Optional[Any] = None,
        extractive_provider: Optional[Any] = None,
    ) -> None:
        self.session_store = PersistentChatSessionStore(base_dir=STORAGE_DIR / "sessions")
        self.redactor = create_studio_security_redactor()
        self.context_manager = RedactingContextManager(redactor=self.redactor)
        self.extractive_provider = extractive_provider or ExtractiveChatProvider()
        self.local_llm_provider = local_llm_provider
        self.enterprise_provider = enterprise_provider
        if self.local_llm_provider is None and os.environ.get("STUDIO_LOCAL_LLM_URL"):
            self.local_llm_provider = LocalLLMChatProvider(base_url=os.environ["STUDIO_LOCAL_LLM_URL"])
        if self.enterprise_provider is None and os.environ.get("STUDIO_ENTERPRISE_LLM_URL"):
            self.enterprise_provider = EnterpriseChatProvider(api_base_url=os.environ["STUDIO_ENTERPRISE_LLM_URL"])
        self._managers: Dict[str, ChatManager] = {}

    def redact_text(self, text: str) -> str:
        """Sanitizes text removing PAN, Aadhaar, phone, emails, credentials, and API keys."""
        if not text:
            return ""
        return self.redactor.redact(text).sanitized_content

    def _wrap_provider(self, provider: Optional[Any]) -> Optional[RedactingChatProviderWrapper]:
        if provider is None:
            return None
        if isinstance(provider, RedactingChatProviderWrapper):
            return provider
        return RedactingChatProviderWrapper(
            inner_provider=provider,
            context_manager=self.context_manager,
            redact_fn=self.redact_text,
        )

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
            extractive_provider=self._wrap_provider(self.extractive_provider),
            local_llm_provider=self._wrap_provider(self.local_llm_provider),
            enterprise_provider=self._wrap_provider(self.enterprise_provider),
        )

    def _sanitize_persisted_session(
        self,
        session_id: str,
        tenant_id: str,
        enriched_resp: Optional[ChatResponse] = None,
    ) -> None:
        """Syncs enriched citations and redacts stored session messages on disk."""
        try:
            sess = self.session_store.get_session(session_id, tenant_id)
            if not sess:
                return
            changed = False
            if enriched_resp is not None and sess.messages:
                for msg in reversed(sess.messages):
                    if getattr(msg, "turn_id", None) == enriched_resp.turn_id and msg.role == MessageRole.ASSISTANT:
                        if enriched_resp.answer:
                            msg.content = enriched_resp.answer
                        msg.citations = list(enriched_resp.citations)
                        msg.evidence_references = [c.format_link() for c in enriched_resp.citations]
                        changed = True
                        break
            for msg in sess.messages:
                if getattr(msg, "content", None):
                    redacted = self.redact_text(msg.content)
                    if redacted != msg.content:
                        msg.content = redacted
                        changed = True
                for cit in getattr(msg, "citations", []) or []:
                    if getattr(cit, "preview_text", None):
                        redacted_prev = self.redact_text(cit.preview_text)
                        if redacted_prev != cit.preview_text:
                            cit.preview_text = redacted_prev
                            changed = True
                    if getattr(cit, "custom_metadata", None):
                        redacted_meta = _redact_structure(cit.custom_metadata, self.redact_text)
                        if redacted_meta != cit.custom_metadata:
                            cit.custom_metadata = redacted_meta
                            changed = True
            if changed:
                self.session_store.update_session(sess)
        except Exception as e:
            logger.warning("Failed to sanitize persisted session '%s': %s", session_id, self.redact_text(str(e)))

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

            # Redact generated response answer, query echo, warnings, and errors
            if resp.answer:
                if getattr(resp, "citations", None):
                    resp.answer = re.sub(
                        r"\n+#{1,4}\s*References\b[\s\S]*$",
                        "",
                        resp.answer,
                        flags=re.IGNORECASE,
                    ).rstrip()
                resp.answer = self.redact_text(resp.answer)
            if getattr(resp, "query", None):
                resp.query = self.redact_text(resp.query)
            if getattr(resp, "warnings", None):
                resp.warnings = [self.redact_text(w) for w in resp.warnings]
            if getattr(resp, "errors", None):
                resp.errors = [self.redact_text(err) for err in resp.errors]

            # Enrich citations with filename, location_type, exact page/slide/sheet/section, image refs, and metadata
            for c in resp.citations:
                if getattr(c, "preview_text", None):
                    c.preview_text = self.redact_text(c.preview_text)
                resolved = document_service.resolve_chunk_citation_context(
                    document_id=c.document_id,
                    chunk_id=c.chunk_id,
                    tenant_id=tenant_id,
                    preview_text=c.preview_text or "",
                )
                if resolved:
                    doc_info = resolved["document"]
                    loc_info = resolved["location"]
                    chk_info = resolved["chunk"]
                    c.source_uri = self.redact_text(doc_info["filename"])
                    c.source_path = self.redact_text(f"/uploads/{doc_info['filename']}")
                    c.location_type = loc_info["location_type"]
                    if c.page is None and loc_info.get("page") is not None:
                        c.page = loc_info["page"]
                    if c.slide is None and loc_info.get("slide") is not None:
                        c.slide = loc_info["slide"]
                    if c.section is None and loc_info.get("section"):
                        c.section = self.redact_text(str(loc_info["section"]))
                    if c.line_start is None and loc_info.get("line_start") is not None:
                        c.line_start = loc_info["line_start"]
                    if c.line_end is None and loc_info.get("line_end") is not None:
                        c.line_end = loc_info["line_end"]
                    if not getattr(c, "semantic_key", "") and chk_info.get("semantic_key"):
                        c.semantic_key = str(chk_info["semantic_key"])

                    meta_payload = dict(getattr(c, "custom_metadata", {}) or {})
                    meta_payload.update(resolved["metadata"])
                    meta_payload["images"] = resolved["images"]
                    meta_payload["ocr_text"] = resolved["ocr_text"]
                    meta_payload["chunk_content"] = chk_info.get("full_content", "")
                    meta_payload["file_size_bytes"] = doc_info.get("file_size_bytes")
                    meta_payload["token_count"] = chk_info.get("token_count", 0)
                    c.custom_metadata = _redact_structure(meta_payload, self.redact_text)

            # Guarantee persisted session messages on disk retain enriched metadata with redacted strings
            self._sanitize_persisted_session(resp.session_id, tenant_id, enriched_resp=resp)

            return resp
        except LocalLLMUnavailableError as e:
            safe_detail = self.redact_text(str(e))
            logger.warning("Local LLM unavailable for tenant '%s': %s", tenant_id, safe_detail)
            raise HTTPException(
                status_code=503,
                detail=f"Local LLM service unavailable: {safe_detail}",
            )
        except EnterpriseProviderError as e:
            safe_detail = self.redact_text(str(e))
            logger.warning("Enterprise cloud provider failure for tenant '%s': %s", tenant_id, safe_detail)
            raise HTTPException(
                status_code=502,
                detail=f"Enterprise cloud provider error: {safe_detail}",
            )
        except Exception as e:
            safe_detail = self.redact_text(str(e))
            logger.error("Chat execution error for tenant '%s': %s", tenant_id, safe_detail)
            raise HTTPException(
                status_code=500,
                detail=f"Chat execution error: {safe_detail}",
            )


# Global singleton instance
chat_service = ChatService()
