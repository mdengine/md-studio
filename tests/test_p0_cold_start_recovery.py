from __future__ import annotations

"""P0 Release Gate Verification: Complete Cold-Start Recovery & Vector Compatibility."""

import json
import logging
from pathlib import Path
import shutil
import sys
from typing import List
import pytest

import config
from md_generator.vector.exceptions import VectorDimensionMismatchError
from md_generator.vector.providers.mock import MockEmbeddingProvider
from md_generator.vector.registry import EmbeddingModelRegistry
from services.chat_service import ChatService, chat_service
from services.document_service import DocumentService, document_service
from services.evaluation_service import EvaluationService, evaluation_service


def _patch_storage_dirs(monkeypatch, storage_dir: Path, artifacts_dir: Path) -> None:
    doc_mod = sys.modules["services.document_service"]
    chat_mod = sys.modules["services.chat_service"]
    eval_mod = sys.modules["services.evaluation_service"]

    monkeypatch.setattr(config, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(config, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(doc_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(doc_mod, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(chat_mod, "STORAGE_DIR", storage_dir)
    monkeypatch.setattr(eval_mod, "STORAGE_DIR", storage_dir)


def test_cold_start_full_state_restore_without_reembedding(tmp_path: Path, monkeypatch):
    """
    Validates complete cold-start disaster recovery across ALL persisted subsystems:
    - Documents manifest & chunk references (parent/prev/next)
    - Extracted tables & image references
    - Precomputed vectors & BM25 inverted index with ZERO re-embedding during __init__()
    - Knowledge Graph nodes and edges
    - Persistent Chat sessions & turn history
    - Evaluation datasets & benchmark runs
    """
    tenant_id = "tenant_cold_start_p0"
    doc_content = (
        "# Enterprise Cloud Gateway\n\n"
        "## Architecture Overview\n"
        "Cloud Gateway is configured for distributed API routing and mutual TLS termination. "
        "The gateway throughput reaches 50,000 requests per second with latency under 5 milliseconds.\n\n"
        "| Node Tier | Protocol | Throughput |\n"
        "|:---|:---|:---|\n"
        "| Edge Proxy | TLS 1.3 | 50,000 RPS |\n\n"
        "![Gateway Topology](images/gateway_topology.png)\n"
        "> [OCR: Edge Proxy routes encrypted traffic to backend cluster.]\n\n"
        "## Compliance & Security\n"
        "All ingress payloads are encrypted using AES-256-GCM standards.\n"
    )

    # Step 1: Ingest document, run chat turn, and run evaluation benchmark
    doc_rec = document_service.ingest_document(
        filename="cloud_gateway_v42.md",
        content=doc_content,
        tenant_id=tenant_id,
    )
    assert doc_rec.status == "processed"
    doc_id = doc_rec.document_id

    baseline_chunks = document_service.get_chunks(doc_id, tenant_id)
    baseline_tables = document_service.get_tables(doc_id, tenant_id)
    assert len(baseline_chunks) >= 1
    assert len(baseline_tables) == 1

    baseline_graph_nodes = document_service.graph_store.get_all_nodes(tenant_id)
    baseline_graph_edges = document_service.graph_store.get_all_edges(tenant_id)
    assert len(baseline_graph_nodes) > 0
    assert len(baseline_graph_edges) > 0

    baseline_search = document_service.search_documents(
        query="Cloud Gateway version 4.2 routing",
        tenant_id=tenant_id,
        limit=3,
    )
    assert len(baseline_search) > 0
    baseline_top_chunk_id = baseline_search[0]["chunk_id"]
    baseline_score = baseline_search[0]["score"]

    baseline_chat = chat_service.execute_turn(
        query="What throughput does Cloud Gateway version 4.2 deliver?",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )
    assert "50,000" in baseline_chat.answer

    ds = evaluation_service.create_synthetic_dataset(
        document_id=doc_id,
        tenant_id=tenant_id,
        name="Gateway Baseline Dataset",
        max_samples=3,
    )
    run = evaluation_service.run_benchmark(dataset_id=ds.dataset_id, tenant_id=tenant_id, top_k=3)
    assert run.status == "completed"

    # Step 2: Backup ALL persisted state (storage, artifacts, sessions, benchmarks)
    from config import ARTIFACTS_DIR, STORAGE_DIR

    backup_dir = tmp_path / "backup_bundle"
    if (STORAGE_DIR / tenant_id).exists():
        shutil.copytree(STORAGE_DIR / tenant_id, backup_dir / "storage" / tenant_id)
    if (ARTIFACTS_DIR / tenant_id).exists():
        shutil.copytree(ARTIFACTS_DIR / tenant_id, backup_dir / "artifacts" / tenant_id)
    if (STORAGE_DIR / "sessions").exists():
        shutil.copytree(STORAGE_DIR / "sessions", backup_dir / "storage" / "sessions")

    # Step 3: Restore into a pristine clean instance directory
    clean_root = tmp_path / "clean_server_instance"
    clean_storage = clean_root / "data" / "storage"
    clean_artifacts = clean_root / "data" / "artifacts"
    clean_storage.mkdir(parents=True, exist_ok=True)
    clean_artifacts.mkdir(parents=True, exist_ok=True)

    shutil.copytree(backup_dir / "storage" / tenant_id, clean_storage / tenant_id)
    shutil.copytree(backup_dir / "artifacts" / tenant_id, clean_artifacts / tenant_id)
    if (backup_dir / "storage" / "sessions").exists():
        shutil.copytree(backup_dir / "storage" / "sessions", clean_storage / "sessions")

    _patch_storage_dirs(monkeypatch, clean_storage, clean_artifacts)

    # Step 4: Install spy BEFORE instantiating DocumentService so __init__ -> _load_persistent_state is audited!
    embedding_calls: List[List[str]] = []
    orig_mock_embed = MockEmbeddingProvider.embed_texts

    def spy_mock_embed(self_prov, texts: List[str]) -> List[List[float]]:
        embedding_calls.append(list(texts))
        return orig_mock_embed(self_prov, texts)

    monkeypatch.setattr(MockEmbeddingProvider, "embed_texts", spy_mock_embed)

    orig_create_provider = EmbeddingModelRegistry.create_provider

    def spy_create_provider(*args, **kwargs):
        prov = orig_create_provider(*args, **kwargs)
        orig_fn = prov.embed_texts

        def wrapped_embed(texts: List[str]) -> List[List[float]]:
            embedding_calls.append(list(texts))
            return orig_fn(texts)

        prov.embed_texts = wrapped_embed
        return prov

    monkeypatch.setattr(EmbeddingModelRegistry, "create_provider", classmethod(lambda cls, *a, **kw: spy_create_provider(*a, **kw)))

    # Step 5: Boot fresh services in the clean environment
    fresh_doc_service = DocumentService()
    assert len(embedding_calls) == 0, f"Cold-start triggered unnecessary re-embedding during __init__: {len(embedding_calls)} calls!"

    # Step 6: Verify manifests, chunk references, tables, images, vectors, BM25
    docs = fresh_doc_service.list_documents(tenant_id)
    assert len(docs) == 1
    assert docs[0].document_id == doc_id
    assert docs[0].tables_count == 1
    assert docs[0].images_count >= 1

    fresh_chunks = fresh_doc_service.get_chunks(doc_id, tenant_id)
    assert len(fresh_chunks) == len(baseline_chunks)
    assert [c.chunk_id for c in fresh_chunks] == [c.chunk_id for c in baseline_chunks]

    fresh_tables = fresh_doc_service.get_tables(doc_id, tenant_id)
    assert len(fresh_tables) == 1
    assert "Edge Proxy" in str(fresh_tables[0].rows)

    art_dir = clean_artifacts / tenant_id / "cloud_gateway_v42"
    assert (art_dir / "file_linkage_manifest.json").exists()
    assert (art_dir / "images" / "images_manifest.json").exists()

    vstore = fresh_doc_service.vector_stores.get(tenant_id)
    assert vstore is not None and len(vstore._records) == len(fresh_chunks)
    bm25 = fresh_doc_service.bm25_indices.get(tenant_id)
    assert bm25 is not None and bm25.total_documents == len(fresh_chunks)

    # Step 7: Verify Knowledge Graph nodes & edges parity
    fresh_nodes = fresh_doc_service.graph_store.get_all_nodes(tenant_id)
    fresh_edges = fresh_doc_service.graph_store.get_all_edges(tenant_id)
    assert {n.node_id for n in fresh_nodes} == {n.node_id for n in baseline_graph_nodes}
    assert len(fresh_edges) == len(baseline_graph_edges)

    # Step 8: Verify Search parity without calling embed_texts unnecessarily during restore
    fresh_search = fresh_doc_service.search_documents(
        query="Cloud Gateway version 4.2 routing",
        tenant_id=tenant_id,
        limit=3,
    )
    assert len(fresh_search) > 0
    assert fresh_search[0]["chunk_id"] == baseline_top_chunk_id
    assert abs(fresh_search[0]["score"] - baseline_score) < 0.05

    # Step 9: Verify Chat session history & turn parity
    chat_mod = sys.modules["services.chat_service"]
    monkeypatch.setattr(chat_mod, "document_service", fresh_doc_service)
    fresh_chat_service = ChatService()

    restored_sessions = fresh_chat_service.list_sessions(tenant_id)
    assert any(s.session_id == baseline_chat.session_id for s in restored_sessions)
    restored_sess = fresh_chat_service.session_store.get_session(baseline_chat.session_id, tenant_id)
    assert restored_sess is not None and len(restored_sess.messages) == 2

    fresh_chat = fresh_chat_service.execute_turn(
        query="What throughput does Cloud Gateway version 4.2 deliver?",
        tenant_id=tenant_id,
        document_id=doc_id,
        mode="EXTRACTIVE",
    )
    assert "50,000" in fresh_chat.answer
    assert any(c.chunk_id == baseline_top_chunk_id for c in fresh_chat.citations)

    # Step 10: Verify Evaluation datasets & benchmark runs parity
    eval_mod = sys.modules["services.evaluation_service"]
    monkeypatch.setattr(eval_mod, "document_service", fresh_doc_service)
    fresh_eval_service = EvaluationService()

    restored_datasets = fresh_eval_service.list_datasets(tenant_id)
    assert any(d["dataset_id"] == ds.dataset_id for d in restored_datasets)
    restored_runs = fresh_eval_service.list_runs(tenant_id)
    assert any(r["run_id"] == run.run_id for r in restored_runs)

    # Cleanup original test tenant
    document_service.delete_document(doc_id, tenant_id)


def test_cold_start_missing_and_corrupt_vectors_recovery(tmp_path: Path, monkeypatch, caplog):
    """Verifies safe cold-start recovery when vectors.json is missing or corrupted."""
    from config import ARTIFACTS_DIR, STORAGE_DIR

    tenant_id = "tenant_corrupt_vec"
    doc_rec = document_service.ingest_document(
        filename="corrupt_test.md",
        content="# Recovery Spec\n\nResilient vector reconstruction check.",
        tenant_id=tenant_id,
    )
    doc_id = doc_rec.document_id

    clean_root = tmp_path / "clean_corrupt"
    clean_storage = clean_root / "storage"
    clean_artifacts = clean_root / "artifacts"
    shutil.copytree(STORAGE_DIR / tenant_id, clean_storage / tenant_id)
    shutil.copytree(ARTIFACTS_DIR / tenant_id, clean_artifacts / tenant_id)
    _patch_storage_dirs(monkeypatch, clean_storage, clean_artifacts)

    vec_file = clean_artifacts / tenant_id / "corrupt_test" / "vectors.json"

    # Case 1: Missing vectors.json -> triggers clean re-embedding fallback
    vec_file.unlink()
    svc_missing = DocumentService()
    assert len(svc_missing.vector_stores[tenant_id]._records) >= 1
    assert len(svc_missing.search_documents("Resilient vector", tenant_id=tenant_id)) >= 1

    # Case 2: Corrupt JSON in vectors.json -> logs explicit warning and cleanly recovers
    vec_file.write_text("{CORRUPT_JSON_TRUNCATED", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="md-studio.documents"):
        svc_corrupt = DocumentService()
    assert len(svc_corrupt.vector_stores[tenant_id]._records) >= 1
    assert "Rejected incompatible/corrupt vectors" in caplog.text

    document_service.delete_document(doc_id, tenant_id)


def test_cold_start_incompatible_vectors_rejection(tmp_path: Path, monkeypatch, caplog):
    """Verifies dimension mismatch and model ID mismatch detection and isolation."""
    from config import ARTIFACTS_DIR, STORAGE_DIR

    tenant_id = "tenant_incompat_vec"
    doc_rec = document_service.ingest_document(
        filename="incompat_test.md",
        content="# Model Compatibility Spec\n\nPrevent mixing incompatible vector spaces.",
        tenant_id=tenant_id,
    )
    doc_id = doc_rec.document_id

    clean_root = tmp_path / "clean_incompat"
    clean_storage = clean_root / "storage"
    clean_artifacts = clean_root / "artifacts"
    shutil.copytree(STORAGE_DIR / tenant_id, clean_storage / tenant_id)
    shutil.copytree(ARTIFACTS_DIR / tenant_id, clean_artifacts / tenant_id)
    _patch_storage_dirs(monkeypatch, clean_storage, clean_artifacts)

    vec_file = clean_artifacts / tenant_id / "incompat_test" / "vectors.json"
    orig_vecs = json.loads(vec_file.read_text(encoding="utf-8"))

    # Direct validation check 1: Dimension mismatch (64d vs active 384d)
    bad_dim_vecs = [dict(orig_vecs[0], dimension=64, vector=[0.1] * 64)]
    vec_file.write_text(json.dumps(bad_dim_vecs), encoding="utf-8")

    with pytest.raises(VectorDimensionMismatchError, match="dimension mismatch"):
        document_service._validate_persisted_vectors(bad_dim_vecs, vec_file)

    with caplog.at_level(logging.WARNING, logger="md-studio.documents"):
        svc_bad_dim = DocumentService()
    assert "Vector dimension mismatch" in caplog.text
    for rec in svc_bad_dim.vector_stores[tenant_id]._records.values():
        assert len(rec.vector) == svc_bad_dim.embedding_dim

    # Direct validation check 2: Model ID mismatch (e.g. bge-large vs active all-MiniLM-L6-v2)
    bad_model_vecs = [dict(orig_vecs[0], model_name="BAAI/bge-large-en-v1.5")]
    vec_file.write_text(json.dumps(bad_model_vecs), encoding="utf-8")

    with pytest.raises(ValueError, match="Embedding model ID mismatch"):
        document_service._validate_persisted_vectors(bad_model_vecs, vec_file)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="md-studio.documents"):
        svc_bad_model = DocumentService()
    assert "Embedding model ID mismatch" in caplog.text
    assert len(svc_bad_model.vector_stores[tenant_id]._records) >= 1

    document_service.delete_document(doc_id, tenant_id)
