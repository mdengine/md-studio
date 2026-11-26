from __future__ import annotations

"""Test Suite for Physical Pipeline Artifacts Persistence & Download Endpoints."""

import io
import json
from pathlib import Path
import zipfile
import pytest
from fastapi.testclient import TestClient

from auth import token_manager
from config import ARTIFACTS_DIR, STORAGE_DIR, UPLOAD_DIR
from app import app
from services.document_service import document_service


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def auth_headers() -> dict[str, str]:
    tok = token_manager.create_token(
        user_id="usr_admin_01",
        tenant_id="tenant-enterprise",
        role="admin",
        ttl_seconds=3600,
    )
    return {
        "Authorization": f"Bearer {tok}",
        "X-Tenant-ID": "tenant-enterprise",
    }


def test_physical_artifacts_persisted_on_ingest(client: TestClient, auth_headers: dict[str, str]):
    """Verifies that all 9 pipeline artifact categories are physically written to disk on document ingestion."""
    doc_name = "test_persistence_spec.pptx"
    sample_content = (
        "---\n<!-- slide -->\n## Slide 1: System Overview\n\n- Point A\n- Point B\n\n"
        "---\n<!-- slide -->\n## Slide 2: Data Pipeline\n\n| Stage | Status |\n| --- | --- |\n| Stage 1 | Active |\n\n"
    )

    doc = document_service.ingest_document(
        filename=doc_name,
        content=sample_content,
        tenant_id="tenant-enterprise",
    )

    clean_stem = "test_persistence_spec"
    art_dir = ARTIFACTS_DIR / "tenant-enterprise" / clean_stem

    # 1. Directory exists
    assert art_dir.exists(), f"Artifact directory not created at {art_dir}"

    # 2. Converted and Enriched Markdown
    assert (art_dir / "converted.md").exists()
    assert (art_dir / "enriched.md").exists()
    assert "System Overview" in (art_dir / "converted.md").read_text(encoding="utf-8")

    # 3. Pipeline Manifest & File Linkage Manifest
    assert (art_dir / "manifest.json").exists()
    manifest_data = json.loads((art_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest_data["stages_completed"] == 8
    assert manifest_data["document_id"] == doc.document_id

    assert (art_dir / "file_linkage_manifest.json").exists()
    linkage_data = json.loads((art_dir / "file_linkage_manifest.json").read_text(encoding="utf-8"))
    assert linkage_data["document_id"] == doc.document_id
    assert len(linkage_data["linked_chunks"]) > 0

    # 4. Neural Vectors
    assert (art_dir / "vectors.json").exists()
    assert (art_dir / "embeddings.json").exists()
    vectors_data = json.loads((art_dir / "vectors.json").read_text(encoding="utf-8"))
    assert len(vectors_data) > 0
    assert vectors_data[0]["dimension"] == 384
    assert len(vectors_data[0]["vector"]) == 384

    # 5. Tables & Graph Subgraph
    assert (art_dir / "tables.json").exists()
    assert (art_dir / "graph.json").exists()

    # 6. Images directory
    img_dir = art_dir / "images"
    assert img_dir.exists()
    assert (img_dir / "images_manifest.json").exists()

    # 7. Chunks directory
    chunks_dir = art_dir / "chunks"
    assert chunks_dir.exists()
    assert (chunks_dir / "chunks.json").exists()
    assert (chunks_dir / "slide_chunks").exists()
    assert (chunks_dir / "semantic_chunks").exists()

    slide_chunks = list((chunks_dir / "slide_chunks").glob("*.md"))
    assert len(slide_chunks) >= 2, f"Expected at least 2 slide chunks, found {len(slide_chunks)}"

    sem_chunks = list((chunks_dir / "semantic_chunks").glob("*.md"))
    assert len(sem_chunks) >= 1, f"Expected at least 1 semantic chunk, found {len(sem_chunks)}"


def test_get_document_artifacts_api_returns_disk_paths(client: TestClient, auth_headers: dict[str, str]):
    """Verifies that GET /api/documents/{id}/artifacts returns disk persistence metadata."""
    doc_name = "test_artifacts_api.md"
    doc = document_service.ingest_document(
        filename=doc_name,
        content="# API Test Document\n\nSample content for artifact path validation.",
        tenant_id="tenant-enterprise",
    )

    resp = client.get(f"/api/documents/{doc.document_id}/artifacts", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()

    assert data["persisted_on_disk"] is True
    assert "artifact_directory" in data
    assert "disk_paths" in data
    assert "converted_md" in data["disk_paths"]
    assert "enriched_md" in data["disk_paths"]
    assert "vectors_json" in data["disk_paths"]
    assert "manifest_json" in data["disk_paths"]
    assert "chunks_dir" in data["disk_paths"]
    assert "images_dir" in data["disk_paths"]


def test_download_artifact_endpoints(client: TestClient, auth_headers: dict[str, str]):
    """Verifies downloading individual artifacts (.md, .json, and .zip archives)."""
    doc_name = "test_download_suite.pptx"
    sample_content = (
        "---\n<!-- slide -->\n## Slide 1: Download Suite\n\n- Testing download endpoint.\n"
    )
    doc = document_service.ingest_document(
        filename=doc_name,
        content=sample_content,
        tenant_id="tenant-enterprise",
    )

    # 1. Download converted.md
    r = client.get(f"/api/documents/{doc.document_id}/artifacts/download/converted.md", headers=auth_headers)
    assert r.status_code == 200
    assert "Download Suite" in r.text

    # 2. Download enriched.md
    r = client.get(f"/api/documents/{doc.document_id}/artifacts/download/enriched.md", headers=auth_headers)
    assert r.status_code == 200

    # 3. Download manifest.json
    r = client.get(f"/api/documents/{doc.document_id}/artifacts/download/manifest.json", headers=auth_headers)
    assert r.status_code == 200
    m = r.json()
    assert m["document_id"] == doc.document_id

    # 4. Download vectors.json
    r = client.get(f"/api/documents/{doc.document_id}/artifacts/download/vectors.json", headers=auth_headers)
    assert r.status_code == 200
    vecs = r.json()
    assert len(vecs) > 0

    # 5. Download chunks.zip
    r = client.get(f"/api/documents/{doc.document_id}/artifacts/download/chunks_zip", headers=auth_headers)
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = zf.namelist()
        assert any("chunks.json" in n for n in names)
        assert any("slide_" in n or "chunk_" in n for n in names)

    # 6. Download images.zip
    r = client.get(f"/api/documents/{doc.document_id}/artifacts/download/images_zip", headers=auth_headers)
    assert r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
        names = zf.namelist()
        assert any("images_manifest.json" in n for n in names)


def test_delete_document_removes_physical_artifacts(client: TestClient, auth_headers: dict[str, str]):
    """Verifies that document deletion cleans up physical artifact directories from disk."""
    doc_name = "test_delete_artifacts.md"
    doc = document_service.ingest_document(
        filename=doc_name,
        content="# Ephemeral Document\n\nContent to be purged.",
        tenant_id="tenant-enterprise",
    )

    art_dir = ARTIFACTS_DIR / "tenant-enterprise" / "test_delete_artifacts"
    assert art_dir.exists(), "Artifact directory should exist prior to deletion"

    r = client.delete(f"/api/documents/{doc.document_id}", headers=auth_headers)
    assert r.status_code == 200

    assert not art_dir.exists(), "Artifact directory should be deleted after document deletion"
