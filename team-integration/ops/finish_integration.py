#!/usr/bin/env python3
"""Apply and verify the team operations layer from the OpenNebula frontend.

Run as the existing msk user after sudo -v. --check performs read-only checks.
--apply installs only this project's operations files and timers, exercises
both detectors, and takes one paired backup. It never rebuilds the app/web.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.cookiejar
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import secrets
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DB, APP, WEB = "172.16.100.3", "172.16.100.4", "172.16.100.5"
BASE_URL = "http://" + WEB
SSH = [
    "sudo", "-n", "-H", "-u", "oneadmin", "ssh", "-T",
    "-i", "/var/lib/one/.ssh/id_rsa", "-o", "IdentitiesOnly=yes",
    "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
    "-o", "UserKnownHostsFile=/var/lib/one/.ssh/known_hosts",
    "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=4",
]

# Values read by this program cannot include Config.Env, commands, or auth data.
INSPECT = (
    '{"image_id":{{json .Image}},"running":{{json .State.Running}},'
    '"user":{{json .Config.User}},"readonly_rootfs":{{json .HostConfig.ReadonlyRootfs}},'
    '"cap_drop":{{json .HostConfig.CapDrop}},"security_opt":{{json .HostConfig.SecurityOpt}},'
    '"memory":{{json .HostConfig.Memory}},"nano_cpus":{{json .HostConfig.NanoCpus}},'
    '"pids_limit":{{json .HostConfig.PidsLimit}},"port_bindings":{{json .HostConfig.PortBindings}}}'
)

INSTALL = r'''
import base64, hashlib, json, os, re
from pathlib import Path
os.umask(0o077)
if os.geteuid() != 0: raise SystemExit("ROOT_REQUIRED")
p=json.load(__import__('sys').stdin)
roles={
 'app': {'monitor.py'},
 'db': {'monitor.py','check_db.py'},
 'frontend': {'paired_backup.py'},
}
role=p['role']; assert role in roles
assert re.fullmatch(r'[0-9]{8}T[0-9]{6}Z-[a-f0-9]{6}',p['run_id'])
base=Path('/opt/cloudvault-team')
state=Path('/var/lib/cloudvault-team')
for folder in (base,state,Path('/var/log/cloudvault-team')):
 if folder.is_symlink(): raise SystemExit('SYMLINK_DIRECTORY')
 folder.mkdir(mode=0o750 if folder==base else 0o700,parents=True,exist_ok=True)
 if folder.stat().st_uid!=0: raise SystemExit('UNEXPECTED_DIRECTORY_OWNER')
record=state/'installed-files.json'
if record.is_symlink(): raise SystemExit('SYMLINK_RECORD')
previous=json.loads(record.read_text()) if record.exists() else {}
unitnames=({'cloudvault-team-monitor@.service','cloudvault-team-monitor@.timer'}
           if role!='frontend' else {'cloudvault-team-backup.service','cloudvault-team-backup.timer'})
targets=[]
for name, item in p['files'].items():
 if name in roles[role]: target=base/name; mode=0o640
 elif name in unitnames: target=Path('/etc/systemd/system')/name; mode=0o644
 else: raise SystemExit('UNEXPECTED_PAYLOAD')
 data=base64.b64decode(item['data'],validate=True)
 if hashlib.sha256(data).hexdigest()!=item['sha256']: raise SystemExit('PAYLOAD_HASH')
 if target.is_symlink(): raise SystemExit('SYMLINK_TARGET')
 if target.exists():
  current=hashlib.sha256(target.read_bytes()).hexdigest()
  if current!=item['sha256'] and previous.get(str(target))!=current:
   raise SystemExit('UNMANAGED_EXISTING_FILE')
 targets.append((target,mode,data,item['sha256']))
backup=state/'install-backups'/p['run_id']
for target,mode,data,digest in targets:
 if target.exists() and target.read_bytes()!=data:
  backup.mkdir(mode=0o700,parents=True,exist_ok=True)
  (backup/target.name).write_bytes(target.read_bytes())
 tmp=target.with_name('.'+target.name+'.tmp-'+p['run_id'])
 fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode)
 with os.fdopen(fd,'wb') as f: f.write(data)
 os.chmod(tmp,mode); os.replace(tmp,target)
 previous[str(target)]=digest
tmp=state/('installed-files.'+p['run_id']+'.tmp')
tmp.write_text(json.dumps(previous,indent=2)+'\n'); os.replace(tmp,record)
print(json.dumps({'status':'INSTALLED','role':role,'files':len(targets)}))
'''


def require(ok: bool, code: str) -> None:
    if not ok:
        raise RuntimeError(code)


def db_failure_summary(check: object) -> dict:
    """Expose only known diagnostic labels, never raw SQL output or metadata."""
    if not isinstance(check, dict):
        return {}
    stages = set((
        "preflight server database tables columns keys foreign_key_rules accounts "
        "global_privileges schema_privileges table_privileges column_privileges "
        "roles proxy_privileges routine_privileges evaluate"
    ).split())
    kinds = set((
        "ROOT_SOCKET_ACCESS_REQUIRED MARIADB_CLIENT_MISSING SQL_TIMEOUT "
        "CLIENT_EXECUTION_FAILED SQL_QUERY_FAILED METADATA_OUTPUT_TOO_LARGE "
        "INVALID_METADATA_JSON INVALID_POLICY_ARGUMENT INCOMPLETE_METADATA"
    ).split())
    names = set((
        "server_metadata listen_address local_infile_disabled name_resolution_disabled "
        "server_utf8mb4 database_utf8mb4 table_engines app_columns_and_order "
        "primary_keys username_unique file_owner_foreign_key account_host_restricted "
        "anonymous_accounts_absent public_role_absent no_global_privileges "
        "schema_minimum_privileges no_table_grants no_column_grants no_role_grants "
        "no_proxy_grants no_routine_grants"
    ).split())
    summary = {}
    status = check.get("status")
    if isinstance(status, str) and status in {"ERROR", "FAIL"}:
        summary["status"] = status
    error = check.get("error")
    if isinstance(error, dict):
        for key, allowed in (("stage", stages), ("type", kinds)):
            value = error.get(key)
            if isinstance(value, str) and value in allowed:
                summary["error_" + key] = value
        code = error.get("sql_error_code")
        if isinstance(code, str) and re.fullmatch(r"[0-9]{3,5}", code):
            summary["sql_error_code"] = code
    checks = check.get("checks")
    if isinstance(checks, list):
        failed = sorted({row["name"] for row in checks if isinstance(row, dict)
                         and row.get("status") == "FAIL" and isinstance(row.get("name"), str)
                         and row["name"] in names})
        if failed:
            summary["failed_checks"] = failed
    return summary


def read_manifest(root: Path) -> dict:
    manifest = json.loads((root / "bundle-manifest.json").read_text())
    entries = manifest["files"]
    require(isinstance(entries, dict) and {
        "ops/finish_integration.py", "ops/monitor.py", "ops/check_db.py",
        "ops/paired_backup.py", "evidence/runtime-baseline.json",
        "deploy/systemd/cloudvault-team-monitor@.service",
        "deploy/systemd/cloudvault-team-monitor@.timer",
        "deploy/systemd/cloudvault-team-backup.service",
        "deploy/systemd/cloudvault-team-backup.timer",
    }.issubset(entries), "INCOMPLETE_BUNDLE_MANIFEST")
    for name, digest in entries.items():
        rel = PurePosixPath(name)
        require(not rel.is_absolute() and ".." not in rel.parts
                and "\\" not in name and ":" not in name, "INVALID_MANIFEST_PATH")
        path = root / rel
        require(all(not (root.joinpath(*rel.parts[:i])).is_symlink()
                    for i in range(1, len(rel.parts) + 1)), "BUNDLE_SYMLINK")
        require(path.is_file() and not path.is_symlink(), "BUNDLE_FILE_MISSING")
        require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, "BUNDLE_FILE_CHANGED:" + name)
    computed = hashlib.sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    require(computed == manifest["bundle_id"], "BUNDLE_ID_MISMATCH")
    return manifest


def inspect_matches(actual: dict, expected: dict) -> bool:
    keys = ("image_id", "user", "readonly_rootfs", "cap_drop", "security_opt",
            "memory", "nano_cpus", "pids_limit", "port_bindings")
    return actual.get("running") is True and all(actual.get(k) == expected.get(k) for k in keys)


class Runner:
    def __init__(self, apply: bool):
        os.umask(0o077)
        self.apply = apply
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + secrets.token_hex(3)
        self.home = Path.home()
        self.evidence = self.home / "cloudvault-evidence"
        self.private = self.home / "cloudvault-private" / "integration-errors"
        for folder in (self.evidence, self.private):
            require(not folder.is_symlink(), "UNEXPECTED_OUTPUT_SYMLINK")
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            require(folder.stat().st_uid == os.getuid(), "UNEXPECTED_OUTPUT_OWNER")
            folder.chmod(0o700)
        self.result_path = self.evidence / ("team-integration-" + self.run_id + ".json")
        self.report = {
            "status": "RUNNING", "mode": "apply" if apply else "check",
            "run_id": self.run_id, "started_at": datetime.now(timezone.utc).isoformat(),
            "checks": {}, "changes": [], "security_gate": "FAILED",
            "security_note": "The existing HIGH 53 findings remain unapproved; operations validation is separate.",
        }
        self.timer_previous: list[tuple[str | None, str, bool, bool]] = []
        self.backup_service_started = False

    def save(self):
        tmp = self.result_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.report, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(self.result_path)

    def phase(self, name):
        self.report["phase"] = name
        self.save()
        print(name, flush=True)

    def command(self, args, *, data=None, timeout=90, allowed=(0,)):
        try:
            options = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
            r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **options)
        except subprocess.TimeoutExpired as e:
            raise RuntimeError("COMMAND_TIMEOUT") from e
        if r.returncode not in allowed:
            detail = self.private / (self.run_id + ".txt")
            with detail.open("ab") as f:
                f.write((self.report.get("phase", "unknown") + "\n").encode() + r.stderr[-16000:] + b"\n")
            # Our check scripts emit sanitized JSON; retain it in the report if available.
            try:
                safe = json.loads(r.stdout)
                if isinstance(safe, dict) and "status" in safe:
                    self.report["last_check"] = safe
            except (ValueError, UnicodeError):
                pass
            raise RuntimeError("COMMAND_FAILED_EXIT_" + str(r.returncode))
        return r.stdout

    def remote(self, ip, args, *, data=None, timeout=90):
        return self.command(SSH + ["root@" + ip, shlex.join(args)], data=data, timeout=timeout)

    def remote_json(self, ip, args, **kwargs):
        return json.loads(self.remote(ip, args, **kwargs))

    def health(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(BASE_URL + "/api/health", timeout=30) as response:
            require(response.status == 200 and json.load(response) == {"status": "ok"}, "HEALTH_FAILED")
        self.report["checks"]["web_app_db_health"] = "PASS"

    def run_script(self, ip, name, args=()):
        return self.remote_json(ip, ["python3", "-", *args], data=(ROOT / "ops" / name).read_bytes(), timeout=120)

    def preflight(self):
        self.phase("INTEGRATION_PREFLIGHT")
        require(os.geteuid() != 0, "RUN_AS_MSK_AFTER_SUDO_V")
        pwd.getpwnam("oneadmin")
        self.command(["sudo", "-n", "true"])
        manifest = read_manifest(ROOT)
        self.report["bundle_id"] = manifest["bundle_id"]
        baseline = json.loads((ROOT / "evidence/runtime-baseline.json").read_text())
        self.report["input_collection_sha256"] = baseline["input_zip_sha256"]
        for ip in (DB, APP, WEB):
            require(self.remote(ip, ["id", "-u"]).strip() == b"0", "REMOTE_ROOT_REQUIRED")
        self.health()
        for role, ip in (("app", APP), ("web", WEB)):
            actual = self.remote_json(ip, ["docker", "inspect", "--format", INSPECT, "vault-" + role])
            self.report["checks"][role + "_runtime"] = actual
            require(inspect_matches(actual, baseline[role]), role.upper() + "_RUNTIME_CHANGED")
        app_hashes = self.remote_json(APP, ["docker", "exec", "vault-app", "python", "-c",
            "import hashlib,json;from pathlib import Path;print(json.dumps({p:hashlib.sha256(Path('/srv',p).read_bytes()).hexdigest() for p in ['main.py','requirements.txt']}))"])
        web_paths = {
            "/usr/share/nginx/html/index.html": "web/index.html",
            "/usr/share/nginx/html/style.css": "web/style.css",
            "/usr/share/nginx/html/app.js": "web/app.js",
            "/etc/nginx/nginx.conf": "web/nginx.conf",
            "/etc/nginx/templates/default.conf.template": "web/default.conf.template",
        }
        web_lines = self.remote(WEB, ["docker", "exec", "vault-web", "sha256sum", *web_paths]).decode().splitlines()
        web_hashes = {parts[1].lstrip("*"): parts[0] for parts in (line.split(maxsplit=1) for line in web_lines)}
        require(all(baseline["source_files"]["app/" + name] == digest for name, digest in app_hashes.items())
                and set(app_hashes) == {"main.py", "requirements.txt"}, "APP_SOURCE_CHANGED")
        require(set(web_hashes) == set(web_paths) and all(baseline["source_files"][web_paths[p]] == digest for p, digest in web_hashes.items()), "WEB_SOURCE_CHANGED")
        self.report["checks"]["selected_runtime_source_files"] = {"status": "PASS", "count": 7}
        self.phase("READ_ONLY_DB_POLICY")
        db = self.run_script(DB, "check_db.py")
        require(db["status"] == "PASS", "DB_POLICY_NOT_PASS")
        self.report["checks"]["database_policy"] = db
        self.phase("LOG_SOURCE_PREFLIGHT")
        for role, ip in (("app", APP), ("db", DB)):
            log = self.run_script(ip, "monitor.py", ["--role", role, "--check"])
            require(log["status"] == "ready", role.upper() + "_LOG_SOURCE_UNAVAILABLE")
            self.report["checks"][role + "_log_source"] = log
        self.phase("CURRENT_SERVICE_LINKS")
        code = ("import json,os;from sqlalchemy import create_engine,text;"
                "e=create_engine(os.environ['DATABASE_URL']);"
                "c=e.connect();u=c.execute(text('SELECT CURRENT_USER()')).scalar();"
                "print(json.dumps({'account':u}));c.close()")
        account = self.remote_json(APP, ["docker", "exec", "vault-app", "python", "-c", code])
        require(account == {"account": "vault@172.16.100.4"}, "APP_DB_ACCOUNT_MISMATCH")
        self.report["checks"]["app_database_account"] = account
        for origin, target, port, expected, label in (
            (APP, DB, 3306, True, "APP_TO_DB"), (WEB, APP, 8000, True, "WEB_TO_APP"),
            (WEB, DB, 3306, False, "WEB_TO_DB_BLOCK"), (DB, APP, 8000, False, "DB_TO_APP_BLOCK"),
        ):
            net = "import socket,json\ns=socket.socket();s.settimeout(5)\ntry:\n s.connect((" + repr(target) + "," + str(port) + "));ok=True\nexcept OSError:\n ok=False\nfinally:\n s.close()\nprint(json.dumps({'connected':ok}))\n"
            result = self.remote_json(origin, ["python3", "-c", net])
            require(result.get("connected") is expected, "NETWORK_POLICY_" + label)
            self.report["checks"][label] = "PASS"
        self.save()

    def install(self, role, ip=None):
        names = {"app": ["monitor.py"], "db": ["monitor.py", "check_db.py"], "frontend": ["paired_backup.py"]}[role]
        payload = {"role": role, "run_id": self.run_id, "files": {}}
        paths = [ROOT / "ops" / name for name in names]
        stem = "cloudvault-team-backup" if role == "frontend" else "cloudvault-team-monitor@"
        paths += [ROOT / "deploy/systemd" / (stem + "." + suffix) for suffix in ("service", "timer")]
        for path in paths:
            data = path.read_bytes()
            payload["files"][path.name] = {"data": base64.b64encode(data).decode(), "sha256": hashlib.sha256(data).hexdigest()}
        encoded = json.dumps(payload).encode()
        if ip:
            result = self.remote_json(ip, ["python3", "-c", INSTALL], data=encoded)
        else:
            result = json.loads(self.command(["sudo", "-n", "python3", "-c", INSTALL], data=encoded))
        require(result.get("status") == "INSTALLED", "INSTALL_FAILED")
        self.report["changes"].append(result)
        self.save()

    def monitor_probe(self):
        self.phase("REAL_LOG_DETECTION_PROBES")
        state = "/var/lib/cloudvault-team/probes/" + self.run_id
        alert = "/var/log/cloudvault-team/probe-" + self.run_id + ".jsonl"

        def watch(role, ip):
            return self.remote_json(ip, ["python3", "/opt/cloudvault-team/monitor.py", "--role", role,
                "--once", "--state-dir", state, "--alert-log", alert])

        before_db = watch("db", DB)
        require(before_db["baseline_created"], "DB_PROBE_BASELINE_NOT_NEW")
        app_clock = float(self.remote(APP, ["python3", "-c", "import time;print(time.time())"]).strip())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        with opener.open(BASE_URL + "/api/session", timeout=30) as response:
            csrf = json.load(response)["csrf"]
        data = json.dumps({"username": "cv_probe_" + secrets.token_hex(10), "password": "invalid-probe-only"}).encode()
        statuses = []
        for _ in range(6):
            request = urllib.request.Request(BASE_URL + "/api/login", data=data,
                headers={"Content-Type": "application/json", "X-CSRF-Token": csrf}, method="POST")
            try:
                with opener.open(request, timeout=30) as response:
                    statuses.append(response.status)
            except urllib.error.HTTPError as e:
                statuses.append(e.code)
                e.close()
            time.sleep(0.3)
        require(statuses == [401] * 6, "LOGIN_PROBE_DID_NOT_REACH_AUTH_CHECK")
        count_code = (
            "import json,re,subprocess;"
            "r=subprocess.run(['docker','logs','--timestamps','--since'," + repr(str(app_clock)) + ",'vault-app'],capture_output=True,text=True,check=True);"
            "n=sum(bool(re.search(r'(?<![A-Za-z0-9_])action=login_failed(?:\\s|$)',line)) for line in (r.stdout+'\\n'+r.stderr).splitlines());"
            "print(json.dumps({'new_login_failed_events':n}))"
        )
        observed = self.remote_json(APP, ["python3", "-c", count_code])
        require(observed["new_login_failed_events"] >= 6, "LOGIN_AUDIT_EVENTS_MISSING")
        app_alert = watch("app", APP)
        require(app_alert.get("alert_emitted") is True and app_alert.get("count", 0) >= 5, "APP_ALERT_NOT_EMITTED")
        self.report["checks"]["login_failure_detection"] = {"http_statuses": statuses, **observed, "monitor": app_alert}
        probe_user = "cvprobe_" + secrets.token_hex(8)
        bad_db = (
            "import json,pymysql\n"
            "try:\n c=pymysql.connect(host='172.16.100.3',port=3306,user=" + repr(probe_user) + ",password='invalid-probe-only',connect_timeout=8,read_timeout=8,write_timeout=8);c.close();code=0\n"
            "except pymysql.MySQLError as e:\n code=int(e.args[0])\n"
            "print(json.dumps({'denied':code in (1045,1698),'error_code':code}))\n"
        )
        deny = self.remote_json(APP, ["docker", "exec", "vault-app", "python", "-c", bad_db])
        require(deny.get("denied") is True, "DB_PROBE_NOT_AUTH_DENIAL")
        db_alert = {}
        for _ in range(5):
            time.sleep(2)
            db_alert = watch("db", DB)
            if db_alert.get("alert_emitted") is True and db_alert.get("count", 0) >= 1:
                break
        require(db_alert.get("alert_emitted") is True and db_alert.get("count", 0) >= 1, "DB_ALERT_NOT_EMITTED")
        self.report["checks"]["database_denial_detection"] = {"client": deny, "monitor": db_alert}
        self.save()

    def unit_command(self, ip, args, **kwargs):
        return self.remote(ip, args, **kwargs) if ip else self.command(["sudo", "-n", *args], **kwargs)

    def enable_timer(self, ip, name):
        self.unit_command(ip, ["systemctl", "daemon-reload"])
        current = self.unit_command(ip, ["systemctl", "show", name, "--property=ActiveState,UnitFileState"]).decode()
        previous = dict(line.split("=", 1) for line in current.splitlines() if "=" in line)
        require(previous.get("UnitFileState") in ("enabled", "disabled"), "UNEXPECTED_TIMER_ENABLE_STATE")
        self.timer_previous.append((ip, name, previous.get("ActiveState") == "active",
                                    previous.get("UnitFileState") == "enabled"))
        self.unit_command(ip, ["systemctl", "enable", "--now", name])
        state = self.unit_command(ip, ["systemctl", "show", name, "--property=ActiveState,UnitFileState,NextElapseUSecRealtime,NextElapseUSecMonotonic"]).decode()
        properties = dict(line.split("=", 1) for line in state.splitlines() if "=" in line)
        require(properties.get("ActiveState") == "active" and properties.get("UnitFileState") == "enabled", "TIMER_NOT_ENABLED")
        self.report["checks"][name + "@" + (ip or "frontend")] = properties

    def read_backup_status(self):
        data = self.command(["sudo", "-n", "cat", "/var/lib/cloudvault-team/backup-status.json"],
                            allowed=(0, 1))
        if not data.strip():
            return None
        try:
            result = json.loads(data)
        except (ValueError, UnicodeError) as exc:
            raise RuntimeError("INVALID_BACKUP_STATUS") from exc
        require(isinstance(result, dict), "INVALID_BACKUP_STATUS")
        return result

    def run_backup_service(self):
        """Exercise the same oneshot service that the daily timer will use.

        A frontend client timeout must not SIGKILL the backup interpreter while
        the app is stopped. systemd owns its SIGTERM/recovery grace period.
        """
        unit = "cloudvault-team-backup.service"
        self.unit_command(None, ["systemctl", "daemon-reload"])
        before = self.unit_command(None, ["systemctl", "show", unit, "--property=ActiveState", "--value"]).strip()
        require(before not in (b"active", b"activating", b"deactivating"), "BACKUP_SERVICE_ALREADY_RUNNING")
        old_start = self.unit_command(None, ["systemctl", "show", unit,
            "--property=ExecMainStartTimestampMonotonic", "--value"]).strip()
        previous = self.read_backup_status()
        previous_run = previous.get("run_id") if previous else None
        started = datetime.now(timezone.utc)
        self.report["backup_request"] = {"requested_at": started.isoformat(),
                                         "previous_run_id": previous_run}
        self.save()
        self.backup_service_started = True
        self.unit_command(None, ["systemctl", "start", "--no-block", unit])
        deadline = time.monotonic() + 20 * 60
        last_notice = time.monotonic()
        while time.monotonic() < deadline:
            output = self.unit_command(None, ["systemctl", "show", unit,
                "--property=ActiveState,Result,ExecMainStatus,ExecMainStartTimestampMonotonic"]).decode()
            state = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
            new_start = state.get("ExecMainStartTimestampMonotonic", "0").encode()
            fresh_unit = new_start not in (b"0", b"", old_start)
            if state.get("ActiveState") in ("failed", "inactive"):
                # An inactive oneshot can be garbage-collected by systemd. Its
                # timestamps then disappear even though the durable report is
                # complete. Correlate the report with this request as well.
                result = self.read_backup_status()
                fresh_report = False
                result_started = None
                if result and isinstance(result.get("run_id"), str):
                    try:
                        result_started = datetime.fromisoformat(result["started_at"])
                        fresh_report = bool(
                            re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{6}", result["run_id"])
                            and result["run_id"] != previous_run
                            and result_started.tzinfo is not None
                            and result_started >= started)
                    except (KeyError, ValueError, TypeError):
                        pass
                if fresh_unit or fresh_report:
                    self.report["checks"]["backup_systemd_service"] = state
                    require(state.get("ActiveState") == "inactive"
                            and state.get("Result") == "success"
                            and state.get("ExecMainStatus") == "0", "BACKUP_SERVICE_FAILED")
                    require(fresh_report, "STALE_BACKUP_STATUS")
                    self.report["checks"]["new_paired_backup"] = result
                    completed = None
                    try:
                        completed = datetime.fromisoformat(result["completed_at"])
                    except (KeyError, ValueError, TypeError):
                        pass
                    require(result.get("schema_version") == 1
                            and result.get("operation") == "paired_backup"
                            and result.get("status") == "PASS"
                            and result.get("phase") == "COMPLETE"
                            and result.get("post_restart_health") == "PASS"
                            and completed is not None and completed.tzinfo is not None
                            and completed >= result_started, "BACKUP_SERVICE_FAILED")
                    self.backup_service_started = False
                    return result
            if time.monotonic() - last_notice >= 20:
                print("PAIRED_BACKUP_IN_PROGRESS", flush=True)
                last_notice = time.monotonic()
            time.sleep(2)
        # The service gets its configured recovery grace. If cancellation could
        # not complete, a scoped start/health attempt still restores the app.
        try:
            self.unit_command(None, ["systemctl", "stop", unit], timeout=240)
        finally:
            self.remote(APP, ["docker", "start", "vault-app"], timeout=60)
            self.health()
        raise RuntimeError("BACKUP_SERVICE_TIMEOUT")

    def apply_operations(self):
        self.phase("INSTALL_TEAM_OPERATIONS")
        self.install("db", DB)
        self.install("app", APP)
        self.install("frontend")
        self.monitor_probe()
        self.phase("PAIRED_BACKUP_PREFLIGHT")
        backup_cmd = ["sudo", "-n", "python3", "/opt/cloudvault-team/paired_backup.py"]
        check = json.loads(self.command(backup_cmd + ["--check"], timeout=180))
        require(check["status"] == "READY", "BACKUP_PREFLIGHT_FAILED")
        self.report["checks"]["paired_backup_preflight"] = check
        self.phase("PAIRED_BACKUP_RUNNING_APP_WILL_RESTART")
        self.run_backup_service()
        self.finalize_operations()

    def finalize_operations(self):
        """Enable the verified timers and check service health after backup."""
        self.phase("ENABLE_VERIFIED_OPERATIONS_TIMERS")
        for role, ip in (("app", APP), ("db", DB)):
            initial = self.remote_json(ip, ["python3", "/opt/cloudvault-team/monitor.py", "--role", role, "--once"])
            require(initial["status"] == "ok", "PRODUCTION_MONITOR_BASELINE_FAILED")
            self.enable_timer(ip, "cloudvault-team-monitor@" + role + ".timer")
        self.enable_timer(None, "cloudvault-team-backup.timer")
        self.health()
        self.report["checks"]["post_apply_service"] = "PASS"

    def finish(self):
        self.report.update(status="PASS" if self.apply else "READY",
            completed_at=datetime.now(timezone.utc).isoformat(),
            scope="Operations integration on the existing three VMs; live detector probes and paired backup." if self.apply else "Read-only preflight; no operations installed or probes sent.")
        self.save()
        bundle = self.evidence / ("team-integration-result-" + self.run_id + ".zip")
        with zipfile.ZipFile(bundle, "x", compression=zipfile.ZIP_DEFLATED) as z:
            z.write(self.result_path, self.result_path.name)
        print("TEAM_INTEGRATION_PASS" if self.apply else "INTEGRATION_PREFLIGHT_READY", flush=True)
        print("SECURITY_GATE: FAILED (HIGH 53, no approved exceptions)", flush=True)
        print("RESULT: " + str(self.result_path), flush=True)
        print("SHARE_RESULT: " + str(bundle), flush=True)

    def fail(self, exc):
        if self.backup_service_started:
            try:
                self.unit_command(None, ["systemctl", "stop", "cloudvault-team-backup.service"], timeout=240)
                self.remote(APP, ["docker", "start", "vault-app"], timeout=60)
                self.health()
                self.report["failure_service_recovery"] = "PASS"
            except Exception:
                self.report["failure_service_recovery"] = "FAILED_REQUIRES_ATTENTION"
        restored = []
        for ip, unit, was_active, was_enabled in reversed(self.timer_previous):
            try:
                if not was_enabled:
                    self.unit_command(ip, ["systemctl", "disable", unit])
                if not was_active:
                    self.unit_command(ip, ["systemctl", "stop", unit])
                restored.append(unit + "@" + (ip or "frontend"))
            except Exception:
                pass
        self.report.update(status="FAIL", error_type=type(exc).__name__,
            error_code=str(exc) if isinstance(exc, RuntimeError) else "UNEXPECTED_ERROR",
            timer_previous_states_restored=restored)
        self.save()
        print("INTEGRATION_STOPPED: " + self.report.get("phase", "START"), flush=True)
        print("ERROR_TYPE: " + self.report["error_type"], flush=True)
        print("ERROR_CODE: " + self.report["error_code"], flush=True)
        if self.report.get("phase") == "READ_ONLY_DB_POLICY":
            detail = db_failure_summary(self.report.get("last_check"))
            if detail:
                print("DB_CHECK_DETAIL: " + json.dumps(detail, sort_keys=True), flush=True)
        print("RESULT: " + str(self.result_path), flush=True)
        print("PRIVATE_DETAIL: " + str(self.private / (self.run_id + ".txt")), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    runner = Runner(args.apply)
    try:
        runner.preflight()
        if args.apply:
            runner.apply_operations()
        runner.finish()
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        runner.fail(exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
