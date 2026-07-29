#!/usr/bin/env bash
# One-command setup for NVIDIA Jetson Orin Nano (Ubuntu 22.04 / JetPack 6.0)
# Run as: sudo bash scripts/install.sh

set -euo pipefail

echo "============================================================"
echo "  Iraq Smart Agriculture Drone #01 — Jetson Setup Script"
echo "============================================================"

# System packages
apt-get update && apt-get install -y --no-install-recommends \
    python3.10 python3.10-dev python3-pip \
    git curl libgl1 libglib2.0-0 \
    build-essential cmake \
    redis-server \
    postgresql postgresql-contrib \
    mosquitto mosquitto-clients \
    docker.io docker-compose-plugin

# Python dependencies
pip install --upgrade pip
pip install -e ".[dev]"

# Enable services
systemctl enable --now redis-server
systemctl enable --now mosquitto

# Create log directory
mkdir -p /app/logs /app/ota/versions
chown -R drone:drone /app 2>/dev/null || true

# Install pre-commit hooks
pre-commit install

echo ""
echo "✅ Installation complete!"
echo "   Run: make sitl        → Start SITL simulation"
echo "   Run: make test        → Run test suite"
echo "   Run: make run-bridge  → Start MAVLink bridge"
