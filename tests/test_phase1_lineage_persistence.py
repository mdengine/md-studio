from __future__ import annotations

"""Phase 1 Acceptance Tests: Lineage Preservation, Location Indexing & Cold-Start Compatibility."""

import json
from pathlib import Path
import shutil
import sys
import pytest

import config
from md_generator.retrieval.hybrid_retriever import EnterpriseHybridRetriever, HybridSearchFilter
from services.document_service import DocumentService, document_service


def _patch_dirs(monkeypatch, storage_dir: Path, artifacts_dir: Path, uploads_dir: Path) -> None:
    doc_mod = sys.modules["services.document_service"]
    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads_dir)
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "UPLOAD_DIR", uploads_dir)


def test_phase1_lineage_preservation_and_multiformat_location_indexing(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "storage"
    artifacts_dir = tmp_path / "artifacts"
    uploads_dir = tmp_path / "uploads"
    _patch_dirs(monkeypatch, storage_dir, artifacts_dir, uploads_dir)

    svc = DocumentService()
    tenant = "tenant_phase1_loc"

    # 1. PDF with multiple pages and long page 1 so parent -> child + prev/next both trigger
    pdf_md = (
        "## Page 1\n"
        + " ".join([f"Fiber calibration sentence {i} specifies laser threshold." for i in range(85)])
        + "\n\n## Page 2\nTelemetry alarm escalates to network operations immediately.\n"
    )
    pdf_doc = svc.ingest_document(filename="network_spec.pdf", content=pdf_md, tenant_id=tenant)
    pdf_chunks = svc.get_chunks(pdf_doc.document_id, tenant)
    vstore = svc.vector_stores[tenant]
    bm25 = svc.bm25_indices[tenant]

    # Verify parent_chunk_id, sequence_index, previous_chunk_id, next_chunk_id preserved on chunks & EmbeddingRecord
    child_chunks = [c for c in pdf_chunks if c.lineage and c.lineage.parent_chunk_id]
    assert len(child_chunks) >= 3
    for idx, chk in enumerate(pdf_chunks):
        rec = vstore._records[chk.chunk_id]
        assert rec.parent_chunk_id == chk.lineage.parent_chunk_id
        assert rec.previous_chunk_id == chk.lineage.previous_chunk_id
        assert rec.next_chunk_id == chk.lineage.next_chunk_id
        assert rec.source_location == chk.lineage.location
        assert rec.source_location.location_type == "pdf"
        assert rec.payload["sequence_index"] == chk.lineage.sequence_index
        assert rec.payload["parent_chunk_id"] == chk.lineage.parent_chunk_id
        bm25_doc = bm25.get_document(chk.chunk_id)
        assert bm25_doc["metadata"]["location_type"] == "pdf"
        assert bm25_doc["metadata"]["parent_chunk_id"] == chk.lineage.parent_chunk_id

    # Verify HybridSearchFilter finds PDF page 2 accurately
    retriever = EnterpriseHybridRetriever(
        vector_store=vstore,
        embedding_provider=svc.embedding_provider,
        tenant_id=tenant,
        bm25_index=bm25,
    )
    page2_hits = retriever.retrieve("Telemetry alarm escalates", filters=HybridSearchFilter(location_types={"pdf"}, pages={2}))
    assert len(page2_hits) >= 1
    assert page2_hits[0].metadata["source_location"]["page"] == 2

    # Verify artifacts API and resolve_chunk_citation_context expose canonical lineage without UI changes
    art_summary = svc.get_document_artifacts(pdf_doc.document_id, tenant)
    seq_items = art_summary["semantic_chunks"]
    assert any(item["parent_chunk_id"] is not None for item in seq_items)
    assert any(item["next_chunk_id"] is not None for item in seq_items)

    target_child = child_chunks[-1]
    cit_ctx = svc.resolve_chunk_citation_context(pdf_doc.document_id, target_child.chunk_id, tenant)
    assert cit_ctx["chunk"]["parent_chunk_id"] == target_child.lineage.parent_chunk_id
    assert cit_ctx["chunk"]["previous_chunk_id"] == target_child.lineage.previous_chunk_id
    assert cit_ctx["chunk"]["next_chunk_id"] == target_child.lineage.next_chunk_id
    assert cit_ctx["chunk"]["sequence_index"] == target_child.lineage.sequence_index
    assert cit_ctx["location"]["location_type"] == "pdf"

    # 2. DOCX, PPTX, XLSX validation
    docx_doc = svc.ingest_document(
        filename="policy.docx",
        content="# Overview\nCompany retention policy.\n\n# Exceptions\nAudit signoff required.",
        tenant_id=tenant,
    )
    pptx_doc = svc.ingest_document(
        filename="deck.pptx",
        content="## Slide 1: Intro\nWelcome.\n\n## Slide 2: Architecture\nLayered services.",
        tenant_id=tenant,
    )
    xlsx_doc = svc.ingest_document(
        filename="kpis.xlsx",
        content="## Sheet 1\n\n| KPI | Value |\n|---|---|\n| SLA | 99.9% |\n",
        tenant_id=tenant,
    )

    for doc_rec, exp_type in ((docx_doc, "docx"), (pptx_doc, "pptx"), (xlsx_doc, "xlsx")):
        doc_chunks = svc.get_chunks(doc_rec.document_id, tenant)
        assert len(doc_chunks) >= 2
        for c in doc_chunks:
            c.validate()
            rec = vstore._records[c.chunk_id]
            assert rec.source_location.location_type == exp_type
            assert rec.source_location == c.lineage.location

    # Cross-document boundary: documents in same tenant must never share prev/next links across documents
    pdf_cids = {c.chunk_id for c in pdf_chunks}
    docx_cids = {c.chunk_id for c in svc.get_chunks(docx_doc.document_id, tenant)}
    for c in pdf_chunks:
        assert c.lineage.previous_chunk_id not in docx_cids
        assert c.lineage.next_chunk_id not in docx_cids
    for c in svc.get_chunks(docx_doc.document_id, tenant):
        assert c.lineage.previous_chunk_id not in pdf_cids
        assert c.lineage.next_chunk_id not in pdf_cids


def test_phase1_cold_start_vectors_json_lineage_without_reembedding(tmp_path: Path, monkeypatch):
    storage_a = tmp_path / "inst_a" / "storage"
    artifacts_a = tmp_path / "inst_a" / "artifacts"
    uploads_a = tmp_path / "inst_a" / "uploads"
    _patch_dirs(monkeypatch, storage_a, artifacts_a, uploads_a)

    svc = DocumentService()
    tenant = "tenant_cs_phase1"
    pdf_md = "## Page 1\nPrimary optical terminal setup.\n\n## Page 2\nSecondary failover path verification.\n"
    doc = svc.ingest_document(filename="recovery_guide.pdf", content=pdf_md, tenant_id=tenant)

    orig_chunks = svc.get_chunks(doc.document_id, tenant)
    orig_records = {cid: svc.vector_stores[tenant]._records[cid] for cid in [c.chunk_id for c in orig_chunks]}

    vec_json = artifacts_a / tenant / "recovery_guide" / "vectors.json"
    assert vec_json.exists()
    persisted = json.loads(vec_json.read_text(encoding="utf-8"))
    assert all("source_location" in row for row in persisted)
    assert all("parent_chunk_id" in row for row in persisted)
    assert all("previous_chunk_id" in row for row in persisted)
    assert all("next_chunk_id" in row for row in persisted)

    # Copy to clean instance B and fail if embed_texts is ever invoked
    storage_b = tmp_path / "inst_b" / "storage"
    artifacts_b = tmp_path / "inst_b" / "artifacts"
    uploads_b = tmp_path / "inst_b" / "uploads"
    shutil.copytree(storage_a, storage_b)
    shutil.copytree(artifacts_a, artifacts_b)
    uploads_b.mkdir(parents=True, exist_ok=True)
    _patch_dirs(monkeypatch, storage_b, artifacts_b, uploads_b)

    from md_generator.vector.providers.mock import MockEmbeddingProvider

    def _forbid_embed(self, texts):
        raise AssertionError("Re-embedding must not run during cold-start restoration")

    monkeypatch.setattr(MockEmbeddingProvider, "embed_texts", _forbid_embed)

    restored_svc = DocumentService()
    assert restored_svc._recovery_warnings == []
    restored_vstore = restored_svc.vector_stores[tenant]
    restored_bm25 = restored_svc.bm25_indices[tenant]

    for c in restored_svc.get_chunks(doc.document_id, tenant):
        orig_rec = orig_records[c.chunk_id]
        restored_rec = restored_vstore._records[c.chunk_id]
        assert restored_rec.parent_chunk_id == orig_rec.parent_chunk_id
        assert restored_rec.previous_chunk_id == orig_rec.previous_chunk_id
        assert restored_rec.next_chunk_id == orig_rec.next_chunk_id
        assert restored_rec.source_location == orig_rec.source_location
        assert restored_rec.source_location == c.lineage.location
        assert restored_bm25.get_document(c.chunk_id)["metadata"]["location_type"] == "pdf"


def test_phase1_legacy_vectors_json_restores_with_safe_defaults_no_reembedding(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "legacy_inst" / "storage"
    artifacts_dir = tmp_path / "legacy_inst" / "artifacts"
    uploads_dir = tmp_path / "legacy_inst" / "uploads"
    _patch_dirs(monkeypatch, storage_dir, artifacts_dir, uploads_dir)

    svc = DocumentService()
    tenant = "tenant_legacy_vecs"
    doc = svc.ingest_document(
        filename="legacy_doc.md",
        content="# Section One\nLegacy persisted vector record without new lineage keys.",
        tenant_id=tenant,
    )

    # Downgrade vectors.json to legacy schema (strip all Phase 1 fields)
    vec_file = artifacts_dir / tenant / "legacy_doc" / "vectors.json"
    legacy_rows = []
    for row in json.loads(vec_file.read_text(encoding="utf-8")):
        legacy_rows.append({
            "embedding_id": row["embedding_id"],
            "chunk_id": row["chunk_id"],
            "document_id": row["document_id"],
            "dimension": row["dimension"],
            "vector": row["vector"],
            "provider_name": row["provider_name"],
            "model_name": row["model_name"],
            "sanitized_content": row["sanitized_content"],
            "payload": {"document_id": row["document_id"]},
        })
    vec_file.write_text(json.dumps(legacy_rows, indent=2), encoding="utf-8")

    from md_generator.vector.providers.mock import MockEmbeddingProvider

    def _forbid_embed(self, texts):
        raise AssertionError("Legacy vectors.json must restore without calling embed_texts")

    monkeypatch.setattr(MockEmbeddingProvider, "embed_texts", _forbid_embed)

    restored = DocumentService()
    assert restored._recovery_warnings == []
    restored_recs = list(restored.vector_stores[tenant]._records.values())
    assert len(restored_recs) == len(legacy_rows)
    for rec in restored_recs:
        assert rec.source_location is None
        assert rec.parent_chunk_id is None
        assert rec.previous_chunk_id is None
        assert rec.next_chunk_id is None
        assert rec.payload["document_id"] == doc.document_id
