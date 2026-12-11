#!/bin/bash
# EC2 user data (Ubuntu 24.04): install Docker, build the demo image and serve it on port 80.
set -euxo pipefail
apt-get update
apt-get install -y docker.io git
systemctl enable --now docker
git clone --depth 1 -b BRANCH_Argonath https://github.com/SalmaneSossey/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge.git /opt/vericlaim
cd /opt/vericlaim
docker build -t vericlaim .
docker run -d --restart unless-stopped --name vericlaim -p 80:8700 vericlaim
