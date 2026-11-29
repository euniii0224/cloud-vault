import hashlib
import http.cookiejar
import json
import os
import re
import secrets
import shlex
import signal
import subprocess
import tarfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

os.umask(0o077)

def terminated(signum, frame):
    raise KeyboardInterrupt("SIGTERM")

signal.signal(signal.SIGTERM, terminated)

home = Path.home()
private = home / "cloudvault-private"
evidence = home / "cloudvault-evidence"
evidence.mkdir(mode=0o700, exist_ok=True)

run_id = (
    datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    + "_" + secrets.token_hex(3)
)

backup = private / "backups" / run_id
backup.mkdir(mode=0o700, parents=True, exist_ok=False)

restore_db = "cloudvault_restore_" + run_id
restore_volume = "vault-restore-" + run_id
report_path = evidence / ("backup-restore-" + run_id + ".json")

report = {
    "run_id": run_id,
    "status": "RUNNING",
    "restore_database": restore_db,
    "restore_volume": restore_volume,
    "checks": {}
}

APP, DB = "172.16.100.4", "172.16.100.3"
base = "http://172.16.100.5"

ssh_prefix = [
    "sudo", "-n", "-H", "-u", "oneadmin", "ssh", "-T",
    "-i", "/var/lib/one/.ssh/id_rsa",
    "-o", "IdentitiesOnly=yes",
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=accept-new",
    "-o", "LogLevel=ERROR",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=15",
    "-o", "ServerAliveCountMax=4"
]

def save():
    report_path.write_text(json.dumps(report, indent=2) + "\n")

def phase(name):
    report["phase"] = name
    save()
    print(name, flush=True)

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

def remote(ip, args, source=None, target=None):
    result = subprocess.run(
        ssh_prefix + ["root@" + ip, shlex.join(args)],
        stdin=source if source is not None else subprocess.DEVNULL,
        stdout=target if target is not None else subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=180
    )

    if result.returncode != 0:
        (backup / "remote-error.txt").write_bytes(result.stderr)
        raise RuntimeError(
            "REMOTE_FAILED " + ip + " " + args[0]
            + " exit=" + str(result.returncode)
            + "; detail saved in private backup directory"
        )

    return result.stdout

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def sql(query):
    return remote(DB, [
        "mariadb", "--protocol=socket", "--user=root",
        "--batch", "--skip-column-names", "-e", query
    ]).decode().strip()

def wait_health():
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({})
    )

    for attempt in range(20):
        try:
            with opener.open(
                base + "/api/health", timeout=5
            ) as response:
                if (
                    response.status == 200
                    and json.load(response) == {"status": "ok"}
                ):
                    return
        except Exception:
            pass

        time.sleep(2)

    raise RuntimeError("WEB_APP_DB_HEALTH_FAILED")

manifest_code = """
import hashlib,json,stat
from pathlib import Path
result=[]
for p in sorted(Path('/data').iterdir()):
    if p.is_symlink() or not p.is_file():
        raise RuntimeError('Unexpected storage entry')
    s=p.stat()
    with p.open('rb') as f:
        h=hashlib.file_digest(f,'sha256').hexdigest()
    result.append({
        'id':p.name,'size':s.st_size,'sha256':h,
        'uid':s.st_uid,'gid':s.st_gid,
        'mode':stat.S_IMODE(s.st_mode)
    })
print(json.dumps(result,sort_keys=True))
"""

def helper(
    volume, entrypoint, arguments,
    writable=False, interactive=False
):
    args = [
        "docker", "run", "--rm",
        "--network", "none",
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges:true"
    ]

    if interactive:
        args.append("-i")

    mount = "type=volume,source=" + volume + ",target=/data"

    if not writable:
        mount += ",readonly"

    return args + [
        "--mount", mount,
        "--entrypoint", entrypoint, image
    ] + arguments

def manifest(volume, writable=False):
    return json.loads(remote(
        APP,
        helper(
            volume, "python", ["-c", manifest_code],
            writable=writable
        )
    ))

dump_options = [
    "mariadb-dump",
    "--protocol=socket",
    "--user=root",
    "--default-character-set=utf8mb4",
    "--single-transaction",
    "--quick",
    "--hex-blob",
    "--skip-comments",
    "--skip-dump-date",
    "--skip-extended-insert",
    "--order-by-primary",
    "--skip-add-locks"
]

try:
    phase("BACKUP_PREFLIGHT")

    functional = None

    for path in sorted(
        evidence.glob("functional-*.json"), reverse=True
    ):
        candidate = json.loads(path.read_text())
        if (
            candidate.get("status") == "PASS"
            and candidate.get("restore_fixture")
        ):
            functional = candidate
            break

    require(
        functional is not None,
        "No successful functional-test fixture found"
    )

    require(
        re.fullmatch(
            r"\d{8}T\d{6}Z-[0-9a-f]{4}",
            functional["run_id"]
        ),
        "Unexpected functional run ID"
    )

    fixture = functional["restore_fixture"]
    accounts = json.loads(
        (
            private
            / ("test-accounts-" + functional["run_id"] + ".json")
        ).read_text()
    )

    require(
        remote(APP, [
            "docker", "inspect",
            "--format", "{{.State.Running}}", "vault-app"
        ]).strip() == b"true",
        "App is not running"
    )

    mounts = json.loads(remote(APP, [
        "docker", "inspect",
        "--format", "{{json .Mounts}}", "vault-app"
    ]))

    require(
        any(
            m.get("Type") == "volume"
            and m.get("Name") == "vault-data"
            and m.get("Destination") == "/data"
            for m in mounts
        ),
        "Unexpected application data mount"
    )

    image = remote(APP, [
        "docker", "inspect",
        "--format", "{{.Image}}", "vault-app"
    ]).decode().strip()

    require(
        re.fullmatch(r"sha256:[0-9a-f]{64}", image),
        "Invalid image ID"
    )

    baseline = json.loads(
        (evidence / "service-validation.json").read_text()
    )

    require(
        image == baseline["app_image_id"],
        "Image differs from recorded lab baseline"
    )

    report["app_image_id"] = image

    remote(APP, helper("vault-data", "tar", ["--version"]))

    tables = sql(
        "SELECT TABLE_NAME,ENGINE "
        "FROM information_schema.TABLES "
        "WHERE TABLE_SCHEMA='cloudvault' "
        "ORDER BY TABLE_NAME"
    ).splitlines()

    require(
        tables == ["files\tInnoDB", "users\tInnoDB"],
        "Unexpected database tables"
    )

    require(
        sql(
            "SELECT COUNT(*) "
            "FROM information_schema.TRIGGERS "
            "WHERE TRIGGER_SCHEMA='cloudvault'"
        ) == "0",
        "Unexpected database triggers"
    )

    wait_health()
    phase("CAPTURING_PAIRED_BACKUP")
    pause_started = time.monotonic()

    try:
        remote(APP, [
            "docker", "stop", "--time", "30", "vault-app"
        ])

        require(
            remote(APP, [
                "docker", "inspect",
                "--format", "{{.State.Running}}", "vault-app"
            ]).strip() == b"false",
            "App did not stop"
        )

        original_files = manifest("vault-data")

        require(
            original_files,
            "No files available for restore verification"
        )

        db_files = dict(
            (parts[0], int(parts[1]))
            for line in sql(
                "SELECT id,size FROM cloudvault.files ORDER BY id"
            ).splitlines()
            for parts in [line.split("\t")]
        )

        require(
            db_files == {
                item["id"]: item["size"]
                for item in original_files
            },
            "Database and storage file inventory differ"
        )

        require(
            any(
                item["id"] == fixture["file_id"]
                and item["sha256"] == fixture["sha256"]
                for item in original_files
            ),
            "Functional-test fixture is missing or changed"
        )

        user_count = int(sql(
            "SELECT COUNT(*) FROM cloudvault.users"
        ))

        with (backup / "database.sql").open("wb") as output:
            remote(
                DB, dump_options + ["cloudvault"], target=output
            )

        require(
            (backup / "database.sql").stat().st_size > 0,
            "Database backup is empty"
        )

        with (backup / "files.tar").open("wb") as output:
            remote(
                APP,
                helper(
                    "vault-data", "tar",
                    ["-C", "/data", "-cf", "-", "."]
                ),
                target=output
            )

        (backup / "files-manifest.json").write_text(
            json.dumps(original_files, indent=2) + "\n"
        )

    finally:
        remote(APP, ["docker", "start", "vault-app"])
        print("APP_RESTARTED", flush=True)

    wait_health()

    report["app_pause_seconds"] = round(
        time.monotonic() - pause_started, 2
    )

    report["checks"]["paired_backup"] = "PASS"
    phase("PAIRED_BACKUP_READY")

    backup_sql = (backup / "database.sql").read_bytes()

    require(
        not re.search(
            rb"(?im)^\s*(USE\s|CREATE\s+DATABASE\b|DROP\s+DATABASE\b)",
            backup_sql
        ),
        "Database dump contains a database-selection statement"
    )

    expected_archive_names = {
        "./" + item["id"] for item in original_files
    }

    with tarfile.open(backup / "files.tar", "r:") as archive:
        members = archive.getmembers()

        require(
            all(
                (m.name == "." and m.isdir())
                or (
                    m.name in expected_archive_names
                    and m.isfile()
                )
                for m in members
            ),
            "Unexpected archive entry"
        )

        require(
            {
                m.name for m in members if m.isfile()
            } == expected_archive_names,
            "Archive file inventory mismatch"
        )

    phase("RESTORING_TO_SEPARATE_TARGETS")

    sql(
        "CREATE DATABASE " + restore_db
        + " CHARACTER SET utf8mb4 "
        "COLLATE utf8mb4_unicode_ci"
    )

    with (backup / "database.sql").open("rb") as source:
        remote(DB, [
            "mariadb",
            "--protocol=socket",
            "--user=root",
            "--default-character-set=utf8mb4",
            restore_db
        ], source=source)

    with (backup / "restored-database.sql").open("wb") as output:
        remote(
            DB, dump_options + [restore_db], target=output
        )

    require(
        digest(backup / "database.sql")
        == digest(backup / "restored-database.sql"),
        "Restored database differs; both dumps retained privately"
    )

    report["checks"]["database_restore"] = "PASS"
    print("DB_RESTORE_MATCH", flush=True)

    existing_volumes = remote(APP, [
        "docker", "volume", "ls",
        "--format", "{{.Name}}"
    ]).decode().splitlines()

    require(
        restore_volume not in existing_volumes,
        "Restore volume already exists"
    )

    remote(APP, [
        "docker", "volume", "create",
        "--label", "cloudvault.restore=" + run_id,
        restore_volume
    ])

    require(
        manifest(restore_volume, writable=True) == [],
        "Restore volume is not empty"
    )

    with (backup / "files.tar").open("rb") as source:
        remote(
            APP,
            helper(
                restore_volume, "tar",
                ["-C", "/data", "--no-same-owner", "-xpf", "-"],
                writable=True,
                interactive=True
            ),
            source=source
        )

    restored_files = manifest(restore_volume)

    require(
        restored_files == original_files,
        "Restored file contents or permissions differ"
    )

    report["checks"]["files_restore"] = "PASS"
    print("FILES_RESTORE_MATCH", flush=True)

    phase("CHECKING_SERVICE_AFTER_RESTART")

    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPCookieProcessor(
            http.cookiejar.CookieJar()
        )
    )

    with opener.open(
        base + "/api/session", timeout=60
    ) as response:
        csrf = json.load(response)["csrf"]

    request = urllib.request.Request(
        base + "/api/login",
        data=json.dumps(accounts["alice"]).encode(),
        headers={
            "Content-Type": "application/json",
            "X-CSRF-Token": csrf
        },
        method="POST"
    )

    with opener.open(request, timeout=60) as response:
        require(
            response.status == 200,
            "Test account login failed after restart"
        )

    with opener.open(
        base + "/api/files/" + fixture["file_id"],
        timeout=60
    ) as response:
        restored_download = response.read()

    require(
        hashlib.sha256(restored_download).hexdigest()
        == fixture["sha256"],
        "Live download differs after restart"
    )

    print("POST_RESTART_DOWNLOAD_OK", flush=True)
    report["checks"]["live_service_after_restart"] = "PASS"

    report.update({
        "status": "PASS",
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "user_count": user_count,
        "file_count": len(original_files),
        "database_sha256": digest(backup / "database.sql"),
        "files_archive_sha256": digest(backup / "files.tar"),
        "scope": (
            "Paired application data backup and isolated data restore; "
            "original service retained."
        ),
        "physical_location": (
            "Same laptop; not an off-site disaster-recovery test."
        )
    })

    save()

    print("BACKUP_RESTORE_PASS", flush=True)
    print("PRIVATE_BACKUP: " + str(backup), flush=True)
    print("RESULT: " + str(report_path), flush=True)

except (Exception, KeyboardInterrupt) as exc:
    report["status"] = "FAIL"
    report["error_type"] = type(exc).__name__
    report["error"] = str(exc)
    save()

    print(
        "BACKUP_RESTORE_STOPPED: " + report["phase"],
        flush=True
    )
    print(
        type(exc).__name__ + ": " + str(exc),
        flush=True
    )
    print("RESULT: " + str(report_path), flush=True)

    raise SystemExit(1)
