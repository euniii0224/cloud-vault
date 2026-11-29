# Cloud Vault 팀 통합본

**운영 통합 검증: PASS · 완료 시각: 2026년 11월 30일 02:21:56 KST**

B의 Web/App, C의 DB·운영 설계와 김민석의 OpenNebula 구축 결과를 VM 3대에서 연결했다. DB 정책, 계층 간 통신, 로그 탐지, DB·파일 백업과 운영 타이머를 검증했으며, 결과는 [실제 VM 실행 보고서](evidence/team-integration-20261129T171902Z-04ad49.json)에 남겼다.

**이미지 보안 게이트는 FAILED다.** 수집한 검사 결과의 HIGH 53건, CRITICAL 0건, 승인 예외 0건을 그대로 유지한다. 운영 기능의 통합 성공과 남아 있는 취약점 검토는 각각 기록한다.

## 먼저 볼 자료

- [최종 검증 결과와 근거](docs/validation-results.md)
- [팀원별 원본·환경·통합 변경 사항](docs/source-map.md)
- [현재 실행 환경과 재현 범위](docs/runtime.md)
- [적용·상태 확인·GitHub 반영 순서](docs/runbook.md)
- [백업·로그 운영 방법](docs/operations.md)
- [DB 조회 결과 처리 오류와 수정](docs/db-json-fix.md)
- [백업 완료 감지 오류와 재개](docs/backup-completion-fix.md)
- [김민석 개인 검증 기록](../submissions/minseok/README.md)

## 통합 구성

| 구분 | 주소 | 역할 |
|---|---|---|
| OpenNebula 호스트 | `172.16.100.1` | VM 관리, 운영 스크립트 실행, 백업 보관 |
| `web-01` | `172.16.100.5` | Nginx, HTTP 80 |
| `app-01` | `172.16.100.4` | Flask/Gunicorn, TCP 8000, 파일 볼륨 |
| `db-01` | `172.16.100.3` | MariaDB, TCP 3306, 계정·파일 메타데이터 |

한 PC의 VMware Ubuntu에서 OpenNebula가 QEMU로 VM을 관리한다. 서비스 요청은 Web → App → DB로 전달한다. 세 VM은 같은 서브넷을 사용하며, 보안 그룹으로 필요한 인바운드 연결을 허용했다. 환경과 이미지 ID는 [실행 환경 기록](docs/runtime.md)에서 확인할 수 있다.

## 확인한 결과

| 항목 | 결과 | 근거 |
|---|---|---|
| DB 정책 | 스키마·계정·권한 등 21개 검사 PASS | 통합 보고서 `database_policy` |
| 계층 간 통신 | App→DB와 Web→App 허용, Web→DB와 DB→App 차단 | 통합 보고서의 통신 검사 4개 |
| 로그인 실패 탐지 | HTTP 401 응답 6회, 실패 로그 6건, 경고 생성 | `login_failure_detection` |
| DB 접속 거부 탐지 | 인증 거부 1045 확인, 새 로그 1건, 경고 생성 | `database_denial_detection` |
| 백업 | DB와 파일 2개를 함께 백업, 무결성 재검증 PASS | `new_paired_backup`, `existing_backup_revalidation` |
| 앱 재시작 | 백업 후 서비스 상태와 최종 Web→App→DB 점검 PASS | `post_restart_health`, `post_apply_service` |
| 예약 작업 | App·DB 모니터와 백업 타이머 3개 모두 `active/enabled` | 통합 보고서의 타이머 속성 |
| 실행 소스 대조 | 주요 파일 7개 일치, 설치된 운영 파일 10개 해시 확인 | `selected_runtime_source_files`, `installed_operations_hashes` |

위 항목의 원본은 [VM 실행 보고서](evidence/team-integration-20261129T171902Z-04ad49.json)다. 탐지 시험과 백업은 원래 실행에서 수행했고, 재개 실행은 그 기록과 실제 백업 파일을 검증한 뒤 나머지 작업을 마쳤다. 백업 중 앱 정지 요청부터 재시작 후 상태 확인까지는 **50.63초**였으며, 복원 RTO로 측정한 값은 아니다.

기존 [기능·인증·인가 시험 20건](../submissions/minseok/evidence/functional-20261129T135425Z-5070.json)과 [별도 DB·볼륨 복원 시험](../submissions/minseok/evidence/backup-restore-20261129_141508_e45811.json)은 개인 제출 시점의 결과로 보존한다. 운영 코드의 앞선 [로컬 시험 기록 100개](evidence/local-test-summary.json)는 관련 시험 55개를 새로 실행하고 이전 결과 45개를 유지한 기록이다. 이후 게시 준비 과정에서 루트 CI와 같은 `PYTHONPATH=app pytest -q`를 실행해 **126개 테스트와 83개 하위 검사가 통과**했다. 운영 코드 100개와 루트 앱 13개·통합 앱 13개를 함께 실행한 결과이며, [CI 호환 검증 기록](evidence/local-ci-compatibility.json)과 [실행 로그](evidence/local-ci-compatibility.log)를 별도로 보관했다. 이 로컬 시험과 실제 VM 시험은 구분한다.

## 원본 보존과 통합 변경

통합 산출물은 별도 `Integration` 브랜치의 `team-integration/`에 게시하도록 구성했다. GitHub 반영 대상은 이 브랜치이며, 업로드한 파일과 커밋은 저장소에서 확인한다. B의 `main` 기준 원본, C의 `PartC`, 김민석의 `PartA+`와 `submissions/minseok`는 각각의 제출 기록으로 남긴다. 개인 문서의 과거 통합 예정 설명도 당시 기록이며, 이후 적용 결과는 이 폴더에서 관리한다.

`app`, `web`, `security`는 수집한 실행 소스다. `db`에는 C의 스키마·계정 예제와 Ubuntu용 설정 참고본이 있고, `ops`와 `deploy/systemd`에는 현재 환경에 맞춘 운영 코드가 있다. 주요 조정 사항은 다음과 같다.

- 앱의 `AUTO_CREATE_SCHEMA` 옵션으로 테스트용 DB 초기화와 운영 DB 기동을 구분했다. 운영 계정의 권한은 `SELECT`, `INSERT`, `DELETE`로 유지했다.
- DB 정책은 메타데이터 조회로 확인하고, 기존 계정과 데이터를 변경하는 시험을 피했다.
- Docker 로그와 MariaDB journal을 사용해 실제 로그인 실패·접속 거부를 탐지했다.
- 앱 쓰기를 잠시 멈춘 상태에서 DB와 파일을 함께 백업하고, 앱 재기동과 무결성을 확인했다.
- 모니터링은 1분 간격, 백업은 매일 03:00 한국 시간으로 예약했다. 완료 보고서에는 다음 백업 시각이 2026년 11월 30일 03:00 KST로 기록됐다. 이후 예약 실행의 성공은 별도 상태 기록으로 확인해야 한다.

실제 적용에는 DB 수정 번들 `c3f6476…`와 재개 도구 `21404efe…`를 사용했다. 당시 전달한 [DB 수정 번들 원본 ZIP](evidence/executed-dbfix-bundle.zip)을 바이트 그대로 보관했다. 이 폴더의 최신 `finish_integration.py`에는 완료 감지 수정도 포함되지만, 수정된 전체 설치 절차를 VM에 다시 적용한 것은 아니다. 실행 버전은 [출처 기록](provenance.json)과 [검증 결과](docs/validation-results.md)에 구분했다.

## 남은 범위

[취약점 검사 요약](evidence/scan-summary.json)의 HIGH 53건은 패키지/CVE 조합 수이며, 서로 다른 CVE는 13개다. 이 수치는 기존 보고서를 확인한 결과로, 통합 마무리 과정에서 취약점 검사를 새로 실행한 것은 아니다.

현재 서비스는 HTTP와 단일 PC를 사용한다. HTTPS, VLAN·서브넷 분리, 고가용성, 외부 장비 복구는 이후 과제다. 기존 복원 시험은 별도 DB·볼륨의 데이터 일치를 확인한 범위이며, 복원 데이터를 연결한 새 서비스의 기동 시험까지 포함하지 않는다.

실제 DB 비밀번호, 앱 비밀키, DB 덤프와 업로드 파일은 개인 환경에 보관한다. 저장소에는 소스·설정 예제와 비밀값을 제외한 결과만 포함한다.
