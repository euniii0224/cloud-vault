# 운영 방법

2026년 11월 30일 02:21:56 KST의 [통합 결과](../evidence/team-integration-20261129T171902Z-04ad49.json)에서 App·DB 모니터와 백업 타이머 3개가 모두 `active/enabled`로 확인됐다. 아래 내용은 그 환경의 운영 절차다. 완료된 통합을 다시 적용할 필요 없이 상태 확인 명령으로 점검할 수 있다.

## 1. 로그 탐지

App VM과 DB VM의 `/opt/cloudvault-team/monitor.py`를 systemd 타이머가 1분 간격으로 실행하도록 구성했다. 실제 시험에서는 로그인 실패 6건과 DB 접속 거부 1건을 탐지해 각각 경고가 생성됐다. 운영용 기준 상태는 시험용 상태와 분리해 생성했다.

| 위치 | 확인하는 내용 | 경고 조건 |
|---|---|---|
| App VM | `vault-app`의 Docker 로그 | 최근 300초의 `action=login_failed` 기록이 5개 이상 |
| DB VM | MariaDB의 현재 로그 설정 | 마지막 확인 이후 새 `Access denied` 기록 발생 |

App 탐지는 임계값을 처음 넘었을 때 경고하고, 실패 수가 줄어든 것이 확인되면 다시 경고할 수 있는 상태가 된다. DB 탐지는 첫 실행에서 기준 위치를 저장한 뒤 새 기록을 읽는다. 로그를 읽지 못한 경우에는 0건으로 처리하지 않고 실패한다.

각 VM의 결과 위치:

```text
/var/log/cloudvault-team/alerts.jsonl
/var/lib/cloudvault-team/app-monitor.json  # App VM
/var/lib/cloudvault-team/db-monitor.json   # DB VM
```

경고에는 시각, 종류, 건수와 이벤트 ID를 남긴다. 로그 원문, 입력한 아이디와 비밀번호는 경고 파일에 복사하지 않는다. 설치 중 탐지 시험은 별도 `probe-*.jsonl`에 기록한다.

App VM에서 확인:

```bash
systemctl status cloudvault-team-monitor@app.timer --no-pager
python3 /opt/cloudvault-team/monitor.py --role app --check
```

DB VM에서 확인:

```bash
systemctl status cloudvault-team-monitor@db.timer --no-pager
python3 /opt/cloudvault-team/monitor.py --role db --check
python3 /opt/cloudvault-team/check_db.py
```

기존 journal이 삭제돼 저장한 위치를 찾지 못하면 `JOURNAL_CURSOR_UNAVAILABLE`로 멈춘다. 로그 손실 원인을 확인한 뒤 `--reset-baseline`을 사용하면 그 시점부터 새 기준을 잡는다. 파일 로그를 쓰는 환경에서는 파일 교체·크기 감소를 감지하지만 이미 지워진 이전 파일의 미확인 기록까지 복구하지는 못한다.

## 2. DB와 파일을 짝지어 백업

OpenNebula 호스트의 `cloudvault-team-backup.timer`는 매일 **03:00 Asia/Seoul**에 실행하도록 설정했다. 완료 보고서에 기록된 다음 시각은 **2026년 11월 30일 03:00 KST**다. 이 기록은 예약 등록 확인이며, 이후 예약 실행의 성공 여부는 백업 상태와 서비스 기록으로 확인한다. 해당 시각에 호스트가 꺼져 있었다면 다음 시작 직후 놓친 백업을 실행하지 않는다. 발표 중 갑자기 앱이 멈추는 일을 피하기 위해 `Persistent=false`로 설정했다.

백업 순서:

1. 현재 이미지, 볼륨과 DB 상태를 확인한다.
2. 앱을 멈추고 DB의 파일 목록과 볼륨의 파일을 대조한다.
3. DB 덤프와 파일 아카이브를 함께 저장한다.
4. 앱을 다시 시작하고 Web→App→DB 상태를 확인한다.
5. 파일 목록·크기·권한·해시와 아카이브를 검사한 뒤 완료 표시를 남긴다.

동시에 두 백업이 실행되지 않도록 잠금을 사용한다. 앱 중단 이후 오류가 나도 재기동을 시도한다. 이 구성은 앱이 사용자 데이터의 쓰기를 담당한다는 전제로 사용한다. 백업 중 관리자가 DB나 볼륨을 직접 수정하는 작업은 별도로 조정해야 한다.

상태 확인은 **OpenNebula 호스트**에서 한다. 아래 명령은 백업을 새로 실행하지 않는다.

```bash
sudo cat /var/lib/cloudvault-team/backup-status.json
systemctl list-timers cloudvault-team-backup.timer --no-pager
```

새 백업을 수동으로 만들 필요가 있을 때 다음 명령을 사용한다. 백업 중에는 앱이 잠시 멈춘다.

```bash
sudo systemctl start cloudvault-team-backup.service
```

이번 검증의 백업 `20261129T164846Z-d09bb3`는 DB와 파일 2개를 함께 보관했고, 재개 과정에서 실제 파일과 manifest를 다시 확인했다. 앱 정지 요청부터 재시작 후 상태 확인까지 50.63초가 걸렸다. 이 값은 데이터 복원 시간이나 RTO가 아니다. [백업 검증 결과](validation-results.md#4-백업과-재시작)에서 세부 범위를 확인할 수 있다.

백업 경로는 `/var/lib/cloudvault-team/backups/<실행 ID>/`다. 폴더 권한은 0700, 파일 권한은 0600이다. DB 덤프에는 비밀번호 해시 등 사용자 데이터가 포함되므로 백업 자체를 GitHub에 올리지 않는다.

검증된 완료 백업은 7일 보관하되 최근 2개는 유지한다. 불완전한 백업, 해시가 다른 파일, 관련 없는 경로는 자동 삭제하지 않는다. 백업 용량 한도는 파일 1개 25 MiB, 총 파일 데이터 1 GiB, DB 덤프 64 MiB다. 실습 규모를 넘으면 한도를 검토하고 조정한다.

이번 자동화는 백업만 수행한다. 기존 [민석의 복원 시험](../../submissions/minseok/ops/backup_restore.py)은 DB와 볼륨을 별도 대상으로 복원하는 절차로 보관한다. 새 백업의 운영 데이터 복원은 자동으로 실행하지 않는다.

## 3. 예약 작업 중지

App VM:

```bash
systemctl disable --now cloudvault-team-monitor@app.timer
```

DB VM:

```bash
systemctl disable --now cloudvault-team-monitor@db.timer
```

OpenNebula 호스트:

```bash
sudo systemctl disable --now cloudvault-team-backup.timer
```

타이머를 중지해도 기존 앱과 DB, 저장한 백업은 남는다. 이미 진행 중인 백업 서비스는 타이머 중지와 별개로 완료될 수 있다.

## 참고한 동작 명세

- [MariaDB Error Log](https://mariadb.com/docs/server/server-management/server-monitoring-logs/error-log)
- [Docker logs](https://docs.docker.com/reference/cli/docker/container/logs/)
- [systemd timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)
- [journalctl](https://www.freedesktop.org/software/systemd/man/255/journalctl.html)
