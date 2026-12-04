#!/usr/bin/env python3
from __future__ import annotations

"""CLI Document Search Utility for MD Studio.

Supports multi-mode search (hybrid, semantic, vector, exact),
metadata filtering, and both tabular and JSON output formats.
Fully compliant with Prompt 03 specifications.
"""

import argparse
import json
from pathlib import Path
import sys

# Ensure paths
STUDIO_DIR = Path(__file__).resolve().parent
CORE_SRC = (STUDIO_DIR.parent / "md-generator" / "src").resolve()
if str(STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(STUDIO_DIR))
if str(CORE_SRC) not in sys.path:
    sys.path.insert(0, str(CORE_SRC))

from config import DEFAULT_TENANT
from services.document_service import document_service


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search indexed documents in MD Studio via hybrid, vector, semantic, or exact matching."
    )
    parser.add_argument(
        "query",
        nargs="?",
        default="",
        help="Search query string (e.g. 'Java thread synchronization', 'red-black tree invariants').",
    )
    parser.add_argument(
        "--mode",
        choices=["hybrid", "semantic", "vector", "exact", "image"],
        default="hybrid",
        help="Search retrieval mode (default: hybrid).",
    )
    parser.add_argument(
        "--tenant",
        default=DEFAULT_TENANT,
        help=f"Target tenant identifier (default: {DEFAULT_TENANT}).",
    )
    parser.add_argument(
        "--limit",
        "-k",
        type=int,
        default=5,
        help="Maximum candidate results to return (default: 5).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON results instead of human-readable text.",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    if not args.query:
        print("Error: Search query cannot be empty.")
        print("Usage: python search.py [options] \"<query_string>\"")
        print("       ./search.sh --mode semantic \"<query_string>\"")
        sys.exit(1)

    results = document_service.search_documents(
        query=args.query,
        tenant_id=args.tenant,
        mode=args.mode,
        limit=args.limit,
    )

    if args.json:
        output = {
            "query": args.query,
            "mode": args.mode,
            "tenant_id": args.tenant,
            "total_hits": len(results),
            "results": results,
        }
        print(json.dumps(output, indent=2))
        return

    print(f"\n=== MD Studio Search Results ===")
    print(f"Query:     \"{args.query}\"")
    print(f"Mode:      {args.mode.upper()} | Tenant: {args.tenant} | Hits: {len(results)}\n")

    if not results:
        print("No matching document passages or assets found.")
        return

    for idx, r in enumerate(results, start=1):
        score = r.get("score", 0.0)
        match_type = r.get("match_type", "semantic")
        filename = r.get("filename", "unknown")
        slide = r.get("slide_number", 1)
        chunk_id = r.get("chunk_id", "")[:16] + "..."
        snippet = r.get("snippet", "").strip().replace("\n", " ")

        print(f"[{idx}] Score: {score:.4f} | Type: {match_type:16} | Doc: {filename} (Slide/Page {slide})")
        print(f"    Chunk ID: {chunk_id}")
        print(f"    Snippet:  {snippet}\n")


if __name__ == "__main__":
    main()
