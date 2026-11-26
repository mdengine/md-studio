#!/usr/bin/env bash
# Pure script-based batch pipeline executor (Zero-AI offline mode)
set -e
export PYTHONPATH="../md-generator/src:${PYTHONPATH}"
TENANT_ID="${1:-tenant-enterprise}"
INPUT_FILE="${2:-}"

if [ -z "$INPUT_FILE" ]; then
    echo "Usage: ./pipeline.sh <tenant_id> <document_path>"
    exit 1
fi

python3 -c "
import sys
from pathlib import Path
from services.document_service import document_service

tenant = sys.argv[1]
doc_path = Path(sys.argv[2])
content = doc_path.read_text(encoding='utf-8')
doc = document_service.ingest_document(filename=doc_path.name, content=content, tenant_id=tenant)
print(f'Pipeline completed successfully. Ingested doc ID: {doc.document_id} with {doc.chunks_count} chunks, {doc.tables_count} tables.')
" "$TENANT_ID" "$INPUT_FILE"
