# Iraq Spray Drone — Companion Computer Image
# For development on x86. For Jetson production, use the nvcr.io/nvidia/l4t-jetpack base image.

FROM python:3.10-slim AS base

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    git \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender1 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy dependency manifests first for layer caching
COPY pyproject.toml ./
COPY companion-computer/src ./companion-computer/src

# Install the package
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e ".[dev]"

# Copy the rest of the application
COPY companion-computer ./companion-computer
COPY scripts ./scripts

# Non-root user for safety
RUN useradd -m -u 1000 drone && chown -R drone:drone /app
USER drone

EXPOSE 8000 8765

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/companion-computer/src

# Default command — overridden by docker-compose
CMD ["uvicorn", "drone.api.server:app", "--host", "0.0.0.0", "--port", "8000"]
