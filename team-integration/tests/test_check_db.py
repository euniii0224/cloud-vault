"""DB verifier policy tests; these do not connect to or modify MariaDB."""

import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "ops" / "check_db.py"
SPEC = importlib.util.spec_from_file_location("cloudvault_check_db", MODULE_PATH)
db = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = db
SPEC.loader.exec_module(db)


def valid_metadata():
    """A metadata-only example of the agreed C schema and actual 3-VM policy."""
    rows = {
        "server": [{"version": "10.11.14-MariaDB", "bind_address": "172.16.100.3",
            "port": 3306, "local_infile": 0, "skip_name_resolve": 1,
            "character_set_server": "utf8mb4", "collation_server": "utf8mb4_unicode_ci"}],
        "database": [{"name": "cloudvault", "charset": "utf8mb4", "collation": "utf8mb4_unicode_ci"}],
        "tables": [{"table": t, "type": "BASE TABLE", "engine": "InnoDB",
            "collation": "utf8mb4_unicode_ci"} for t in ("files", "users")],
        "columns": [], "keys": [],
        "foreign_key_rules": [{"table": "files", "constraint": "files_ibfk_1",
            "reference_schema": "cloudvault", "reference_table": "users",
            "update_rule": "RESTRICT", "delete_rule": "RESTRICT"}],
        "accounts": [{"user": "vault", "host": "172.16.100.4", "is_role": "N"}],
        "global_privileges": [{"privilege": "USAGE", "grantable": "NO"}],
        "schema_privileges": [{"schema": "cloudvault", "privilege": p, "grantable": "NO"}
            for p in ("DELETE", "INSERT", "SELECT")],
        "table_privileges": [], "column_privileges": [], "roles": [],
        "proxy_privileges": [], "routine_privileges": [],
    }
    for table, columns in (
        ("files", [("id", 36), ("owner", 36), ("name", 255), ("size", None)]),
        ("users", [("id", 36), ("username", 80), ("password_hash", 255)]),
    ):
        for i, (name, length) in enumerate(columns, 1):
            rows["columns"].append({"table": table, "column": name, "position": i,
                "type": "varchar" if length else "bigint",
                "column_type": f"varchar({length})" if length else "bigint(20)",
                "char_length": length, "nullable": "NO", "extra": "",
                "collation": "utf8mb4_unicode_ci" if length else None})
        rows["keys"].append({"table": table, "constraint": "PRIMARY", "kind": "PRIMARY KEY",
            "column": "id", "position": 1, "reference_schema": None,
            "reference_table": None, "reference_column": None})
    rows["keys"].extend([
        {"table": "users", "constraint": "username", "kind": "UNIQUE", "column": "username",
            "position": 1, "reference_schema": None, "reference_table": None, "reference_column": None},
        {"table": "files", "constraint": "files_ibfk_1", "kind": "FOREIGN KEY", "column": "owner",
            "position": 1, "reference_schema": "cloudvault", "reference_table": "users",
            "reference_column": "id"},
    ])
    return rows


class PolicyTests(unittest.TestCase):
    def statuses(self, metadata):
        return {r["name"]: r["status"] for r in db.evaluate(metadata, db.Policy())}

    def test_expected_schema_and_policy_pass(self):
        self.assertTrue(all(s == "PASS" for s in self.statuses(valid_metadata()).values()))

    def test_extra_global_or_schema_privilege_fails(self):
        for location, row, failed in (
            ("global_privileges", {"privilege": "SELECT", "grantable": "NO"}, "no_global_privileges"),
            ("schema_privileges", {"schema": "cloudvault", "privilege": "UPDATE", "grantable": "NO"},
                "schema_minimum_privileges"),
            ("schema_privileges", {"schema": "mysql", "privilege": "SELECT", "grantable": "NO"},
                "schema_minimum_privileges"),
        ):
            with self.subTest(location=location, row=row):
                metadata = valid_metadata()
                metadata[location].append(row)
                self.assertEqual(self.statuses(metadata)[failed], "FAIL")

    def test_grant_option_fails(self):
        metadata = valid_metadata()
        metadata["schema_privileges"][0]["grantable"] = "YES"
        self.assertEqual(self.statuses(metadata)["schema_minimum_privileges"], "FAIL")

    def test_separate_grants_and_roles_do_not_slip_through(self):
        for field, check in (
            ("table_privileges", "no_table_grants"), ("column_privileges", "no_column_grants"),
            ("roles", "no_role_grants"), ("proxy_privileges", "no_proxy_grants"),
            ("routine_privileges", "no_routine_grants"),
        ):
            with self.subTest(field=field):
                metadata = valid_metadata()
                metadata[field] = [{"privilege": "SELECT"}]
                self.assertEqual(self.statuses(metadata)[check], "FAIL")

    def test_wildcard_host_and_missing_account_fail(self):
        for accounts in ([], [{"user": "vault", "host": "%", "is_role": "N"}],
                         valid_metadata()["accounts"] + [{"user": "vault", "host": "localhost", "is_role": "N"}]):
            with self.subTest(accounts=accounts):
                metadata = valid_metadata()
                metadata["accounts"] = accounts
                self.assertEqual(self.statuses(metadata)["account_host_restricted"], "FAIL")

    def test_public_role_and_anonymous_user_fail(self):
        metadata = valid_metadata()
        metadata["accounts"].extend([{"user": "PUBLIC", "host": "", "is_role": "Y"},
                                     {"user": "", "host": "localhost", "is_role": "N"}])
        self.assertEqual(self.statuses(metadata)["public_role_absent"], "FAIL")
        self.assertEqual(self.statuses(metadata)["anonymous_accounts_absent"], "FAIL")

    def test_insert_column_order_mismatch_fails(self):
        metadata = valid_metadata()
        metadata["columns"][1]["column"], metadata["columns"][2]["column"] = "name", "owner"
        self.assertEqual(self.statuses(metadata)["app_columns_and_order"], "FAIL")

    def test_nullable_short_hash_or_unsigned_size_fail(self):
        for index, key, value in ((0, "nullable", "YES"), (6, "char_length", 80),
                                  (3, "column_type", "bigint(20) unsigned")):
            with self.subTest(key=key):
                metadata = valid_metadata()
                metadata["columns"][index][key] = value
                self.assertEqual(self.statuses(metadata)["app_columns_and_order"], "FAIL")

    def test_missing_owner_fk_or_username_unique_fails(self):
        for kind, check in (("FOREIGN KEY", "file_owner_foreign_key"), ("UNIQUE", "username_unique")):
            with self.subTest(kind=kind):
                metadata = valid_metadata()
                metadata["keys"] = [k for k in metadata["keys"] if k["kind"] != kind]
                self.assertEqual(self.statuses(metadata)[check], "FAIL")

    def test_cascading_or_cross_schema_fk_fails(self):
        metadata = valid_metadata()
        metadata["foreign_key_rules"][0]["delete_rule"] = "CASCADE"
        self.assertEqual(self.statuses(metadata)["file_owner_foreign_key"], "FAIL")
        metadata = valid_metadata()
        metadata["keys"][-1]["reference_schema"] = "other"
        self.assertEqual(self.statuses(metadata)["file_owner_foreign_key"], "FAIL")

    def test_failed_or_missing_metadata_is_not_a_pass(self):
        metadata = valid_metadata()
        del metadata["global_privileges"]
        with self.assertRaises(db.CollectionError):
            self.statuses(metadata)
        def unavailable(stage, query):
            raise db.CollectionError(stage, "SQL_QUERY_FAILED")
        with self.assertRaises(db.CollectionError):
            db.collect(db.Policy(), unavailable)

    def test_invalid_policy_never_reaches_sql(self):
        for kwargs in ({"database": "cloudvault'; DROP DATABASE x;--"},
                       {"account_user": "vault' OR 1=1"}, {"account_host": "%"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                db.queries(db.Policy(**kwargs))


class CollectionTests(unittest.TestCase):
    def test_queries_are_metadata_selects_only(self):
        for stage, query in db.queries(db.Policy()).items():
            with self.subTest(stage=stage):
                self.assertTrue(query.strip().startswith("SELECT "))
                self.assertNotIn("authentication_string", query.lower())
                self.assertNotIn("password", query.lower())
                self.assertNotIn("global_priv", query.lower())
                self.assertNotIn("SHOW GRANTS", query)

    def test_runner_uses_socket_and_json_rows(self):
        result = subprocess.CompletedProcess([], 0, '{"port":3306}\n', "")
        with patch.object(db.subprocess, "run", return_value=result) as run:
            self.assertEqual(db.make_runner("/usr/bin/mariadb")("server", "SELECT 1"), [{"port": 3306}])
        argv = run.call_args.args[0]
        self.assertEqual(argv[1], "--no-defaults")
        self.assertIn("--protocol=SOCKET", argv)
        self.assertEqual(run.call_args.kwargs["stdin"], subprocess.DEVNULL)

    def test_runner_masks_sql_error_text(self):
        result = subprocess.CompletedProcess([], 1, "", "ERROR 1142 (42000): private diagnostic text")
        with patch.object(db.subprocess, "run", return_value=result):
            with self.assertRaises(db.CollectionError) as caught:
                db.make_runner("mariadb")("roles", "SELECT 1")
        self.assertEqual(caught.exception.sql_error, "1142")
        self.assertNotIn("private diagnostic", str(caught.exception))

    def test_invalid_output_and_timeout_are_errors(self):
        for stdout in ("not JSON\n", "[]\n"):
            result = subprocess.CompletedProcess([], 0, stdout, "")
            with patch.object(db.subprocess, "run", return_value=result):
                with self.assertRaises(db.CollectionError):
                    db.make_runner("mariadb")("columns", "SELECT 1")
        with patch.object(db.subprocess, "run", side_effect=subprocess.TimeoutExpired("mariadb", 20)):
            with self.assertRaises(db.CollectionError) as caught:
                db.make_runner("mariadb")("columns", "SELECT 1")
        self.assertEqual(caught.exception.kind, "SQL_TIMEOUT")

    def test_cli_preserves_error_status_and_safe_stage(self):
        out = io.StringIO()
        with patch.object(db.os, "geteuid", return_value=0), \
             patch.object(db.shutil, "which", return_value="/usr/bin/mariadb"), \
             patch.object(db, "collect", side_effect=db.CollectionError("proxy_privileges", "SQL_QUERY_FAILED", "1142")), \
             contextlib.redirect_stdout(out):
            code = db.main([])
        self.assertEqual(code, 2)
        report = json.loads(out.getvalue())
        self.assertEqual(report["status"], "ERROR")
        self.assertEqual(report["checks"], [])
        self.assertEqual(report["error"]["stage"], "proxy_privileges")


if __name__ == "__main__":
    unittest.main()
