#!/usr/bin/env bash
set -euo pipefail

: "${APP_HOST:?}"
: "${WEB_HOST:?}"
: "${APP_PRIVATE_IP:?}"
: "${GITHUB_SHA:?}"

# STEP 1. Web/App 이미지 빌드
for tier in app web; do
    if [[ $tier == app ]]; then
        host=$APP_HOST
    else
        host=$WEB_HOST
    fi

    ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$host" \
        "mkdir -p ~/vault/$tier"

    scp -o BatchMode=yes -o StrictHostKeyChecking=yes \
        -r "$tier/." "$host:vault/$tier/"

    ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$host" \
        "docker build --pull -t vault-$tier:$GITHUB_SHA ~/vault/$tier"
done

# STEP 2. App 컨테이너 배포
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$APP_HOST" "
    set -e

    test -s ~/vault/app.env
    docker volume create vault-data

    docker rm -f vault-app || true

    docker run -d \
        --restart unless-stopped \
        --name vault-app \
        --env-file \$HOME/vault/app.env \
        --security-opt no-new-privileges:true \
        --cap-drop ALL \
        --read-only \
        --tmpfs /tmp:rw,noexec,nosuid,size=64m \
        --memory 512m \
        --cpus 1.0 \
        --pids-limit 128 \
        -v vault-data:/data \
        -p $APP_PRIVATE_IP:8000:8000 \
        vault-app:$GITHUB_SHA
"

# STEP 3. Web 컨테이너 배포
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$WEB_HOST" "
    set -e

    docker rm -f vault-web || true

    docker run -d \
        --restart unless-stopped \
        --name vault-web \
        --security-opt no-new-privileges:true \
        --cap-drop ALL \
        --read-only \
        --tmpfs /tmp:rw,noexec,nosuid,size=128m \
        --memory 256m \
        --cpus 1.0 \
        --pids-limit 64 \
        -e APP_UPSTREAM=$APP_PRIVATE_IP:8000 \
        -p 80:8080 \
        vault-web:$GITHUB_SHA
"

# STEP 4. 서비스 상태 확인
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes "$WEB_HOST" \
    'curl --retry 10 --retry-all-errors --fail http://127.0.0.1/api/health'

echo "Deployment completed successfully"
