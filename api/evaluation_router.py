from __future__ import annotations

"""Evaluation and Benchmark Dashboard API Router."""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from auth import UserContext, get_current_user
from services.evaluation_service import evaluation_service


router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])


class RunBenchmarkApiRequest(BaseModel):
    dataset_id: str
    top_k: int = 5


class CreateSyntheticDatasetRequest(BaseModel):
    document_id: str
    name: Optional[str] = None
    max_samples: int = 15


@router.get("/datasets")
def list_datasets(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Lists evaluation datasets with curated/synthetic labels."""
    ds = evaluation_service.list_datasets(user.tenant_id)
    return {
        "tenant_id": user.tenant_id,
        "total": len(ds),
        "datasets": ds,
    }


@router.post("/datasets/synthetic")
def generate_synthetic_dataset(
    req: CreateSyntheticDatasetRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Generates synthetic test cases from an ingested document."""
    ds = evaluation_service.create_synthetic_dataset(
        document_id=req.document_id,
        tenant_id=user.tenant_id,
        name=req.name,
        max_samples=req.max_samples,
    )
    return {
        "message": "Synthetic dataset generated successfully.",
        "dataset": ds.to_dict(),
    }


@router.post("/run")
def run_benchmark(
    req: RunBenchmarkApiRequest,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Executes benchmark evaluation across a dataset."""
    run = evaluation_service.run_benchmark(
        dataset_id=req.dataset_id,
        tenant_id=user.tenant_id,
        top_k=req.top_k,
    )
    return {
        "message": "Benchmark execution completed.",
        "run": run.to_dict(),
    }


@router.get("/runs")
def list_runs(user: UserContext = Depends(get_current_user)) -> Dict[str, Any]:
    """Lists historical benchmark runs for the current tenant."""
    runs = evaluation_service.list_runs(user.tenant_id)
    return {
        "tenant_id": user.tenant_id,
        "total": len(runs),
        "runs": runs,
    }


@router.get("/runs/{run_id}/comparison")
def get_run_comparison(
    run_id: str,
    user: UserContext = Depends(get_current_user),
) -> Dict[str, Any]:
    """Computes regression delta against the established baseline."""
    comp = evaluation_service.get_comparison(run_id, user.tenant_id)
    return comp.to_dict()


@router.get("/runs/{run_id}/report")
def export_report(
    run_id: str,
    format: str = "markdown",
    user: UserContext = Depends(get_current_user),
) -> Response:
    """Exports benchmark report in Markdown, CSV, or JSON format."""
    text = evaluation_service.export_report(run_id, user.tenant_id, format_type=format)
    media_type = "text/markdown"
    if format.lower() == "csv":
        media_type = "text/csv"
    elif format.lower() == "json":
        media_type = "application/json"

    return Response(content=text, media_type=media_type)
