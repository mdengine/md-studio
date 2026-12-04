from __future__ import annotations

"""Evaluation and Benchmark Service for MD Studio.

Orchestrates evaluation dataset management (curated vs synthetic),
benchmark runs, baseline regression diffing, and export in Markdown, CSV, and JSON.
"""

from pathlib import Path
import time
from typing import Any, Dict, List, Optional
from fastapi import HTTPException

from md_generator.evaluation import (
    EvaluationDataset,
    EvaluationSample,
    BenchmarkRun,
    DatasetManager,
    SyntheticDatasetGenerator,
    BenchmarkRunner,
    BaselineManager,
    EvaluationReporter,
    RunComparisonResult,
)
from md_generator.retrieval import EnterpriseHybridRetriever
from services.document_service import document_service
from config import STORAGE_DIR


class EvaluationService:
    """Manages datasets, benchmark runs, and baseline comparisons."""

    def __init__(self) -> None:
        # tenant_id -> dataset_id -> EvaluationDataset
        self._datasets: Dict[str, Dict[str, EvaluationDataset]] = {}
        # tenant_id -> run_id -> BenchmarkRun
        self._runs: Dict[str, Dict[str, BenchmarkRun]] = {}
        # tenant_id -> baseline BenchmarkRun
        self._baselines: Dict[str, BenchmarkRun] = {}

        self.baseline_manager = BaselineManager()

    def _ensure_tenant(self, tenant_id: str) -> None:
        if tenant_id not in self._datasets:
            self._datasets[tenant_id] = {}
            self._runs[tenant_id] = {}
            # Restore datasets and runs from disk if available
            eval_dir = STORAGE_DIR / tenant_id / "benchmarks"
            if eval_dir.exists():
                import json
                for f in eval_dir.glob("dataset_*.json"):
                    try:
                        data = json.loads(f.read_text(encoding="utf-8"))
                        ds = EvaluationDataset.from_dict(data)
                        self._datasets[tenant_id][ds.dataset_id] = ds
                    except Exception:
                        pass
                for f in eval_dir.glob("run_*.json"):
                    try:
                        data = json.loads(f.read_text(encoding="utf-8"))
                        # Reconstruct light representation
                        from md_generator.evaluation.models import BenchmarkRun
                        run = BenchmarkRun(
                            run_id=data["run_id"],
                            dataset_id=data["dataset_id"],
                            dataset_type=data.get("dataset_type", "synthetic"),
                            timestamp=data.get("timestamp", 0.0),
                            configuration=data.get("configuration", {}),
                            aggregate_metrics=data.get("aggregate_metrics", {}),
                            sample_results=[],
                            duration_seconds=data.get("duration_seconds", 0.0),
                            status=data.get("status", "completed"),
                        )
                        self._runs[tenant_id][run.run_id] = run
                        if tenant_id not in self._baselines:
                            self._baselines[tenant_id] = run
                    except Exception:
                        pass

    def list_datasets(self, tenant_id: str) -> List[Dict[str, Any]]:
        self._ensure_tenant(tenant_id)
        res = []
        for d in self._datasets[tenant_id].values():
            res.append({
                "dataset_id": d.dataset_id,
                "name": d.name,
                "description": d.description,
                "dataset_type": d.dataset_type,
                "created_at": d.created_at,
                "samples_count": len(d.samples),
            })
        return res

    def get_dataset(self, dataset_id: str, tenant_id: str) -> Optional[EvaluationDataset]:
        self._ensure_tenant(tenant_id)
        return self._datasets[tenant_id].get(dataset_id)

    def create_synthetic_dataset(
        self,
        document_id: str,
        tenant_id: str,
        name: Optional[str] = None,
        max_samples: int = 15,
    ) -> EvaluationDataset:
        self._ensure_tenant(tenant_id)
        doc = document_service.get_document(document_id, tenant_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found.")

        chunks = document_service.get_chunks(document_id, tenant_id)
        sem_doc = document_service.chunker.chunk_document  # chunker reference

        # Create SemanticDocument representation
        from md_generator.semantic.model.schema import SemanticDocument
        s_doc = SemanticDocument(
            schema_version="1.0",
            document_id=doc.document_id,
            sanitized_content=doc.enriched_content,
            document_type="document",
        )

        gen = SyntheticDatasetGenerator(tenant_id=tenant_id)
        ds = gen.generate_from_document(
            document=s_doc,
            chunks=chunks,
            dataset_id=f"syn_{doc.document_id[:12]}_{int(time.time())}",
            max_samples=max_samples,
        )
        if name:
            ds.name = name

        self._datasets[tenant_id][ds.dataset_id] = ds

        # Persist synthetic dataset atomically so cold-start recovery restores full datasets
        try:
            import json
            eval_dir = STORAGE_DIR / tenant_id / "benchmarks"
            eval_dir.mkdir(parents=True, exist_ok=True)
            ds_file = eval_dir / f"dataset_{ds.dataset_id}.json"
            tmp_ds = eval_dir / f"dataset_{ds.dataset_id}.json.tmp"
            tmp_ds.write_text(json.dumps(ds.to_dict(), indent=2), encoding="utf-8")
            tmp_ds.replace(ds_file)
        except Exception:
            pass

        return ds

    def run_benchmark(
        self,
        dataset_id: str,
        tenant_id: str,
        top_k: int = 5,
    ) -> BenchmarkRun:
        self._ensure_tenant(tenant_id)
        dataset = self.get_dataset(dataset_id, tenant_id)
        if dataset is None:
            raise HTTPException(status_code=404, detail="Dataset not found.")

        document_service._ensure_tenant_resources(tenant_id)
        vstore = document_service.vector_stores.get(tenant_id)
        bm25 = document_service.bm25_indices.get(tenant_id)
        retriever: Optional[EnterpriseHybridRetriever] = None
        if vstore is not None and bm25 is not None:
            retriever = EnterpriseHybridRetriever(
                vector_store=vstore,
                embedding_provider=document_service.embedding_provider,
                tenant_id=tenant_id,
                bm25_index=bm25,
                top_k=top_k,
            )

        runner = BenchmarkRunner(retriever=retriever, top_k=top_k)
        run = runner.run_benchmark(dataset)

        self._runs[tenant_id][run.run_id] = run

        # Set as baseline if none exists
        if tenant_id not in self._baselines:
            self._baselines[tenant_id] = run

        # Persist benchmark run to disk atomically
        try:
            import json
            eval_dir = STORAGE_DIR / tenant_id / "benchmarks"
            eval_dir.mkdir(parents=True, exist_ok=True)
            run_file = eval_dir / f"run_{run.run_id}.json"
            tmp_run = eval_dir / f"run_{run.run_id}.json.tmp"
            tmp_run.write_text(json.dumps(run.to_dict(), indent=2), encoding="utf-8")
            tmp_run.replace(run_file)
        except Exception:
            pass

        return run

    def list_runs(self, tenant_id: str) -> List[Dict[str, Any]]:
        self._ensure_tenant(tenant_id)
        res = []
        for r in self._runs[tenant_id].values():
            res.append({
                "run_id": r.run_id,
                "dataset_id": r.dataset_id,
                "dataset_type": r.dataset_type,
                "timestamp": r.timestamp,
                "duration_seconds": round(r.duration_seconds, 2),
                "status": r.status,
                "samples_count": len(r.sample_results),
                "aggregate_metrics": r.aggregate_metrics,
            })
        res.sort(key=lambda x: -x["timestamp"])
        return res

    def get_run(self, run_id: str, tenant_id: str) -> Optional[BenchmarkRun]:
        self._ensure_tenant(tenant_id)
        return self._runs[tenant_id].get(run_id)

    def set_baseline(self, run_id: str, tenant_id: str) -> BenchmarkRun:
        self._ensure_tenant(tenant_id)
        run = self.get_run(run_id, tenant_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")
        self._baselines[tenant_id] = run
        return run

    def get_comparison(self, run_id: str, tenant_id: str) -> RunComparisonResult:
        self._ensure_tenant(tenant_id)
        run = self.get_run(run_id, tenant_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")

        baseline = self._baselines.get(tenant_id, run)
        return self.baseline_manager.compare_runs(run, baseline, warning_threshold_pct=5.0)

    def export_report(self, run_id: str, tenant_id: str, format_type: str = "markdown") -> str:
        self._ensure_tenant(tenant_id)
        run = self.get_run(run_id, tenant_id)
        if not run:
            raise HTTPException(status_code=404, detail="Run not found.")

        comp = self.get_comparison(run_id, tenant_id) if tenant_id in self._baselines else None

        if format_type.lower() == "csv":
            return EvaluationReporter.generate_csv_report(run)
        elif format_type.lower() == "json":
            return EvaluationReporter.generate_json_report(run)
        else:
            return EvaluationReporter.generate_markdown_report(run, comparison=comp)


# Global singleton instance
evaluation_service = EvaluationService()
