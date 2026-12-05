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
from md_generator.context import (
    AssembledContext,
    ContextExpander,
    ContextExpanderConfig,
    ContextManager,
    ParentExpansionMode,
)
from md_generator.retrieval import EnterpriseHybridRetriever
from md_generator.security.redactor import SecurityRedactor
from services.document_service import document_service
from services.redaction_utils import (
    STUDIO_PII_PATTERNS,
    create_studio_security_redactor,
    redact_structure as _redact_structure,
)
from config import STORAGE_DIR
import uuid

logger = logging.getLogger("md-studio.chat")


class _RedactingChunkStoreProxy:
    """Redacts every chunk retrieved dynamically from chunk_store before ContextExpander uses it."""

    def __init__(self, inner_store: Any, redact_item_fn: Callable[[Any], Any]) -> None:
        self._inner = inner_store
        self._redact_item = redact_item_fn

    def is_deleted(self, chunk_id: str) -> bool:
        if hasattr(self._inner, "is_deleted"):
            return bool(self._inner.is_deleted(chunk_id))
        return False

    def get_chunk(self, chunk_id: str) -> Any:
        item = (
            self._inner.get_chunk(chunk_id)
            if hasattr(self._inner, "get_chunk")
            else (self._inner.get(chunk_id) if isinstance(self._inner, dict) else None)
        )
        return self._redact_item(item) if item is not None else None

    def get_document_chunks(self, document_id: str) -> List[Any]:
        if hasattr(self._inner, "get_document_chunks"):
            return [self._redact_item(ch) for ch in (self._inner.get_document_chunks(document_id) or [])]
        return []


class RedactingContextManager(ContextManager):
    """Wraps ContextManager to redact retrieved and expanded context, chunk metadata, and citations."""

    def __init__(self, redactor: SecurityRedactor, **kwargs: Any) -> None:
        if "expander" not in kwargs or kwargs["expander"] is None:
            kwargs["expander"] = ContextExpander(
                config=ContextExpanderConfig(
                    expand_parent=True,
                    parent_mode=ParentExpansionMode.APPEND,
                    expand_children=True,
                    expand_prev_next=True,
                    expand_section=True,
                    expand_tables=True,
                    expand_images=True,
                    max_prev_next_per_chunk=1,
                    max_expansion_depth=1,
                    max_total_chunks=24,
                )
            )
        super().__init__(**kwargs)
        self.redactor = redactor

    def _redact_str(self, text: str) -> str:
        return self.redactor.redact(text).sanitized_content if text else ""

    def _redact_chunk_metadata_obj(self, meta_obj: Any) -> None:
        if meta_obj is None:
            return
        if isinstance(meta_obj, dict):
            return
        for attr in ("document_title", "section_title", "caption", "source_uri", "source_path", "filename"):
            val = getattr(meta_obj, attr, None)
            if isinstance(val, str) and val:
                setattr(meta_obj, attr, self._redact_str(val))
        sec_path = getattr(meta_obj, "section_path", None)
        if isinstance(sec_path, list) and sec_path:
            meta_obj.section_path = [self._redact_str(str(s)) for s in sec_path]
        ocr_meta = getattr(meta_obj, "ocr_metadata", None)
        if isinstance(ocr_meta, dict) and ocr_meta:
            meta_obj.ocr_metadata = _redact_structure(ocr_meta, self._redact_str)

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
                if hasattr(chk, "metadata"):
                    if isinstance(chk.metadata, dict):
                        chk.metadata = _redact_structure(chk.metadata, self._redact_str)
                    else:
                        self._redact_chunk_metadata_obj(chk.metadata)

        for c in assembled.citations:
            if getattr(c, "preview_text", None):
                c.preview_text = self._redact_str(c.preview_text)
            if getattr(c, "source_uri", None):
                c.source_uri = self._redact_str(c.source_uri)
            if getattr(c, "source_path", None):
                c.source_path = self._redact_str(c.source_path)
            if getattr(c, "section", None):
                c.section = self._redact_str(c.section)
            if getattr(c, "custom_metadata", None):
                c.custom_metadata = _redact_structure(c.custom_metadata, self._redact_str)

        return assembled

    def _redact_item_in_place(self, item: Any) -> Any:
        cloned = copy.deepcopy(item)
        if isinstance(cloned, dict):
            for key in ("content", "text", "sanitized_content", "page_content", "document_title", "section_title", "source_path"):
                if isinstance(cloned.get(key), str):
                    cloned[key] = self._redact_str(cloned[key])
            if isinstance(cloned.get("metadata"), dict):
                cloned["metadata"] = _redact_structure(cloned["metadata"], self._redact_str)
            return cloned

        for attr in ("sanitized_content", "content", "page_content", "document_title", "section_title"):
            val = getattr(cloned, attr, None)
            if isinstance(val, str):
                setattr(cloned, attr, self._redact_str(val))
        if hasattr(cloned, "metadata"):
            if isinstance(cloned.metadata, dict):
                cloned.metadata = _redact_structure(cloned.metadata, self._redact_str)
            else:
                self._redact_chunk_metadata_obj(cloned.metadata)
        return cloned

    def assemble_context(
        self,
        retrieved_items: List[Any],
        tenant_id: str,
        **kwargs: Any,
    ) -> AssembledContext:
        # Redact retrieved candidates and wrap any active chunk_store so dynamic
        # neighbor/parent expansions are also redacted before CitationManager/prompt assembly.
        safe_items = [self._redact_item_in_place(item) for item in (retrieved_items or [])]
        raw_store = kwargs.pop("chunk_store", None)
        if raw_store is None:
            raw_store = self.chunk_store
        safe_store = _RedactingChunkStoreProxy(raw_store, self._redact_item_in_place) if raw_store is not None else None
        assembled = super().assemble_context(
            retrieved_items=safe_items,
            tenant_id=tenant_id,
            chunk_store=safe_store,
            **kwargs,
        )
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

        tenant_chunk_store = document_service.get_tenant_chunk_store(tenant_id=tenant_id)
        return ChatManager(
            session_store=self.session_store,
            context_manager=self.context_manager,
            retriever=retriever,
            extractive_provider=self._wrap_provider(self.extractive_provider),
            local_llm_provider=self._wrap_provider(self.local_llm_provider),
            enterprise_provider=self._wrap_provider(self.enterprise_provider),
            chunk_store=tenant_chunk_store,
        )

    @staticmethod
    def _normalize_doc_scope(document_id: Optional[str]) -> Optional[str]:
        if document_id is None:
            return None
        clean = str(document_id).strip()
        return clean if clean else None

    def _generate_session_title(self, query: str, max_words: int = 7, max_chars: int = 60) -> str:
        """Creates a friendly short session title from the starting words of the first query."""
        redacted = self.redact_text(query or "").strip()
        collapsed = re.sub(r"\s+", " ", redacted).strip()
        if not collapsed:
            return "New Conversation"
        words = collapsed.split(" ")
        picked: List[str] = []
        total_len = 0
        for w in words[:max_words]:
            sep = 1 if picked else 0
            if total_len + sep + len(w) > max_chars:
                break
            picked.append(w)
            total_len += sep + len(w)
        if not picked:
            base = collapsed[: max_chars - 3].rstrip()
            return f"{base}..." if len(collapsed) > len(base) else (base or "New Conversation")
        title = " ".join(picked)
        if len(words) > len(picked):
            title = f"{title}..."
        return title

    def resolve_scope_label(
        self,
        document_id: Optional[str],
        tenant_id: str,
        fallback: Optional[str] = None,
    ) -> str:
        clean_id = self._normalize_doc_scope(document_id)
        if not clean_id:
            return "All Documents (Global RAG)"
        doc = document_service.get_document(clean_id, tenant_id)
        if doc is not None and getattr(doc, "filename", None):
            return self.redact_text(str(doc.filename))
        if fallback:
            return self.redact_text(str(fallback))
        return clean_id[:16]

    @staticmethod
    def is_scope_locked(sess: ChatSession) -> bool:
        meta = getattr(sess, "metadata", {}) or {}
        if meta.get("scope_locked"):
            return True
        return len(getattr(sess, "messages", []) or []) > 0

    def get_session_scope(self, sess: ChatSession, tenant_id: str) -> Dict[str, Any]:
        meta = getattr(sess, "metadata", {}) or {}
        locked = self.is_scope_locked(sess)
        doc_id = self._normalize_doc_scope(meta.get("scope_document_id"))
        fallback_label = meta.get("scope_label")
        label = self.resolve_scope_label(doc_id, tenant_id, fallback=fallback_label)
        return {
            "scope_document_id": doc_id,
            "scope_label": label,
            "scope_locked": locked,
        }

    def serialize_session(self, sess: ChatSession, tenant_id: str) -> Dict[str, Any]:
        payload = sess.to_dict()
        scope_info = self.get_session_scope(sess, tenant_id)
        meta = dict(payload.get("metadata") or {})
        raw_title = self.redact_text((getattr(sess, "title", None) or "").strip()) or "New Conversation"
        payload["title"] = raw_title
        payload["scope_document_id"] = scope_info["scope_document_id"]
        payload["scope_label"] = scope_info["scope_label"]
        payload["scope_locked"] = scope_info["scope_locked"]
        payload["title_custom"] = bool(meta.get("title_custom", False))
        payload["message_count"] = len(getattr(sess, "messages", []) or [])
        return payload

    def _sanitize_persisted_session(
        self,
        session_id: str,
        tenant_id: str,
        enriched_resp: Optional[ChatResponse] = None,
        lock_scope_doc_id: Optional[str] = None,
        apply_lock: bool = False,
        first_query: Optional[str] = None,
    ) -> None:
        """Syncs enriched citations, locks initial scope, sets auto-title, and redacts disk state."""
        try:
            sess = self.session_store.get_session(session_id, tenant_id)
            if not sess:
                return
            changed = False
            meta = dict(getattr(sess, "metadata", {}) or {})

            if apply_lock and not meta.get("scope_locked"):
                clean_doc = self._normalize_doc_scope(lock_scope_doc_id)
                meta["scope_document_id"] = clean_doc
                meta["scope_label"] = self.resolve_scope_label(clean_doc, tenant_id)
                meta["scope_locked"] = True
                sess.metadata = meta
                changed = True

            if (
                first_query
                and not meta.get("title_custom")
                and (not getattr(sess, "title", "") or sess.title in ("New Conversation", "New Session"))
            ):
                sess.title = self._generate_session_title(first_query)
                changed = True
            elif getattr(sess, "title", None):
                redacted_title = self.redact_text(sess.title)
                if redacted_title != sess.title:
                    sess.title = redacted_title
                    changed = True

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
        document_id: Optional[str] = None,
        title: Optional[str] = None,
    ) -> ChatSession:
        sess = self.session_store.create_or_get_session(
            conversation_id=conversation_id,
            session_id=session_id,
            tenant_id=tenant_id,
            user_id=user_id,
        )
        changed = False
        meta = dict(getattr(sess, "metadata", {}) or {})
        if not self.is_scope_locked(sess):
            if document_id is not None or "scope_document_id" not in meta:
                clean_doc = self._normalize_doc_scope(document_id)
                meta["scope_document_id"] = clean_doc
                meta["scope_label"] = self.resolve_scope_label(clean_doc, tenant_id)
                meta.setdefault("scope_locked", False)
                sess.metadata = meta
                changed = True
        if title and title.strip() and not meta.get("title_custom"):
            sess.title = self.redact_text(title.strip())[:120]
            meta["title_custom"] = True
            sess.metadata = meta
            changed = True
        if changed:
            self.session_store.update_session(sess)
        return sess

    def update_session_settings(
        self,
        session_id: str,
        tenant_id: str,
        title: Optional[str] = None,
        update_title: bool = False,
        document_id: Optional[str] = None,
        update_scope: bool = False,
    ) -> Optional[ChatSession]:
        """Updates session title (anytime) or document scope (only before chat starts)."""
        sess = self.session_store.get_session(session_id, tenant_id)
        if not sess:
            return None

        meta = dict(getattr(sess, "metadata", {}) or {})
        changed = False

        if update_scope:
            clean_new_doc = self._normalize_doc_scope(document_id)
            if self.is_scope_locked(sess):
                raise HTTPException(
                    status_code=409,
                    detail="Session scope is locked after chat has started and cannot be modified.",
                )
            meta["scope_document_id"] = clean_new_doc
            meta["scope_label"] = self.resolve_scope_label(clean_new_doc, tenant_id)
            meta["scope_locked"] = False
            sess.metadata = meta
            changed = True

        if update_title:
            clean_title = self.redact_text((title or "").strip())
            if not clean_title:
                raise HTTPException(status_code=400, detail="Session title cannot be empty.")
            sess.title = clean_title[:120]
            meta["title_custom"] = True
            sess.metadata = meta
            changed = True

        if changed:
            self.session_store.update_session(sess)
        return sess

    def list_sessions(self, tenant_id: str) -> List[ChatSession]:
        return self.session_store.list_sessions(tenant_id=tenant_id)

    def delete_session(self, session_id: str, tenant_id: str) -> bool:
        return self.session_store.delete_session(session_id=session_id, tenant_id=tenant_id)

    def _resolve_existing_session(
        self,
        tenant_id: str,
        session_id: Optional[str],
        conversation_id: Optional[str],
    ) -> Optional[ChatSession]:
        if session_id:
            found = self.session_store.get_session(session_id, tenant_id)
            if found is not None:
                return found
        if conversation_id and hasattr(self.session_store, "get_session_by_conversation"):
            return self.session_store.get_session_by_conversation(conversation_id, tenant_id)
        return None

    def execute_turn(
        self,
        query: str,
        tenant_id: str,
        session_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        document_id: Optional[str] = None,
        mode: str = "EXTRACTIVE",
        user_id: str = "default_user",
        scope_explicitly_provided: bool = True,
    ) -> ChatResponse:
        """Executes a multi-turn query with locked session scope & explicit provider error handling."""
        exec_mode = ExecutionMode.EXTRACTIVE
        if mode.upper() == "LOCAL_LLM":
            exec_mode = ExecutionMode.LOCAL_LLM
        elif mode.upper() == "ENTERPRISE":
            exec_mode = ExecutionMode.ENTERPRISE

        existing_sess = self._resolve_existing_session(tenant_id, session_id, conversation_id)
        effective_doc_id = self._normalize_doc_scope(document_id)

        if existing_sess is not None:
            stored_doc_id = self._normalize_doc_scope(
                (getattr(existing_sess, "metadata", {}) or {}).get("scope_document_id")
            )
            if self.is_scope_locked(existing_sess):
                if scope_explicitly_provided and effective_doc_id != stored_doc_id:
                    raise HTTPException(
                        status_code=409,
                        detail="Session scope is locked after chat has started and cannot be changed.",
                    )
                effective_doc_id = stored_doc_id
            elif not scope_explicitly_provided and stored_doc_id is not None:
                effective_doc_id = stored_doc_id

        mgr = self._get_chat_manager(tenant_id)
        doc_ids = {effective_doc_id} if effective_doc_id else None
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

            # Guarantee persisted session messages on disk lock scope, auto-title, and redact PII
            self._sanitize_persisted_session(
                resp.session_id,
                tenant_id,
                enriched_resp=resp,
                lock_scope_doc_id=effective_doc_id,
                apply_lock=True,
                first_query=query,
            )

            return resp
        except HTTPException:
            raise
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
