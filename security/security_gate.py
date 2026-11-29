
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TODAY = datetime.now(timezone.utc).date()

with open(ROOT / "security/exceptions.json", encoding="utf-8") as f:
    exceptions = json.load(f)["exceptions"]

blocked = 0
review = 0
accepted = 0


def valid_exception(image, vuln):
    for item in exceptions:
        if (
            item["image"] == image
            and item["cve"] == vuln["VulnerabilityID"]
            and item["package"] == vuln["PkgName"]
            and item["version"] == vuln["InstalledVersion"]
            and item["status"] == "approved"
            and item["approved_by"].strip()
            and item["reason"].strip()
            and item["mitigation"].strip()
            and TODAY <= datetime.strptime(
                item["expires"], "%Y-%m-%d"
            ).date()
        ):
            return True

    return False


reports = {
    "trivy-app.json": "vault-app:ci",
    "trivy-web.json": "vault-web:ci",
}

for filename, image in reports.items():
    print(f"\n=== {filename} ===")

    with open(ROOT / filename, encoding="utf-8") as f:
        report = json.load(f)

    if report.get("ArtifactName") != image:
        sys.exit(f"Invalid image: {filename}")

    results = report.get("Results", [])

    if not any(
        r.get("Class") == "os-pkgs" and r.get("Packages")
        for r in results
    ):
        sys.exit(f"Missing OS scan results: {filename}")

    for result in results:
        for vuln in result.get("Vulnerabilities") or []:
            severity = vuln["Severity"]
            fixed = vuln.get("FixedVersion") or ""
            cve = vuln["VulnerabilityID"]
            package = vuln["PkgName"]
            version = vuln["InstalledVersion"]

            detail = f"{cve} {package} {version} {severity}"

            if severity == "CRITICAL" or (
                severity == "HIGH" and fixed
            ):
                blocked += 1
                print(f"[BLOCK] {detail}")

            elif severity == "HIGH":
                if valid_exception(image, vuln):
                    accepted += 1
                    print(f"[ACCEPTED] {detail}")
                else:
                    review += 1
                    print(f"[REVIEW] {detail}")

print("\n=== Security Gate Summary ===")
print(f"Blocked findings: {blocked}")
print(f"Pending risk review: {review}")
print(f"Accepted exceptions: {accepted}")

if blocked or review:
    print("Security Gate failed")
    sys.exit(1)

print("Security Gate passed")
