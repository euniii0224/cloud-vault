# 김민석 — OpenNebula 구축 및 검증 결과

처음 맡은 역할은 A의 클라우드 인프라 구축이었다. 실습을 진행하면서 VM 생성부터 Web/App/DB 연동, 접근제어와 백업·복원 검증까지 수행했다. 앱은 [B 담당의 원본](https://github.com/euniii0224/cloud-vault/tree/8f9b01a7e484dd8a8b875f271e48758d8b3f012f)을 사용하고, 현재 VM 환경에 필요한 설정을 조정했다.

**개인 실습의 기능·운영 검증은 완료했다.** 팀원 운영 기능을 추가로 반영하는 [팀 통합본](../../team-integration/README.md)은 준비 중이다.

## 자료

- [실행 환경과 구성](ENVIRONMENT.md)
- [기능 테스트 결과 — 20/20 PASS](evidence/functional-20261129T135425Z-5070.json)
- [보안 그룹과 VM 간 통신 시험](evidence/security-groups.json)
- [DB·파일 백업 및 별도 복원 결과](evidence/backup-restore-20261129_141508_e45811.json)
- [최종 상태 요약](evidence/completion-summary.json)
- [원본 파일 해시와 보존 위치](provenance.json)

## 수행 내용

1. OpenNebula에 Ubuntu 기반 `db-01`, `app-01`, `web-01`을 생성했다. 각 VM의 SSH 접속, 저장 공간과 인터넷 연결을 확인했다.
2. DB VM에 MariaDB를 설치하고 `cloudvault` DB와 `users`, `files` 테이블을 만들었다. App VM 전용 `vault` 계정에는 `SELECT`, `INSERT`, `DELETE` 권한을 부여했다.
3. B의 Web/App을 각각의 VM에 배포했다. 최소 권한 DB 계정으로 앱이 시작되도록 테이블 자동 생성 여부를 설정할 수 있게 조정했다.
4. OpenNebula 보안 그룹으로 Web→App 8000, App→DB 3306 통신을 허용했다. Web→DB와 DB→App의 지정 포트 연결은 차단되는지 확인했다.
5. Web 주소를 통해 기능·인증·인가 테스트 20건을 수행했다. 브라우저에서도 회원가입, 로그인, 파일 업로드와 다운로드를 확인했다.
6. 앱의 쓰기를 멈춘 동안 DB와 파일을 함께 백업했다. 새 DB와 Docker 볼륨에 복원해 데이터가 같은지 비교하고, 기존 앱을 재시작한 뒤 파일 다운로드를 다시 확인했다.

## 검증 결과

| 항목 | 결과 | 기록 |
|---|---|---|
| Web→App→DB 연동 | PASS | `service-validation.json` |
| VM 간 접근제어 | 허용 2개·차단 2개 확인 | `security-groups.json` |
| 앱 기능·인증·인가 | 20개 PASS | `functional-*.json` |
| DB 복원 | 복원 DB의 재덤프와 원본 백업 SHA-256 일치 | `backup-restore-*.json` |
| 파일 복원 | 내용 해시·크기·소유권·권한 일치 | `backup-restore-*.json` |
| 기존 앱 재시작 후 동작 | 로그인·다운로드 및 파일 내용 확인 | `backup-restore-*.json` |
| 보안 게이트 | **FAILED — HIGH 53건 / CRITICAL 0건** | `service-validation.json` |

백업 시점의 데이터는 **사용자 3명, 파일 2개**였다. 앱 정지 시작부터 재시작 후 헬스 확인까지는 **63.14초**로 기록됐다. 이는 이번 백업 중 앱을 멈춘 구간의 측정값이며 전체 시스템 복구 시간(RTO)은 측정하지 않았다.

초기 `service-validation.json`의 `remaining`에는 당시 진행 전이던 기능·복원 시험이 적혀 있다. 이후 두 시험을 완료했고, [completion-summary.json](evidence/completion-summary.json)에 후속 결과를 연결했다. 초기 기록도 그대로 남겨 작업 순서를 확인할 수 있게 했다.

## 백업·복원 스크립트

[backup_restore.py](ops/backup_restore.py)는 이번 실습에서 실행한 파일이다. OpenNebula 프런트엔드의 `msk` 계정에서 사용하며, 기존 `oneadmin` SSH 키와 개인 인증 파일, 기능 시험에서 만든 검증용 파일이 필요하다.

백업 중에는 기존 앱을 잠시 정지했다가 다시 시작한다. 복원 대상은 새 이름으로 만든 DB와 볼륨이며, 원본 백업과 복원 데이터의 일치를 확인한다. DB 덤프, 파일 백업과 테스트 계정 비밀번호는 개인 VM에 보관한다.

## 실습 범위와 후속 과제

- **환경:** 한 대의 실습용 PC에서 QEMU 소프트웨어 에뮬레이션으로 실행했다. KVM 가속, 고가용성, 다른 물리 장비로의 재해복구와 성능 시험은 수행하지 않았다.
- **네트워크:** 같은 `172.16.100.0/24`에서 역할별 인바운드 규칙을 적용했다. 아웃바운드는 허용하며, 접속은 HTTP를 사용한다. VLAN·서브넷 분리와 HTTPS는 후속 과제다.
- **보안:** 잔여 HIGH 53건에 대한 검토가 남아 있고, 예외 승인은 추가하지 않았다.
- **복구:** 이번 시험은 별도 DB·볼륨의 데이터 무결성과 기존 서비스 재시작까지 확인했다. 복원 데이터를 새 앱에 연결하는 전체 서비스 복구 시험은 남아 있다.
- **팀 통합:** C의 자동 백업·로그 탐지 등 운영 기능은 현재 VM에 맞춰 적용 범위를 정하고 검증할 예정이다.
