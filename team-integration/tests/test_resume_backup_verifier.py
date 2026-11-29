"""Completed-backup reuse tests; all files are temporary and services mocked."""

import ast
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock


OPS = Path(__file__).resolve().parents[1] / "ops"


def load_verifier():
    outer = ast.parse((OPS / "resume_after_backup.py").read_text())
    assignment = next(node for node in outer.body if isinstance(node, ast.Assign)
                      and any(isinstance(target, ast.Name) and target.id == "BACKUP_VERIFIER"
                              for target in node.targets))
    helper = ast.parse(ast.literal_eval(assignment.value))
    # Do not execute the stdin-reading/error-reporting entry point.
    cutoff = next(index for index, node in enumerate(helper.body) if isinstance(node, ast.Try))
    namespace = {"__name__": "verifier_test_definitions"}
    exec(compile(ast.Module(body=helper.body[:cutoff], type_ignores=[]),
                 "<embedded-backup-verifier>", "exec"), namespace)
    return namespace


def private_file(path, data):
    path.write_bytes(data)
    path.chmod(0o600)


class ResumeBackupVerifierTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.ns = load_verifier()
        self.state = self.root / "state"
        self.backups = self.state / "backups"
        self.state.mkdir(mode=0o700)
        self.backups.mkdir(mode=0o700)
        self.lock = self.root / "backup.lock"
        private_file(self.lock, b"")
        started = datetime.now(timezone.utc) - timedelta(minutes=2)
        self.run_id = started.strftime("%Y%m%dT%H%M%SZ") + "-abcdef"
        self.expected = {"original_started_at": (started - timedelta(minutes=1)).isoformat(),
                         "expected_backup_run_id": self.run_id}
        self.destination = self.backups / self.run_id
        self.destination.mkdir(mode=0o700)
        image = "sha256:77e41e20198fb0bad6c043ee0bd53459873b3c2b700ce2fdf3489be4c188112f"

        # Exercise the real trusted validator, changing only fixed paths for the fixture.
        source = (OPS / "paired_backup.py").read_bytes()
        self.assertEqual(hashlib.sha256(source).hexdigest(), self.ns["SCRIPT_SHA256"])
        source = source.decode().replace('STATE_ROOT = Path("/var/lib/cloudvault-team")',
                                         "STATE_ROOT = Path(" + repr(str(self.state)) + ")")
        source = source.replace('LOCK_PATH = Path("/run/lock/cloudvault-team-backup.lock")',
                                "LOCK_PATH = Path(" + repr(str(self.lock)) + ")").encode()
        self.script = self.root / "paired_backup.py"
        private_file(self.script, source)
        self.ns.update(SCRIPT=self.script, STATE=self.state, LOCK=self.lock,
                       SCRIPT_SHA256=hashlib.sha256(source).hexdigest())

        content = b"private file content must never be printed\n"
        file_id = "12345678-1234-4234-8234-123456789abc"
        inventory = [{"id": file_id, "size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
                      "uid": 10001, "gid": 10001, "mode": 0o600}]
        private_file(self.destination / "database.sql", b"CREATE TABLE fixture (id INTEGER);\n")
        private_file(self.destination / "files-manifest.json", json.dumps(inventory).encode())
        archive_path = self.destination / "files.tar"
        with tarfile.open(archive_path, "w", format=tarfile.USTAR_FORMAT) as archive:
            member = tarfile.TarInfo(file_id)
            member.size = len(content)
            member.uid = member.gid = 10001
            member.mode = 0o600
            archive.addfile(member, io.BytesIO(content))
        archive_path.chmod(0o600)
        payloads = {name: {"bytes": (self.destination / name).stat().st_size,
                           "sha256": hashlib.sha256((self.destination / name).read_bytes()).hexdigest()}
                    for name in ("database.sql", "files.tar", "files-manifest.json")}
        self.manifest = {"schema_version": 1, "state": "COMPLETE", "run_id": self.run_id,
                         "created_at": started.isoformat(),
                         "completed_at": (started + timedelta(seconds=74)).isoformat(),
                         "app_image_id": image, "payloads": payloads, "file_count": 1,
                         "post_restart_health": "PASS"}
        self.report = {"schema_version": 1, "operation": "paired_backup", "status": "PASS",
                       "phase": "COMPLETE", "run_id": self.run_id, "started_at": started.isoformat(),
                       "completed_at": (started + timedelta(seconds=75)).isoformat(),
                       "private_backup": str(self.destination), "app_image_id": image,
                       "app_running": True, "health": "PASS", "post_restart_health": "PASS",
                       "app_pause_seconds": 50.63, "payloads": payloads, "file_count": 1}
        self.unit = {"LoadState": "loaded", "ActiveState": "inactive", "SubState": "dead",
                     "MainPID": "0", "Result": "success", "ExecMainStatus": "0",
                     "ExecMainStartTimestamp": ""}
        self.write_metadata()
        self.loaded_modules = []

    def write_metadata(self):
        private_file(self.state / "backup-status.json", json.dumps(self.report).encode())
        private_file(self.destination / "manifest.json", json.dumps(self.manifest).encode())

    def verify(self):
        self.ns["sys"] = types.SimpleNamespace(
            stdin=types.SimpleNamespace(buffer=io.BytesIO(json.dumps(self.expected).encode())))
        original_lstat, original_fstat = Path.lstat, os.fstat

        def root_owned(info):
            values = list(info)
            values[4] = 0  # Portable fixture ownership without requiring root or chown.
            return os.stat_result(values)

        def execute_verified(code, namespace):
            exec(code, namespace)
            namespace["valid_complete"] = mock.Mock(wraps=namespace["valid_complete"])
            for forbidden in ("run_backup", "Backend", "main"):
                namespace[forbidden] = mock.Mock(side_effect=AssertionError("Backup execution forbidden"))
            self.loaded_modules.append(namespace)

        def show_only(command, **kwargs):
            self.assertEqual(command[:3], ["systemctl", "show", "cloudvault-team-backup.service"])
            output = "".join(key + "=" + value + "\n" for key, value in self.unit.items()).encode()
            return subprocess.CompletedProcess(command, 0, stdout=output)

        self.ns["exec"] = execute_verified
        with mock.patch.object(os, "geteuid", return_value=0), \
             mock.patch.object(os, "fstat", side_effect=lambda fd: root_owned(original_fstat(fd))), \
             mock.patch.object(Path, "lstat", lambda path, *a, **kw: root_owned(original_lstat(path, *a, **kw))), \
             mock.patch.object(subprocess, "run", side_effect=show_only) as commands, \
             mock.patch.object(subprocess, "Popen", side_effect=AssertionError("Live subprocess forbidden")):
            result = self.ns["verify"]()
        self.last_commands = commands
        return result

    def assert_failure(self, code):
        with self.assertRaisesRegex(self.ns["VerifyError"], "^" + code + "$"):
            self.verify()

    def test_completed_pair_passes_with_empty_unit_timestamp_and_distinct_completion_times(self):
        before = {str(path): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        result = self.verify()
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["backup"], self.report)
        self.assertEqual(result["unit_state"]["ExecMainStartTimestamp"], "")
        self.assertEqual(result["manifest_sha256"],
                         hashlib.sha256((self.destination / "manifest.json").read_bytes()).hexdigest())
        self.assertEqual(self.last_commands.call_count, 2)
        module = self.loaded_modules[-1]
        module["valid_complete"].assert_called_once_with(self.destination)
        for name in ("run_backup", "Backend", "main"):
            module[name].assert_not_called()
        self.assertEqual(before, {str(path): path.read_bytes() for path in self.root.rglob("*") if path.is_file()})
        self.assertNotIn("private file content", json.dumps(result))

    def test_active_service_is_refused(self):
        self.unit.update(ActiveState="activating", MainPID="1234")
        self.assert_failure("BACKUP_STILL_ACTIVE")

    def test_unsuccessful_unit_is_refused(self):
        self.unit.update(Result="exit-code", ExecMainStatus="1")
        self.assert_failure("BACKUP_UNIT_UNSUCCESSFUL")

    def test_expected_run_mismatch_is_refused(self):
        self.expected["expected_backup_run_id"] = self.run_id[:-6] + "123456"
        self.assert_failure("BACKUP_RUN_ID_MISMATCH")

    def test_backup_older_than_original_run_is_refused(self):
        self.expected["original_started_at"] = self.report["completed_at"]
        self.assert_failure("BACKUP_TIME_MISMATCH")

    def test_naive_start_timestamp_is_refused(self):
        self.expected["original_started_at"] = "2026-11-29T16:40:00"
        self.assert_failure("TIMESTAMP_NOT_AWARE")

    def test_report_payload_mismatch_is_refused(self):
        self.report["payloads"] = {**self.report["payloads"], "database.sql": {"bytes": 1, "sha256": "0" * 64}}
        self.write_metadata()
        self.assert_failure("REPORT_MANIFEST_MISMATCH")

    def test_report_health_failure_is_refused(self):
        self.report["post_restart_health"] = "FAIL"
        self.write_metadata()
        self.assert_failure("BACKUP_REPORT_NOT_COMPLETE")

    def test_manifest_health_mismatch_is_refused(self):
        self.manifest["post_restart_health"] = "FAIL"
        self.write_metadata()
        self.assert_failure("REPORT_MANIFEST_MISMATCH")

    def test_changed_actual_backup_payload_is_refused(self):
        private_file(self.destination / "database.sql", b"CHANGED CONTENT\n")
        self.assert_failure("BACKUP_CONTENT_VALIDATION_FAILED")


if __name__ == "__main__":
    unittest.main()
