#!/usr/bin/env python3
"""Paired DB/file backup for the existing three-VM lab (no restore operation).

Derived from submissions/minseok/ops/backup_restore.py.  The app is paused
while its MariaDB dump and file archive are captured.  Only a validated pair
with a recovered service gets a COMPLETE manifest.  Backup data stays private
on the frontend; stdout contains one metadata-only JSON result.
"""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timedelta, timezone
import urllib.request


APP = "172.16.100.4"
DB = "172.16.100.3"
HEALTH_URL = "http://172.16.100.5/api/health"
EXPECTED_IMAGE = "sha256:77e41e20198fb0bad6c043ee0bd53459873b3c2b700ce2fdf3489be4c188112f"
STATE_ROOT = Path("/var/lib/cloudvault-team")
BACKUP_ROOT = STATE_ROOT / "backups"
STATUS_PATH = STATE_ROOT / "backup-status.json"
LOCK_PATH = Path("/run/lock/cloudvault-team-backup.lock")
RUN_RE = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{6}\Z")
UUID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
MAX_FILES = 10000
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_DATA_BYTES = 1024 * 1024 * 1024
MAX_DB_BYTES = 64 * 1024 * 1024
MAX_TAR_BYTES = MAX_DATA_BYTES + MAX_FILES * 2048 + 10240
PAYLOAD_LIMITS = {"database.sql": MAX_DB_BYTES, "files.tar": MAX_TAR_BYTES,
                  "files-manifest.json": 4 * 1024 * 1024}


class BackupError(RuntimeError):
    """A fixed, non-sensitive code; never include subprocess output."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(condition, code):
    if not condition:
        raise BackupError(code)


def utc_now():
    return datetime.now(timezone.utc)


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid(), "UNSAFE_DIRECTORY")
    require(stat.S_IMODE(st.st_mode) == 0o700, "DIRECTORY_PERMISSIONS")


def write_json(path, value):
    temporary = path.with_name(path.name + ".tmp-" + secrets.token_hex(4))
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def regular_file(path, limit):
    st = path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, "UNSAFE_BACKUP_FILE")
    require(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o600,
            "BACKUP_FILE_PERMISSIONS")
    require(0 < st.st_size <= limit, "BACKUP_FILE_SIZE")
    return st


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class Remote:
    """Bound stdout size, stderr memory, and wall time for every SSH command."""

    def run(self, ip, args, *, target=None, limit=4 * 1024 * 1024, timeout=60):
        command = [
            "sudo", "-n", "-H", "-u", "oneadmin", "ssh", "-T",
            "-i", "/var/lib/one/.ssh/id_rsa", "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", "UserKnownHostsFile=/var/lib/one/.ssh/known_hosts",
            "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
            "root@" + ip, shlex.join(args),
        ]
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        output = bytearray()
        total = 0
        deadline = time.monotonic() + timeout
        selector = selectors.DefaultSelector()
        selector.register(proc.stdout, selectors.EVENT_READ, "stdout")
        selector.register(proc.stderr, selectors.EVENT_READ, "stderr")
        try:
            while selector.get_map():
                require(time.monotonic() < deadline, "REMOTE_TIMEOUT")
                for key, _ in selector.select(min(1, max(0, deadline - time.monotonic()))):
                    data = os.read(key.fileobj.fileno(), 65536)
                    if not data:
                        selector.unregister(key.fileobj)
                        continue
                    if key.data == "stdout":
                        total += len(data)
                        require(total <= limit, "REMOTE_OUTPUT_LIMIT")
                        if target is None:
                            output.extend(data)
                        else:
                            target.write(data)
                    # stderr is drained but never retained or exposed.
            require(proc.wait(timeout=5) == 0, "REMOTE_COMMAND_FAILED")
            return bytes(output)
        finally:
            selector.close()
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdout.close()
            proc.stderr.close()


HELPER_PREFIX = r'''
import hashlib,json,os,re,stat,sys,tarfile
from pathlib import Path
root=Path('/data')
paths=[]
for p in root.iterdir():
    if len(paths)>=10000: raise RuntimeError('entry limit')
    paths.append(p)
paths.sort()
total=0
for p in paths:
    s=p.lstat()
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',p.name):
        raise RuntimeError('unexpected filename')
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or not 0<=s.st_size<=25*1024*1024:
        raise RuntimeError('unexpected file')
    total+=s.st_size
if total>1024*1024*1024: raise RuntimeError('data limit')
def opened_stat(f):
    s=os.fstat(f.fileno())
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or not 0<=s.st_size<=25*1024*1024:
        raise RuntimeError('opened file limit')
    return s
def bounded_digest(f,s):
    h=hashlib.sha256(); remaining=s.st_size
    while remaining:
        part=f.read(min(65536,remaining))
        if not part: raise RuntimeError('file truncated')
        h.update(part); remaining-=len(part)
    if f.read(1) or os.fstat(f.fileno()).st_mtime_ns!=s.st_mtime_ns:
        raise RuntimeError('file changed')
    return h.hexdigest()
'''

INVENTORY_CODE = HELPER_PREFIX + r'''
rows=[]
for p in paths:
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
        s=opened_stat(f)
        rows.append(dict(id=p.name,size=s.st_size,sha256=bounded_digest(f,s),
                         uid=s.st_uid,gid=s.st_gid,mode=stat.S_IMODE(s.st_mode)))
print(json.dumps(rows))
'''

ARCHIVE_CODE = HELPER_PREFIX + r'''
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|',format=tarfile.USTAR_FORMAT) as archive:
    for p in paths:
        with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
            s=opened_stat(f)
            entry=tarfile.TarInfo(p.name)
            entry.size=s.st_size; entry.uid=s.st_uid; entry.gid=s.st_gid
            entry.mode=stat.S_IMODE(s.st_mode); entry.mtime=int(s.st_mtime)
            archive.addfile(entry,f)
'''


class Backend:
    def __init__(self, expected_image=EXPECTED_IMAGE, remote=None):
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", expected_image), "INVALID_EXPECTED_IMAGE")
        self.image = expected_image
        self.remote = remote or Remote()

    def sql(self, query):
        return self.remote.run(DB, ["mariadb", "--protocol=socket", "--user=root",
                                   "--batch", "--skip-column-names", "-e", query]).decode().strip()

    def running(self):
        return self.remote.run(APP, ["docker", "inspect", "--format",
                                     "{{.State.Running}}", "vault-app"]).strip() == b"true"

    def health(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for attempt in range(12):
            try:
                with opener.open(HEALTH_URL, timeout=3) as response:
                    body = response.read(4097)
                    if response.status == 200 and len(body) <= 4096 and json.loads(body) == {"status": "ok"}:
                        return
            except Exception:
                pass
            if attempt < 11:
                time.sleep(1)
        raise BackupError("WEB_APP_DB_HEALTH_FAILED")

    def preflight(self):
        require(self.running(), "APP_NOT_RUNNING")
        image = self.remote.run(APP, ["docker", "inspect", "--format", "{{.Image}}", "vault-app"]).decode().strip()
        require(image == self.image, "APP_IMAGE_MISMATCH")
        mounts = json.loads(self.remote.run(APP, ["docker", "inspect", "--format", "{{json .Mounts}}", "vault-app"]))
        data = [m for m in mounts if m.get("Destination") == "/data"]
        require(len(data) == 1 and data[0].get("Type") == "volume" and
                data[0].get("Name") == "vault-data" and data[0].get("RW") is True,
                "APP_DATA_MOUNT_MISMATCH")
        require(self.sql("SELECT TABLE_NAME,ENGINE FROM information_schema.TABLES "
                         "WHERE TABLE_SCHEMA='cloudvault' ORDER BY TABLE_NAME").splitlines()
                == ["files\tInnoDB", "users\tInnoDB"], "DATABASE_TABLES_MISMATCH")
        require(self.sql("SELECT COUNT(*) FROM information_schema.TRIGGERS "
                         "WHERE TRIGGER_SCHEMA='cloudvault'") == "0", "UNEXPECTED_DB_TRIGGERS")
        self.health()
        return {"app_image_id": self.image, "app_running": True, "health": "PASS"}

    def stop(self):
        self.remote.run(APP, ["docker", "stop", "--time", "30", "vault-app"], timeout=60)
        require(not self.running(), "APP_DID_NOT_STOP")

    def start(self):
        self.remote.run(APP, ["docker", "start", "vault-app"], timeout=30)

    def helper(self, code, *, target=None, limit=4 * 1024 * 1024):
        args = ["docker", "run", "--rm", "--pull=never", "--network", "none", "--read-only",
                "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
                "--memory", "256m", "--cpus", "1", "--pids-limit", "64",
                "--mount", "type=volume,source=vault-data,target=/data,readonly",
                "--entrypoint", "python", self.image, "-c", code]
        return self.remote.run(APP, args, target=target, limit=limit, timeout=180)

    def inventory(self):
        return json.loads(self.helper(INVENTORY_CODE))

    def db_inventory(self):
        rows = self.sql("SELECT id,size FROM cloudvault.files ORDER BY id")
        result = {}
        for line in rows.splitlines():
            file_id, size = line.split("\t")
            require(UUID_RE.fullmatch(file_id) and file_id not in result, "DB_FILE_ID_INVALID")
            result[file_id] = int(size)
        return result

    def dump(self, target):
        args = ["mariadb-dump", "--protocol=socket", "--user=root", "--default-character-set=utf8mb4",
                "--single-transaction", "--quick", "--hex-blob", "--skip-comments", "--skip-dump-date",
                "--skip-extended-insert", "--order-by-primary", "--skip-add-locks", "cloudvault"]
        self.remote.run(DB, args, target=target, limit=MAX_DB_BYTES, timeout=180)

    def archive(self, target):
        self.helper(ARCHIVE_CODE, target=target, limit=MAX_TAR_BYTES)


def validate_inventory(rows):
    require(isinstance(rows, list) and len(rows) <= MAX_FILES, "INVENTORY_LIMIT")
    result = {}
    total = 0
    for row in rows:
        require(isinstance(row, dict) and set(row) == {"id", "size", "sha256", "uid", "gid", "mode"},
                "INVENTORY_STRUCTURE")
        require(isinstance(row["id"], str) and UUID_RE.fullmatch(row["id"]) and row["id"] not in result,
                "INVENTORY_FILE_ID")
        require(type(row["size"]) is int and 0 <= row["size"] <= MAX_FILE_BYTES, "INVENTORY_FILE_SIZE")
        require(isinstance(row["sha256"], str) and SHA_RE.fullmatch(row["sha256"]), "INVENTORY_HASH")
        require(all(type(row[k]) is int and row[k] >= 0 for k in ("uid", "gid", "mode")) and
                row["mode"] <= 0o777, "INVENTORY_ATTRIBUTES")
        result[row["id"]] = row
        total += row["size"]
    require(total <= MAX_DATA_BYTES, "INVENTORY_TOTAL_SIZE")
    return result


def validate_archive(path, inventory):
    expected = validate_inventory(inventory)
    regular_file(path, MAX_TAR_BYTES)
    seen = set()
    with tarfile.open(path, "r|") as archive:
        for member in archive:
            require(member.isfile() and member.name in expected and member.name not in seen,
                    "ARCHIVE_STRUCTURE")
            row = expected[member.name]
            require(member.size == row["size"] and member.uid == row["uid"] and
                    member.gid == row["gid"] and member.mode == row["mode"], "ARCHIVE_ATTRIBUTES")
            stream = archive.extractfile(member)
            require(stream is not None and hashlib.file_digest(stream, "sha256").hexdigest() == row["sha256"],
                    "ARCHIVE_CONTENT_HASH")
            seen.add(member.name)
    require(seen == set(expected), "ARCHIVE_INVENTORY_MISMATCH")


def valid_complete(path):
    """Verify a complete pair before it is eligible for retention deletion."""
    require(RUN_RE.fullmatch(path.name) and not path.is_symlink() and path.is_dir(), "RETENTION_PATH")
    require(set(p.name for p in path.iterdir()) == set(PAYLOAD_LIMITS) | {"manifest.json"}, "RETENTION_CONTENTS")
    regular_file(path / "manifest.json", 65536)
    manifest = json.loads((path / "manifest.json").read_text())
    require(isinstance(manifest, dict), "RETENTION_MANIFEST")
    require(manifest.get("schema_version") == 1 and manifest.get("state") == "COMPLETE" and
            manifest.get("run_id") == path.name and set(manifest.get("payloads", {})) == set(PAYLOAD_LIMITS),
            "RETENTION_MANIFEST")
    created = datetime.fromisoformat(manifest["created_at"])
    require(created.tzinfo is not None and created.utcoffset() == timedelta(0) and
            created.strftime("%Y%m%dT%H%M%SZ") == path.name.split("-")[0], "RETENTION_TIMESTAMP")
    for name, limit in PAYLOAD_LIMITS.items():
        st = regular_file(path / name, limit)
        record = manifest["payloads"][name]
        require(isinstance(record, dict) and record.get("bytes") == st.st_size and
                record.get("sha256") == digest(path / name),
                "RETENTION_HASH_MISMATCH")
    inventory = json.loads((path / "files-manifest.json").read_text())
    validate_archive(path / "files.tar", inventory)
    return created


def retain_backups(root, now=None, days=7, keep=2):
    require(days >= 7 and keep >= 2, "RETENTION_POLICY")
    require(not root.is_symlink() and root.is_dir(), "RETENTION_ROOT")
    now = now or utc_now()
    verified = []
    skipped = 0
    for path in root.iterdir():
        try:
            verified.append((valid_complete(path), path))
        except (BackupError, OSError, ValueError, TypeError, KeyError, tarfile.TarError):
            skipped += 1
    verified.sort(key=lambda entry: (entry[0], entry[1].name), reverse=True)
    deleted = []
    for created, path in verified[keep:]:
        if created < now - timedelta(days=days):
            require(path.parent == root and not path.is_symlink(), "RETENTION_PATH")
            shutil.rmtree(path)
            deleted.append(path.name)
    return {"days": days, "minimum_successful_pairs_kept": keep,
            "deleted_runs": deleted, "unverified_entries_preserved": skipped}


def error_code(exc):
    return exc.code if isinstance(exc, BackupError) else type(exc).__name__


def run_backup(backend, root=BACKUP_ROOT, status_path=STATUS_PATH, now=None):
    created = now or utc_now()
    run_id = created.strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)
    report = {"schema_version": 1, "operation": "paired_backup", "run_id": run_id,
              "status": "RUNNING", "phase": "PREFLIGHT", "started_at": created.isoformat(),
              "scope": "Paired DB/files backup only; no restore performed."}
    try:
        private_dir(root.parent)
        private_dir(root)
        write_json(status_path, report)
        report.update(backend.preflight())
        require(shutil.disk_usage(root).free >= MAX_DB_BYTES + MAX_TAR_BYTES + 64 * 1024 * 1024,
                "INSUFFICIENT_BACKUP_SPACE")
        destination = root / run_id
        destination.mkdir(mode=0o700, exist_ok=False)
        report["private_backup"] = str(destination)
        report["phase"] = "CAPTURING_PAIR"
        write_json(status_path, report)
        capture_error = None
        recovery_error = None
        pause_started = time.monotonic()
        try:
            # Set up the finally protection before the first stop request.  A
            # lost SSH response can mean the stop succeeded remotely.
            backend.stop()
            inventory = backend.inventory()
            entries = validate_inventory(inventory)
            require(backend.db_inventory() == {k: v["size"] for k, v in entries.items()},
                    "DATABASE_STORAGE_INVENTORY_MISMATCH")
            with (destination / "database.sql").open("xb") as target:
                os.chmod(target.name, 0o600)
                backend.dump(target)
            with (destination / "files.tar").open("xb") as target:
                os.chmod(target.name, 0o600)
                backend.archive(target)
            write_json(destination / "files-manifest.json", inventory)
        except BaseException as exc:
            capture_error = exc
        finally:
            # Service recovery is attempted after *any* stop/capture failure,
            # including SIGTERM, a timeout, or a lost stop-command response.
            for attempt in range(2):
                try:
                    backend.start()
                    backend.health()
                    recovery_error = None
                    break
                except BaseException as exc:
                    recovery_error = exc
            report["app_pause_seconds"] = round(time.monotonic() - pause_started, 2)
            report["pause_scope"] = "Stop request through start and health recovery; not recovery RTO."
            report["post_restart_health"] = "FAIL" if recovery_error else "PASS"
        if recovery_error:
            if capture_error:
                report["capture_error_code"] = error_code(capture_error)
            raise BackupError("APP_RECOVERY_FAILED")
        if capture_error:
            raise capture_error
        report["phase"] = "VALIDATING_PAIR"
        write_json(status_path, report)
        regular_file(destination / "database.sql", MAX_DB_BYTES)
        with (destination / "database.sql").open("rb") as stream:
            for line in stream:
                require(not re.match(rb"\s*(?:USE\s|CREATE\s+DATABASE\b|DROP\s+DATABASE\b)", line, re.I),
                        "DUMP_DATABASE_SELECTION_STATEMENT")
        validate_archive(destination / "files.tar", inventory)
        payloads = {name: {"bytes": regular_file(destination / name, limit).st_size,
                           "sha256": digest(destination / name)} for name, limit in PAYLOAD_LIMITS.items()}
        manifest = {"schema_version": 1, "state": "COMPLETE", "run_id": run_id,
                    "created_at": created.isoformat(), "completed_at": utc_now().isoformat(),
                    "app_image_id": backend.image, "payloads": payloads,
                    "file_count": len(inventory), "post_restart_health": "PASS"}
        write_json(destination / "manifest.json", manifest)
        valid_complete(destination)
        report["retention"] = retain_backups(root, now=created)
        report.update(status="PASS", phase="COMPLETE", completed_at=utc_now().isoformat(),
                      file_count=len(inventory), payloads=payloads)
    except BaseException as exc:
        report.update(status="FAIL", error_code=error_code(exc), error_type=type(exc).__name__)
    try:
        write_json(status_path, report)
    except Exception:
        report.update(status="FAIL", status_write_error="STATUS_WRITE_FAILED")
    return report


def interrupted(signum, frame):
    raise BackupError("INTERRUPTED_SIGNAL")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Read-only preflight; do not stop the app or write backup files")
    mode.add_argument("--run", action="store_true", help="Capture a paired backup (default)")
    parser.add_argument("--expected-image", default=EXPECTED_IMAGE)
    args = parser.parse_args()
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    result = None
    try:
        require(os.geteuid() == 0, "FRONTEND_ROOT_REQUIRED")
        backend = Backend(args.expected_image)
        if args.check:
            result = {"status": "READY", "operation": "paired_backup_preflight", **backend.preflight()}
        else:
            flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
            with os.fdopen(os.open(LOCK_PATH, flags, 0o600), "w") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise BackupError("BACKUP_ALREADY_RUNNING")
                result = run_backup(backend)
    except BaseException as exc:
        result = {"status": "FAIL", "operation": "paired_backup", "error_code": error_code(exc),
                  "error_type": type(exc).__name__}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] in {"READY", "PASS"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
