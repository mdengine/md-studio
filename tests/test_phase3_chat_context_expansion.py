from __future__ import annotations

"""Phase 3 Studio Tests: Live Chat Context Expansion, Security Isolation & Neighbor Redaction."""

from pathlib import Path
import sys
import pytest

import config
from md_generator.chat import ChatResponse
from services.chat_service import ChatService
from services.document_service import DocumentService


def _patch_services(monkeypatch, doc_svc: DocumentService, storage_dir: Path, artifacts_dir: Path, uploads_dir: Path) -> ChatService:
    doc_mod = sys.modules["services.document_service"]
    chat_mod = sys.modules["services.chat_service"]
    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads_dir)
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "UPLOAD_DIR", uploads_dir)
    monkeypatch.setattr(chat_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(chat_mod, "document_service", doc_svc)
    return ChatService()


def test_phase3_studio_chat_expands_neighbor_and_redacts_expanded_pii(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "st"
    artifacts_dir = tmp_path / "art"
    uploads_dir = tmp_path / "up"
    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads_dir)
    doc_mod = sys.modules["services.document_service"]
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "UPLOAD_DIR", uploads_dir)

    doc_svc = DocumentService()
    chat_svc = _patch_services(monkeypatch, doc_svc, storage_dir, artifacts_dir, uploads_dir)
    tenant = "tenant_p3_studio"

    # Build a multi-chunk PDF page where PII sits in an adjacent sibling/parent chunk pulled via expansion
    long_page = (
        "## Page 1\n"
        + " ".join([f"Telemetry node {i} operates within nominal thermal limits." for i in range(75)])
        + " Escalation officer PAN ABCDE1234F and secret_key=sk-proj-1234567890abcdef123456 approve override 7781-X."
    )
    doc = doc_svc.ingest_document(filename="ops_manual.pdf", content=long_page, tenant_id=tenant, document_title="Ops Manual")

    # Capture context delivered to provider wrapper
    captured = {}

    class _CapturingProvider:
        def generate_response(self, query, context, history, system_instructions=None, params=None):
            captured["context_text"] = context.context_text
            captured["diag"] = context.expansion_diagnostics
            captured["citations"] = list(context.citations)
            return "Telemetry override code is 7781-X [1].", {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18}

    chat_svc.extractive_provider = _CapturingProvider()
    resp = chat_svc.execute_turn(
        query="What is the nominal thermal limits escalation override code?",
        tenant_id=tenant,
        document_id=doc.document_id,
        mode="EXTRACTIVE",
    )

    assert "7781-X" in resp.answer
    # Dynamically expanded context & citations MUST be redacted before provider sees them
    assert "ABCDE1234F" not in captured["context_text"]
    assert "sk-proj-1234567890abcdef123456" not in captured["context_text"]
    # Synthetic embedding prefix MUST never leak into LLM context or citations
    assert "Document: Ops Manual. Page:" not in captured["context_text"]
    for c in resp.citations:
        assert "ABCDE1234F" not in (c.preview_text or "")
        assert "sk-proj-" not in (c.preview_text or "")
        assert "Content:" not in (c.preview_text or "")


def test_phase3_studio_chunk_store_enforces_tenant_acl_and_deletion(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "st2"
    artifacts_dir = tmp_path / "art2"
    uploads_dir = tmp_path / "up2"
    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads_dir)
    doc_mod = sys.modules["services.document_service"]
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "UPLOAD_DIR", uploads_dir)

    doc_svc = DocumentService()
    doc_a = doc_svc.ingest_document(filename="a.md", content="# Sec A\nTenant A text.", tenant_id="tenant_a", acl=["group:a"])
    doc_b = doc_svc.ingest_document(filename="b.md", content="# Sec B\nTenant B text.", tenant_id="tenant_b", acl=["group:b"])

    chunk_a = doc_svc.get_chunks(doc_a.document_id, "tenant_a")[0]
    chunk_b = doc_svc.get_chunks(doc_b.document_id, "tenant_b")[0]

    store_a = doc_svc.get_tenant_chunk_store("tenant_a", allowed_acls={"group:a"})
    assert store_a.get_chunk(chunk_a.chunk_id) is not None
    # Cross-tenant denied
    assert store_a.get_chunk(chunk_b.chunk_id) is None
    assert store_a.get_document_chunks(doc_b.document_id) == []

    # Wrong ACL denied
    store_wrong_acl = doc_svc.get_tenant_chunk_store("tenant_a", allowed_acls={"group:other"})
    assert store_wrong_acl.get_chunk(chunk_a.chunk_id) is None

    # Tombstoned / deleted document immediately inaccessible
    assert doc_svc.delete_document(doc_a.document_id, "tenant_a") is True
    assert store_a.is_deleted(chunk_a.chunk_id) is True
    assert store_a.get_chunk(chunk_a.chunk_id) is None
