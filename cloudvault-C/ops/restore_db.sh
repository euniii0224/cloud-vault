#!/bin/sh
# [DB VM] DB 복원 (C 담당) — root로 실행
# 사용법: ./restore_db.sh /backup/db/cloudvault_20261201_0300.sql.gz

set -eu
FILE=${1:?복원할 백업 파일 경로를 입력하세요}
CLIENT=$(command -v mariadb || command -v mysql)

echo "복원 파일: $FILE"
echo "현재 cloudvault DB 내용이 백업 시점으로 덮어써집니다. 계속하려면 yes 입력:"
read -r ANSWER
[ "$ANSWER" = "yes" ] || { echo "취소했습니다."; exit 1; }

gunzip -c "$FILE" | "$CLIENT" -u root -p cloudvault
echo "$(date '+%F %T') DB 복원 완료 $FILE" | tee -a /var/log/cloudvault-backup.log
