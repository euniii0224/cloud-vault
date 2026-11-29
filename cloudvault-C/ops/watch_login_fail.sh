#!/bin/sh
# [App VM] 로그인 실패 반복 탐지 (C 담당) — cron으로 5분마다 실행
# 앱 로그의 "action=login_failed" 개수를 세서 기준 이상이면 경고 기록

set -u
CONTAINER=vault-app
WINDOW=5m
LIMIT=5
ALERT_LOG=/var/log/cloudvault-alert.log

COUNT=$(docker logs --since "$WINDOW" "$CONTAINER" 2>&1 | grep -c 'action=login_failed')

if [ "$COUNT" -ge "$LIMIT" ]; then
    MSG="$(date '+%F %T') [경고] 최근 $WINDOW 동안 로그인 실패 ${COUNT}회 (기준 ${LIMIT}회) — 무차별 대입 공격 의심"
    echo "$MSG" >> "$ALERT_LOG"
    logger -t cloudvault "$MSG" 2>/dev/null || true
fi
