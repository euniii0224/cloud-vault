#!/bin/sh
# [App VM] 업로드 파일 복원 (C 담당) — root로 실행
# 사용법: ./restore_files.sh /backup/files/files_20261201_0300.tar.gz
# 앱을 잠깐 멈추고 볼륨 내용을 백업 시점으로 되돌린 뒤 다시 켬

set -eu
FILE=${1:?복원할 백업 파일 경로를 입력하세요}
DIR=$(cd "$(dirname "$FILE")" && pwd)
NAME=$(basename "$FILE")

echo "vault-data 볼륨이 $NAME 시점으로 덮어써집니다. 계속하려면 yes 입력:"
read -r ANSWER
[ "$ANSWER" = "yes" ] || { echo "취소했습니다."; exit 1; }

docker stop vault-app
docker run --rm -v vault-data:/data -v "$DIR":/backup:ro alpine \
    sh -c "rm -rf /data/* && tar xzf /backup/$NAME -C /data"
docker start vault-app

echo "$(date '+%F %T') 파일 복원 완료 $FILE" | tee -a /var/log/cloudvault-backup.log
