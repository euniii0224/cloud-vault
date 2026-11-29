# 실행 환경과 소스 재현 범위

## 현재 환경

민석이 VMware Ubuntu 안에 구축한 OpenNebula 실습 환경이다. `/dev/kvm`이 없는 조건에서 QEMU 소프트웨어 에뮬레이션을 사용했다. OpenNebula 템플릿의 `HYPERVISOR=kvm` 표기는 하드웨어 KVM 가속의 확인 결과와 구분한다.

| VM | CPU | 메모리 | 디스크 | 내부 주소 |
|---|---|---|---|---|
| `db-01` | 1 | 2 GiB | 10 GiB | `172.16.100.3` |
| `app-01` | 1 | 2 GiB | 12 GiB | `172.16.100.4` |
| `web-01` | 1 | 1 GiB | 8 GiB | `172.16.100.5` |

각 VM은 Ubuntu 24.04 계열이다. DB는 MariaDB 10.11.14, 앱·웹은 Docker 컨테이너로 실행된다. 현재 OpenNebula 호스트의 VMware NAT 주소는 `192.168.199.135`다. 이 주소는 Windows에서 SSH/SCP로 접속할 때 사용하며 DHCP에 따라 달라질 수 있다.

## 앱·웹 실행 설정

| 항목 | App | Web |
|---|---|---|
| 컨테이너 | `vault-app` | `vault-web` |
| 실행 사용자 | `storage` (UID 10001) | `nginx` |
| 포트 | `172.16.100.4:8000 → 8000` | `172.16.100.5:80 → 8080` |
| 메모리 제한 | 768 MiB | 256 MiB |
| CPU 제한 | 1 | 1 |
| PID 제한 | 128 | 64 |
| 루트 파일시스템 | 읽기 전용 | 읽기 전용 |
| capability | ALL 제거 | ALL 제거 |
| 권한 상승 | no-new-privileges | no-new-privileges |
| 저장소 | `vault-data:/data` | 없음 |
| 임시 쓰기 | `/tmp` tmpfs 64 MiB | `/tmp` tmpfs 128 MiB |

App VM의 `/root/vault/app.env`에는 `SECRET_KEY`, `DATABASE_URL`, `STORAGE_DIR`, `COOKIE_SECURE`, `AUTO_CREATE_SCHEMA`가 있다. 실제 값은 공개하지 않는다. 현재는 HTTP 실습이라 `COOKIE_SECURE=0`, 사전 생성한 DB를 사용하므로 `AUTO_CREATE_SCHEMA=0`이다.

Web의 `APP_UPSTREAM`은 `172.16.100.4:8000`이다. 이미지 ID와 주요 실행 설정은 [수집 기록](../evidence/runtime-baseline.json)에 있다. 이 기록에서 다르면 적용 스크립트가 멈추므로 변경한 이미지로 실수로 시험을 이어가지 않는다.

## 소스와 이미지의 관계

수집 당시 App VM의 Git 기준은 B의 `8f9b01a7e484dd8a8b875f271e48758d8b3f012f`다. 당시 변경된 파일은 `app/main.py`와 `tests/test_app.py` 두 개였다. 실제 앱 코드에는 테이블 자동 생성 옵션이 있고, 테스트에서만 이 옵션을 켜도록 했다. 이후 게시 준비 과정에서는 루트 테스트와 통합 테스트가 각각 해당 앱을 불러오도록 통합 테스트의 모듈 구분과 가져오기 방식을 정리했다. 앱 구현은 이 과정에서 바꾸지 않았다.

수집한 App 코드 2개와 Web 파일 5개는 실행 컨테이너의 파일과 바이트가 같았다. 검사 보고서의 이미지 ID도 실행 이미지와 같았다. 이는 선택한 파일과 이미지의 대조 결과다. Dockerfile의 기반 이미지 태그가 바뀔 수 있으므로 나중에 다시 빌드했을 때 같은 이미지 ID가 나온다는 보장은 아니다. 재빌드한 이미지는 새로 테스트하고 검사해야 한다.

현재 배포된 앱을 유지하는 통합 절차는 `ops/finish_integration.py`다. 이 스크립트는 이미지를 재빌드하거나 컨테이너를 교체하지 않는다. B의 루트 `compose.yaml`은 로컬 개발용 구성이며, 현재 3-VM 실환경의 재현 명령으로 사용하지 않는다.

## 로컬 코드 검증

Python 3.12에서 새 운영 코드의 단위 테스트를 실행한다.

```bash
cd team-integration
python3 -m unittest discover -s tests -p 'test_finish_integration.py' -v
python3 -m unittest discover -s tests -p 'test_check_db.py' -v
python3 -m unittest discover -s tests -p 'test_monitor.py' -v
python3 -m unittest discover -s tests -p 'test_paired_backup.py' -v
python3 -m unittest discover -s tests -p 'test_resume_after_backup.py' -v
python3 -m unittest discover -s tests -p 'test_resume_backup_verifier.py' -v
```

앱 테스트에는 별도 가상환경과 `app/requirements.txt`, `pytest`가 필요하다.

```bash
PYTHONPATH=app pytest -q tests/test_app.py tests/test_security_gate.py
```

게시 준비 시에는 저장소 루트에서 기존 GitHub Actions와 같은 테스트 명령을 별도 Python 가상환경으로 실행했다.

```bash
# 저장소 루트에서 실행
PYTHONPATH=app pytest -q
```

결과는 **126개 통과, subtest 83개 통과**다. 운영 코드 시험 100개, 루트 앱·보안 게이트 시험 13개, 통합 폴더의 앱·보안 게이트 시험 13개를 함께 실행했다. subtest는 이 시험에 포함된 세부 사례이므로 별도 기능 수처럼 더하지 않는다. 통합 테스트는 `team-integration/app/main.py`, 루트 테스트는 `app/main.py`를 각각 불러오는 것도 확인했다. [실행 기록](../evidence/local-ci-compatibility.json)과 [출력 로그](../evidence/local-ci-compatibility.log)를 남겼다.

이 결과는 로컬에서 테스트 단계의 호환성을 확인한 것이다. GitHub Actions 전체 실행이나 이미지 빌드·취약점 검사 통과를 뜻하지 않는다. 기존 루트 workflow의 이미지 빌드·검사는 루트 `app`과 `web`을 대상으로 한다. 실제 배포된 통합 이미지의 기록은 별도 실행·검사 증거로 확인한다.

새 운영 코드의 로컬 시험은 원격 명령을 모의 처리한 시험을 포함한다. 실제 VM의 SQL 실행, 로그 도착, 통신 규칙과 systemd 실행은 VM 적용 보고서로 확인한다. 취약점 검사는 원본 보안 게이트 정책을 유지하며 승인하지 않은 HIGH 항목을 자동 면제하지 않는다.
