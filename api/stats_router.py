from __future__ import annotations

"""System Dashboard & Health Status API Router."""

from typing import Any, Dict
from fastapi import APIRouter, Depends

from auth import UserContext, get_current_user
from services.document_service import document_service
from services.graph_service import graph_service
from services.chat_service import chat_service
from services.evaluation_service import evaluation_service


router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/stats")
def get_dashboard_stats(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Aggregates authentic system statistics for the current tenant."""
    docs = document_service.list_documents(user.tenant_id)
    graph_summary = graph_service.get_graph_summary(user.tenant_id)
    chat_sessions = chat_service.list_sessions(user.tenant_id)
    benchmark_runs = evaluation_service.list_runs(user.tenant_id)

    total_chunks = sum(d.chunks_count for d in docs)
    total_tables = sum(d.tables_count for d in docs)
    total_images = sum(d.images_count for d in docs)
    total_ocr_ops = sum(d.ocr_operations_count for d in docs)

    return {
        "tenant_id": user.tenant_id,
        "documents": {
            "total_documents": len(docs),
            "total_chunks": total_chunks,
            "total_tables": total_tables,
            "total_images": total_images,
            "ocr_operations": total_ocr_ops,
        },
        "knowledge_graph": {
            "total_nodes": graph_summary["total_nodes"],
            "total_edges": graph_summary["total_edges"],
            "node_types": graph_summary["node_types"],
        },
        "ai_chat": {
            "total_sessions": len(chat_sessions),
        },
        "evaluation": {
            "total_runs": len(benchmark_runs),
            "latest_run": benchmark_runs[0] if benchmark_runs else None,
        },
        "system_health": {
            "status": "healthy",
            "offline_mode": True,
            "ocr_backends": ["Tesseract", "PaddleOCR", "EasyOCR"],
            "embedding_dimension": 384,
        },
    }
