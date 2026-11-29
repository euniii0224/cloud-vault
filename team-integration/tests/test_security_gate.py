
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def gate(tmp_path):
    security = tmp_path / "security"
    security.mkdir()

    shutil.copy(
        ROOT / "security/security_gate.py",
        security / "security_gate.py"
    )

    def run(
        severity=None,
        fixed="",
        approved=False,
        expires="2099-12-31",
        version="1.0",
        missing=False,
        wrong_image=False
    ):
        exceptions = []

        if approved:
            exceptions.append({
                "image": "vault-app:ci",
                "cve": "CVE-TEST-0001",
                "package": "test-package",
                "version": version,
                "status": "approved",
                "approved_by": "test-reviewer",
                "reason": "Test exception",
                "mitigation": "Test security control",
                "expires": expires
            })

        (security / "exceptions.json").write_text(
            json.dumps({"exceptions": exceptions}),
            encoding="utf-8"
        )

        vulnerabilities = []

        if severity:
            vulnerabilities.append({
                "VulnerabilityID": "CVE-TEST-0001",
                "PkgName": "test-package",
                "InstalledVersion": "1.0",
                "FixedVersion": fixed,
                "Severity": severity
            })

        for name in ["app", "web"]:
            report = {
                "ArtifactName": (
                    "wrong-image:ci"
                    if wrong_image and name == "app"
                    else f"vault-{name}:ci"
                ),
                "Results": [{
                    "Class": "os-pkgs",
                    "Packages": [
                        {"Name": "test-package"}
                    ],
                    "Vulnerabilities": (
                        vulnerabilities
                        if name == "app"
                        else []
                    )
                }]
            }

            if missing and name == "app":
                continue

            (tmp_path / f"trivy-{name}.json").write_text(
                json.dumps(report),
                encoding="utf-8"
            )

        return subprocess.run(
            [sys.executable, str(security / "security_gate.py")],
            capture_output=True,
            text=True,
            encoding="utf-8"
        )

    return run


def test_clean_image(gate):
    assert gate().returncode == 0


def test_critical_blocked(gate):
    result = gate(severity="CRITICAL", approved=True)
    assert result.returncode == 1
    assert "[BLOCK]" in result.stdout


def test_fixable_high_blocked(gate):
    result = gate(severity="HIGH", fixed="2.0")
    assert result.returncode == 1
    assert "[BLOCK]" in result.stdout


def test_unapproved_high_blocked(gate):
    result = gate(severity="HIGH")
    assert result.returncode == 1
    assert "[REVIEW]" in result.stdout


def test_approved_high_accepted(gate):
    result = gate(severity="HIGH", approved=True)
    assert result.returncode == 0
    assert "[ACCEPTED]" in result.stdout


def test_expired_exception_blocked(gate):
    result = gate(
        severity="HIGH",
        approved=True,
        expires="2000-01-01"
    )
    assert result.returncode == 1
    assert "[REVIEW]" in result.stdout


def test_version_mismatch_blocked(gate):
    result = gate(
        severity="HIGH",
        approved=True,
        version="0.9"
    )
    assert result.returncode == 1
    assert "[REVIEW]" in result.stdout


def test_new_patch_blocks_exception(gate):
    result = gate(
        severity="HIGH",
        approved=True,
        fixed="2.0"
    )
    assert result.returncode == 1
    assert "[BLOCK]" in result.stdout


def test_missing_report_blocked(gate):
    result = gate(missing=True)
    assert result.returncode == 1


def test_wrong_image_blocked(gate):
    result = gate(wrong_image=True)
    assert result.returncode == 1
    assert "Invalid image" in result.stderr
