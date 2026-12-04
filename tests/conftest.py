from __future__ import annotations

"""Pytest session configuration: isolates test storage/artifacts from production data."""

import os
from pathlib import Path
import shutil
import tempfile


_TEST_ROOT = Path(tempfile.mkdtemp(prefix="md_studio_pytest_")).resolve()
_TEST_DATA = _TEST_ROOT / "data"
_TEST_ARTIFACTS = _TEST_DATA / "artifacts"
_TEST_DATA.mkdir(parents=True, exist_ok=True)
_TEST_ARTIFACTS.mkdir(parents=True, exist_ok=True)

# Set BEFORE app/config/services are imported anywhere in the test session
os.environ["STUDIO_DATA_DIR"] = str(_TEST_DATA)
os.environ["STUDIO_ARTIFACTS_DIR"] = str(_TEST_ARTIFACTS)


def pytest_sessionfinish(session, exitstatus):
    """Removes temporary session test data directory after suite completion."""
    try:
        shutil.rmtree(_TEST_ROOT, ignore_errors=True)
    except Exception:
        pass
