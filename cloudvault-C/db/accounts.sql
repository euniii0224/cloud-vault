-- Cloud Vault DB 계정 (C 담당) — 최소 권한 원칙
-- 사용 전 <APP_VM_IP>, <앱_비밀번호>, <백업_비밀번호>를 바꿀 것.
-- 실제 비밀번호를 넣은 이 파일은 GitHub에 올리지 말 것.
-- 실행: mariadb -u root -p < accounts.sql

-- 1) 앱 전용 계정: App VM IP에서만 접속 가능, 앱이 쓰는 SELECT/INSERT/DELETE만 허용
--    (테이블 생성·삭제, 권한 변경 불가)
CREATE USER 'vault'@'<APP_VM_IP>' IDENTIFIED BY '<앱_비밀번호>';
GRANT SELECT, INSERT, DELETE ON cloudvault.* TO 'vault'@'<APP_VM_IP>';

-- 2) 백업 전용 계정: DB VM 안(localhost)에서만, 읽기만 가능
CREATE USER 'backup'@'localhost' IDENTIFIED BY '<백업_비밀번호>';
GRANT SELECT, LOCK TABLES, SHOW VIEW ON cloudvault.* TO 'backup'@'localhost';

FLUSH PRIVILEGES;

-- 확인용
-- SHOW GRANTS FOR 'vault'@'<APP_VM_IP>';
-- SHOW GRANTS FOR 'backup'@'localhost';

-- [참고] 앱이 시작할 때 CREATE TABLE IF NOT EXISTS를 실행하므로,
-- B가 이 부분을 끄는 옵션을 넣기 전까지는 권한 오류가 날 수 있음.
-- 임시로 필요하면 아래 한 줄을 실행하고, 옵션이 생기면 REVOKE로 회수:
-- GRANT CREATE ON cloudvault.* TO 'vault'@'<APP_VM_IP>';
-- REVOKE CREATE ON cloudvault.* FROM 'vault'@'<APP_VM_IP>';
