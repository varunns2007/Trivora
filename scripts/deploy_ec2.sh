#!/usr/bin/env bash
# Ubuntu EC2 deployment script for SentinelLoop (2 vCPU / 4 GB RAM minimum)
set -euo pipefail

if [ ! -f ".env" ]; then
  echo "Error: .env file missing. Copy .env.example to .env and set GEMINI_API_KEY and APPROVAL_TOKEN."
  exit 1
fi

chmod 600 .env

echo "Building orders:v2 tagged image for rollback demonstration..."
docker compose --profile build-v2 build orders_v2_image

echo "Building and starting SentinelLoop stack..."
docker compose up -d --build

echo "Waiting for services..."
sleep 5
docker compose ps

echo "Deployment complete. Access dashboard securely via SSH tunnel:"
echo "  ssh -L 8080:127.0.0.1:8080 ubuntu@<vm-ip>"
echo "Then open http://localhost:8080 in your local browser."
