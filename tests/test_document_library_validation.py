from __future__ import annotations

"""End-to-End Operational Evaluation and Validation Test Suite:
Document Library, Single/Batch Ingestion, 7-Stage Pipeline Logs,
9-Artifact Inspection, Multi-Mode Search, and Grounded Multi-Turn RAG.

Validates the complete 10-point checklist:
1. Open Document Library and verify 14 existing documents
2. Upload one new PPTX document (15_Dealer_Settlement_and_Payouts.pptx)
3. Verify all seven pipeline stages in execution logs
4. Check generated Markdown and slide chunks
5. Check image OCR extraction
6. Verify vector and graph indexing
7. Test exact-match search
8. Test semantic search
9. Test image-based content retrieval
10. Test multi-document RAG with citations
"""

import io
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from app import app
from auth import token_manager
from config import UPLOAD_DIR
from services.document_service import document_service
import seed_onboarding


TEST_TENANT = "tenant-test-validation"


@pytest.fixture(scope="module")
def seeded_suite():
    """Ensures a clean 14-document state in isolated test tenant before testing."""
    from auth import create_tenant, DYNAMIC_TENANTS_CACHE, USER_DIRECTORY, STORAGE_DIR, get_all_tenants
    try:
        create_tenant(TEST_TENANT, name="Validation Test Tenant", role="admin")
    except ValueError:
        pass
    seed_onboarding.seed_tenant(TEST_TENANT)
    yield True
    # Cleanup after test suite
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


# Global store for the newly uploaded 15th document ID across tests
UPLOADED_DOC_ID: dict[str, str] = {}


# =========================================================================
# Step 1 / Item 1: Open Document Library & Verify 14 Existing Documents
# =========================================================================

def test_01_verify_14_existing_documents(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 1: Open Document Library and verify 14 existing documents are visible."""
    resp = client.get("/api/documents/", headers=auth_headers)
    assert resp.status_code == 200, f"Failed to list documents: {resp.text}"
    data = resp.json()
    docs = data.get("documents", [])

    assert len(docs) == 14, f"Expected exactly 14 documents in Document Library, got {len(docs)}"

    filenames = [d["filename"] for d in docs]
    expected_files = [
        "01_Dealer_Onboarding_Overview.pptx",
        "02_Dealer_KYC_Compliance.pptx",
        "03_PAN_Verification_Workflow.pptx",
        "04_Bank_Account_Validation_Penny_Drop.pptx",
        "05_GSTIN_Authentication_Rules.pptx",
        "06_Digital_Agreement_Signing.pptx",
        "07_Credit_Assessment_Limits.pptx",
        "08_ERP_Integration_Architecture.pptx",
        "09_Legacy_vs_New_Journey_Comparison.pptx",
        "10_API_Gateway_Specification.pptx",
        "11_Webhook_Notification_Service.pptx",
        "12_Field_Audit_Inspection_Flow.pptx",
        "13_Dealer_Portal_UI_Components.pptx",
        "14_Security_Token_Lifecycle.pptx",
    ]

    for expected in expected_files:
        assert expected in filenames, f"Document '{expected}' missing from Document Library"

    # Verify document library view route renders properly
    doc_view = client.get("/documents", headers=auth_headers)
    assert doc_view.status_code == 200
    assert "Document Library &amp; Batch Ingestion" in doc_view.text or "Document Library & Batch Ingestion" in doc_view.text


# =========================================================================
# Step 2 & 3 / Item 2 & 3: Upload PPTX & Verify 7 Pipeline Stages
# =========================================================================

def test_02_upload_new_pptx_document(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 2: Upload one new PPTX document (15_Dealer_Settlement_and_Payouts.pptx)."""
    pptx_bytes = seed_onboarding.build_pptx_bytes(seed_onboarding.UPLOAD_CANDIDATE_15[1])
    files = {"file": ("15_Dealer_Settlement_and_Payouts.pptx", pptx_bytes, "application/vnd.openxmlformats-officedocument.presentationml.presentation")}

    # We omit Content-Type header from auth_headers so requests/testclient generates multipart boundary
    upload_headers = {k: v for k, v in auth_headers.items() if k.lower() != "content-type"}

    resp = client.post("/api/documents/upload", files=files, headers=upload_headers)
    assert resp.status_code == 200, f"Upload failed: {resp.text}"
    res_data = resp.json()

    assert "document" in res_data
    doc = res_data["document"]
    assert doc["filename"] == "15_Dealer_Settlement_and_Payouts.pptx"
    assert doc["file_type"] == "pptx"
    assert doc["status"] == "processed"
    assert doc["chunks_count"] >= 5

    UPLOADED_DOC_ID["id"] = doc["document_id"]

    # Verify Document Library now has 15 documents
    list_resp = client.get("/api/documents/", headers=auth_headers)
    assert len(list_resp.json()["documents"]) == 15


def test_03_verify_all_seven_pipeline_stages(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 3: Verify execution of all pipeline stages in step logs."""
    doc_id = UPLOADED_DOC_ID["id"]
    resp = client.get(f"/api/documents/{doc_id}/logs", headers=auth_headers)
    assert resp.status_code == 200, f"Failed to get step logs: {resp.text}"
    data = resp.json()

    logs = data.get("processing_logs", [])
    assert len(logs) >= 7, f"Expected at least 7 pipeline stages, found {len(logs)}"

    stage_names = [l["step_name"] for l in logs]
    expected_stages = [
        "Validation & Security",
        "Format Conversion",
        "OCR & Image Enrichment",
        "Structural Table Parsing",
        "Hierarchical Chunking",
        "Vector & Keyword Indexing",
        "Knowledge Graph Reconciliation",
    ]

    for expected in expected_stages:
        assert any(expected.lower() in s.lower() for s in stage_names), f"Pipeline stage '{expected}' missing from execution logs"


# =========================================================================
# Step 4 / Items 4, 5, 6: Verify All 9 Generated Artifacts
# =========================================================================

def test_04_check_generated_markdown_and_slide_chunks(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 4: Check generated Markdown and standalone slide chunks."""
    doc_id = UPLOADED_DOC_ID["id"]
    resp = client.get(f"/api/documents/{doc_id}/artifacts", headers=auth_headers)
    assert resp.status_code == 200
    artifacts = resp.json()

    # 1. Markdown
    assert "markdown" in artifacts
    md_art = artifacts["markdown"]
    assert md_art["total_slides"] >= 5
    assert "Daily settlement cutoff occurs at 18:00 IST." in md_art["content"]

    # 3. Slide Chunks
    assert "page_chunks" in artifacts
    slide_chunks = artifacts["page_chunks"]
    assert len(slide_chunks) >= 5
    slide_numbers = {c["slide_number"] for c in slide_chunks}
    assert 2 in slide_numbers, "Slide 2 chunk missing"
    assert 3 in slide_numbers, "Slide 3 chunk missing"


def test_05_check_image_ocr_extraction(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 5: Check image OCR extraction."""
    doc_id = UPLOADED_DOC_ID["id"]
    resp = client.get(f"/api/documents/{doc_id}/artifacts", headers=auth_headers)
    assert resp.status_code == 200
    artifacts = resp.json()

    # 2. Extracted Visual Assets & OCR
    assert "images" in artifacts
    images = artifacts["images"]
    assert len(images) >= 1, "Expected extracted image with OCR text"
    ocr_texts = " ".join(img.get("ocr_text", "") for img in images)
    assert "SETTLEMENT NODE DIRECT ESCROW DISBURSEMENT" in ocr_texts


def test_06_verify_vector_and_graph_indexing(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 6: Verify vector and graph indexing artifacts."""
    doc_id = UPLOADED_DOC_ID["id"]
    resp = client.get(f"/api/documents/{doc_id}/artifacts", headers=auth_headers)
    assert resp.status_code == 200
    artifacts = resp.json()

    # 4. Semantic Chunks
    assert "semantic_chunks" in artifacts
    assert len(artifacts["semantic_chunks"]) >= 5

    # 5. Embeddings
    assert "embeddings" in artifacts
    emb = artifacts["embeddings"]
    assert emb["dimension"] == 384
    assert emb["count"] >= 5
    assert len(emb["sample_vector_preview"]) >= 3

    # 6. Vector Index
    assert "vector_index" in artifacts
    vi = artifacts["vector_index"]
    assert vi["indexed_records"] >= 5
    assert vi["metric"] == "Cosine Similarity"

    # 7. Knowledge Graph
    assert "knowledge_graph" in artifacts
    kg = artifacts["knowledge_graph"]
    assert kg["total_entities"] >= 1

    # 8. Pipeline Manifest
    assert "pipeline_manifest" in artifacts
    assert artifacts["pipeline_manifest"]["status"] == "processed"

    # 9. File Linkage Manifest
    assert "file_linkage_manifest" in artifacts
    flm = artifacts["file_linkage_manifest"]
    assert len(flm["linked_chunks"]) >= 5
    assert len(flm["linked_images"]) >= 1


# =========================================================================
# Step 5 / Items 7, 8, 9: Test Multi-Mode Document Search
# =========================================================================

def test_07_test_exact_match_search(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 7: Test exact-match search."""
    q = "Daily settlement cutoff occurs at 18:00 IST."
    resp = client.get(f"/api/documents/search?query={q}&mode=exact", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    results = data.get("results", []) if isinstance(data, dict) else data
    assert len(results) > 0, "Exact match search returned 0 results"

    top = results[0]
    assert top["score"] == 1.0
    assert top["match_type"] == "exact_match"
    assert top["filename"] == "15_Dealer_Settlement_and_Payouts.pptx"
    assert top["slide_number"] == 2
    assert "Daily settlement cutoff occurs at 18:00 IST." in top["snippet"]


def test_08_test_semantic_concept_search(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 8: Test semantic search."""
    q = "What are the fraud prevention thresholds for dealer disbursements?"
    resp = client.get(f"/api/documents/search?query={q}&mode=semantic", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    results = data.get("results", []) if isinstance(data, dict) else data
    assert len(results) > 0

    top = results[0]
    assert top["filename"] == "15_Dealer_Settlement_and_Payouts.pptx"
    assert "fraud prevention thresholds" in top["snippet"].lower() or "2.5 sigma" in top["snippet"].lower()


def test_09_test_image_based_content_retrieval(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 9: Test image-based content retrieval."""
    # Search for OCR text inside 15_Dealer_Settlement_and_Payouts.pptx
    q1 = "SETTLEMENT NODE DIRECT ESCROW DISBURSEMENT"
    resp1 = client.get(f"/api/documents/search?query={q1}&mode=image", headers=auth_headers)
    assert resp1.status_code == 200
    data1 = resp1.json()
    res1 = data1.get("results", []) if isinstance(data1, dict) else data1
    assert len(res1) > 0
    assert res1[0]["filename"] == "15_Dealer_Settlement_and_Payouts.pptx"
    assert res1[0]["slide_number"] == 5

    # Search for OCR text inside 03_PAN_Verification_Workflow.pptx
    q2 = "ABCDE1234F"
    resp2 = client.get(f"/api/documents/search?query={q2}&mode=image", headers=auth_headers)
    assert resp2.status_code == 200
    data2 = resp2.json()
    res2 = data2.get("results", []) if isinstance(data2, dict) else data2
    assert len(res2) > 0
    assert res2[0]["filename"] == "03_PAN_Verification_Workflow.pptx"


def test_search_slide_specific_and_multi_document(client: TestClient, auth_headers: dict[str, str]):
    """Tests slide-specific and multi-document hybrid search."""
    # Slide specific query
    resp_slide = client.get("/api/documents/search?query=Reconciliation Dashboard Slide 4&mode=slide", headers=auth_headers)
    assert resp_slide.status_code == 200
    data_slide = resp_slide.json()
    res_slide = data_slide.get("results", []) if isinstance(data_slide, dict) else data_slide
    assert len(res_slide) > 0
    assert any(r["slide_number"] == 4 for r in res_slide)

    # Multi-document search query
    resp_multi = client.get("/api/documents/search?query=Aadhaar e-Sign digital agreement and KYC compliance&mode=hybrid", headers=auth_headers)
    assert resp_multi.status_code == 200
    data_multi = resp_multi.json()
    multi_results = data_multi.get("results", []) if isinstance(data_multi, dict) else data_multi
    assert len(multi_results) >= 2
    matching_filenames = {r["filename"] for r in multi_results}
    assert "06_Digital_Agreement_Signing.pptx" in matching_filenames or "02_Dealer_KYC_Compliance.pptx" in matching_filenames or "01_Dealer_Onboarding_Overview.pptx" in matching_filenames


# =========================================================================
# Step 6 / Item 10: Test Conversational Multi-Turn RAG with Citations
# =========================================================================

def test_10_test_chat_rag_all_five_queries(client: TestClient, auth_headers: dict[str, str]):
    """Validation Item 10: Test multi-document RAG across all 5 verification queries with slide citations."""
    queries = [
        ("Summarize this document.", "01_Dealer_Onboarding_Overview.pptx"),
        ("Explain the dealer onboarding process.", "01_Dealer_Onboarding_Overview.pptx"),
        ("What API changes are required?", "10_API_Gateway_Specification.pptx"),
        ("Compare the old and new onboarding journeys.", "09_Legacy_vs_New_Journey_Comparison.pptx"),
        ("Which document contains PAN verification changes?", "03_PAN_Verification_Workflow.pptx"),
    ]

    session_id = None

    for query_text, expected_doc_in_citations in queries:
        turn_payload = {
            "query": query_text,
            "session_id": session_id,
            "mode": "EXTRACTIVE",
        }
        resp = client.post("/api/chat/turn", json=turn_payload, headers=auth_headers)
        assert resp.status_code == 200, f"Chat turn failed for query '{query_text}': {resp.text}"
        data = resp.json()

        session_id = data["session_id"]
        answer = data["answer"]
        citations = data["citations"]

        assert len(answer) > 20, f"Expected non-empty answer for '{query_text}'"
        assert len(citations) > 0, f"Expected citations for '{query_text}'"

        # Verify that expected document appears in grounded citations
        citation_uris = [c.get("source_uri") or c.get("document_id") for c in citations]
        assert any(expected_doc_in_citations in str(uri) for uri in citation_uris), (
            f"Query '{query_text}' failed to cite '{expected_doc_in_citations}'. Citations returned: {citation_uris}"
        )

        # Verify that slide references are present in citations
        has_slide_ref = any(c.get("slide") is not None for c in citations)
        assert has_slide_ref, f"Expected at least one slide number in citations for query '{query_text}'"
