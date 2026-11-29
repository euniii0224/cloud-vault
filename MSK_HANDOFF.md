# PartA — 민석 개인 결과와 팀 통합 안내

`PartA` 브랜치에 OpenNebula 실습 결과와 통합 준비 자료를 정리했다. 팀원의 원본은 `main`과 `PartC`에 두고, 개인 기록은 `submissions/`, 통합 작업은 `team-integration/`에서 관리한다.

**개인 실습은 기능·접근제어·백업 및 복원 검증까지 완료했다. 팀 통합본은 PREPARING 상태다.**

## 문서 바로가기

| 확인할 내용 | 문서 |
|---|---|
| 수행한 작업과 테스트 결과 | [민석 개인 결과](submissions/minseok/README.md) |
| VM 사양, 주소, DB 및 보안 그룹 설정 | [실행 환경](submissions/minseok/ENVIRONMENT.md) |
| 팀원별 원본 자료 | [개인 제출 자료 안내](submissions/README.md) |
| 후속 시험까지 반영한 상태 | [최종 상태 요약](submissions/minseok/evidence/completion-summary.json) |
| 남은 통합 작업 | [팀 통합본](team-integration/README.md) |
| 원본 코드와 통합 변경의 관계 | [자료 출처와 적용 상태](team-integration/docs/source-map.md) |

## 다음 작업: 실행 중인 소스와 설정 수집

현재 VM에서 사용한 코드와 설정을 저장소의 원본과 비교하기 위해 [수집 스크립트](submissions/minseok/tools/collect_integration_inputs.py)를 준비했다. OpenNebula 프런트엔드의 `msk` 계정에서 실행하면 App/Web 소스, 선택한 컨테이너 설정, DB 설정·권한 정보를 읽어 ZIP으로 모은다. Trivy 결과는 필요한 필드를 추출하고 원본 해시를 함께 기록한다.

실제 비밀번호, 앱 비밀키, SSH 개인키, DB 덤프와 업로드 파일은 수집 대상에서 제외한다. 수집한 코드와 실행 이미지의 차이를 확인한 뒤, C의 운영 기능을 현재 Ubuntu 환경에 맞게 적용하고 변경한 부분을 시험할 예정이다.

## 기록 관리

- 개인 결과는 받은 파일과 해시를 보존하고, 이후 설명이나 종합 결과를 별도 파일로 추가한다.
- 팀원 원본의 출처는 고정 커밋으로 연결한다. 통합용 수정본과 시험 기록은 `team-integration/`에 둔다.
- 루트 CI는 B 원본 코드의 시험이다. 통합본을 검증할 때는 대상 코드와 실행 환경을 따로 기록한다.
- 현재 취약점 검사 결과는 **HIGH 53건 / CRITICAL 0건**, 보안 게이트는 **FAILED**로 남아 있다.
