# 자료 출처와 통합 적용 상태

**상태: 운영 통합 PASS — 원본 결과 JSON 확인 완료**

재개 실행 `20261129T171902Z-04ad49`는 2026년 11월 30일 02:21:56 KST에 완료됐다. [원본 결과 JSON](../evidence/team-integration-20261129T171902Z-04ad49.json)으로 검사 결과와 타이머 상태를 확인했다. 원래 실행의 백업 대기 시간 초과는 이전 실행의 기록으로 보존하며, [최종 검증 결과](validation-results.md)에서 재개 범위를 구분했다.

개인 원본과 검증 기록은 각자의 브랜치와 경로에 보관하고, 통합용 수정본은 별도 `Integration` 브랜치의 `team-integration/`에 모았다. 아래 표는 누가 만든 내용을 사용했고, 현재 환경에 맞추면서 무엇을 바꿨는지 정리한 것이다. B·C의 이름은 제출 당시 역할명을 사용했다.

## 1. 원본과 통합본의 관계

| 구분 | 보존한 원본 | 통합에 사용한 내용 |
|---|---|---|
| B | [main · `8f9b01a`](https://github.com/euniii0224/cloud-vault/tree/8f9b01a7e484dd8a8b875f271e48758d8b3f012f) | Web/App, Docker 이미지 구성, 앱 테스트, 취약점 검사와 보안 게이트 |
| C | [PartC · `da36075`의 cloudvault-C](https://github.com/euniii0224/cloud-vault/tree/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C) | DB 스키마·최소 권한 정책, DB와 파일 백업 요구사항, 접속 거부·로그인 실패 탐지 |
| 민석 | [PartA+ 개인 제출 시점 · `abcef24`](https://github.com/euniii0224/cloud-vault/tree/abcef2449cfd9523c67c154ad3e882aa1f3e0ec3/submissions/minseok) | OpenNebula의 VM 3대, MariaDB 연동, 보안 그룹, 기능 시험, DB·파일을 함께 백업하고 별도 대상에 복원한 절차 |
| 팀 통합 | 이 폴더의 [README](../README.md) | 실행 중인 소스를 기준으로 정리한 앱과 현재 VM에 맞춘 DB 점검·모니터링·예약 백업 |

원본 링크는 고정 커밋을 가리킨다. 민석의 기존 결과 JSON과 백업·복원 스크립트도 [개인 제출 경로](../../submissions/minseok/README.md)에 그대로 두었다. 통합 과정에서 새로 작성한 코드와 실제 VM 실행 결과는 이 폴더에서 관리한다. 개인 문서는 제출 당시 상태를 유지하고, 이후의 적용 결과를 소급해서 개인 시험 결과로 바꾸지 않는다.

## 2. 개인별 환경과 기존 결과

| 구분 | 수행 환경 | 기존 기록 | 결과의 범위 |
|---|---|---|---|
| B | Windows, Docker Desktop, Compose, SQLite | 개인 보고서의 자동 테스트 13개 통과 | Web/App 개발과 로컬 보안 시험, CI 구성 |
| C | Fedora, MariaDB | 개인 보고서의 PASS 18 / FAIL 0 | DB·운영 스크립트의 개인 환경 시험 |
| 민석 | Ubuntu/OpenNebula, QEMU VM 3대, MariaDB | [기능 시험 20건 PASS](../../submissions/minseok/evidence/functional-20261129T135425Z-5070.json), [통신 시험](../../submissions/minseok/evidence/security-groups.json), [백업·별도 복원 PASS](../../submissions/minseok/evidence/backup-restore-20261129_141508_e45811.json) | 실제 VM의 서비스 연결, 사용자 파일 격리, 접근제어, 데이터 복원 |

B의 13개와 C의 18개는 각자의 보고서에 기록된 수치다. 민석의 결과는 제출된 JSON으로 확인했다. 환경과 시험 내용이 달라 세 수치를 팀 통합 시험 수로 합산하지 않는다. 새 통합 코드의 로컬 시험과 VM 적용 후 시험도 각각 구분해서 기록한다.

## 3. 실행 소스와 이미지 대조

2026년 11월 30일 00:46 KST에 수집한 자료를 기준으로 확인했다. 원본 ZIP의 해시와 파일별 출처는 [실행 환경 기준 기록](../evidence/runtime-baseline.json)에 남겼다.

수집한 소스 17개 중 B의 원본과 달라진 파일은 두 개였다. 나머지 15개는 바이트 단위로 같았다.

| 변경 파일 | 통합본에 반영한 변경 | 이유 |
|---|---|---|
| [app/main.py](../app/main.py) | `AUTO_CREATE_SCHEMA`를 기본값 `0`으로 두고, 값이 `1`일 때만 테이블 생성 | DB를 미리 준비한 뒤 앱은 `SELECT`, `INSERT`, `DELETE` 권한으로 기동 |
| [tests/test_app.py](../tests/test_app.py) | 임시 SQLite를 사용하는 세 테스트에서 `AUTO_CREATE_SCHEMA=True` 설정 | 테스트용 DB는 각 시험이 직접 초기화 |

GitHub 게시 준비 과정에서는 루트의 개인 앱 테스트와 통합 앱 테스트를 함께 수집할 때 이름이 충돌하는 문제를 조정했다. 통합 쪽 `tests/__init__.py`를 추가하고 `tests/test_app.py`가 `team-integration/app/main.py`를 명시적으로 불러오도록 바꿨다. 위의 17개 소스 대조는 이 조정 전의 수집 기록이며, 앱 구현과 루트의 원본 테스트는 변경하지 않았다.

App의 `main.py`, `requirements.txt`와 Web의 HTML·CSS·JavaScript·Nginx 설정 두 파일을 합친 **7개 파일은 수집한 소스와 실행 중인 컨테이너의 파일이 모두 일치**했다. 이 결과는 선택한 파일의 내용 비교이며 전체 이미지 빌드 과정을 재현했다는 의미는 아니다.

B의 원본 Compose 설정은 로컬 SQLite 환경이고, 원본 배포 스크립트의 메모리·포트 설정도 현재 VM과 차이가 있다. 통합 작업에서는 실제 3-VM 환경에 맞춘 운영 절차를 사용한다. App/Web 소스를 다시 배포하거나 이미지를 새로 빌드하는 작업은 이번 운영 기능 적용에 포함하지 않았다.

## 4. 운영 기능을 통합하면서 바꾼 부분

| 기능 | 출처 | 통합본과 조정 내용 | 현재 상태 |
|---|---|---|---|
| DB 스키마·계정 정책 | C의 [schema.sql](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/db/schema.sql), [accounts.sql](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/db/accounts.sql), [DB 설정](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/db/zz-cloudvault.cnf) | [check_db.py](../ops/check_db.py)가 스키마·키·계정·권한 메타데이터를 조회한다. 현재 계정과 데이터를 유지하면서 정책을 점검한다. | 실제 VM의 DB 메타데이터 검사 21개 PASS |
| 로그인 실패·DB 접속 거부 탐지 | C의 [watch_login_fail.sh](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/ops/watch_login_fail.sh), [watch_db_denied.sh](https://github.com/euniii0224/cloud-vault/blob/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C/ops/watch_db_denied.sh) | [monitor.py](../ops/monitor.py)가 Docker 로그와 MariaDB의 실제 로그 저장 위치를 사용한다. 로그를 읽지 못한 경우 오류로 기록하고, 상태와 경고에는 원문·계정명을 저장하지 않는다. | 로그인 실패 6건·DB 접속 거부 1건에서 경고 생성. 원래 실행 결과를 재개 도구가 검증해 인용 |
| DB·파일의 짝지은 백업 | C의 DB·파일 백업 요구사항, 민석의 [backup_restore.py](../../submissions/minseok/ops/backup_restore.py) | [paired_backup.py](../ops/paired_backup.py)가 앱 쓰기를 잠시 멈추고 DB와 파일을 함께 백업한다. 오류가 나도 앱 시작과 상태 확인을 시도하며, 파일 목록·크기·해시가 맞는 백업만 완료로 기록한다. | DB·파일 2개 백업 COMPLETE, 재시작 후 상태 PASS, 재개 시 실제 백업 내용 재검증 PASS |
| 예약과 보관 | C의 주기적 운영 요구사항을 현재 Ubuntu 환경에 적용 | [systemd 설정](../deploy/systemd/)으로 모니터링을 매분 실행하고, 짝지은 백업은 매일 **03:00 KST**에 실행하도록 구성했다. 검증된 백업은 7일 기준으로 정리하되 최근 성공본 2개 이상을 보관한다. | 타이머 3개 active/enabled, 다음 백업 2026-11-30 03:00 KST. 이후 예약 실행은 별도 확인 대상 |
| 복원 검증 | 민석의 기존 별도 DB·볼륨 복원 시험 | 기존 복원 결과를 보존했다. 새 예약 백업 스크립트는 백업·무결성 확인·서비스 복구를 담당한다. | 기존 시험 PASS, 새 스크립트가 복원을 다시 수행한 것은 아님 |

게시용 `db/accounts.sql`에서는 설명 주석을 현재 통합 환경에 맞췄다. `AUTO_CREATE_SCHEMA=0`인 운영 앱은 `CREATE` 권한을 사용하지 않으며, 현재 짝지은 백업은 DB VM의 root 소켓 인증으로 덤프한다는 점을 명시했다. C 원본의 SQL 문과 예시용 자리표시자는 그대로 유지했다.

수집 당시에는 C의 DB/App 운영 스크립트 네 개가 해당 VM의 예상 설치 경로에 없었다. 이후 통합 운영 코드를 설치하고 실제 탐지 시험과 백업을 수행했다. 완료 감지 문제로 중단된 뒤 재개 실행이 기존 검사·백업을 검증하고 예약 작업을 등록해 PASS로 끝났다. 기존 설치는 DB 4개·App 3개·호스트 3개 파일이며, 재개 시 10개 파일의 해시를 확인했다. 탐지와 백업을 새로 반복하지 않았다는 사실도 원본 JSON의 `resume`에 남겼다.

## 5. 보안 검사 결과와 완료 기준

[검사 결과 요약](../evidence/scan-summary.json)에 기록한 App/Web 이미지 ID는 수집 당시 실행 중인 두 이미지와 각각 일치한다. App 보고서에는 **HIGH 53개 패키지·CVE 조합, 서로 다른 CVE 13개, CRITICAL 0개**가 있었다. 해당 HIGH 항목의 `FixedVersion` 값은 모두 비어 있었고 승인된 예외는 0개였다. 기존 게이트 코드를 이 보고서에 적용한 결과도 **FAILED**다. Web과 Python 패키지 결과에는 취약점 항목이 없었다.

이는 수집한 기존 보고서를 확인한 결과다. 새 취약점 검사를 수행한 기록이나 보안 게이트 승인으로 바꾸어 표시하지 않는다. 컨테이너 권한 제한과 통신 제어는 적용한 보호 조치로 설명하고, 남아 있는 검사 항목은 별도로 남긴다.

운영 통합 PASS는 [원본 결과 JSON](../evidence/team-integration-20261129T171902Z-04ad49.json)으로 확인했다. 실제 적용에는 DB 수정 번들 `c3f6476…`와 재개 도구 `21404efe…`를 사용했다. 최신 폴더의 완료 감지 수정은 로컬 시험을 거쳤으며, 수정된 전체 설치 절차를 실제 VM에 다시 적용한 것은 아니다. 버전은 [출처 기록](../provenance.json), 개인·로컬·실제 VM 검증의 범위는 [검증 결과](validation-results.md)에서 각각 확인할 수 있다.
