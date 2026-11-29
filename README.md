# Cloud Vault — B 담당 (Application & DevSecOps)

## 1. 프로젝트 소개

OpenNebula 기반 3-Tier 보안 파일 저장소 실습용 MVP.

Web=Nginx, App=Flask/Gunicorn, DB=MySQL로 구성하며, 파일 본문은 App의 영속 볼륨에 UUID 이름으로 저장하고 DB에는 사용자 정보, 파일 소유자, 파일명, 크기 등의 메타데이터를 저장한다.

현재 B 담당의 개발 및 테스트 환경에서는 Docker Compose와 SQLite를 사용한다. 최종 OpenNebula 환경에서 Web/App/DB를 분리하여 배포할 수 있도록 관련 설정 및 배포 스크립트를 제공한다.

### B 담당 업무 범위

- Web/App 서비스 개발
- Docker 컨테이너화
- GitHub Actions CI/CD 파이프라인 구성
- Gitleaks 및 Trivy 보안 검사 자동화
- 애플리케이션 보안 기능 구현
- 컨테이너 취약점 분석 및 개선
- Security Gate 및 취약점 예외 관리 구현
- Docker 컨테이너 하드닝
- 자동 보안 테스트 및 로컬 서비스 검증
- 실행 및 배포 가이드 제공

본 문서는 B 담당의 구현 결과물과 실행 방법을 전달하기 위한 인수인계 문서이다.

OpenNebula 인프라 구축, 실제 VM 배포, MySQL 연동, 네트워크 구성 및 전체 시스템 통합은 인수인계 이후 해당 담당자 또는 별도로 지정된 통합 담당자가 진행하는 것을 기준으로 한다.

## 2. 시스템 구성 및 기술 스택

### 2-1. 최종 목표 아키텍처

```text
User
  |
  | HTTP 80 / HTTPS 443
  |
Web VM
  └─ Docker / Nginx
     HTML / CSS / JavaScript
  |
  | TCP 8000
  |
App VM
  └─ Docker / Flask / Gunicorn
     Authentication / File API
     Persistent File Storage
  |
  | TCP 3306
  |
DB VM
  └─ MySQL
     User / File Metadata
```

### 2-2. 현재 로컬 개발 환경

```text
Windows / Docker Desktop
           |
    localhost:8080
           |
    Web Container
        Nginx
           |
        app:8000
           |
    App Container
    Flask / Gunicorn
           |
    Docker Volume
    ├─ SQLite DB
    └─ Uploaded Files
```

로컬 환경에서는 Web/App 컨테이너가 Docker 내부 네트워크를 통해 통신한다.

### 2-3. 기술 스택

| 구분 | 사용 기술 |
|---|---|
| Cloud Platform | OpenNebula (최종 환경) |
| Frontend | HTML, CSS, JavaScript |
| Web Server | Nginx |
| Backend | Python, Flask, Gunicorn |
| Database | SQLite(Local), MySQL(Target) |
| Database Library | SQLAlchemy, PyMySQL |
| Container | Docker, Docker Compose |
| Version Control | Git, GitHub |
| CI/CD | GitHub Actions |
| Secret Scanning | Gitleaks |
| Vulnerability Scanning | Trivy |
| Automated Testing | Pytest |
| Deployment | Bash, SSH, SCP |

## 3. 프로젝트 디렉터리 구조

```text
cloud-storage/
├── .github/
│   └── workflows/
│       ├── ci.yml
│       └── deploy.yml.disabled
├── app/
│   ├── Dockerfile
│   ├── .dockerignore
│   ├── main.py
│   └── requirements.txt
├── web/
│   ├── Dockerfile
│   ├── .dockerignore
│   ├── nginx.conf
│   ├── default.conf.template
│   ├── index.html
│   ├── style.css
│   └── app.js
├── security/
│   ├── exceptions.json
│   └── security_gate.py
├── tests/
│   ├── test_app.py
│   └── test_security_gate.py
├── deploy/
│   └── deploy.sh
├── .env.example
├── .gitattributes
├── .gitignore
├── compose.yaml
└── README.md
```

| 파일 | 설명 |
|---|---|
| app/main.py | Flask API 및 애플리케이션 보안 기능 |
| app/requirements.txt | Python 의존성 패키지 |
| app/Dockerfile | App 컨테이너 이미지 구성 |
| web/index.html | 웹 페이지 구성 |
| web/style.css | 웹 페이지 디자인 |
| web/app.js | 사용자 요청 및 API 연동 |
| web/nginx.conf | Nginx 기본 실행 설정 |
| web/default.conf.template | Reverse Proxy 및 보안 설정 |
| web/Dockerfile | Web 컨테이너 이미지 구성 |
| compose.yaml | 로컬 Web/App 실행 및 하드닝 설정 |
| ci.yml | 자동 테스트 및 보안 검사 |
| deploy.yml.disabled | 비활성화된 CD 워크플로우 |
| deploy.sh | Web/App 분리 배포 스크립트 |
| security_gate.py | 취약점 기반 보안 정책 검사 |
| exceptions.json | 취약점 예외 관리 |
| test_app.py | 애플리케이션 보안 테스트 |
| test_security_gate.py | Security Gate 정책 테스트 |
| .env.example | 환경변수 설정 예시 |
| .gitattributes | Linux 실행 파일의 줄바꿈 형식 관리 |

## 4. Windows 로컬 실행 방법

Docker Desktop 및 Docker Compose가 필요하다.

### 4-1. 프로젝트 준비

GitHub 저장소를 복제하거나 프로젝트 압축을 풀고 PowerShell에서 프로젝트 폴더로 이동한다.

```powershell
git clone https://github.com/euniii0224/cloud-vault.git
cd cloud-vault
```

### 4-2. 환경변수 설정

```powershell
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
notepad .env
```

출력된 랜덤 키를 SECRET_KEY 뒤에 입력한다.

.env 설정 예시:

```env
SECRET_KEY=REPLACE_WITH_RANDOM_KEY
DATABASE_URL=sqlite:////data/local.db
COOKIE_SECURE=0
```

실제 비밀값은 공유하거나 GitHub에 업로드하지 않는다.

.env 파일은 .gitignore에 등록되어 있다.

COOKIE_SECURE=0은 로컬 HTTP 테스트 환경을 위한 설정이다.

### 4-3. Docker 컨테이너 실행

```powershell
docker compose up --build -d
docker compose ps
```

### 4-4. 서비스 접속

브라우저에서 다음 주소에 접속한다.

http://localhost:8080

회원가입 조건:

- 아이디: 3~80자
- 사용 가능 문자: 영문, 숫자, 밑줄, 하이픈
- 비밀번호: 10~128자

회원가입 및 로그인 후 파일 업로드, 다운로드, 삭제 기능을 이용할 수 있다.

### 4-5. 서비스 로그 확인

```powershell
docker compose logs app
docker compose logs web
```

실시간 로그 확인:

```powershell
docker compose logs -f
```

### 4-6. 코드 수정 후 재실행

소스코드 변경 시 Docker 이미지를 다시 빌드한다.

```powershell
docker compose up -d --build
```

특정 컨테이너만 다시 빌드할 경우:

```powershell
docker compose up -d --build web
docker compose up -d --build app
```

### 4-7. 서비스 종료

```powershell
docker compose down
```

일반적인 종료 시 Docker Volume에 저장된 파일과 데이터베이스는 유지된다.

docker compose down -v 명령어는 저장 볼륨까지 삭제하므로 주의한다.

## 5. Web/App 구현 기능 및 보안

### 5-1. 주요 서비스 기능

- 회원가입
- 로그인 및 로그아웃
- 개인 파일 목록 조회
- 파일 업로드
- 파일 다운로드
- 파일 삭제
- 사용자별 파일 접근제어
- 업로드 용량 제한
- 신규 한글 파일명 처리
- 주요 사용자 행위 로그 기록

### 5-2. 애플리케이션 보안 기능

| 보안 항목 | 적용 내용 |
|---|---|
| 사용자 인증 | Flask Session 기반 인증 |
| 비밀번호 보호 | Werkzeug Password Hash |
| 접근제어 | 로그인 여부 및 파일 소유권 검증 |
| SQL Injection 방어 | SQLAlchemy 바인딩 파라미터 |
| CSRF 방어 | 세션 및 요청 헤더 토큰 검증 |
| Path Traversal 방어 | 위험한 파일명 및 경로 문자 검증 |
| 파일 저장 | UUID 기반 저장 파일명 |
| 업로드 제한 | Nginx 및 Flask 요청 크기 제한 |
| 세션 보호 | HttpOnly, SameSite=Lax |
| 요청 제한 | 로그인 및 회원가입 Rate Limiting |
| 보안 헤더 | CSP, X-Frame-Options, X-Content-Type-Options |
| 감사 로그 | 로그인 성공·실패, 업로드, 다운로드, 삭제 |
| 민감정보 관리 | 환경변수 및 .gitignore |

사용자는 본인이 업로드한 파일에만 접근할 수 있다.

다른 사용자의 파일 ID를 알고 있더라도 다운로드 및 삭제 요청 시 파일 소유권을 검증하여 접근을 차단한다.

업로드 요청 전체 크기는 최대 25MiB로 제한한다. Multipart 요청에 포함되는 부가 데이터도 제한 크기에 포함된다.

프론트엔드에서도 파일 크기를 검사하며, HTTP 413 응답 및 JSON이 아닌 서버 오류 응답을 처리하도록 구현하였다.

## 6. Docker 컨테이너 하드닝

최소 권한 원칙에 따라 Web/App 컨테이너의 실행 환경을 강화하였다.

### 6-1. 하드닝 적용 내용

| 보안 설정 | App | Web |
|---|---|---|
| 실행 계정 | storage (UID 10001) | nginx |
| Non-root 실행 | 적용 | 적용 |
| No New Privileges | 적용 | 적용 |
| Capability Drop | ALL | ALL |
| Read-only Root Filesystem | 적용 | 적용 |
| tmpfs | 64MiB | 128MiB |
| 메모리 제한 | 512MiB | 256MiB |
| CPU 제한 | 1.0 | 1.0 |
| PID 제한 | 128 | 64 |
| 컨테이너 내부 포트 | 8000 | 8080 |

App 컨테이너는 /data 경로에 영속 볼륨을 연결하여 파일을 저장한다.

Web 컨테이너는 Nginx Master 및 Worker Process가 일반 사용자 권한으로 실행되도록 변경하였다.

Nginx의 내부 포트는 8080을 사용하며 PID 파일, 설정 생성 파일 및 임시 파일은 /tmp에 저장한다.

### 6-2. 실행 계정 확인

```powershell
docker compose exec app id
docker compose exec web id
```

예상 실행 계정:

```text
App: uid=10001(storage)
Web: uid=101(nginx)
```

### 6-3. Capability 및 권한 상승 방지 확인

```powershell
docker compose exec app cat /proc/1/status
docker compose exec web cat /proc/1/status
```

확인 항목:

```text
CapEff:      0000000000000000
CapBnd:      0000000000000000
NoNewPrivs:  1
```

### 6-4. 읽기 전용 파일시스템 확인

```powershell
docker inspect --format '{{.HostConfig.ReadonlyRootfs}}' (docker compose ps -q app)

docker inspect --format '{{.HostConfig.ReadonlyRootfs}}' (docker compose ps -q web)
```

예상 결과:

```text
true
```

Web 컨테이너의 Non-root 실행, Capability 제거, NoNewPrivs 및 ReadonlyRootfs 설정을 직접 확인하였다.

하드닝 이후에도 주요 서비스 기능이 정상적으로 동작하는 것을 확인하였다.

App 컨테이너의 세부 하드닝 런타임 설정은 위 명령어를 이용하여 재확인할 수 있다.

하드닝은 취약점 악용 시 피해 범위를 줄이기 위한 완화 조치이며 취약점 자체를 제거하는 것은 아니다.

## 7. GitHub Actions CI/CD

### 7-1. CI 파이프라인

워크플로우 파일:

.github/workflows/ci.yml

Push, Pull Request 및 수동 실행 시 자동 테스트와 보안 검사를 수행한다.

```text
Git Push / Pull Request
          |
          v
Python 환경 구성
          |
          v
의존성 설치
          |
          v
Pytest 자동 테스트
          |
          v
Gitleaks 민감정보 검사
          |
          v
Docker 이미지 빌드
          |
          v
Trivy App 이미지 검사
          |
          v
Trivy Web 이미지 검사
          |
          v
JSON 보안 보고서 저장
          |
          v
Security Gate
          |
     +----+----+
     |         |
   PASS       FAIL
     |         |
 배포 자격    배포 제한
```

| 도구 | 역할 |
|---|---|
| GitHub Actions | CI/CD 자동화 |
| Pytest | 애플리케이션 및 보안 정책 테스트 |
| Gitleaks | Git 저장소 내 민감정보 검사 |
| Docker | Web/App 이미지 빌드 |
| Trivy | 컨테이너 이미지 취약점 검사 |
| Security Gate | 취약점 기반 배포 자격 판단 |

Trivy는 Web/App 이미지의 HIGH 및 CRITICAL 등급 취약점을 검사하도록 구성하였다.

Gitleaks는 Git 저장소의 민감정보를 검사하며, 현재 Trivy 설정은 이미지 취약점 검사에 한정한다.

Checkov는 Terraform 코드에 대한 검사 도구이므로 현재 B 담당의 Web/App 검사 범위에는 포함하지 않았다.

### 7-2. 보안 검사 보고서

Trivy 검사 결과는 JSON 형식으로 생성한다.

```text
trivy-app.json
trivy-web.json
```

GitHub Actions 실행 결과의 Artifacts에서 trivy-security-reports를 확인할 수 있다.

보안 보고서 보관 기간은 30일로 설정하였다.

### 7-3. CD 워크플로우

관련 파일:

```text
.github/workflows/deploy.yml.disabled
deploy/deploy.sh
```

CD는 사설망에 접근할 수 있는 Linux Self-hosted Runner를 이용하여 Web/App VM에 서비스를 배포할 수 있도록 구성하였다.

배포 워크플로우는 main 브랜치의 동일 커밋에 대한 CI 성공 여부를 확인하도록 설계하였다.

배포 스크립트 구성:

1. 필수 환경변수 확인
2. SSH 호스트 키 검증
3. Web/App VM에 소스코드 전달
4. Docker 이미지 빌드
5. App 컨테이너 실행
6. Web 컨테이너 실행
7. 서비스 Health Check

배포 스크립트에도 로컬에서 적용한 컨테이너 하드닝 설정을 반영하였다.

현재 CD 워크플로우는 비활성화 상태로 제공한다.

실제 Self-hosted Runner 구성, CD 활성화 및 VM 배포 검증은 인수인계 이후 통합 담당자가 진행할 수 있도록 관련 설정과 가이드를 제공한다.

현재 CD는 수동 실행 방식으로 설계하였으며 자동 롤백 및 무중단 배포는 구현하지 않았다.

## 8. Security Gate 및 취약점 관리

### 8-1. Security Gate 구현

Trivy 검사 결과를 기반으로 Python Security Gate를 실행하도록 구성하였다.

관련 파일:

```text
security/
├── exceptions.json
└── security_gate.py
```

### 8-2. 보안 정책

| 취약점 조건 | 처리 방식 |
|---|---|
| CRITICAL | 즉시 차단 |
| 수정 버전이 존재하는 HIGH | 즉시 차단 |
| 수정 버전이 확인되지 않는 HIGH | 위험 검토 |
| 미승인 HIGH | 차단 |
| 승인된 유효한 예외 | 조건부 허용 |
| 만료된 예외 | 차단 |
| 패키지 버전 불일치 | 차단 |
| 검사 보고서 누락 | 차단 |
| 검사 대상 이미지 불일치 | 차단 |

### 8-3. 취약점 예외 관리

취약점 예외는 security/exceptions.json에서 관리한다.

예외 관리 항목:

- 대상 이미지
- CVE ID
- 패키지명
- 설치 버전
- 승인 상태
- 승인자
- 승인 사유
- 완화 조치
- 만료일

현재 예외 관리 파일은 다음과 같이 구성되어 있다.

```json
{
  "exceptions": []
}
```

실제 승인된 취약점 예외는 없다.

잔여 취약점에 대한 위험 승인 여부는 보안 운영 담당자 및 팀의 위험 평가 결과에 따라 결정한다.

B 담당은 예외 관리 기능과 관련 검증 코드를 제공하며, 실제 취약점을 임의로 승인하지 않는다.

## 9. 컨테이너 취약점 분석 및 개선 결과

### 9-1. App 이미지 개선

- Python cryptography 라이브러리 업데이트
- Debian 운영체제 패키지 업데이트
- Docker 이미지 빌드 시 최신 베이스 이미지 확인
- Werkzeug 버전 고정
- Non-root 실행 및 컨테이너 하드닝

### 9-2. Web 이미지 개선

- Alpine 운영체제 패키지 업데이트
- Nginx 패키지 버전 및 의존성 문제 분석
- Nginx Stable Alpine 베이스 이미지 적용
- Non-root 실행 구조로 변경
- 컨테이너 내부 포트 8080 적용
- 컨테이너 하드닝

### 9-3. 취약점 개선 결과

HIGH 및 CRITICAL 등급 탐지 건수 기준:

| 이미지 | 최초 검사 | 중간 검사 | 최종 검사 |
|---|---:|---:|---:|
| App | 58건 | 53건 | 53건 |
| Web | 92건 | 14건 | 0건 |

| 비교 항목 | 개선 전 | 개선 후 |
|---|---:|---:|
| HIGH 및 CRITICAL 탐지 합계 | 150건 | 53건 |
| CRITICAL 탐지 건수 | 8건 | 0건 |
| 전체 탐지 감소율 | - | 64.7% |

위 수치는 각 이미지의 서로 다른 검사 회차에서 확인한 결과이며, 동일 CVE가 여러 패키지에서 탐지된 경우도 포함한다.

Web 이미지에서 HIGH 및 CRITICAL 취약점이 탐지되지 않았으나, 최신 Alpine 버전에 대한 검사 도구 및 취약점 데이터베이스 지원 범위를 추가로 확인할 필요가 있다.

탐지 건수 감소 및 하드닝 적용이 모든 보안 위험의 제거를 의미하지는 않는다.

### 9-4. Security Gate 최종 확인 결과

GitHub Actions #14 실행 결과:

```text
=== Security Gate Summary ===

Blocked findings: 0
Pending risk review: 53
Accepted exceptions: 0

Security Gate failed
```

현재 수정 버전이 확인되지 않은 HIGH 취약점 53건이 위험 검토 대상으로 남아 있다.

미승인 취약점이 존재하므로 Security Gate가 CI 전체 실행을 실패 처리하고 있다.

이는 보안 검사 파이프라인의 실행 오류가 아닌 설정된 보안 정책에 따른 차단 동작이다.

실제 위험 평가 및 승인 없이 Security Gate를 우회하거나 비활성화하지 않는다.

## 10. 자동 보안 테스트

### 10-1. 테스트 실행 방법

Windows PowerShell:

```powershell
python -m pip install -r app/requirements.txt pytest
$env:PYTHONPATH = "app"
python -m pytest -v
```

Linux:

```bash
pip install -r app/requirements.txt pytest
PYTHONPATH=app pytest -v
```

### 10-2. 테스트 구성

```text
tests/
├── test_app.py
└── test_security_gate.py
```

| 테스트 파일 | 테스트 개수 |
|---|---:|
| test_app.py | 3 |
| test_security_gate.py | 10 |
| 합계 | 13 |

### 10-3. 애플리케이션 보안 검증 결과

| 검증 항목 | 결과 |
|---|---|
| 비로그인 사용자 파일 접근 | 401 응답 |
| CSRF 토큰 누락 | 403 응답 |
| 타인 파일 다운로드 | 404 응답 |
| 타인 파일 삭제 | 404 응답 |
| 위험한 파일명 업로드 | 400 응답 |
| 업로드 용량 초과 | 413 응답 |
| 정상 파일 다운로드 | 원본 데이터 일치 |
| 정상 파일 삭제 | 삭제 후 접근 차단 |
| 신규 한글 파일명 업로드 | 정상 표시 |

### 10-4. Security Gate 검증 항목

- 취약점이 없는 테스트 보고서 통과
- CRITICAL 취약점 차단
- 패치 가능한 HIGH 취약점 차단
- 미승인 HIGH 취약점 차단
- 승인된 유효한 예외 허용
- 만료된 예외 차단
- 패키지 버전 불일치 차단
- 수정 버전이 제공된 취약점 재차단
- 보안 보고서 누락 차단
- 검사 대상 이미지 불일치 차단

### 10-5. 테스트 결과

로컬 환경:

```text
13 passed
```

Windows와 Linux 간 Multipart 파일명 처리 과정에서 발생한 테스트 실패를 해결하기 위해 Werkzeug 버전을 고정하고 테스트 요청 방식을 수정하였다.

GitHub Actions #14에서는 Pytest 단계를 통과하여 Security Gate까지 실행된 것을 확인하였다.

현재 CI 전체 결과는 잔여 취약점에 대한 위험 승인 미완료로 실패 상태이다.

## 11. 인수인계 사항

본 항목은 B 담당이 추가로 수행할 작업 목록이 아닌, 제공된 결과물을 인수받아 실제 클라우드 환경에 적용하는 담당자를 위한 참고 사항이다.

### 11-1. 인프라 구성 관련 사항

인프라 및 통합 담당자는 다음 환경을 준비한다.

- OpenNebula 기반 Web/App/DB VM
- Web/App VM의 Docker Engine
- VM별 내부 IP 주소
- SSH 접속 환경
- VM 간 네트워크 연결
- 방화벽 및 접근제어 정책

권장 네트워크 접근 정책:

| 출발지 | 목적지 | 포트 | 정책 |
|---|---|---|---|
| 사용자 | Web VM | 80 / 443 | 허용 |
| Web VM | App VM | 8000 | 허용 |
| App VM | DB VM | 3306 | 허용 |
| 외부 사용자 | App VM | 8000 | 차단 |
| 외부 사용자 | DB VM | 3306 | 차단 |
| 관리망 | 각 VM | 22 | 허용 |

443 포트는 TLS 구성 이후 사용한다.

Docker 포트 공개는 UFW 설정만으로 차단되지 않을 수 있으므로 OpenNebula 보안 그룹 또는 DOCKER-USER 정책을 함께 검증해야 한다.

### 11-2. 데이터베이스 구성 관련 사항

현재 애플리케이션은 DATABASE_URL 환경변수를 통해 데이터베이스 연결 정보를 설정하도록 구현되어 있다.

최종 MySQL 환경에서 필요한 정보:

- MySQL 서버 내부 IP
- 데이터베이스 이름
- 전용 데이터베이스 계정
- 데이터베이스 비밀번호
- 데이터베이스 접근 권한

MySQL 8 및 utf8mb4를 권장한다.

App VM에서만 MySQL 3306 포트에 접근할 수 있도록 구성한다.

현재 애플리케이션은 실행 시 users/files 테이블의 존재 여부를 확인하고 CREATE TABLE IF NOT EXISTS 구문을 실행한다.

따라서 운영 계정의 권한을 SELECT, INSERT, DELETE 등으로 제한하려면 초기 테이블 생성과 애플리케이션 실행 과정을 분리하도록 추가 조정이 필요하다.

실제 MySQL 연동은 아직 검증하지 않았다.

데이터베이스 구축 및 실제 연동은 DB·통합 담당자가 제공된 소스코드와 환경변수 설정을 참고하여 진행한다.

## 12. 통합 담당자용 배포 가이드

다음은 실제 OpenNebula 환경에서 제공된 Web/App 결과물을 실행하기 위한 참고용 가이드이다.

B 담당은 배포 설정과 스크립트를 제공하며, 실제 VM 환경에서의 배포 및 전체 시스템 통합 검증은 별도의 통합 단계에 해당한다.

### 12-1. App VM 환경변수 설정

App VM에서 다음 경로에 환경변수 파일을 생성한다.

```bash
mkdir -p ~/vault
chmod 700 ~/vault
nano ~/vault/app.env
chmod 600 ~/vault/app.env
```

app.env 설정 예시:

```env
SECRET_KEY=REPLACE_WITH_RANDOM_KEY
DATABASE_URL=mysql+pymysql://vault_user:REPLACE_PASSWORD@DB_PRIVATE_IP:3306/vault?charset=utf8mb4
COOKIE_SECURE=0
```

실제 MySQL 주소, 계정, 비밀번호 및 데이터베이스 이름으로 교체한다.

DATABASE_URL에 포함되는 비밀번호의 특수문자는 URL percent encoding이 필요할 수 있다.

실제 비밀값은 GitHub 저장소에 업로드하지 않는다.

### 12-2. App VM 수동 배포 예시

App 소스코드를 ~/vault/app에 복사한다.

APP_PRIVATE_IP는 실제 App VM 내부 IP 주소로 교체한다.

```bash
cd ~/vault/app

docker build --pull -t vault-app .

docker volume create vault-data

docker run -d \
    --restart unless-stopped \
    --name vault-app \
    --env-file "$HOME/vault/app.env" \
    --security-opt no-new-privileges:true \
    --cap-drop ALL \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=64m \
    --memory 512m \
    --cpus 1.0 \
    --pids-limit 128 \
    -v vault-data:/data \
    -p APP_PRIVATE_IP:8000:8000 \
    vault-app
```

### 12-3. Web VM 수동 배포 예시

Web 소스코드를 ~/vault/web에 복사한다.

APP_PRIVATE_IP는 실제 App VM 내부 IP 주소로 교체한다.

```bash
cd ~/vault/web

docker build --pull -t vault-web .

docker run -d \
    --restart unless-stopped \
    --name vault-web \
    --security-opt no-new-privileges:true \
    --cap-drop ALL \
    --read-only \
    --tmpfs /tmp:rw,noexec,nosuid,size=128m \
    --memory 256m \
    --cpus 1.0 \
    --pids-limit 64 \
    -e APP_UPSTREAM=APP_PRIVATE_IP:8000 \
    -p 80:8080 \
    vault-web
```

Nginx 컨테이너 내부 포트는 8080을 사용한다.

### 12-4. 서비스 상태 확인

Web VM에서 실행:

```bash
curl -f http://localhost/api/health
docker ps
docker logs vault-web
```

App VM에서 실행:

```bash
docker ps
docker logs vault-app
```

위 명령어는 배포 참고용이며 실제 OpenNebula 환경에서 검증된 결과는 아니다.

현재 잔여 취약점에 대한 위험 평가가 완료되지 않았으므로 실제 배포 전 보안 정책을 확인해야 한다. 수동 배포를 Security Gate 우회 수단으로 사용하지 않는다.

HTTP 구성은 제한된 실습망을 위한 예시이며 외부 공개를 제한한다.

HTTPS 구성 이후 COOKIE_SECURE=1을 적용한다.

### 12-5. CD 환경 구성 참고사항

제공 파일:

```text
.github/workflows/deploy.yml.disabled
deploy/deploy.sh
```

CD 활성화에 필요한 환경:

- 사설망 접근이 가능한 Linux Self-hosted Runner
- vault-deploy Runner 라벨
- Docker, gh, SSH 설치
- Web/App VM SSH 별칭
- 검증된 SSH known_hosts
- GitHub production 환경 및 승인 정책
- App VM의 app.env 파일

GitHub Variables:

| 변수명 | 설명 |
|---|---|
| APP_HOST | App VM SSH 접속 대상 |
| WEB_HOST | Web VM SSH 접속 대상 |
| APP_PRIVATE_IP | App VM 내부 IP 주소 |

Self-hosted Runner는 신뢰된 관리자만 접근할 수 있도록 구성하고, 비공개 저장소에서 운영하는 것을 권장한다.

신뢰할 수 없는 외부 Pull Request가 Self-hosted Runner에서 실행되지 않도록 제한한다.

현재 배포 스크립트는 서버에서 Docker 이미지를 다시 빌드하는 방식이다.

실제 CD 활성화 전에는 CI에서 검사한 이미지와 배포 이미지의 동일성을 보장하도록 개선하고, 배포 실패 시 복구 방안을 마련해야 한다.

현재 CI는 Security Gate에서 차단되고 있으며 CD 워크플로우도 비활성화 상태이다.

## 13. 인수인계 결과물

| 결과물 | 제공 내용 |
|---|---|
| Web 서비스 | HTML, CSS, JavaScript, Nginx 설정 |
| App 서비스 | Flask API 및 애플리케이션 보안 기능 |
| Docker 환경 | Web/App Dockerfile 및 Docker Compose |
| CI 파이프라인 | GitHub Actions 자동 테스트 및 빌드 |
| 보안 검사 | Gitleaks 및 Trivy 검사 설정 |
| 보안 보고서 | GitHub Actions JSON Artifact |
| Security Gate | 취약점 기반 보안 정책 검사 코드 |
| 예외 관리 | 취약점 위험 승인 관리 구조 |
| 하드닝 | 최소 권한 및 컨테이너 실행 보안 설정 |
| 자동 테스트 | 애플리케이션 및 Security Gate 테스트 13개 |
| CD 설정 | 비활성화된 배포 워크플로우 |
| 배포 스크립트 | Web/App 분리 배포용 Bash 스크립트 |
| 기술 문서 | 로컬 실행 및 인수인계 가이드 |

GitHub 저장소:

https://github.com/euniii0224/cloud-vault

## 14. B 담당 수행 결과

| 수행 업무 | 상태 |
|---|---|
| Web/App 서비스 개발 | 완료 |
| Docker 컨테이너화 | 완료 |
| 로컬 서비스 실행 | 검증 완료 |
| 애플리케이션 보안 기능 | 구현 완료 |
| CI 파이프라인 구축 | 완료 |
| Gitleaks 보안 검사 | 구성 및 실행 완료 |
| Trivy 보안 검사 | 구성 및 실행 완료 |
| 취약점 분석 및 개선 | 수행 완료, 일부 위험 검토 대상 존재 |
| Security Gate 구현 | 완료 |
| 취약점 예외 관리 | 구현 완료 |
| 컨테이너 하드닝 | 설정 적용 완료 |
| 자동 보안 테스트 | 로컬 13개 통과 |
| CD 워크플로우 | 설정 작성 완료, 비활성화 상태 |
| 분리 배포 스크립트 | 작성 완료, 최종 검증 필요 |
| 인수인계 문서 | 제공 |

B 담당의 개인 수행 결과는 Web/App 애플리케이션, Docker 실행 환경, CI/CD 설정, 보안 검사 파이프라인 및 관련 테스트 코드와 기술 문서로 구성된다.

현재 CI 전체 상태는 잔여 취약점 위험 승인 미완료로 실패 상태이며, 실제 CD 배포 검증은 수행하지 않았다.

## 15. 제한사항

본 프로젝트는 교육용 MVP이며 다음 기능은 현재 구현 범위에 포함되지 않거나 별도의 검증이 필요하다.

- 파일 악성코드 검사
- 사용자별 총 저장 용량 제한
- 비밀번호 재설정
- TLS 인증서 및 HTTPS
- 분산 스토리지
- 백업 자동화
- 중앙 로그 수집 및 분석
- 자동 롤백 및 무중단 배포
- 검사 이미지와 배포 이미지의 동일성 보장

파일과 데이터베이스 간 완전한 트랜잭션 일관성은 보장하지 않으므로 장애 발생 후 정합성 점검이 필요하다.

로그는 stdout/stderr에 기록하며 보안 운영 담당자가 별도의 로그 수집 환경을 구성할 수 있다.

파일 본문과 데이터베이스 메타데이터는 별도로 저장되므로 백업 및 복구 시 두 저장 영역을 함께 고려해야 한다.

로컬 SQLite는 개발 및 테스트 전용이며 실제 MySQL 연동은 검증하지 않았다.

의존성 및 베이스 이미지 버전은 지속적으로 보안 검사 결과를 확인하여 갱신해야 한다.

---

## B 담당 업무 범위 및 인수인계 결론

Application & DevSecOps 담당으로 Web/App 서비스 개발, Docker 컨테이너화, GitHub Actions CI/CD 구성, 보안 검사 파이프라인 구축, 취약점 분석 및 개선, 컨테이너 하드닝과 자동 보안 테스트를 수행하였다.

개인 수행 범위는 애플리케이션 개발, 로컬 환경 검증, CI/CD 설정 준비 및 관련 결과물 제공까지이다.

OpenNebula 인프라 구축, 실제 VM 배포, MySQL 연동, 네트워크 및 방화벽 구성, Self-hosted Runner 운영, 취약점 위험 승인 및 전체 시스템 통합은 인수인계 이후 해당 담당자 또는 팀에서 지정한 통합 담당자가 제공된 결과물과 배포 가이드를 참고하여 진행한다.

본 README는 B 담당의 구현 결과물과 사용 방법을 전달하기 위한 기술 문서이며, 전체 시스템 통합이 완료되었음을 의미하지 않는다.