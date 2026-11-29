#!/usr/bin/env python3
"""Cloud Vault guest log monitor, adapted from Part C's two shell watchers.

Run as root on the corresponding guest:
  python3 monitor.py --role app --check
  python3 monitor.py --role app --once
  python3 monitor.py --role db --once

--check never creates state or alerts. A DB monitor's first --once establishes
a baseline; only subsequent denials trigger alerts. APP uses a rolling Docker
timestamp window and alerts when the count crosses the threshold. It rearms
after a run below the threshold. No account names or raw messages are saved.

Journal cursor loss is an error, not zero denials. After investigating a gap,
--reset-baseline intentionally begins a new DB baseline. File rotation/truncation
is reported, then the new file is read from its start; unread bytes in the old
file cannot be recovered by this monitor. systemd timer should run every minute.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time


MAX_OUTPUT = 16 * 1024 * 1024
STATE_VERSION = 1
LOGIN_FAILURE = re.compile(r"\baction=login_failed(?=\s|$)")


class MonitorError(Exception):
    """Only a stable, non-sensitive error code is exposed to callers."""


def command(args: list[str], code: str) -> str:
    try:
        result = subprocess.run(
            args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise MonitorError(code) from exc
    if result.returncode != 0:
        raise MonitorError(code)
    if len(result.stdout) + len(result.stderr) > MAX_OUTPUT:
        raise MonitorError("LOG_OUTPUT_TOO_LARGE")
    # Docker forwards the container's stderr stream to its own stderr. Only
    # successful docker logs calls may combine the two streams.
    data = result.stdout
    if args[:2] == ["docker", "logs"]:
        if data and result.stderr and not data.endswith(b"\n"):
            data += b"\n"
        data += result.stderr
    elif result.stderr.strip():
        # journalctl can warn about unavailable cursors while returning zero.
        raise MonitorError(code + "_WARNING")
    return data.decode("utf-8", errors="replace")


def timestamp(value: str) -> float:
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone missing")
        return parsed.timestamp()
    except (ValueError, OverflowError) as exc:
        raise MonitorError("INVALID_LOG_TIMESTAMP") from exc


def fingerprint(*parts: str) -> str:
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def docker_source(container: str, now: float, window: int) -> tuple[dict, list[str]]:
    info = command([
        "docker", "inspect", "--format",
        "{{.Id}}|{{.State.Running}}|{{.HostConfig.LogConfig.Type}}", container,
    ], "DOCKER_SOURCE_UNAVAILABLE").strip().split("|")
    if len(info) != 3 or not re.fullmatch(r"[0-9a-f]{64}", info[0]):
        raise MonitorError("INVALID_DOCKER_METADATA")
    if info[1] != "true":
        raise MonitorError("APP_CONTAINER_NOT_RUNNING")
    if info[2] == "none":
        raise MonitorError("DOCKER_LOGGING_DISABLED")
    output = command([
        "docker", "logs", "--timestamps", "--since", str(now - window),
        "--until", str(now), container,
    ], "DOCKER_LOG_READ_FAILED")
    events = []
    for line in output.splitlines():
        if not LOGIN_FAILURE.search(line):
            continue
        stamp, separator, _message = line.partition(" ")
        if not separator:
            raise MonitorError("INVALID_DOCKER_LOG_RECORD")
        at = timestamp(stamp)
        if now - window <= at <= now:
            # A digest distinguishes distinct records without retaining user data.
            events.append(fingerprint(stamp, line))
    return {
        "source_type": "docker",
        "source_fingerprint": fingerprint("docker", info[0], info[2]),
        "container": container,
        "logging_driver": info[2],
    }, events


def parse_journal(output: str) -> list[dict]:
    records = []
    for line in output.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            cursor = row["__CURSOR"]
            at = int(row["__REALTIME_TIMESTAMP"]) / 1_000_000
            message = row.get("MESSAGE", "")
            if not isinstance(cursor, str) or not cursor:
                raise ValueError("cursor")
            if isinstance(message, list):
                # journald encodes non-UTF8 fields as byte arrays.
                message = bytes(message).decode("utf-8", errors="replace")
            if not isinstance(message, str):
                raise ValueError("message")
            records.append({"cursor": cursor, "at": at,
                            "denied": "Access denied" in message})
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise MonitorError("INVALID_JOURNAL_RECORD") from exc
    return records


def db_source() -> dict:
    command(["systemctl", "is-active", "mariadb.service"], "DB_SERVICE_NOT_ACTIVE")
    values = command([
        "mariadb", "--protocol=socket", "--batch", "--skip-column-names",
        "--execute", "SELECT @@log_error, @@log_warnings, @@datadir",
    ], "DB_LOG_CONFIG_UNAVAILABLE").rstrip("\r\n").split("\t")
    if len(values) != 3:
        raise MonitorError("INVALID_DB_LOG_CONFIG")
    try:
        warnings = int(values[1])
    except ValueError as exc:
        raise MonitorError("INVALID_DB_LOG_CONFIG") from exc
    if warnings < 2:
        raise MonitorError("DB_DENIAL_LOGGING_NOT_ENABLED")
    logfile = values[0]
    if logfile in ("", "stderr", "/dev/stderr", "/proc/self/fd/2"):
        return {
            "source_type": "journald", "unit": "mariadb.service",
            "source_fingerprint": fingerprint("journald", "mariadb.service"),
            "log_warnings": warnings,
        }
    path = Path(logfile)
    if not path.is_absolute():
        path = Path(values[2]) / path
    return {
        "source_type": "file", "path": str(path),
        "source_fingerprint": fingerprint("file", str(path)),
        "log_warnings": warnings,
    }


def journal_rows(source: dict, cursor: str | None = None) -> list[dict]:
    args = ["journalctl", "--unit", source["unit"], "--no-pager", "--quiet",
            "--all", "--output=json", "--output-fields=MESSAGE"]
    if cursor is None:
        args += ["--lines=1"]
    else:
        # Verify the saved cursor still resolves exactly before requesting newer
        # records. Some journalctl releases seek to a near cursor after vacuuming.
        probe = parse_journal(command(
            args + ["--cursor", cursor, "--lines=+1"],
            "JOURNAL_CURSOR_UNAVAILABLE",
        ))
        if len(probe) != 1 or probe[0]["cursor"] != cursor:
            raise MonitorError("JOURNAL_CURSOR_UNAVAILABLE")
        args += ["--after-cursor", cursor]
    return parse_journal(command(args, "JOURNAL_READ_FAILED"))


def read_db(source: dict, state: dict | None, check: bool = False) -> tuple[dict, dict]:
    if source["source_type"] == "journald":
        if state is not None and not check:
            if not isinstance(state.get("cursor"), str) or not state["cursor"]:
                raise MonitorError("INVALID_MONITOR_STATE")
        rows = journal_rows(source, None if check or state is None else state.get("cursor"))
        if (check or state is None) and not rows:
            raise MonitorError("DB_JOURNAL_HISTORY_EMPTY")
        if check or state is None:
            return {"count": 0, "baseline_created": not check}, {"cursor": rows[-1]["cursor"]}
        end = rows[-1]["cursor"] if rows else state["cursor"]
        return {
            "count": sum(row["denied"] for row in rows), "baseline_created": False,
            "source_reset": None,
            "batch_id": fingerprint(source["source_fingerprint"], state["cursor"], end),
        }, {"cursor": end}

    path = Path(source["path"])
    try:
        with path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise MonitorError("DB_LOG_NOT_REGULAR_FILE")
            identity = {"device": info.st_dev, "inode": info.st_ino}
            if check or state is None:
                if info.st_size == 0:
                    raise MonitorError("DB_LOG_HISTORY_EMPTY")
                # Start at the last complete line, so a later completion of a
                # partial log line is still examined on the next run.
                stream.seek(max(0, info.st_size - 65536))
                tail_start = stream.tell()
                tail = stream.read()
                end = tail_start + tail.rfind(b"\n") + 1
                if b"\n" not in tail:
                    raise MonitorError("DB_LOG_NO_COMPLETE_RECORD")
                return {"count": 0, "baseline_created": not check}, {**identity, "offset": end}
            offset = state.get("offset")
            if not isinstance(offset, int) or offset < 0:
                raise MonitorError("INVALID_MONITOR_STATE")
            reset = (state.get("device"), state.get("inode")) != (info.st_dev, info.st_ino)
            reset = reset or info.st_size < offset
            start = 0 if reset else offset
            stream.seek(start)
            data = stream.read(MAX_OUTPUT + 1)
            if len(data) > MAX_OUTPUT:
                raise MonitorError("LOG_OUTPUT_TOO_LARGE")
            complete = data[:data.rfind(b"\n") + 1]
            end = start + len(complete)
            count = sum(b"Access denied" in line for line in complete.splitlines())
    except OSError as exc:
        raise MonitorError("DB_LOG_FILE_UNAVAILABLE") from exc
    return {
        "count": count, "baseline_created": False,
        "source_reset": "file_rotated_or_truncated" if reset else None,
        "batch_id": fingerprint(source["source_fingerprint"], str(info.st_dev),
                                str(info.st_ino), str(start), str(end)),
    }, {**identity, "offset": end}


def app_evaluation(source: dict, events: list[str], state: dict | None,
                   threshold: int) -> tuple[dict, dict]:
    count = len(events)
    reached = count >= threshold
    previously_reached = bool(state and state.get("threshold_reached"))
    emit = reached and not previously_reached
    return {
        "count": count, "baseline_created": state is None,
        "threshold_reached": reached, "should_alert": emit,
        "batch_id": fingerprint(source["source_fingerprint"], *sorted(events)),
    }, {"threshold_reached": reached}


def private_directory(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise MonitorError("UNSAFE_OUTPUT_DIRECTORY")


def read_state(path: Path, role: str) -> dict | None:
    if not path.exists():
        return None
    if path.is_symlink():
        raise MonitorError("UNSAFE_STATE_FILE")
    try:
        data = json.loads(path.read_text())
        if data.get("version") != STATE_VERSION or data.get("role") != role:
            raise ValueError("version or role")
        if not isinstance(data.get("last_checked_at"), (int, float)):
            raise ValueError("timestamp")
        if not math.isfinite(data["last_checked_at"]):
            raise ValueError("timestamp")
        if not isinstance(data.get("source_fingerprint"), str):
            raise ValueError("source")
        if role == "app" and not isinstance(data.get("threshold_reached"), bool):
            raise ValueError("threshold state")
        return data
    except (OSError, ValueError, AttributeError) as exc:
        raise MonitorError("INVALID_MONITOR_STATE") from exc


def write_state(path: Path, value: dict) -> None:
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
            name = out.name
            os.chmod(name, 0o600)
            json.dump(value, out, sort_keys=True)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


def append_alert(path: Path, alert: dict) -> bool:
    private_directory(path.parent)
    # A stable event ID plus last-line check makes a retry after a crash between
    # writing the alert and saving state harmless for this single-role log.
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags, 0o600), "r+", encoding="utf-8") as out:
        fcntl.flock(out, fcntl.LOCK_EX)
        out.seek(0, os.SEEK_END)
        size = out.tell()
        if size:
            out.seek(max(0, size - 8192))
            lines = out.read().splitlines()
            if lines:
                try:
                    if json.loads(lines[-1]).get("event_id") == alert["event_id"]:
                        return False
                except (ValueError, AttributeError):
                    raise MonitorError("INVALID_ALERT_LOG")
        out.seek(0, os.SEEK_END)
        out.write(json.dumps(alert, sort_keys=True) + "\n")
        out.flush()
        os.fsync(out.fileno())
    return True


def evaluate(args: argparse.Namespace, state: dict | None, now: float) -> tuple[dict, dict]:
    if args.role == "app":
        source, events = docker_source(args.container, now, args.window_seconds)
        if state and state.get("source_fingerprint") != source["source_fingerprint"]:
            state = None  # Container recreation starts a new rolling-window source.
        if state and (state.get("threshold"), state.get("window_seconds")) != (
            args.threshold, args.window_seconds
        ):
            state = None  # A changed policy must be evaluated as a new baseline.
        result, next_state = app_evaluation(source, events, state, args.threshold)
        result.update(threshold=args.threshold, window_seconds=args.window_seconds)
        next_state.update(threshold=args.threshold, window_seconds=args.window_seconds)
    else:
        source = db_source()
        if state and state.get("source_fingerprint") != source["source_fingerprint"]:
            raise MonitorError("DB_LOG_SOURCE_CHANGED_RESET_REQUIRED")
        result, next_state = read_db(source, state, args.check)
        result["should_alert"] = result["count"] > 0
    return {**source, **result}, next_state


def run(args: argparse.Namespace) -> dict:
    now = time.time()
    if args.check:
        result, _ = evaluate(args, None, now)
        result.pop("batch_id", None)
        result.pop("should_alert", None)
        result.update(status="ready", role=args.role, baseline_created=False,
                      alert_emitted=False, alert_event_id=None)
        return result
    state_dir = Path(args.state_dir)
    private_directory(state_dir)
    path = state_dir / (args.role + "-monitor.json")
    lock_path = state_dir / (args.role + "-monitor.lock")
    flags = os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW
    with os.fdopen(os.open(lock_path, flags, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = None if args.reset_baseline else read_state(path, args.role)
        if state and state.get("last_checked_at", 0) > now + 5:
            raise MonitorError("CLOCK_MOVED_BACKWARDS")
        result, extra_state = evaluate(args, state, now)
        emitted = False
        event_id = None
        if result.pop("should_alert"):
            event_id = result["batch_id"]
            emitted = append_alert(Path(args.alert_log), {
                "event_id": event_id,
                "timestamp": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(),
                "role": args.role,
                "event": "login_failure_threshold" if args.role == "app" else "db_access_denied",
                "count": result["count"],
                "source_type": result["source_type"],
                "source_fingerprint": result["source_fingerprint"],
                **({"threshold": args.threshold, "window_seconds": args.window_seconds}
                   if args.role == "app" else {}),
            })
        result.pop("batch_id", None)
        write_state(path, {
            "version": STATE_VERSION, "role": args.role,
            "source_fingerprint": result["source_fingerprint"],
            "last_checked_at": now, **extra_state,
        })
        result.update(status="ok", role=args.role, alert_emitted=emitted,
                      alert_event_id=event_id)
        return result


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--role", choices=("app", "db"), required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--once", action="store_true", help="One timer evaluation (default).")
    parser.add_argument("--state-dir", default="/var/lib/cloudvault-team")
    parser.add_argument("--alert-log", default="/var/log/cloudvault-team/alerts.jsonl")
    parser.add_argument("--container", default="vault-app")
    parser.add_argument("--window-seconds", type=int, default=300)
    parser.add_argument("--threshold", type=int, default=5)
    parser.add_argument("--reset-baseline", action="store_true",
                        help="Explicitly replace state after investigating a log gap.")
    args = parser.parse_args(argv)
    if args.threshold < 1 or not 1 <= args.window_seconds <= 86400:
        parser.error("threshold must be positive; window must be 1..86400 seconds")
    if args.reset_baseline and args.check:
        parser.error("--reset-baseline cannot be used with --check")
    return args


def main() -> int:
    args = arguments()
    try:
        if os.geteuid() != 0:
            raise MonitorError("ROOT_REQUIRED")
        os.umask(0o077)
        print(json.dumps(run(args), sort_keys=True))
        return 0
    except MonitorError as exc:
        print(json.dumps({"status": "error", "role": args.role, "error_code": str(exc)}))
        return 1
    except OSError:
        print(json.dumps({"status": "error", "role": args.role, "error_code": "MONITOR_IO_FAILED"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
