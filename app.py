from __future__ import annotations

"""Enterprise MD Studio — FastAPI Application Entrypoint."""

from pathlib import Path
import sys

# Ensure md-generator core library is in sys.path
CORE_SRC = Path(r"c:\Task\Project\md-generator\src").resolve()
if str(CORE_SRC) not in sys.path:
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
from config import BASE_DIR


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


@app.get("/", response_class=HTMLResponse)
def index_page():
    """Serves the main Enterprise MD Studio Single Page Application."""
    index_file = BASE_DIR / "templates" / "index.html"
    if index_file.exists():
        return HTMLResponse(content=index_file.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>Enterprise MD Studio UI</h1><p>Template loading...</p>")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
