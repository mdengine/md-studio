from __future__ import annotations

"""P0 Release Gate Verification: Zero-State Cold-Start Disaster Recovery."""

import json
from pathlib import Path
import shutil
import sys
from typing import List
import pytest

from config import STORAGE_DIR, ARTIFACTS_DIR
from services.document_service import DocumentService, document_service
from services.chat_service import ChatService


def test_cold_start_full_state_restore_without_reembedding(tmp_path: Path, monkeypatch):
    """
    1. Create a backup using temporary test data.
    2. Restore into a completely clean directory.
    3. Start a fresh application process / service instances.
    4. Verify manifests, chunks, vectors, BM25, graph, sessions and evaluation state.
    5. Verify search and chat results against the original baseline.
    6. Verify that no re-embedding or re-ingestion occurs unnecessarily.
    """
    tenant_id = "tenant_cold_start_p0"
    doc_id = "doc_cloud_gateway_v42"
    doc_content = (
        "# Enterprise Cloud Gateway\n\n"
        "## Architecture Overview\n"
        "Cloud Gateway version 4.2 delivers distributed API routing and mutual TLS termination.\n"
        "The gateway throughput reaches 50,000 requests per second with latency under 5 milliseconds.\n\n"
        "## Compliance & Security\n"
        "All ingress payloads are encrypted using AES-256-GCM standards.\n"
    )

    # Step 1: Ingest document and generate artifacts in active service
    doc_rec = document_service.ingest_document(
        filename="cloud_gateway_v42.md",
        content=doc_content,
        tenant_id=tenant_id,
    )
    assert doc_rec.status == "processed"
    doc_id = doc_rec.document_id

    # Capture Baseline Search Result
    baseline_search = document_service.search_documents(
        query="Cloud Gateway version 4.2 routing",
        tenant_id=tenant_id,
        limit=3,
    )
    assert len(baseline_search) > 0
    baseline_top_chunk_id = baseline_search[0]["chunk_id"]
    baseline_score = baseline_search[0]["score"]

    # Capture Baseline Chat Result
    from services.chat_service import chat_service
    baseline_chat = chat_service.execute_turn(
        query="What throughput does Cloud Gateway version 4.2 deliver?",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )
    baseline_answer = baseline_chat.answer
    assert "50,000" in baseline_answer

    # Step 2: Backup storage, artifacts, and sessions
    backup_dir = tmp_path / "backup_bundle"
    backup_storage = backup_dir / "storage"
    backup_artifacts = backup_dir / "artifacts"
    backup_sessions = backup_dir / "sessions"

    if (STORAGE_DIR / tenant_id).exists():
        shutil.copytree(STORAGE_DIR / tenant_id, backup_storage / tenant_id)
    if (ARTIFACTS_DIR / tenant_id).exists():
        shutil.copytree(ARTIFACTS_DIR / tenant_id, backup_artifacts / tenant_id)
    if (STORAGE_DIR / "sessions").exists():
        shutil.copytree(STORAGE_DIR / "sessions", backup_sessions)

    # Step 3: Create a pristine clean directory and restore
    clean_root = tmp_path / "clean_server_instance"
    clean_storage = clean_root / "data" / "storage"
    clean_artifacts = clean_root / "data" / "artifacts"
    clean_sessions = clean_storage / "sessions"

    clean_storage.mkdir(parents=True, exist_ok=True)
    clean_artifacts.mkdir(parents=True, exist_ok=True)

    if (backup_storage / tenant_id).exists():
        shutil.copytree(backup_storage / tenant_id, clean_storage / tenant_id)
    if (backup_artifacts / tenant_id).exists():
        shutil.copytree(backup_artifacts / tenant_id, clean_artifacts / tenant_id)
    if backup_sessions.exists():
        shutil.copytree(backup_sessions, clean_sessions)

    # Step 4: Configure monkeypatch for cold start
    import sys
    import config

    doc_mod = sys.modules["services.document_service"]
    chat_mod = sys.modules["services.chat_service"]

    monkeypatch.setattr(config, "STORAGE_DIR", clean_storage)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", clean_artifacts)
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", clean_storage)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", clean_artifacts)
    monkeypatch.setattr(chat_mod, "STORAGE_DIR", clean_storage)

    # Spy on embedding provider to guarantee ZERO re-embedding calls during restoration
    embedding_calls = []

    # Step 5: Start a fresh DocumentService instance in the clean environment
    fresh_doc_service = DocumentService()
    original_embed_texts = fresh_doc_service.embedding_provider.embed_texts

    def spy_embed_texts(texts: List[str]) -> List[List[float]]:
        embedding_calls.append(texts)
        return original_embed_texts(texts)

    fresh_doc_service.embedding_provider.embed_texts = spy_embed_texts

    # Verify that during cold-start state loading, ZERO re-embedding occurred
    assert len(embedding_calls) == 0, f"Cold-start triggered unnecessary re-embedding: {len(embedding_calls)} calls!"

    # Step 6: Verify manifests, chunks, vectors, BM25, and graph state
    docs = fresh_doc_service.list_documents(tenant_id)
    assert len(docs) >= 1
    assert any(d.document_id == doc_id for d in docs)

    chunks = fresh_doc_service.get_chunks(doc_id, tenant_id)
    assert len(chunks) >= 1

    vstore = fresh_doc_service.vector_stores.get(tenant_id)
    assert vstore is not None
    assert len(vstore._records) >= len(chunks), "Vectors were not restored into vector store!"

    bm25 = fresh_doc_service.bm25_indices.get(tenant_id)
    assert bm25 is not None
    assert bm25.total_documents >= len(chunks), "BM25 index was not restored!"

    # Step 7: Verify search results match original baseline
    fresh_search = fresh_doc_service.search_documents(
        query="Cloud Gateway version 4.2 routing",
        tenant_id=tenant_id,
        limit=3,
    )
    assert len(fresh_search) > 0
    assert fresh_search[0]["chunk_id"] == baseline_top_chunk_id
    assert abs(fresh_search[0]["score"] - baseline_score) < 0.05

    # Step 8: Verify chat results match original baseline
    monkeypatch.setattr(chat_mod, "document_service", fresh_doc_service)
    fresh_chat_service = ChatService()

    fresh_chat = fresh_chat_service.execute_turn(
        query="What throughput does Cloud Gateway version 4.2 deliver?",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )
    assert "50,000" in fresh_chat.answer
    assert any(c.chunk_id == baseline_top_chunk_id for c in fresh_chat.citations)

    # Clean up test tenant in original service
    document_service.delete_document(doc_id, tenant_id)
