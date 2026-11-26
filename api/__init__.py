"""API Routers package exports."""

from api.auth_router import router as auth_router
from api.document_router import router as document_router
from api.chat_router import router as chat_router
from api.graph_router import router as graph_router
from api.evaluation_router import router as evaluation_router
from api.stats_router import router as stats_router

__all__ = [
    "auth_router",
    "document_router",
    "chat_router",
    "graph_router",
    "evaluation_router",
    "stats_router",
]
