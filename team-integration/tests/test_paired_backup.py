"""Local failure-path tests; these do not connect to the project VMs."""

import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tarfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock


SOURCE = Path(__file__).resolve().parents[1] / "ops" / "paired_backup.py"
spec = importlib.util.spec_from_file_location("paired_backup", SOURCE)
backup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backup)
FILE_ID = "12345678-1234-4234-8234-123456789abc"
CONTENT = b"private test fixture\n"
NOW = datetime(2026, 11, 30, 1, 0, 0, tzinfo=timezone.utc)


class FakeBackend:
    image = backup.EXPECTED_IMAGE

    def __init__(self, fail=None, archive_mode="valid"):
        self.fail = fail
        self.archive_mode = archive_mode
        self.events = []
        self.start_attempts = 0

    def event(self, name):
        self.events.append(name)
        if self.fail == name:
            raise backup.BackupError("INJECTED_" + name.upper())
        if self.fail == "interrupt_archive" and name == "archive":
            raise KeyboardInterrupt()

    def preflight(self):
        self.event("preflight")
        return {"app_image_id": self.image, "app_running": True, "health": "PASS"}

    def stop(self):
        self.event("stop")

    def start(self):
        self.start_attempts += 1
        self.event("start")
        if self.fail == "first_start" and self.start_attempts == 1:
            raise backup.BackupError("LOST_SSH_RESPONSE")

    def health(self):
        self.event("health")

    def inventory(self):
        self.event("inventory")
        return [{"id": FILE_ID, "size": len(CONTENT),
                 "sha256": hashlib.sha256(CONTENT).hexdigest(),
                 "uid": 10001, "gid": 10001, "mode": 0o600}]

    def db_inventory(self):
        self.event("db_inventory")
        return {FILE_ID: len(CONTENT) + (1 if self.fail == "inventory_mismatch" else 0)}

    def dump(self, target):
        self.event("dump")
        target.write(b"CREATE TABLE users (id VARCHAR(36));\n")

    def archive(self, target):
        self.event("archive")
        with tarfile.open(fileobj=target, mode="w", format=tarfile.USTAR_FORMAT) as archive:
            member = tarfile.TarInfo("../outside" if self.archive_mode == "traversal" else FILE_ID)
            member.uid = member.gid = 10001
            member.mode = 0o600
            member.size = len(CONTENT)
            data = CONTENT if self.archive_mode != "bad_content" else b"x" * len(CONTENT)
            if self.archive_mode == "symlink":
                member.type = tarfile.SYMTYPE
                member.linkname = "/etc/passwd"
                member.size = 0
            archive.addfile(member, io.BytesIO(data) if member.isfile() else None)
            if self.archive_mode == "duplicate":
                archive.addfile(member, io.BytesIO(data))


class PairedBackupTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.state = Path(self.temporary.name) / "state"
        self.state.mkdir(mode=0o700)
        self.root = self.state / "backups"
        self.status = self.state / "backup-status.json"
        self.space_patch = mock.patch.object(backup.shutil, "disk_usage",
                                            return_value=type("Space", (), {"free": 10 * 1024 ** 3})())
        self.space_patch.start()

    def tearDown(self):
        self.space_patch.stop()
        self.temporary.cleanup()

    def run_backup(self, backend=None, now=NOW):
        return backup.run_backup(backend or FakeBackend(), self.root, self.status, now)

    def pair(self, created):
        with mock.patch.object(backup, "retain_backups", return_value={"fixture": True}):
            result = self.run_backup(now=created)
        self.assertEqual(result["status"], "PASS", result)
        return Path(result["private_backup"])

    def test_complete_pair_is_valid_and_status_has_no_data(self):
        result = self.run_backup()
        self.assertEqual(result["status"], "PASS", result)
        path = Path(result["private_backup"])
        self.assertEqual(backup.valid_complete(path), NOW)
        self.assertNotIn(FILE_ID, json.dumps(result))
        self.assertNotIn(CONTENT.decode().strip(), json.dumps(result))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o700)
        self.assertTrue(all((p.stat().st_mode & 0o777) == 0o600 for p in path.iterdir()))

    def test_stop_failure_still_attempts_restart(self):
        backend = FakeBackend(fail="stop")
        result = self.run_backup(backend)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(backend.events[-2:], ["start", "health"])
        self.assertEqual(result["post_restart_health"], "PASS")
        self.assertFalse((Path(result["private_backup"]) / "manifest.json").exists())

    def test_dump_failure_keeps_partial_private_and_recovers(self):
        backend = FakeBackend(fail="dump")
        result = self.run_backup(backend)
        self.assertEqual(result["error_code"], "INJECTED_DUMP")
        self.assertEqual(backend.events[-2:], ["start", "health"])
        self.assertFalse((Path(result["private_backup"]) / "manifest.json").exists())

    def test_interrupt_during_capture_recovers(self):
        backend = FakeBackend(fail="interrupt_archive")
        result = self.run_backup(backend)
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["error_code"], "KeyboardInterrupt")
        self.assertIn("start", backend.events)
        self.assertEqual(result["post_restart_health"], "PASS")

    def test_lost_start_response_retries_recovery(self):
        backend = FakeBackend(fail="first_start")
        result = self.run_backup(backend)
        self.assertEqual(result["status"], "PASS", result)
        self.assertEqual(backend.start_attempts, 2)

    def test_recovery_failure_cannot_mark_pair_complete(self):
        backend = FakeBackend(fail="start")
        result = self.run_backup(backend)
        self.assertEqual(result["error_code"], "APP_RECOVERY_FAILED")
        self.assertEqual(result["post_restart_health"], "FAIL")
        self.assertEqual(backend.start_attempts, 2)
        self.assertFalse((Path(result["private_backup"]) / "manifest.json").exists())

    def test_inventory_mismatch_stops_capture_and_recovers(self):
        backend = FakeBackend(fail="inventory_mismatch")
        result = self.run_backup(backend)
        self.assertEqual(result["error_code"], "DATABASE_STORAGE_INVENTORY_MISMATCH")
        self.assertNotIn("dump", backend.events)
        self.assertIn("start", backend.events)

    def test_archive_rejects_traversal_links_duplicates_and_wrong_content(self):
        for mode in ("traversal", "symlink", "duplicate", "bad_content"):
            with self.subTest(mode=mode):
                result = self.run_backup(FakeBackend(archive_mode=mode))
                self.assertEqual(result["status"], "FAIL")
                self.assertEqual(result["post_restart_health"], "PASS")
                self.assertFalse((Path(result["private_backup"]) / "manifest.json").exists())
        self.assertFalse((self.state / "outside").exists())

    def test_changed_payload_fails_complete_verification(self):
        path = self.pair(NOW)
        with (path / "database.sql").open("ab") as stream:
            stream.write(b"changed")
        with self.assertRaisesRegex(backup.BackupError, "RETENTION_HASH_MISMATCH"):
            backup.valid_complete(path)

    def test_retention_keeps_two_latest_successes_even_when_all_old(self):
        paths = [self.pair(NOW - timedelta(days=d)) for d in (30, 20, 15, 10)]
        result = backup.retain_backups(self.root, now=NOW)
        self.assertEqual(set(result["deleted_runs"]), {paths[0].name, paths[1].name})
        self.assertTrue(paths[2].is_dir() and paths[3].is_dir())

    def test_retention_preserves_recent_pairs_incomplete_and_invalid_paths(self):
        old = self.pair(NOW - timedelta(days=30))
        corrupt = self.pair(NOW - timedelta(days=25))
        with (corrupt / "database.sql").open("ab") as stream:
            stream.write(b"corrupted")
        recent = [self.pair(NOW - timedelta(days=d)) for d in (6, 2, 1)]
        incomplete = self.root / "20251001T010000Z-111111"
        incomplete.mkdir(mode=0o700)
        (incomplete / "database.sql").write_text("partial")
        unrelated = self.root / "unrelated.txt"
        unrelated.write_text("keep")
        external = self.state / "external"
        external.mkdir()
        marker = external / "keep.txt"
        marker.write_text("keep")
        link = self.root / "20250901T010000Z-222222"
        link.symlink_to(external, target_is_directory=True)
        result = backup.retain_backups(self.root, now=NOW)
        self.assertEqual(result["deleted_runs"], [old.name])
        self.assertTrue(corrupt.is_dir() and incomplete.is_dir() and link.is_symlink())
        self.assertTrue(all(p.is_dir() for p in recent))
        self.assertEqual(marker.read_text(), "keep")
        self.assertEqual(unrelated.read_text(), "keep")

    def test_helper_uses_exact_image_and_readonly_isolated_volume(self):
        remote = mock.Mock()
        backend = backup.Backend(remote=remote)
        backend.helper("print('fixture')")
        ip, command = remote.run.call_args.args
        self.assertEqual(ip, backup.APP)
        self.assertIn(backup.EXPECTED_IMAGE, command)
        self.assertIn("--pull=never", command)
        self.assertIn("type=volume,source=vault-data,target=/data,readonly", command)
        self.assertEqual(command[command.index("--network") + 1], "none")
        self.assertIn("--read-only", command)
        self.assertNotIn("-i", command)

    def test_actual_helper_code_produces_matching_inventory_and_tar(self):
        data = self.state / "helper-data"
        data.mkdir()
        (data / FILE_ID).write_bytes(CONTENT)
        (data / FILE_ID).chmod(0o600)
        def helper(code):
            code = code.replace("root=Path('/data')", "root=Path(" + repr(str(data)) + ")")
            return subprocess.run([sys.executable, "-c", code], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=10, check=True).stdout
        inventory = json.loads(helper(backup.INVENTORY_CODE))
        archive = self.state / "helper.tar"
        archive.write_bytes(helper(backup.ARCHIVE_CODE))
        archive.chmod(0o600)
        backup.validate_archive(archive, inventory)
        self.assertEqual(inventory[0]["sha256"], hashlib.sha256(CONTENT).hexdigest())

    def test_preflight_failure_replaces_stale_success_status_without_stopping_app(self):
        backup.write_json(self.status, {"status": "PASS", "run_id": "stale"})
        backend = FakeBackend(fail="preflight")
        result = self.run_backup(backend)
        persisted = json.loads(self.status.read_text())
        self.assertEqual(persisted["status"], "FAIL")
        self.assertNotEqual(persisted["run_id"], "stale")
        self.assertEqual(result["phase"], "PREFLIGHT")
        self.assertNotIn("stop", backend.events)


if __name__ == "__main__":
    unittest.main()
