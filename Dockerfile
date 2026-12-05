# Hardened production container for Enterprise MD Studio
FROM python:3.11-slim

ARG MD_GENERATOR_BRANCH=feat-pipeline-execution
LABEL md.generator.branch="${MD_GENERATOR_BRANCH}"

WORKDIR /app

# Install minimal OS dependencies and security updates
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create dedicated non-root application user and group (UID/GID 10001)
RUN groupadd -g 10001 appgroup && \
    useradd -u 10001 -g appgroup -s /sbin/nologin -d /app appuser

# Copy core engine and application code
COPY md-generator/src /app/md-generator/src
COPY md-generator/pyproject.toml md-generator/README.md /app/md-generator/
COPY md-studio /app/md-studio

WORKDIR /app/md-studio

# Install dependencies and build core library
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir /app/md-generator

# Create data directory and assign ownership to non-root appuser
RUN mkdir -p /app/md-studio/data && \
    chown -R appuser:appgroup /app/md-studio/data /app

ENV PYTHONPATH="/app/md-generator/src:/app/md-studio:${PYTHONPATH}"
ENV PYTHONUNBUFFERED=1
ENV STUDIO_ENV=production

# Expose HTTP port
EXPOSE 8000

# Volume mount point for persistent storage
VOLUME ["/app/md-studio/data"]

# Drop root privileges
USER 10001:10001

# Signal handling for graceful shutdown
STOPSIGNAL SIGTERM

# Healthcheck running as non-root user
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
