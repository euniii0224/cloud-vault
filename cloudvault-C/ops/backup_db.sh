#!/bin/sh
# [DB VM] cloudvault DB 백업 (C 담당)
# 매일 cron으로 실행, 7일 지난 백업은 자동 삭제, 결과는 로그에 기록
# 비밀번호는 스크립트가 아니라 /etc/cloudvault/backup.cnf (chmod 600)에 보관:
#   [client]
#   user=backup
#   password=<백업_비밀번호>

set -u
umask 077   # 백업 파일은 root만 읽을 수 있게

BACKUP_DIR=/backup/db
CNF=/etc/cloudvault/backup.cnf
LOG=/var/log/cloudvault-backup.log
KEEP_DAYS=7
DATE=$(date +%Y%m%d_%H%M)
DUMP=$(command -v mariadb-dump || command -v mysqldump)

mkdir -p "$BACKUP_DIR"
TMP="$BACKUP_DIR/.tmp_$DATE.sql"
OUT="$BACKUP_DIR/cloudvault_$DATE.sql.gz"

# 덤프 실패를 놓치지 않도록 임시 파일에 먼저 저장한 뒤 압축
if "$DUMP" --defaults-extra-file="$CNF" --single-transaction cloudvault > "$TMP" \
   && gzip -c "$TMP" > "$OUT"; then
    rm -f "$TMP"
    echo "$(date '+%F %T') DB 백업 성공 $OUT" >> "$LOG"
else
    rm -f "$TMP" "$OUT"
    echo "$(date '+%F %T') DB 백업 실패" >> "$LOG"
    exit 1
fi

find "$BACKUP_DIR" -name 'cloudvault_*.sql.gz' -mtime +"$KEEP_DAYS" -delete
