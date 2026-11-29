#!/bin/sh
# [App VM] 업로드 파일(Docker 볼륨 vault-data) 백업 (C 담당)
# DB 백업과 같은 시각에 cron으로 실행해야 파일 목록과 실제 파일이 서로 맞음

set -u
umask 077

BACKUP_DIR=/backup/files
LOG=/var/log/cloudvault-backup.log
KEEP_DAYS=7
VOLUME=vault-data
DATE=$(date +%Y%m%d_%H%M)
NAME="files_$DATE.tar.gz"

mkdir -p "$BACKUP_DIR"

# 볼륨을 읽기 전용(:ro)으로 붙여서 압축만 함 (원본 변경 없음)
if docker run --rm -v "$VOLUME":/data:ro -v "$BACKUP_DIR":/backup alpine \
     tar czf "/backup/$NAME" -C /data . ; then
    echo "$(date '+%F %T') 파일 백업 성공 $BACKUP_DIR/$NAME" >> "$LOG"
else
    rm -f "$BACKUP_DIR/$NAME"
    echo "$(date '+%F %T') 파일 백업 실패" >> "$LOG"
    exit 1
fi

find "$BACKUP_DIR" -name 'files_*.tar.gz' -mtime +"$KEEP_DAYS" -delete
