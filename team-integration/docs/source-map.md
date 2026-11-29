# 자료 출처와 통합 적용 상태

**상태: PREPARING**

개인 결과물이 어떤 환경에서 만들어졌고, 통합 과정에서 무엇을 바꿔야 하는지 정리했다. B·C 자료는 제출 당시 역할명으로 표기했다.

## 1. 원본 자료

| 구분 | 원본 버전 | 내용 |
|---|---|---|
| B | [main — `8f9b01a7e484dd8a8b875f271e48758d8b3f012f`](https://github.com/euniii0224/cloud-vault/tree/8f9b01a7e484dd8a8b875f271e48758d8b3f012f) | Web/App, Docker, 보안 검사·게이트, 자동 테스트와 배포 가이드 |
| C | [PartC — `da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C`](https://github.com/euniii0224/cloud-vault/tree/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C) | DB 스키마·계정, 설치·점검, 백업·복원과 로그 탐지 |
| 민석 | [개인 제출물](../../submissions/minseok/README.md) · [파일 해시 목록](../../submissions/minseok/provenance.json) | 실제 VM의 결과 JSON 4개와 백업·복원 스크립트 |

민석의 개인 결과는 `cloudvault-share-20261129-232628.zip`을 기준으로 정리했다. 원본 파일은 그대로 보관하고, 종합 설명과 통합용 수정본은 별도로 작성한다. B·C 자료도 이후 브랜치 변경과 관계없이 확인할 수 있도록 고정 커밋으로 연결했다.

## 2. 개인 환경과 검증 범위

| 구분 | 환경 | 시험 결과 | 확인 범위 |
|---|---|---|---|
| B | Windows, Docker Desktop, Docker Compose, SQLite | B 수행 보고서: 자동 테스트 **13개 통과** | Web/App 개발·로컬 보안 시험·CI 구성. OpenNebula 배포와 DB 연동은 이후 통합 단계로 계획 |
| C | Fedora, MariaDB | C 결과 보고서: **PASS 18 / FAIL 0** | DB·운영 스크립트 개인 시험. DB VM 배포와 App VM 운영 기능의 실제 적용은 남은 작업으로 기록 |
| 민석 | Ubuntu/OpenNebula, QEMU VM 3대, MariaDB | 제출 JSON: **기능 20건 PASS**, 통신 시험 및 백업·별도 복원 **PASS** | B 앱의 VM 배포, DB 연동, 계층 간 접근제어와 데이터 복원 |

B의 환경은 [원본 README](https://github.com/euniii0224/cloud-vault/blob/8f9b01a7e484dd8a8b875f271e48758d8b3f012f/README.md), C의 파일 역할과 설치 대상은 [README_C](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/README_C.md)에 정리되어 있다. B의 13개와 C의 18개 통과 수치는 각자의 개인 보고서 기준이다. 민석의 20개 통과와 복원 결과는 제출 JSON에서 확인했다. 각 결과는 해당 환경의 기록으로 두고, 팀 통합 시험은 따로 집계한다.

## 3. 현재 환경에 적용한 내용

### B의 앱·보안 구성

원본은 [app/main.py](https://github.com/euniii0224/cloud-vault/blob/8f9b01a7e484dd8a8b875f271e48758d8b3f012f/app/main.py), [Web](https://github.com/euniii0224/cloud-vault/tree/8f9b01a7e484dd8a8b875f271e48758d8b3f012f/web), [보안 검사 코드](https://github.com/euniii0224/cloud-vault/tree/8f9b01a7e484dd8a8b875f271e48758d8b3f012f/security)다.

민석은 이 앱을 Web/App VM에 나누어 배포하고 MariaDB에 연결했다. 앱 계정의 권한을 최소화하기 위해 테이블 자동 생성 여부를 설정하도록 조정했다. 다음 단계에서 App VM의 코드 변경분과 실행 설정을 수집해 소스 버전과 실제 이미지 ID를 연결할 예정이다.

현재 [서비스 기록](../../submissions/minseok/evidence/service-validation.json)에 남은 취약점은 **HIGH 53건 / CRITICAL 0건**이며, 보안 게이트는 **FAILED**다. 앱의 실습 동작 확인과 CI/CD의 배포 자격 판단은 각각 기록한다.

### C의 DB·운영 구성

원본 설계는 [스키마](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/db/schema.sql), [계정 정책](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/db/accounts.sql), [DB 설정](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/db/zz-cloudvault.cnf)에 있다. 설치·운영 코드는 [setup_db.sh](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/setup_db.sh), [check_db.sh](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/check_db.sh), [ops](https://github.com/euniii0224/cloud-vault/tree/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/ops)에 모여 있다.

현재 VM에서는 사용자·파일 메타데이터 테이블과 App IP 전용 계정으로 서비스가 동작한다. 계정 권한은 SELECT·INSERT·DELETE다. C의 자동 백업과 로그 탐지 등 운영 코드 전체가 설치됐는지는 아직 확인하지 않았다.

민석은 별도로 [backup_restore.py](../../submissions/minseok/ops/backup_restore.py)를 실행해 DB·파일을 함께 백업하고 새 DB·볼륨에 복원했다. C의 개인 복원 시험과 민석의 실행 결과는 각각의 기록으로 보관한다.

## 4. 통합하면서 조정할 부분

아래는 원본 검토를 바탕으로 정리한 작업 목록이다. 적용 후 결과를 확인할 예정이다.

| 대상 | 검토 내용 | 조정 방향 |
|---|---|---|
| DB 설치·계정 | 설치 스크립트가 기존 앱 계정 비밀번호를 바꿀 수 있음 | 현재 DB와 앱의 자격증명을 유지하며 필요한 설정 적용 |
| 권한 점검 | 운영 테이블 삭제·사용자 갱신을 시도하는 시험이 있고, 원격 App IP에서는 일부 시험을 생략 | 점검 전용 대상으로 바꾸고 App VM에서 필요한 시험 수행 |
| DB 복원 | 사용 중인 DB에 전체 백업 입력 | 별도 DB에 복원하여 무결성 확인 |
| 파일 복원 | 운영 볼륨을 비운 뒤 복원하며 오류 발생 시 앱 재시작 처리가 필요 | 별도 볼륨 복원과 실패 시 서비스 복구 절차 마련 |
| 백업 예약 | DB와 파일 작업을 같은 시간에 각각 실행 | 쓰기 제어와 짝지은 백업 기준 적용 |
| cron 등록 | 특정 경로의 기존 작업을 일괄 교체 | 통합용 예약 작업만 관리 |
| 로그 탐지 | MariaDB 로그 경로와 Docker 로그 형식에 의존 | 현재 VM에서 로그 생성과 탐지 결과 확인 |
| 설치 결과 출력 | DB 연결 주소에 실제 비밀번호가 포함될 수 있음 | 저장 위치와 적용 결과만 출력 |

수정본에는 원본 경로, 변경 이유와 시험 결과를 남긴다. 이 과정을 통해 C의 개인 실습용 스크립트를 현재 Ubuntu 환경에서 함께 사용할 수 있도록 정리한다.

## 5. 통합 완료를 위해 남은 작업

실행 중인 소스와 설정을 수집한 뒤, 적용할 C 기능을 정하고 수정본을 시험한다. 통합 변경 후에는 서비스 연결과 추가 운영 기능을 확인하고 **코드 버전·적용 절차·결과 파일**을 연결할 예정이다. 개인 결과와 새 통합 결과는 별도로 보관하며, 미해결 취약점도 최종 결과에 함께 기록한다.
