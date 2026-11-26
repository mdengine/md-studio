from __future__ import annotations

"""Document Management Service for MD Studio.

Orchestrates document parsing, OCR text enrichment, table extraction,
semantic parent-child chunking, vector indexing, and incremental knowledge graph updates.
"""

import contextlib
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union

# Ensure md-generator core is in Python path
CORE_SRC = Path(r"c:\Task\Project\md-generator\src").resolve()
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from md_generator.semantic.model.schema import CanonicalMetadata, SemanticChunk, SemanticDocument, SourceLocation
from md_generator.semantic.chunkers.document import ContextualDocumentChunker
from md_generator.image import DocumentImageExtractor, OCREnricher, UnifiedOCRAdapter
from md_generator.table import MarkdownTableParser, TableData
from md_generator.graph.extractor import extract
from md_generator.graph.reconciler import GraphReconciler
from md_generator.graph.stores.in_memory import InMemoryGraphStore
from md_generator.vector.stores.in_memory import InMemoryVectorStore
from md_generator.vector.providers.mock import MockEmbeddingProvider
from md_generator.vector.model import CollectionConfig, EmbeddingRecord
from md_generator.retrieval.bm25 import BM25Index

from config import CACHE_DIR, STORAGE_DIR, UPLOAD_DIR


@dataclass
class StudioDocument:
    document_id: str
    tenant_id: str
    filename: str
    file_type: str
    file_size_bytes: int
    raw_content: str
    enriched_content: str
    created_at: float
    chunks_count: int = 0
    tables_count: int = 0
    images_count: int = 0
    ocr_operations_count: int = 0
    status: str = "processed"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document_id": self.document_id,
            "tenant_id": self.tenant_id,
            "filename": self.filename,
            "file_type": self.file_type,
            "file_size_bytes": self.file_size_bytes,
            "raw_content": self.raw_content,
            "enriched_content": self.enriched_content,
            "created_at": self.created_at,
            "chunks_count": self.chunks_count,
            "tables_count": self.tables_count,
            "images_count": self.images_count,
            "ocr_operations_count": self.ocr_operations_count,
            "status": self.status,
            "metadata": self.metadata,
        }


@contextlib.contextmanager
def _interprocess_file_lock(lock_path: Path, timeout: float = 10.0):
    """Cross-platform advisory file lock preventing multi-process manifest corruption."""
    lock_file = open(lock_path, "a+")
    start = time.time()
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (IOError, OSError):
                if time.time() - start > timeout:
                    break
                time.sleep(0.02)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            lock_file.close()
        except Exception:
            pass


class DocumentService:
    """Thread-safe document ingestion and storage partitioned strictly by tenant."""

    def __init__(self) -> None:
        # tenant_id -> document_id -> StudioDocument
        self._documents: Dict[str, Dict[str, StudioDocument]] = {}
        # tenant_id -> document_id -> List[SemanticChunk]
        self._chunks: Dict[str, Dict[str, List[SemanticChunk]]] = {}
        # tenant_id -> document_id -> List[TableData]
        self._tables: Dict[str, Dict[str, List[TableData]]] = {}

        # Shared backend components
        self.chunker = ContextualDocumentChunker()
        self.ocr_adapter = UnifiedOCRAdapter()
        self.enricher = OCREnricher(ocr_adapter=self.ocr_adapter, base_asset_dir=UPLOAD_DIR)
        self.graph_store = InMemoryGraphStore()
        self.graph_reconciler = GraphReconciler(store=self.graph_store)

        # Retrieval components per tenant
        self.vector_stores: Dict[str, InMemoryVectorStore] = {}
        self.bm25_indices: Dict[str, BM25Index] = {}
        self.embedding_provider = MockEmbeddingProvider(dimension=384)

        self._lock = threading.RLock()
        self._load_persistent_state()

    def _ensure_tenant_resources(self, tenant_id: str) -> None:
        if tenant_id not in self._documents:
            self._documents[tenant_id] = {}
            self._chunks[tenant_id] = {}
            self._tables[tenant_id] = {}

            vstore = InMemoryVectorStore()
            vstore.initialize_collection(CollectionConfig(collection_name=f"col_{tenant_id}", dimension=384))
            self.vector_stores[tenant_id] = vstore
            self.bm25_indices[tenant_id] = BM25Index()

    def _load_persistent_state(self) -> None:
        """Restores documents, vector indices, and knowledge graph across application restarts."""
        try:
            if not STORAGE_DIR.exists():
                return
            for tenant_dir in STORAGE_DIR.iterdir():
                if tenant_dir.is_dir() and not tenant_dir.name.startswith("."):
                    tenant_id = tenant_dir.name
                    manifest_file = tenant_dir / "documents.json"
                    if manifest_file.exists():
                        try:
                            items = json.loads(manifest_file.read_text(encoding="utf-8"))
                            self._ensure_tenant_resources(tenant_id)
                            for item in items:
                                doc_id = item.get("document_id")
                                raw_md = item.get("raw_content", "")
                                enriched_md = item.get("enriched_content", raw_md)
                                filename = item.get("filename", f"doc_{doc_id}.txt")
                                ext = ("." + filename.split(".")[-1].lower()) if "." in filename else ".txt"

                                if doc_id and doc_id not in self._documents[tenant_id]:
                                    # Restore sem_doc and chunks
                                    meta = CanonicalMetadata(
                                        source_type=f"doc{ext}",
                                        source_path=f"/uploads/{filename}",
                                        source_uri=f"file:///uploads/{filename}",
                                    )
                                    sem_doc = SemanticDocument(
                                        schema_version="1.0",
                                        document_id=doc_id,
                                        sanitized_content=enriched_md,
                                        document_type="document",
                                        metadata=meta,
                                    )
                                    chunks = self.chunker.chunk_document(sem_doc)
                                    tables = MarkdownTableParser.parse_tables(enriched_md)

                                    # Restore BM25 and vector stores
                                    vstore = self.vector_stores[tenant_id]
                                    bm25 = self.bm25_indices[tenant_id]
                                    records = []
                                    for idx, c in enumerate(chunks):
                                        bm25.add_document(c.chunk_id, c.sanitized_content, tenant_id=tenant_id, metadata={"document_id": doc_id})
                                        vec = self.embedding_provider.embed_texts([c.sanitized_content])[0]
                                        records.append(
                                            EmbeddingRecord(
                                                embedding_id=f"emb_{doc_id[:8]}_{idx}",
                                                chunk_id=c.chunk_id,
                                                document_id=doc_id,
                                                vector=vec,
                                                dimension=384,
                                                provider_name="mock",
                                                model_name="mock",
                                                model_version="1.0",
                                                sanitized_content=c.sanitized_content,
                                                semantic_key=f"k_{idx}",
                                                tenant_id=tenant_id,
                                                payload={"document_id": doc_id},
                                            )
                                        )
                                    vstore.upsert_records(records, tenant_id=tenant_id)

                                    # Restore graph
                                    self.graph_reconciler.reconcile_document(
                                        semantic_document=sem_doc,
                                        chunks=chunks,
                                        tenant_id=tenant_id,
                                        store=self.graph_store,
                                    )

                                    doc_rec = StudioDocument(
                                        document_id=doc_id,
                                        tenant_id=tenant_id,
                                        filename=filename,
                                        file_type=ext.lstrip("."),
                                        file_size_bytes=item.get("file_size_bytes", len(enriched_md.encode("utf-8"))),
                                        raw_content=raw_md,
                                        enriched_content=enriched_md,
                                        created_at=item.get("created_at", time.time()),
                                        chunks_count=len(chunks),
                                        tables_count=len(tables),
                                        images_count=item.get("images_count", 0),
                                        ocr_operations_count=item.get("ocr_operations_count", 0),
                                        status="processed",
                                        metadata=item.get("metadata", {}),
                                    )
                                    self._documents[tenant_id][doc_id] = doc_rec
                                    self._chunks[tenant_id][doc_id] = chunks
                                    self._tables[tenant_id][doc_id] = tables
                        except Exception:
                            pass
        except Exception:
            pass

    def ingest_document(
        self,
        filename: str,
        content: str,
        tenant_id: str,
        file_bytes: Optional[bytes] = None,
    ) -> StudioDocument:
        """Processes and indexes a document with OCR, tables, chunks, and graph reconciliation."""
        with self._lock:
            self._ensure_tenant_resources(tenant_id)

            ext = ("." + filename.split(".")[-1].lower()) if "." in filename else ".txt"

            # Security: Sanitize raw content to neutralize malicious HTML/JS tags
            sanitized_content = re.sub(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", "", content, flags=re.DOTALL | re.IGNORECASE)
            sanitized_content = re.sub(r"<\s*iframe[^>]*>.*?<\s*/\s*iframe\s*>", "", sanitized_content, flags=re.DOTALL | re.IGNORECASE)
            sanitized_content = re.sub(r"javascript:\s*", "", sanitized_content, flags=re.IGNORECASE)

            raw_hash = hashlib.sha256(sanitized_content.encode("utf-8")).hexdigest()
            doc_id = raw_hash  # 64-character hex ID

            # Idempotency / Duplicate Detection: Prevent duplicate indexing for identical content
            if doc_id in self._documents[tenant_id]:
                return self._documents[tenant_id][doc_id]

            # Step 1: OCR Text Enrichment
            enrich_res = self.enricher.enrich_markdown(
                markdown_text=sanitized_content,
                document_id=doc_id,
                source_path=f"/uploads/{filename}",
            )
            enriched_md = enrich_res.enriched_markdown

            # Step 2: Semantic Document and Chunking
            loc_type = "pdf" if ext == ".pdf" else ("pptx" if ext == ".pptx" else "generic")
            meta = CanonicalMetadata(
                source_type=f"doc{ext}",
                source_path=f"/uploads/{filename}",
                source_uri=f"file:///uploads/{filename}",
            )
            sem_doc = SemanticDocument(
                schema_version="1.0",
                document_id=doc_id,
                sanitized_content=enriched_md,
                document_type="document",
                metadata=meta,
            )
            chunks = self.chunker.chunk_document(sem_doc)

            # Step 3: Extract Structured Tables
            tables = MarkdownTableParser.parse_tables(enriched_md)

            # Step 4: Index into BM25 and Vector Store
            vstore = self.vector_stores[tenant_id]
            bm25 = self.bm25_indices[tenant_id]
            records = []
            for idx, c in enumerate(chunks):
                bm25.add_document(c.chunk_id, c.sanitized_content, tenant_id=tenant_id, metadata={"document_id": doc_id})
                vec = self.embedding_provider.embed_texts([c.sanitized_content])[0]
                records.append(
                    EmbeddingRecord(
                        embedding_id=f"emb_{doc_id[:8]}_{idx}",
                        chunk_id=c.chunk_id,
                        document_id=doc_id,
                        vector=vec,
                        dimension=384,
                        provider_name="mock",
                        model_name="mock",
                        model_version="1.0",
                        sanitized_content=c.sanitized_content,
                        semantic_key=f"k_{idx}",
                        tenant_id=tenant_id,
                        payload={"document_id": doc_id},
                    )
                )
            vstore.upsert_records(records, tenant_id=tenant_id)

            # Step 5: Incremental Knowledge Graph Reconciliation
            self.graph_reconciler.reconcile_document(
                semantic_document=sem_doc,
                chunks=chunks,
                tenant_id=tenant_id,
                store=self.graph_store,
            )

            # Step 6: Record Document Record
            doc_rec = StudioDocument(
                document_id=doc_id,
                tenant_id=tenant_id,
                filename=filename,
                file_type=ext.lstrip("."),
                file_size_bytes=len(file_bytes) if file_bytes else len(sanitized_content.encode("utf-8")),
                raw_content=sanitized_content,
                enriched_content=enriched_md,
                created_at=time.time(),
                chunks_count=len(chunks),
                tables_count=len(tables),
                images_count=len(enrich_res.enriched_images),
                ocr_operations_count=enrich_res.ocr_operations_count,
                status="processed",
                metadata={"title": filename, "source_type": f"doc{ext}"},
            )

            self._documents[tenant_id][doc_id] = doc_rec
            self._chunks[tenant_id][doc_id] = chunks
            self._tables[tenant_id][doc_id] = tables

            # Persist tenant manifest to disk
            self._save_tenant_manifest(tenant_id)

            return doc_rec

    def list_documents(self, tenant_id: str) -> List[StudioDocument]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            docs = list(self._documents[tenant_id].values())
            docs.sort(key=lambda d: -d.created_at)
            return docs

    def get_document(self, document_id: str, tenant_id: str) -> Optional[StudioDocument]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            return self._documents[tenant_id].get(document_id)

    def get_chunks(self, document_id: str, tenant_id: str) -> List[SemanticChunk]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            return self._chunks[tenant_id].get(document_id, [])

    def get_tables(self, document_id: str, tenant_id: str) -> List[TableData]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            return self._tables[tenant_id].get(document_id, [])

    def delete_document(self, document_id: str, tenant_id: str) -> bool:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            if document_id not in self._documents[tenant_id]:
                return False

            doc = self._documents[tenant_id].pop(document_id)
            chunks = self._chunks[tenant_id].pop(document_id, [])
            self._tables[tenant_id].pop(document_id, None)

            # Reconcile deletion with empty chunks to generate tombstones and cleanup graph
            empty_doc = SemanticDocument(
                schema_version="1.0",
                document_id=document_id,
                sanitized_content="",
                document_type="document",
            )
            self.graph_reconciler.reconcile_document(
                semantic_document=empty_doc,
                chunks=[],
                tenant_id=tenant_id,
                store=self.graph_store,
            )

            # Remove from BM25 and vector store
            bm25 = self.bm25_indices.get(tenant_id)
            if bm25 and hasattr(bm25, "remove_document"):
                for c in chunks:
                    if c.chunk_id:
                        bm25.remove_document(c.chunk_id)

            vstore = self.vector_stores.get(tenant_id)
            if vstore and hasattr(vstore, "delete_records_by_document_id"):
                vstore.delete_records_by_document_id(document_id=document_id, tenant_id=tenant_id)

            # Update persisted tenant manifest
            self._save_tenant_manifest(tenant_id)

            return True

    def _save_tenant_manifest(self, tenant_id: str) -> None:
        try:
            tenant_dir = STORAGE_DIR / tenant_id
            tenant_dir.mkdir(parents=True, exist_ok=True)
            manifest_file = tenant_dir / "documents.json"
            lock_path = tenant_dir / ".documents.lock"
            
            with _interprocess_file_lock(lock_path):
                # Multi-process concurrency: merge on-disk documents with in-memory documents
                # to prevent lost updates when two independent processes write to the same tenant storage
                merged_docs: Dict[str, Dict[str, Any]] = {}
                if manifest_file.exists():
                    try:
                        disk_data = json.loads(manifest_file.read_text(encoding="utf-8"))
                        for item in disk_data:
                            if "document_id" in item:
                                merged_docs[item["document_id"]] = item
                    except Exception:
                        pass
                
                for doc in self._documents.get(tenant_id, {}).values():
                    d = doc.to_dict()
                    d["raw_content"] = doc.raw_content
                    d["enriched_content"] = doc.enriched_content
                    merged_docs[doc.document_id] = d
                    
                data = list(merged_docs.values())
                # Atomic write to temporary file followed by atomic replace
                tmp_file = tenant_dir / f"documents.json.tmp.{secrets.token_hex(6)}"
                tmp_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
                tmp_file.replace(manifest_file)
        except Exception:
            pass


# Global singleton instance for the studio app
document_service = DocumentService()
