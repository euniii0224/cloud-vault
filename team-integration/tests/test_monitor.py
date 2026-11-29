"""Local tests of failure handling, log cursors, rotation, and alert semantics.

They do not assert the live VMs passed. Real-source canaries are run separately.
"""

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SPEC = importlib.util.spec_from_file_location(
    "cv_monitor", Path(__file__).resolve().parents[1] / "ops" / "monitor.py"
)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


def journal(cursor, message="service ready", at=1700000000000000):
    return json.dumps({"__CURSOR": cursor, "__REALTIME_TIMESTAMP": str(at),
                       "MESSAGE": message}) + "\n"


class MonitorTests(unittest.TestCase):
    def test_failed_command_does_not_become_zero_or_echo_secret(self):
        response = subprocess.CompletedProcess([], 1, b"", b"password=do-not-print")
        with patch.object(M.subprocess, "run", return_value=response):
            with self.assertRaisesRegex(M.MonitorError, "^DOCKER_LOG_READ_FAILED$") as caught:
                M.command(["docker", "logs", "vault-app"], "DOCKER_LOG_READ_FAILED")
        self.assertNotIn("password", str(caught.exception))

    def test_docker_counts_exact_token_in_window_and_both_streams(self):
        now = M.timestamp("2026-11-30T00:00:00Z")
        good = b"2026-11-29T23:59:59.123456789Z WARNING:main:action=login_failed user=anonymous\n"
        stdout = (
            good + b"2026-11-29T23:59:59Z action=login_failed_extra user=ignored\n"
            + b"2026-11-29T23:50:00Z action=login_failed user=old\n"
            + b"2026-11-29T23:59:58Z notaction=login_failed user=ignored\n"
        )
        responses = [
            subprocess.CompletedProcess([], 0, ("a" * 64 + "|true|json-file\n").encode(), b""),
            subprocess.CompletedProcess([], 0, stdout, good),
        ]
        with patch.object(M.subprocess, "run", side_effect=responses):
            source, events = M.docker_source("vault-app", now, 300)
        self.assertEqual(len(events), 2)
        self.assertEqual(source["source_type"], "docker")
        self.assertNotIn("anonymous", json.dumps(events))

    def test_matching_docker_record_without_timestamp_is_error(self):
        with patch.object(M, "command", side_effect=["a" * 64 + "|true|json-file",
                                                    "action=login_failed user=anonymous\n"]):
            with self.assertRaises(M.MonitorError):
                M.docker_source("vault-app", 1700000000, 300)

    def test_threshold_crossing_rearms_without_alert_flood(self):
        source = {"source_fingerprint": "source"}
        one, state = M.app_evaluation(source, ["e"] * 5, None, 5)
        self.assertTrue(one["should_alert"])
        two, state = M.app_evaluation(source, ["e"] * 7, state, 5)
        self.assertFalse(two["should_alert"])
        three, state = M.app_evaluation(source, ["e"] * 4, state, 5)
        self.assertFalse(three["threshold_reached"])
        four, _ = M.app_evaluation(source, ["e"] * 5, state, 5)
        self.assertTrue(four["should_alert"])

    def test_check_does_not_create_state_or_alert_files(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "new-state"
            alert = Path(directory) / "new-log" / "alerts.jsonl"
            args = M.arguments(["--role", "app", "--check", "--state-dir", str(state),
                                "--alert-log", str(alert)])
            with patch.object(M, "docker_source", return_value=({
                "source_type": "docker", "source_fingerprint": "source",
            }, ["event"] * 6)):
                result = M.run(args)
            self.assertEqual(result["status"], "ready")
            self.assertEqual(result["count"], 6)
            self.assertFalse(result["alert_emitted"])
            self.assertFalse(state.exists())
            self.assertFalse(alert.exists())

    def test_journal_baseline_ignores_old_denials_then_counts_new(self):
        source = {"source_type": "journald", "unit": "mariadb.service",
                  "source_fingerprint": "journal-source"}
        old = [{"cursor": "c1", "denied": True, "at": 100}]
        with patch.object(M, "journal_rows", return_value=old):
            result, state = M.read_db(source, None)
        self.assertTrue(result["baseline_created"])
        self.assertEqual(result["count"], 0)
        new = [{"cursor": "c2", "denied": True, "at": 101},
               {"cursor": "c3", "denied": False, "at": 102}]
        with patch.object(M, "journal_rows", return_value=new):
            result, state = M.read_db(source, state)
        self.assertEqual(result["count"], 1)
        self.assertEqual(state["cursor"], "c3")

    def test_journal_cursor_loss_fails_instead_of_skipping_entries(self):
        source = {"unit": "mariadb.service"}
        with patch.object(M, "command", return_value=journal("different-cursor")) as cmd:
            with self.assertRaisesRegex(M.MonitorError, "JOURNAL_CURSOR_UNAVAILABLE"):
                M.journal_rows(source, "saved-cursor")
            self.assertIn("--lines=+1", cmd.call_args.args[0])

    def test_journal_empty_history_and_invalid_records_fail(self):
        source = {"source_type": "journald", "unit": "mariadb.service"}
        with patch.object(M, "journal_rows", return_value=[]):
            with self.assertRaisesRegex(M.MonitorError, "DB_JOURNAL_HISTORY_EMPTY"):
                M.read_db(source, None, check=True)
        with self.assertRaisesRegex(M.MonitorError, "INVALID_JOURNAL_RECORD"):
            M.parse_journal('{"MESSAGE":"Access denied"}\n')

    def test_db_config_uses_journal_and_rejects_silent_denial_logging(self):
        with patch.object(M, "command", side_effect=["active\n", "\t2\t/var/lib/mysql/\n"]):
            source = M.db_source()
        self.assertEqual(source["source_type"], "journald")
        with patch.object(M, "command", side_effect=["active\n", "\t1\t/var/lib/mysql/\n"]):
            with self.assertRaisesRegex(M.MonitorError, "DB_DENIAL_LOGGING_NOT_ENABLED"):
                M.db_source()

    def test_file_partial_record_rotation_and_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "error.log"
            path.write_bytes(b"old Access denied\n")
            source = {"source_type": "file", "path": str(path), "source_fingerprint": "source"}
            result, state = M.read_db(source, None)
            self.assertEqual(result["count"], 0)
            with path.open("ab") as out:
                out.write(b"new Access denied")
            result, partial_state = M.read_db(source, state)
            self.assertEqual(result["count"], 0)
            self.assertEqual(partial_state["offset"], state["offset"])
            with path.open("ab") as out:
                out.write(b"\n")
            result, state = M.read_db(source, partial_state)
            self.assertEqual(result["count"], 1)
            path.rename(path.with_suffix(".old"))
            path.write_bytes(b"rotated Access denied\n")
            result, state = M.read_db(source, state)
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["source_reset"], "file_rotated_or_truncated")
            path.write_bytes(b"Access denied\n")
            result, _ = M.read_db(source, state)
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["source_reset"], "file_rotated_or_truncated")

    def test_missing_file_is_error_not_zero_denials(self):
        with tempfile.TemporaryDirectory() as directory:
            source = {"source_type": "file", "path": str(Path(directory) / "missing"),
                      "source_fingerprint": "source"}
            with self.assertRaisesRegex(M.MonitorError, "DB_LOG_FILE_UNAVAILABLE"):
                M.read_db(source, None, check=True)

    def test_alert_retry_uses_stable_event_id(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "alerts.jsonl"
            alert = {"event_id": "one", "count": 5, "event": "login_failure_threshold"}
            self.assertTrue(M.append_alert(path, alert))
            self.assertFalse(M.append_alert(path, alert))
            self.assertEqual(len(path.read_text().splitlines()), 1)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_corrupt_state_is_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "app-monitor.json"
            path.write_text('{"version":1,"role":"app","last_checked_at":"bad"}')
            original = path.read_bytes()
            with self.assertRaisesRegex(M.MonitorError, "INVALID_MONITOR_STATE"):
                M.read_state(path, "app")
            self.assertEqual(path.read_bytes(), original)

    def test_successful_once_only_writes_sanitized_alert(self):
        with tempfile.TemporaryDirectory() as directory:
            state_dir = Path(directory) / "state"
            alert = Path(directory) / "logs" / "alerts.jsonl"
            args = M.arguments(["--role", "app", "--once", "--state-dir", str(state_dir),
                                "--alert-log", str(alert)])
            source = {"source_type": "docker", "source_fingerprint": "source"}
            with patch.object(M, "docker_source", return_value=(source, ["hashed-event"] * 6)):
                first = M.run(args)
                second = M.run(args)
            self.assertTrue(first["alert_emitted"])
            self.assertFalse(second["alert_emitted"])
            event = json.loads(alert.read_text())
            self.assertEqual(event["count"], 6)
            self.assertEqual(set(event), {"event_id", "timestamp", "role", "event", "count",
                                         "source_type", "source_fingerprint", "threshold", "window_seconds"})


if __name__ == "__main__":
    unittest.main()
