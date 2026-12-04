from __future__ import annotations

"""Enterprise MD Studio — FastAPI Application Entrypoint."""

import logging
from pathlib import Path
import sys

# Ensure md-generator core library is in sys.path (portable across Windows/Linux/Docker)
CORE_SRC = (Path(__file__).resolve().parent.parent / "md-generator" / "src").resolve()
if CORE_SRC.exists() and str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from api import (
    auth_router,
    document_router,
    chat_router,
    graph_router,
    evaluation_router,
    stats_router,
)
from config import BASE_DIR, STUDIO_LOG_LEVEL

if not logging.getLogger().handlers:
    logging.basicConfig(
        level=getattr(logging, STUDIO_LOG_LEVEL, logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )


app = FastAPI(
    title="Enterprise MD Studio",
    description="Enterprise Document Intelligence, OCR, Knowledge Graph, AI Chat & Benchmark Studio",
    version="1.0.0",
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include API Routers
app.include_router(auth_router)
app.include_router(document_router)
app.include_router(chat_router)
app.include_router(graph_router)
app.include_router(evaluation_router)
app.include_router(stats_router)

# Mount Static Files directory
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/health")
def health_check():
    """Health check endpoint."""
    return {
        "status": "healthy",
        "service": "md-studio",
        "version": "1.0.0",
        "offline_mode": True,
    }


def _serve_template(name: str) -> HTMLResponse:
    tpl_file = BASE_DIR / "templates" / name
    if tpl_file.exists():
        return HTMLResponse(content=tpl_file.read_text(encoding="utf-8"))
    idx_file = BASE_DIR / "templates" / "index.html"
    if idx_file.exists():
        return HTMLResponse(content=idx_file.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>Enterprise MD Studio</h1><div class='app-main'><p>Loading...</p></div>")


@app.get("/", response_class=HTMLResponse)
def index_page():
    """Serves the main Enterprise MD Studio Dashboard."""
    return _serve_template("dashboard.html")


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard_page():
    """Serves the Dashboard analytics and metrics page."""
    return _serve_template("dashboard.html")


@app.get("/documents", response_class=HTMLResponse)
def documents_page():
    """Serves the Multi-Document Ingestion and Step Logs page."""
    return _serve_template("documents.html")


@app.get("/graph", response_class=HTMLResponse)
def graph_page():
    """Serves the Knowledge Graph Explorer and Node Inspector page."""
    return _serve_template("graph.html")


@app.get("/chat", response_class=HTMLResponse)
def chat_page():
    """Serves the Multi-turn Grounded AI Chat page."""
    return _serve_template("chat.html")


@app.get("/evaluation", response_class=HTMLResponse)
def evaluation_page():
    """Serves the Evaluation Benchmark and Regression Testing page."""
    return _serve_template("evaluation.html")


@app.get("/tenants", response_class=HTMLResponse)
def tenants_page():
    """Serves the Tenants & Access Control Management page."""
    return _serve_template("tenants.html")


@app.get("/settings", response_class=HTMLResponse)
def settings_page():
    """Serves the Studio Configuration & Security Settings page."""
    return _serve_template("settings.html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
