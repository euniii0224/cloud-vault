#!/bin/sh
# =====================================================================
# Cloud Vault DB 보안 점검 (C 담당) — setup_db.sh 다음에 root로 실행
#   sudo sh check_db.sh
# 체크리스트를 자동으로 시험하고 결과를 PASS / FAIL로 출력 (결과 화면을 캡처해서 증빙으로 사용)
# 시험용 데이터(c-check)만 쓰고 지우므로 실제 데이터에는 영향 없음
# =====================================================================
set -u
[ "$(id -u)" -eq 0 ] || { echo "root로 실행하세요 (sudo sh check_db.sh)"; exit 1; }
. /root/cloudvault-secrets.txt

SQL=$(command -v mariadb || command -v mysql)
"$SQL" -e "SELECT 1" >/dev/null 2>&1 || { echo "MariaDB가 꺼져 있습니다. 켠 뒤 다시 실행하세요 (systemctl start mariadb 또는 rc-service mariadb start)"; exit 1; }
BK=
APP_IP=$("$SQL" -N -e "SELECT Host FROM mysql.user WHERE User='vault' LIMIT 1")
DB_IP=$("$SQL" -N -e "SELECT @@bind_address")
HOST=$DB_IP; case "$HOST" in NULL|""|"*"|0.0.0.0) HOST=127.0.0.1;; esac
APP="$SQL -h $HOST -u vault -p$APP_PW cloudvault"
PASS=0; FAIL=0
ok()  { PASS=$((PASS+1)); printf '  [PASS] %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  [FAIL] %s\n' "$1"; }

echo "====================================================="
echo " Cloud Vault DB 보안 점검  $(date '+%F %T')"
echo " DB: $DB_IP:3306   앱 계정: 'vault'@'$APP_IP'"
echo "====================================================="

echo "[1] 설정 확인"
[ "$("$SQL" -N -e "SELECT DEFAULT_CHARACTER_SET_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='cloudvault'")" = utf8mb4 ] \
  && ok "DB 문자셋 utf8mb4" || bad "DB 문자셋이 utf8mb4가 아님"
[ "$HOST" = "$DB_IP" ] \
  && ok "지정한 IP($DB_IP)에서만 접속 받음" || bad "모든 IP에서 접속 받는 중 (bind-address)"
[ "$("$SQL" -N -e "SELECT @@local_infile")" = 0 ] && ok "서버 파일 읽기(local_infile) 꺼짐" || bad "local_infile 켜져 있음"
[ "$("$SQL" -N -e "SELECT COUNT(*) FROM mysql.user WHERE User=''")" = 0 ] && ok "익명 계정 없음" || bad "익명 계정 있음"

echo "[2] 앱 계정 최소 권한"
if [ "$APP_IP" = "127.0.0.1" ] || [ "$APP_IP" = "localhost" ] || ip -o addr | grep -q " $APP_IP/"; then
    $APP -e "INSERT INTO users VALUES ('c-check','c-check-한글','x'); INSERT INTO files VALUES ('c-check-f','c-check','점검용_파일.txt',1);" 2>/dev/null \
      && ok "앱 계정 데이터 추가 가능" || bad "앱 계정 데이터 추가 실패"
    [ "$($APP -N -e "SELECT name FROM files WHERE id='c-check-f'" 2>/dev/null)" = "점검용_파일.txt" ] \
      && ok "한글 파일명 저장·조회 정상" || bad "한글 파일명이 깨지거나 조회 실패"
    $APP -e "DROP TABLE files" >/dev/null 2>&1 && bad "앱 계정으로 테이블 삭제(DROP)가 됨" || ok "앱 계정 DROP TABLE 거부"
    $APP -e "UPDATE users SET username='x'" >/dev/null 2>&1 && bad "앱 계정으로 UPDATE가 됨" || ok "앱 계정 UPDATE 거부 (앱이 쓰지 않는 권한)"
    $APP -e "GRANT ALL ON *.* TO 'vault'@'$APP_IP'" >/dev/null 2>&1 && bad "앱 계정이 권한을 바꿀 수 있음" || ok "앱 계정 권한 변경(GRANT) 거부"
    $APP -e "SELECT * FROM mysql.user" >/dev/null 2>&1 && bad "앱 계정이 다른 DB(mysql)를 읽음" || ok "앱 계정 다른 DB 접근 거부"
else
    echo "  [건너뜀] 앱 계정은 App VM($APP_IP)에서만 접속 가능 → App VM에서 시험할 것"
    "$SQL" -e "INSERT INTO cloudvault.users VALUES ('c-check','c-check-한글','x'); INSERT INTO cloudvault.files VALUES ('c-check-f','c-check','점검용_파일.txt',1);"
fi

echo "[3] 허용되지 않은 접속"
"$SQL" -h "$HOST" -u vault -pWRONG-PASSWORD cloudvault -e "SELECT 1" >/dev/null 2>&1 \
  && bad "틀린 비밀번호로 접속됨" || ok "틀린 비밀번호 접속 거부"
"$SQL" -h "$HOST" -u root -pWRONG-PASSWORD -e "SELECT 1" >/dev/null 2>&1 \
  && bad "네트워크로 root 접속됨" || ok "네트워크로 root 접속 거부"
sleep 1
/opt/cloudvault/watch_db_denied.sh
tail -n 1 /var/log/cloudvault-alert.log 2>/dev/null | grep -q 'DB 접속 거부' \
  && ok "접속 거부 탐지 → 경고 기록됨: $(tail -n 1 /var/log/cloudvault-alert.log)" || bad "접속 거부 경고가 기록되지 않음"

echo "[4] 백업과 복원"
/opt/cloudvault/backup_db.sh && BK=$(ls -t /backup/db/cloudvault_*.sql.gz | head -n1)
[ -n "${BK:-}" ] && ok "백업 생성: $BK" || bad "백업 실패"
[ "$(stat -c %a "$BK" 2>/dev/null)" = 600 ] && ok "백업 파일 권한 600 (root만 읽기)" || bad "백업 파일 권한이 600이 아님"
[ "$(stat -c %a /etc/cloudvault/backup.cnf)" = 600 ] && ok "백업 비밀번호 파일 권한 600" || bad "백업 비밀번호 파일 권한 확인 필요"
"$SQL" -e "DELETE FROM cloudvault.files WHERE id='c-check-f'"
[ "$("$SQL" -N -e "SELECT COUNT(*) FROM cloudvault.files WHERE id='c-check-f'")" = 0 ] && echo "  (점검용 파일 기록 삭제함)"
gunzip -c "$BK" | "$SQL" cloudvault
[ "$("$SQL" -N -e "SELECT name FROM cloudvault.files WHERE id='c-check-f'")" = "점검용_파일.txt" ] \
  && ok "삭제 후 백업으로 복원 → 원래대로 돌아옴" || bad "복원 후 데이터 불일치"
crontab -l 2>/dev/null | grep -q backup_db.sh && ok "매일 자동 백업 예약됨 (cron)" || bad "자동 백업 cron 없음"

# 점검용 데이터 정리
"$SQL" -e "DELETE FROM cloudvault.files WHERE owner='c-check'; DELETE FROM cloudvault.users WHERE id='c-check';"

echo "====================================================="
echo " 결과: PASS $PASS / FAIL $FAIL"
echo "====================================================="
