#!/usr/bin/env bash
set -euo pipefail
: "${APP_HOST:?}" "${WEB_HOST:?}" "${APP_PRIVATE_IP:?}"
# Hosts are preconfigured SSH aliases; host keys must be verified beforehand.
for tier in app web; do
  if [[ $tier == app ]]; then host=$APP_HOST; else host=$WEB_HOST; fi
  ssh -o BatchMode=yes "$host" "mkdir -p ~/vault/$tier"
  scp -r "$tier/." "$host:vault/$tier/"
  ssh -o BatchMode=yes "$host" "docker build -t vault-$tier:$GITHUB_SHA ~/vault/$tier"
done
ssh "$APP_HOST" "test -s ~/vault/app.env && docker volume create vault-data && (docker rm -f vault-app || true) && docker run -d --restart unless-stopped --name vault-app --env-file \$HOME/vault/app.env -v vault-data:/data -p 8000:8000 vault-app:$GITHUB_SHA"
ssh "$WEB_HOST" "(docker rm -f vault-web || true) && docker run -d --restart unless-stopped --name vault-web -e APP_UPSTREAM=$APP_PRIVATE_IP:8000 -p 80:80 vault-web:$GITHUB_SHA"
ssh "$WEB_HOST" 'curl --retry 10 --retry-all-errors --fail http://127.0.0.1/api/health'
