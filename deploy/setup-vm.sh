#!/usr/bin/env bash
# Run on the Nebius VM from the RuntimeOS directory:  bash deploy/setup-vm.sh [public-ip]
# Installs Docker if needed and creates deploy.env with generated secrets.
# Never overwrites an existing deploy.env.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
  echo "Docker installed. Log out and back in (or run: newgrp docker), then rerun this script."
  exit 0
fi

if [ -f deploy.env ]; then
  echo "deploy.env already exists; leaving it unchanged."
else
  ip="${1:-$(curl -fsS https://api.ipify.org)}"
  site="${ip//./-}.sslip.io"
  admin_pw="$(openssl rand -base64 18 | tr -d '/+=')"
  sed -e "s#^SITE_ADDRESS=.*#SITE_ADDRESS=${site}#" \
      -e "s#^ALLOWED_ORIGINS=.*#ALLOWED_ORIGINS=https://${site}#" \
      -e "s#^JWT_SECRET=.*#JWT_SECRET=$(openssl rand -hex 32)#" \
      -e "s#^ADMIN_PASSWORD=.*#ADMIN_PASSWORD=${admin_pw}#" \
      deploy.env.example > deploy.env
  chmod 600 deploy.env
  echo "Created deploy.env"
  echo "  site:           https://${site}"
  echo "  admin login:    admin@runtimeos.ai / ${admin_pw}"
fi

echo
echo "Next: put NEBIUS_API_KEY, NEMOTRON_MODEL and LANGSMITH_API_KEY in deploy.env, then run:"
echo "  docker compose --env-file deploy.env up -d --build"
