"""Unit tests for CI/CD helper scripts (SentinelQA redaction/HMAC/reporting & DB reset guard)."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from unittest.mock import patch

import allure
import pytest

from scripts import push_to_sentinelqa, reset_test_db


@allure.feature("Unit Tests — CI/CD Scripts")
@pytest.mark.unit
class TestResetTestDbSafetyGuard:
    @pytest.mark.parametrize(
        "dangerous_url",
        [
            "postgresql+psycopg://bloguser:blogpass@127.0.0.1:5432/fastapi_blog",
            "postgresql+psycopg://bloguser:blogpass@127.0.0.1:5432/production",
            "postgresql+psycopg://bloguser:blogpass@127.0.0.1:5432/sentinelqa",
        ],
    )
    def test_refuses_non_test_database_names(self, monkeypatch, dangerous_url):
        monkeypatch.setenv("TEST_DATABASE_URL", dangerous_url)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        with patch("scripts.reset_test_db.psycopg.connect") as mock_conn:
            code = reset_test_db.main()
            assert code == 2
            mock_conn.assert_not_called()

    def test_fails_when_no_database_url_configured(self, monkeypatch):
        monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
        monkeypatch.delenv("DATABASE_URL", raising=False)
        assert reset_test_db.main() == 1


@allure.feature("Unit Tests — CI/CD Scripts")
@pytest.mark.unit
class TestPushToSentinelQAUnit:
    def test_secret_and_pii_redaction(self):
        fake_jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF1234567890"
        sample = (
            f"jwt={fake_jwt} "
            "aws=AKIAIOSFODNN7EXAMPLE "
            "auth=Bearer supersecrettoken123456 "
            "db=postgresql://admin:hunter2@db.internal:5432/prod"
        )
        sanitized = push_to_sentinelqa._sanitize_text(sample)

        assert fake_jwt not in sanitized
        assert "[REDACTED_JWT]" in sanitized
        assert "AKIAIOSFODNN7EXAMPLE" not in sanitized
        assert "[REDACTED_AWS_KEY]" in sanitized
        assert "supersecrettoken123456" not in sanitized
        assert "Bearer [REDACTED_TOKEN]" in sanitized
        assert "hunter2" not in sanitized
        assert "[REDACTED_CREDENTIALS]" in sanitized

    def test_sanitize_obj_recursively_redacts_nested_structures(self):
        payload = {
            "logs": [
                {"msg": "Authorization: Bearer abcdefghijkl123456"},
                {"count": 3},
            ],
        }
        cleaned = push_to_sentinelqa._sanitize_obj(payload)
        assert "abcdefghijkl123456" not in cleaned["logs"][0]["msg"]
        assert cleaned["logs"][1]["count"] == 3

    def test_junit_coverage_bandit_parsers_and_html_summary(self, tmp_path: Path):
        (tmp_path / "junit-api.xml").write_text(
            '<testsuites><testsuite tests="10" failures="1" errors="0" skipped="1" time="4.25"/></testsuites>',
            encoding="utf-8",
        )
        (tmp_path / "junit-e2e.xml").write_text(
            '<testsuite tests="5" failures="0" errors="0" skipped="0" time="12.5"/>',
            encoding="utf-8",
        )
        (tmp_path / "coverage.xml").write_text(
            '<coverage line-rate="0.914" version="7.0"/>',
            encoding="utf-8",
        )
        (tmp_path / "bandit-report.json").write_text(
            json.dumps({"results": [{"issue_severity": "MEDIUM"}]}),
            encoding="utf-8",
        )

        api_stats = push_to_sentinelqa._parse_junit_stats(tmp_path / "junit-api.xml")
        assert api_stats == {
            "tests": 10,
            "passed": 8,
            "failed": 1,
            "skipped": 1,
            "duration_s": 4.25,
        }
        assert push_to_sentinelqa._parse_coverage_pct(tmp_path / "coverage.xml") == 91.4
        assert push_to_sentinelqa._parse_bandit_findings(tmp_path / "bandit-report.json") == 1

        push_to_sentinelqa._write_build_summary(
            reports_dir=tmp_path,
            git_ctx={"diff_summary": "1 app file(s), 2 test file(s) changed"},
            run_ids={"api": "run-123", "e2e": "run-456"},
        )
        summary_html = (tmp_path / "build-summary.html").read_text(encoding="utf-8")
        assert "8/10 passed" in summary_html
        assert "5/5 passed" in summary_html
        assert "91.4%" in summary_html
        assert "1 Med/High finding(s)" in summary_html
        assert "run-123" in summary_html

    def test_signed_json_post_computes_valid_hmac_sha256_signature(self):
        captured = {}

        class _FakeResp:
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"run_id": "abc-123"}'

        def _fake_urlopen(req, timeout=45):
            captured["headers"] = dict(req.header_items())
            captured["data"] = req.data
            return _FakeResp()

        secret = "my-hmac-webhook-secret"
        with patch("scripts.push_to_sentinelqa.urllib.request.urlopen", side_effect=_fake_urlopen):
            status_code, resp = push_to_sentinelqa._signed_json_post(
                api_url="http://127.0.0.1:8000/api/v1",
                endpoint="runs",
                body={"b": 2, "a": 1},
                org_id="org-1",
                integration_id="int-1",
                hmac_secret=secret,
                idempotency_key="idem-1",
            )

        assert status_code == 200
        assert resp == {"run_id": "abc-123"}
        expected_sig = (
            "sha256="
            + hmac.new(secret.encode("utf-8"), captured["data"], hashlib.sha256).hexdigest()
        )
        # urllib title-cases header names internally
        headers_lower = {k.lower(): v for k, v in captured["headers"].items()}
        assert headers_lower["x-webhook-signature"] == expected_sig
        assert headers_lower["idempotency-key"] == "idem-1"
        assert headers_lower["x-organization-id"] == "org-1"
        assert headers_lower["x-integration-id"] == "int-1"
