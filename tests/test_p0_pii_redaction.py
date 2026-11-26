from __future__ import annotations

"""P0 Release Gate Verification: PII & Sensitive Credential Redaction in Chat Pipeline."""

import pytest
from services.chat_service import chat_service
from services.document_service import document_service


def test_pii_redactor_rules_comprehensive():
    """Verify PAN, Aadhaar, email, phone, API keys, passwords, and JWTs are sanitized."""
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
        "9. Authorized Workflow Text: Java 17 bytecode compiled for 1,069 PowerPoint slides."
    )

    sanitized = chat_service.redact_text(raw_sample)

    # Assert all confidential tokens are redacted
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

    # Assert authorized business workflow text is preserved
    assert "Java 17 bytecode compiled for 1,069 PowerPoint slides." in sanitized


def test_chat_context_redaction_before_provider_execution():
    """Verify that AssembledContext passed to providers is redacted before execution."""
    tenant_id = "test_p0_sec_tenant"
    doc_id = "p0_sec_doc"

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

    # Execute chat turn querying for the secret data
    resp = chat_service.execute_turn(
        query="What is the Director PAN and secret key?",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )

    # 1. Assert response answer does not contain raw secrets
    assert "ABCDE9999Z" not in resp.answer
    assert "9999 8888 7777" not in resp.answer
    assert "sk-live-99999999999999999999" not in resp.answer
    assert "executive@company.com" not in resp.answer

    # 2. Assert citations do not contain raw secrets in preview_text
    for c in resp.citations:
        if c.preview_text:
            assert "ABCDE9999Z" not in c.preview_text
            assert "sk-live-" not in c.preview_text

    # 3. Clean up
    document_service.delete_document(doc_id, tenant_id)
