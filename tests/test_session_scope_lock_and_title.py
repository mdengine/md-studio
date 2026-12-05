from __future__ import annotations

"""Tests for chat session scope locking, per-session scope display, and auto/editable titles."""

from pathlib import Path
import sys
import pytest
from fastapi.testclient import TestClient

STUDIO_DIR = Path(__file__).resolve().parent.parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()

if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from app import app


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def test_session_scope_locks_after_start_and_titles_auto_and_editable(client: TestClient):
    headers = {"X-Tenant-ID": "tenant-enterprise"}

    # Ingest two distinct documents under tenant-enterprise
    r1 = client.post(
        "/api/documents/upload-text",
        json={
            "filename": "alpha_architecture.md",
            "content": "# Alpha System\nAlpha service runs on port 7001 with TLS 1.3.",
        },
        headers=headers,
    )
    assert r1.status_code == 200
    doc_alpha = r1.json()["document"]["document_id"]

    r2 = client.post(
        "/api/documents/upload-text",
        json={
            "filename": "beta_operations.md",
            "content": "# Beta System\nBeta service runs on port 8002 with mTLS enabled.",
        },
        headers=headers,
    )
    assert r2.status_code == 200
    doc_beta = r2.json()["document"]["document_id"]

    # 1. Create empty session; verify unlocked and scope can still be adjusted before first turn
    pre_res = client.post(
        "/api/chat/sessions",
        json={"document_id": doc_alpha},
        headers=headers,
    )
    assert pre_res.status_code == 200
    pre_sess = pre_res.json()["session"]
    sid = pre_sess["session_id"]
    assert pre_sess["scope_locked"] is False
    assert pre_sess["scope_document_id"] == doc_alpha
    assert pre_sess["scope_label"] == "alpha_architecture.md"
    assert pre_sess["title"] == "New Conversation"

    # Change scope before chat starts -> allowed
    switch_pre = client.patch(
        f"/api/chat/sessions/{sid}",
        json={"document_id": doc_beta},
        headers=headers,
    )
    assert switch_pre.status_code == 200
    assert switch_pre.json()["session"]["scope_document_id"] == doc_beta
    assert switch_pre.json()["session"]["scope_label"] == "beta_operations.md"
    assert switch_pre.json()["session"]["scope_locked"] is False

    # Switch back to alpha before Turn 1
    switch_back = client.patch(
        f"/api/chat/sessions/{sid}",
        json={"document_id": doc_alpha},
        headers=headers,
    )
    assert switch_back.status_code == 200

    # 2. First turn starts the chat -> locks scope & auto-generates friendly title from starting words
    t1 = client.post(
        "/api/chat/turn",
        json={
            "query": "Which port and TLS protocol does Alpha service use in production?",
            "session_id": sid,
            "document_id": doc_alpha,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert t1.status_code == 200
    t1_data = t1.json()
    assert t1_data["document_id"] == doc_alpha
    assert t1_data["session"]["scope_locked"] is True
    assert t1_data["session"]["scope_document_id"] == doc_alpha
    assert t1_data["session"]["scope_label"] == "alpha_architecture.md"
    assert t1_data["session"]["title"].startswith("Which port and TLS protocol")
    assert t1_data["session"]["title"].endswith("...")

    # Verify session listing showcases title and scope metadata
    list_res = client.get("/api/chat/sessions", headers=headers)
    assert list_res.status_code == 200
    listed = next(s for s in list_res.json()["sessions"] if s["session_id"] == sid)
    assert listed["scope_locked"] is True
    assert listed["scope_label"] == "alpha_architecture.md"
    assert listed["title"].startswith("Which port and TLS protocol")

    # 3. Attempting to change scope after start MUST fail with 409 Conflict (via /turn and /patch)
    bad_turn_other_doc = client.post(
        "/api/chat/turn",
        json={
            "query": "Switch to Beta now",
            "session_id": sid,
            "document_id": doc_beta,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert bad_turn_other_doc.status_code == 409

    bad_turn_global = client.post(
        "/api/chat/turn",
        json={
            "query": "Switch to all documents now",
            "session_id": sid,
            "document_id": None,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert bad_turn_global.status_code == 409

    bad_patch_scope = client.patch(
        f"/api/chat/sessions/{sid}",
        json={"document_id": doc_beta},
        headers=headers,
    )
    assert bad_patch_scope.status_code == 409

    # Continuing with the locked scope succeeds cleanly
    t2 = client.post(
        "/api/chat/turn",
        json={
            "query": "Confirm Alpha port again please",
            "session_id": sid,
            "document_id": doc_alpha,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert t2.status_code == 200

    # 4. User can edit/rename session title anytime, with empty rejection & PII redaction
    bad_title = client.patch(
        f"/api/chat/sessions/{sid}",
        json={"title": "   "},
        headers=headers,
    )
    assert bad_title.status_code == 400

    rename_res = client.patch(
        f"/api/chat/sessions/{sid}",
        json={"title": "Alpha TLS Port Review owner admin@corp.com"},
        headers=headers,
    )
    assert rename_res.status_code == 200
    renamed = rename_res.json()["session"]
    assert "admin@corp.com" not in renamed["title"]
    assert renamed["title"].startswith("Alpha TLS Port Review")
    assert renamed["title_custom"] is True

    # Custom title must NOT be overwritten on subsequent turns
    t3 = client.post(
        "/api/chat/turn",
        json={
            "query": "Any extra details on Alpha service?",
            "session_id": sid,
            "document_id": doc_alpha,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert t3.status_code == 200
    assert t3.json()["session"]["title"].startswith("Alpha TLS Port Review")

    # 5. Global RAG session also locks cleanly against later doc scoping & preserves custom pre-chat title
    g_sess_res = client.post(
        "/api/chat/sessions",
        json={"title": "Pre-Set Global Review"},
        headers=headers,
    )
    assert g_sess_res.status_code == 200
    gid = g_sess_res.json()["session"]["session_id"]

    gt1 = client.post(
        "/api/chat/turn",
        json={
            "query": "Summarize services",
            "session_id": gid,
            "document_id": None,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert gt1.status_code == 200
    assert gt1.json()["session"]["title"] == "Pre-Set Global Review"
    assert gt1.json()["session"]["scope_locked"] is True
    assert gt1.json()["session"]["scope_document_id"] is None
    assert "All Documents" in gt1.json()["session"]["scope_label"]

    bad_global_switch = client.post(
        "/api/chat/turn",
        json={
            "query": "Now filter to alpha only",
            "session_id": gid,
            "document_id": doc_alpha,
            "mode": "EXTRACTIVE",
        },
        headers=headers,
    )
    assert bad_global_switch.status_code == 409

    # Cleanup test sessions & test documents
    assert client.delete(f"/api/chat/sessions/{sid}", headers=headers).status_code == 200
    assert client.delete(f"/api/chat/sessions/{gid}", headers=headers).status_code == 200
    client.delete(f"/api/documents/{doc_alpha}", headers=headers)
    client.delete(f"/api/documents/{doc_beta}", headers=headers)

    # 6. Verify frontend /chat HTML, local Font Awesome assets, and /static/js/studio.js
    html = client.get("/chat", headers=headers).text
    assert 'id="chat-scope-lock-badge"' in html
    assert 'id="active-session-title-editor"' in html
    assert "/static/fontawesome/css/all.min.css" in html
    assert "fa-solid fa-lock" in html
    for page in ("/dashboard", "/documents", "/graph", "/evaluation", "/tenants", "/settings"):
        assert "/static/fontawesome/css/all.min.css" in client.get(page, headers=headers).text
    dash_html = client.get("/dashboard", headers=headers).text
    assert 'id="dashboard-loading-indicator"' in dash_html
    assert "fa-spinner fa-spin" in dash_html
    assert client.get("/static/fontawesome/css/all.min.css").status_code == 200
    assert client.get("/static/fontawesome/webfonts/fa-solid-900.woff2").status_code == 200
    js = client.get("/static/js/studio.js").text
    assert "applyActiveSessionHeader" in js
    assert "startEditHeaderTitle" in js
    assert "startRenameSession" in js
