#!/usr/bin/env python3
"""Finish the verified dbfix deployment without installing or backing up again.

Run as msk after sudo -v. This recovery is pinned to the previously delivered
dbfix bundle. It preserves that bundle and the original execution report.
"""
from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import stat
import sys
import time
import types

EXPECTED_BUNDLE = "c3f6476b762a05a216f01e905954cea8f429b95b1289857be48ef3e5554e5ed9"
EXPECTED_INSTALLER = "5b341ef1c1f809c0108b2a2f853c3b1430d60ad34f8b836c65be73b898e45052"
BACKUP_PHASE = "PAIRED_BACKUP_RUNNING_APP_WILL_RESTART"
RUN_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{6}\Z")

# Embedded after review so the user transfers one file only.
BACKUP_VERIFIER = r'''
"""Read-only, root-only verifier embedded by the integration resume command."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import types
from datetime import datetime, timezone


SCRIPT = Path("/opt/cloudvault-team/paired_backup.py")
SCRIPT_SHA256 = "e0daac88b428bf5ca2f2e29018048193f17a3d6b9fc2d423b4153a1ab48d416b"
STATE = Path("/var/lib/cloudvault-team")
LOCK = Path("/run/lock/cloudvault-team-backup.lock")
UNIT = "cloudvault-team-backup.service"
UNIT_KEYS = ("LoadState", "ActiveState", "SubState", "MainPID", "Result",
             "ExecMainStatus", "ExecMainStartTimestamp")
REPORT_KEYS = ("schema_version", "operation", "run_id", "status", "phase",
               "started_at", "completed_at", "scope", "app_image_id",
               "app_running", "health", "private_backup", "app_pause_seconds",
               "pause_scope", "post_restart_health", "file_count", "payloads",
               "retention")


class VerifyError(Exception):
    pass


def require(condition, code):
    if not condition:
        raise VerifyError(code)


def root_directory_chain(path, private=False):
    for entry in reversed((path, *path.parents)):
        info = entry.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0,
                "UNSAFE_DIRECTORY")
    if private:
        require(stat.S_IMODE(path.lstat().st_mode) == 0o700,
                "DIRECTORY_NOT_PRIVATE")


def read_root_file(path, limit, private=False):
    root_directory_chain(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and info.st_nlink == 1, "UNSAFE_FILE")
        require(not (stat.S_IMODE(info.st_mode) & 0o022), "WRITABLE_FILE")
        if private:
            require(stat.S_IMODE(info.st_mode) == 0o600, "FILE_NOT_PRIVATE")
        require(0 < info.st_size <= limit, "FILE_SIZE_INVALID")
        data = stream.read(limit + 1)
        require(len(data) == info.st_size and len(data) <= limit,
                "FILE_CHANGED_OR_TOO_LARGE")
        return data


def aware_time(value):
    require(isinstance(value, str), "TIMESTAMP_INVALID")
    try:
        parsed = datetime.fromisoformat(value)
        require(parsed.tzinfo is not None and parsed.utcoffset() is not None,
                "TIMESTAMP_NOT_AWARE")
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise VerifyError("TIMESTAMP_INVALID") from None


def unit_state():
    command = ["systemctl", "show", UNIT, "--no-pager"]
    for key in UNIT_KEYS:
        command.extend(("-p", key))
    result = subprocess.run(command, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=15, check=False)
    require(result.returncode == 0 and len(result.stdout) <= 65536,
            "UNIT_QUERY_FAILED")
    values = dict(line.split("=", 1) for line in result.stdout.decode("utf-8").splitlines()
                  if "=" in line)
    require(values.get("LoadState") == "loaded", "UNIT_NOT_LOADED")
    require(values.get("ActiveState") == "inactive"
            and values.get("MainPID") == "0", "BACKUP_STILL_ACTIVE")
    require(values.get("Result") == "success"
            and values.get("ExecMainStatus") == "0", "BACKUP_UNIT_UNSUCCESSFUL")
    return {key: values.get(key, "") for key in UNIT_KEYS}


def verify():
    require(os.geteuid() == 0, "ROOT_REQUIRED")
    raw_input = sys.stdin.buffer.read(16385)
    require(len(raw_input) <= 16384, "INPUT_TOO_LARGE")
    expected = json.loads(raw_input)
    require(isinstance(expected, dict), "INPUT_INVALID")
    original_started = aware_time(expected.get("original_started_at"))
    expected_run = expected.get("expected_backup_run_id")
    require(expected_run is None or isinstance(expected_run, str), "INPUT_INVALID")

    source = read_root_file(SCRIPT, 256 * 1024)
    installed_digest = hashlib.sha256(source).hexdigest()
    require(installed_digest == SCRIPT_SHA256, "INSTALLED_SCRIPT_MISMATCH")
    backup_module = types.ModuleType("cloudvault_verified_paired_backup")
    backup_module.__file__ = str(SCRIPT)
    # Compile exactly the bytes already checked; do not import another pathname.
    exec(compile(source, str(SCRIPT), "exec"), backup_module.__dict__)
    require(backup_module.STATE_ROOT == STATE
            and backup_module.BACKUP_ROOT == STATE / "backups"
            and backup_module.STATUS_PATH == STATE / "backup-status.json"
            and backup_module.LOCK_PATH == LOCK, "INSTALLED_PATH_MISMATCH")

    root_directory_chain(LOCK.parent)
    fd = os.open(LOCK, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as lock_stream:
        info = os.fstat(lock_stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600,
                "UNSAFE_LOCK_FILE")
        try:
            fcntl.flock(lock_stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise VerifyError("BACKUP_LOCK_BUSY") from None

        root_directory_chain(STATE, private=True)
        root_directory_chain(backup_module.BACKUP_ROOT, private=True)
        unit_state()
        report = json.loads(read_root_file(backup_module.STATUS_PATH,
                                          1024 * 1024, private=True))
        require(isinstance(report, dict) and report.get("schema_version") == 1
                and report.get("operation") == "paired_backup"
                and report.get("status") == "PASS" and report.get("phase") == "COMPLETE"
                and report.get("post_restart_health") == "PASS"
                and report.get("health") == "PASS"
                and report.get("app_running") is True, "BACKUP_REPORT_NOT_COMPLETE")
        run_id = report.get("run_id")
        require(isinstance(run_id, str) and backup_module.RUN_RE.fullmatch(run_id),
                "BACKUP_RUN_ID_INVALID")
        require(expected_run is None or run_id == expected_run, "BACKUP_RUN_ID_MISMATCH")
        started = aware_time(report.get("started_at"))
        completed = aware_time(report.get("completed_at"))
        require(original_started <= started <= completed <= datetime.now(timezone.utc),
                "BACKUP_TIME_MISMATCH")
        destination = backup_module.BACKUP_ROOT / run_id
        require(report.get("private_backup") == str(destination), "BACKUP_PATH_MISMATCH")
        root_directory_chain(destination, private=True)

        try:
            validated_created = backup_module.valid_complete(destination)
        except Exception:
            raise VerifyError("BACKUP_CONTENT_VALIDATION_FAILED") from None
        manifest_bytes = read_root_file(destination / "manifest.json", 65536, private=True)
        manifest = json.loads(manifest_bytes)
        require(isinstance(manifest, dict), "MANIFEST_INVALID")
        require(validated_created == started
                and aware_time(manifest.get("created_at")) == started
                and started <= aware_time(manifest.get("completed_at")) <= completed,
                "MANIFEST_TIME_MISMATCH")
        require(manifest.get("schema_version") == 1 and manifest.get("state") == "COMPLETE"
                and manifest.get("run_id") == run_id
                and manifest.get("app_image_id") == report.get("app_image_id")
                == backup_module.EXPECTED_IMAGE
                and manifest.get("post_restart_health") == report.get("post_restart_health") == "PASS"
                and manifest.get("payloads") == report.get("payloads")
                and type(report.get("file_count")) is int and report["file_count"] >= 0
                and manifest.get("file_count") == report["file_count"],
                "REPORT_MANIFEST_MISMATCH")
        final_unit = unit_state()
        return {"status": "PASS", "backup": {key: report[key] for key in REPORT_KEYS if key in report},
                "unit_state": final_unit,
                "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
                "installed_script_sha256": installed_digest,
                "confirmed_at": datetime.now(timezone.utc).isoformat()}


try:
    output = verify()
except VerifyError as error:
    output = {"status": "FAIL", "error_code": str(error)}
except subprocess.TimeoutExpired:
    output = {"status": "FAIL", "error_code": "UNIT_QUERY_TIMEOUT"}
except (json.JSONDecodeError, UnicodeError):
    output = {"status": "FAIL", "error_code": "INVALID_JSON_OR_ENCODING"}
except OSError:
    output = {"status": "FAIL", "error_code": "VERIFIER_IO_FAILED"}
except KeyboardInterrupt:
    output = {"status": "FAIL", "error_code": "VERIFIER_INTERRUPTED"}
except Exception:
    output = {"status": "FAIL", "error_code": "VERIFIER_FAILED"}
print(json.dumps(output, ensure_ascii=True, separators=(",", ":")))
raise SystemExit(0 if output["status"] == "PASS" else 1)
'''

INSTALLED_VERIFIER = r'''
import hashlib,json,os,stat,sys
from pathlib import Path
p=json.load(sys.stdin)
if os.geteuid()!=0: raise SystemExit('ROOT_REQUIRED')
allowed={
 'db': {'/opt/cloudvault-team/monitor.py','/opt/cloudvault-team/check_db.py',
        '/etc/systemd/system/cloudvault-team-monitor@.service',
        '/etc/systemd/system/cloudvault-team-monitor@.timer'},
 'app': {'/opt/cloudvault-team/monitor.py',
         '/etc/systemd/system/cloudvault-team-monitor@.service',
         '/etc/systemd/system/cloudvault-team-monitor@.timer'},
 'frontend': {'/opt/cloudvault-team/paired_backup.py',
              '/etc/systemd/system/cloudvault-team-backup.service',
              '/etc/systemd/system/cloudvault-team-backup.timer'},
}
if set(p['files'])!=allowed.get(p['role']): raise SystemExit('INVALID_ROLE_FILES')
for name,expected in p['files'].items():
 path=Path(name)
 if any(x.is_symlink() for x in (path,*path.parents)): raise SystemExit('INSTALLED_SYMLINK')
 s=path.stat()
 if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode&0o022:
  raise SystemExit('INSTALLED_FILE_PERMISSIONS')
 if hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
  raise SystemExit('INSTALLED_FILE_CHANGED')
print(json.dumps({'status':'PASS','role':p['role'],'files':len(p['files'])}))
'''


def require(ok, code):
    if not ok:
        raise RuntimeError(code)


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value)
        require(parsed.tzinfo is not None, "TIMESTAMP_WITHOUT_TIMEZONE")
        return parsed
    except (ValueError, TypeError) as exc:
        raise RuntimeError("INVALID_TIMESTAMP") from exc


def private_json(path):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == os.getuid()
            and not s.st_mode & 0o077 and 0 < s.st_size <= 2 * 1024 * 1024,
            "UNSAFE_REPORT_FILE")
    data = path.read_bytes()
    value = json.loads(data)
    require(isinstance(value, dict), "INVALID_REPORT")
    return value, hashlib.sha256(data).hexdigest()


def verify_stage(stage):
    require(stage.is_absolute() and stage.is_relative_to(Path.home()), "INVALID_STAGE_PATH")
    require(not any(p.is_symlink() for p in (stage, *stage.parents)), "STAGE_SYMLINK")
    manifest = json.loads((stage / "bundle-manifest.json").read_bytes())
    entries = manifest.get("files")
    require(isinstance(entries, dict), "INVALID_MANIFEST")
    digest = hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(digest == manifest.get("bundle_id") == EXPECTED_BUNDLE, "UNEXPECTED_SOURCE_BUNDLE")
    for name, expected in entries.items():
        rel = PurePosixPath(name)
        require(not rel.is_absolute() and ".." not in rel.parts and "\\" not in name
                and ":" not in name, "INVALID_BUNDLE_PATH")
        path = stage / rel
        require(not any(p.is_symlink() for p in (path, *path.parents)), "BUNDLE_SYMLINK")
        require(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected,
                "SOURCE_BUNDLE_CHANGED")
    require(entries.get("ops/finish_integration.py") == EXPECTED_INSTALLER,
            "UNEXPECTED_INSTALLER")
    return manifest


def validate_original(report):
    require(report.get("bundle_id") == EXPECTED_BUNDLE and report.get("mode") == "apply"
            and report.get("phase") == BACKUP_PHASE
            and report.get("status") in {"RUNNING", "FAIL"}
            and isinstance(report.get("run_id"), str) and RUN_RE.fullmatch(report["run_id"]),
            "ORIGINAL_REPORT_NOT_RESUMABLE")
    timestamp(report.get("started_at"))
    installed = report.get("changes", [])
    require(isinstance(installed, list) and len(installed) == 3
            and all(isinstance(r, dict) and r.get("status") == "INSTALLED" for r in installed)
            and {r.get("role") for r in installed} == {"db", "app", "frontend"},
            "ORIGINAL_INSTALL_NOT_VERIFIED")
    checks = report.get("checks", {})
    require(isinstance(checks, dict), "ORIGINAL_CHECKS_MISSING")
    login = checks.get("login_failure_detection", {})
    denial = checks.get("database_denial_detection", {})
    require(login.get("http_statuses") == [401] * 6
            and login.get("new_login_failed_events", 0) >= 6
            and login.get("monitor", {}).get("alert_emitted") is True
            and login.get("monitor", {}).get("count", 0) >= 5,
            "ORIGINAL_LOGIN_DETECTION_NOT_VERIFIED")
    require(denial.get("client", {}).get("denied") is True
            and denial.get("client", {}).get("error_code") in {1045, 1698}
            and denial.get("monitor", {}).get("alert_emitted") is True
            and denial.get("monitor", {}).get("count", 0) >= 1,
            "ORIGINAL_DB_DETECTION_NOT_VERIFIED")
    require(checks.get("paired_backup_preflight", {}).get("status") == "READY",
            "ORIGINAL_BACKUP_PREFLIGHT_NOT_VERIFIED")


def find_original(evidence):
    candidates = []
    for path in evidence.glob("team-integration-*.json"):
        value, _ = private_json(path)
        if (value.get("bundle_id") == EXPECTED_BUNDLE and value.get("mode") == "apply"
                and value.get("phase") == BACKUP_PHASE and value.get("status") in {"RUNNING", "FAIL"}):
            validate_original(value)
            candidates.append((path, value))
    require(len(candidates) == 1, "ORIGINAL_REPORT_MISSING_OR_AMBIGUOUS")
    return candidates[0]


def process_identity(pid, stage):
    root = Path("/proc") / str(pid)
    try:
        if root.stat().st_uid != os.getuid():
            return None
        args = root.joinpath("cmdline").read_bytes().split(b"\0")
        args = [os.fsdecode(x) for x in args if x]
        if len(args) != 3 or not Path(args[0]).name.startswith("python"):
            return None
        if Path(args[1]).name != "finish_integration.py" or args[2] != "--apply":
            return None
        require(Path(args[1]) == stage / "ops/finish_integration.py", "ANOTHER_INSTALLER_RUNNING")
        fields = root.joinpath("stat").read_text().rsplit(") ", 1)[1].split()
        return args, fields[19]  # proc field 22: process start time
    except (FileNotFoundError, ProcessLookupError):
        return None


def stop_waiting_controller(stage):
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            identity = process_identity(int(entry.name), stage)
            if identity is not None:
                found.append((int(entry.name), identity))
    require(len(found) <= 1, "MULTIPLE_INSTALLERS_RUNNING")
    if not found:
        print("PREVIOUS_INSTALLER_ALREADY_EXITED", flush=True)
        return {"action": "already_exited"}
    pid, identity = found[0]
    require(process_identity(pid, stage) == identity, "INSTALLER_PROCESS_CHANGED")
    print("STOPPING_COMPLETED_BACKUP_WAIT", flush=True)
    descriptor = None
    try:
        if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
            descriptor = os.pidfd_open(pid)
            require(process_identity(pid, stage) == identity, "INSTALLER_PROCESS_CHANGED")
            signal.pidfd_send_signal(descriptor, signal.SIGINT)
        else:
            require(process_identity(pid, stage) == identity, "INSTALLER_PROCESS_CHANGED")
            os.kill(pid, signal.SIGINT)
    except ProcessLookupError:
        pass
    finally:
        if descriptor is not None:
            os.close(descriptor)
    deadline = time.monotonic() + 150
    next_notice = time.monotonic() + 15
    while process_identity(pid, stage) == identity:
        require(time.monotonic() < deadline, "PREVIOUS_INSTALLER_DID_NOT_EXIT")
        if time.monotonic() >= next_notice:
            print("WAITING_FOR_PREVIOUS_INSTALLER_EXIT", flush=True)
            next_notice = time.monotonic() + 15
        time.sleep(1)
    return {"action": "sent_SIGINT_to_verified_installer_only", "pid": pid}


def verify_installed(runner, module, stage):
    results = []
    for role, ip, names, stem in (
        ("db", module.DB, ("monitor.py", "check_db.py"), "cloudvault-team-monitor@"),
        ("app", module.APP, ("monitor.py",), "cloudvault-team-monitor@"),
        ("frontend", None, ("paired_backup.py",), "cloudvault-team-backup"),
    ):
        files = {"/opt/cloudvault-team/" + name: hashlib.sha256((stage / "ops" / name).read_bytes()).hexdigest()
                 for name in names}
        for suffix in ("service", "timer"):
            name = stem + "." + suffix
            files["/etc/systemd/system/" + name] = hashlib.sha256((stage / "deploy/systemd" / name).read_bytes()).hexdigest()
        data = json.dumps({"role": role, "files": files}).encode()
        if ip:
            result = runner.remote_json(ip, ["python3", "-c", INSTALLED_VERIFIER], data=data)
        else:
            result = json.loads(runner.command(["sudo", "-n", "python3", "-c", INSTALLED_VERIFIER], data=data))
        require(result.get("status") == "PASS", "INSTALLED_OPERATIONS_CHANGED")
        results.append(result)
    runner.report["checks"]["installed_operations_hashes"] = results


def verify_backup(runner, original, expected_run=None):
    payload = {"original_started_at": original["started_at"], "expected_backup_run_id": expected_run}
    result = json.loads(runner.command(["sudo", "-n", "python3", "-c", BACKUP_VERIFIER],
                                      data=json.dumps(payload).encode(), timeout=180, allowed=(0, 1)))
    if result.get("status") != "PASS":
        code = result.get("error_code", "COMPLETED_BACKUP_NOT_VERIFIED")
        require(isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,80}", code),
                "INVALID_BACKUP_VERIFIER_RESULT")
        raise RuntimeError("BACKUP_VERIFY_" + code)
    return result


def finalize_only(runner, module):
    # The pinned old installer predates finalize_operations(). These are its
    # exact remaining operations; apply_operations/run_backup_service are never called.
    runner.phase("ENABLE_VERIFIED_OPERATIONS_TIMERS")
    for role, ip in (("app", module.APP), ("db", module.DB)):
        initial = runner.remote_json(ip, ["python3", "/opt/cloudvault-team/monitor.py", "--role", role, "--once"])
        require(initial.get("status") == "ok", "PRODUCTION_MONITOR_BASELINE_FAILED")
        runner.report["checks"][role + "_production_monitor"] = initial
        runner.enable_timer(ip, "cloudvault-team-monitor@" + role + ".timer")
    runner.enable_timer(None, "cloudvault-team-backup.timer")
    runner.health()
    runner.report["checks"]["post_apply_service"] = "PASS"


def resume(runner, module, stage):
    runner.phase("VERIFY_COMPLETED_BACKUP_FOR_RESUME")
    original_path, original = find_original(runner.evidence)
    verified = verify_backup(runner, original)
    backup_id = verified["backup"]["run_id"]
    print("EXISTING_BACKUP_PAIR_VERIFIED", flush=True)
    action = stop_waiting_controller(stage)
    print("PREVIOUS_WAIT_CLOSED", flush=True)
    original, original_hash = private_json(original_path)
    validate_original(original)
    runner.report["resume"] = {
        "reason": "Completed backup report was not detected by the installer wait condition.",
        "source_report": str(original_path), "source_report_sha256": original_hash,
        "source_run_id": original["run_id"], "source_status": original["status"],
        "source_bundle_id": EXPECTED_BUNDLE,
        "resume_tool_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "controller_action": action, "backup_reexecuted": False,
        "original_report_preserved": True,
    }
    runner.preflight()
    runner.phase("VERIFY_INSTALLED_OPERATIONS_AND_COMPLETED_BACKUP")
    verify_installed(runner, module, stage)
    verified = verify_backup(runner, original, backup_id)
    for name in ("login_failure_detection", "database_denial_detection", "paired_backup_preflight"):
        runner.report["checks"][name] = copy.deepcopy(original["checks"][name])
    runner.report["resume"]["checks_reused_from_original"] = [
        "login_failure_detection", "database_denial_detection", "paired_backup_preflight"]
    runner.report["previous_installation"] = copy.deepcopy(original["changes"])
    runner.report["checks"]["new_paired_backup"] = verified["backup"]
    runner.report["checks"]["backup_systemd_service"] = verified["unit_state"]
    runner.report["checks"]["existing_backup_revalidation"] = {
        k: v for k, v in verified.items() if k not in {"backup", "unit_state"}}
    runner.save()
    finalize_only(runner, module)
    runner.finish()
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=Path.home() / "cloudvault-team-dbfix-ec_ppfy3/team-integration")
    args = parser.parse_args()
    runner = None
    lock = None
    try:
        require(os.geteuid() != 0, "RUN_AS_MSK_AFTER_SUDO_V")
        require(BACKUP_VERIFIER != "__VERIFIER_PENDING__", "INCOMPLETE_RESUME_TOOL")
        verify_stage(args.stage)
        lock_path = Path.home() / "cloudvault-ops" / ".integration-resume.lock"
        lock_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        require(not lock_path.parent.is_symlink(), "UNSAFE_RESUME_DIRECTORY")
        lock = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        installer = args.stage / "ops/finish_integration.py"
        module = types.ModuleType("cloudvault_verified_dbfix")
        module.__file__ = str(installer)
        exec(compile(installer.read_bytes(), str(installer), "exec"), module.__dict__)
        runner = module.Runner(True)
        runner.command(["sudo", "-n", "true"])
        return resume(runner, module, args.stage)
    except (Exception, KeyboardInterrupt) as exc:
        if runner is not None:
            runner.fail(exc)
        else:
            print("INTEGRATION_RESUME_STOPPED", flush=True)
            print("ERROR_TYPE: " + type(exc).__name__, flush=True)
            print("ERROR_CODE: " + (str(exc) if isinstance(exc, RuntimeError) else "RESUME_PREFLIGHT_FAILED"), flush=True)
        return 1
    finally:
        if lock is not None:
            os.close(lock)


if __name__ == "__main__":
    raise SystemExit(main())
