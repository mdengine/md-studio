#!/usr/bin/env bash
# CLI Hybrid Search Script (Dense + BM25 + Phrase)
set -e
export PYTHONPATH="../md-generator/src:${PYTHONPATH}"
TENANT_ID="${1:-tenant-enterprise}"
QUERY="${2:-}"

if [ -z "$QUERY" ]; then
    echo "Usage: ./search.sh <tenant_id> <query_string>"
    exit 1
fi

python3 -c "
import sys
from services.document_service import document_service
from md_generator.retrieval import EnterpriseHybridRetriever

tenant = sys.argv[1]
query = sys.argv[2]
document_service._ensure_tenant_resources(tenant)
vstore = document_service.vector_stores.get(tenant)
bm25 = document_service.bm25_indices.get(tenant)

retriever = EnterpriseHybridRetriever(
    vector_store=vstore,
    embedding_provider=document_service.embedding_provider,
    tenant_id=tenant,
    bm25_index=bm25,
    top_k=5,
)
results = retriever.retrieve(query=query, top_k=5)
print(f'Hybrid Search for \"{query}\" (Tenant: {tenant}): {len(results)} hit(s)')
for idx, r in enumerate(results, 1):
    preview = (r.content[:80] + '...') if len(r.content) > 80 else r.content
    print(f'[{idx}] Score: {r.score:.4f} | ID: {r.chunk_id} | Text: {preview}')
" "$TENANT_ID" "$QUERY"
