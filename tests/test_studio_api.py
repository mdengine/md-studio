from __future__ import annotations

"""End-to-End Test Suite for Enterprise MD Studio API.

Validates:
1. Health and Root SPA serving.
2. Authentication and Multi-Tenant Role Authorization.
3. Document Ingestion (Text & Binary), Parsing, Chunks, and Tables.
4. Tenant Isolation across Documents, Chunks, and Storage.
5. RBAC Enforcement on Deletion.
6. Conversational Chat Engine (Sessions, Turns, Extractive Answering, Citations).
7. Knowledge Graph Summary, Subgraph, and Node Inspection.
8. Evaluation & Benchmark Pipeline (Synthetic Datasets, Benchmarks, Comparisons, Reports).
9. Unified Dashboard Stats Aggregation.
"""

from pathlib import Path
import sys
import pytest
from fastapi.testclient import TestClient

# Ensure both md-studio and md-generator/src are on sys.path
STUDIO_DIR = Path(__file__).resolve().parent.parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()

if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from app import app
from services.document_service import document_service
from services.chat_service import chat_service
from services.evaluation_service import evaluation_service
from auth import USER_DIRECTORY


@pytest.fixture(scope="module")
def client():
    """Provides a FastAPI TestClient instance."""
    return TestClient(app)


# Sample Markdown with Table and Structured Content
SAMPLE_DOC_MD = """# Database Infrastructure Architecture

The primary database cluster runs PostgreSQL 15 on high-availability compute nodes.
All storage volumes are encrypted at rest with AES-256 keys.
The database cluster listens on port 5432 and enforces SSL certificates.

| Hostname | Role | IP Address | Port | Status |
|:---|:---|:---|:---|:---|
| db-node-01 | Primary | 10.0.1.20 | 5432 | Online |
| db-node-02 | Standby | 10.0.1.21 | 5432 | Syncing |
| db-node-03 | Standby | 10.0.1.22 | 5432 | Syncing |

Automated backups run every 6 hours and are replicated offsite.
Disaster recovery RTO is 15 minutes and RPO is 0 seconds.
"""


# -------------------------------------------------------------------------
# 1. Health & Root SPA
# -------------------------------------------------------------------------

def test_health_check(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["service"] == "md-studio"
    assert data["offline_mode"] is True


def test_index_page(client: TestClient):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Enterprise MD Studio" in resp.text
    assert "app-main" in resp.text


# -------------------------------------------------------------------------
# 2. Authentication & Multi-Tenant Authorization
# -------------------------------------------------------------------------

def test_auth_me_and_tenant_switching(client: TestClient):
    # Default user session
    client.post("/api/auth/switch-tenant", json={"tenant_id": "tenant-enterprise"})
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    data = resp.json()
    assert data["tenant_id"] == "tenant-enterprise"
    assert data["role"] == "admin"
    assert len(data["available_tenants"]) >= 2

    # Switch tenant to R&D lab
    resp_sw = client.post("/api/auth/switch-tenant", json={"tenant_id": "tenant-research"})
    assert resp_sw.status_code == 200
    assert resp_sw.json()["current_tenant"] == "tenant-research"
    assert resp_sw.json()["role"] == "analyst"

    # Verify session reflects switch
    resp_me = client.get("/api/auth/me")
    assert resp_me.json()["tenant_id"] == "tenant-research"

    # Switch back to enterprise
    client.post("/api/auth/switch-tenant", json={"tenant_id": "tenant-enterprise"})

    # Test invalid tenant header rejection
    resp_bad = client.get("/api/auth/me", headers={"X-Tenant-ID": "invalid-tenant-xyz"})
    assert resp_bad.status_code == 403

    # Test invalid switch rejection
    resp_bad_sw = client.post("/api/auth/switch-tenant", json={"tenant_id": "invalid-tenant-xyz"})
    assert resp_bad_sw.status_code == 400


# -------------------------------------------------------------------------
# 3. Document Ingestion, Retrieval, Chunks, and Tables
# -------------------------------------------------------------------------

def test_document_ingestion_and_retrieval(client: TestClient):
    payload = {
        "filename": "database_architecture.md",
        "content": SAMPLE_DOC_MD,
    }
    resp = client.post(
        "/api/documents/upload-text",
        json=payload,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "document" in data
    doc = data["document"]
    doc_id = doc["document_id"]
    assert len(doc_id) == 64  # SHA-256 hex
    assert doc["chunks_count"] > 0
    assert doc["tables_count"] == 1

    # List documents
    resp_list = client.get("/api/documents/", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_list.status_code == 200
    docs = resp_list.json()["documents"]
    assert any(d["document_id"] == doc_id for d in docs)

    # Get document details
    resp_detail = client.get(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_detail.status_code == 200
    detail = resp_detail.json()
    assert detail["document"]["document_id"] == doc_id
    assert len(detail["chunks"]) > 0
    assert len(detail["tables"]) == 1
    assert detail["tables"][0]["headers"] == ["Hostname", "Role", "IP Address", "Port", "Status"]

    # Ingestion validation errors
    resp_empty = client.post(
        "/api/documents/upload-text",
        json={"filename": "", "content": ""},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_empty.status_code == 400


def test_binary_file_upload_validation(client: TestClient):
    # Valid file upload
    files = {"file": ("cluster_notes.txt", b"Cluster notes: patch 15.3 applied.", "text/plain")}
    resp = client.post(
        "/api/documents/upload-file",
        files=files,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp.status_code == 200
    assert resp.json()["document"]["filename"] == "cluster_notes.txt"

    # Unsupported format rejection
    bad_files = {"file": ("malware.exe", b"MZbinarycontent", "application/octet-stream")}
    resp_bad = client.post(
        "/api/documents/upload-file",
        files=bad_files,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_bad.status_code == 415


# -------------------------------------------------------------------------
# 4. Multi-Tenant Isolation
# -------------------------------------------------------------------------

def test_tenant_isolation(client: TestClient):
    # Ingest document into tenant-enterprise
    payload = {
        "filename": "confidential_enterprise_roadmap.md",
        "content": "# Confidential Q4 Roadmap\n\nSecret enterprise plans strictly for enterprise tenant.",
    }
    resp = client.post(
        "/api/documents/upload-text",
        json=payload,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp.status_code == 200
    ent_doc_id = resp.json()["document"]["document_id"]

    # Query from tenant-research
    resp_res = client.get("/api/documents/", headers={"X-Tenant-ID": "tenant-research"})
    assert resp_res.status_code == 200
    res_doc_ids = [d["document_id"] for d in resp_res.json()["documents"]]
    assert ent_doc_id not in res_doc_ids

    # Direct access from tenant-research should return 404
    resp_direct = client.get(f"/api/documents/{ent_doc_id}", headers={"X-Tenant-ID": "tenant-research"})
    assert resp_direct.status_code == 404

    # Deletion attempt from tenant-research should return 404
    resp_del = client.delete(f"/api/documents/{ent_doc_id}", headers={"X-Tenant-ID": "tenant-research"})
    assert resp_del.status_code == 404


# -------------------------------------------------------------------------
# 5. RBAC Enforcement on Deletion
# -------------------------------------------------------------------------

def test_rbac_document_deletion(client: TestClient):
    payload = {
        "filename": "delete_target.md",
        "content": "# Temporary File\n\nThis document is meant to be deleted.",
    }
    resp = client.post(
        "/api/documents/upload-text",
        json=payload,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    doc_id = resp.json()["document"]["document_id"]

    # Attempt deletion as viewer role (tenant-compliance has viewer role)
    comp_token = USER_DIRECTORY["usr_compliance_01"]["token"]
    resp_view = client.delete(
        f"/api/documents/{doc_id}",
        headers={"Authorization": f"Bearer {comp_token}", "X-Tenant-ID": "tenant-compliance"}
    )
    assert resp_view.status_code in (403, 404)

    # Delete as admin role (tenant-enterprise has admin role)
    resp_admin = client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_admin.status_code == 200

    # Ensure document is gone
    resp_gone = client.get(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_gone.status_code == 404


# -------------------------------------------------------------------------
# 6. Conversational Chat Engine (Multi-Turn, Extractive, Citations)
# -------------------------------------------------------------------------

def test_chat_sessions_and_turns(client: TestClient):
    # Ensure database doc is present in tenant-enterprise
    client.post(
        "/api/documents/upload-text",
        json={"filename": "db_spec.md", "content": SAMPLE_DOC_MD},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )

    # 1. Create chat session
    resp_sess = client.post("/api/chat/sessions", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_sess.status_code == 200
    session_id = resp_sess.json()["session"]["session_id"]
    assert session_id.startswith("sess_")

    # 2. List sessions
    resp_list = client.get("/api/chat/sessions", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_list.status_code == 200
    assert any(s["session_id"] == session_id for s in resp_list.json()["sessions"])

    # 3. Execute chat turn
    turn_payload = {
        "query": "What port does the database cluster listen on?",
        "session_id": session_id,
        "mode": "EXTRACTIVE",
    }
    resp_turn = client.post(
        "/api/chat/turn",
        json=turn_payload,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_turn.status_code == 200
    turn_data = resp_turn.json()
    assert turn_data["session_id"] == session_id
    assert turn_data["mode"] == "extractive"
    assert "5432" in turn_data["answer"]
    assert len(turn_data["citations"]) > 0
    assert turn_data["latency_ms"] >= 0

    # 4. Empty query validation
    resp_bad = client.post(
        "/api/chat/turn",
        json={"query": "   ", "session_id": session_id},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_bad.status_code == 400

    # 5. Delete session
    resp_del = client.delete(f"/api/chat/sessions/{session_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_del.status_code == 200


# -------------------------------------------------------------------------
# 7. Knowledge Graph API
# -------------------------------------------------------------------------

def test_knowledge_graph_endpoints(client: TestClient):
    # Summary
    resp_sum = client.get("/api/graph/summary", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_sum.status_code == 200
    sum_data = resp_sum.json()
    assert "total_nodes" in sum_data
    assert "total_edges" in sum_data
    assert "node_types" in sum_data

    # Subgraph
    resp_sub = client.get("/api/graph/subgraph?limit=50", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_sub.status_code == 200
    sub_data = resp_sub.json()
    assert "nodes" in sub_data
    assert "edges" in sub_data

    # Non-existent node details
    resp_none = client.get("/api/graph/nodes/non_existent_node_id_404", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_none.status_code == 404

    # If nodes exist, test existing node details
    if sub_data["nodes"]:
        first_node_id = sub_data["nodes"][0]["node_id"]
        resp_node = client.get(f"/api/graph/nodes/{first_node_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
        assert resp_node.status_code == 200
        assert resp_node.json()["node_id"] == first_node_id


# -------------------------------------------------------------------------
# 8. Evaluation & Benchmark Pipeline
# -------------------------------------------------------------------------

def test_evaluation_benchmark_pipeline(client: TestClient):
    # Ingest document
    resp_doc = client.post(
        "/api/documents/upload-text",
        json={"filename": "eval_doc.md", "content": SAMPLE_DOC_MD},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    doc_id = resp_doc.json()["document"]["document_id"]

    # Generate synthetic dataset
    resp_gen = client.post(
        "/api/evaluation/datasets/synthetic",
        json={"document_id": doc_id, "name": "Synthetic Eval Suite", "max_samples": 5},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_gen.status_code == 200
    ds_data = resp_gen.json()["dataset"]
    dataset_id = ds_data["dataset_id"]
    assert ds_data["samples_count"] > 0

    # List datasets
    resp_ds_list = client.get("/api/evaluation/datasets", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_ds_list.status_code == 200
    assert any(d["dataset_id"] == dataset_id for d in resp_ds_list.json()["datasets"])

    # Run benchmark
    resp_run = client.post(
        "/api/evaluation/run",
        json={"dataset_id": dataset_id, "top_k": 3},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_run.status_code == 200
    run_data = resp_run.json()["run"]
    run_id = run_data["run_id"]
    assert "map" in run_data["aggregate_metrics"]
    assert "mrr" in run_data["aggregate_metrics"]

    # List runs
    resp_runs = client.get("/api/evaluation/runs", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_runs.status_code == 200
    assert any(r["run_id"] == run_id for r in resp_runs.json()["runs"])

    # Baseline comparison
    resp_comp = client.get(f"/api/evaluation/runs/{run_id}/comparison", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_comp.status_code == 200
    assert "has_regressions" in resp_comp.json()

    # Export report formats
    resp_md = client.get(f"/api/evaluation/runs/{run_id}/report?format=markdown", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_md.status_code == 200
    assert "# Benchmark Evaluation Report:" in resp_md.text

    resp_json = client.get(f"/api/evaluation/runs/{run_id}/report?format=json", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_json.status_code == 200
    assert "run_id" in resp_json.json()

    resp_csv = client.get(f"/api/evaluation/runs/{run_id}/report?format=csv", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_csv.status_code == 200
    assert "sample_id,query" in resp_csv.text


# -------------------------------------------------------------------------
# 9. Dashboard Stats Aggregation
# -------------------------------------------------------------------------

def test_dashboard_stats(client: TestClient):
    resp = client.get("/api/dashboard/stats", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp.status_code == 200
    stats = resp.json()
    assert stats["tenant_id"] == "tenant-enterprise"
    assert stats["documents"]["total_documents"] >= 1
    assert stats["documents"]["total_chunks"] >= 1
    assert stats["documents"]["total_tables"] >= 1
    assert "knowledge_graph" in stats
    assert "ai_chat" in stats
    assert "evaluation" in stats
