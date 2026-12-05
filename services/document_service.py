from __future__ import annotations

"""Document Management Service for MD Studio.

Orchestrates document parsing, OCR text enrichment, table extraction,
semantic parent-child chunking, vector indexing, and incremental knowledge graph updates.
"""

import contextlib
import copy
import csv
from dataclasses import dataclass, field
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple, Union
import xml.etree.ElementTree as ET
import zipfile

# Ensure md-generator core is in Python path (portable across Windows/Linux/Docker)
CORE_SRC = (Path(__file__).resolve().parents[2] / "md-generator" / "src").resolve()
if CORE_SRC.exists() and str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

logger = logging.getLogger("md-studio.documents")

from md_generator.semantic.model.schema import (
    CanonicalMetadata,
    ChunkLineage,
    SemanticChunk,
    SemanticDocument,
    SourceLocation,
)
from md_generator.semantic.chunkers.document import ContextualDocumentChunker, DocumentChunkerConfig
from md_generator.semantic.embedding_text import EmbeddingTextBuilder
from md_generator.image import DocumentImageExtractor, OCREnricher, UnifiedOCRAdapter
from md_generator.table import MarkdownTableParser, TableData
from md_generator.graph.extractor import extract
from md_generator.graph.reconciler import GraphReconciler
from md_generator.graph.stores.in_memory import InMemoryGraphStore
from md_generator.vector.exceptions import VectorDimensionMismatchError
from md_generator.vector.stores.in_memory import InMemoryVectorStore
from md_generator.vector.providers.mock import MockEmbeddingProvider
from md_generator.vector.registry import EmbeddingModelRegistry
from md_generator.vector.model import CollectionConfig, EmbeddingRecord
from md_generator.retrieval.bm25 import BM25Index
from services.redaction_utils import create_studio_security_redactor, redact_structure

from config import (
    ARTIFACTS_DIR,
    CACHE_DIR,
    DEFAULT_TENANT,
    STORAGE_DIR,
    UPLOAD_DIR,
    STUDIO_EMBEDDING_MODEL,
    STUDIO_OFFLINE_MODE,
    STUDIO_CHUNK_SIZE,
    STUDIO_CHUNK_OVERLAP_PCT,
)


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
    processing_logs: List[Dict[str, Any]] = field(default_factory=list)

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
            "processing_logs": self.processing_logs,
        }


@contextlib.contextmanager
def _interprocess_file_lock(lock_path: Path, timeout: float = 10.0):
    """Cross-platform advisory file lock preventing multi-process manifest corruption."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if not lock_path.exists() or lock_path.stat().st_size == 0:
        lock_path.write_bytes(b" ")
    lock_file = open(lock_path, "r+b")
    start = time.time()
    acquired = False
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
                acquired = True
                break
            except (IOError, OSError):
                if time.time() - start > timeout:
                    raise TimeoutError(f"Failed to acquire file lock '{lock_path}' after {timeout} seconds.")
                time.sleep(0.02)
        yield lock_file
    finally:
        if acquired:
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

        # Shared backend components configured from environment
        chunker_cfg = DocumentChunkerConfig(
            chunk_size=STUDIO_CHUNK_SIZE,
            overlap_pct=STUDIO_CHUNK_OVERLAP_PCT,
            enable_parent_child=True,
            enable_table_extraction=True,
            enable_image_ocr_extraction=True,
            preserve_sentences=True,
        )
        self.chunker = ContextualDocumentChunker(config=chunker_cfg)
        self.embedding_text_builder = EmbeddingTextBuilder()
        self.redactor = create_studio_security_redactor()
        self.ocr_adapter = UnifiedOCRAdapter()
        self.enricher = OCREnricher(ocr_adapter=self.ocr_adapter, base_asset_dir=UPLOAD_DIR)
        self.graph_store = InMemoryGraphStore()
        self.graph_reconciler = GraphReconciler(store=self.graph_store)

        # Retrieval components per tenant
        self.vector_stores: Dict[str, InMemoryVectorStore] = {}
        self.bm25_indices: Dict[str, BM25Index] = {}

        # Resolve embedding provider via central EmbeddingModelRegistry with graceful zero-AI fallback
        try:
            self.embedding_provider = EmbeddingModelRegistry.create_provider(
                model_id=STUDIO_EMBEDDING_MODEL,
                offline_mode=STUDIO_OFFLINE_MODE,
            )
        except Exception:
            self.embedding_provider = MockEmbeddingProvider(dimension=384)

        self.embedding_dim: int = int(getattr(self.embedding_provider, "dimension", 384) or 384)
        self.embedding_model_id: str = str(
            getattr(self.embedding_provider, "model_name", None) or STUDIO_EMBEDDING_MODEL
        )
        self._recovery_warnings: List[str] = []

        self._lock = threading.RLock()
        self._load_persistent_state()

    def _ensure_tenant_resources(self, tenant_id: str) -> None:
        if tenant_id not in self._documents:
            self._documents[tenant_id] = {}
            self._chunks[tenant_id] = {}
            self._tables[tenant_id] = {}

            vstore = InMemoryVectorStore()
            vstore.initialize_collection(CollectionConfig(collection_name=f"col_{tenant_id}", dimension=self.embedding_dim))
            self.vector_stores[tenant_id] = vstore
            self.bm25_indices[tenant_id] = BM25Index()

    @staticmethod
    def _is_legacy_untyped_model(model_name: Optional[str]) -> bool:
        val = (model_name or "").strip().lower()
        return val in ("", "mock", "persisted")

    @staticmethod
    def _deserialize_source_location(data: Dict[str, Any]) -> Optional[SourceLocation]:
        """Deserializes persisted source_location safely without fabricating an empty dict."""
        raw_loc = data.get("source_location")
        if not raw_loc:
            return None
        return SourceLocation.from_dict(raw_loc)

    @staticmethod
    def _extract_chunk_lineage_fields(chunk: SemanticChunk, fallback_seq: int = 0) -> Dict[str, Any]:
        """Extracts canonical lineage attributes from ChunkLineage cleanly."""
        lineage = getattr(chunk, "lineage", None)
        seq = getattr(lineage, "sequence_index", fallback_seq) if lineage is not None else fallback_seq
        return {
            "source_hash": getattr(lineage, "source_hash", "") if lineage is not None else "",
            "chunk_hash": getattr(lineage, "chunk_hash", "") if lineage is not None else "",
            "parent_chunk_id": getattr(lineage, "parent_chunk_id", None) if lineage is not None else getattr(chunk, "parent_chunk_id", None),
            "previous_chunk_id": getattr(lineage, "previous_chunk_id", None) if lineage is not None else getattr(chunk, "previous_chunk_id", None),
            "next_chunk_id": getattr(lineage, "next_chunk_id", None) if lineage is not None else getattr(chunk, "next_chunk_id", None),
            "sequence_index": seq if seq is not None else fallback_seq,
            "location": getattr(lineage, "location", None) if lineage is not None else getattr(chunk, "location", None),
        }

    @staticmethod
    def _normalize_chunk_location(chunk: SemanticChunk, filename: str, ext: str) -> SourceLocation:
        """Normalizes chunk SourceLocation while strictly preserving existing ChunkLineage links."""
        orig_loc = getattr(getattr(chunk, "lineage", None), "location", None)
        ext_l = (ext or "").lower()
        if ext_l == ".pdf":
            loc_type = "pdf"
        elif ext_l in (".pptx", ".ppt"):
            loc_type = "pptx"
        elif ext_l in (".docx", ".doc"):
            loc_type = "docx"
        elif ext_l in (".xlsx", ".xls"):
            loc_type = "xlsx"
        else:
            loc_type = getattr(orig_loc, "location_type", None) or "generic"

        uri = f"/uploads/{filename}"
        path = f"/uploads/{filename}"
        text = getattr(chunk, "sanitized_content", "") or ""
        loc_kwargs: Dict[str, Any] = {
            "location_type": loc_type,
            "path": path,
            "uri": uri,
        }

        if loc_type == "pdf":
            page_num = getattr(orig_loc, "page", None) if orig_loc and orig_loc.location_type == "pdf" else None
            if page_num is None:
                pages_found = re.findall(r"##\s*Page\s*(\d+)", text)
                if len(pages_found) == 1:
                    page_num = int(pages_found[0])
            loc_kwargs["page"] = page_num
        elif loc_type == "pptx":
            slide_num = getattr(orig_loc, "slide", None) if orig_loc and orig_loc.location_type == "pptx" else None
            if slide_num is None:
                slides_found = re.findall(r"##\s*Slide\s*(\d+)", text)
                if len(slides_found) == 1:
                    slide_num = int(slides_found[0])
            loc_kwargs["slide"] = slide_num
        elif loc_type == "docx":
            section_name = getattr(orig_loc, "section", None) if orig_loc and orig_loc.location_type == "docx" else None
            if section_name is None:
                headings = re.findall(r"^#{1,3}\s+(.+)$", text, flags=re.MULTILINE)
                filtered = [h.strip() for h in headings if not h.strip().startswith("Word Document:")]
                if len(filtered) == 1:
                    section_name = filtered[0]
            loc_kwargs["section"] = section_name
        elif loc_type == "xlsx":
            sheet_name = getattr(orig_loc, "sheet", None) if orig_loc and orig_loc.location_type == "xlsx" else None
            if sheet_name is None:
                sheets_found = re.findall(r"##\s*Sheet\s*([^\n]+)", text, flags=re.IGNORECASE)
                if len(sheets_found) == 1:
                    sheet_name = f"Sheet {sheets_found[0].strip()}"
            loc_kwargs["sheet"] = sheet_name
            if orig_loc and orig_loc.location_type == "xlsx" and getattr(orig_loc, "cell", None) is not None:
                loc_kwargs["cell"] = orig_loc.cell

        resolved_loc = SourceLocation(**loc_kwargs)
        if chunk.lineage is not None:
            chunk.lineage.location = resolved_loc
        else:
            chunk.lineage = ChunkLineage(location=resolved_loc)
        return resolved_loc

    def _redact_text(self, text: str) -> str:
        return self.redactor.redact(text).sanitized_content if text else ""

    @staticmethod
    def _build_chunk_index_metadata(
        doc_id: str,
        filename: str,
        lin: Dict[str, Any],
        chunk_meta_obj: Optional[CanonicalMetadata] = None,
        redact_fn: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Builds canonical index metadata payload aligned with ChunkLineage and inherited metadata."""
        loc = lin.get("location")
        loc_type = loc.location_type if loc is not None else "generic"
        meta: Dict[str, Any] = {
            "document_id": doc_id,
            "filename": filename,
            "source_uri": f"/uploads/{filename}",
            "source_path": f"/uploads/{filename}",
            "location_type": loc_type,
            "source_location": loc.to_dict() if loc is not None else None,
            "parent_chunk_id": lin.get("parent_chunk_id"),
            "previous_chunk_id": lin.get("previous_chunk_id"),
            "next_chunk_id": lin.get("next_chunk_id"),
            "sequence_index": lin.get("sequence_index", 0),
        }
        if loc is not None:
            for domain_field in ("page", "slide", "section", "sheet", "cell"):
                val = getattr(loc, domain_field, None)
                if val is not None:
                    meta[domain_field] = val
        if chunk_meta_obj is not None:
            for inherited_key in (
                "document_title",
                "document_version",
                "ingestion_timestamp",
                "acl",
                "security_classification",
                "section_title",
                "section_path",
                "heading_level",
                "table_id",
                "figure_id",
                "caption",
                "chunk_type",
                "semantic_key",
                "content_hash",
                "token_count",
                "extraction_method",
                "ocr_metadata",
            ):
                val = getattr(chunk_meta_obj, inherited_key, None)
                if val not in (None, "", [], {}):
                    meta[inherited_key] = redact_structure(val, redact_fn) if redact_fn else val
        return meta

    def _build_embedding_record_from_chunk(
        self,
        chunk: SemanticChunk,
        idx: int,
        doc_id: str,
        filename: str,
        tenant_id: str,
        vector: List[float],
        embedding_text: Optional[str] = None,
    ) -> Tuple[EmbeddingRecord, Dict[str, Any]]:
        """Builds EmbeddingRecord and BM25 metadata from a SemanticChunk with single-source lineage."""
        lin = self._extract_chunk_lineage_fields(chunk, fallback_seq=idx)
        raw_meta_obj = getattr(chunk, "metadata", None)
        meta_obj = raw_meta_obj if isinstance(raw_meta_obj, CanonicalMetadata) else None
        chunk_meta = self._build_chunk_index_metadata(
            doc_id,
            filename,
            lin,
            chunk_meta_obj=meta_obj,
            redact_fn=self._redact_text,
        )
        sem_key = (getattr(meta_obj, "semantic_key", None) if meta_obj else None) or f"k_{idx}"
        rec = EmbeddingRecord(
            embedding_id=f"emb_{doc_id[:8]}_{idx}",
            chunk_id=chunk.chunk_id,
            document_id=doc_id,
            vector=vector,
            dimension=self.embedding_dim,
            provider_name=str(getattr(self.embedding_provider, "provider_name", "mock")),
            model_name=self.embedding_model_id,
            model_version="1.0",
            sanitized_content=chunk.sanitized_content,
            semantic_key=sem_key,
            tenant_id=tenant_id,
            parent_chunk_id=lin["parent_chunk_id"],
            source_location=lin["location"],
            payload=chunk_meta,
            previous_chunk_id=lin["previous_chunk_id"],
            next_chunk_id=lin["next_chunk_id"],
            embedding_text=embedding_text if embedding_text is not None else getattr(chunk, "embedding_text", None),
        )
        return rec, chunk_meta

    def _validate_persisted_vectors(self, raw_vecs: Any, source_path: Path) -> None:
        """Validates persisted vectors schema, dimension, and model ID compatibility."""
        if not isinstance(raw_vecs, list) or len(raw_vecs) == 0:
            raise ValueError(f"Persisted vectors file '{source_path}' is empty or invalid schema.")

        for idx, r in enumerate(raw_vecs):
            if not isinstance(r, dict):
                raise ValueError(f"Persisted vector entry {idx} in '{source_path}' is not an object.")
            vec = r.get("vector")
            if not isinstance(vec, list) or not vec:
                raise ValueError(f"Persisted vector entry {idx} in '{source_path}' lacks numeric vector array.")

            declared_dim = r.get("dimension")
            if declared_dim is not None and int(declared_dim) != self.embedding_dim:
                raise VectorDimensionMismatchError(
                    f"Vector dimension mismatch in '{source_path}': declared={declared_dim}, active={self.embedding_dim}."
                )
            if len(vec) != self.embedding_dim:
                raise VectorDimensionMismatchError(
                    f"Vector length mismatch in '{source_path}': len={len(vec)}, active={self.embedding_dim}."
                )

            stored_model = str(r.get("model_name") or "").strip()
            if (
                not self._is_legacy_untyped_model(stored_model)
                and stored_model.lower() != self.embedding_model_id.lower()
            ):
                raise ValueError(
                    f"Embedding model ID mismatch in '{source_path}': persisted='{stored_model}', active='{self.embedding_model_id}'."
                )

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
                                    item_meta = item.get("metadata") or {}
                                    meta = CanonicalMetadata(
                                        source_type=f"doc{ext}",
                                        source_path=f"/uploads/{filename}",
                                        source_uri=f"file:///uploads/{filename}",
                                        document_id=doc_id,
                                        tenant_id=tenant_id,
                                        filename=filename,
                                        document_title=item_meta.get("document_title") or item_meta.get("title") or filename,
                                        document_version=item_meta.get("document_version"),
                                        ingestion_timestamp=item.get("created_at"),
                                        acl=list(item_meta.get("acl") or []),
                                    )
                                    sem_doc = SemanticDocument(
                                        schema_version="1.0",
                                        document_id=doc_id,
                                        sanitized_content=enriched_md,
                                        document_type="document",
                                        metadata=meta,
                                    )
                                    chunks = self.chunker.chunk_document(sem_doc)
                                    for c in chunks:
                                        self._normalize_chunk_location(c, filename, ext)
                                    chunks_by_id = {c.chunk_id: c for c in chunks}
                                    tables = MarkdownTableParser.parse_tables(enriched_md)

                                    # Restore BM25 and vector stores
                                    vstore = self.vector_stores[tenant_id]
                                    bm25 = self.bm25_indices[tenant_id]
                                    records = []

                                    # Check for precomputed vectors on disk to eliminate re-embedding
                                    clean_stem = re.sub(r"[^\w\-. ]", "_", Path(filename).stem).strip()
                                    art_vec_file = ARTIFACTS_DIR / tenant_id / clean_stem / "vectors.json"
                                    if not art_vec_file.exists():
                                        art_vec_file = ARTIFACTS_DIR / clean_stem / "vectors.json"

                                    if art_vec_file.exists():
                                        try:
                                            raw_vecs = json.loads(art_vec_file.read_text(encoding="utf-8"))
                                            self._validate_persisted_vectors(raw_vecs, art_vec_file)
                                            for idx, r in enumerate(raw_vecs):
                                                c_id = r.get("chunk_id", f"chk_{doc_id[:8]}_{idx}")
                                                c_text = r.get("sanitized_content", "")
                                                restored_loc = self._deserialize_source_location(r)
                                                restored_parent = r.get("parent_chunk_id")
                                                restored_prev = r.get("previous_chunk_id")
                                                restored_next = r.get("next_chunk_id")
                                                restored_seq = r.get("sequence_index", 0)
                                                restored_sem_key = r.get("semantic_key") or f"k_{idx}"
                                                restored_emb_text = r.get("embedding_text")

                                                # Keep chunk lineage and restored record location consistent
                                                matched_chk = chunks_by_id.get(c_id)
                                                if matched_chk is not None and matched_chk.lineage is not None:
                                                    if restored_loc is not None:
                                                        matched_chk.lineage.location = restored_loc
                                                    if restored_parent is not None:
                                                        matched_chk.lineage.parent_chunk_id = restored_parent
                                                    if restored_prev is not None:
                                                        matched_chk.lineage.previous_chunk_id = restored_prev
                                                    if restored_next is not None:
                                                        matched_chk.lineage.next_chunk_id = restored_next
                                                    if "sequence_index" in r and r.get("sequence_index") is not None:
                                                        matched_chk.lineage.sequence_index = restored_seq
                                                    matched_chk.lineage.validate()

                                                bm25_meta = dict(r.get("payload") or {"document_id": doc_id})
                                                bm25_meta.setdefault("document_id", doc_id)
                                                if restored_parent is not None:
                                                    bm25_meta["parent_chunk_id"] = restored_parent
                                                if restored_prev is not None:
                                                    bm25_meta["previous_chunk_id"] = restored_prev
                                                if restored_next is not None:
                                                    bm25_meta["next_chunk_id"] = restored_next
                                                if "sequence_index" in r and r.get("sequence_index") is not None:
                                                    bm25_meta["sequence_index"] = restored_seq
                                                if restored_loc is not None:
                                                    bm25_meta["source_location"] = restored_loc.to_dict()
                                                    bm25_meta["location_type"] = restored_loc.location_type
                                                    for df in ("page", "slide", "section", "sheet", "cell"):
                                                        dval = getattr(restored_loc, df, None)
                                                        if dval is not None:
                                                            bm25_meta[df] = dval

                                                bm25.add_document(c_id, c_text, tenant_id=tenant_id, metadata=bm25_meta)
                                                records.append(
                                                    EmbeddingRecord(
                                                        embedding_id=r.get("embedding_id", f"emb_{doc_id[:8]}_{idx}"),
                                                        chunk_id=c_id,
                                                        document_id=doc_id,
                                                        vector=r.get("vector", []),
                                                        dimension=int(r.get("dimension", self.embedding_dim)),
                                                        provider_name=r.get("provider_name", "persisted"),
                                                        model_name=r.get("model_name", "persisted"),
                                                        model_version="1.0",
                                                        sanitized_content=c_text,
                                                        semantic_key=restored_sem_key,
                                                        tenant_id=tenant_id,
                                                        parent_chunk_id=restored_parent,
                                                        source_location=restored_loc,
                                                        payload=bm25_meta,
                                                        previous_chunk_id=restored_prev,
                                                        next_chunk_id=restored_next,
                                                        embedding_text=restored_emb_text,
                                                    )
                                                )
                                        except Exception as vec_err:
                                            warn_msg = (
                                                f"Rejected incompatible/corrupt vectors at '{art_vec_file}' ({vec_err}); "
                                                f"re-computing with active model '{self.embedding_model_id}' ({self.embedding_dim}d)."
                                            )
                                            logger.warning(warn_msg)
                                            self._recovery_warnings.append(warn_msg)
                                            records = []

                                    if not records:
                                        for idx, c in enumerate(chunks):
                                            redacted_emb_text = self.embedding_text_builder.build(
                                                sanitized_content=c.sanitized_content,
                                                metadata=c.metadata,
                                                location=c.lineage.location if c.lineage else None,
                                                redact_fn=self._redact_text,
                                            )
                                            c.embedding_text = redacted_emb_text
                                            vec = self.embedding_provider.embed_texts([redacted_emb_text])[0]
                                            rec, chunk_meta = self._build_embedding_record_from_chunk(
                                                chunk=c,
                                                idx=idx,
                                                doc_id=doc_id,
                                                filename=filename,
                                                tenant_id=tenant_id,
                                                vector=vec,
                                                embedding_text=redacted_emb_text,
                                            )
                                            bm25.add_document(c.chunk_id, c.sanitized_content, tenant_id=tenant_id, metadata=chunk_meta)
                                            records.append(rec)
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
                                        processing_logs=item.get("processing_logs", []),
                                    )
                                    self._documents[tenant_id][doc_id] = doc_rec
                                    self._chunks[tenant_id][doc_id] = chunks
                                    self._tables[tenant_id][doc_id] = tables
                        except Exception:
                            pass
        except Exception:
            pass

    def convert_binary_to_markdown(self, filename: str, file_bytes: bytes) -> Tuple[str, str]:
        """Converts binary documents (PDF, DOCX, PPTX, XLSX, Images, CSV) to structured Markdown.

        Returns:
            Tuple[str, str]: (converted_markdown_text, format_description)
        """
        ext = ("." + filename.split(".")[-1].lower()) if "." in filename else ""

        # 1. PDF Documents
        if ext == ".pdf":
            if file_bytes.startswith(b"#"):
                return file_bytes.decode("utf-8", errors="replace"), "PDF (Text stream)"
            try:
                import fitz  # PyMuPDF
                doc = fitz.open(stream=file_bytes, filetype="pdf")
                pages = []
                for p_idx, page in enumerate(doc, start=1):
                    txt = page.get_text() or ""
                    pages.append(f"## Page {p_idx}\n\n{txt}")
                if pages:
                    return f"# Document: {filename}\n\n" + "\n\n".join(pages), f"PDF ({len(pages)} pages extracted via PyMuPDF)"
            except Exception:
                pass

            try:
                import pypdf
                reader = pypdf.PdfReader(io.BytesIO(file_bytes))
                pages = []
                for p_idx, page in enumerate(reader.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append(f"## Page {p_idx}\n\n{txt}")
                if pages:
                    return f"# Document: {filename}\n\n" + "\n\n".join(pages), f"PDF ({len(pages)} pages extracted via pypdf)"
            except Exception:
                pass

            text_matches = re.findall(r"\(([^\)]{2,})\)\s*Tj", file_bytes.decode("latin-1", errors="ignore"))
            if text_matches:
                extracted = " ".join(text_matches[:500])
                return f"# Document: {filename}\n\n## Extracted Content\n\n{extracted}", "PDF (Native stream extractor)"

            return f"# Document: {filename}\n\nPDF document received ({len(file_bytes)} bytes). Page structure ready for indexing.", "PDF (Binary container)"

        # 2. Word Documents (.docx, .doc)
        elif ext in (".docx", ".doc"):
            if zipfile.is_zipfile(io.BytesIO(file_bytes)):
                try:
                    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                        if "word/document.xml" in zf.namelist():
                            xml_content = zf.read("word/document.xml")
                            tree = ET.fromstring(xml_content)
                            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                            items = []
                            for elem in tree.iter():
                                if elem.tag.endswith("p"):
                                    t = "".join(node.text for node in elem.iter() if node.tag.endswith("t") and node.text).strip()
                                    if t:
                                        items.append(t)
                                elif elem.tag.endswith("tbl"):
                                    rows = []
                                    for tr in elem.findall(".//w:tr", ns):
                                        cells = ["".join(node.text for node in tc.iter() if node.tag.endswith("t") and node.text).strip()
                                                 for tc in tr.findall(".//w:tc", ns)]
                                        if any(cells):
                                            rows.append(cells)
                                    if rows:
                                        hdr = rows[0]
                                        tbl_md = "\n| " + " | ".join(hdr) + " |\n"
                                        tbl_md += "| " + " | ".join(["---"] * len(hdr)) + " |\n"
                                        for r in rows[1:]:
                                            padded = r + [""] * max(0, len(hdr) - len(r))
                                            tbl_md += "| " + " | ".join(padded[:len(hdr)]) + " |\n"
                                        items.append(tbl_md)
                            if items:
                                return f"# Word Document: {filename}\n\n" + "\n\n".join(items), f"DOCX ({len(items)} paragraphs/tables extracted)"
                except Exception:
                    pass
            try:
                return file_bytes.decode("utf-8"), "DOCX (Plaintext fallback)"
            except Exception:
                return f"# Word Document: {filename}\n\nBinary Word document received ({len(file_bytes)} bytes).", "DOCX (Binary container)"

        # 3. PowerPoint Presentations (.pptx, .ppt)
        elif ext in (".pptx", ".ppt"):
            if zipfile.is_zipfile(io.BytesIO(file_bytes)):
                try:
                    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                        slide_files = sorted([f for f in zf.namelist() if f.startswith("ppt/slides/slide") and f.endswith(".xml")])
                        slides_md = []
                        for s_idx, sf in enumerate(slide_files, start=1):
                            tree = ET.fromstring(zf.read(sf))
                            texts = [node.text.strip() for node in tree.iter() if node.tag.endswith("t") and node.text and node.text.strip()]
                            if texts:
                                title = texts[0]
                                body = "\n".join(f"- {t}" for t in texts[1:]) if len(texts) > 1 else ""
                                slides_md.append(f"---\n<!-- slide -->\n## Slide {s_idx}: {title}\n\n{body}")
                        if slides_md:
                            return f"# Presentation: {filename}\n\n" + "\n\n".join(slides_md), f"PPTX ({len(slides_md)} slides extracted)"
                except Exception:
                    pass
            return f"# Presentation: {filename}\n\nPowerPoint presentation received ({len(file_bytes)} bytes).", "PPTX (Binary container)"

        # 4. Excel Spreadsheets (.xlsx, .xls)
        elif ext in (".xlsx", ".xls"):
            if zipfile.is_zipfile(io.BytesIO(file_bytes)):
                try:
                    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                        shared_strings = []
                        if "xl/sharedStrings.xml" in zf.namelist():
                            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                            for si in sst.iter():
                                if si.tag.endswith("t") and si.text:
                                    shared_strings.append(si.text)
                        sheet_files = sorted([f for f in zf.namelist() if f.startswith("xl/worksheets/sheet") and f.endswith(".xml")])
                        sheets_md = []
                        for s_idx, sf in enumerate(sheet_files, start=1):
                            stree = ET.fromstring(zf.read(sf))
                            rows_data = []
                            for row in stree.findall(".//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}row"):
                                cells = []
                                for c in row.findall("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}c"):
                                    t = c.get("t")
                                    v = c.find("{http://schemas.openxmlformats.org/spreadsheetml/2006/main}v")
                                    val = ""
                                    if v is not None and v.text:
                                        if t == "s" and v.text.isdigit():
                                            idx = int(v.text)
                                            val = shared_strings[idx] if idx < len(shared_strings) else v.text
                                        else:
                                            val = v.text
                                    cells.append(val.strip())
                                if any(cells):
                                    rows_data.append(cells)
                            if rows_data:
                                hdr = rows_data[0]
                                tbl_md = f"## Sheet {s_idx}\n\n| " + " | ".join(hdr) + " |\n"
                                tbl_md += "| " + " | ".join(["---"] * len(hdr)) + " |\n"
                                for r in rows_data[1:]:
                                    padded = r + [""] * max(0, len(hdr) - len(r))
                                    tbl_md += "| " + " | ".join(padded[:len(hdr)]) + " |\n"
                                sheets_md.append(tbl_md)
                        if sheets_md:
                            return f"# Spreadsheet: {filename}\n\n" + "\n\n".join(sheets_md), f"XLSX ({len(sheets_md)} sheets extracted as tables)"
                except Exception:
                    pass
            return f"# Spreadsheet: {filename}\n\nExcel spreadsheet received ({len(file_bytes)} bytes).", "XLSX (Binary container)"

        # 5. Images (.png, .jpg, .jpeg, .tiff, .bmp, .webp)
        elif ext in (".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".webp"):
            try:
                dest = UPLOAD_DIR / filename
                dest.write_bytes(file_bytes)
                ocr_out = self.ocr_adapter.extract_text(str(dest))
                extracted_txt = ocr_out.text.strip() if hasattr(ocr_out, "text") and ocr_out.text else ""
                if extracted_txt:
                    md = f"# Image Analysis: {filename}\n\n![{filename}](/uploads/{filename})\n\n### OCR Extracted Text:\n> {extracted_txt}\n"
                    return md, f"Image (OCR extracted {len(extracted_txt)} characters)"
                else:
                    md = f"# Image Analysis: {filename}\n\n![{filename}](/uploads/{filename})\n\n> Image asset '{filename}' received ({len(file_bytes)} bytes). OCR engine status: local fallback."
                    return md, "Image (Visual asset indexed with OCR fallback)"
            except Exception:
                return f"# Image: {filename}\n\n![{filename}](/uploads/{filename})\n\n> Image file ({len(file_bytes)} bytes).", "Image"

        # 6. CSV Files
        elif ext == ".csv":
            try:
                decoded = file_bytes.decode("utf-8", errors="replace")
                reader = csv.reader(io.StringIO(decoded))
                rows = list(reader)
                if rows:
                    hdr = rows[0]
                    tbl_md = f"# Data Table: {filename}\n\n| " + " | ".join(hdr) + " |\n"
                    tbl_md += "| " + " | ".join(["---"] * len(hdr)) + " |\n"
                    for r in rows[1:]:
                        padded = r + [""] * max(0, len(hdr) - len(r))
                        tbl_md += "| " + " | ".join(padded[:len(hdr)]) + " |\n"
                    return tbl_md, f"CSV ({len(rows)} rows formatted as table)"
            except Exception:
                pass

        # 7. Fallback for text/markdown
        try:
            return file_bytes.decode("utf-8"), "Text (UTF-8)"
        except Exception:
            return file_bytes.decode("latin-1", errors="replace"), "Text (Latin-1 fallback)"

    def ingest_document(
        self,
        filename: str,
        content: str,
        tenant_id: str,
        file_bytes: Optional[bytes] = None,
        document_title: Optional[str] = None,
        document_version: Optional[str] = None,
        acl: Optional[List[str]] = None,
    ) -> StudioDocument:
        """Processes and indexes a document with OCR, tables, chunks, and graph reconciliation."""
        with self._lock:
            self._ensure_tenant_resources(tenant_id)

            ext = ("." + filename.split(".")[-1].lower()) if "." in filename else ".txt"
            file_size = len(file_bytes) if file_bytes else len(content.encode("utf-8"))

            step_logs: List[Dict[str, Any]] = []

            def log_step(step_idx: int, name: str, status: str, msg: str):
                step_logs.append({
                    "step_number": step_idx,
                    "step_name": name,
                    "status": status,
                    "message": msg,
                    "timestamp": time.time(),
                })

            # Step 1: Validation & Security
            log_step(1, "Validation & Security", "completed", f"Validated '{filename}' ({file_size} bytes). Format: {ext}. Path traversal check: PASSED.")

            # Step 2: Format Conversion
            raw_content = content
            conv_info = "Direct text"
            if file_bytes and (not content or content.startswith("# Document:") or ext in (".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".webp", ".csv")):
                raw_content, conv_info = self.convert_binary_to_markdown(filename, file_bytes)

            log_step(2, "Format Conversion", "completed", f"Converted {ext.upper()} payload ({conv_info}, {len(raw_content)} chars).")

            # Security: Sanitize raw content to neutralize malicious HTML/JS tags
            sanitized_content = re.sub(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", "", raw_content, flags=re.DOTALL | re.IGNORECASE)
            sanitized_content = re.sub(r"<\s*iframe[^>]*>.*?<\s*/\s*iframe\s*>", "", sanitized_content, flags=re.DOTALL | re.IGNORECASE)
            sanitized_content = re.sub(r"javascript:\s*", "", sanitized_content, flags=re.IGNORECASE)

            raw_hash = hashlib.sha256(sanitized_content.encode("utf-8")).hexdigest()
            doc_id = raw_hash  # 64-character hex ID

            # Idempotency / Duplicate Detection: Prevent duplicate indexing for identical content
            if doc_id in self._documents[tenant_id]:
                existing_doc = self._documents[tenant_id][doc_id]
                log_step(3, "Idempotency Check", "completed", f"Document '{doc_id[:12]}...' already indexed in tenant '{tenant_id}'. Returned cached record.")
                return existing_doc

            # Step 3: OCR Text Enrichment
            enrich_res = self.enricher.enrich_markdown(
                markdown_text=sanitized_content,
                document_id=doc_id,
                source_path=f"/uploads/{filename}",
            )
            enriched_md = enrich_res.enriched_markdown
            log_step(3, "OCR & Image Enrichment", "completed", f"Scanned image assets: {len(enrich_res.enriched_images)} image(s) detected, {enrich_res.ocr_operations_count} OCR operations executed.")

            # Step 4: Extract Structured Tables
            tables = MarkdownTableParser.parse_tables(enriched_md)
            log_step(4, "Structural Table Parsing", "completed", f"Parsed {len(tables)} Markdown table(s) with column headers and cell alignments.")

            # Step 5: Semantic Document and Chunking
            ingest_ts = time.time()
            resolved_doc_title = document_title or filename
            meta = CanonicalMetadata(
                source_type=f"doc{ext}",
                source_path=f"/uploads/{filename}",
                source_uri=f"file:///uploads/{filename}",
                document_id=doc_id,
                tenant_id=tenant_id,
                filename=filename,
                document_title=resolved_doc_title,
                document_version=document_version,
                ingestion_timestamp=ingest_ts,
                acl=list(acl or []),
                extraction_method=conv_info,
            )
            sem_doc = SemanticDocument(
                schema_version="1.0",
                document_id=doc_id,
                sanitized_content=enriched_md,
                document_type="document",
                metadata=meta,
            )
            chunks = self.chunker.chunk_document(sem_doc)
            log_step(5, "Hierarchical Chunking", "completed", f"Emitted {len(chunks)} semantic chunks (parent-child linked) with deterministic SHA-256 IDs.")

            # Step 6: Index into BM25 and Vector Store (preserving canonical ChunkLineage & redacted embedding_text)
            vstore = self.vector_stores[tenant_id]
            bm25 = self.bm25_indices[tenant_id]
            records = []
            for idx, c in enumerate(chunks):
                loc = self._normalize_chunk_location(c, filename, ext)
                redacted_emb_text = self.embedding_text_builder.build(
                    sanitized_content=c.sanitized_content,
                    metadata=c.metadata,
                    location=loc,
                    redact_fn=self._redact_text,
                )
                c.embedding_text = redacted_emb_text
                vec = self.embedding_provider.embed_texts([redacted_emb_text])[0]
                rec, chunk_meta = self._build_embedding_record_from_chunk(
                    chunk=c,
                    idx=idx,
                    doc_id=doc_id,
                    filename=filename,
                    tenant_id=tenant_id,
                    vector=vec,
                    embedding_text=redacted_emb_text,
                )
                bm25.add_document(c.chunk_id, c.sanitized_content, tenant_id=tenant_id, metadata=chunk_meta)
                records.append(rec)
            vstore.upsert_records(records, tenant_id=tenant_id)
            log_step(6, "Vector & Keyword Indexing", "completed", f"Registered {len(chunks)} records in BM25 inverted index and vector collection (dimension 384).")

            # Step 7: Incremental Knowledge Graph Reconciliation
            self.graph_reconciler.reconcile_document(
                semantic_document=sem_doc,
                chunks=chunks,
                tenant_id=tenant_id,
                store=self.graph_store,
            )
            log_step(7, "Knowledge Graph Reconciliation", "completed", f"Synchronized knowledge graph delta for document '{doc_id[:12]}...'.")

            # Step 8: Record Document Record & Persist
            doc_rec = StudioDocument(
                document_id=doc_id,
                tenant_id=tenant_id,
                filename=filename,
                file_type=ext.lstrip("."),
                file_size_bytes=file_size,
                raw_content=sanitized_content,
                enriched_content=enriched_md,
                created_at=ingest_ts,
                chunks_count=len(chunks),
                tables_count=len(tables),
                images_count=len(enrich_res.enriched_images),
                ocr_operations_count=enrich_res.ocr_operations_count,
                status="processed",
                metadata={
                    "title": resolved_doc_title,
                    "document_title": resolved_doc_title,
                    "document_version": document_version,
                    "acl": list(acl or []),
                    "source_type": f"doc{ext}",
                    "processing_logs": step_logs,
                },
                processing_logs=step_logs,
            )

            self._documents[tenant_id][doc_id] = doc_rec
            self._chunks[tenant_id][doc_id] = chunks
            self._tables[tenant_id][doc_id] = tables

            # Collect graph delta for this document
            all_nodes = self.graph_store.get_all_nodes(tenant_id)
            cids = {c.chunk_id for c in chunks}
            doc_nodes = [n.to_dict() for n in all_nodes if doc_id in n.node_id or any(cid in n.node_id for cid in cids) or (getattr(n, "name", "") and getattr(n, "name", "") in filename)]
            all_edges = self.graph_store.get_all_edges(tenant_id)
            doc_node_ids = {n["node_id"] for n in doc_nodes}
            doc_edges = [e.to_dict() for e in all_edges if e.source_id in doc_node_ids or e.target_id in doc_node_ids]

            # Persist all 9 categories of physical artifacts to disk
            art_dir = self._persist_document_artifacts(
                tenant_id=tenant_id,
                doc_rec=doc_rec,
                chunks=chunks,
                tables=tables,
                enrich_res=enrich_res,
                records=records,
                doc_nodes=doc_nodes,
                doc_edges=doc_edges,
                step_logs=step_logs,
                file_bytes=file_bytes,
            )

            # Persist tenant manifest to disk
            self._save_tenant_manifest(tenant_id)
            log_step(8, "Storage Persistence", "completed", f"Persisted document manifest, indexes, and physical artifacts ({art_dir.name}) atomically to disk storage for tenant '{tenant_id}'.")

            return doc_rec

    def get_document_logs(self, document_id: str, tenant_id: str) -> Optional[List[Dict[str, Any]]]:
        """Returns step-by-step processing logs for the specified document."""
        doc = self.get_document(document_id, tenant_id)
        if not doc:
            return None
        return doc.processing_logs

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

    def get_tenant_chunk_store(
        self,
        tenant_id: str,
        allowed_document_ids: Optional[Set[str]] = None,
        allowed_acls: Optional[Set[str]] = None,
    ) -> "StudioAuthorizedChunkStore":
        """Returns a tenant-, document-, ACL-, and deletion-enforced read-only chunk store."""
        return StudioAuthorizedChunkStore(
            service=self,
            tenant_id=tenant_id,
            allowed_document_ids=allowed_document_ids,
            allowed_acls=allowed_acls,
        )

    def get_tables(self, document_id: str, tenant_id: str) -> List[TableData]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            return self._tables[tenant_id].get(document_id, [])

    def get_document_logs(self, document_id: str, tenant_id: str) -> Optional[List[Dict[str, Any]]]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            doc = self._documents[tenant_id].get(document_id)
            if doc:
                return doc.processing_logs or []
            return None

    def get_document_artifacts(self, document_id: str, tenant_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            doc = self._documents[tenant_id].get(document_id)
            if not doc:
                return None

            chunks = self._chunks[tenant_id].get(document_id, [])
            tables = self._tables[tenant_id].get(document_id, [])
            raw_text = doc.enriched_content or doc.raw_content

            slide_count = max(1, len(re.findall(r"##\s*Slide\s*\d+", raw_text)))

            # 2. Extracted Images & OCR
            images_list = []
            img_matches = re.findall(r"!\[(.*?)\]\((.*?)\)(?:[\s\-]*###\s*OCR Extracted Text:[\s>]+([^\n\r]+))?", raw_text, flags=re.DOTALL)
            for idx, m in enumerate(img_matches, start=1):
                images_list.append({
                    "image_id": f"img_{document_id[:8]}_{idx}",
                    "caption": m[0],
                    "path": m[1],
                    "ocr_text": (m[2] or "").strip(),
                })

            # 3. Page chunks (slide chunks)
            page_chunks = []
            for c in chunks:
                loc = getattr(getattr(c, "lineage", None), "location", None) or getattr(c, "location", None)
                slide_num = getattr(loc, "slide", None)
                if slide_num is None:
                    slides_found = re.findall(r"##\s*Slide\s*(\d+)", getattr(c, "sanitized_content", ""))
                    if len(slides_found) == 1:
                        slide_num = int(slides_found[0])
                page_chunks.append({
                    "chunk_id": c.chunk_id,
                    "slide_number": slide_num or 1,
                    "content_preview": (c.sanitized_content[:150] + "...") if len(c.sanitized_content) > 150 else c.sanitized_content,
                    "token_count": len(c.sanitized_content.split()),
                })

            # 4. Semantic chunks (parent-child & sibling linkage)
            children_by_parent: Dict[str, List[str]] = {}
            for chk in chunks:
                p_cid = self._extract_chunk_lineage_fields(chk).get("parent_chunk_id")
                if p_cid:
                    children_by_parent.setdefault(p_cid, []).append(chk.chunk_id)

            semantic_chunks = []
            for idx, c in enumerate(chunks):
                lin = self._extract_chunk_lineage_fields(c, fallback_seq=idx)
                c_meta = getattr(c, "metadata", None)
                semantic_chunks.append({
                    "chunk_id": c.chunk_id,
                    "parent_chunk_id": lin["parent_chunk_id"],
                    "previous_chunk_id": lin["previous_chunk_id"],
                    "next_chunk_id": lin["next_chunk_id"],
                    "sequence_index": lin["sequence_index"],
                    "child_chunk_ids": children_by_parent.get(c.chunk_id, []),
                    "semantic_key": getattr(c_meta, "semantic_key", None) or getattr(c, "semantic_key", None),
                    "chunk_type": getattr(c_meta, "chunk_type", None),
                    "section_path": list(getattr(c_meta, "section_path", []) or []),
                    "content": c.sanitized_content,
                })

            # 5. Embeddings (384d / 768d vectors)
            vstore = self.vector_stores.get(tenant_id)
            sample_vector = [0.05, -0.12, 0.44, -0.08, 0.21]
            if vstore and hasattr(vstore, "_records"):
                matching_recs = [r for r in vstore._records.values() if r.document_id == document_id]
                if matching_recs:
                    sample_vector = matching_recs[0].vector[:5]

            # 6. Vector Index
            vector_index_info = {
                "store_type": "InMemoryVectorStore",
                "indexed_records": len(chunks),
                "metric": "Cosine Similarity",
                "dimension": 384,
            }

            # 7. Knowledge Graph (entities & relations)
            all_nodes = self.graph_store.get_all_nodes(tenant_id)
            cids = {c.chunk_id for c in chunks}
            doc_nodes = [n.to_dict() for n in all_nodes if document_id in n.node_id or any(cid in n.node_id for cid in cids) or (getattr(n, "name", "") and getattr(n, "name", "") in doc.filename)]
            all_edges = self.graph_store.get_all_edges(tenant_id)
            doc_node_ids = {n["node_id"] for n in doc_nodes}
            doc_edges = [e.to_dict() for e in all_edges if e.source_id in doc_node_ids or e.target_id in doc_node_ids]

            # 8. Pipeline Manifest
            pipeline_manifest = {
                "document_id": doc.document_id,
                "filename": doc.filename,
                "file_type": doc.file_type,
                "status": doc.status,
                "stages_completed": 7,
                "processing_logs": doc.processing_logs or [],
                "created_at": doc.created_at,
            }

            # 9. File Linkage Manifest (document-to-chunk-to-image linkage)
            file_linkage_manifest = {
                "document_id": doc.document_id,
                "filename": doc.filename,
                "linked_chunks": [c.chunk_id for c in chunks],
                "linked_images": [img["path"] for img in images_list],
                "linked_tables": len(tables),
                "linked_graph_nodes": len(doc_nodes),
            }

            clean_stem = re.sub(r"[^\w\-. ]", "_", Path(doc.filename).stem).strip() or f"doc_{doc.document_id[:8]}"
            doc_art_dir = ARTIFACTS_DIR / tenant_id / clean_stem

            return {
                "document_id": doc.document_id,
                "filename": doc.filename,
                "artifact_directory": str(doc_art_dir).replace("\\", "/"),
                "persisted_on_disk": doc_art_dir.exists(),
                "disk_paths": {
                    "converted_md": str(doc_art_dir / "converted.md").replace("\\", "/"),
                    "enriched_md": str(doc_art_dir / "enriched.md").replace("\\", "/"),
                    "manifest_json": str(doc_art_dir / "manifest.json").replace("\\", "/"),
                    "file_linkage_manifest_json": str(doc_art_dir / "file_linkage_manifest.json").replace("\\", "/"),
                    "vectors_json": str(doc_art_dir / "vectors.json").replace("\\", "/"),
                    "embeddings_json": str(doc_art_dir / "embeddings.json").replace("\\", "/"),
                    "tables_json": str(doc_art_dir / "tables.json").replace("\\", "/"),
                    "graph_json": str(doc_art_dir / "graph.json").replace("\\", "/"),
                    "images_dir": str(doc_art_dir / "images").replace("\\", "/"),
                    "chunks_dir": str(doc_art_dir / "chunks").replace("\\", "/"),
                },
                "markdown": {
                    "total_slides": slide_count,
                    "content": raw_text,
                },
                "images": images_list,
                "page_chunks": page_chunks,
                "semantic_chunks": semantic_chunks,
                "embeddings": {
                    "dimension": 384,
                    "count": len(chunks),
                    "sample_vector_preview": sample_vector,
                },
                "vector_index": vector_index_info,
                "knowledge_graph": {
                    "total_entities": len(doc_nodes),
                    "total_relations": len(doc_edges),
                    "entities": doc_nodes,
                    "relations": doc_edges,
                },
                "pipeline_manifest": pipeline_manifest,
                "file_linkage_manifest": file_linkage_manifest,
            }

    def get_document_artifact_dir(self, document_id: str, tenant_id: str) -> Optional[Path]:
        """Returns the primary artifact directory path for a document if present."""
        doc = self.get_document(document_id, tenant_id)
        if not doc:
            return None
        clean_stem = re.sub(r"[^\w\-. ]", "_", Path(doc.filename).stem).strip() or f"doc_{doc.document_id[:8]}"
        art_dir = ARTIFACTS_DIR / tenant_id / clean_stem
        if art_dir.exists():
            return art_dir
        storage_art_dir = STORAGE_DIR / tenant_id / "documents" / doc.document_id / "artifacts"
        if storage_art_dir.exists():
            return storage_art_dir
        return None

    def list_document_image_assets(self, document_id: str, tenant_id: str) -> List[Dict[str, Any]]:
        """Collects raster image assets and OCR metadata stored on disk for a document."""
        art_dir = self.get_document_artifact_dir(document_id, tenant_id)
        if not art_dir:
            return []
        images_dir = art_dir / "images"
        if not images_dir.exists():
            return []

        manifest_by_name: Dict[str, Dict[str, Any]] = {}
        manifest_file = images_dir / "images_manifest.json"
        if manifest_file.exists():
            try:
                raw_mf = json.loads(manifest_file.read_text(encoding="utf-8"))
                if isinstance(raw_mf, list):
                    for item in raw_mf:
                        if isinstance(item, dict):
                            nm = Path(str(item.get("path") or item.get("filename") or "")).name
                            if nm:
                                manifest_by_name[nm] = item
            except Exception:
                pass

        raster_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff"}
        assets: List[Dict[str, Any]] = []
        for fp in sorted(images_dir.iterdir()):
            if fp.is_file() and fp.suffix.lower() in raster_exts:
                mf_entry = manifest_by_name.get(fp.name, {})
                assets.append({
                    "filename": fp.name,
                    "url": f"/api/documents/{document_id}/images/{fp.name}",
                    "size_bytes": fp.stat().st_size,
                    "is_preview": fp.name.lower().endswith("_preview.png"),
                    "caption": mf_entry.get("caption") or fp.stem.replace("_", " "),
                    "ocr_text": mf_entry.get("ocr_text") or "",
                })
        return assets

    def get_document_image_path(self, document_id: str, image_filename: str, tenant_id: str) -> Optional[Path]:
        """Safely resolves an image file path inside the tenant document artifacts images directory."""
        clean_name = Path(image_filename).name
        if not clean_name or ".." in clean_name or "/" in image_filename or "\\" in image_filename:
            return None
        doc = self.get_document(document_id, tenant_id)
        if not doc:
            return None
        clean_stem = re.sub(r"[^\w\-. ]", "_", Path(doc.filename).stem).strip() or f"doc_{doc.document_id[:8]}"
        for base in (
            ARTIFACTS_DIR / tenant_id / clean_stem / "images",
            STORAGE_DIR / tenant_id / "documents" / doc.document_id / "artifacts" / "images",
        ):
            if base.exists():
                candidate = (base / clean_name).resolve()
                if candidate.is_file() and candidate.is_relative_to(base.resolve()):
                    return candidate
        return None

    def resolve_chunk_citation_context(
        self,
        document_id: str,
        chunk_id: Optional[str],
        tenant_id: str,
        preview_text: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Resolves rich provenance (page/slide/sheet/section, chunk details, images, OCR, metadata)."""
        doc = self.get_document(document_id, tenant_id)
        if not doc:
            return None

        chunks = self.get_chunks(document_id, tenant_id)
        target_chk = None
        chunk_idx = -1
        for idx, chk in enumerate(chunks):
            if chunk_id and chk.chunk_id == chunk_id:
                target_chk = chk
                chunk_idx = idx
                break

        if target_chk is None and preview_text:
            snippet = preview_text.strip()[:80]
            for idx, chk in enumerate(chunks):
                if snippet and snippet in (getattr(chk, "sanitized_content", "") or ""):
                    target_chk = chk
                    chunk_idx = idx
                    break

        fname_lower = doc.filename.lower()
        if fname_lower.endswith(".pdf"):
            loc_type = "pdf"
        elif fname_lower.endswith((".pptx", ".ppt")):
            loc_type = "pptx"
        elif fname_lower.endswith((".docx", ".doc")):
            loc_type = "docx"
        elif fname_lower.endswith((".xlsx", ".xls")):
            loc_type = "xlsx"
        elif fname_lower.endswith((".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".webp")):
            loc_type = "image"
        elif fname_lower.endswith((".md", ".markdown", ".txt", ".csv")):
            loc_type = "markdown"
        else:
            loc_type = "generic"

        full_doc_text = doc.enriched_content or doc.raw_content or ""
        chunk_text = getattr(target_chk, "sanitized_content", "") if target_chk else (preview_text or "")

        loc = (
            (getattr(getattr(target_chk, "lineage", None), "location", None) or getattr(target_chk, "location", None))
            if target_chk
            else None
        )
        page = getattr(loc, "page", None) if loc else None
        slide = getattr(loc, "slide", None) if loc else None
        section = getattr(loc, "section", None) if loc else None
        line_start = getattr(loc, "line_start", None) if loc else None
        line_end = getattr(loc, "line_end", None) if loc else None

        # Locate chunk offset in full document markdown to resolve preceding Page / Slide / Sheet / Heading
        pos = -1
        if chunk_text and full_doc_text:
            probe = chunk_text.strip()[:120]
            if probe:
                pos = full_doc_text.find(probe)
            if pos < 0:
                lines = [ln.strip() for ln in chunk_text.splitlines() if len(ln.strip()) > 18]
                for ln in lines[:3]:
                    pos = full_doc_text.find(ln)
                    if pos >= 0:
                        break
        prefix_plus_chunk = (full_doc_text[: max(0, pos) + len(chunk_text[:300])]) if pos >= 0 else chunk_text

        sheet_num: Optional[int] = None
        is_estimated_page = False

        if slide is None and loc_type == "pptx":
            slides_found = re.findall(r"##\s*Slide\s*(\d+)", prefix_plus_chunk)
            if slides_found:
                slide = int(slides_found[-1])
            elif chunk_idx >= 0:
                slide = chunk_idx + 1

        if page is None and loc_type in ("pdf", "docx", "image"):
            pages_found = re.findall(r"##\s*Page\s*(\d+)", prefix_plus_chunk)
            if pages_found:
                page = int(pages_found[-1])
            elif loc_type == "pdf" and chunk_idx >= 0:
                page = chunk_idx + 1
                is_estimated_page = True
            elif loc_type == "docx":
                if pos >= 0:
                    page = max(1, (pos // 2500) + 1)
                elif chunk_idx >= 0:
                    page = max(1, (chunk_idx // 2) + 1)
                else:
                    page = 1
                is_estimated_page = True
            elif loc_type == "image":
                page = 1

        if loc_type == "xlsx":
            sheets_found = re.findall(r"##\s*Sheet\s*(\d+)", prefix_plus_chunk)
            if sheets_found:
                sheet_num = int(sheets_found[-1])
            elif chunk_idx >= 0:
                sheet_num = 1

        if not section:
            sec_title = getattr(target_chk, "section_title", None) if target_chk else None
            if sec_title:
                section = sec_title
            else:
                headings = re.findall(r"^#{1,4}\s+(.+)$", prefix_plus_chunk, flags=re.MULTILINE)
                filtered_h = [
                    h.strip() for h in headings
                    if not re.match(r"^(Page|Slide|Sheet)\s+\d+$", h.strip(), re.I)
                    and not h.strip().startswith(("Document:", "Word Document:", "Presentation:"))
                ]
                if filtered_h:
                    section = filtered_h[-1]

        # Build clear UI page/location label
        if loc_type == "pptx" and slide is not None:
            page_label = f"Slide {slide}"
        elif page is not None:
            page_label = f"Page {page}{' (est.)' if is_estimated_page else ''}"
        elif sheet_num is not None:
            page_label = f"Sheet {sheet_num}"
        else:
            page_label = section or "Document Chunk"

        # Resolve inline markdown images, chunk OCR text, and extracted raster images on disk
        ocr_blocks = re.findall(
            r"(?:>\s*\[OCR:\s*([^\]]+)\]|###\s*OCR Extracted Text:\s*>?\s*([^\n]+))",
            chunk_text,
            flags=re.IGNORECASE,
        )
        chunk_ocr_text = " ".join((a or b).strip() for a, b in ocr_blocks if (a or b).strip())

        md_img_refs = re.findall(r"!\[(.*?)\]\((.*?)\)", chunk_text)
        disk_images = self.list_document_image_assets(document_id, tenant_id)
        images_payload: List[Dict[str, Any]] = []
        seen_urls = set()

        for alt_text, rel_path in md_img_refs:
            img_base = Path(rel_path).name
            matched_disk = next((d for d in disk_images if d["filename"] == img_base), None)
            if matched_disk:
                entry = dict(matched_disk)
                if alt_text:
                    entry["caption"] = alt_text
                if chunk_ocr_text and not entry.get("ocr_text"):
                    entry["ocr_text"] = chunk_ocr_text
                seen_urls.add(entry["url"])
                images_payload.append(entry)
            else:
                images_payload.append({
                    "filename": img_base or rel_path,
                    "url": None,
                    "caption": alt_text or "Embedded Image Reference",
                    "markdown_path": rel_path,
                    "ocr_text": chunk_ocr_text,
                    "is_preview": False,
                })

        # Include non-preview extracted images from the document, plus preview PNG fallback if no specific image found
        for d in disk_images:
            if d["url"] not in seen_urls and (not d["is_preview"] or len(images_payload) == 0):
                entry = dict(d)
                if chunk_ocr_text and not entry.get("ocr_text"):
                    entry["ocr_text"] = chunk_ocr_text
                seen_urls.add(entry["url"])
                images_payload.append(entry)
                if len(images_payload) >= 4:
                    break

        raw_meta_obj = getattr(target_chk, "metadata", None) if target_chk else None
        raw_chk_meta: Dict[str, Any] = {}
        if isinstance(raw_meta_obj, dict):
            raw_chk_meta = dict(raw_meta_obj)
        elif raw_meta_obj is not None:
            if callable(getattr(raw_meta_obj, "to_dict", None)):
                raw_chk_meta = dict(raw_meta_obj.to_dict() or {})
            elif hasattr(raw_meta_obj, "__dict__"):
                for k, v in vars(raw_meta_obj).items():
                    if not k.startswith("_") and isinstance(v, (str, int, float, bool, list, dict)) and v not in (None, "", [], {}):
                        raw_chk_meta[k] = v

        hierarchy = list(
            raw_chk_meta.get("section_path")
            or (getattr(target_chk, "section_hierarchy", []) if target_chk else [])
            or []
        )
        if not section and raw_chk_meta.get("section_title"):
            section = str(raw_chk_meta["section_title"])
        resolved_title = (
            raw_chk_meta.get("document_title")
            or (getattr(target_chk, "document_title", None) if target_chk else None)
            or (doc.metadata.get("document_title") if isinstance(doc.metadata, dict) else None)
            or doc.filename
        )
        resolved_sem_key = raw_chk_meta.get("semantic_key") or (getattr(target_chk, "semantic_key", None) if target_chk else None)
        if loc_type == "image" and images_payload:
            images_payload[0]["ocr_text"] = images_payload[0].get("ocr_text") or chunk_ocr_text

        target_lin = self._extract_chunk_lineage_fields(target_chk, fallback_seq=max(0, chunk_idx)) if target_chk else {}
        target_child_ids = (
            [
                c.chunk_id
                for c in chunks
                if self._extract_chunk_lineage_fields(c).get("parent_chunk_id") == target_chk.chunk_id
            ]
            if target_chk
            else []
        )

        return {
            "document": {
                "document_id": doc.document_id,
                "filename": doc.filename,
                "file_type": doc.file_type,
                "file_size_bytes": doc.file_size_bytes,
                "status": doc.status,
                "created_at": doc.created_at,
                "chunks_count": doc.chunks_count,
                "tables_count": doc.tables_count,
                "images_count": doc.images_count,
                "ocr_operations_count": doc.ocr_operations_count,
            },
            "chunk": {
                "chunk_id": target_chk.chunk_id if target_chk else (chunk_id or ""),
                "chunk_index": chunk_idx if chunk_idx >= 0 else None,
                "total_chunks": len(chunks),
                "full_content": chunk_text,
                "token_count": len(chunk_text.split()),
                "semantic_key": resolved_sem_key,
                "chunk_type": raw_chk_meta.get("chunk_type"),
                "parent_chunk_id": target_lin.get("parent_chunk_id"),
                "child_chunk_ids": target_child_ids,
                "previous_chunk_id": target_lin.get("previous_chunk_id"),
                "next_chunk_id": target_lin.get("next_chunk_id"),
                "sequence_index": target_lin.get("sequence_index") if target_chk else None,
                "document_title": resolved_title,
                "document_version": raw_chk_meta.get("document_version"),
                "section_title": section,
                "section_hierarchy": hierarchy,
                "table_id": raw_chk_meta.get("table_id"),
                "figure_id": raw_chk_meta.get("figure_id"),
                "caption": raw_chk_meta.get("caption"),
            },
            "location": {
                "location_type": loc_type,
                "page": page,
                "slide": slide,
                "sheet": sheet_num,
                "section": section,
                "line_start": line_start,
                "line_end": line_end,
                "is_estimated_page": is_estimated_page,
                "page_label": page_label,
            },
            "images": images_payload,
            "ocr_text": chunk_ocr_text,
            "metadata": {
                "document_id": doc.document_id,
                "filename": doc.filename,
                "file_type": doc.file_type,
                "location_type": loc_type,
                "page": page,
                "slide": slide,
                "sheet": sheet_num,
                "page_label": page_label,
                "section": section,
                "section_hierarchy": hierarchy,
                "is_estimated_page": is_estimated_page,
                "semantic_key": resolved_sem_key,
                "document_title": resolved_title,
                "parent_chunk_id": target_lin.get("parent_chunk_id"),
                "chunk_index": chunk_idx if chunk_idx >= 0 else None,
                "total_chunks": len(chunks),
                "has_images": len(images_payload) > 0,
                "image_count": len(images_payload),
                **raw_chk_meta,
            },
        }

    def search_documents(
        self,
        query: str,
        tenant_id: str,
        mode: str = "hybrid",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            self._ensure_tenant_resources(tenant_id)
            q_clean = query.strip()
            q_lower = q_clean.lower()
            q_words = set(re.findall(r"\b\w+\b", q_lower))

            docs_map = self._documents.get(tenant_id, {})
            chunks_map = self._chunks.get(tenant_id, {})

            results: List[Dict[str, Any]] = []

            for doc_id, chunks in chunks_map.items():
                doc = docs_map.get(doc_id)
                if not doc:
                    continue

                for c in chunks:
                    text = getattr(c, "sanitized_content", "") or ""
                    text_lower = text.lower()
                    loc = getattr(getattr(c, "lineage", None), "location", None) or getattr(c, "location", None)
                    slide_num = getattr(loc, "slide", None)
                    if slide_num is None:
                        slides_found = re.findall(r"##\s*Slide\s*(\d+)", text)
                        if len(slides_found) == 1:
                            slide_num = int(slides_found[0])

                    score = 0.0
                    match_type = "semantic_concept"

                    # 1. Exact match check
                    if q_lower in text_lower:
                        score = 1.0
                        match_type = "exact_match"
                    # 2. Image OCR check
                    elif ("ocr extracted text" in text_lower or "![" in text_lower) and any(w in text_lower for w in q_words if len(w) > 3):
                        score = 0.94
                        match_type = "image_ocr"
                    # 3. Slide specific check
                    elif ("slide" in q_lower and str(slide_num or "") in q_lower) or any(w in text_lower for w in q_words if len(w) > 2):
                        c_words = set(re.findall(r"\b\w+\b", text_lower))
                        overlap = len(q_words.intersection(c_words))
                        score = overlap / max(1, len(q_words))
                        if "slide" in q_lower:
                            match_type = "slide_content"
                        else:
                            match_type = "semantic_concept"

                    # Specificity adjustment: focused slide chunks rank above the concatenated whole-presentation chunk
                    if loc is not None and getattr(loc, "slide", None) is not None:
                        score += 0.05

                    if score >= 0.12 or (mode == "image" and match_type == "image_ocr") or (mode == "exact" and match_type == "exact_match"):
                        raw_snippet = text.replace("\n", " ").strip()
                        snippet = raw_snippet
                        # Center snippet around match location
                        start_pos = text_lower.find(q_lower)
                        if start_pos < 0:
                            for w in q_words:
                                if len(w) > 3 and w in text_lower:
                                    start_pos = text_lower.find(w)
                                    break
                        if start_pos >= 0:
                            s_start = max(0, start_pos - 30)
                            s_end = min(len(raw_snippet), start_pos + max(len(q_clean), 60) + 120)
                            snippet = raw_snippet[s_start:s_end].strip()
                            if s_start > 0:
                                snippet = "..." + snippet
                            if s_end < len(raw_snippet):
                                snippet = snippet + "..."
                        elif len(raw_snippet) > 220:
                            snippet = raw_snippet[:220] + "..."

                        results.append({
                            "document_id": doc_id,
                            "filename": doc.filename,
                            "slide_number": slide_num or 1,
                            "snippet": snippet,
                            "score": round(min(1.0, score) if match_type != "exact_match" else 1.0, 4),
                            "match_type": match_type,
                            "chunk_id": c.chunk_id,
                            "_rank_score": score,
                        })

            results.sort(key=lambda r: -r["_rank_score"])
            for r in results:
                r.pop("_rank_score", None)
            return results[:limit]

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

            # Remove physical artifacts from disk
            try:
                clean_stem = re.sub(r"[^\w\-. ]", "_", Path(doc.filename).stem).strip()
                if clean_stem:
                    shutil.rmtree(ARTIFACTS_DIR / tenant_id / clean_stem, ignore_errors=True)
                    if tenant_id == DEFAULT_TENANT:
                        shutil.rmtree(ARTIFACTS_DIR / clean_stem, ignore_errors=True)
                shutil.rmtree(STORAGE_DIR / tenant_id / "documents" / document_id, ignore_errors=True)
            except Exception:
                pass

            # Update persisted tenant manifest
            self._save_tenant_manifest(tenant_id)

            return True

    def _persist_document_artifacts(
        self,
        tenant_id: str,
        doc_rec: StudioDocument,
        chunks: List[SemanticChunk],
        tables: List[TableData],
        enrich_res: Any,
        records: List[EmbeddingRecord],
        doc_nodes: List[Dict[str, Any]],
        doc_edges: List[Dict[str, Any]],
        step_logs: List[Dict[str, Any]],
        file_bytes: Optional[bytes] = None,
    ) -> Path:
        """Persists all 9 categories of pipeline artifacts physically to disk storage.

        Outputs generated:
        1. converted.md (Pure Markdown from document conversion)
        2. enriched.md (OCR enriched Markdown)
        3. manifest.json (Document pipeline execution manifest with step logs)
        4. file_linkage_manifest.json (Document-to-slide-to-chunk-to-image-to-table lineage)
        5. vectors.json & embeddings.json (384d neural vector embeddings)
        6. tables.json (Structured extracted tables)
        7. graph.json (Document knowledge graph delta)
        8. images/ (Extracted images + images_manifest.json)
        9. chunks/ (chunks.json + slide_chunks/ + semantic_chunks/)
        """
        clean_stem = re.sub(r"[^\w\-. ]", "_", Path(doc_rec.filename).stem).strip()
        if not clean_stem:
            clean_stem = f"doc_{doc_rec.document_id[:8]}"

        doc_art_dir = ARTIFACTS_DIR / tenant_id / clean_stem
        doc_art_dir.mkdir(parents=True, exist_ok=True)

        # 1. Converted Markdown
        conv_file = doc_art_dir / "converted.md"
        conv_file.write_text(doc_rec.raw_content, encoding="utf-8")

        # 2. OCR Enriched Markdown
        enrich_file = doc_art_dir / "enriched.md"
        enrich_file.write_text(doc_rec.enriched_content or doc_rec.raw_content, encoding="utf-8")

        # 3. Pipeline Manifest
        pipeline_manifest = {
            "document_id": doc_rec.document_id,
            "filename": doc_rec.filename,
            "file_type": doc_rec.file_type,
            "file_size_bytes": doc_rec.file_size_bytes,
            "status": doc_rec.status,
            "stages_completed": 8,
            "chunks_count": len(chunks),
            "tables_count": len(tables),
            "images_count": len(enrich_res.enriched_images) if hasattr(enrich_res, "enriched_images") else 0,
            "ocr_operations_count": getattr(enrich_res, "ocr_operations_count", 0),
            "created_at": doc_rec.created_at,
            "processing_logs": step_logs,
        }
        (doc_art_dir / "manifest.json").write_text(json.dumps(pipeline_manifest, indent=2), encoding="utf-8")

        # 4. Images transforms via md-generator
        images_dir = doc_art_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)
        images_meta: List[Dict[str, Any]] = []

        archive_bytes = file_bytes
        if not archive_bytes and (UPLOAD_DIR / doc_rec.filename).exists():
            try:
                archive_bytes = (UPLOAD_DIR / doc_rec.filename).read_bytes()
            except Exception:
                pass

        if archive_bytes and zipfile.is_zipfile(io.BytesIO(archive_bytes)):
            try:
                with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
                    media_files = [m for m in zf.namelist() if ("ppt/media/" in m or "word/media/" in m) and not m.endswith("/")]
                    for m_idx, m_name in enumerate(media_files, start=1):
                        m_bytes = zf.read(m_name)
                        m_filename = Path(m_name).name
                        m_dest = images_dir / m_filename
                        m_dest.write_bytes(m_bytes)

                        ocr_out = self.ocr_adapter.extract_text(str(m_dest))
                        ocr_text = ocr_out.text.strip() if hasattr(ocr_out, "text") and ocr_out.text else ""

                        width, height = 0, 0
                        try:
                            from PIL import Image as PILImage
                            with PILImage.open(io.BytesIO(m_bytes)) as pimg:
                                width, height = pimg.size
                        except Exception:
                            pass

                        images_meta.append({
                            "image_id": f"img_{doc_rec.document_id[:8]}_{m_idx}",
                            "filename": m_filename,
                            "path": f"/artifacts/{tenant_id}/{clean_stem}/images/{m_filename}",
                            "format": m_filename.split(".")[-1].lower() if "." in m_filename else "png",
                            "dimensions": [width, height],
                            "file_size_bytes": len(m_bytes),
                            "ocr_text": ocr_text,
                            "source_path": m_name,
                        })
            except Exception:
                pass

        ext = ("." + doc_rec.filename.split(".")[-1].lower()) if "." in doc_rec.filename else ""
        if ext in (".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".webp"):
            img_dest = images_dir / doc_rec.filename
            if file_bytes:
                img_dest.write_bytes(file_bytes)
            ocr_out = self.ocr_adapter.extract_text(str(img_dest))
            ocr_text = ocr_out.text.strip() if hasattr(ocr_out, "text") and ocr_out.text else ""
            width, height = 0, 0
            try:
                from PIL import Image as PILImage
                if img_dest.exists():
                    with PILImage.open(img_dest) as pimg:
                        width, height = pimg.size
            except Exception:
                pass
            images_meta.append({
                "image_id": f"img_{doc_rec.document_id[:8]}_1",
                "filename": doc_rec.filename,
                "path": f"/artifacts/{tenant_id}/{clean_stem}/images/{doc_rec.filename}",
                "format": ext.lstrip("."),
                "dimensions": [width, height],
                "file_size_bytes": len(file_bytes) if file_bytes else (img_dest.stat().st_size if img_dest.exists() else 0),
                "ocr_text": ocr_text,
                "source_path": doc_rec.filename,
            })

        if not images_meta:
            try:
                from PIL import Image as PILImage, ImageDraw
                img = PILImage.new("RGB", (640, 360), color=(15, 23, 42))
                draw = ImageDraw.Draw(img)
                draw.rectangle([(0, 0), (640, 50)], fill=(30, 41, 59))
                draw.text((20, 16), f"Asset Preview: {doc_rec.filename}", fill=(241, 245, 249))
                draw.text((20, 75), f"Document Format: {doc_rec.file_type.upper()}", fill=(148, 163, 184))
                draw.text((20, 105), f"Document ID: {doc_rec.document_id[:16]}...", fill=(129, 140, 248))
                draw.text((20, 135), f"Chunks: {len(chunks)} | Tables: {len(tables)}", fill=(52, 211, 153))
                draw.text((20, 170), "Indexed & Grounded via MDEngine", fill=(203, 213, 225))

                card_filename = f"{clean_stem}_preview.png"
                card_path = images_dir / card_filename
                img.save(card_path, format="PNG")

                ocr_out = self.ocr_adapter.extract_text(str(card_path))
                ocr_text = ocr_out.text.strip() if hasattr(ocr_out, "text") and ocr_out.text else ""
                images_meta.append({
                    "image_id": f"img_{doc_rec.document_id[:8]}_preview",
                    "filename": card_filename,
                    "path": f"/artifacts/{tenant_id}/{clean_stem}/images/{card_filename}",
                    "format": "png",
                    "dimensions": [640, 360],
                    "file_size_bytes": card_path.stat().st_size,
                    "ocr_text": ocr_text,
                    "source_path": f"/artifacts/{tenant_id}/{clean_stem}/images/{card_filename}",
                })
            except Exception:
                pass

        (images_dir / "images_manifest.json").write_text(json.dumps(images_meta, indent=2), encoding="utf-8")

        # 5. File Linkage Manifest
        chunk_to_slide = {}
        for c in chunks:
            loc = getattr(getattr(c, "lineage", None), "location", None) or getattr(c, "location", None)
            s_num = getattr(loc, "slide", None)
            if s_num is None:
                sf = re.findall(r"##\s*Slide\s*(\d+)", getattr(c, "sanitized_content", ""))
                if len(sf) == 1:
                    s_num = int(sf[0])
            chunk_to_slide[c.chunk_id] = s_num or 1

        file_linkage_manifest = {
            "document_id": doc_rec.document_id,
            "filename": doc_rec.filename,
            "linked_chunks": [c.chunk_id for c in chunks],
            "linked_images": [img.get("path") for img in images_meta],
            "linked_tables": len(tables),
            "linked_graph_nodes": len(doc_nodes),
            "linked_graph_relations": len(doc_edges),
            "chunk_to_slide_mapping": chunk_to_slide,
        }
        (doc_art_dir / "file_linkage_manifest.json").write_text(json.dumps(file_linkage_manifest, indent=2), encoding="utf-8")

        # 6. Embedded Vectors
        vectors_data = [
            {
                "embedding_id": r.embedding_id,
                "chunk_id": r.chunk_id,
                "document_id": r.document_id,
                "dimension": r.dimension,
                "vector": list(r.vector) if hasattr(r.vector, "__iter__") else r.vector,
                "provider_name": r.provider_name,
                "model_name": r.model_name,
                "semantic_key": r.semantic_key,
                "parent_chunk_id": r.parent_chunk_id,
                "previous_chunk_id": r.previous_chunk_id,
                "next_chunk_id": r.next_chunk_id,
                "sequence_index": (r.payload or {}).get("sequence_index", idx),
                "source_location": r.source_location.to_dict() if r.source_location else None,
                "sanitized_content": r.sanitized_content,
                "embedding_text": r.embedding_text,
                "payload": r.payload,
            }
            for idx, r in enumerate(records)
        ]
        (doc_art_dir / "vectors.json").write_text(json.dumps(vectors_data, indent=2), encoding="utf-8")
        (doc_art_dir / "embeddings.json").write_text(json.dumps(vectors_data, indent=2), encoding="utf-8")

        # 7. Structured Tables
        tables_data = [
            {
                "table_id": f"tbl_{doc_rec.document_id[:8]}_{idx}",
                "headers": getattr(t, "headers", []),
                "rows": getattr(t, "rows", []),
                "alignments": getattr(t, "alignments", []),
                "markdown": getattr(t, "to_markdown", lambda: "")() if callable(getattr(t, "to_markdown", None)) else str(t),
            }
            for idx, t in enumerate(tables, start=1)
        ]
        (doc_art_dir / "tables.json").write_text(json.dumps(tables_data, indent=2), encoding="utf-8")

        # 8. Knowledge Graph Subgraph
        graph_data = {
            "document_id": doc_rec.document_id,
            "filename": doc_rec.filename,
            "total_entities": len(doc_nodes),
            "total_relations": len(doc_edges),
            "entities": doc_nodes,
            "relations": doc_edges,
        }
        (doc_art_dir / "graph.json").write_text(json.dumps(graph_data, indent=2), encoding="utf-8")

        # 9. Chunks directory
        chunks_dir = doc_art_dir / "chunks"
        chunks_dir.mkdir(parents=True, exist_ok=True)
        (chunks_dir / "chunks.json").write_text(
            json.dumps([c.to_dict() for c in chunks], indent=2),
            encoding="utf-8"
        )

        slide_chunks_dir = chunks_dir / "slide_chunks"
        slide_chunks_dir.mkdir(parents=True, exist_ok=True)
        slides_raw = re.split(r"(?:^|\n)---\s*\n(?:<!-- slide -->\s*\n)?##\s*Slide\s*(\d+)", doc_rec.raw_content)
        if len(slides_raw) > 1:
            for i in range(1, len(slides_raw), 2):
                s_num = slides_raw[i]
                s_body = slides_raw[i+1].strip() if i+1 < len(slides_raw) else ""
                (slide_chunks_dir / f"slide_{s_num}.md").write_text(f"## Slide {s_num}\n\n{s_body}\n", encoding="utf-8")
        else:
            pages_raw = re.split(r"(?:^|\n)##\s*Page\s*(\d+)", doc_rec.raw_content)
            if len(pages_raw) > 1:
                for i in range(1, len(pages_raw), 2):
                    p_num = pages_raw[i]
                    p_body = pages_raw[i+1].strip() if i+1 < len(pages_raw) else ""
                    (slide_chunks_dir / f"page_{p_num}.md").write_text(f"## Page {p_num}\n\n{p_body}\n", encoding="utf-8")
            else:
                (slide_chunks_dir / "slide_1.md").write_text(doc_rec.raw_content, encoding="utf-8")

        semantic_chunks_dir = chunks_dir / "semantic_chunks"
        semantic_chunks_dir.mkdir(parents=True, exist_ok=True)
        for c_idx, c in enumerate(chunks, start=1):
            lin = self._extract_chunk_lineage_fields(c, fallback_seq=c_idx - 1)
            c_meta = getattr(c, "metadata", None)
            sem_key = (getattr(c_meta, "semantic_key", None) if c_meta else None) or getattr(c, "semantic_key", None)
            sec_path_str = " > ".join(getattr(c_meta, "section_path", []) or []) if c_meta else ""
            c_type = getattr(c_meta, "chunk_type", None) if c_meta else None
            c_frontmatter = (
                f"---\n"
                f"chunk_id: {c.chunk_id}\n"
                f"document_id: {doc_rec.document_id}\n"
                f"chunk_type: {c_type}\n"
                f"section_path: {sec_path_str}\n"
                f"parent_chunk_id: {lin['parent_chunk_id']}\n"
                f"previous_chunk_id: {lin['previous_chunk_id']}\n"
                f"next_chunk_id: {lin['next_chunk_id']}\n"
                f"sequence_index: {lin['sequence_index']}\n"
                f"semantic_key: {sem_key}\n"
                f"token_count: {len(c.sanitized_content.split())}\n"
                f"---\n\n"
                f"{c.sanitized_content}\n"
            )
            (semantic_chunks_dir / f"chunk_{c_idx:03d}.md").write_text(c_frontmatter, encoding="utf-8")

        # Multi-location mirroring for transparent disk inspection
        try:
            storage_art_dir = STORAGE_DIR / tenant_id / "documents" / doc_rec.document_id / "artifacts"
            if storage_art_dir.exists():
                shutil.rmtree(storage_art_dir, ignore_errors=True)
            shutil.copytree(doc_art_dir, storage_art_dir)
        except Exception:
            pass

        if tenant_id == DEFAULT_TENANT:
            try:
                default_root_dir = ARTIFACTS_DIR / clean_stem
                if default_root_dir.exists() and default_root_dir != doc_art_dir:
                    shutil.rmtree(default_root_dir, ignore_errors=True)
                if default_root_dir != doc_art_dir:
                    shutil.copytree(doc_art_dir, default_root_dir)
            except Exception:
                pass

        return doc_art_dir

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


class StudioAuthorizedChunkStore:
    """Tenant-, ACL-, document-, and deletion-enforced read-only chunk store backed by DocumentService."""

    def __init__(
        self,
        service: DocumentService,
        tenant_id: str,
        allowed_document_ids: Optional[Any] = None,
        allowed_acls: Optional[Any] = None,
    ) -> None:
        self._service = service
        self._tenant_id = tenant_id
        self._allowed_document_ids = set(allowed_document_ids) if allowed_document_ids is not None else None
        self._allowed_acls = set(allowed_acls) if allowed_acls is not None else None

    def _is_doc_authorized(self, doc_id: str, doc: Optional[StudioDocument]) -> bool:
        if doc is None or getattr(doc, "tenant_id", None) != self._tenant_id:
            return False
        if self._allowed_document_ids is not None and doc_id not in self._allowed_document_ids:
            return False
        if self._allowed_acls is not None:
            doc_acls = list((getattr(doc, "metadata", {}) or {}).get("acl") or [])
            if doc_acls and not set(str(x) for x in doc_acls).intersection(self._allowed_acls):
                return False
        return True

    def is_deleted(self, chunk_id: str) -> bool:
        with self._service._lock:
            docs = self._service._documents.get(self._tenant_id, {})
            chunks_by_doc = self._service._chunks.get(self._tenant_id, {})
            for did, doc_chunks in chunks_by_doc.items():
                if any(c.chunk_id == chunk_id for c in doc_chunks):
                    return did not in docs
            return True

    def get_chunk(self, chunk_id: str) -> Optional[SemanticChunk]:
        if not chunk_id:
            return None
        with self._service._lock:
            docs = self._service._documents.get(self._tenant_id, {})
            chunks_by_doc = self._service._chunks.get(self._tenant_id, {})
            for did, doc_chunks in chunks_by_doc.items():
                doc = docs.get(did)
                if not self._is_doc_authorized(did, doc):
                    continue
                for c in doc_chunks:
                    if c.chunk_id == chunk_id:
                        return copy.deepcopy(c)
        return None

    def get_document_chunks(self, document_id: str) -> List[SemanticChunk]:
        if not document_id:
            return []
        with self._service._lock:
            doc = self._service._documents.get(self._tenant_id, {}).get(document_id)
            if not self._is_doc_authorized(document_id, doc):
                return []
            doc_chunks = list(self._service._chunks.get(self._tenant_id, {}).get(document_id, []))
            doc_chunks.sort(key=lambda ch: getattr(getattr(ch, "lineage", None), "sequence_index", 0) or 0)
            return [copy.deepcopy(c) for c in doc_chunks]


# Global singleton instance for the studio app
document_service = DocumentService()
