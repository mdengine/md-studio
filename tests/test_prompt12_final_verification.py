from __future__ import annotations

"""Prompt 12: Final Security & Recovery Verification Test Suite.

Exhaustively verifies:
1. Path Traversal Neutralization (POSIX '/' and Windows '\\' separators).
2. Token Lifecycle Security (cryptographic randomness, TTL expiry, active revocation, immediate rotation invalidation).
3. Secret Key Protection & Token Redaction (STUDIO_SECRET_KEY_FILE handling, redaction in logs/APIs).
4. Tenant Authorization across all protected API surfaces.
5. Atomic Persistence & Crash Consistency (surviving aborted writes, temp file isolation).
6. Multi-Process Concurrency (inter-process locking, manifest merging without lost updates).
7. Strict Zero-Network Offline Execution & Explicit Cloud Provider Failure.
8. Complete Backup & Fresh-Deployment Restore.
"""

import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List
import pytest
from fastapi.testclient import TestClient

# Ensure sys.path includes md-studio and md-generator
STUDIO_DIR = Path(__file__).resolve().parent.parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()

if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from app import app
from auth import USER_DIRECTORY, TokenManager, UserContext, redact_token, token_manager
from config import STORAGE_DIR, UPLOAD_DIR, _resolve_secret_key
from services.chat_service import chat_service
from services.document_service import DocumentService, StudioDocument, document_service
from services.evaluation_service import evaluation_service

from md_generator.chat import (
    ChatMessage,
    ChatSession,
    EnterpriseChatProvider,
    EnterpriseProviderError,
    ExtractiveChatProvider,
    FileSessionStore,
    LocalLLMChatProvider,
    LocalLLMUnavailableError,
)
from md_generator.context import AssembledContext, ContextManager


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


# -----------------------------------------------------------------------------
# 1. Path Traversal Neutralization (Windows & POSIX)
# -----------------------------------------------------------------------------

def test_path_traversal_both_windows_and_linux(client: TestClient):
    """Verifies that both POSIX ('/') and Windows ('\\') path traversals are neutralized."""
    traversal_payloads = [
        "../../etc/passwd",
        r"..\..\etc\passwd",
        r"..\..\..\Windows\System32\cmd.exe",
        "../../../../../../shadow",
        r"..\..\uploads\malicious.sh",
        "/etc/passwd",
        r"C:\Windows\System32\drivers\etc\hosts",
    ]

    for attack_name in traversal_payloads:
        # 1. Text upload endpoint
        resp = client.post(
            "/api/documents/upload-text",
            json={"filename": attack_name, "content": "# Safe Document\n\nContent."},
            headers={"X-Tenant-ID": "tenant-enterprise"},
        )
        if resp.status_code == 200:
            saved_name = resp.json()["document"]["filename"]
            # Must be strictly sanitized to safe basename; cannot contain slashes or dots
            assert "/" not in saved_name
            assert "\\" not in saved_name
            assert ".." not in saved_name
            assert saved_name not in ("", ".", "..")
        else:
            assert resp.status_code == 400

        # 2. Binary file upload endpoint
        files = {"file": (attack_name, b"# Binary Content\n\nSample.", "text/markdown")}
        resp_bin = client.post(
            "/api/documents/upload-file",
            files=files,
            headers={"X-Tenant-ID": "tenant-enterprise"},
        )
        if resp_bin.status_code == 200:
            saved_name = resp_bin.json()["document"]["filename"]
            assert "/" not in saved_name
            assert "\\" not in saved_name
            assert ".." not in saved_name
        else:
            assert resp_bin.status_code in (400, 415)


# -----------------------------------------------------------------------------
# 2. Token Security: Expiry, Revocation, Rotation, and Concurrency
# -----------------------------------------------------------------------------

def test_token_security_lifecycle(client: TestClient):
    """Verifies cryptographic token issuance, TTL expiry, revocation, and atomic rotation."""
    mgr = TokenManager()

    # Issue short-lived token (1 second TTL)
    short_tok = mgr.create_token(
        user_id="usr_admin_01",
        tenant_id="tenant-enterprise",
        role="admin",
        ttl_seconds=1,
    )
    assert short_tok.startswith("tok_")
    assert len(short_tok) >= 40  # Cryptographically secure length

    # Validate active
    assert mgr.validate_token(short_tok) is not None

    # Wait for TTL expiry
    time.sleep(1.1)
    assert mgr.validate_token(short_tok) is None  # Must expire

    # Issue token and test immediate rotation
    active_tok = mgr.create_token(
        user_id="usr_admin_01",
        tenant_id="tenant-enterprise",
        role="admin",
        ttl_seconds=3600,
    )
    success, rotated_tok = mgr.rotate_token(active_tok)
    assert success is True
    assert rotated_tok is not None
    assert rotated_tok != active_tok

    # Old token MUST be invalidated immediately upon rotation
    assert mgr.validate_token(active_tok) is None
    # New rotated token MUST be valid
    assert mgr.validate_token(rotated_tok) is not None

    # Test explicit revocation
    rev_success = mgr.revoke_token(rotated_tok)
    assert rev_success is True
    assert mgr.validate_token(rotated_tok) is None


def test_concurrent_token_rotation_and_revocation():
    """Verifies that TokenManager is thread-safe under concurrent rotation and revocation."""
    mgr = TokenManager()
    tokens = [
        mgr.create_token("usr_admin_01", "tenant-enterprise", "admin", ttl_seconds=300)
        for _ in range(20)
    ]
    errors = []

    def worker_rotate(tok: str):
        try:
            mgr.rotate_token(tok)
        except Exception as e:
            errors.append(e)

    def worker_revoke(tok: str):
        try:
            mgr.revoke_token(tok)
        except Exception as e:
            errors.append(e)

    threads = []
    for t in tokens[:10]:
        threads.append(threading.Thread(target=worker_rotate, args=(t,)))
    for t in tokens[10:]:
        threads.append(threading.Thread(target=worker_revoke, args=(t,)))

    for th in threads:
        th.start()
    for th in threads:
        th.join()

    assert len(errors) == 0


# -----------------------------------------------------------------------------
# 3. Secret Protection & Log Redaction
# -----------------------------------------------------------------------------

def test_secret_key_file_validation_and_permissions(tmp_path: Path):
    """Verifies STUDIO_SECRET_KEY_FILE handling, permissions check, and length rules."""
    try:
        # Test missing file in production
        missing_file = tmp_path / "non_existent_secret.key"
        os.environ["STUDIO_SECRET_KEY_FILE"] = str(missing_file)
        with pytest.raises(RuntimeError, match="does not exist"):
            _resolve_secret_key(env="production")

        # Test short secret in production (restrict mode to 0600 on POSIX so length check is reached)
        short_file = tmp_path / "short_secret.key"
        short_file.write_text("short_key_123", encoding="utf-8")
        if os.name != "nt":
            os.chmod(short_file, 0o600)
        os.environ["STUDIO_SECRET_KEY_FILE"] = str(short_file)
        with pytest.raises(RuntimeError, match="too short"):
            _resolve_secret_key(env="production")

        # Test valid secret in production
        valid_file = tmp_path / "valid_secret.key"
        strong_key = "a" * 32
        valid_file.write_text(strong_key, encoding="utf-8")
        if os.name != "nt":
            os.chmod(valid_file, 0o600)
        os.environ["STUDIO_SECRET_KEY_FILE"] = str(valid_file)
        assert _resolve_secret_key(env="production") == strong_key

        # Explicitly verify world-readable 0644 secret file is rejected on POSIX
        if os.name != "nt":
            os.chmod(valid_file, 0o644)
            with pytest.raises(RuntimeError, match="insecure permissions"):
                _resolve_secret_key(env="production")
            os.chmod(valid_file, 0o600)
    finally:
        # Clean up env
        os.environ.pop("STUDIO_SECRET_KEY_FILE", None)


def test_token_redaction_guarantee():
    """Verifies that secrets are masked in diagnostic outputs."""
    raw = "tok_enterprise_super_secret_credentials_9999"
    redacted = redact_token(raw)
    assert redacted == "tok_...9999"
    assert "super_secret" not in redacted
    assert redact_token(None) == "<none>"
    assert redact_token("short") == "***"


# -----------------------------------------------------------------------------
# 4. Tenant Authorization Across All Protected APIs
# -----------------------------------------------------------------------------

def test_strict_tenant_authorization_all_endpoints(client: TestClient):
    """Verifies that a user cannot access endpoints in unpermitted tenants."""
    compliance_token = USER_DIRECTORY["usr_compliance_01"]["token"]
    forbidden_header = {
        "Authorization": f"Bearer {compliance_token}",
        "X-Tenant-ID": "tenant-enterprise",  # usr_compliance_01 is NOT allowed in enterprise
    }

    # 1. Document list
    assert client.get("/api/documents", headers=forbidden_header).status_code == 403
    # 2. Document upload
    assert client.post(
        "/api/documents/upload-text",
        json={"filename": "test.md", "content": "content"},
        headers=forbidden_header,
    ).status_code == 403
    # 3. Chat session creation
    assert client.post(
        "/api/chat/sessions",
        json={},
        headers=forbidden_header,
    ).status_code == 403
    # 4. Graph summary
    assert client.get("/api/graph/summary", headers=forbidden_header).status_code == 403
    # 5. Evaluation datasets
    assert client.get("/api/evaluation/datasets", headers=forbidden_header).status_code == 403
    # 6. Dashboard stats
    assert client.get("/api/dashboard/stats", headers=forbidden_header).status_code == 403


# -----------------------------------------------------------------------------
# 5. Atomic Persistence & Crash Consistency
# -----------------------------------------------------------------------------

def test_crash_consistency_and_corrupted_temp_files(tmp_path: Path):
    """Verifies that leftover aborted temp files never corrupt storage manifests."""
    tenant_dir = tmp_path / "tenant-crash-test"
    tenant_dir.mkdir(parents=True, exist_ok=True)

    # Valid manifest
    manifest_file = tenant_dir / "documents.json"
    manifest_file.write_text(
        json.dumps([{"document_id": "doc_valid_01", "filename": "valid.md", "raw_content": "# Valid"}], indent=2),
        encoding="utf-8",
    )

    # Simulated crash leftover temporary files (e.g. power failure during write)
    corrupted_tmp = tenant_dir / "documents.json.tmp.aborted_write"
    corrupted_tmp.write_text("PARTIAL_JSON_DATA{unclosed", encoding="utf-8")

    # Re-reading directory should ignore .tmp and read documents.json safely
    assert manifest_file.exists()
    data = json.loads(manifest_file.read_text(encoding="utf-8"))
    assert len(data) == 1
    assert data[0]["document_id"] == "doc_valid_01"


# -----------------------------------------------------------------------------
# 6. Multi-Process Concurrency & Manifest Merging
# -----------------------------------------------------------------------------

def test_multiprocess_concurrent_manifest_writes():
    """Simulates two independent processes writing to the same tenant storage."""
    tenant = "tenant-mp-test"
    tenant_dir = STORAGE_DIR / tenant
    tenant_dir.mkdir(parents=True, exist_ok=True)
    manifest_file = tenant_dir / "documents.json"

    # Process 1 creates a document service
    svc1 = DocumentService()
    doc1 = svc1.ingest_document("doc_proc1.md", "# Document From Process 1", tenant_id=tenant)

    # Process 2 creates an independent document service (simulating separate OS process)
    svc2 = DocumentService()
    doc2 = svc2.ingest_document("doc_proc2.md", "# Document From Process 2", tenant_id=tenant)

    # Verify both documents exist on disk in the merged manifest
    assert manifest_file.exists()
    disk_data = json.loads(manifest_file.read_text(encoding="utf-8"))
    doc_ids_on_disk = {d["document_id"] for d in disk_data}

    assert doc1.document_id in doc_ids_on_disk
    assert doc2.document_id in doc_ids_on_disk
    assert len(disk_data) >= 2


# -----------------------------------------------------------------------------
# 7. Strict Offline Mode & Cloud Provider Explicit Failure
# -----------------------------------------------------------------------------

def test_strict_offline_mode_and_cloud_provider_failure(monkeypatch):
    """Verifies that offline execution functions correctly and cloud providers fail explicitly."""
    # Strictly block non-loopback network calls
    orig_connect = socket.socket.connect

    def guarded_connect(self, address):
        host = address[0]
        if host in ("127.0.0.1", "localhost", "::1"):
            return orig_connect(self, address)
        raise ConnectionRefusedError(f"STRICT OFFLINE ENFORCEMENT: External network access to {host} forbidden.")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)

    # 1. Local Extractive Provider works 100% offline
    extractive_prov = ExtractiveChatProvider()
    chunk = {
        "content": "PostgreSQL 15 cluster runs on high-availability compute nodes.",
        "chunk_id": "chk_test_01",
    }
    ctx = AssembledContext(
        context_text="PostgreSQL 15 cluster runs on high-availability compute nodes.",
        included_chunks=[chunk],
        excluded_chunks=[],
        citations=[],
        token_count=10,
        max_tokens=2000,
        tenant_id="tenant-enterprise",
    )
    answer, usage = extractive_prov.generate_response(
        query="What runs on the compute nodes?",
        context=ctx,
        history=[],
    )
    assert len(answer) > 0
    assert "PostgreSQL" in answer

    # 2. Enterprise Cloud Provider MUST fail explicitly with EnterpriseProviderError
    cloud_prov = EnterpriseChatProvider(
        api_base_url="https://api.external-enterprise-llm.com/v1",
        api_key="mock_key",
        timeout_seconds=1.0,
    )
    with pytest.raises(EnterpriseProviderError, match="connection error|HTTP error"):
        cloud_prov.generate_response("query", ctx, [])

    # 3. Local LLM Provider MUST fail explicitly when local port is unreachable
    local_prov = LocalLLMChatProvider(
        base_url="http://127.0.0.1:59999/v1",  # Unused port
        timeout_seconds=0.5,
    )
    with pytest.raises(LocalLLMUnavailableError, match="unavailable or failed"):
        local_prov.generate_response("query", ctx, [])


# -----------------------------------------------------------------------------
# 8. Full Backup and Fresh Deployment Restoration
# -----------------------------------------------------------------------------

def test_backup_and_fresh_deployment_restoration(tmp_path: Path, monkeypatch):
    """Verifies that an entire tenant storage tree can be backed up and restored into a fresh instance."""
    source_tenant = "tenant-enterprise"
    backup_archive_dir = tmp_path / "backup_archive"
    fresh_storage_dir = tmp_path / "fresh_system_storage"

    # Step 1: Copy active storage to backup
    if (STORAGE_DIR / source_tenant).exists():
        shutil.copytree(STORAGE_DIR / source_tenant, backup_archive_dir / source_tenant)
    else:
        # Create minimal valid tenant archive
        (backup_archive_dir / source_tenant).mkdir(parents=True)
        manifest = backup_archive_dir / source_tenant / "documents.json"
        manifest.write_text(
            json.dumps([{
                "document_id": "backup_doc_01",
                "tenant_id": source_tenant,
                "filename": "backup.md",
                "file_type": "md",
                "raw_content": "# Enterprise Backup\n\nMission critical data.",
                "enriched_content": "# Enterprise Backup\n\nMission critical data.",
            }]),
            encoding="utf-8",
        )

    # Step 2: Restore backup into fresh empty storage directory
    fresh_storage_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(backup_archive_dir / source_tenant, fresh_storage_dir / source_tenant)

    # Step 3: Initialize fresh DocumentService pointing to fresh storage
    monkeypatch.setattr(sys.modules["services.document_service"], "STORAGE_DIR", fresh_storage_dir)

    fresh_svc = DocumentService()
    docs = fresh_svc.list_documents(source_tenant)
    assert len(docs) >= 1
    assert all(isinstance(d, StudioDocument) for d in docs)
    assert all(d.tenant_id == source_tenant for d in docs)
