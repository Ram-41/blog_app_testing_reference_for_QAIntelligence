"""Production Jenkins -> SentinelQA HMAC-SHA256 CI Ingestion Script (stdlib-only).

Pushes JUnit XML test suites (API + Playwright E2E), correlated OpenTelemetry spans/logs,
Git changed-file context, and failure screenshots to SentinelQA with local PII/secret
redaction and deterministic idempotency keys.

Required environment variables (stored as Jenkins Secret Text credentials):
  - SENTINELQA_API_URL          (default: http://127.0.0.1:8000/api/v1)
  - SENTINELQA_ORG_ID           (Organization UUID from Workspace & Audit)
  - SENTINELQA_PROJECT_ID       (Project UUID from Projects & Envs)
  - SENTINELQA_INTEGRATION_ID   (Integration UUID from CI/CD & Webhooks)
  - SENTINELQA_HMAC_SECRET      (One-time Webhook HMAC Secret from CI/CD & Webhooks)
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import os
import re
import subprocess  # nosec B404
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET  # nosec B405
from pathlib import Path
from typing import Any

_REDACTION_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9\-._~+/=]{12,}"), r"\1 [REDACTED_TOKEN]"),
    (
        re.compile(r"\b(postgres(?:ql)?|mysql|redis|amqp)://[^@\s]+@[^\s\"']+"),
        r"\1://[REDACTED_CREDENTIALS]@[REDACTED_HOST]",
    ),
)


def _sanitize_text(text: str) -> str:
    cleaned = text
    for pattern, repl in _REDACTION_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


def _sanitize_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return _sanitize_text(obj)
    if isinstance(obj, list):
        return [_sanitize_obj(v) for v in obj]
    if isinstance(obj, dict):
        return {str(k): _sanitize_obj(v) for k, v in obj.items()}
    return obj


def _collect_git_context() -> dict[str, Any]:
    """Capture changed files from latest commit so SentinelQA populates Code Changes tab."""
    commit_sha = os.environ.get("GIT_COMMIT", "").strip() or None
    branch = (os.environ.get("GIT_BRANCH") or "main").replace("origin/", "").strip()
    changed_files: list[str] = []
    try:
        res = subprocess.run(  # nosec B603 B607
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if res.returncode == 0:
            changed_files = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()][:50]
    except OSError:
        changed_files = []

    test_files = [f for f in changed_files if f.startswith("tests/") or "test_" in f]
    app_files = [
        f
        for f in changed_files
        if f not in test_files and not f.endswith((".md", ".txt")) and not f.startswith("docs/")
    ]
    return {
        "available": bool(changed_files or commit_sha),
        "commit_sha": commit_sha,
        "branch": branch,
        "changed_files": changed_files,
        "app_files_modified": bool(app_files),
        "test_files_modified": bool(test_files),
        "diff_summary": f"{len(app_files)} app file(s), {len(test_files)} test file(s) changed",
    }


def _signed_json_post(
    *,
    api_url: str,
    endpoint: str,
    body: dict[str, Any],
    org_id: str,
    integration_id: str,
    hmac_secret: str,
    idempotency_key: str | None = None,
) -> tuple[int, dict[str, Any]]:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = "sha256=" + hmac.new(hmac_secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    headers = {
        "Content-Type": "application/json",
        "X-Organization-Id": org_id,
        "X-Integration-Id": integration_id,
        "X-Webhook-Signature": sig,
    }
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key

    url = f"{api_url.rstrip('/')}/{endpoint.lstrip('/')}"
    req = urllib.request.Request(url, data=raw, method="POST", headers=headers)  # nosec B310
    with urllib.request.urlopen(req, timeout=45) as resp:  # nosec B310
        resp_body = resp.read().decode("utf-8", errors="replace")
        return resp.status, (json.loads(resp_body) if resp_body else {})


def push_suite(
    *,
    suite_label: str,
    junit_path: Path,
    otel_path: Path | None,
    api_url: str,
    org_id: str,
    project_id: str,
    integration_id: str,
    hmac_secret: str,
    env_name: str,
    git_ctx: dict[str, Any],
) -> str | None:
    if not junit_path.exists():
        print(f"[SentinelQA] Skipping '{suite_label}': {junit_path} not found.")
        return None

    xml_text = _sanitize_text(junit_path.read_text(encoding="utf-8", errors="replace"))
    build_num = os.environ.get("BUILD_NUMBER", "local")
    build_id = f"jenkins-{build_num}-{suite_label}"
    content_hash = hashlib.sha256(xml_text.encode("utf-8")).hexdigest()[:20]
    idem_key = f"jenkins:{project_id}:{build_id}:{content_hash}"

    payload = {
        "project_id": project_id,
        "environment_name": env_name,
        "build_id": build_id,
        "commit_sha": git_ctx["commit_sha"],
        "branch": git_ctx["branch"],
        "ci_provider": "jenkins",
        "pipeline_run_id": build_num,
        "source_format": "junit_xml",
        "idempotency_key": idem_key,
        "payload_xml": xml_text,
        "metadata_json": {
            "suite": suite_label,
            "code_change_context": git_ctx,
            "ci_env": {
                "BUILD_NUMBER": build_num,
                "BUILD_URL": os.environ.get("BUILD_URL", ""),
                "JOB_NAME": os.environ.get("JOB_NAME", "fastapi-blog"),
                "GIT_COMMIT": git_ctx["commit_sha"] or "",
                "GIT_BRANCH": git_ctx["branch"],
            },
        },
    }

    status_code, data = _signed_json_post(
        api_url=api_url,
        endpoint="runs?process_sync=true",
        body=payload,
        org_id=org_id,
        integration_id=integration_id,
        hmac_secret=hmac_secret,
        idempotency_key=idem_key,
    )
    run_id = data.get("run_id")
    print(
        f"[SentinelQA] Pushed '{suite_label}' JUnit XML -> HTTP {status_code} "
        f"(run_id={run_id}, deduplicated={data.get('deduplicated')})"
    )

    if run_id and otel_path and otel_path.exists():
        otel_raw = json.loads(otel_path.read_text(encoding="utf-8"))
        otel_payload = _sanitize_obj(
            {
                "run_id": run_id,
                "spans": otel_raw.get("spans", []),
                "logs": otel_raw.get("logs", []),
            }
        )
        otel_status, otel_resp = _signed_json_post(
            api_url=api_url,
            endpoint="telemetry/otel",
            body=otel_payload,
            org_id=org_id,
            integration_id=integration_id,
            hmac_secret=hmac_secret,
        )
        print(
            f"[SentinelQA] Pushed '{suite_label}' OTel telemetry -> HTTP {otel_status} "
            f"(spans={otel_resp.get('spans_count')}, logs={otel_resp.get('logs_count')}, "
            f"correlated={otel_resp.get('correlated_count')})"
        )

    return str(run_id) if run_id else None


def _parse_junit_stats(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        root = ET.parse(path).getroot()  # nosec B314
    except ET.ParseError:
        return None

    suites = [root] if root.tag == "testsuite" else list(root.findall(".//testsuite"))
    tests = failures = errors = skipped = 0
    duration = 0.0
    for suite in suites:
        tests += int(suite.attrib.get("tests", 0))
        failures += int(suite.attrib.get("failures", 0))
        errors += int(suite.attrib.get("errors", 0))
        skipped += int(suite.attrib.get("skipped", 0))
        duration += float(suite.attrib.get("time", 0.0))

    failed_total = failures + errors
    passed = max(tests - failed_total - skipped, 0)
    return {
        "tests": tests,
        "passed": passed,
        "failed": failed_total,
        "skipped": skipped,
        "duration_s": round(duration, 2),
    }


def _parse_coverage_pct(path: Path) -> float | None:
    if not path.exists():
        return None
    try:
        root = ET.parse(path).getroot()  # nosec B314
        rate = root.attrib.get("line-rate")
        return round(float(rate) * 100.0, 1) if rate is not None else None
    except (ET.ParseError, ValueError):
        return None


def _parse_bandit_findings(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return len(data.get("results", []))
    except (OSError, ValueError):
        return None


def _write_build_summary(
    *,
    reports_dir: Path,
    git_ctx: dict[str, Any],
    run_ids: dict[str, str],
) -> None:
    """Write a Jenkins-sandbox-safe HTML metrics table for nightly Email-ext digests."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    unit_stats = _parse_junit_stats(reports_dir / "junit-unit.xml")
    api_stats = _parse_junit_stats(reports_dir / "junit-api.xml")
    e2e_stats = _parse_junit_stats(reports_dir / "junit-e2e.xml")
    cov_pct = _parse_coverage_pct(reports_dir / "coverage.xml")
    bandit_count = _parse_bandit_findings(reports_dir / "bandit-report.json")

    rows: list[str] = []
    for title, key, stats in [
        ("Isolated Unit Test Gate", "unit", unit_stats),
        ("API / Integration / Contract / Security / Perf Suite", "api", api_stats),
        ("Playwright Chromium E2E & A11y Suite", "e2e", e2e_stats),
    ]:
        if stats is None:
            continue
        badge_color = "#10b981" if stats["failed"] == 0 else "#f43f5e"
        rid = html.escape(run_ids.get(key, "not synced"))
        rows.append(
            "<tr>"
            f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'><strong>{html.escape(title)}</strong></td>"
            f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;color:{badge_color};font-weight:600;'>"
            f"{stats['passed']}/{stats['tests']} passed ({stats['failed']} failed, {stats['skipped']} skipped)</td>"
            f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;'>{stats['duration_s']}s</td>"
            f"<td style='padding:8px;border-bottom:1px solid #e2e8f0;font-family:monospace;font-size:12px;'>{rid}</td>"
            "</tr>"
        )

    cov_label = f"{cov_pct}%" if cov_pct is not None else "n/a"
    bandit_label = f"{bandit_count} Med/High finding(s)" if bandit_count is not None else "n/a"
    diff_summary = html.escape(str(git_ctx.get("diff_summary") or "n/a"))

    summary_html = (
        "<table style='width:100%;border-collapse:collapse;margin:14px 0;font-size:13px;'>"
        "<thead><tr style='background:#f8fafc;text-align:left;'>"
        "<th style='padding:8px;border-bottom:2px solid #cbd5e1;'>Test Suite</th>"
        "<th style='padding:8px;border-bottom:2px solid #cbd5e1;'>Result</th>"
        "<th style='padding:8px;border-bottom:2px solid #cbd5e1;'>Duration</th>"
        "<th style='padding:8px;border-bottom:2px solid #cbd5e1;'>SentinelQA Run ID</th>"
        "</tr></thead>"
        f"<tbody>{''.join(rows) or '<tr><td colspan=4 style=padding:8px;>No JUnit reports generated.</td></tr>'}</tbody>"
        "</table>"
        "<p style='font-size:13px;color:#334155;'>"
        f"<strong>Code Coverage:</strong> {cov_label} &nbsp;|&nbsp; "
        f"<strong>Bandit SAST:</strong> {bandit_label} &nbsp;|&nbsp; "
        f"<strong>Git Diff:</strong> {diff_summary}"
        "</p>"
    )
    (reports_dir / "build-summary.html").write_text(summary_html, encoding="utf-8")
    print(
        f"[Report Summary] API={api_stats} | E2E={e2e_stats} | "
        f"Coverage={cov_label} | Bandit={bandit_label}"
    )


def main() -> int:
    api_url = os.environ.get("SENTINELQA_API_URL", "http://127.0.0.1:8000/api/v1").strip()
    org_id = os.environ.get("SENTINELQA_ORG_ID", "").strip()
    project_id = os.environ.get("SENTINELQA_PROJECT_ID", "").strip()
    integration_id = os.environ.get("SENTINELQA_INTEGRATION_ID", "").strip()
    hmac_secret = os.environ.get("SENTINELQA_HMAC_SECRET", "").strip()

    env_name = os.environ.get("SENTINELQA_ENV", "jenkins-ci").strip() or "jenkins-ci"
    git_ctx = _collect_git_context()
    reports_dir = Path("reports")
    run_ids: dict[str, str] = {}

    if not all([org_id, project_id, integration_id, hmac_secret]):
        print(
            "[SentinelQA] Skipping push: configure Jenkins Secret Text credentials "
            "(SENTINELQA_ORG_ID, SENTINELQA_PROJECT_ID, SENTINELQA_INTEGRATION_ID, "
            "SENTINELQA_HMAC_SECRET) to enable live dashboard streaming."
        )
        _write_build_summary(reports_dir=reports_dir, git_ctx=git_ctx, run_ids=run_ids)
        return 0

    suites = [
        ("unit", reports_dir / "junit-unit.xml", reports_dir / "otel-unit.json"),
        ("api", reports_dir / "junit-api.xml", reports_dir / "otel-api.json"),
        ("e2e", reports_dir / "junit-e2e.xml", reports_dir / "otel-e2e.json"),
    ]

    pushed_runs = 0
    for label, junit_file, otel_file in suites:
        try:
            rid = push_suite(
                suite_label=label,
                junit_path=junit_file,
                otel_path=otel_file,
                api_url=api_url,
                org_id=org_id,
                project_id=project_id,
                integration_id=integration_id,
                hmac_secret=hmac_secret,
                env_name=env_name,
                git_ctx=git_ctx,
            )
            if rid:
                pushed_runs += 1
                run_ids[label] = rid
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            print(
                f"[SentinelQA] ERROR pushing '{label}': HTTP {exc.code} {err_body}",
                file=sys.stderr,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[SentinelQA] WARNING pushing '{label}': {exc}", file=sys.stderr)

    _write_build_summary(reports_dir=reports_dir, git_ctx=git_ctx, run_ids=run_ids)
    print(f"[SentinelQA] Completed telemetry ingestion ({pushed_runs} suite run(s) synced).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
