from __future__ import annotations

"""P0 Release Gate Verification: Real OS Process Crash, Finally Release, and Concurrent Writers."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import pytest

from services.document_service import _interprocess_file_lock


def test_real_os_process_termination_lock_recovery(tmp_path: Path):
    """
    Test real OS-level locks using separately launched worker processes.
    Terminate a worker while holding a lock (via SIGKILL / TerminateProcess).
    Verify that the operating system immediately releases kernel-held file locks
    and recovery/subsequent lock acquisition succeeds without stale lock file deletion.
    """
    lock_file = tmp_path / "manifest_execution.lock"
    assert not lock_file.exists()

    worker_script = tmp_path / "lock_worker_proc.py"
    worker_script.write_text(
        f"""
import sys, time
from pathlib import Path

sys.path.insert(0, r"{Path(__file__).parents[1]}")
from services.document_service import _interprocess_file_lock

lock_path = Path(r"{lock_file}")
print("WORKER: Requesting lock...", flush=True)
try:
    with _interprocess_file_lock(lock_path, timeout=5.0):
        print("WORKER: Lock acquired! Sleeping...", flush=True)
        while True:
            time.sleep(0.1)
except Exception as e:
    print(f"WORKER ERROR: {{e}}", flush=True)
""",
        encoding="utf-8",
    )

    proc = subprocess.Popen(
        [sys.executable, str(worker_script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    line1 = proc.stdout.readline()
    assert "Requesting lock" in line1
    line2 = proc.stdout.readline()
    assert "Lock acquired" in line2, f"Worker failed to acquire lock: {line2}"

    blocked_by_timeout = False
    t0 = time.time()
    try:
        with _interprocess_file_lock(lock_file, timeout=0.2):
            pass
    except TimeoutError:
        blocked_by_timeout = True

    assert blocked_by_timeout, "Parent should not be able to acquire lock while worker process holds it!"
    assert time.time() - t0 >= 0.15

    proc.kill()
    proc.wait()
    assert proc.returncode is not None, "Worker process should be terminated"

    recovered = False
    t1 = time.time()
    with _interprocess_file_lock(lock_file, timeout=1.0):
        recovered = True

    elapsed = time.time() - t1
    assert recovered, "Parent failed to acquire lock after worker process termination!"
    assert elapsed < 0.5, f"Lock recovery took too long: {elapsed}s"


def test_lock_timeout_rejection(tmp_path: Path):
    """Verify that lock acquisition properly raises TimeoutError instead of failing silently."""
    lock_file = tmp_path / "timeout_test.lock"

    with _interprocess_file_lock(lock_file, timeout=1.0):
        with pytest.raises(TimeoutError):
            with _interprocess_file_lock(lock_file, timeout=0.1):
                pass


def test_lock_released_on_exception_finally(tmp_path: Path):
    """Verify that raising an exception inside lock context releases the OS lock cleanly in finally."""
    lock_file = tmp_path / "finally_release.lock"

    with pytest.raises(RuntimeError, match="Simulated write failure"):
        with _interprocess_file_lock(lock_file, timeout=1.0):
            raise RuntimeError("Simulated write failure")

    # Immediate re-acquisition must succeed cleanly
    reacquired = False
    with _interprocess_file_lock(lock_file, timeout=0.5):
        reacquired = True
    assert reacquired is True


def test_concurrent_multiprocess_writers_with_locking(tmp_path: Path):
    """Spawns 4 independent OS worker processes concurrently ingesting to the same tenant storage.

    Verifies OS-level lock acquisition, serialization, manifest merge, and zero lost updates.
    """
    isolated_data = tmp_path / "mp_data"
    isolated_artifacts = isolated_data / "artifacts"
    isolated_data.mkdir(parents=True, exist_ok=True)
    isolated_artifacts.mkdir(parents=True, exist_ok=True)

    tenant_id = "tenant_mp_os_workers"
    studio_dir = Path(__file__).resolve().parents[1]
    core_src = (studio_dir.parent / "md-generator" / "src").resolve()

    worker_script = tmp_path / "concurrent_writer.py"
    worker_script.write_text(
        f"""
import os, sys
idx = int(sys.argv[1])
os.environ["STUDIO_DATA_DIR"] = r"{isolated_data}"
os.environ["STUDIO_ARTIFACTS_DIR"] = r"{isolated_artifacts}"
sys.path.insert(0, r"{studio_dir}")
if os.path.exists(r"{core_src}"):
    sys.path.insert(0, r"{core_src}")

from services.document_service import DocumentService
svc = DocumentService()
rec = svc.ingest_document(
    filename=f"os_worker_doc_{{idx}}.md",
    content=f"# OS Worker {{idx}}\\n\\nConcurrent process write verification record {{idx}}.",
    tenant_id="{tenant_id}",
)
print(f"WRITTEN:{{rec.document_id}}", flush=True)
""",
        encoding="utf-8",
    )

    env = os.environ.copy()
    env["STUDIO_DATA_DIR"] = str(isolated_data)
    env["STUDIO_ARTIFACTS_DIR"] = str(isolated_artifacts)

    procs = [
        subprocess.Popen(
            [sys.executable, str(worker_script), str(i)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        for i in range(4)
    ]

    for i, p in enumerate(procs):
        out, err = p.communicate(timeout=30)
        assert p.returncode == 0, f"Worker {i} failed ({p.returncode}): {err}\n{out}"
        assert "WRITTEN:" in out

    manifest_file = isolated_data / "storage" / tenant_id / "documents.json"
    assert manifest_file.exists()
    persisted = json.loads(manifest_file.read_text(encoding="utf-8"))
    filenames = {d["filename"] for d in persisted}
    assert filenames == {f"os_worker_doc_{i}.md" for i in range(4)}, f"Lost updates detected: {filenames}"
