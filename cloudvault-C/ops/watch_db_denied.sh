#!/bin/sh
# [DB VM] DB 접속 거부 탐지 (C 담당) — cron으로 5분마다 실행
# MariaDB 에러 로그의 "Access denied" 줄 수가 지난번보다 늘었으면 경고 기록

set -u
ERROR_LOG=/var/log/mysql/error.log
STATE=/var/lib/cloudvault/denied.count
ALERT_LOG=/var/log/cloudvault-alert.log

mkdir -p "$(dirname "$STATE")"
NOW=$(grep -c 'Access denied' "$ERROR_LOG" 2>/dev/null)
[ -n "$NOW" ] || NOW=0
BEFORE=$(cat "$STATE" 2>/dev/null || echo 0)

if [ "$NOW" -gt "$BEFORE" ]; then
    NEW=$((NOW - BEFORE))
    MSG="$(date '+%F %T') [경고] DB 접속 거부 ${NEW}건 새로 발생 — 허용되지 않은 계정·IP의 접속 시도"
    echo "$MSG" >> "$ALERT_LOG"
    logger -t cloudvault "$MSG" 2>/dev/null || true
fi

echo "$NOW" > "$STATE"
