# Cloud Vault — C 담당 (DB · 운영)

B의 앱(cloud-vault)에 맞춘 DB 구축, 최소 권한 계정, 백업·복원, 로그 모니터링 파일 모음.

## 가장 빠른 방법: 한 번에 설치

새 DB VM(Alpine / Fedora / Ubuntu)에서 root로:

```sh
sh setup_db.sh <APP_VM_IP>      # 연습: sh setup_db.sh 127.0.0.1
```

MariaDB 설치, 보안 설정, DB·테이블, 계정, 백업·탐지 스크립트, cron, 첫 백업까지 자동으로 끝나고
마지막에 App VM에 넣을 `DATABASE_URL`을 보여 준다. 아래 파일들은 같은 내용을 단계별로 나눈 것.

## 파일

| 파일 | 어디서 | 하는 일 |
|---|---|---|
| `setup_db.sh` | DB VM | 아래 DB VM 작업 전부를 한 번에 |
| `db/schema.sql` | DB VM | DB(utf8mb4)와 `users`, `files` 테이블 생성 |
| `db/accounts.sql` | DB VM | 앱 계정(App VM IP에서만, SELECT·INSERT·DELETE), 백업 계정(읽기 전용) |
| `db/zz-cloudvault.cnf` | DB VM | 내부 IP에서만 접속, utf8mb4, 접속 거부 로그 기록 |
| `ops/backup_db.sh` | DB VM | DB 백업, 7일 보관 |
| `ops/restore_db.sh` | DB VM | DB 복원 |
| `ops/watch_db_denied.sh` | DB VM | DB 접속 거부 탐지 |
| `ops/backup_files.sh` | App VM | 업로드 파일(vault-data 볼륨) 백업 |
| `ops/restore_files.sh` | App VM | 업로드 파일 복원 |
| `ops/watch_login_fail.sh` | App VM | 로그인 실패 반복 탐지 |

## 설치 순서 (DB VM)

```sh
# 1. MariaDB 설치
#   Alpine : apk add mariadb mariadb-client && mariadb-install-db --user=mysql --datadir=/var/lib/mysql
#            rc-service mariadb start && rc-update add mariadb
#   Fedora : dnf install -y mariadb-server && systemctl enable --now mariadb
mariadb-secure-installation        # root 비밀번호, 익명 계정·test DB 삭제

# 2. 설정 파일 (IP 바꾼 뒤)
mkdir -p /var/log/mysql && chown mysql:mysql /var/log/mysql
cp db/zz-cloudvault.cnf /etc/my.cnf.d/
#   Alpine은 /etc/my.cnf.d/mariadb-server.cnf 의 skip-networking 주석 처리
#   재시작: rc-service mariadb restart  또는  systemctl restart mariadb

# 3. 테이블, 계정 (accounts.sql의 <...> 바꾼 뒤)
mariadb -u root -p < db/schema.sql
mariadb -u root -p < db/accounts.sql

# 4. 백업 계정 비밀번호 파일
mkdir -p /etc/cloudvault
printf '[client]\nuser=backup\npassword=<백업_비밀번호>\n' > /etc/cloudvault/backup.cnf
chmod 600 /etc/cloudvault/backup.cnf
```

## App VM에 넘길 연결 주소 (GitHub 금지, `~/vault/app.env`에만)

```
DATABASE_URL=mysql+pymysql://vault:<앱_비밀번호>@<DB_VM_내부IP>:3306/cloudvault?charset=utf8mb4
```

## cron 등록

```sh
# DB VM  (crontab -e)
0 3 * * *   /opt/cloudvault/backup_db.sh
*/5 * * * * /opt/cloudvault/watch_db_denied.sh

# App VM (crontab -e)
0 3 * * *   /opt/cloudvault/backup_files.sh
*/5 * * * * /opt/cloudvault/watch_login_fail.sh
```

DB와 파일 백업은 같은 시각에 실행해야 파일 목록과 실제 파일이 맞는다.
Alpine은 `rc-service crond start && rc-update add crond`.

## 보안 테스트 체크리스트 (결과서용)

| # | 시험 | 기대 결과 |
|---|---|---|
| 1 | App VM에서 `vault` 계정으로 접속 | 성공 |
| 2 | Web VM이나 외부에서 3306 접속 | 실패 (보안 그룹 + 계정 IP 제한) |
| 3 | `vault` 계정으로 `DROP TABLE files;` | 거부 (권한 없음) |
| 4 | 틀린 비밀번호로 DB 접속 | 거부 → 5분 안에 경고 기록 |
| 5 | 웹에서 로그인 6번 실패 | 5분 안에 경고 기록 |
| 6 | 한글 이름 파일 업로드 후 DB 조회 | 한글이 깨지지 않음 |
| 7 | 백업 → 파일 삭제 → 복원 | 목록과 파일 내용이 원래대로 |
| 8 | 백업 파일 권한 확인 (`ls -l /backup/db`) | root만 읽기 가능 (`-rw-------`) |

경고 기록 위치: `/var/log/cloudvault-alert.log`, 백업 기록: `/var/log/cloudvault-backup.log`
