-- Cloud Vault DB 계정 예제: C의 원본을 기준으로 통합 환경 설명을 보완했다.
-- 이미 동작 중인 통합 환경에 다시 실행하는 설치 파일이 아니다.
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

-- 통합 실행본은 AUTO_CREATE_SCHEMA=0으로 미리 준비한 테이블을 사용한다.
-- 앱 계정에는 SELECT/INSERT/DELETE만 부여하며 CREATE 권한을 추가하지 않는다.
-- 현재 짝지은 백업은 DB VM의 로컬 root 소켓을 사용한다.
-- 위 backup 계정 예제는 C의 설계를 설명하기 위한 것으로, 이번 백업의 사용 계정은 아니다.
