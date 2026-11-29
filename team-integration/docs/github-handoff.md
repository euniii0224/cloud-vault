# 통합본 GitHub 게시 안내

대상 저장소는 [euniii0224/cloud-vault](https://github.com/euniii0224/cloud-vault)다. 통합본은 `PartA+`에서 만든 별도 `Integration` 브랜치의 `team-integration/`에 둔다. `PartA+`에는 개인 구축·검증 기록이 있고, 그 기준 커밋은 `abcef2449cfd9523c67c154ad3e882aa1f3e0ec3`다.

## 1. 브랜치 만들기

1. 저장소의 **Code** 화면에서 브랜치를 **PartA+**로 선택한다.
2. 브랜치 선택 메뉴를 다시 열고 `Integration`을 입력한다.
3. 새 브랜치 생성 항목에서 기준이 **PartA+**인지 확인하고 생성한다.
4. 화면의 현재 브랜치가 **Integration**으로 바뀌었는지 확인한다.

이미 `Integration`이 있다면 새로 만들거나 덮어쓰지 않고 해당 브랜치의 파일과 커밋을 먼저 확인한다.

## 2. 통합 폴더 업로드

1. 전달받은 `cloudvault-Integration-final.zip`을 Windows에서 압축 해제한다.
2. GitHub의 `Integration` 브랜치 **저장소 최상위**에서 **Add file → Upload files**를 누른다.
3. 압축을 푼 폴더 안의 **team-integration 폴더 자체**를 업로드 영역으로 끌어 놓는다.
4. 업로드 목록이 `team-integration/README.md`, `team-integration/ops/...`, `team-integration/evidence/...`처럼 표시되는지 확인한다. `team-integration/team-integration/`으로 중복되면 업로드 위치를 수정한다.
5. 기존 `team-integration/README.md`와 `docs/source-map.md`는 이번 검증 결과를 포함한 버전으로 갱신한다.

압축파일 한 개만 올리면 GitHub에서 소스와 문서를 바로 보기 어렵다. 압축을 푼 `team-integration` 폴더를 올린다. 폴더 안의 `evidence/executed-dbfix-bundle.zip`은 실제 적용한 이전 소스의 보존본이므로 그대로 포함한다. 이 파일은 DB·사용자 데이터 백업이 아니다. `app/.dockerignore`도 폴더 업로드에 포함됐는지 확인한다.

커밋 제목:

```text
3계층 서비스와 운영 기능 통합 및 검증 결과 정리
```

선택 설명:

```text
개인별 원본을 유지하고 team-integration에 실행 소스와 운영 도구를 정리했습니다.
DB 정책, 계층 간 접근제어, 로그 탐지, 백업과 타이머를 실제 VM에서 검증했습니다.
실행 보고서와 팀원별 출처·환경을 함께 기록하고, 이미지 보안 게이트의 미해결 상태도 명시했습니다.
```

**Commit directly to the Integration branch**를 선택하고 **Commit changes**를 누른다. 이 단계에서는 개인 브랜치를 수정하거나 main에 병합하지 않는다.

## 3. 게시 후 확인

- 브랜치가 `Integration`이고 방금 입력한 커밋 제목이 보인다.
- `team-integration/README.md`에서 완료 시각과 운영 통합 PASS를 확인할 수 있다.
- `team-integration/docs/source-map.md`에 개인별 원본·환경·통합 변경이 정리돼 있다.
- `team-integration/evidence/team-integration-20261129T171902Z-04ad49.json`이 존재한다.
- `submissions/minseok`의 개인 자료는 그대로 존재한다.

업로드로 GitHub Actions가 시작될 수 있다. 로컬에서 같은 테스트 명령으로 126개가 통과한 기록은 포함돼 있지만, GitHub Actions 전체 성공을 확인한 것은 아니다. 특히 이미지 보안 게이트의 기존 HIGH 53건은 해결하거나 면제하지 않았다. 실패 표시가 있으면 실행 단계와 로그를 확인해 업로드 실패와 구분한다.

팀 공유에는 `Integration` 브랜치와 그 안의 `team-integration/README.md` 링크를 사용한다. 개인 원본 링크는 [출처 문서](source-map.md)에 따로 유지한다.
