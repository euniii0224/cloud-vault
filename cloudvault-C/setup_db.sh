#!/bin/sh
# =====================================================================
# Cloud Vault DB VM 한 번에 설치 (C 담당)
#
# 새 VM(Alpine / Fedora / Ubuntu·Debian)에서 root로 한 번 실행하면:
#   1. MariaDB 설치, 켜기, 자동 시작
#   2. 보안 설정 (내부 IP에서만 접속, utf8mb4, 익명 계정·test DB 삭제)
#   3. cloudvault DB와 테이블 생성 (B 앱과 같은 구조)
#   4. 앱 계정(App VM IP에서만 SELECT/INSERT/DELETE), 백업 계정(읽기 전용)
#   5. 백업·복원·접속 거부 탐지 스크립트 설치 + cron 등록
#
# 사용법:
#   sh setup_db.sh <APP_VM_IP>
#   예) sh setup_db.sh 192.168.100.11
#   Fedora에서 연습할 때) sh setup_db.sh 127.0.0.1
#
# 비밀번호는 자동으로 만들어서 /root/cloudvault-secrets.txt (root만 읽기)에 저장
# 여러 번 실행해도 안전함 (이미 있는 건 건너뜀)
# =====================================================================
set -eu

APP_IP=${1:-}
if [ -z "$APP_IP" ]; then
    printf 'App VM의 IP를 입력하세요 (연습이면 127.0.0.1): '
    read -r APP_IP
fi
[ "$(id -u)" -eq 0 ] || { echo "root로 실행하세요 (sudo sh setup_db.sh ...)"; exit 1; }

# DB VM 자신의 IP (기본 경로가 나가는 IP). 연습(127.0.0.1)이면 localhost에만 열기
if [ "$APP_IP" = "127.0.0.1" ] || [ "$APP_IP" = "localhost" ]; then
    APP_IP=127.0.0.1   # skip-name-resolve라 TCP 접속은 'localhost'가 아니라 IP로 맞춰야 함
    DB_IP=127.0.0.1
else
    DB_IP=${DB_IP:-$(ip route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -n1)}
    [ -n "$DB_IP" ] || { echo "DB VM IP를 찾지 못했습니다. DB_IP=... sh setup_db.sh $APP_IP 로 지정하세요"; exit 1; }
fi

SECRETS=/root/cloudvault-secrets.txt
gen_pw() { head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20; }
if [ -f "$SECRETS" ]; then
    . "$SECRETS"
else
    APP_PW=$(gen_pw); BACKUP_PW=$(gen_pw)
    ( umask 077; printf 'APP_PW=%s\nBACKUP_PW=%s\n' "$APP_PW" "$BACKUP_PW" > "$SECRETS" )
fi
umask 022   # 이후 만드는 설정 파일은 MariaDB(mysql 사용자)가 읽을 수 있어야 함

log() { printf '\n==> %s\n' "$1"; }

# ---------------------------------------------------------------------
log "1. MariaDB 설치"
if command -v apk >/dev/null 2>&1; then
    OS=alpine
    apk add --no-cache mariadb mariadb-client
    [ -d /var/lib/mysql/mysql ] || mariadb-install-db --user=mysql --datadir=/var/lib/mysql >/dev/null
    CNF_DIR=/etc/my.cnf.d
    # Alpine 기본 설정의 skip-networking 끄기 (안 끄면 App VM에서 접속 불가)
    [ -f $CNF_DIR/mariadb-server.cnf ] && sed -i 's/^skip-networking/#skip-networking/' $CNF_DIR/mariadb-server.cnf
elif command -v dnf >/dev/null 2>&1; then
    OS=fedora
    dnf install -y mariadb-server cronie
    CNF_DIR=/etc/my.cnf.d
elif command -v apt-get >/dev/null 2>&1; then
    OS=debian
    DEBIAN_FRONTEND=noninteractive apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq mariadb-server cron
    CNF_DIR=/etc/mysql/mariadb.conf.d
    # Debian/Ubuntu 기본값은 에러 로그를 syslog로 보내서 파일이 안 생김 → 파일로 남기도록 변경
    [ -f $CNF_DIR/50-mysqld_safe.cnf ] && sed -i -e 's/^skip_log_error/#skip_log_error/' -e 's/^syslog$/#syslog/' $CNF_DIR/50-mysqld_safe.cnf
else
    echo "지원하지 않는 리눅스입니다 (apk, dnf, apt 없음)"; exit 1
fi

svc() {  # svc start|restart 이름
    if [ "$OS" = alpine ]; then rc-update add "$2" default >/dev/null 2>&1 || true; rc-service "$2" "$1"
    elif command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then systemctl enable "$2" >/dev/null 2>&1 || true; systemctl "$1" "$2"
    else service "$2" "$1"; fi
}

# ---------------------------------------------------------------------
log "2. 보안 설정 파일 ($CNF_DIR/zz-cloudvault.cnf, 접속 허용 IP: $DB_IP)"
mkdir -p /var/log/mysql && chown mysql:mysql /var/log/mysql
rm -f "$CNF_DIR/99-cloudvault.cnf"   # 예전 이름 정리
# 이름을 zz-로 시작해야 기본 설정(mariadb-server.cnf 등)보다 나중에 읽혀서 덮어써지지 않음
cat > "$CNF_DIR/zz-cloudvault.cnf" <<EOF
# Cloud Vault 보안 설정 (C 담당, setup_db.sh가 생성)
[mysqld]
bind-address = $DB_IP
port = 3306
character-set-server = utf8mb4
collation-server = utf8mb4_unicode_ci
skip-name-resolve
local-infile = 0
log_warnings = 2
log_error = /var/log/mysql/error.log
EOF
chmod 644 "$CNF_DIR/zz-cloudvault.cnf"
# Fedora 등 SELinux 환경: 로그 폴더에 MariaDB용 표시를 붙여야 기록 가능
command -v restorecon >/dev/null 2>&1 && restorecon -R /var/log/mysql || true
svc restart mariadb
sleep 3

SQL=$(command -v mariadb || command -v mysql)

# 설정이 실제로 적용됐는지 확인 (안 됐으면 여기서 멈춤)
if [ "$("$SQL" -N -e "SELECT @@bind_address")" != "$DB_IP" ]; then
    echo "보안 설정이 적용되지 않았습니다. 권한 확인: ls -l $CNF_DIR/zz-cloudvault.cnf (644여야 함)"; exit 1
fi

# ---------------------------------------------------------------------
log "3. 기본 보안 정리 + DB·테이블 생성"
"$SQL" <<EOF
DROP USER IF EXISTS ''@'localhost';
DROP USER IF EXISTS ''@'$(hostname)';
DROP DATABASE IF EXISTS test;
DELETE FROM mysql.db WHERE Db='test' OR Db='test\\_%';

CREATE DATABASE IF NOT EXISTS cloudvault CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE cloudvault;
CREATE TABLE IF NOT EXISTS users (
  id            VARCHAR(36)  PRIMARY KEY,
  username      VARCHAR(80)  UNIQUE NOT NULL,
  password_hash VARCHAR(255) NOT NULL
) ENGINE=InnoDB;
CREATE TABLE IF NOT EXISTS files (
  id    VARCHAR(36)  PRIMARY KEY,
  owner VARCHAR(36)  NOT NULL,
  name  VARCHAR(255) NOT NULL,
  size  BIGINT       NOT NULL,
  FOREIGN KEY (owner) REFERENCES users(id)
) ENGINE=InnoDB;
EOF

# ---------------------------------------------------------------------
log "4. 계정 생성 (앱: 'vault'@'$APP_IP', 백업: 'backup'@'localhost')"
"$SQL" <<EOF
CREATE USER IF NOT EXISTS 'vault'@'$APP_IP' IDENTIFIED BY '$APP_PW';
ALTER USER 'vault'@'$APP_IP' IDENTIFIED BY '$APP_PW';
GRANT SELECT, INSERT, DELETE ON cloudvault.* TO 'vault'@'$APP_IP';
CREATE USER IF NOT EXISTS 'backup'@'localhost' IDENTIFIED BY '$BACKUP_PW';
ALTER USER 'backup'@'localhost' IDENTIFIED BY '$BACKUP_PW';
GRANT SELECT, LOCK TABLES, SHOW VIEW ON cloudvault.* TO 'backup'@'localhost';
FLUSH PRIVILEGES;
EOF

mkdir -p /etc/cloudvault
umask 077
printf '[client]\nuser=backup\npassword=%s\n' "$BACKUP_PW" > /etc/cloudvault/backup.cnf
umask 022

# ---------------------------------------------------------------------
log "5. 운영 스크립트 설치 (/opt/cloudvault) + cron"
mkdir -p /opt/cloudvault /backup/db

cat > /opt/cloudvault/backup_db.sh <<'EOF'
#!/bin/sh
# [DB VM] cloudvault DB 백업, 7일 보관
set -u
umask 077
BACKUP_DIR=/backup/db
CNF=/etc/cloudvault/backup.cnf
LOG=/var/log/cloudvault-backup.log
KEEP_DAYS=7
DATE=$(date +%Y%m%d_%H%M)
DUMP=$(command -v mariadb-dump || command -v mysqldump)
mkdir -p "$BACKUP_DIR"
TMP="$BACKUP_DIR/.tmp_$DATE.sql"
OUT="$BACKUP_DIR/cloudvault_$DATE.sql.gz"
if "$DUMP" --defaults-extra-file="$CNF" --single-transaction cloudvault > "$TMP" \
   && gzip -c "$TMP" > "$OUT"; then
    rm -f "$TMP"; echo "$(date '+%F %T') DB 백업 성공 $OUT" >> "$LOG"
else
    rm -f "$TMP" "$OUT"; echo "$(date '+%F %T') DB 백업 실패" >> "$LOG"; exit 1
fi
find "$BACKUP_DIR" -name 'cloudvault_*.sql.gz' -mtime +"$KEEP_DAYS" -delete
EOF

cat > /opt/cloudvault/restore_db.sh <<'EOF'
#!/bin/sh
# [DB VM] DB 복원 — root로 실행: ./restore_db.sh /backup/db/cloudvault_YYYYMMDD_HHMM.sql.gz
set -eu
FILE=${1:?복원할 백업 파일 경로를 입력하세요}
CLIENT=$(command -v mariadb || command -v mysql)
echo "cloudvault DB가 $FILE 시점으로 덮어써집니다. 계속하려면 yes 입력:"
read -r ANSWER
[ "$ANSWER" = "yes" ] || { echo "취소했습니다."; exit 1; }
gunzip -c "$FILE" | "$CLIENT" cloudvault
echo "$(date '+%F %T') DB 복원 완료 $FILE" | tee -a /var/log/cloudvault-backup.log
EOF

cat > /opt/cloudvault/watch_db_denied.sh <<'EOF'
#!/bin/sh
# [DB VM] DB 접속 거부(Access denied)가 새로 생기면 경고 기록 — 5분마다
set -u
ERROR_LOG=/var/log/mysql/error.log
STATE=/var/lib/cloudvault/denied.count
ALERT_LOG=/var/log/cloudvault-alert.log
mkdir -p "$(dirname "$STATE")"
NOW=$(grep -c 'Access denied' "$ERROR_LOG" 2>/dev/null)
[ -n "$NOW" ] || NOW=0
BEFORE=$(cat "$STATE" 2>/dev/null || echo 0)
if [ "$NOW" -gt "$BEFORE" ]; then
    MSG="$(date '+%F %T') [경고] DB 접속 거부 $((NOW - BEFORE))건 새로 발생 — 허용되지 않은 계정·IP의 접속 시도"
    echo "$MSG" >> "$ALERT_LOG"
    logger -t cloudvault "$MSG" 2>/dev/null || true
fi
echo "$NOW" > "$STATE"
EOF

chmod 700 /opt/cloudvault/*.sh

# cron 등록 (이미 있으면 교체)
if [ "$OS" = fedora ]; then svc start crond; elif [ "$OS" = alpine ]; then svc start crond; else svc start cron || true; fi
( crontab -l 2>/dev/null | grep -v '/opt/cloudvault/' || true ;
  echo '0 3 * * * /opt/cloudvault/backup_db.sh' ;
  echo '*/5 * * * * /opt/cloudvault/watch_db_denied.sh' ) | crontab -

# 설치 직후 백업 한 번 실행해서 확인
/opt/cloudvault/backup_db.sh && echo "첫 백업 성공: $(ls /backup/db | tail -n1)"

# ---------------------------------------------------------------------
cat <<EOF

=====================================================================
 설치 완료
=====================================================================
 DB 접속 허용 IP   : $DB_IP:3306
 앱 계정           : 'vault'@'$APP_IP'  (SELECT, INSERT, DELETE만)
 백업              : 매일 03:00 → /backup/db (7일 보관)
 접속 거부 탐지    : 5분마다 → /var/log/cloudvault-alert.log
 비밀번호 보관     : $SECRETS (root만 읽기 가능)

 App VM의 ~/vault/app.env 에 넣을 줄 (GitHub에 올리지 말 것):
   DATABASE_URL=mysql+pymysql://vault:$APP_PW@$DB_IP:3306/cloudvault?charset=utf8mb4

 확인:
   $SQL -e "SHOW GRANTS FOR 'vault'@'$APP_IP';"
=====================================================================
EOF
