from __future__ import annotations

"""Phase 4 Studio Tests: Structure-Aware Chunking Integration & End-to-End Preservation."""

from pathlib import Path
import sys
import pytest

import config
from services.document_service import DocumentService


def _patch_dirs(monkeypatch, storage_dir: Path, artifacts_dir: Path, uploads_dir: Path) -> None:
    doc_mod = sys.modules["services.document_service"]
    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(config, "UPLOAD_DIR", uploads_dir)
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "UPLOAD_DIR", uploads_dir)


def test_phase4_studio_structure_aware_code_table_list_ingestion_and_citations(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "st_p4"
    artifacts_dir = tmp_path / "art_p4"
    uploads_dir = tmp_path / "up_p4"
    _patch_dirs(monkeypatch, storage_dir, artifacts_dir, uploads_dir)

    svc = DocumentService()
    tenant = "tenant_p4_studio"
    doc_md = (
        "# Platform Engineering Handbook\n\n"
        "Deployment checklist:\n\n"
        "1. Drain ingress connections cleanly\n"
        "   over a 30-second grace window.\n"
        "2. Verify health probe responds 200 OK.\n\n"
        "```python\n"
        "def health_probe(ready: bool) -> int:\n"
        "    code = 200 if ready else 503\n\n"
        "    return code\n"
        "```\n\n"
        "Table 1: Canary Rollout Thresholds\n\n"
        "| Stage | Error Rate | Duration |\n"
        "|---|---|---|\n"
        "| Canary | <0.1% | 15m |\n"
    )
    doc = svc.ingest_document(
        filename="platform_handbook.md",
        content=doc_md,
        tenant_id=tenant,
        document_title="Platform Handbook",
    )
    chunks = svc.get_chunks(doc.document_id, tenant)
    code_chunks = [c for c in chunks if c.metadata and c.metadata.chunk_type == "code"]
    tbl_chunks = [c for c in chunks if c.metadata and c.metadata.chunk_type == "table"]
    assert len(code_chunks) == 1
    assert code_chunks[0].metadata.language == "python"
    assert "return code" in code_chunks[0].sanitized_content

    assert len(tbl_chunks) == 1
    assert tbl_chunks[0].metadata.caption == "Table 1: Canary Rollout Thresholds"

    # Resolve citation metadata without modifying chat popup UI
    cit_tbl = svc.resolve_chunk_citation_context(doc.document_id, tbl_chunks[0].chunk_id, tenant)
    assert cit_tbl["chunk"]["caption"] == "Table 1: Canary Rollout Thresholds"
    assert cit_tbl["chunk"]["table_id"] is not None
    assert cit_tbl["chunk"]["chunk_type"] == "table"
    assert "Content:" not in cit_tbl["chunk"]["full_content"]
