#!/usr/bin/env bash
# Enterprise MD Studio Linux/macOS Startup Script
set -e
export PYTHONPATH="../md-generator/src:${PYTHONPATH}"
echo "Starting Enterprise MD Studio Server on http://127.0.0.1:8000 ..."
python3 -m uvicorn app:app --host 0.0.0.0 --port 8000
