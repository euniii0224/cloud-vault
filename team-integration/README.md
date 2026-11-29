# Cloud Vault 팀 통합본

**상태: PREPARING — 실행 소스 취합 및 운영 기능 적용 준비**

B의 앱과 C의 DB·운영 결과물을 민석의 OpenNebula 환경에 맞춰 통합하는 작업 공간이다. 개인 자료는 각자의 원본으로 보관하고, 여기에는 통합하면서 바꾼 코드와 새로 확인한 결과를 기록한다.

현재 VM 3대에서 서비스 연동, 기능 시험과 데이터 복원은 확인했다. 다음 단계는 실행 중인 소스를 수집하고 C의 운영 기능을 조정·검증하는 것이다.

## 관련 자료

- [민석 개인 결과](../submissions/minseok/README.md)
- [자료 출처와 적용 상태](docs/source-map.md)
- [B 원본 — `8f9b01a`](https://github.com/euniii0224/cloud-vault/tree/8f9b01a7e484dd8a8b875f271e48758d8b3f012f)
- [C 원본 — PartC의 `da36075`](https://github.com/euniii0224/cloud-vault/tree/da36075616fb3be97c41569466e55dc653175c2e/cloudvault-C)

원본은 위 커밋으로 고정해 출처를 남겼다. 통합용 수정본은 `PartA`의 이 폴더에서 별도로 관리한다.

## 통합 환경

민석이 구축한 **기존 OpenNebula VM 3대**를 사용한다. 한 대의 실습용 PC에서 VMware의 Ubuntu를 실행하고, OpenNebula가 QEMU로 세 VM을 관리하는 구성이다.

| VM | 주소 | 서비스 |
|---|---|---|
| `web-01` | `172.16.100.5` | Nginx 컨테이너, HTTP 80 |
| `app-01` | `172.16.100.4` | Flask/Gunicorn 컨테이너, TCP 8000, 파일 볼륨 `vault-data` |
| `db-01` | `172.16.100.3` | MariaDB, TCP 3306, 사용자·파일 메타데이터 |

서비스 경로는 Web → App → DB다. 같은 `172.16.100.0/24` 안에서 보안 그룹으로 VM별 인바운드 통신을 제한하고, 관리 SSH는 `172.16.100.1`에서 허용한다. [실제 규칙과 통신 시험](../submissions/minseok/evidence/security-groups.json)을 함께 보관했다.

## 통합에 앞서 확보한 결과

아래는 민석이 현재 환경에서 수행한 개인 검증이다. 통합 변경을 적용한 뒤에는 변경한 기능의 결과를 추가로 남긴다.

| 항목 | 결과 | 기록 |
|---|---|---|
| Web/App/DB 연동 | Health Check 통과 | [서비스 기록](../submissions/minseok/evidence/service-validation.json) |
| 계층 간 접근제어 | App→DB 3306, Web→App 8000 허용; Web→DB 3306, DB→App 8000 차단 | [통신 시험](../submissions/minseok/evidence/security-groups.json) |
| 기능·인증·인가 | 20건 통과 | [기능 시험](../submissions/minseok/evidence/functional-20261129T135425Z-5070.json) |
| DB·파일 복원 | 사용자 3명·파일 2개로 별도 복원 및 무결성 검증 통과 | [복원 시험](../submissions/minseok/evidence/backup-restore-20261129_141508_e45811.json) |
| 기존 앱 재시작 후 동작 | 로그인·다운로드 및 파일 내용 확인 | 같은 복원 시험 기록 |

초기 서비스 기록에 남아 있는 기능·복원 시험 항목은 이후 두 PASS 보고서에서 완료됐다. 전체 진행 상태는 [개인 최종 요약](../submissions/minseok/evidence/completion-summary.json)에 연결했다.

## 진행할 작업

1. **실행 소스 수집:** App VM의 실제 코드 변경분, 이미지 ID와 비밀값을 제외한 실행 설정을 모아 B 원본과 비교한다.
2. **C 운영 기능 조정:** DB 점검, 백업 예약·보관, DB 접속 거부와 로그인 실패 탐지를 현재 Ubuntu VM에 맞춘다. 기존 계정과 데이터를 유지할 수 있도록 설치·점검·복원 절차를 검토한다.
3. **통합용 코드 정리:** 수정 이유와 원본 경로를 남기고, [변경 요구사항](docs/source-map.md)에 따라 필요한 부분을 적용한다.
4. **변경 후 검증:** 서비스 연결 상태와 추가한 운영 기능을 실제 VM에서 시험하고, 통합 코드 버전과 결과를 함께 기록한다.

현재는 결과 JSON과 백업 스크립트를 확보한 단계다. 실행 소스 수집과 C 운영 기능의 실환경 검증이 끝나면 통합 상태를 갱신한다.

## 남은 과제와 실습 범위

취약점 검사 결과는 **HIGH 53건 / CRITICAL 0건**, 보안 게이트는 **FAILED**다. 이 항목은 기능·복원 시험과 별도로 남은 보안 과제로 관리한다.

현재 환경은 단일 실습용 PC·QEMU·동일 서브넷·HTTP 구성이다. VLAN·서브넷 분리, HTTPS, 고가용성과 외부 장비 재해복구는 후속 과제다. 복원 시험에서는 새 DB와 볼륨의 데이터 일치를 확인했으며, 복원 데이터를 연결한 새 서비스의 기동은 아직 시험하지 않았다.

공유하는 자료는 소스, 비밀값을 제외한 설정과 검증 기록이다. 실제 인증정보, DB 덤프와 사용자 업로드 파일은 개인 VM에 보관한다.
