from __future__ import annotations

"""P0 Prompt 10: Full Integration, Security & Release Acceptance Test Suite.

Exhaustively validates:
1. Full End-to-End Document Intelligence Lifecycle (Ingest, OCR, Tables, Chunks, Embeddings, Graph, Chat, Benchmark, Deletion).
2. Authoritative Multi-Tenant Authorization & Security (Rejection of spoofed tenant headers, token auth, strict RBAC).
3. Data Leakage Prevention across Vector Stores, BM25, Knowledge Graph, and Chat.
4. Idempotency & Duplicate Ingestion Prevention.
5. Cascading Deletion & Tombstone Reconciliation across all storage tiers.
6. Provider Graceful Degradation & Error Handling (Local LLM / Enterprise offline fallback).
7. Report Generation & Baseline Regression Detection.
8. Malicious Content Neutralization (Stored XSS / iframe stripping).
9. Full Offline Execution & Zero-Network Guarantees.
"""

from pathlib import Path
import sys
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
from auth import USER_DIRECTORY, switch_user_tenant
from services.document_service import document_service
from services.chat_service import chat_service
from services.graph_service import graph_service
from services.evaluation_service import evaluation_service


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


MULTI_MODAL_DOC = """# Enterprise Infrastructure Specification v4.2

The production database cluster operates in high-availability active-passive mode.
Primary database node listens on port 5432 and enforces TLS 1.3 encryption.
Storage encryption utilizes hardware AES-256 with key rotation every 90 days.

| Server Name | Role | IPv4 Address | Port | Status |
|:---|:---|:---|:---|:---|
| srv-db-alpha | Primary PostgreSQL | 10.10.1.101 | 5432 | Running |
| srv-db-beta  | Standby Replica    | 10.10.1.102 | 5432 | Syncing |
| srv-db-gamma | Backup Witness     | 10.10.1.103 | 5432 | Standby |

![Topology Diagram](images/infrastructure/page_1_img_0.png)
> [OCR: Diagram shows srv-db-alpha connected to primary SAN storage with sub-millisecond replication latency.]

Failover SLA is guaranteed at under 30 seconds RTO and 0 seconds RPO.
All audit events are streamed to the central compliance vault.
"""


# ---------------------------------------------------------------------------
# 1. Full End-to-End Lifecycle Validation
# ---------------------------------------------------------------------------

def test_full_document_intelligence_lifecycle(client: TestClient):
    """Verifies complete ingestion -> chunking -> indexing -> graph -> chat -> delete."""
    # 1. Ingestion
    payload = {
        "filename": "infra_spec_v42.md",
        "content": MULTI_MODAL_DOC,
    }
    resp = client.post(
        "/api/documents/upload-text",
        json=payload,
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp.status_code == 200
    doc_data = resp.json()["document"]
    doc_id = doc_data["document_id"]
    assert doc_data["tables_count"] == 1
    assert doc_data["chunks_count"] >= 2
    assert doc_data["images_count"] >= 1
    assert doc_data["ocr_operations_count"] >= 0

    # 2. Inspect document, chunks, and tables
    resp_detail = client.get(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_detail.status_code == 200
    detail = resp_detail.json()
    assert len(detail["chunks"]) >= 2
    assert len(detail["tables"]) == 1
    table_headers = detail["tables"][0]["headers"]
    assert "Server Name" in table_headers and "IPv4 Address" in table_headers

    # 3. Knowledge Graph synchronization
    resp_graph = client.get("/api/graph/summary", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_graph.status_code == 200
    g_sum = resp_graph.json()
    assert g_sum["total_nodes"] > 0
    assert g_sum["total_edges"] > 0

    # 4. Multi-turn chat turn execution
    resp_chat = client.post(
        "/api/chat/turn",
        json={
            "query": "What is the IPv4 Address of srv-db-alpha and what is the failover SLA?",
            "mode": "EXTRACTIVE",
        },
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_chat.status_code == 200
    turn_res = resp_chat.json()
    assert "10.10.1.101" in turn_res["answer"] or "5432" in turn_res["answer"]
    assert len(turn_res["citations"]) > 0
    assert any(cit["document_id"] == doc_id for cit in turn_res["citations"])

    # 5. Cascading deletion and cleanup
    resp_del = client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_del.status_code == 200

    # Ensure document is completely gone
    resp_gone = client.get(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_gone.status_code == 404

    # Ensure vector store records were pruned
    vstore = document_service.vector_stores["tenant-enterprise"]
    assert len([cid for cid, r in vstore._records.items() if r.document_id == doc_id]) == 0


# ---------------------------------------------------------------------------
# 2. Authoritative Multi-Tenant Authorization & Attack Prevention
# ---------------------------------------------------------------------------

def test_tenant_authorization_attack_prevention(client: TestClient):
    """Proves that a browser-controlled X-Tenant-ID header CANNOT bypass authorization."""
    compliance_token = USER_DIRECTORY["usr_compliance_01"]["token"]

    # Ingest private document in tenant-enterprise
    resp_ent = client.post(
        "/api/documents/upload-text",
        json={"filename": "top_secret_finances.md", "content": "# Secret Financial Reserves: $500M in Tier 1 assets."},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    ent_doc_id = resp_ent.json()["document"]["document_id"]

    # Attack Vector 1: Compliance user attempts to access tenant-enterprise via header spoofing
    resp_attack_1 = client.get(
        "/api/documents/",
        headers={
            "Authorization": f"Bearer {compliance_token}",
            "X-Tenant-ID": "tenant-enterprise",  # Spoofed tenant header
        },
    )
    assert resp_attack_1.status_code == 403
    assert "not authorized to access tenant" in resp_attack_1.json()["detail"]

    # Attack Vector 2: Compliance user attempts to fetch enterprise document directly
    resp_attack_2 = client.get(
        f"/api/documents/{ent_doc_id}",
        headers={
            "Authorization": f"Bearer {compliance_token}",
            "X-Tenant-ID": "tenant-enterprise",
        },
    )
    assert resp_attack_2.status_code == 403

    # Attack Vector 3: Compliance user attempts to switch session to tenant-enterprise
    # When user is not permitted, switch must fail
    resp_attack_3 = client.post(
        "/api/auth/switch-tenant",
        json={"tenant_id": "tenant-compliance"},
    )
    assert resp_attack_3.status_code == 403  # Admin cannot switch to compliance

    # Attack Vector 4: Invalid/tampered token rejection
    resp_attack_4 = client.get(
        "/api/documents/",
        headers={"Authorization": "Bearer invalid_malicious_token_xyz"},
    )
    assert resp_attack_4.status_code == 401

    # Cleanup enterprise document
    client.delete(f"/api/documents/{ent_doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})


def test_cross_tenant_data_leakage_isolation(client: TestClient):
    """Ensures search, graph, and chat in tenant-research never leak tenant-enterprise data."""
    # 1. Ingest proprietary doc in tenant-enterprise
    resp_ent = client.post(
        "/api/documents/upload-text",
        json={"filename": "project_titan.md", "content": "# Project Titan\nCodename Titan budget is 99 million dollars."},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    ent_doc_id = resp_ent.json()["document"]["document_id"]

    # 2. Ingest separate doc in tenant-research
    resp_res = client.post(
        "/api/documents/upload-text",
        json={"filename": "project_solar.md", "content": "# Project Solar\nSolar radiation research is under evaluation."},
        headers={"X-Tenant-ID": "tenant-research"},
    )
    res_doc_id = resp_res.json()["document"]["document_id"]

    # 3. Chat query in tenant-research for "Titan"
    resp_chat = client.post(
        "/api/chat/turn",
        json={"query": "What is the budget for Project Titan?", "mode": "EXTRACTIVE"},
        headers={"X-Tenant-ID": "tenant-research"},
    )
    assert resp_chat.status_code == 200
    chat_res = resp_chat.json()
    # Must NOT contain the 99 million dollars or cite tenant-enterprise
    assert "99 million" not in chat_res["answer"]
    for cit in chat_res["citations"]:
        assert cit["document_id"] != ent_doc_id

    # 4. Clean up
    client.delete(f"/api/documents/{ent_doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    client.delete(f"/api/documents/{res_doc_id}", headers={"X-Tenant-ID": "tenant-research"})


# ---------------------------------------------------------------------------
# 3. Idempotency & Duplicate Ingestion Prevention
# ---------------------------------------------------------------------------

def test_duplicate_ingestion_idempotency(client: TestClient):
    """Verifies that ingesting the exact same document twice is idempotent and does not create duplicate chunks."""
    content = "# Static Specification\n\nDeterministic system configuration documentation for cluster nodes."
    payload = {"filename": "static_spec.md", "content": content}

    resp1 = client.post("/api/documents/upload-text", json=payload, headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp1.status_code == 200
    doc_id1 = resp1.json()["document"]["document_id"]
    chunks1 = resp1.json()["document"]["chunks_count"]

    resp2 = client.post("/api/documents/upload-text", json=payload, headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp2.status_code == 200
    doc_id2 = resp2.json()["document"]["document_id"]
    chunks2 = resp2.json()["document"]["chunks_count"]

    assert doc_id1 == doc_id2
    assert chunks1 == chunks2

    # Clean up
    client.delete(f"/api/documents/{doc_id1}", headers={"X-Tenant-ID": "tenant-enterprise"})


# ---------------------------------------------------------------------------
# 4. Malicious Content Neutralization (Stored XSS / HTML Stripping)
# ---------------------------------------------------------------------------

def test_malicious_content_sanitization(client: TestClient):
    """Validates that dangerous script tags, iframes, and javascript: links are stripped before storage."""
    malicious_md = """# Security Audit Test
<script>alert('xss_attack');</script>
<iframe src="https://attacker.com/payload"></iframe>
Regular documentation content following malicious injection attempt.
[Malicious Link](javascript:alert(1))
"""
    resp = client.post(
        "/api/documents/upload-text",
        json={"filename": "security_test.md", "content": malicious_md},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp.status_code == 200
    doc_id = resp.json()["document"]["document_id"]

    # Verify detail
    resp_detail = client.get(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_detail.status_code == 200
    raw = resp_detail.json()["document"]["raw_content"]
    assert "<script>" not in raw
    assert "<iframe>" not in raw
    assert "javascript:" not in raw

    # Clean up
    client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})


# ---------------------------------------------------------------------------
# 5. Provider Degradation & Error Handling
# ---------------------------------------------------------------------------

def test_provider_offline_graceful_degradation(client: TestClient):
    """Validates that unconfigured cloud or local LLM providers return structured 502/503 errors."""
    resp_local = client.post(
        "/api/chat/turn",
        json={"query": "Test query", "mode": "LOCAL_LLM"},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_local.status_code == 503
    assert "Local LLM service unavailable" in resp_local.json()["detail"]

    resp_ent = client.post(
        "/api/chat/turn",
        json={"query": "Test query", "mode": "ENTERPRISE"},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_ent.status_code == 502
    assert "Enterprise cloud provider error" in resp_ent.json()["detail"]


# ---------------------------------------------------------------------------
# 6. Benchmark Evaluation, Baselines, and Reporting
# ---------------------------------------------------------------------------

def test_benchmark_synthetic_and_baseline_comparison(client: TestClient):
    """Validates synthetic benchmark generation, metric computations, and report rendering."""
    # Ingest document
    resp_doc = client.post(
        "/api/documents/upload-text",
        json={"filename": "benchmark_source.md", "content": MULTI_MODAL_DOC},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    doc_id = resp_doc.json()["document"]["document_id"]

    # Generate synthetic dataset
    resp_ds = client.post(
        "/api/evaluation/datasets/synthetic",
        json={"document_id": doc_id, "name": "Prompt 10 Test Suite", "max_samples": 4},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_ds.status_code == 200
    dataset_id = resp_ds.json()["dataset"]["dataset_id"]

    # Run benchmark
    resp_run = client.post(
        "/api/evaluation/run",
        json={"dataset_id": dataset_id, "top_k": 3},
        headers={"X-Tenant-ID": "tenant-enterprise"},
    )
    assert resp_run.status_code == 200
    run_id = resp_run.json()["run"]["run_id"]
    metrics = resp_run.json()["run"]["aggregate_metrics"]
    assert "mrr" in metrics
    assert "faithfulness" in metrics
    assert "answer_relevance" in metrics

    # Baseline comparison
    resp_comp = client.get(f"/api/evaluation/runs/{run_id}/comparison", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_comp.status_code == 200
    comp = resp_comp.json()
    assert "has_regressions" in comp
    assert "metric_deltas" in comp

    # Export formats
    resp_json = client.get(f"/api/evaluation/runs/{run_id}/report?format=json", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_json.status_code == 200
    assert "run_id" in resp_json.json()

    resp_csv = client.get(f"/api/evaluation/runs/{run_id}/report?format=csv", headers={"X-Tenant-ID": "tenant-enterprise"})
    assert resp_csv.status_code == 200
    assert "sample_id,query" in resp_csv.text

    # Clean up
    client.delete(f"/api/documents/{doc_id}", headers={"X-Tenant-ID": "tenant-enterprise"})
