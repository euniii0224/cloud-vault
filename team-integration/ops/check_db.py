#!/usr/bin/env python3
"""운영 DB를 변경하지 않고 Cloud Vault 스키마와 최소 권한을 확인한다.

C 담당의 schema.sql / check_db.sh 점검 항목을 현재 3-VM 환경에 맞췄다.
실제 사용자 데이터, 비밀번호, 인증 해시는 읽지 않는다. MariaDB 10.11의
메타데이터만 로컬 root 소켓으로 조회한다. 이 결과는 실접속 시험을 대신하지 않는다.

Exit codes: 0 = policy passed, 1 = policy mismatch, 2 = collection error.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable


SCOPE = (
    "Read-only MariaDB metadata checks. No table rows, credentials, password hashes, "
    "DDL, DML, grants, or restore operations. This does not prove network enforcement."
)


@dataclass(frozen=True)
class Policy:
    database: str = "cloudvault"
    account_user: str = "vault"
    account_host: str = "172.16.100.4"
    bind_address: str = "172.16.100.3"

    def validate(self) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", self.database):
            raise ValueError("Invalid database name")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", self.account_user):
            raise ValueError("Invalid account user")
        ipaddress.IPv4Address(self.account_host)
        ipaddress.IPv4Address(self.bind_address)

    @property
    def grantee(self) -> str:
        return "'%s'@'%s'" % (self.account_user, self.account_host)


class CollectionError(Exception):
    def __init__(self, stage: str, kind: str, sql_error: str | None = None):
        self.stage = stage
        self.kind = kind
        self.sql_error = sql_error
        super().__init__(kind)


def sql_string(value: str) -> str:
    # Hex literals do not depend on NO_BACKSLASH_ESCAPES or quote interpretation.
    return "CONVERT(0x%s USING utf8mb4)" % value.encode("utf-8").hex()


def queries(policy: Policy) -> dict[str, str]:
    policy.validate()
    db = sql_string(policy.database)
    user = sql_string(policy.account_user)
    grantee = sql_string(policy.grantee)
    return {
        # MariaDB 10.11 boolean sysvars have an integer type but val_str()
        # emits ON/OFF. Cast them before JSON_OBJECT to produce JSON numbers.
        "server": """SELECT JSON_OBJECT(
            'version', VERSION(), 'bind_address', @@bind_address, 'port', @@port,
            'local_infile', CAST(@@local_infile AS UNSIGNED),
            'skip_name_resolve', CAST(@@skip_name_resolve AS UNSIGNED),
            'character_set_server', @@character_set_server,
            'collation_server', @@collation_server)""",
        "database": f"""SELECT JSON_OBJECT('name', SCHEMA_NAME,
            'charset', DEFAULT_CHARACTER_SET_NAME, 'collation', DEFAULT_COLLATION_NAME)
            FROM information_schema.SCHEMATA WHERE SCHEMA_NAME={db}""",
        "tables": f"""SELECT JSON_OBJECT('table', TABLE_NAME, 'type', TABLE_TYPE,
            'engine', ENGINE, 'collation', TABLE_COLLATION)
            FROM information_schema.TABLES WHERE TABLE_SCHEMA={db} ORDER BY TABLE_NAME""",
        "columns": f"""SELECT JSON_OBJECT('table', TABLE_NAME, 'column', COLUMN_NAME,
            'position', ORDINAL_POSITION, 'type', DATA_TYPE, 'column_type', COLUMN_TYPE,
            'char_length', CHARACTER_MAXIMUM_LENGTH, 'nullable', IS_NULLABLE,
            'collation', COLLATION_NAME, 'extra', EXTRA)
            FROM information_schema.COLUMNS WHERE TABLE_SCHEMA={db}
            ORDER BY TABLE_NAME, ORDINAL_POSITION""",
        "keys": f"""SELECT JSON_OBJECT('table', k.TABLE_NAME,
            'constraint', k.CONSTRAINT_NAME, 'kind', t.CONSTRAINT_TYPE,
            'column', k.COLUMN_NAME, 'position', k.ORDINAL_POSITION,
            'reference_schema', k.REFERENCED_TABLE_SCHEMA,
            'reference_table', k.REFERENCED_TABLE_NAME,
            'reference_column', k.REFERENCED_COLUMN_NAME)
            FROM information_schema.KEY_COLUMN_USAGE k
            JOIN information_schema.TABLE_CONSTRAINTS t
              ON t.CONSTRAINT_SCHEMA=k.CONSTRAINT_SCHEMA
             AND t.TABLE_NAME=k.TABLE_NAME AND t.CONSTRAINT_NAME=k.CONSTRAINT_NAME
            WHERE k.TABLE_SCHEMA={db}
            ORDER BY k.TABLE_NAME, k.CONSTRAINT_NAME, k.ORDINAL_POSITION""",
        "foreign_key_rules": f"""SELECT JSON_OBJECT('table', TABLE_NAME,
            'constraint', CONSTRAINT_NAME, 'reference_schema', UNIQUE_CONSTRAINT_SCHEMA,
            'reference_table', REFERENCED_TABLE_NAME,
            'update_rule', UPDATE_RULE, 'delete_rule', DELETE_RULE)
            FROM information_schema.REFERENTIAL_CONSTRAINTS
            WHERE CONSTRAINT_SCHEMA={db} ORDER BY TABLE_NAME, CONSTRAINT_NAME""",
        "accounts": f"""SELECT JSON_OBJECT('user', User, 'host', Host, 'is_role', is_role)
            FROM mysql.user WHERE User={user} OR User='' OR UPPER(User)='PUBLIC'
            ORDER BY User, Host""",
        "global_privileges": f"""SELECT JSON_OBJECT('privilege', PRIVILEGE_TYPE,
            'grantable', IS_GRANTABLE) FROM information_schema.USER_PRIVILEGES
            WHERE GRANTEE={grantee} ORDER BY PRIVILEGE_TYPE""",
        "schema_privileges": f"""SELECT JSON_OBJECT('schema', TABLE_SCHEMA,
            'privilege', PRIVILEGE_TYPE, 'grantable', IS_GRANTABLE)
            FROM information_schema.SCHEMA_PRIVILEGES WHERE GRANTEE={grantee}
            ORDER BY TABLE_SCHEMA, PRIVILEGE_TYPE""",
        "table_privileges": f"""SELECT JSON_OBJECT('schema', TABLE_SCHEMA,
            'table', TABLE_NAME, 'privilege', PRIVILEGE_TYPE, 'grantable', IS_GRANTABLE)
            FROM information_schema.TABLE_PRIVILEGES WHERE GRANTEE={grantee}
            ORDER BY TABLE_SCHEMA, TABLE_NAME, PRIVILEGE_TYPE""",
        "column_privileges": f"""SELECT JSON_OBJECT('schema', TABLE_SCHEMA,
            'table', TABLE_NAME, 'column', COLUMN_NAME,
            'privilege', PRIVILEGE_TYPE, 'grantable', IS_GRANTABLE)
            FROM information_schema.COLUMN_PRIVILEGES WHERE GRANTEE={grantee}
            ORDER BY TABLE_SCHEMA, TABLE_NAME, COLUMN_NAME, PRIVILEGE_TYPE""",
        "roles": f"""SELECT JSON_OBJECT('user', User, 'host', Host,
            'role', Role, 'admin_option', Admin_option)
            FROM mysql.roles_mapping WHERE User={user} ORDER BY Host, Role""",
        "proxy_privileges": f"""SELECT JSON_OBJECT('user', User, 'host', Host,
            'proxied_user', Proxied_user, 'proxied_host', Proxied_host,
            'with_grant', With_grant) FROM mysql.proxies_priv
            WHERE User={user} OR Proxied_user={user}
            ORDER BY User, Host, Proxied_user, Proxied_host""",
        "routine_privileges": f"""SELECT JSON_OBJECT('user', User, 'host', Host,
            'schema', Db, 'routine', Routine_name, 'type', Routine_type,
            'privileges', Proc_priv) FROM mysql.procs_priv
            WHERE User={user} ORDER BY Host, Db, Routine_name""",
    }


def make_runner(executable: str) -> Callable[[str, str], list[dict]]:
    def run(stage: str, query: str) -> list[dict]:
        try:
            result = subprocess.run(
                [executable, "--no-defaults", "--protocol=SOCKET", "--user=root",
                 "--default-character-set=utf8mb4", "--batch", "--raw",
                 "--skip-column-names", "--execute", query],
                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                encoding="utf-8", timeout=20, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise CollectionError(stage, "SQL_TIMEOUT") from exc
        except OSError as exc:
            raise CollectionError(stage, "CLIENT_EXECUTION_FAILED") from exc
        if result.returncode:
            code = re.search(r"\bERROR\s+(\d{3,5})\b", result.stderr)
            raise CollectionError(stage, "SQL_QUERY_FAILED", code.group(1) if code else None)
        if len(result.stdout.encode("utf-8")) > 2_000_000:
            raise CollectionError(stage, "METADATA_OUTPUT_TOO_LARGE")
        try:
            rows = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
            if not all(isinstance(row, dict) for row in rows):
                raise ValueError("Metadata rows must be objects")
            return rows
        except (ValueError, TypeError) as exc:
            raise CollectionError(stage, "INVALID_METADATA_JSON") from exc
    return run


def collect(policy: Policy, run: Callable[[str, str], list[dict]]) -> dict[str, list[dict]]:
    return {stage: run(stage, query) for stage, query in queries(policy).items()}


def evaluate(metadata: dict[str, list[dict]], policy: Policy) -> list[dict]:
    """Any failed or absent metadata must not be converted into a passing check."""
    required = set(queries(policy))
    if set(metadata) != required or not all(isinstance(rows, list) for rows in metadata.values()):
        raise CollectionError("evaluate", "INCOMPLETE_METADATA")
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "status": "PASS" if passed else "FAIL", "detail": detail})

    server_rows = metadata["server"]
    server = server_rows[0] if len(server_rows) == 1 else {}
    add("server_metadata", len(server_rows) == 1 and "MariaDB" in str(server.get("version", "")),
        "MariaDB server metadata is available.")
    add("listen_address", server.get("bind_address") == policy.bind_address and
        str(server.get("port")) == "3306", "Expected private address and port 3306.")
    add("local_infile_disabled", str(server.get("local_infile")) == "0",
        "LOCAL INFILE is disabled.")
    add("name_resolution_disabled", str(server.get("skip_name_resolve")) == "1",
        "IP-based account matching is configured.")
    add("server_utf8mb4", server.get("character_set_server") == "utf8mb4" and
        server.get("collation_server") == "utf8mb4_unicode_ci", "Expected server character set.")
    add("database_utf8mb4", metadata["database"] == [{"name": policy.database,
        "charset": "utf8mb4", "collation": "utf8mb4_unicode_ci"}],
        "Expected database exists with the agreed character set.")
    expected_tables = [{"table": t, "type": "BASE TABLE", "engine": "InnoDB",
                        "collation": "utf8mb4_unicode_ci"} for t in ("files", "users")]
    add("table_engines", metadata["tables"] == expected_tables,
        "Exactly users and files are InnoDB tables using utf8mb4_unicode_ci.")

    expected_columns = [
        ("files", "id", 1, "varchar", 36), ("files", "owner", 2, "varchar", 36),
        ("files", "name", 3, "varchar", 255), ("files", "size", 4, "bigint", None),
        ("users", "id", 1, "varchar", 36), ("users", "username", 2, "varchar", 80),
        ("users", "password_hash", 3, "varchar", 255),
    ]
    signatures = [(r.get("table"), r.get("column"), r.get("position"),
                   r.get("type"), r.get("char_length")) for r in metadata["columns"]]
    columns_ok = signatures == expected_columns
    for row in metadata["columns"]:
        columns_ok &= row.get("nullable") == "NO" and row.get("extra") == ""
        if row.get("type") == "varchar":
            columns_ok &= row.get("collation") == "utf8mb4_unicode_ci"
        elif row.get("type") == "bigint":
            columns_ok &= bool(re.fullmatch(r"bigint(?:\(\d+\))?", str(row.get("column_type"))))
    add("app_columns_and_order", bool(columns_ok),
        "Column types, lengths, NOT NULL flags and INSERT column order match the app.")

    groups: dict[tuple, list[dict]] = {}
    for row in metadata["keys"]:
        groups.setdefault((row.get("table"), row.get("kind"), row.get("constraint")), []).append(row)
    primary = sorted((table, tuple(r.get("column") for r in rows))
                     for (table, kind, _), rows in groups.items() if kind == "PRIMARY KEY")
    unique = sorted((table, tuple(r.get("column") for r in rows))
                    for (table, kind, _), rows in groups.items() if kind == "UNIQUE")
    foreign = [r for r in metadata["keys"] if r.get("kind") == "FOREIGN KEY"]
    add("primary_keys", primary == [("files", ("id",)), ("users", ("id",))],
        "Both UUID id columns are primary keys.")
    add("username_unique", unique == [("users", ("username",))],
        "The username column has the expected single-column uniqueness constraint.")
    fk_ok = len(foreign) == 1 and all((r.get("table"), r.get("column"),
        r.get("reference_schema"), r.get("reference_table"), r.get("reference_column"),
        r.get("position")) == ("files", "owner", policy.database, "users", "id", 1) for r in foreign)
    rules = metadata["foreign_key_rules"]
    fk_ok &= len(rules) == 1 and all(r.get("table") == "files" and
        r.get("reference_schema") == policy.database and r.get("reference_table") == "users" and
        r.get("update_rule") in ("RESTRICT", "NO ACTION") and
        r.get("delete_rule") in ("RESTRICT", "NO ACTION") for r in rules)
    add("file_owner_foreign_key", bool(fk_ok), "files.owner references users.id with restrictive rules.")

    accounts = metadata["accounts"]
    app_accounts = [r for r in accounts if r.get("user") == policy.account_user]
    add("account_host_restricted", app_accounts == [{"user": policy.account_user,
        "host": policy.account_host, "is_role": "N"}], "Exactly one application account exists at the App VM address.")
    add("anonymous_accounts_absent", not any(r.get("user") == "" for r in accounts),
        "Anonymous MariaDB accounts are absent.")
    add("public_role_absent", not any(str(r.get("user", "")).upper() == "PUBLIC" for r in accounts),
        "No PUBLIC principal exists; any PUBLIC grants would require a separate inherited-privilege review.")
    add("no_global_privileges", all(r == {"privilege": "USAGE", "grantable": "NO"}
        for r in metadata["global_privileges"]), "No global privileges beyond USAGE and no global grant option.")
    expected_grants = [{"schema": policy.database, "privilege": p, "grantable": "NO"}
                       for p in ("DELETE", "INSERT", "SELECT")]
    add("schema_minimum_privileges", metadata["schema_privileges"] == expected_grants,
        "Only SELECT, INSERT and DELETE on cloudvault.*; no schema grant option or other database grants.")
    for key, name, detail in (
        ("table_privileges", "no_table_grants", "No separate table-level grants."),
        ("column_privileges", "no_column_grants", "No separate column-level grants."),
        ("roles", "no_role_grants", "No role grants to the application user."),
        ("proxy_privileges", "no_proxy_grants", "No incoming or outgoing application proxy grants."),
        ("routine_privileges", "no_routine_grants", "No stored-routine grants to the application user."),
    ):
        add(name, metadata[key] == [], detail)
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="cloudvault")
    parser.add_argument("--account-user", default="vault")
    parser.add_argument("--account-host", default="172.16.100.4")
    parser.add_argument("--bind-address", default="172.16.100.3")
    args = parser.parse_args(argv)
    report: dict = {"scope": SCOPE, "checked_at": datetime.now(timezone.utc).isoformat(),
                    "status": "ERROR", "checks": []}
    try:
        policy = Policy(**vars(args))
        policy.validate()
        if os.geteuid() != 0:
            raise CollectionError("preflight", "ROOT_SOCKET_ACCESS_REQUIRED")
        executable = shutil.which("mariadb")
        if not executable:
            raise CollectionError("preflight", "MARIADB_CLIENT_MISSING")
        metadata = collect(policy, make_runner(executable))
        checks = evaluate(metadata, policy)
        passed = all(c["status"] == "PASS" for c in checks)
        report.update(status="PASS" if passed else "FAIL", checks=checks, metadata=metadata,
                      account=policy.grantee, database=policy.database)
        code = 0 if passed else 1
    except CollectionError as exc:
        report.update(error={"stage": exc.stage, "type": exc.kind})
        if exc.sql_error:
            report["error"]["sql_error_code"] = exc.sql_error
        code = 2
    except ValueError:
        report.update(error={"stage": "preflight", "type": "INVALID_POLICY_ARGUMENT"})
        code = 2
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
