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
    assert "### References" not in data["answer"]


def test_chat_citations_pdf_word_ppt_page_numbers_images_and_popup_api(client, auth_headers):
    """Verify PDF/DOCX/PPTX chat citations carry page/slide numbers, images, metadata, and popup details API."""
    import io
    import zipfile

    # 1. Upload multi-page PDF-style markdown (.pdf) with embedded image reference + OCR
    pdf_md = (
        "# Document: architecture_guide.pdf\n\n"
        "## Page 1\n\nIntroduction to distributed gateway architecture.\n\n"
        "## Page 2\n\nZero-downtime rolling upgrades use blue-green cutover clusters.\n"
        "![Blue-Green Diagram](architecture_guide_preview.png)\n"
        "> [OCR: Active cluster routes 100 percent ingress via Envoy proxy.]\n\n"
        "## Page 3\n\nPost-upgrade verification runs health probes.\n"
    )
    r_pdf = client.post(
        "/api/documents/upload-file",
        files={"file": ("architecture_guide.pdf", io.BytesIO(pdf_md.encode("utf-8")), "application/pdf")},
        headers=auth_headers,
    )
    assert r_pdf.status_code == 200
    pdf_id = r_pdf.json()["document"]["document_id"]

    # 2. Upload Word (.docx) binary
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>Module 4: Concurrency Controls</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>ReentrantReadWriteLock permits multiple parallel reader threads safely.</w:t></w:r></w:p></w:body></w:document>',
        )
    r_docx = client.post(
        "/api/documents/upload-file",
        files={"file": ("concurrency_handbook.docx", io.BytesIO(docx_buf.getvalue()), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        headers=auth_headers,
    )
    assert r_docx.status_code == 200
    docx_id = r_docx.json()["document"]["document_id"]

    # 3. Upload PPTX (.pptx) binary
    pptx_buf = io.BytesIO()
    with zipfile.ZipFile(pptx_buf, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Overview Slide</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
        )
        zf.writestr(
            "ppt/slides/slide2.xml",
            '<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Settlement Architecture</a:t></a:r></a:p><a:p><a:r><a:t>Kafka partitions deliver deterministic ordering guarantees.</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
        )
    r_pptx = client.post(
        "/api/documents/upload-file",
        files={"file": ("deck_ordering.pptx", io.BytesIO(pptx_buf.getvalue()), "application/vnd.openxmlformats-officedocument.presentationml.presentation")},
        headers=auth_headers,
    )
    assert r_pptx.status_code == 200
    pptx_id = r_pptx.json()["document"]["document_id"]

    # Check PDF citation resolves Page 2, metadata, and preview image
    t_pdf = client.post(
        "/api/chat/turn",
        json={"query": "How do zero-downtime rolling upgrades work?", "document_id": pdf_id, "mode": "EXTRACTIVE"},
        headers=auth_headers,
    )
    assert t_pdf.status_code == 200
    pdf_cits = t_pdf.json()["citations"]
    assert len(pdf_cits) > 0
    c0 = pdf_cits[0]
    assert c0["location_type"] == "pdf"
    assert c0["page"] == 2
    assert c0["custom_metadata"]["page_label"] == "Page 2"
    assert len(c0["custom_metadata"]["images"]) >= 1

    # Verify popup chunk details API & tenant-scoped image serving
    chk_res = client.get(f"/api/documents/{pdf_id}/chunks/{c0['chunk_id']}", headers=auth_headers)
    assert chk_res.status_code == 200
    chk_data = chk_res.json()
    assert chk_data["location"]["page"] == 2
    assert chk_data["location"]["location_type"] == "pdf"
    assert "blue-green" in chk_data["chunk"]["full_content"].lower()
    assert len(chk_data["images"]) >= 1
    img_url = chk_data["images"][0]["url"]
    assert img_url is not None
    img_res = client.get(img_url, headers=auth_headers)
    assert img_res.status_code == 200
    assert img_res.headers["content-type"].startswith("image/")

    # Check Word (.docx) citation carries page & persists across session reload
    t_docx = client.post(
        "/api/chat/turn",
        json={"query": "What does ReentrantReadWriteLock permit?", "document_id": docx_id, "mode": "EXTRACTIVE"},
        headers=auth_headers,
    )
    assert t_docx.status_code == 200
    docx_data = t_docx.json()
    assert docx_data["citations"][0]["location_type"] == "docx"
    assert docx_data["citations"][0]["page"] >= 1
    assert "Page " in docx_data["citations"][0]["custom_metadata"]["page_label"]

    sess_reload = client.get(f"/api/chat/sessions/{docx_data['session_id']}", headers=auth_headers)
    assert sess_reload.status_code == 200
    reloaded_msgs = sess_reload.json()["messages"]
    assert reloaded_msgs[-1]["citations"][0]["location_type"] == "docx"
    assert reloaded_msgs[-1]["citations"][0]["page"] >= 1

    # Check PPTX citation carries slide number
    t_pptx = client.post(
        "/api/chat/turn",
        json={"query": "What do Kafka partitions deliver?", "document_id": pptx_id, "mode": "EXTRACTIVE"},
        headers=auth_headers,
    )
    assert t_pptx.status_code == 200
    pptx_cit = t_pptx.json()["citations"][0]
    assert pptx_cit["location_type"] == "pptx"
    assert pptx_cit["slide"] == 2
    assert pptx_cit["custom_metadata"]["page_label"] == "Slide 2"
    assert "### References" not in t_pdf.json()["answer"]
    assert "### References" not in docx_data["answer"]
    assert "### References" not in reloaded_msgs[-1]["content"]
    assert "### References" not in t_pptx.json()["answer"]

    # Verify /chat template renders clickable citation detail modal
    chat_html = client.get("/chat", headers=auth_headers).text
    assert 'id="citation-detail-modal"' in chat_html
    assert "openCitationModal" in client.get("/static/js/studio.js").text
