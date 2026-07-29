#!/usr/bin/env bash
# Run ArduPilot SITL for octocopter-X8 testing
# Requirements: ArduPilot SITL binary or Docker image

set -euo pipefail

SITL_PORT=${SITL_PORT:-14550}
VEHICLE=${VEHICLE:-copter}
FRAME=${FRAME:-octa-quad}

echo "🚁 Starting ArduPilot SITL (${FRAME} frame) on port ${SITL_PORT}..."

if command -v docker &>/dev/null; then
    docker run --rm -d \
        --name drone-sitl \
        -p ${SITL_PORT}:14550/udp \
        -p 5760:5760 \
        radarku/ardupilot-sitl:latest \
        bash -c "sim_vehicle.py -v ${VEHICLE} -f ${FRAME} \
            --out=udpin:0.0.0.0:${SITL_PORT} \
            --speedup=1 \
            --no-rebuild"
    echo "✅ SITL running in Docker"
    echo "   MAVLink: udp:127.0.0.1:${SITL_PORT}"
    echo "   Stop: docker stop drone-sitl"
else
    echo "❌ Docker not found. Install Docker or run SITL manually:"
    echo "   sim_vehicle.py -v ${VEHICLE} -f ${FRAME} --out=udpin:0.0.0.0:${SITL_PORT}"
    exit 1
fi

echo ""
echo "Connecting bridge to SITL..."
echo "   drone-bridge --port udp:127.0.0.1:${SITL_PORT}"
