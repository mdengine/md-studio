from __future__ import annotations

"""Phase 2 Studio Tests: Metadata Inheritance, Redacted embedding_text & Legacy Restore."""

import json
from pathlib import Path
import shutil
import sys
import pytest

import config
from md_generator.vector.providers.mock import MockEmbeddingProvider
from services.chat_service import ChatService
from services.document_service import DocumentService


def _patch_dirs(monkeypatch, storage_dir: Path, artifacts_dir: Path, uploads_dir: Path) -> None:
    doc_mod = sys.modules["services.document_service"]
    chat_mod = sys.modules["services.chat_service"]
    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads_dir)
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "UPLOAD_DIR", uploads_dir)
    monkeypatch.setattr(chat_mod, "STORAGE_DIR", storage_dir)


def test_phase2_studio_embedding_text_redaction_citation_purity_and_delete(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "st"
    artifacts_dir = tmp_path / "art"
    uploads_dir = tmp_path / "up"
    _patch_dirs(monkeypatch, storage_dir, artifacts_dir, uploads_dir)

    embedded_inputs = []
    orig_embed = MockEmbeddingProvider.embed_texts

    def _spy_embed(self, texts):
        embedded_inputs.extend(texts)
        return orig_embed(self, texts)

    monkeypatch.setattr(MockEmbeddingProvider, "embed_texts", _spy_embed)

    svc = DocumentService()
    tenant = "tenant_p2"
    doc_md = (
        "# Architecture\n"
        "Core topology overview.\n\n"
        "## Authentication\n"
        "### Token Handling\n"
        "JWT tokens expire after 30 minutes. Internal secret sk-live-1234567890abcdef123456 must stay masked.\n"
    )
    doc = svc.ingest_document(
        filename="sec_arch.md",
        content=doc_md,
        tenant_id=tenant,
        document_title="Enterprise Auth Guide",
        document_version="3.0",
        acl=["group:eng"],
    )

    chunks = svc.get_chunks(doc.document_id, tenant)
    assert len(chunks) >= 2
    # Embeddings must have received contextual embedding_text AND zero unredacted secrets
    assert any("Document: Enterprise Auth Guide" in inp for inp in embedded_inputs)
    assert all("sk-live-1234567890abcdef123456" not in inp for inp in embedded_inputs)

    vstore = svc.vector_stores[tenant]
    leaf = [c for c in chunks if c.metadata and c.metadata.section_path][-1]
    rec = vstore._records[leaf.chunk_id]
    assert rec.embedding_text is not None
    assert "Document: Enterprise Auth Guide" in rec.embedding_text
    assert rec.payload["document_title"] == "Enterprise Auth Guide"
    assert rec.payload["document_version"] == "3.0"
    assert rec.payload["acl"] == ["group:eng"]
    assert "Content:" not in rec.sanitized_content

    # Citation lookup keeps original sanitized_content (redacted on chat turn, never embedding prefix)
    cit_ctx = svc.resolve_chunk_citation_context(doc.document_id, leaf.chunk_id, tenant)
    assert cit_ctx["chunk"]["document_title"] == "Enterprise Auth Guide"
    assert cit_ctx["chunk"]["document_version"] == "3.0"
    assert len(cit_ctx["chunk"]["section_hierarchy"]) >= 1
    assert "Content:" not in cit_ctx["chunk"]["full_content"]

    # Persistence check: vectors.json stores embedding_text & delete_document removes it
    vec_file = artifacts_dir / tenant / "sec_arch" / "vectors.json"
    saved_vecs = json.loads(vec_file.read_text(encoding="utf-8"))
    assert any(v.get("embedding_text") for v in saved_vecs)

    assert svc.delete_document(doc.document_id, tenant) is True
    assert not vec_file.exists()
    assert len(vstore._records) == 0


def test_phase2_cold_start_restores_embedding_text_and_legacy_without_reembedding(tmp_path: Path, monkeypatch):
    storage_a = tmp_path / "cs_a" / "st"
    artifacts_a = tmp_path / "cs_a" / "art"
    uploads_a = tmp_path / "cs_a" / "up"
    _patch_dirs(monkeypatch, storage_a, artifacts_a, uploads_a)

    svc = DocumentService()
    tenant = "tenant_p2_cs"
    doc = svc.ingest_document(
        filename="ops.pdf",
        content="## Page 1\nService failover latency target is under 10ms.\n",
        tenant_id=tenant,
        document_title="Ops Runbook",
        document_version="1.4",
    )

    storage_b = tmp_path / "cs_b" / "st"
    artifacts_b = tmp_path / "cs_b" / "art"
    uploads_b = tmp_path / "cs_b" / "up"
    shutil.copytree(storage_a, storage_b)
    shutil.copytree(artifacts_a, artifacts_b)
    uploads_b.mkdir(parents=True, exist_ok=True)
    _patch_dirs(monkeypatch, storage_b, artifacts_b, uploads_b)

    def _forbid_embed(self, texts):
        raise AssertionError("Cold-start restore must not call embed_texts")

    monkeypatch.setattr(MockEmbeddingProvider, "embed_texts", _forbid_embed)

    restored = DocumentService()
    assert restored._recovery_warnings == []
    recs = list(restored.vector_stores[tenant]._records.values())
    assert len(recs) >= 2
    assert any(r.embedding_text and "Document: Ops Runbook" in r.embedding_text for r in recs)
    assert any(r.payload.get("document_version") == "1.4" for r in recs)

    # Also test legacy vectors.json lacking embedding_text & inherited metadata restores cleanly
    vec_file = artifacts_b / tenant / "ops" / "vectors.json"
    rows = json.loads(vec_file.read_text(encoding="utf-8"))
    for row in rows:
        row.pop("embedding_text", None)
        row["payload"] = {"document_id": doc.document_id}
    vec_file.write_text(json.dumps(rows, indent=2), encoding="utf-8")

    restored_legacy = DocumentService()
    assert restored_legacy._recovery_warnings == []
    for r in restored_legacy.vector_stores[tenant]._records.values():
        assert r.embedding_text is None
