# 현재 VM에 통합 운영 기능 적용하기

## 실행 위치

OpenNebula를 관리하던 `msk@mskpc` 터미널에서 실행한다. `root@localhost`로 접속한 개별 VM 터미널에서는 이 절차를 실행하지 않는다.

`team-integration` 폴더 전체와 `bundle-manifest.json`이 필요하다. 배포 ZIP을 사용할 때는 새 작업 폴더에 풀어 기존 개인 자료를 보관한다. ZIP 최상위의 `team-integration` 폴더를 그대로 사용한다.

## 이미 완료된 환경

현재 환경에서는 `20261129T171902Z-04ad49` 재개 실행의 `TEAM_INTEGRATION_PASS`를 [원본 JSON](../evidence/team-integration-20261129T171902Z-04ad49.json)으로 확인했다. 완료 시각은 2026년 11월 30일 02:21:56 KST다. 결과를 정리하기 위해 전체 적용을 반복할 필요는 없다. 백업 완료 감지 오류와 전용 재개 도구는 [수정 기록](backup-completion-fix.md)에 설명했다. 아래 전체 적용 절차는 기록된 이미지·주소·계정·키·컨테이너 구성을 이미 갖춘 환경의 계획된 적용을 위한 것이다. 새 빈 VM을 만드는 설치 도구는 아니며, 상태만 확인할 때는 `--check`를 사용한다.

## 적용 명령

```bash
sudo -v
python3 /home/msk/cloudvault-team-stage/team-integration/ops/finish_integration.py --apply
```

위 경로는 ZIP을 `/home/msk/cloudvault-team-stage`에 푼 경우다. 다른 위치에 풀었다면 스크립트 경로를 맞춘다. 전체 적용은 현재 상태 확인부터 순서대로 진행한다.

1. 배포 파일 해시와 현재 앱·웹 이미지, 주요 소스 파일을 확인한다.
2. DB 메타데이터, 로그 저장 위치, 계층 간 통신을 확인한다.
3. 통합용 운영 파일과 systemd 유닛을 설치한다.
4. 존재하지 않는 계정으로 웹 로그인 6회와 DB 접속 1회를 시도해 접속 거부와 경고 기록을 확인한다.
5. DB·파일을 함께 백업하고 앱 재기동 후 연결 상태를 확인한다.
6. 탐지와 백업 예약 작업을 활성화하고 결과 파일을 만든다.

백업 단계에서는 앱이 잠시 멈춘다. 서비스 재기동까지 확인한 뒤 다음 단계로 넘어간다. 이번 백업에서 앱 정지 요청부터 재시작 후 상태 확인까지는 50.63초였으며, 복원 시간이나 다음 실행의 소요 시간을 보장하는 값은 아니다. 가능하면 이 단계가 끝날 때까지 파일 업로드 작업을 멈춘다.

상태 확인만 필요한 경우 `--apply` 대신 `--check`를 사용한다. 이 경우 설치, 접속 실패 시험, 백업과 예약 등록은 수행하지 않는다.

## 정상 완료

```text
TEAM_INTEGRATION_PASS
SECURITY_GATE: FAILED (HIGH 53, no approved exceptions)
RESULT: /home/msk/cloudvault-evidence/team-integration-....json
SHARE_RESULT: /home/msk/cloudvault-evidence/team-integration-result-....zip
```

첫 줄은 이번 운영 통합 시험의 결과다. 둘째 줄은 기존 이미지 취약점 검사 상태다. 통합 완료 기록과 보안 잔여 과제를 각각 남긴다.

`SHARE_RESULT`의 ZIP을 전달하면 실제 VM의 적용 결과를 확인할 수 있다. 이 ZIP에는 비밀값을 제외한 결과 JSON만 들어 있다. DB 덤프나 업로드 파일이 든 백업 폴더는 함께 전달하지 않는다.

Windows PowerShell에서 결과를 받는 예시:

```powershell
scp "msk@192.168.199.135:/home/msk/cloudvault-evidence/team-integration-result-*.zip" "$env:USERPROFILE\Downloads"
```

## 중단됐을 때

```text
INTEGRATION_STOPPED: 단계 이름
ERROR_TYPE: 오류 종류
ERROR_CODE: 오류 코드
RESULT: 결과 JSON 경로
```

이 네 줄과 결과 JSON을 확인한다. `last_check`가 있으면 DB 정책이나 로그 확인이 실패한 이유가 들어 있다. 비밀번호를 바꾸거나 검사를 끄고 다시 실행하기 전에 실패한 항목부터 확인한다.

통합용 파일은 `/opt/cloudvault-team`에 설치한다. 기존 앱 코드, 컨테이너 이미지, DB 계정, C의 원본 스크립트와 cron은 수정하지 않는다. 실패 뒤에도 이미 설치한 통합 파일은 남는다. 이번 실행이 변경한 타이머 상태는 원래 상태로 돌리려고 시도하고, 백업 중이었다면 앱 복구 결과를 기록한다.

`failure_service_recovery`가 `FAILED_REQUIRES_ATTENTION`이면 먼저 App VM의 `vault-app` 상태와 Web health를 확인한다. 해당 결과를 성공으로 표시하지 않는다.

## GitHub 반영 순서

실제 VM 보고서 확인을 마친 통합본이다. 개인 제출 시점의 `PartA+`를 기준으로 별도 `Integration` 브랜치를 만들고, 이 `team-integration` 폴더를 반영한다. GitHub 웹 업로드 화면에서는 대상 브랜치가 `Integration`인지, 압축을 푼 폴더의 `team-integration/...` 경로가 유지되는지 확인한다. 단계별 방법은 [GitHub 게시 안내](github-handoff.md)에 정리했다. 개인 브랜치의 원본은 그대로 보관한다.

권장 커밋 제목:

```text
3계층 서비스와 운영 기능 통합 및 검증 결과 정리
```

`main`, `PartC`, `submissions/minseok`의 개인 원본은 그대로 둔다. 통합 결과 설명에는 실행한 번들의 ID와 보고서 파일명을 연결한다. 아직 실행하지 않은 시험은 통과로 적지 않는다.
