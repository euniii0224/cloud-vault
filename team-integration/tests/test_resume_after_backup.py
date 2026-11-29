"""Resume controller regressions; remote commands and process signals are mocked."""

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "cloudvault_resume_controller_test", ROOT / "ops/resume_after_backup.py")
resume = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = resume
SPEC.loader.exec_module(resume)
FINISH_SPEC = importlib.util.spec_from_file_location(
    "cloudvault_resume_failure_runner_test", ROOT / "ops/finish_integration.py")
finish = importlib.util.module_from_spec(FINISH_SPEC)
sys.modules[FINISH_SPEC.name] = finish
FINISH_SPEC.loader.exec_module(finish)


def original_report():
    return {
        "bundle_id": resume.EXPECTED_BUNDLE, "mode": "apply",
        "phase": resume.BACKUP_PHASE, "status": "RUNNING",
        "run_id": "20261129T164110Z-123abc",
        "started_at": "2026-11-29T16:41:10+00:00",
        "changes": [{"role": role, "status": "INSTALLED"}
                    for role in ("db", "app", "frontend")],
        "checks": {
            "login_failure_detection": {
                "http_statuses": [401] * 6, "new_login_failed_events": 6,
                "monitor": {"alert_emitted": True, "count": 6}},
            "database_denial_detection": {
                "client": {"denied": True, "error_code": 1045},
                "monitor": {"alert_emitted": True, "count": 1}},
            "paired_backup_preflight": {"status": "READY"},
        },
    }


def private_report(path, report):
    path.write_text(json.dumps(report), encoding="utf-8")
    path.chmod(0o600)
    return path


def verified_backup(run_id="20261129T164846Z-abcdef"):
    return {
        "status": "PASS",
        "backup": {"run_id": run_id, "status": "PASS", "phase": "COMPLETE",
                   "post_restart_health": "PASS"},
        "unit_state": {"ActiveState": "inactive", "MainPID": "0",
                       "ExecMainStartTimestamp": "", "Result": "success",
                       "ExecMainStatus": "0"},
        "manifest_sha256": "a" * 64,
    }


def mock_runner():
    runner = Mock()
    runner.report = {"status": "RUNNING", "checks": {}, "changes": [],
                     "security_gate": "FAILED"}
    runner.remote_json.return_value = {"status": "ok"}
    runner.phase.side_effect = lambda phase: runner.report.update(phase=phase)
    for name in ("install", "apply_operations", "monitor_probe", "run_backup_service"):
        getattr(runner, name).side_effect = AssertionError(name + " must not run during resume")
    return runner


class OriginalReportTests(unittest.TestCase):
    def test_stopped_or_running_original_report_is_resumable(self):
        for status in ("RUNNING", "FAIL"):
            with self.subTest(status=status):
                report = original_report()
                report["status"] = status
                resume.validate_original(report)

    def test_wrong_bundle_phase_mode_or_completed_run_is_rejected(self):
        for key, value in (
            ("bundle_id", "0" * 64), ("phase", "READ_ONLY_DB_POLICY"),
            ("mode", "check"), ("status", "PASS"), ("run_id", "../../old"),
        ):
            with self.subTest(key=key):
                report = original_report()
                report[key] = value
                with self.assertRaisesRegex(RuntimeError, "ORIGINAL_REPORT_NOT_RESUMABLE"):
                    resume.validate_original(report)

    def test_missing_or_failed_installs_cannot_be_reused(self):
        for changes in ([], [{"role": "db", "status": "FAILED"}] * 3,
                        [{"role": "db", "status": "INSTALLED"}] * 3):
            with self.subTest(changes=changes):
                report = original_report()
                report["changes"] = changes
                with self.assertRaisesRegex(RuntimeError, "ORIGINAL_INSTALL_NOT_VERIFIED"):
                    resume.validate_original(report)

    def test_unverified_login_and_database_probes_are_rejected(self):
        mutations = (
            ("login_failure_detection", {"http_statuses": [200] * 6}, "LOGIN"),
            ("login_failure_detection", {"new_login_failed_events": 0}, "LOGIN"),
            ("login_failure_detection", {"monitor": {"alert_emitted": False, "count": 6}}, "LOGIN"),
            ("database_denial_detection", {"client": {"denied": False, "error_code": 1045}}, "DB"),
            ("database_denial_detection", {"client": {"denied": True, "error_code": 2003}}, "DB"),
            ("database_denial_detection", {"monitor": {"alert_emitted": True, "count": 0}}, "DB"),
        )
        for name, delta, kind in mutations:
            with self.subTest(name=name, delta=delta):
                report = original_report()
                report["checks"][name].update(delta)
                with self.assertRaisesRegex(RuntimeError, "ORIGINAL_" + kind + "_DETECTION_NOT_VERIFIED"):
                    resume.validate_original(report)

    def test_failed_backup_preflight_is_rejected(self):
        report = original_report()
        report["checks"]["paired_backup_preflight"]["status"] = "FAIL"
        with self.assertRaisesRegex(RuntimeError, "ORIGINAL_BACKUP_PREFLIGHT_NOT_VERIFIED"):
            resume.validate_original(report)

    def test_find_original_rejects_missing_or_ambiguous_reports(self):
        with tempfile.TemporaryDirectory() as temporary:
            evidence = Path(temporary)
            with self.assertRaisesRegex(RuntimeError, "ORIGINAL_REPORT_MISSING_OR_AMBIGUOUS"):
                resume.find_original(evidence)
            first = private_report(evidence / "team-integration-one.json", original_report())
            self.assertEqual(resume.find_original(evidence)[0], first)
            second = original_report()
            second["run_id"] = "20261129T164111Z-654abc"
            private_report(evidence / "team-integration-two.json", second)
            with self.assertRaisesRegex(RuntimeError, "ORIGINAL_REPORT_MISSING_OR_AMBIGUOUS"):
                resume.find_original(evidence)

    def test_find_original_does_not_select_an_old_incomplete_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            report = original_report()
            report.update(phase="READ_ONLY_DB_POLICY", status="FAIL")
            private_report(Path(temporary) / "team-integration-old.json", report)
            with self.assertRaisesRegex(RuntimeError, "ORIGINAL_REPORT_MISSING_OR_AMBIGUOUS"):
                resume.find_original(Path(temporary))

    def test_report_world_readable_or_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = private_report(Path(temporary) / "report.json", original_report())
            path.chmod(0o644)
            with self.assertRaisesRegex(RuntimeError, "UNSAFE_REPORT_FILE"):
                resume.private_json(path)
            path.chmod(0o600)
            linked = Path(temporary) / "link.json"
            linked.symlink_to(path)
            with self.assertRaisesRegex(RuntimeError, "UNSAFE_REPORT_FILE"):
                resume.private_json(linked)


class PinnedStageTests(unittest.TestCase):
    def test_current_bundle_file_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            stage = home / "stage/team-integration"
            (stage / "ops").mkdir(parents=True)
            entries = {}
            for name in ("finish_integration.py", "paired_backup.py"):
                payload = ("# fixture " + name).encode()
                (stage / "ops" / name).write_bytes(payload)
                entries["ops/" + name] = hashlib.sha256(payload).hexdigest()
            bundle_id = hashlib.sha256(json.dumps(
                entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            manifest = {"files": entries, "bundle_id": bundle_id}
            (stage / "bundle-manifest.json").write_text(json.dumps(manifest))
            with patch.object(Path, "home", return_value=home), \
                 patch.object(resume, "EXPECTED_BUNDLE", bundle_id), \
                 patch.object(resume, "EXPECTED_INSTALLER", entries["ops/finish_integration.py"]):
                self.assertEqual(resume.verify_stage(stage), manifest)
                (stage / "ops/paired_backup.py").write_text("# modified payload")
                with self.assertRaisesRegex(RuntimeError, "SOURCE_BUNDLE_CHANGED"):
                    resume.verify_stage(stage)
                entries["ops/paired_backup.py"] = hashlib.sha256(b"# modified payload").hexdigest()
                manifest["bundle_id"] = hashlib.sha256(json.dumps(
                    entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                (stage / "bundle-manifest.json").write_text(json.dumps(manifest))
                with self.assertRaisesRegex(RuntimeError, "UNEXPECTED_SOURCE_BUNDLE"):
                    resume.verify_stage(stage)


class ProcessSelectionTests(unittest.TestCase):
    def identity(self, argv, *, uid=None):
        cmdline = b"\0".join(arg.encode() for arg in argv) + b"\0"
        procstat = "123 (python3) " + " ".join(["S"] + ["0"] * 18 + ["4242"])
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_uid=os.getuid() if uid is None else uid)), \
             patch.object(Path, "read_bytes", return_value=cmdline), \
             patch.object(Path, "read_text", return_value=procstat):
            return resume.process_identity(123, Path("/home/msk/stage/team-integration"))

    def test_only_exact_installer_command_is_selected(self):
        argv = ["/usr/bin/python3", "/home/msk/stage/team-integration/ops/finish_integration.py", "--apply"]
        self.assertEqual(self.identity(argv), (argv, "4242"))

    def test_bootstrap_resume_check_and_other_owner_are_not_selected(self):
        for argv in (
            ["python3", "-"], ["python3", "-c", "print('bootstrap')"],
            ["python3", "/home/msk/stage/team-integration/ops/finish_integration.py", "--check"],
            ["python3", "/home/msk/resume_after_backup.py", "--apply"],
        ):
            with self.subTest(argv=argv):
                self.assertIsNone(self.identity(argv))
        self.assertIsNone(self.identity(
            ["python3", "/home/msk/stage/team-integration/ops/finish_integration.py", "--apply"],
            uid=os.getuid() + 1))

    def test_different_installer_path_blocks_instead_of_signalling_it(self):
        with self.assertRaisesRegex(RuntimeError, "ANOTHER_INSTALLER_RUNNING"):
            self.identity(["python3", "/home/msk/another/ops/finish_integration.py", "--apply"])

    def test_changed_process_identity_is_never_signalled(self):
        stage = Path("/home/msk/stage/team-integration")
        with patch.object(Path, "iterdir", return_value=[Path("/proc/123")]), \
             patch.object(resume, "process_identity", side_effect=[(["python3", str(stage / "ops/finish_integration.py"), "--apply"], "4242"), None]), \
             patch.object(os, "kill") as kill, \
             patch.object(resume.signal, "pidfd_send_signal", create=True) as pidfd_signal:
            with self.assertRaisesRegex(RuntimeError, "INSTALLER_PROCESS_CHANGED"):
                resume.stop_waiting_controller(stage)
        kill.assert_not_called()
        pidfd_signal.assert_not_called()


class ResumeFlowTests(unittest.TestCase):
    def test_backup_verification_forwards_original_time_and_expected_run(self):
        runner = mock_runner()
        verified = verified_backup()
        runner.command.return_value = json.dumps(verified).encode()
        original = original_report()
        self.assertEqual(resume.verify_backup(runner, original, verified["backup"]["run_id"]), verified)
        argv = runner.command.call_args.args[0]
        self.assertEqual(argv[:4], ["sudo", "-n", "python3", "-c"])
        self.assertEqual(argv[4], resume.BACKUP_VERIFIER)
        self.assertEqual(json.loads(runner.command.call_args.kwargs["data"]), {
            "original_started_at": original["started_at"],
            "expected_backup_run_id": verified["backup"]["run_id"],
        })

    def test_backup_verifier_failure_cannot_be_accepted(self):
        runner = mock_runner()
        runner.command.return_value = b'{"status":"FAIL","error_code":"BACKUP_RUN_ID_MISMATCH"}'
        with self.assertRaisesRegex(RuntimeError, "BACKUP_VERIFY_BACKUP_RUN_ID_MISMATCH"):
            resume.verify_backup(runner, original_report(), "20261129T164846Z-abcdef")

    def test_finalize_only_runs_monitor_baselines_timers_and_health(self):
        runner = mock_runner()
        module = SimpleNamespace(APP="172.16.100.4", DB="172.16.100.3")
        resume.finalize_only(runner, module)
        self.assertEqual(runner.remote_json.call_args_list, [
            call(module.APP, ["python3", "/opt/cloudvault-team/monitor.py", "--role", "app", "--once"]),
            call(module.DB, ["python3", "/opt/cloudvault-team/monitor.py", "--role", "db", "--once"]),
        ])
        self.assertEqual(runner.enable_timer.call_args_list, [
            call(module.APP, "cloudvault-team-monitor@app.timer"),
            call(module.DB, "cloudvault-team-monitor@db.timer"),
            call(None, "cloudvault-team-backup.timer"),
        ])
        runner.health.assert_called_once_with()
        self.assertEqual(runner.report["checks"]["post_apply_service"], "PASS")
        self.assertEqual(runner.report["security_gate"], "FAILED")
        for name in ("install", "apply_operations", "monitor_probe", "run_backup_service"):
            getattr(runner, name).assert_not_called()

    def test_failed_monitor_or_health_prevents_completion(self):
        module = SimpleNamespace(APP="172.16.100.4", DB="172.16.100.3")
        for phase in ("monitor", "health"):
            with self.subTest(phase=phase):
                runner = mock_runner()
                if phase == "monitor":
                    runner.remote_json.return_value = {"status": "error"}
                else:
                    runner.health.side_effect = RuntimeError("HEALTH_FAILED")
                with self.assertRaises(RuntimeError):
                    resume.finalize_only(runner, module)
                self.assertNotIn("post_apply_service", runner.report["checks"])
                runner.finish.assert_not_called()

    def test_resume_rechecks_same_backup_and_preserves_original_checks(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = private_report(Path(temporary) / "original.json", original_report())
            before = source.read_bytes()
            original = original_report()
            verified = verified_backup()
            runner = mock_runner()
            module = SimpleNamespace(APP="172.16.100.4", DB="172.16.100.3")
            runner.finish.side_effect = lambda: runner.report.update(status="PASS")
            with patch.object(resume, "find_original", return_value=(source, original)), \
                 patch.object(resume, "verify_backup", return_value=verified) as verify, \
                 patch.object(resume, "stop_waiting_controller", return_value={"action": "already_exited"}), \
                 patch.object(resume, "verify_installed") as installed, \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(resume.resume(runner, module, Path(temporary)), 0)
            self.assertEqual(verify.call_count, 2)
            self.assertEqual(verify.call_args_list[0].args, (runner, original))
            self.assertEqual(verify.call_args_list[1].args, (runner, original, verified["backup"]["run_id"]))
            installed.assert_called_once_with(runner, module, Path(temporary))
            runner.preflight.assert_called_once_with()
            runner.finish.assert_called_once_with()
            self.assertEqual(runner.report["status"], "PASS")
            self.assertFalse(runner.report["resume"]["backup_reexecuted"])
            self.assertEqual(source.read_bytes(), before)
            self.assertEqual(runner.report["previous_installation"], original["changes"])
            self.assertEqual(runner.report["checks"]["login_failure_detection"], original["checks"]["login_failure_detection"])
            for name in ("install", "apply_operations", "monitor_probe", "run_backup_service"):
                getattr(runner, name).assert_not_called()

    def test_second_verification_failure_prevents_finish_and_timer_enable(self):
        with tempfile.TemporaryDirectory() as temporary:
            original = original_report()
            source = private_report(Path(temporary) / "original.json", original)
            runner = mock_runner()
            with patch.object(resume, "find_original", return_value=(source, original)), \
                 patch.object(resume, "verify_backup", side_effect=[verified_backup(), RuntimeError("BACKUP_RUN_ID_MISMATCH")]), \
                 patch.object(resume, "stop_waiting_controller", return_value={"action": "already_exited"}), \
                 patch.object(resume, "verify_installed"), \
                 contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(RuntimeError, "BACKUP_RUN_ID_MISMATCH"):
                    resume.resume(runner, SimpleNamespace(), Path(temporary))
            runner.finish.assert_not_called()
            runner.enable_timer.assert_not_called()
            self.assertNotEqual(runner.report["status"], "PASS")

    def test_failed_probe_after_controller_exit_stops_before_new_checks(self):
        runner = mock_runner()
        original = original_report()
        changed = copy.deepcopy(original)
        changed["checks"]["database_denial_detection"]["monitor"]["alert_emitted"] = False
        with patch.object(resume, "find_original", return_value=(Path("original.json"), original)), \
             patch.object(resume, "verify_backup", return_value=verified_backup()), \
             patch.object(resume, "stop_waiting_controller"), \
             patch.object(resume, "private_json", return_value=(changed, "b" * 64)), \
             contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "ORIGINAL_DB_DETECTION_NOT_VERIFIED"):
                resume.resume(runner, SimpleNamespace(), Path("/home/msk/stage"))
        runner.preflight.assert_not_called()
        runner.finish.assert_not_called()

    def test_main_records_failure_without_marking_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            stage = home / "stage"
            (stage / "ops").mkdir(parents=True)
            (stage / "ops/finish_integration.py").write_text("# Loaded test module supplies Runner\n")
            runner = finish.Runner.__new__(finish.Runner)
            runner.report = {"status": "RUNNING", "checks": {}, "phase": "TEST"}
            runner.run_id = "20261129T165500Z-abcdef"
            runner.result_path = home / "failed.json"
            runner.private = home
            runner.timer_previous = []
            runner.backup_service_started = False
            runner.command = Mock(return_value=b"")
            runner.finish = Mock()
            module = SimpleNamespace(Runner=Mock(return_value=runner))
            with patch.object(Path, "home", return_value=home), \
                 patch.object(resume.os, "geteuid", return_value=1000), \
                 patch.object(resume, "verify_stage"), \
                 patch.object(resume.types, "ModuleType", return_value=module), \
                 patch.object(resume, "resume", side_effect=RuntimeError("INSTALLED_OPERATIONS_CHANGED")), \
                 patch.object(sys, "argv", ["resume_after_backup.py", "--stage", str(stage)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(resume.main(), 1)
            result = json.loads(runner.result_path.read_text())
            self.assertEqual(result["status"], "FAIL")
            self.assertEqual(result["error_code"], "INSTALLED_OPERATIONS_CHANGED")
            runner.finish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
