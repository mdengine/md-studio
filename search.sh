#!/usr/bin/env bash
# CLI Hybrid Search Script (Dense + BM25 + Phrase + Exact)
# Compliant with Prompt 03: supports positional queries, --mode, --json, and --tenant flags
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="${SCRIPT_DIR}/../md-generator/src:${SCRIPT_DIR}:${PYTHONPATH}"

if [ $# -eq 0 ]; then
    echo "Usage: ./search.sh [options] \"<query_string>\""
    echo "       ./search.sh \"dealer onboarding\""
    echo "       ./search.sh --mode semantic \"fraud prevention\""
    echo "       ./search.sh --mode vector \"credit limits\""
    echo "       ./search.sh --json \"cutoff time\""
    exit 1
fi

# If first argument starts with tenant- and there are 2 arguments where first is tenant
if [[ "$1" =~ ^tenant- ]] && [ $# -ge 2 ]; then
    TENANT="$1"
    shift
    python3 "${SCRIPT_DIR}/search.py" --tenant "$TENANT" "$@"
else
    python3 "${SCRIPT_DIR}/search.py" "$@"
fi
