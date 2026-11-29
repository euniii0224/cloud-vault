# 실행 환경

## VM 구성

| 계층 | 환경 | 용도 |
|---|---|---|
| 물리 장비 | Windows + VMware Workstation 17 Player | 실습용 실습용 PC |
| OpenNebula 프런트엔드/컴퓨트 | Ubuntu VM, 4 vCPU, 약 15.6 GiB RAM | miniONE, VM 관리, QEMU 실행 |
| DB VM | Ubuntu 24.04 계열, 1 vCPU, 2 GiB RAM, 10 GiB 디스크 | MariaDB |
| App VM | Ubuntu 24.04 계열, 1 vCPU, 2 GiB RAM, 12 GiB 디스크 | Docker / Flask / Gunicorn |
| Web VM | Ubuntu 24.04 계열, 1 vCPU, 1 GiB RAM, 8 GiB 디스크 | Docker / Nginx |

상위 Ubuntu에서 OpenNebula를 운영하고, 그 안에 서비스 VM 3대를 생성했다. 각 VM은 별도의 게스트 OS를 가지며 같은 실습용 PC의 자원을 사용한다. 가상화는 QEMU 소프트웨어 에뮬레이션으로 진행했다.

## 주소와 통신

| 대상 | 주소 | 용도 |
|---|---|---|
| 상위 Ubuntu `ens33` | `192.168.199.135/24` | Windows에서 접속하는 주소. DHCP에 따라 변경될 수 있음 |
| 내부 브리지 `minionebr` | `172.16.100.1/24` | 관리 SSH와 실습 브라우저의 출발지 |
| `db-01` / VM 1 | `172.16.100.3` | MariaDB TCP 3306 |
| `app-01` / VM 2 | `172.16.100.4` | App TCP 8000 |
| `web-01` / VM 3 | `172.16.100.5` | HTTP 80 → Web 컨테이너 8080 |

초기 시험에 사용했던 Alpine `test-vm-01`(VM 0, `172.16.100.2`)은 종료 상태로 보관했다.

```mermaid
flowchart TD
    Browser["상위 Ubuntu 브라우저 · 172.16.100.1"] -->|"HTTP 80"| Web["web-01 · 172.16.100.5"]
    Web -->|"TCP 8000"| App["app-01 · 172.16.100.4"]
    App -->|"TCP 3306"| DB["db-01 · 172.16.100.3"]
    App --> Files["vault-data · 업로드 파일"]
    Web -. "3306 차단 확인" .-> DB
```

## DB와 컨테이너 설정

- MariaDB 10.11.14를 사용했다. DB는 `cloudvault`, 테이블 엔진은 InnoDB, 문자 정렬 규칙은 `utf8mb4_unicode_ci`다.
- `vault@172.16.100.4` 계정에 `SELECT`, `INSERT`, `DELETE`를 부여했다. 테이블 생성은 관리 작업으로 분리하고 앱에 `AUTO_CREATE_SCHEMA=0`을 설정했다.
- HTTP 실습을 위해 `COOKIE_SECURE=0`을 사용했다. 비밀번호와 앱 비밀키는 개인 파일에서 주입한다.
- App/Web 컨테이너에는 일반 사용자 실행, 읽기 전용 루트 파일시스템, capability 제거와 `no-new-privileges`를 적용했다. 통합 단계에서 현재 실행 설정을 수집해 저장소의 코드와 대조할 예정이다.

## 보안 그룹

| 대상 | 그룹 ID | 인바운드 허용 |
|---|---|---|
| 공통 | 100 | 관리 호스트 `.1` → TCP 22 |
| DB | 100, 101 | App `.4` → TCP 3306 |
| App | 100, 102 | Web `.5` → TCP 8000 |
| Web | 100, 103 | 관리 호스트 `.1` → TCP 80 |

위 규칙은 서비스 VM 3대의 NIC에 적용했다. 세 VM은 같은 서브넷에 있고, 공통 아웃바운드는 허용한다. [규칙과 통신 시험 결과](evidence/security-groups.json)에서 적용 대상과 허용·차단 결과를 확인할 수 있다.

## 접속과 문제 해결 기록

웹사이트는 상위 Ubuntu의 브라우저에서 `http://172.16.100.5`로 접속했다. 결과 파일을 Windows로 옮길 때는 상위 Ubuntu 주소와 `msk` 계정으로 SCP를 사용했다.

초기에는 외부 IP 통신은 됐지만 DNS 조회가 실패했다. 외부 DNS 주소를 지정해 진행했으며, 브리지 DNS의 근본 원인은 추가 확인이 필요하다.
