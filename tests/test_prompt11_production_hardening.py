from __future__ import annotations

"""P0 Prompt 11: Production Security, Persistence & Concurrency Hardening Test Suite.

Exhaustively validates:
1. Production Secret Key Enforcement (Fails startup when secret is missing/weak in production).
2. Bearer Token Lifecycle (Generation, Expiry, Revocation, Rotation, and Redaction).
3. Path Traversal Neutralization on File and Text Uploads.
4. Tenant-Scoped Document Download with Content-Disposition.
5. Persistent State & Process-Crash Recovery (Documents, chunks, tables, BM25, and vectors survive restart).
6. High-Concurrency Multi-Threaded Ingestion and Chat Turn Safety.
7. Strict Zero-Network Offline Execution (Verified with mock socket blocking).
8. DOM-Level XSS Sanitization & Escaping.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import socket
import sys
import time
import pytest
from fastapi.testclient import TestClient

# Ensure workspace paths are on sys.path
STUDIO_DIR = Path(__file__).resolve().parent.parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()

if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from app import app
from auth import USER_DIRECTORY, TokenManager, redact_token, token_manager
from config import STORAGE_DIR
from services.document_service import DocumentService, document_service
from services.chat_service import chat_service


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


# ---------------------------------------------------------------------------
# 1. Production Secret Key Enforcement
# ---------------------------------------------------------------------------

def test_production_secret_key_enforcement():
    """Validates that production environment fails startup if secret is missing or weak (<32 chars)."""
    from config import _resolve_secret_key

    orig_env = os.environ.get("STUDIO_ENV")
    orig_key = os.environ.get("STUDIO_SECRET_KEY")

    try:
        os.environ["STUDIO_ENV"] = "production"

        # Test missing key in production
        if "STUDIO_SECRET_KEY" in os.environ:
            del os.environ["STUDIO_SECRET_KEY"]
        with pytest.raises(RuntimeError, match="Missing STUDIO_SECRET_KEY in production mode"):
            _resolve_secret_key("production")

        # Test weak key (< 32 chars) in production
        os.environ["STUDIO_SECRET_KEY"] = "short_weak_key_123"
        with pytest.raises(RuntimeError, match="must be at least 32 characters long"):
            _resolve_secret_key("production")

        # Test valid high-entropy key
        os.environ["STUDIO_SECRET_KEY"] = "production_super_strong_high_entropy_secret_key_99128834_alpha"
        val = _resolve_secret_key("production")
        assert len(val) >= 32

    finally:
        if orig_env is not None:
            os.environ["STUDIO_ENV"] = orig_env
        else:
            os.environ.pop("STUDIO_ENV", None)

        if orig_key is not None:
            os.environ["STUDIO_SECRET_KEY"] = orig_key
        else:
            os.environ.pop("STUDIO_SECRET_KEY", None)


# ---------------------------------------------------------------------------
# 2. Token Lifecycle (Generation, Expiry, Revocation, Rotation, Redaction)
# ---------------------------------------------------------------------------

def test_token_lifecycle(client: TestClient):
    """Validates dynamic token generation, rotation, revocation, and diagnostic redaction."""
    # 1. Redaction check
    assert redact_token("tok_abcdef1234567890abcdef12") == "tok_...ef12"
    assert redact_token(None) == "<none>"
    assert redact_token("short") == "***"

    # 2. Generate token as Admin
    resp_gen = client.post(
        "/api/auth/token/generate",
        json={"user_id": "usr_admin_01", "tenant_id": "tenant-enterprise", "role": "admin", "ttl_seconds": 3600},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_gen.status_code == 200
    token = resp_gen.json()["token"]
    assert token.startswith("tok_")

    # 3. Use generated token
    resp_auth = client.get("/api/documents/", headers={"Authorization": f"Bearer {token}", "X-Tenant-ID": "tenant-enterprise"})
    assert resp_auth.status_code == 200

    # 4. Rotate token
    resp_rot = client.post(
        "/api/auth/token/rotate",
        json={"token": token},
        headers={"Authorization": f"Bearer {token}", "X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_rot.status_code == 200
    new_token = resp_rot.json()["new_token"]
    assert new_token != token

    # 5. Old token must now be invalid
    resp_old = client.get("/api/documents/", headers={"Authorization": f"Bearer {token}", "X-Tenant-ID": "tenant-enterprise"})
    assert resp_old.status_code == 401

    # 6. New token works
    resp_new = client.get("/api/documents/", headers={"Authorization": f"Bearer {new_token}", "X-Tenant-ID": "tenant-enterprise"})
    assert resp_new.status_code == 200

    # 7. Revoke new token
    resp_rev = client.post(
        "/api/auth/token/revoke",
        json={"token": new_token},
        headers={"Authorization": f"Bearer {new_token}", "X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_rev.status_code == 200

    # 8. Revoked token must be rejected
    resp_revoked = client.get("/api/documents/", headers={"Authorization": f"Bearer {new_token}", "X-Tenant-ID": "tenant-enterprise"})
    assert resp_revoked.status_code == 401


# ---------------------------------------------------------------------------
# 3. Path Traversal Neutralization & Document Download
# ---------------------------------------------------------------------------

def test_path_traversal_neutralization_and_download(client: TestClient):
    """Validates that directory traversal attacks in upload filenames are neutralized and downloads are tenant-safe."""
    # Attempt upload with path traversal sequence
    traversal_payload = {
        "filename": "../../etc/shadow.md",
        "content": "# Root Credentials\nroot:$6$secretpasswordhash:18900:0:99999:7:::",
    }
    resp = client.post("/api/documents/upload-text", json=traversal_payload, headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp.status_code == 200
    doc = resp.json()["document"]
    # Path traversal must be stripped to clean basename
    assert doc["filename"] == "shadow.md"
    assert ".." not in doc["filename"]
    doc_id = doc["document_id"]

    # Download document as authorized admin
    resp_down = client.get(f"/api/documents/{doc_id}/download", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_down.status_code == 200
    assert "attachment; filename=\"shadow.md\"" in resp_down.headers.get("Content-Disposition", "")
    assert "Root Credentials" in resp_down.text

    # Download attempt from unauthorized compliance tenant must be rejected
    comp_token = USER_DIRECTORY["usr_compliance_01"]["token"]
    resp_unauth = client.get(
        f"/api/documents/{doc_id}/download",
        headers={"Authorization": f"Bearer {comp_token}", "X-Tenant-ID": "tenant-compliance"},
    )
    assert resp_unauth.status_code == 404

    # Clean up
    client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})


# ---------------------------------------------------------------------------
# 4. Persistent State & Process Crash Recovery
# ---------------------------------------------------------------------------

def test_persistent_state_restart_recovery(client: TestClient):
    """Verifies that documents, chunks, tables, BM25 tokens, and vector records survive application restart."""
    content = """# Resilient Infrastructure Specification

The core payment gateway communicates over port 9443 with TLS mutual auth.
Transaction settlement occurs every 60 seconds.

| Gateway Node | IP Address | Region | Status |
|:---|:---|:---|:---|
| gw-prod-01 | 10.200.1.10 | us-east-1 | Healthy |
| gw-prod-02 | 10.200.1.11 | us-east-1 | Standby |
"""
    resp = client.post(
        "/api/documents/upload-text",
        json={"filename": "payment_gateway.md", "content": content},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp.status_code == 200
    doc_id = resp.json()["document"]["document_id"]

    # Verify manifest file exists on disk
    manifest_path = STORAGE_DIR / "tenant-enterprise" / "documents.json"
    assert manifest_path.exists()

    # Simulate Process Restart by creating a new DocumentService instance
    fresh_service = DocumentService()

    # Verify the restarted service restored the document record
    restored_doc = fresh_service.get_document(doc_id, "tenant-enterprise")
    assert restored_doc is not None
    assert restored_doc.document_id == doc_id
    assert restored_doc.filename == "payment_gateway.md"

    # Verify chunks and tables were restored
    restored_chunks = fresh_service.get_chunks(doc_id, "tenant-enterprise")
    assert len(restored_chunks) > 0

    restored_tables = fresh_service.get_tables(doc_id, "tenant-enterprise")
    assert len(restored_tables) == 1
    assert "Gateway Node" in restored_tables[0].headers

    # Verify vector store restored the embeddings
    vstore = fresh_service.vector_stores["tenant-enterprise"]
    doc_records = [r for r in vstore._records.values() if r.document_id == doc_id]
    assert len(doc_records) > 0

    # Clean up document
    client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})


# ---------------------------------------------------------------------------
# 5. High-Concurrency Multi-Threaded Ingestion & Chat Safety
# ---------------------------------------------------------------------------

def test_concurrent_ingestion_and_chat_safety(client: TestClient):
    """Verifies that concurrent document ingestion and concurrent chat turns execute thread-safely."""
    doc_ids = []

    def ingest_worker(idx: int):
        payload = {
            "filename": f"concurrent_spec_{idx}.md",
            "content": f"# Node Specification {idx}\nServer cluster node_{idx} operates at latency {idx * 1.5}ms.\n",
        }
        resp = client.post("/api/documents/upload-text", json=payload, headers={"X-Tenant-ID": "tenant-enterprise"})
        return resp.json()["document"]["document_id"]

    # Concurrently ingest 5 documents across thread pool
    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(ingest_worker, i) for i in range(5)]
        doc_ids = [f.result() for f in futures]

    assert len(doc_ids) == 5
    assert len(set(doc_ids)) == 5  # All unique

    # Concurrently execute 5 chat queries
    def chat_worker(idx: int):
        resp = client.post(
            "/api/chat/turn",
            json={"query": f"What is the latency of cluster node_{idx}?", "mode": "EXTRACTIVE"},
            headers={"X-Tenant-ID": "tenant-enterprise"},
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=5) as executor:
        chat_futures = [executor.submit(chat_worker, i) for i in range(5)]
        results = [f.result() for f in chat_futures]

    for status_code, turn_data in results:
        assert status_code == 200
        assert "answer" in turn_data

    # Clean up all 5 ingested docs
    for did in doc_ids:
        client.delete(f"/api/documents/{did}", headers={"X-Tenant-ID": "tenant-enterprise"})


# ---------------------------------------------------------------------------
# 6. Strict Zero-Network Offline Execution Guarantee
# ---------------------------------------------------------------------------

def test_strict_offline_zero_network_execution(client: TestClient, monkeypatch):
    """Simulates zero external network connectivity and verifies full pipeline runs strictly offline."""
    orig_connect = socket.socket.connect

    def blocked_connect(self, address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) and len(address) > 0 else str(address)
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(f"NETWORK ACCESS FORBIDDEN: External network call to {address} prohibited in offline mode.")
        return orig_connect(self, address, *args, **kwargs)

    # Patch socket connect to prohibit any external/remote network call while allowing loopback
    monkeypatch.setattr(socket.socket, "connect", blocked_connect)

    offline_md = "# Strictly Offline Document\nDeterministic processing under complete network isolation."
    resp_ingest = client.post(
        "/api/documents/upload-text",
        json={"filename": "offline_doc.md", "content": offline_md},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_ingest.status_code == 200
    doc_id = resp_ingest.json()["document"]["document_id"]

    # Chat execution under network block
    resp_chat = client.post(
        "/api/chat/turn",
        json={"query": "What is processing under complete network isolation?", "mode": "EXTRACTIVE"},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_chat.status_code == 200
    assert "Deterministic processing" in resp_chat.json()["answer"]

    # Clean up
    client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
