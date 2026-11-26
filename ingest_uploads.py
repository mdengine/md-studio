from __future__ import annotations

"""Batch Ingestion Utility for Uploaded Documents.

Processes and extracts all physical artifacts for files in data/uploads/
into data/artifacts/{tenant_id}/{doc_name}/ and data/artifacts/{doc_name}/.
"""

from pathlib import Path
import sys
import time

STUDIO_DIR = Path(__file__).resolve().parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from config import ARTIFACTS_DIR, UPLOAD_DIR
from services.document_service import document_service


def ingest_all_uploads(tenant_id: str = "tenant-enterprise"):
    print(f"=== Starting Artifact Ingestion for all files in {UPLOAD_DIR} ===")
    upload_files = sorted(list(UPLOAD_DIR.glob("*")))
    
    for f in upload_files:
        if f.is_dir() or f.name.startswith("."):
            continue
        
        t0 = time.time()
        print(f"\nProcessing: {f.name} ({f.stat().st_size:,} bytes)...")
        try:
            file_bytes = f.read_bytes()
            doc = document_service.ingest_document(
                filename=f.name,
                content="",
                tenant_id=tenant_id,
                file_bytes=file_bytes,
            )
            elapsed = time.time() - t0
            print(f"  ✓ Successfully Ingested in {elapsed:.2f}s!")
            print(f"    - Document ID: {doc.document_id[:16]}...")
            print(f"    - Chunks: {doc.chunks_count}")
            print(f"    - Tables: {doc.tables_count}")
            print(f"    - Images: {doc.images_count}")
            print(f"    - OCR Operations: {doc.ocr_operations_count}")
        except Exception as e:
            print(f"  ✗ Ingestion failed for {f.name}: {e}")

    print("\n=== All upload files processed successfully. Physical artifacts are live on disk. ===")


if __name__ == "__main__":
    ingest_all_uploads("tenant-enterprise")
