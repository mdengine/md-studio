from __future__ import annotations

"""Verification Test Suite for Prompt 13:
Tailwind CSS Pages, Multi-Document Batch Upload, Step-by-Step Logs,
Format Extensibility (PDF, DOCX, PPTX, XLSX, Images, CSV),
Knowledge Graph Node Inspector, and Dynamic Tenant Creation.
"""

import io
import json
import zipfile
import pytest
from fastapi.testclient import TestClient

from app import app
from auth import STORAGE_DIR, get_all_tenants, token_manager
from services.document_service import document_service


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def auth_headers():
    token = token_manager.create_token(user_id="usr_admin_01", tenant_id="tenant-enterprise", role="admin")
    return {
        "Authorization": f"Bearer {token}",
        "X-Tenant-ID": "tenant-enterprise",
    }


def test_all_html_page_routes_and_tailwind(client, auth_headers):
    """Verifies that each menu functionality has its own distinct HTML page styled with Tailwind CSS."""
    routes = [
        ("/", "Enterprise MD Studio"),
        ("/dashboard", "Dashboard & Overview"),
        ("/documents", "Documents & Batch Pipeline"),
        ("/graph", "Knowledge Graph Explorer"),
        ("/chat", "Conversational AI Chat Engine"),
        ("/evaluation", "Evaluation & Benchmark"),
        ("/tenants", "Tenants & Access Control"),
        ("/settings", "Engine & Security Settings"),
    ]

    for route, expected_title in routes:
        resp = client.get(route, headers=auth_headers)
        assert resp.status_code == 200, f"Route {route} failed with status {resp.status_code}"
        assert "cdn.tailwindcss.com" in resp.text, f"Tailwind CSS CDN missing from {route}"
        assert expected_title in resp.text, f"Expected title '{expected_title}' not found in {route}"
        assert "app-main" in resp.text, f"Expected layout container 'app-main' in {route}"


def test_batch_document_upload_and_step_logs(client, auth_headers):
    """Verifies uploading multiple documents in batch with validation and step log capture."""
    file1_content = b"# Document Alpha\n\nAlpha specification text with details.\n"
    file2_content = b"header1,header2,header3\nval1,val2,val3\nval4,val5,val6\n"
    file3_content = b"# Document Gamma\n\n| Item | Cost |\n| --- | --- |\n| Widget | 100 |\n"

    files = [
        ("files", ("alpha.md", io.BytesIO(file1_content), "text/markdown")),
        ("files", ("beta.csv", io.BytesIO(file2_content), "text/csv")),
        ("files", ("gamma.md", io.BytesIO(file3_content), "text/markdown")),
    ]

    resp = client.post("/api/documents/upload-batch", headers=auth_headers, files=files)
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 3
    assert data["succeeded"] == 3
    assert data["failed"] == 0
    assert len(data["results"]) == 3

    # Verify step logs on each result
    for res in data["results"]:
        assert res["status"] == "succeeded"
        logs = res["processing_logs"]
        assert len(logs) >= 5, "Expected step-by-step logs recorded during ingestion"
        step_names = [l["step_name"] for l in logs]
        assert "Validation & Security" in step_names
        assert "Format Conversion" in step_names


def test_step_logs_endpoint(client, auth_headers):
    """Verifies GET /api/documents/{document_id}/logs returns audit trail."""
    content = "# Audit Specification\n\nVerifying step by step audit log recording."
    up_resp = client.post(
        "/api/documents/upload-text",
        headers=auth_headers,
        json={"filename": "audit_spec.md", "content": content},
    )
    assert up_resp.status_code == 200
    doc_id = up_resp.json()["document"]["document_id"]

    logs_resp = client.get(f"/api/documents/{doc_id}/logs", headers=auth_headers)
    assert logs_resp.status_code == 200
    logs_data = logs_resp.json()
    assert logs_data["document_id"] == doc_id
    assert logs_data["filename"] == "audit_spec.md"
    assert logs_data["status"] == "processed"
    
    logs = logs_data["processing_logs"]
    assert len(logs) >= 5
    # Confirm timestamps and messages
    for l in logs:
        assert "step_number" in l
        assert "step_name" in l
        assert "status" in l
        assert "message" in l
        assert "timestamp" in l


def test_multi_format_binary_conversion():
    """Verifies pure-python conversion of DOCX, PPTX, XLSX, and CSV into structured Markdown."""
    # 1. DOCX Mock Zip
    docx_buf = io.BytesIO()
    with zipfile.ZipFile(docx_buf, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Project Architecture</w:t></w:r></w:p>'
            '<w:p><w:r><w:t>Offline zero-AI intelligence pipeline.</w:t></w:r></w:p></w:body></w:document>',
        )
    md_docx, info_docx = document_service.convert_binary_to_markdown("architecture.docx", docx_buf.getvalue())
    assert "Project Architecture" in md_docx
    assert "Offline zero-AI intelligence pipeline." in md_docx

    # 2. PPTX Mock Zip
    pptx_buf = io.BytesIO()
    with zipfile.ZipFile(pptx_buf, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<?xml version="1.0" encoding="UTF-8"?><p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Executive Briefing</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>',
        )
    md_pptx, info_pptx = document_service.convert_binary_to_markdown("briefing.pptx", pptx_buf.getvalue())
    assert "## Slide 1" in md_pptx
    assert "Executive Briefing" in md_pptx
    assert "<!-- slide -->" in md_pptx

    # 3. XLSX Mock Zip
    xlsx_buf = io.BytesIO()
    with zipfile.ZipFile(xlsx_buf, "w") as zf:
        zf.writestr(
            "xl/sharedStrings.xml",
            '<?xml version="1.0" encoding="UTF-8"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<si><t>Quarter</t></si><si><t>Revenue</t></si><si><t>Q1</t></si><si><t>$1M</t></si></sst>',
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData>'
            '<row><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
            '<row><c t="s"><v>2</v></c><c t="s"><v>3</v></c></row>'
            '</sheetData></worksheet>',
        )
    md_xlsx, info_xlsx = document_service.convert_binary_to_markdown("finance.xlsx", xlsx_buf.getvalue())
    assert "| Quarter | Revenue |" in md_xlsx
    assert "| Q1 | $1M |" in md_xlsx

    # 4. CSV File
    csv_bytes = b"Region,Headcount,Budget\nNorth,120,500000\nSouth,85,350000\n"
    md_csv, info_csv = document_service.convert_binary_to_markdown("teams.csv", csv_bytes)
    assert "| Region | Headcount | Budget |" in md_csv
    assert "| North | 120 | 500000 |" in md_csv


def test_knowledge_graph_node_details_endpoint(client, auth_headers):
    """Verifies that knowledge graph nodes can be retrieved with their full details, properties, and edges."""
    doc_text = """# Microservices Architecture
The Authentication Service connects to the PostgreSQL Database.
The API Gateway routes traffic to the Payment Service.
"""
    client.post(
        "/api/documents/upload-text",
        headers=auth_headers,
        json={"filename": "services.md", "content": doc_text},
    )

    # Get subgraph nodes
    subgraph_resp = client.get("/api/graph/subgraph", headers=auth_headers)
    assert subgraph_resp.status_code == 200
    subgraph_data = subgraph_resp.json()
    assert len(subgraph_data["nodes"]) > 0

    first_node = subgraph_data["nodes"][0]
    node_id = first_node["node_id"]

    # Request detailed node info
    node_resp = client.get(f"/api/graph/nodes/{node_id}", headers=auth_headers)
    assert node_resp.status_code == 200
    node_details = node_resp.json()
    assert node_details["node_id"] == node_id
    assert "name" in node_details
    assert "entity_type" in node_details
    assert "qualified_name" in node_details
    assert "properties" in node_details
    assert "incoming_edges" in node_details
    assert "outgoing_edges" in node_details


def test_tenant_creation_and_disk_persistence(client, auth_headers):
    """Verifies dynamic tenant creation, disk persistence, and RBAC authorization."""
    import secrets
    unique_suffix = secrets.token_hex(4)
    target_tenant_id = f"tenant-fin-{unique_suffix}"
    new_tenant_payload = {
        "tenant_id": target_tenant_id,
        "name": f"Finance & Global Operations {unique_suffix}",
        "description": "Financial reports and tax intelligence",
        "role": "admin",
    }

    create_resp = client.post("/api/auth/tenants", headers=auth_headers, json=new_tenant_payload)
    assert create_resp.status_code == 200
    created = create_resp.json()["tenant"]
    assert created["tenant_id"] == target_tenant_id
    assert created["name"] == new_tenant_payload["name"]

    # Verify listed in GET /api/auth/tenants
    list_resp = client.get("/api/auth/tenants", headers=auth_headers)
    assert list_resp.status_code == 200
    all_tenants = list_resp.json()["tenants"]
    tenant_ids = [t["tenant_id"] for t in all_tenants]
    assert target_tenant_id in tenant_ids

    # Verify switching context to newly created tenant
    switch_resp = client.post(
        "/api/auth/switch-tenant",
        headers=auth_headers,
        json={"tenant_id": target_tenant_id},
    )
    assert switch_resp.status_code == 200
    assert switch_resp.json()["current_tenant"] == target_tenant_id

    # Verify persisted on disk in STORAGE_DIR / tenants.json
    tenants_file = STORAGE_DIR / "tenants.json"
    assert tenants_file.exists()
    disk_tenants = json.loads(tenants_file.read_text(encoding="utf-8"))
    assert any(t.get("tenant_id") == target_tenant_id for t in disk_tenants)


def test_chat_page_side_by_side_layout_and_collapsible_sessions(client, auth_headers):
    """Verifies that the Chat UI has a side-by-side horizontal layout, collapsible sessions list,

    and that the right-side chat section remains visible and responsive when toggled.
    """
    resp = client.get("/chat", headers=auth_headers)
    assert resp.status_code == 200
    html = resp.text

    # Main container must enforce flex-row for side-by-side sessions and chat area
    assert "chat-layout" in html
    assert "flex-row" in html
    assert "flex-direction: row" in html

    # Side-by-side components
    assert 'id="chat-sessions-sidebar"' in html
    assert 'id="chat-main-section"' in html
    assert 'id="chat-stream"' in html
    assert 'id="chat-user-input"' in html

    # Toggle & collapse controls
    assert 'id="btn-toggle-sessions"' in html
    assert 'id="btn-floating-open-sessions"' in html
    assert "Studio.toggleChatSidebar()" in html

