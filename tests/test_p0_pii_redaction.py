from __future__ import annotations

"""P0 Release Gate Verification: PII & Sensitive Credential Redaction Across Provider Boundaries."""

import io
import json
import logging
import urllib.request
from typing import Any, Dict, List
import pytest
from fastapi import HTTPException

from md_generator.chat import EnterpriseChatProvider, LocalLLMChatProvider, EnterpriseProviderError, LocalLLMUnavailableError
from md_generator.semantic.model.schema import CanonicalMetadata, SemanticChunk
from services.chat_service import ChatService, chat_service
from services.document_service import document_service


class _FakeHttpResponse:
    def __init__(self, payload: Dict[str, Any]) -> None:
        self._data = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


def test_pii_redactor_rules_comprehensive():
    """Verify PAN, Aadhaar, email, phone, API keys, Bearer tokens, passwords, and JWTs are sanitized."""
    raw_sample = (
        "User records:\n"
        "1. Indian PAN: ABCDE1234F\n"
        "2. Aadhaar ID: 1234 5678 9012\n"
        "3. Work Email: employee.alpha@enterprise-corp.com\n"
        "4. Phone Number: +1-555-867-5309 and 987-654-3210\n"
        "5. OpenAI API Key: sk-proj-12345678901234567890abcdef\n"
        "6. AWS Access Key: AKIAIOSFODNN7EXAMPLE\n"
        "7. Session JWT: eyJhbGciOiJIUzI1Ni.eyJzdWIiOiJ1c2VyXzEyMyJ9.signature123456\n"
        "8. Database connection: password=\"SuperSecretDbPass!\"\n"
        "9. Header: Authorization: Bearer tok_supersecret_token_9876543210\n"
        "10. Authorized Workflow Text: Java 17 bytecode compiled for 1,069 PowerPoint slides."
    )

    sanitized = chat_service.redact_text(raw_sample)

    assert "ABCDE1234F" not in sanitized
    assert "[REDACTED_PAN]" in sanitized

    assert "1234 5678 9012" not in sanitized
    assert "[REDACTED_AADHAAR]" in sanitized

    assert "employee.alpha@enterprise-corp.com" not in sanitized
    assert "[MASKED_EMAIL]" in sanitized

    assert "555-867-5309" not in sanitized
    assert "987-654-3210" not in sanitized
    assert "[MASKED_PHONE]" in sanitized

    assert "sk-proj-12345678901234567890abcdef" not in sanitized
    assert "[REDACTED_API_KEY]" in sanitized

    assert "AKIAIOSFODNN7EXAMPLE" not in sanitized
    assert "[REDACTED_AWS_KEY]" in sanitized

    assert "eyJhbGciOiJIUzI1Ni" not in sanitized
    assert "[REDACTED_JWT]" in sanitized

    assert "SuperSecretDbPass!" not in sanitized
    assert "[REDACTED_PASSWORD]" in sanitized

    assert "tok_supersecret_token_9876543210" not in sanitized

    # Assert authorized business workflow text is preserved
    assert "Java 17 bytecode compiled for 1,069 PowerPoint slides." in sanitized


def test_chat_context_redaction_before_provider_execution():
    """Verify that AssembledContext passed to extractive provider is redacted before execution."""
    tenant_id = "test_p0_sec_tenant"
    confidential_doc = (
        "# Executive Compensation & Credentials\n\n"
        "## Slide 1: Officer Records\n"
        "- Director PAN: ABCDE9999Z\n"
        "- Aadhaar ID: 9999 8888 7777\n"
        "- Internal contact: executive@company.com\n"
        "- Secret Key: sk-live-99999999999999999999\n"
        "- Normal summary: Total quarterly revenue grew by 18 percent.\n"
    )

    doc_rec = document_service.ingest_document(
        filename="executive_confidential.md",
        content=confidential_doc,
        tenant_id=tenant_id,
    )
    assert doc_rec.status == "processed"
    doc_id = doc_rec.document_id

    resp = chat_service.execute_turn(
        query="What is the Director PAN and secret key?",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )

    assert "ABCDE9999Z" not in resp.answer
    assert "9999 8888 7777" not in resp.answer
    assert "sk-live-99999999999999999999" not in resp.answer
    assert "executive@company.com" not in resp.answer

    for c in resp.citations:
        if c.preview_text:
            assert "ABCDE9999Z" not in c.preview_text
            assert "sk-live-" not in c.preview_text

    document_service.delete_document(doc_id, tenant_id)


def test_provider_boundary_redaction_local_and_enterprise(monkeypatch):
    """Inspects exact HTTP JSON payloads dispatched to LocalLLMChatProvider and EnterpriseChatProvider.

    Verifies secrets are redacted across:
    1) current user query,
    2) prior conversation history,
    3) retrieved document context and metadata,
    4) system instructions.
    """
    captured_requests: List[Dict[str, Any]] = []

    def spy_urlopen(req, timeout=30.0):
        raw_body = req.data.decode("utf-8") if isinstance(req.data, bytes) else str(req.data)
        captured_requests.append({
            "url": req.full_url,
            "body_text": raw_body,
            "json": json.loads(raw_body),
        })
        return _FakeHttpResponse({
            "choices": [{"message": {"content": "Sanitized quarterly analysis complete."}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 12, "total_tokens": 132},
        })

    monkeypatch.setattr(urllib.request, "urlopen", spy_urlopen)

    tenant_id = "test_p0_provider_boundary"
    secret_doc = (
        "# Architecture Audit PAN-XYZAB1234C\n\n"
        "Officer contact: officer.ops@enterprise-corp.com.\n"
        "Gateway secret sk-prod-11112222333344445555 must never leak to LLMs.\n"
        "System architecture runs high-throughput queue workers.\n"
    )
    doc_rec = document_service.ingest_document(
        filename="secret_doc_PAN_XYZAB1234C.md",
        content=secret_doc,
        tenant_id=tenant_id,
    )
    doc_id = doc_rec.document_id

    # Inject a chunk metadata secret on in-memory chunk to verify metadata redaction
    chunks = document_service.get_chunks(doc_id, tenant_id)
    for chk in chunks:
        chk.document_title = "Confidential Title ABCDE7777K"
        if hasattr(chk, "metadata") and isinstance(chk.metadata, dict):
            chk.metadata["owner_email"] = "leak.meta@enterprise-corp.com"

    local_prov = LocalLLMChatProvider(base_url="http://127.0.0.1:11434/v1", model="llama3")
    ent_prov = EnterpriseChatProvider(api_base_url="https://llm-proxy.internal/v1", model="gpt-ent", api_key="proxy-key")
    svc = ChatService(local_llm_provider=local_prov, enterprise_provider=ent_prov)

    # Turn 1 (EXTRACTIVE) puts a secret-bearing query into session history; verify history on disk is redacted
    t1 = svc.execute_turn(
        query="Queue worker check for PAN ABCDE1234F and JWT eyJhbGciOiJIUzI1Ni.eyJzdWIiOiIxMjMifQ.sig456",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )
    sess = svc.session_store.get_session(t1.session_id, tenant_id)
    assert sess is not None
    persisted_blob = json.dumps([m.to_dict() for m in sess.messages])
    assert "ABCDE1234F" not in persisted_blob
    assert "eyJhbGciOiJIUzI1Ni" not in persisted_blob

    # Inject an unredacted history message directly into session to ensure provider boundary STILL catches it
    sess.messages[0].content = "Injected prior history secret Aadhaar 4321 8765 1234 and sk-hist-99998888777766665555"
    svc.session_store.update_session(sess)

    # Turn 2: LOCAL_LLM boundary check
    svc.execute_turn(
        query="Follow up for phone +1-800-555-0199 and password='DbPassword!99'",
        tenant_id=tenant_id,
        session_id=t1.session_id,
        document_id=doc_id,
        mode="LOCAL_LLM",
    )

    # Turn 3: ENTERPRISE boundary check
    svc.execute_turn(
        query="Final verify with email admin.leak@corp.com and AWS AKIAIOSFODNN7EXAMPLE",
        tenant_id=tenant_id,
        session_id=t1.session_id,
        document_id=doc_id,
        mode="ENTERPRISE",
    )

    assert len(captured_requests) == 2

    forbidden_secrets = [
        "XYZAB1234C",
        "ABCDE7777K",
        "leak.meta@enterprise-corp.com",
        "officer.ops@enterprise-corp.com",
        "sk-prod-11112222333344445555",
        "4321 8765 1234",
        "sk-hist-99998888777766665555",
        "800-555-0199",
        "DbPassword!99",
        "admin.leak@corp.com",
        "AKIAIOSFODNN7EXAMPLE",
        "ABCDE1234F",
        "eyJhbGciOiJIUzI1Ni",
    ]

    for cap in captured_requests:
        wire_text = cap["body_text"]
        for secret in forbidden_secrets:
            assert secret not in wire_text, f"Raw secret '{secret}' leaked into provider payload at {cap['url']}!"
        # Verify legitimate domain content reached the provider
        assert "queue workers" in wire_text.lower() or "follow up" in wire_text.lower()

    document_service.delete_document(doc_id, tenant_id)


def test_provider_error_and_exception_trace_redaction(caplog):
    """Ensures provider errors, HTTPException responses, and operational logs never leak raw secrets."""

    class _FailingEnterpriseProvider:
        def generate_response(self, query, context, history, system_instructions=None, params=None):
            raise EnterpriseProviderError(
                "Upstream proxy auth failed with Bearer tok_secret_leak_999988887777, "
                "key sk-leak-12345678901234567890, PAN ABCDE5555K, password='LeakPass!1'"
            )

    class _FailingLocalProvider:
        def generate_response(self, query, context, history, system_instructions=None, params=None):
            raise RuntimeError("Socket crash dumping Aadhaar 1111 2222 3333 and email oops@secret.com")

    svc = ChatService(
        enterprise_provider=_FailingEnterpriseProvider(),
        local_llm_provider=_FailingLocalProvider(),
    )

    with caplog.at_level(logging.WARNING, logger="md-studio.chat"):
        with pytest.raises(HTTPException) as exc_ent:
            svc.execute_turn(query="test", tenant_id="tenant_err_redaction", mode="ENTERPRISE")
        assert exc_ent.value.status_code == 502
        assert "tok_secret_leak_999988887777" not in exc_ent.value.detail
        assert "sk-leak-12345678901234567890" not in exc_ent.value.detail
        assert "ABCDE5555K" not in exc_ent.value.detail
        assert "LeakPass!1" not in exc_ent.value.detail

        with pytest.raises(HTTPException) as exc_loc:
            svc.execute_turn(query="test", tenant_id="tenant_err_redaction", mode="LOCAL_LLM")
        assert exc_loc.value.status_code == 500
        assert "1111 2222 3333" not in exc_loc.value.detail
        assert "oops@secret.com" not in exc_loc.value.detail

    log_output = caplog.text
    for leaked in (
        "tok_secret_leak_999988887777",
        "sk-leak-12345678901234567890",
        "ABCDE5555K",
        "LeakPass!1",
        "1111 2222 3333",
        "oops@secret.com",
    ):
        assert leaked not in log_output, f"Secret '{leaked}' leaked into application logs!"
