"""Installer failure-path tests. All remote calls and HTTP requests are mocked."""

import contextlib
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

MODULE_PATH = Path(__file__).resolve().parents[1] / "ops" / "finish_integration.py"
SPEC = importlib.util.spec_from_file_location("cloudvault_finish_integration", MODULE_PATH)
finish = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = finish
SPEC.loader.exec_module(finish)

CRITICAL = (
    "ops/finish_integration.py", "ops/monitor.py", "ops/check_db.py",
    "ops/paired_backup.py", "evidence/runtime-baseline.json",
    "deploy/systemd/cloudvault-team-monitor@.service",
    "deploy/systemd/cloudvault-team-monitor@.timer",
    "deploy/systemd/cloudvault-team-backup.service",
    "deploy/systemd/cloudvault-team-backup.timer",
)


def write_manifest(root, entries):
    value = {"files": entries, "bundle_id": hashlib.sha256(
        json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()}
    (root / "bundle-manifest.json").write_text(json.dumps(value))
    return value


def make_bundle(root):
    entries = {}
    for name in CRITICAL:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        content = ("fixture: " + name).encode()
        path.write_bytes(content)
        entries[name] = hashlib.sha256(content).hexdigest()
    write_manifest(root, entries)
    return entries


def bare_runner(directory, apply=True):
    runner = finish.Runner.__new__(finish.Runner)
    runner.apply = apply
    runner.run_id = "20261130T001500Z-abcdef"
    runner.report = {"checks": {}, "changes": [], "phase": "TEST"}
    runner.timer_previous = []
    runner.backup_service_started = False
    runner.result_path = directory / "result.json"
    runner.private = directory
    runner.save = Mock()
    runner.phase = lambda phase: runner.report.update(phase=phase)
    return runner


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "bundle"
        self.root.mkdir()
        self.entries = make_bundle(self.root)

    def test_valid_bundle_then_modified_file_is_rejected(self):
        finish.read_manifest(self.root)
        (self.root / "ops/monitor.py").write_text("tampered")
        with self.assertRaisesRegex(RuntimeError, "BUNDLE_FILE_CHANGED"):
            finish.read_manifest(self.root)

    def test_absolute_and_traversal_paths_are_rejected(self):
        for name in ("../escape.txt", "/tmp/escape.txt", "ops\\escape.txt", "C:escape.txt"):
            with self.subTest(name=name):
                write_manifest(self.root, {**self.entries, name: "0" * 64})
                with self.assertRaisesRegex(RuntimeError, "INVALID_MANIFEST_PATH"):
                    finish.read_manifest(self.root)

    def test_parent_directory_symlink_is_rejected(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "payload.py").write_text("outside bundle")
        (self.root / "linked").symlink_to(outside, target_is_directory=True)
        entries = {**self.entries, "linked/payload.py": hashlib.sha256(
            (outside / "payload.py").read_bytes()).hexdigest()}
        write_manifest(self.root, entries)
        with self.assertRaisesRegex(RuntimeError, "BUNDLE_SYMLINK"):
            finish.read_manifest(self.root)

    def test_missing_required_file_and_empty_manifest_are_rejected(self):
        for entries in ({}, {k: v for k, v in self.entries.items() if k != "ops/check_db.py"}):
            with self.subTest(entries=list(entries)):
                write_manifest(self.root, entries)
                with self.assertRaisesRegex(RuntimeError, "INCOMPLETE_BUNDLE_MANIFEST"):
                    finish.read_manifest(self.root)

    def test_bundle_id_corruption_is_rejected(self):
        value = write_manifest(self.root, self.entries)
        value["bundle_id"] = "0" * 64
        (self.root / "bundle-manifest.json").write_text(json.dumps(value))
        with self.assertRaisesRegex(RuntimeError, "BUNDLE_ID_MISMATCH"):
            finish.read_manifest(self.root)


class OrchestrationTests(unittest.TestCase):
    def test_check_mode_does_not_install_or_send_probes(self):
        runner = Mock()
        with patch.object(finish, "Runner", return_value=runner), \
             patch.object(sys, "argv", ["finish_integration.py", "--check"]):
            self.assertEqual(finish.main(), 0)
        runner.preflight.assert_called_once_with()
        runner.finish.assert_called_once_with()
        runner.apply_operations.assert_not_called()
        runner.install.assert_not_called()
        runner.monitor_probe.assert_not_called()

    def test_live_db_policy_failure_stops_before_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "evidence").mkdir()
            runtime = {
                "image_id": "sha256:" + "a" * 64, "running": True,
                "user": "storage", "readonly_rootfs": True, "cap_drop": ["ALL"],
                "security_opt": ["no-new-privileges:true"], "memory": 1,
                "nano_cpus": 1, "pids_limit": 128, "port_bindings": {},
            }
            paths = {
                "/usr/share/nginx/html/index.html": "web/index.html",
                "/usr/share/nginx/html/style.css": "web/style.css",
                "/usr/share/nginx/html/app.js": "web/app.js",
                "/etc/nginx/nginx.conf": "web/nginx.conf",
                "/etc/nginx/templates/default.conf.template": "web/default.conf.template",
            }
            hashes = {"app/main.py": "b" * 64, "app/requirements.txt": "c" * 64,
                      **{name: "d" * 64 for name in paths.values()}}
            baseline = {"input_zip_sha256": "e" * 64, "app": runtime,
                        "web": runtime, "source_files": hashes}
            (root / "evidence/runtime-baseline.json").write_text(json.dumps(baseline))
            runner = bare_runner(root)
            runner.command = Mock(return_value=b"")
            runner.health = Mock()
            def remote(ip, args, **kwargs):
                if args == ["id", "-u"]:
                    return b"0\n"
                return "\n".join("d" * 64 + "  " + p for p in paths).encode()
            runner.remote = Mock(side_effect=remote)
            def remote_json(ip, args, **kwargs):
                if args[1] == "inspect":
                    return runtime
                return {"main.py": "b" * 64, "requirements.txt": "c" * 64}
            runner.remote_json = Mock(side_effect=remote_json)
            runner.run_script = Mock(return_value={"status": "FAIL", "checks": []})
            runner.apply_operations = Mock()
            runner.finish = Mock()
            with patch.object(finish, "ROOT", root), \
                 patch.object(finish.os, "geteuid", return_value=1000), \
                 patch.object(finish.pwd, "getpwnam", return_value=object()), \
                 patch.object(finish, "read_manifest", return_value={"bundle_id": "f" * 64}), \
                 patch.object(finish, "Runner", return_value=runner), \
                 patch.object(sys, "argv", ["finish_integration.py", "--apply"]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(finish.main(), 1)
            runner.run_script.assert_called_once_with(finish.DB, "check_db.py")
            runner.apply_operations.assert_not_called()
            runner.finish.assert_not_called()
            self.assertEqual(runner.report["error_code"], "DB_POLICY_NOT_PASS")


class DatabaseFailureOutputTests(unittest.TestCase):
    def test_actual_collection_error_is_printed_without_raw_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            runner = bare_runner(Path(temporary))
            runner.report["phase"] = "READ_ONLY_DB_POLICY"
            check = {"status": "ERROR", "error": {
                "stage": "server", "type": "INVALID_METADATA_JSON"},
                "metadata": "private-stdout-marker"}
            completed = finish.subprocess.CompletedProcess(
                [], 2, json.dumps(check).encode(), b"private-stderr-marker")
            output = io.StringIO()
            with patch.object(finish.subprocess, "run", return_value=completed), \
                 contextlib.redirect_stdout(output):
                with self.assertRaisesRegex(RuntimeError, "COMMAND_FAILED_EXIT_2") as caught:
                    runner.command(["test-only"])
                runner.fail(caught.exception)
            text = output.getvalue()
            line = next(line for line in text.splitlines() if line.startswith("DB_CHECK_DETAIL: "))
            self.assertEqual(json.loads(line.split(": ", 1)[1]), {
                "status": "ERROR", "error_stage": "server",
                "error_type": "INVALID_METADATA_JSON"})
            self.assertNotIn("private-stdout-marker", text)
            self.assertNotIn("private-stderr-marker", text)
            self.assertEqual(runner.report["status"], "FAIL")

    def test_policy_output_contains_only_known_failing_names(self):
        check = {"status": "FAIL", "checks": [
            {"name": "listen_address", "status": "FAIL", "detail": "private-detail"},
            {"name": "schema_minimum_privileges", "status": "FAIL"},
            {"name": "server_metadata", "status": "PASS"},
            {"name": "private-detail", "status": "FAIL"},
        ]}
        self.assertEqual(finish.db_failure_summary(check), {
            "status": "FAIL", "failed_checks": ["listen_address", "schema_minimum_privileges"]})

    def test_malformed_or_unknown_diagnostics_are_not_echoed(self):
        values = [None, [], "private-value", {
            "status": ["ERROR"], "error": {"stage": ["server"],
                "type": "SECRET_PASSWORD", "sql_error_code": "1045 private-value"},
            "checks": [None, "private-value", {"status": "FAIL", "name": ["listen_address"]}],
        }, {"status": "private-value", "error": "private-value", "checks": "private-value"}]
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(finish.db_failure_summary(value), {})
        self.assertEqual(finish.db_failure_summary({"status": "ERROR", "error": {
            "stage": "accounts", "type": "SQL_QUERY_FAILED", "sql_error_code": "1054"}}), {
                "status": "ERROR", "error_stage": "accounts", "error_type": "SQL_QUERY_FAILED",
                "sql_error_code": "1054"})

    def test_collection_error_still_stops_before_apply(self):
        with tempfile.TemporaryDirectory() as temporary:
            runner = bare_runner(Path(temporary))
            def preflight():
                runner.report.update(phase="READ_ONLY_DB_POLICY", last_check={
                    "status": "ERROR", "error": {"stage": "server", "type": "INVALID_METADATA_JSON"}})
                raise RuntimeError("COMMAND_FAILED_EXIT_2")
            runner.preflight = Mock(side_effect=preflight)
            runner.apply_operations = Mock()
            runner.finish = Mock()
            with patch.object(finish, "Runner", return_value=runner), \
                 patch.object(sys, "argv", ["finish_integration.py", "--apply"]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(finish.main(), 1)
            runner.apply_operations.assert_not_called()
            runner.finish.assert_not_called()
            self.assertEqual(runner.report["error_code"], "COMMAND_FAILED_EXIT_2")


class TimerRecoveryTests(unittest.TestCase):
    def run_failed_enable(self, active, enabled):
        runner = bare_runner(Path("/test-only"))
        calls = []
        unit = "cloudvault-team-monitor@app.timer"
        def command(ip, args, **kwargs):
            calls.append((ip, args))
            if args[1] == "show":
                return f"ActiveState={active}\nUnitFileState={enabled}\n".encode()
            if args[1] == "enable":
                # systemctl can create the enable symlink before start fails.
                raise RuntimeError("INJECTED_PARTIAL_ENABLE_FAILURE")
            return b""
        runner.unit_command = Mock(side_effect=command)
        with self.assertRaisesRegex(RuntimeError, "PARTIAL_ENABLE"):
            runner.enable_timer(finish.APP, unit)
        with contextlib.redirect_stdout(io.StringIO()):
            runner.fail(RuntimeError("INJECTED_PARTIAL_ENABLE_FAILURE"))
        return calls, unit

    def test_failed_partial_enable_is_tracked_and_reverted(self):
        calls, unit = self.run_failed_enable("inactive", "disabled")
        self.assertIn((finish.APP, ["systemctl", "disable", unit]), calls)
        self.assertIn((finish.APP, ["systemctl", "stop", unit]), calls)
        self.assertTrue(all(args[-1] == unit for _, args in calls if args[1] in ("disable", "stop")))

    def test_previously_enabled_inactive_timer_keeps_enabled_state(self):
        calls, unit = self.run_failed_enable("inactive", "enabled")
        self.assertNotIn((finish.APP, ["systemctl", "disable", unit]), calls)
        self.assertIn((finish.APP, ["systemctl", "stop", unit]), calls)

    def test_previously_active_enabled_timer_is_left_running(self):
        calls, unit = self.run_failed_enable("active", "enabled")
        self.assertFalse(any(args[1] in ("disable", "stop") for _, args in calls))


class BackupServiceTests(unittest.TestCase):
    def configured_runner(self, terminal_result="success", report_status="PASS", old_states=(),
                          terminal_start="200"):
        runner = bare_runner(Path("/test-only"))
        states = list(old_states) + [
            "ActiveState=inactive\nResult=" + terminal_result +
            "\nExecMainStatus=" + ("0" if terminal_result == "success" else "1") +
            "\nExecMainStartTimestampMonotonic=" + terminal_start + "\n"
        ]
        def unit_command(ip, args, **kwargs):
            if args[-2:] == ["--property=ActiveState", "--value"]:
                return b"failed\n"
            if args[-2:] == ["--property=ExecMainStartTimestampMonotonic", "--value"]:
                return b"100\n"
            if args[1] == "show":
                return states.pop(0).encode()
            return b""
        runner.unit_command = Mock(side_effect=unit_command)
        now = datetime.now(timezone.utc)
        previous = {"run_id": "20261129T160000Z-abcdef", "status": "PASS",
                    "started_at": (now - timedelta(hours=1)).isoformat()}
        report = {"schema_version": 1, "operation": "paired_backup",
                  "run_id": "20261129T164846Z-123abc", "status": report_status,
                  "phase": "COMPLETE", "post_restart_health": "PASS",
                  "started_at": (now + timedelta(seconds=30)).isoformat(),
                  "completed_at": (now + timedelta(seconds=90)).isoformat()}
        reports = [previous] * (1 + len(old_states)) + [report]
        runner.command = Mock(side_effect=lambda *args, **kwargs: json.dumps(reports.pop(0)).encode())
        return runner, states, report

    def test_old_failed_and_inactive_job_states_are_ignored_until_fresh_run(self):
        old = [f"ActiveState={state}\nResult=exit-code\nExecMainStatus=1\n"
               "ExecMainStartTimestampMonotonic=100\n" for state in ("failed", "inactive")]
        runner, states, report = self.configured_runner(old_states=old)
        with patch.object(finish.time, "sleep"):
            self.assertEqual(runner.run_backup_service(), report)
        self.assertEqual(states, [])
        self.assertEqual(runner.command.call_count, 4)
        runner.command.assert_called_with(
            ["sudo", "-n", "cat", "/var/lib/cloudvault-team/backup-status.json"], allowed=(0, 1))
        self.assertFalse(runner.backup_service_started)

    def test_complete_fresh_backup_is_accepted_after_oneshot_gc(self):
        for timestamp in ("0", ""):
            with self.subTest(timestamp=timestamp):
                runner, states, report = self.configured_runner(terminal_start=timestamp)
                with patch.object(finish.time, "sleep"):
                    self.assertEqual(runner.run_backup_service(), report)
                self.assertEqual(states, [])
                self.assertFalse(runner.backup_service_started)
                self.assertEqual(runner.report["backup_request"]["previous_run_id"],
                                 "20261129T160000Z-abcdef")

    def test_new_unit_with_stale_or_same_run_report_does_not_pass(self):
        for change in ("old_time", "same_run", "missing_timezone"):
            with self.subTest(change=change):
                runner, _, report = self.configured_runner()
                if change == "old_time":
                    report["started_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
                elif change == "same_run":
                    report["run_id"] = "20261129T160000Z-abcdef"
                else:
                    report["started_at"] = datetime.now().isoformat()
                with patch.object(finish.time, "sleep"), \
                     self.assertRaisesRegex(RuntimeError, "STALE_BACKUP_STATUS"):
                    runner.run_backup_service()
                self.assertTrue(runner.backup_service_started)

    def test_gc_state_with_stale_report_is_ignored_until_new_report(self):
        stale_state = "ActiveState=inactive\nResult=success\nExecMainStatus=0\nExecMainStartTimestampMonotonic=0\n"
        runner, states, report = self.configured_runner(old_states=[stale_state], terminal_start="0")
        with patch.object(finish.time, "sleep"):
            self.assertEqual(runner.run_backup_service(), report)
        self.assertEqual(states, [])
        self.assertEqual(runner.command.call_count, 3)

    def test_incomplete_or_unhealthy_backup_cannot_pass_after_gc(self):
        for key, value in (("phase", "CAPTURING_PAIR"), ("post_restart_health", "FAIL"),
                           ("completed_at", "invalid"), ("status", "FAIL")):
            with self.subTest(key=key):
                runner, _, report = self.configured_runner(terminal_start="0")
                report[key] = value
                with patch.object(finish.time, "sleep"), \
                     self.assertRaisesRegex(RuntimeError, "BACKUP_SERVICE_FAILED"):
                    runner.run_backup_service()
                self.assertTrue(runner.backup_service_started)

    def test_unit_failure_or_failed_report_cannot_be_accepted_as_pass(self):
        for terminal_result, report_status in (("exit-code", "PASS"), ("success", "FAIL")):
            with self.subTest(unit=terminal_result, report=report_status):
                runner, _, _ = self.configured_runner(terminal_result, report_status)
                with patch.object(finish.time, "sleep"), \
                     self.assertRaisesRegex(RuntimeError, "BACKUP_SERVICE_FAILED"):
                    runner.run_backup_service()
                self.assertTrue(runner.backup_service_started)

    def test_failure_with_started_backup_stops_service_and_recovers_only_app(self):
        runner = bare_runner(Path("/test-only"))
        runner.backup_service_started = True
        runner.unit_command = Mock(return_value=b"")
        runner.remote = Mock(return_value=b"vault-app\n")
        runner.health = Mock()
        with contextlib.redirect_stdout(io.StringIO()):
            runner.fail(RuntimeError("BACKUP_SERVICE_FAILED"))
        runner.unit_command.assert_called_once_with(None,
            ["systemctl", "stop", "cloudvault-team-backup.service"], timeout=240)
        runner.remote.assert_called_once_with(finish.APP, ["docker", "start", "vault-app"], timeout=60)
        runner.health.assert_called_once_with()
        self.assertEqual(runner.report["status"], "FAIL")
        self.assertEqual(runner.report["failure_service_recovery"], "PASS")

    def test_finalize_only_initializes_monitors_timers_and_health(self):
        runner = bare_runner(Path("/test-only"))
        runner.remote_json = Mock(return_value={"status": "ok"})
        runner.enable_timer = Mock()
        runner.health = Mock()
        runner.install = Mock()
        runner.monitor_probe = Mock()
        runner.run_backup_service = Mock()
        runner.finalize_operations()
        self.assertEqual(runner.remote_json.call_count, 2)
        self.assertEqual(runner.enable_timer.call_count, 3)
        runner.health.assert_called_once_with()
        runner.install.assert_not_called()
        runner.monitor_probe.assert_not_called()
        runner.run_backup_service.assert_not_called()
        self.assertEqual(runner.report["checks"]["post_apply_service"], "PASS")


class Response(io.BytesIO):
    status = 200


class ProbeTests(unittest.TestCase):
    def setup_probe(self, new_events=6, http_status=401):
        runner = bare_runner(Path("/test-only"))
        runner.remote = Mock(return_value=b"1785478500.0\n")
        db_reads = 0
        def remote_json(ip, args, **kwargs):
            nonlocal db_reads
            if "/opt/cloudvault-team/monitor.py" in args:
                role = args[args.index("--role") + 1]
                if role == "db":
                    db_reads += 1
                    return {"baseline_created": db_reads == 1, "alert_emitted": db_reads > 1,
                            "count": 0 if db_reads == 1 else 1}
                return {"alert_emitted": True, "count": 6}
            if args[0] == "docker":
                return {"denied": True, "error_code": 1045}
            return {"new_login_failed_events": new_events}
        runner.remote_json = Mock(side_effect=remote_json)
        requests = []
        def opened(request, **kwargs):
            requests.append(request)
            if isinstance(request, str):
                self.assertEqual(request, finish.BASE_URL + "/api/session")
                return Response(b'{"csrf":"test-csrf-token"}')
            raise urllib.error.HTTPError(request.full_url, http_status, "test", None,
                                         io.BytesIO(b'{"error":"Invalid credentials"}'))
        opener = Mock()
        opener.open.side_effect = opened
        return runner, opener, requests

    def test_probe_fetches_cookie_session_and_sends_six_csrf_login_attempts(self):
        runner, opener, requests = self.setup_probe()
        with patch.object(finish.urllib.request, "build_opener", return_value=opener) as build, \
             patch.object(finish.time, "sleep"):
            runner.monitor_probe()
        self.assertTrue(any(isinstance(arg, urllib.request.HTTPCookieProcessor)
                            for arg in build.call_args.args))
        self.assertEqual(len(requests), 7)
        for request in requests[1:]:
            self.assertEqual(request.full_url, finish.BASE_URL + "/api/login")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("X-csrf-token"), "test-csrf-token")
            payload = json.loads(request.data)
            self.assertRegex(payload["username"], r"^cv_probe_[a-f0-9]{20}$")
        self.assertEqual(runner.report["checks"]["login_failure_detection"]["new_login_failed_events"], 6)
        self.assertEqual(runner.report["checks"]["login_failure_detection"]["http_statuses"], [401] * 6)

    def test_old_logs_or_csrf_rejection_cannot_count_as_success(self):
        for new_events, http_status, code in (
            (5, 401, "LOGIN_AUDIT_EVENTS_MISSING"),
            (6, 403, "LOGIN_PROBE_DID_NOT_REACH_AUTH_CHECK"),
        ):
            with self.subTest(code=code):
                runner, opener, _ = self.setup_probe(new_events, http_status)
                with patch.object(finish.urllib.request, "build_opener", return_value=opener), \
                     patch.object(finish.time, "sleep"), self.assertRaisesRegex(RuntimeError, code):
                    runner.monitor_probe()
                self.assertNotIn("login_failure_detection", runner.report["checks"])


if __name__ == "__main__":
    unittest.main()
