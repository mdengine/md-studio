from __future__ import annotations

"""Knowledge Graph Service for MD Studio.

Provides topological graph node/edge querying, entity search,
structural hierarchy exploration, and source provenance inspection.
"""

from typing import Any, Dict, List, Optional
from md_generator.graph.model import EntityNode, RelationEdge
from services.document_service import document_service


class GraphService:
    """Provides tenant-scoped Knowledge Graph exploration."""

    def get_graph_summary(self, tenant_id: str) -> Dict[str, Any]:
        store = document_service.graph_store
        nodes = store.get_all_nodes(tenant_id)
        edges = store.get_all_edges(tenant_id)

        node_types: Dict[str, int] = {}
        for n in nodes:
            t = n.entity_type
            node_types[t] = node_types.get(t, 0) + 1

        rel_types: Dict[str, int] = {}
        for e in edges:
            r = e.relationship_type
            rel_types[r] = rel_types.get(r, 0) + 1

        return {
            "tenant_id": tenant_id,
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "node_types": node_types,
            "relationship_types": rel_types,
        }

    def get_subgraph(
        self,
        tenant_id: str,
        query: Optional[str] = None,
        entity_type: Optional[str] = None,
        document_id: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        store = document_service.graph_store
        all_nodes = store.get_all_nodes(tenant_id)
        all_edges = store.get_all_edges(tenant_id)

        filtered_nodes = all_nodes

        if document_id:
            doc_chunks = {c.chunk_id for c in document_service.get_chunks(document_id, tenant_id)}
            filtered_nodes = [
                n for n in filtered_nodes
                if (
                    f":doc:{document_id}" in n.node_id
                    or getattr(n, "document_id", None) == document_id
                    or (document_id in getattr(n, "document_ids", []))
                    or (n.properties and n.properties.get("document_id") == document_id)
                    or (n.entity_id in doc_chunks)
                    or any(cid in n.node_id for cid in doc_chunks)
                    or any(cid in getattr(n, "chunk_ids", []) for cid in doc_chunks)
                )
            ]

        if entity_type:
            filtered_nodes = [n for n in filtered_nodes if n.entity_type.lower() == entity_type.lower()]
        if query:
            q = query.lower()
            filtered_nodes = [n for n in filtered_nodes if q in n.name.lower() or q in n.entity_id.lower()]

        selected_nodes = filtered_nodes[:limit]
        selected_node_ids = {n.node_id for n in selected_nodes}

        # Select edges connecting the selected nodes
        selected_edges = [
            e for e in all_edges
            if e.source_id in selected_node_ids and e.target_id in selected_node_ids
        ]

        return {
            "nodes": [n.to_dict() for n in selected_nodes],
            "edges": [e.to_dict() for e in selected_edges],
            "total_matched": len(filtered_nodes),
            "returned_count": len(selected_nodes),
            "document_id": document_id,
        }

    def get_node_details(self, node_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        store = document_service.graph_store
        node = store.get_node(node_id, tenant_id)
        if not node:
            return None

        # Find incoming and outgoing edges
        all_edges = store.get_all_edges(tenant_id)
        incoming = [e.to_dict() for e in all_edges if e.target_id == node_id]
        outgoing = [e.to_dict() for e in all_edges if e.source_id == node_id]

        data = node.to_dict()
        data["incoming_edges"] = incoming
        data["outgoing_edges"] = outgoing
        return data


# Global singleton instance
graph_service = GraphService()
