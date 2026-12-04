from __future__ import annotations

"""Test Suite for Batch Upload Progress, Document-wise Graph Search, and Document-Scoped Chat.

Validates:
1. Document ingestion step logs tracking all 8 pipeline phases
2. Batch upload endpoint with multi-file processing logs
3. Document-wise Knowledge Graph subgraph filtering
4. Document-scoped AI Chat turn execution restricting context to target document
5. Global multi-document Chat turn execution across tenant repository
"""

import io
import pytest
from fastapi.testclient import TestClient

from app import app
from auth import token_manager
import seed_onboarding


TEST_TENANT = "tenant-test-batch"


@pytest.fixture(scope="module")
def seeded_suite():
    from auth import create_tenant, DYNAMIC_TENANTS_CACHE, USER_DIRECTORY, STORAGE_DIR, get_all_tenants
    try:
        create_tenant(TEST_TENANT, name="Batch Test Tenant", role="admin")
    except ValueError:
        pass
    seed_onboarding.seed_tenant(TEST_TENANT)
    yield True
    import shutil
    import json
    from config import STORAGE_DIR, ARTIFACTS_DIR
    shutil.rmtree(STORAGE_DIR / TEST_TENANT, ignore_errors=True)
    shutil.rmtree(ARTIFACTS_DIR / TEST_TENANT, ignore_errors=True)
    DYNAMIC_TENANTS_CACHE[:] = [t for t in DYNAMIC_TENANTS_CACHE if t.get("tenant_id") != TEST_TENANT]
    tenants_file = STORAGE_DIR / "tenants.json"
    if tenants_file.exists():
        try:
            tdata = [t for t in json.loads(tenants_file.read_text(encoding="utf-8")) if t.get("tenant_id") != TEST_TENANT]
            tenants_file.write_text(json.dumps(tdata, indent=2), encoding="utf-8")
        except Exception:
            pass
    if "usr_admin_01" in USER_DIRECTORY:
        USER_DIRECTORY["usr_admin_01"]["allowed_tenants"] = [t for t in USER_DIRECTORY["usr_admin_01"]["allowed_tenants"] if t != TEST_TENANT]


@pytest.fixture
def client(seeded_suite):
    return TestClient(app)


@pytest.fixture
def auth_headers():
    token = token_manager.create_token(user_id="usr_admin_01", tenant_id=TEST_TENANT, role="admin")
    return {
        "Authorization": f"Bearer {token}",
        "X-Tenant-ID": TEST_TENANT,
    }


def test_batch_upload_with_step_logs(client, auth_headers):
    """Test that single and batch uploads record detailed 8-step pipeline execution logs."""
    content1 = b"# Doc A\n\n## Slide 1\nSection A details.\n"
    content2 = b"# Doc B\n\n## Slide 1\nSection B details.\n"

    files = [
        ("files", ("batch_test_doc_a.md", io.BytesIO(content1), "text/markdown")),
        ("files", ("batch_test_doc_b.md", io.BytesIO(content2), "text/markdown")),
    ]

    res = client.post("/api/documents/upload-batch", headers=auth_headers, files=files)
    assert res.status_code == 200
    data = res.json()
    assert data["succeeded"] == 2, f"Upload failed: {data}"
    assert len(data["results"]) == 2

    # Check that each file has processing logs covering the pipeline
    for r in data["results"]:
        assert r["status"] == "succeeded"
        logs = r["processing_logs"]
        assert len(logs) >= 8
        step_numbers = [l["step_number"] for l in logs]
        assert 1 in step_numbers
        assert 8 in step_numbers


def test_document_wise_knowledge_graph_filtering(client, auth_headers):
    """Test that GET /api/graph/subgraph filters nodes and edges by document_id."""
    # First, list documents to pick an existing document ID
    docs_res = client.get("/api/documents/", headers=auth_headers)
    assert docs_res.status_code == 200
    docs = docs_res.json()["documents"]
    assert len(docs) > 0
    target_doc = docs[0]
    target_doc_id = target_doc["document_id"]

    # Request global graph (no document filter)
    global_res = client.get("/api/graph/subgraph?limit=100", headers=auth_headers)
    assert global_res.status_code == 200
    global_graph = global_res.json()
    assert len(global_graph["nodes"]) > 0

    # Request document-specific subgraph
    doc_res = client.get(f"/api/graph/subgraph?document_id={target_doc_id}&limit=100", headers=auth_headers)
    assert doc_res.status_code == 200
    doc_graph = doc_res.json()
    assert doc_graph["document_id"] == target_doc_id
    assert len(doc_graph["nodes"]) > 0

    # Every node in the filtered subgraph must be associated with the target document or its chunks
    for node in doc_graph["nodes"]:
        node_id = node["node_id"]
        props = node.get("properties") or {}
        is_match = (
            f":doc:{target_doc_id}" in node_id
            or props.get("document_id") == target_doc_id
            or getattr(node, "document_id", None) == target_doc_id
            or "chunk" in node_id
        )
        assert is_match, f"Node {node_id} does not belong to document {target_doc_id}"


def test_document_scoped_chat_turn(client, auth_headers):
    """Test that POST /api/chat/turn can be strictly scoped to a single document."""
    # List documents and find 01_Dealer_Onboarding_Overview.pptx
    docs_res = client.get("/api/documents/", headers=auth_headers)
    docs = docs_res.json()["documents"]
    target_doc = next((d for d in docs if "01_Dealer" in d["filename"]), docs[0])

    # Send a turn scoped strictly to this document
    scoped_res = client.post(
        "/api/chat/turn",
        json={
            "query": "Explain the dealer onboarding overview journey.",
            "document_id": target_doc["document_id"],
            "mode": "EXTRACTIVE",
        },
        headers=auth_headers,
    )
    assert scoped_res.status_code == 200
    scoped_data = scoped_res.json()
    assert scoped_data["document_id"] == target_doc["document_id"]
    assert len(scoped_data["citations"]) > 0

    # All citations must reference the scoped document
    for c in scoped_data["citations"]:
        assert c["document_id"] == target_doc["document_id"]


def test_global_chat_turn_without_doc_scope(client, auth_headers):
    """Test that POST /api/chat/turn operates across all documents when document_id is omitted."""
    global_res = client.post(
        "/api/chat/turn",
        json={
            "query": "Explain the dealer onboarding process.",
            "document_id": None,
            "mode": "EXTRACTIVE",
        },
        headers=auth_headers,
    )
    assert global_res.status_code == 200
    data = global_res.json()
    assert data["document_id"] is None
    assert len(data["citations"]) > 0
    assert len(data["answer"]) > 10
