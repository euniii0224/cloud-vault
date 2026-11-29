# DB 검사 결과 처리 오류 수정

## 확인한 증상

첫 통합 실행은 `READ_ONLY_DB_POLICY`에서 중단됐다. 사용자 환경의 결과 JSON에서 `status=ERROR`, `error.stage=server`, `error.type=INVALID_METADATA_JSON`이 확인됐다. MariaDB 명령의 종료 코드는 0이었지만 반환값을 JSON으로 읽지 못했다. 운영 파일 설치와 예약 작업 적용 전의 오류다.

## 원인과 수정

MariaDB 10.11.14 소스에서 `local_infile`과 `skip_name_resolve`는 `SHOW_MY_BOOL` 시스템 변수다. 시스템 변수의 결과 타입은 정수로 분류되지만 문자열 평가에서는 `ON` 또는 `OFF`를 반환한다. JSON 생성 함수가 이 값을 따옴표 없이 넣으면 Python의 JSON 파서가 읽을 수 없다.

`ops/check_db.py`의 서버 조회에서 두 값을 `CAST(... AS UNSIGNED)`로 변환했다. 실제 설정값을 숫자 0 또는 1로 읽으며, 정책의 합격 기준은 바꾸지 않았다. 계정·비밀번호·권한·스키마·DB 서버 설정을 수정하는 동작은 없다.

공식 소스(tag `mariadb-10.11.14`): [시스템 변수 선언](https://github.com/MariaDB/server/blob/mariadb-10.11.14/sql/sys_vars.cc), [변수 타입](https://github.com/MariaDB/server/blob/mariadb-10.11.14/sql/item_func.cc), [ON/OFF 문자열 평가](https://github.com/MariaDB/server/blob/mariadb-10.11.14/sql/set_var.cc), [JSON 값 처리](https://github.com/MariaDB/server/blob/mariadb-10.11.14/sql/item_jsonfunc.cc).

오류 출력도 보완했다. DB 검사 실패 시 `DB_CHECK_DETAIL`에 알려진 오류 단계·유형·SQL 오류 번호와 실패한 검사 이름을 표시한다. 원시 로그나 비밀값은 표시하지 않는다.

## 검증 범위

로컬 테스트는 정책 판정과 오류 처리 흐름을 확인한다. 실제 MariaDB의 JSON 직렬화나 사용자 VM 적용 성공을 대신하지 않는다. 수정본의 VM 결과가 통과하기 전까지 통합 완료로 기록하지 않는다. 기존 이미지 보안 게이트의 HIGH 53건과 미승인 상태도 이 수정으로 달라지지 않는다.
