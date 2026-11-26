from __future__ import annotations

"""P0 Release Gate Verification: Real OS Process Crash & Lock Recovery."""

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

    # Worker script that acquires lock and holds it
    worker_script = tmp_path / "lock_worker_proc.py"
    worker_script.write_text(f"""
import sys, time
from pathlib import Path

# Add project root to path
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
""", encoding="utf-8")

    # Step 1: Launch worker process in separate OS process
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

    # Step 2: Verify that parent process is strictly blocked while worker holds lock
    blocked_by_timeout = False
    t0 = time.time()
    try:
        with _interprocess_file_lock(lock_file, timeout=0.2):
            pass
    except TimeoutError:
        blocked_by_timeout = True

    assert blocked_by_timeout, "Parent should not be able to acquire lock while worker process holds it!"
    assert time.time() - t0 >= 0.15

    # Step 3: Forcibly terminate the worker process at OS level mid-flight
    proc.kill()
    proc.wait()
    assert proc.returncode is not None, "Worker process should be terminated"

    # Step 4: Verify that the OS automatically released the file lock
    # Subsequent acquisition MUST succeed immediately (< 0.5s) without manual cleanup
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

    # Hold lock in parent
    with _interprocess_file_lock(lock_file, timeout=1.0):
        # Nested acquisition on same file with short timeout must fail cleanly
        with pytest.raises(TimeoutError):
            with _interprocess_file_lock(lock_file, timeout=0.1):
                pass
