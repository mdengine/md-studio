from __future__ import annotations

"""Knowledge Graph Explorer API Router."""

from typing import Any, Dict, Optional
from fastapi import APIRouter, Depends, HTTPException

from auth import UserContext, get_current_user
from services.graph_service import graph_service


router = APIRouter(prefix="/api/graph", tags=["graph"])


@router.get("/summary")
def get_graph_summary(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Returns node and relationship type counts for the current tenant."""
    return graph_service.get_graph_summary(user.tenant_id)


@router.get("/subgraph")
def get_subgraph(
    query: Optional[str] = None,
    entity_type: Optional[str] = None,
    document_id: Optional[str] = None,
    limit: int = 100,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Returns filtered nodes and edges for visualization."""
    return graph_service.get_subgraph(
        tenant_id=user.tenant_id,
        query=query,
        entity_type=entity_type,
        document_id=document_id,
        limit=limit,
    )


@router.get("/nodes/{node_id}")
def get_node_details(
    node_id: str,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Returns detailed entity properties and incoming/outgoing edges."""
    data = graph_service.get_node_details(node_id, user.tenant_id)
    if not data:
        raise HTTPException(status_code=404, detail="Graph node not found.")
    return data
