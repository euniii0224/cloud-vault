# Cloud Vault — B 담당 (Application & DevSecOps)
OpenNebula 3-Tier 파일 저장소 실습용 MVP. Web=Nginx, App=Flask/Gunicorn, DB=MySQL. 파일 본문은 App의 영속 볼륨에 UUID 이름으로 저장하고 DB에는 소유자/파일명/크기만 저장한다.

## 1. Windows 로컬 실행 (Docker Desktop 필요)
압축을 풀고 PowerShell에서 프로젝트 폴더로 이동한다.
```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
notepad .env
```
출력된 키를 SECRET_KEY= 뒤에 입력하고 저장한다. 실제 비밀값은 공유하지 않는다.
```powershell
docker compose up --build -d
docker compose logs -f
```
브라우저 http://localhost:8080 접속. 영문 아이디 3자 이상, 비밀번호 10자 이상으로 가입 후 로그인. 파일 업로드/다운로드/삭제 테스트. 다른 계정에서 기존 파일이 보이지 않는지 확인한다. 종료는 `docker compose down` (볼륨 유지). `down -v`는 데이터 삭제이므로 주의.

## 2. 팀원 연동
A에게 Web/App VM 주소, SSH 계정, 네트워크 정보를 요청. C에게 MySQL 주소, DB 이름, 전용 계정과 권한을 요청. 비밀번호는 개인 보안 채널로 전달. C는 MySQL DB를 미리 생성하고 App VM에서만 3306 접근 허용. 초기 실행 시 앱이 users/files 테이블을 생성하므로 초기 DDL 권한 필요; 생성 후 운영 계정은 SELECT/INSERT/DELETE로 제한하는 방식 협의. 기존 DB와 충돌하지 않는 전용 DB 사용. MySQL 8 및 utf8mb4 권장. URL 내 특수문자 비밀번호는 percent encoding 필요.

## 3. OpenNebula 실제 분리 배포
A가 Ubuntu VM 3대를 제공하고 Web/App VM에 Docker Engine 설치. Web만 사용자 접근 허용(80, TLS 구성 시 443), App 8000은 Web에서만, DB 3306은 App에서만 허용. SSH는 관리망만 허용. 각 VM에 해당 폴더를 복사한다.
App VM:
```bash
mkdir -p ~/vault
chmod 700 ~/vault
nano ~/vault/app.env
chmod 600 ~/vault/app.env
```
app.env 내용 예시 (실제 값으로 교체):
```
SECRET_KEY=REPLACE_WITH_RANDOM_KEY
DATABASE_URL=mysql+pymysql://vault_user:REPLACE_PASSWORD@DB_PRIVATE_IP:3306/vault?charset=utf8mb4
COOKIE_SECURE=0
```
```bash
cd ~/vault/app
docker build -t vault-app .
docker volume create vault-data
docker run -d --restart unless-stopped --name vault-app --env-file ~/vault/app.env -v vault-data:/data -p 8000:8000 vault-app
```
Web VM (APP_PRIVATE_IP를 실제 주소로 교체):
```bash
cd ~/vault/web
docker build -t vault-web .
docker run -d --restart unless-stopped --name vault-web -e APP_UPSTREAM=APP_PRIVATE_IP:8000 -p 80:80 vault-web
curl -f http://localhost/api/health
```
실습망 HTTP 전용 예시이며 외부 공개 금지. 실제 서비스는 HTTPS 구성 후 COOKIE_SECURE=1 적용. 앱 포트는 방화벽에서 Web VM만 허용(도커 포트 공개는 UFW만으로 차단되지 않을 수 있으므로 OpenNebula 보안 그룹 또는 DOCKER-USER 정책 검증).

## 4. GitHub CI/CD
새 비공개 저장소에 전체 프로젝트(숨김 .github 포함, .env 제외)를 push. Actions 탭에서 CI and security 확인. pytest → Gitleaks → Docker build → Trivy 두 이미지 검사. HIGH/CRITICAL 발견 시 실패하도록 설정했으며 실제 결과에 따라 의존성/베이스 이미지 업데이트 필요. Checkov는 A가 Terraform 코드를 제공할 때 별도 추가.
CD는 사설망 접근 가능한 전용 Linux self-hosted runner에 vault-deploy 라벨 부여, Docker/gh/SSH 설치 및 두 VM SSH 별칭과 검증된 known_hosts 설정. production 환경에 승인 정책 설정, APP_HOST/WEB_HOST/APP_PRIVATE_IP 환경 변수 등록. runner는 신뢰된 관리자만 접근하고 공개 저장소/외부 PR에 사용하지 않는다. App VM에 위 app.env를 사전 준비. main 브랜치의 CI 성공 후 Deploy verified commit을 수동 실행하면 두 VM에 빌드 및 배포한다. 중단 없는 배포/자동 롤백은 구현하지 않았다. 실패 시 이전 이미지로 수동 복구 필요.

## 5. 검증 및 발표
- 회원가입/로그인, 파일 업로드/다운로드/삭제 화면 캡처
- 두 계정의 파일 분리 및 타인 파일 직접 URL 접근 404 확인
- docker ps, docker logs vault-app (로그인 실패/업로드/다운로드/삭제 기록)
- GitHub Actions 테스트 및 보안 검사 결과 캡처
- Web→App→DB 통신과 외부→App/DB 접근 차단 확인
- C와 DB 및 파일 볼륨 백업/복원 협의

## 6. 제한사항
교육용 MVP: 파일 악성코드 검사, 사용자별 총 용량 제한, 비밀번호 재설정, TLS 인증서, 분산 스토리지, 백업 자동화는 미포함. 업로드 요청 전체 최대 25 MiB. 파일과 DB의 완전한 트랜잭션 일관성은 보장하지 않으므로 장애 후 정합성 점검 필요. 로그는 stdout/stderr에 기록하며 C가 수집 설정 가능. 로컬 SQLite는 테스트 전용. 실제 MySQL/Docker/GitHub/OpenNebula 검증 필요. 의존성 및 이미지 버전은 예시 고정값이며 보안 검사 결과에 맞게 갱신할 것.
