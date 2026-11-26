from __future__ import annotations

"""Enterprise MD Studio Application Configuration."""

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
from typing import List, Optional, Set

logger = logging.getLogger("md-studio.config")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("STUDIO_DATA_DIR", str(BASE_DIR / "data"))).resolve()
UPLOAD_DIR = DATA_DIR / "uploads"
STORAGE_DIR = DATA_DIR / "storage"
CACHE_DIR = DATA_DIR / "cache"

# Ensure runtime directories exist
for d in (DATA_DIR, UPLOAD_DIR, STORAGE_DIR, CACHE_DIR):
    d.mkdir(parents=True, exist_ok=True)

STUDIO_ENV = os.environ.get("STUDIO_ENV", "development").lower()
DEFAULT_TENANT = os.environ.get("STUDIO_DEFAULT_TENANT", "tenant-enterprise")
ALLOWED_EXTENSIONS: Set[str] = {".pdf", ".docx", ".pptx", ".md", ".txt"}
MAX_UPLOAD_SIZE_MB = int(os.environ.get("STUDIO_MAX_UPLOAD_SIZE_MB", "50"))
MAX_UPLOAD_SIZE_BYTES = MAX_UPLOAD_SIZE_MB * 1024 * 1024
DEFAULT_TOKEN_TTL_SECONDS = int(os.environ.get("STUDIO_TOKEN_TTL_SECONDS", "86400"))  # 24 hours

# Secret Key Resolution: Env Var -> Docker/K8s Secret File -> Development Fallback
def _resolve_secret_key(env: Optional[str] = None) -> str:
    current_env = (env or os.environ.get("STUDIO_ENV", STUDIO_ENV)).lower()
    secret_file = os.environ.get("STUDIO_SECRET_KEY_FILE")
    if secret_file and Path(secret_file).exists():
        try:
            val = Path(secret_file).read_text(encoding="utf-8").strip()
            if len(val) >= 32:
                return val
        except Exception as e:
            logger.warning("Failed to read secret key file: %s", e)

    secret = os.environ.get("STUDIO_SECRET_KEY")
    if secret:
        if current_env == "production" and len(secret) < 32:
            raise RuntimeError(
                "CRITICAL SECURITY CONFIGURATION ERROR: In production mode (STUDIO_ENV='production'), "
                "STUDIO_SECRET_KEY must be at least 32 characters long."
            )
        return secret

    if current_env == "production":
        raise RuntimeError(
            "CRITICAL SECURITY CONFIGURATION ERROR: Missing STUDIO_SECRET_KEY in production mode. "
            "A strong secret must be provided via the STUDIO_SECRET_KEY environment variable or "
            "STUDIO_SECRET_KEY_FILE secret manager path."
        )

    # In development / test mode, use isolated developer fallback
    return "studio_local_dev_isolated_secret_key_9912"


STUDIO_SECRET_KEY = _resolve_secret_key()

AVAILABLE_TENANTS = [
    {"tenant_id": "tenant-enterprise", "name": "Enterprise Production", "role": "admin"},
    {"tenant_id": "tenant-research", "name": "R&D Research Lab", "role": "analyst"},
    {"tenant_id": "tenant-compliance", "name": "Legal & Compliance", "role": "viewer"},
]

