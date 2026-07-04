"""Unit tests for app.notifications.ntfy_client (PROMPT_MASTER_ARCHGUARD.md Fase 7).

No real network calls are made -- `requests.post` is patched at the call
site inside the module under test.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from app.core.schemas import (
    SeverityLevel,
    StrideCategory,
    StrideReport,
    StrideVulnerability,
)
from app.notifications.ntfy_client import (
    notify_all_findings,
    notify_analysis_complete,
    notify_critical_alert,
    notify_report,
    publish,
)


def _vulnerability(
    severity: SeverityLevel,
    title: str = "Sample vulnerability",
    category: StrideCategory = StrideCategory.SPOOFING,
    component_id: str = "comp-1",
) -> StrideVulnerability:
    return StrideVulnerability(
        category=category,
        severity=severity,
        title=title,
        description="A sample description.",
        affected_component_id=component_id,
        attack_vector="A sample attack vector.",
        impact="A sample impact.",
        countermeasures=["Do X", "Do Y", "Do Z"],
        implementation_priority=3,
    )


def _report(vulnerabilities=None, risk_score: float = 5.0) -> StrideReport:
    return StrideReport(
        vulnerabilities=vulnerabilities or [],
        overall_risk_score=risk_score,
    )


def _mock_response(mocker, status_code: int = 200):
    """Patch requests.post and return the MagicMock response it will yield."""
    response = MagicMock(spec=requests.Response)
    response.status_code = status_code
    if status_code >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(f"{status_code} error")
    else:
        response.raise_for_status.return_value = None
    mock_post = mocker.patch("app.notifications.ntfy_client.requests.post", return_value=response)
    return mock_post, response


class TestPublish:
    def test_sends_post_to_base_url_plus_topic(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "my-topic", "hello")
        args, _ = mock_post.call_args
        assert args[0] == "https://ntfy.sh/my-topic"

    def test_strips_trailing_slash_from_base_url(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh/", "my-topic", "hello")
        args, _ = mock_post.call_args
        assert args[0] == "https://ntfy.sh/my-topic"

    def test_encodes_message_as_utf8_bytes(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "risco crítico: ação necessária")
        _, kwargs = mock_post.call_args
        assert kwargs["data"] == "risco crítico: ação necessária".encode("utf-8")

    def test_sets_10_second_timeout(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello")
        _, kwargs = mock_post.call_args
        assert kwargs["timeout"] == 10

    def test_title_header_set_when_provided(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", title="My Title")
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Title"] == "My Title"

    def test_title_header_omitted_when_none(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", title=None)
        _, kwargs = mock_post.call_args
        assert "Title" not in kwargs["headers"]

    def test_priority_header_defaults_to_default(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello")
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "default"

    def test_priority_header_omitted_when_empty_string(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", priority="")
        _, kwargs = mock_post.call_args
        assert "Priority" not in kwargs["headers"]

    def test_priority_header_reflects_custom_value(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", priority="urgent")
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "urgent"

    def test_tags_header_joined_with_commas(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", tags=["warning", "rotating_light"])
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Tags"] == "warning,rotating_light"

    def test_tags_header_omitted_when_none(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", tags=None)
        _, kwargs = mock_post.call_args
        assert "Tags" not in kwargs["headers"]

    def test_markdown_header_set_to_yes_when_true(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", markdown=True)
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Markdown"] == "yes"

    def test_markdown_header_omitted_when_false(self, mocker):
        mock_post, _ = _mock_response(mocker)
        publish("https://ntfy.sh", "t", "hello", markdown=False)
        _, kwargs = mock_post.call_args
        assert "Markdown" not in kwargs["headers"]

    def test_returns_response_without_checking_status(self, mocker):
        # publish() itself must NOT call raise_for_status -- that's left to
        # _safe_publish / the higher-level notify_* functions.
        mock_post, response = _mock_response(mocker, status_code=500)
        result = publish("https://ntfy.sh", "t", "hello")
        assert result is response
        response.raise_for_status.assert_not_called()


class TestNotifyAnalysisComplete:
    def test_skips_when_topic_is_empty_string(self, mocker):
        mock_post, _ = _mock_response(mocker)
        result = notify_analysis_complete("https://ntfy.sh", "", _report())
        assert result is None
        mock_post.assert_not_called()

    def test_skips_when_topic_is_none(self, mocker):
        mock_post, _ = _mock_response(mocker)
        result = notify_analysis_complete("https://ntfy.sh", None, _report())
        assert result is None
        mock_post.assert_not_called()

    def test_publishes_with_expected_title_priority_and_tags(self, mocker):
        mock_post, _ = _mock_response(mocker)
        notify_analysis_complete("https://ntfy.sh", "my-topic", _report())
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Title"] == "ArchGuard-AI: Análise concluída"
        assert kwargs["headers"]["Priority"] == "default"
        assert kwargs["headers"]["Tags"] == "shield"

    def test_message_contains_risk_score_and_counts(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.MEDIUM), _vulnerability(SeverityLevel.LOW)]
        report = _report(vulnerabilities=vulns, risk_score=6.5)
        notify_analysis_complete("https://ntfy.sh", "my-topic", report)
        _, kwargs = mock_post.call_args
        message = kwargs["data"].decode("utf-8")
        assert "6.5/10" in message
        assert "Ameaças encontradas: 2" in message
        assert "Componentes analisados: 0" in message

    def test_returns_response_on_success(self, mocker):
        mock_post, response = _mock_response(mocker, status_code=200)
        result = notify_analysis_complete("https://ntfy.sh", "my-topic", _report())
        assert result is response

    def test_returns_none_when_request_raises_connection_error(self, mocker):
        mocker.patch(
            "app.notifications.ntfy_client.requests.post",
            side_effect=requests.exceptions.ConnectionError("network down"),
        )
        result = notify_analysis_complete("https://ntfy.sh", "my-topic", _report())
        assert result is None

    def test_returns_none_when_http_status_error(self, mocker):
        _mock_response(mocker, status_code=500)
        result = notify_analysis_complete("https://ntfy.sh", "my-topic", _report())
        assert result is None


class TestNotifyCriticalAlert:
    def test_skips_when_topic_is_empty(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        result = notify_critical_alert("https://ntfy.sh", "", _report(vulnerabilities=vulns))
        assert result is None
        mock_post.assert_not_called()

    def test_skips_when_no_critical_or_high_findings(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.MEDIUM), _vulnerability(SeverityLevel.LOW), _vulnerability(SeverityLevel.INFORMATIONAL)]
        report = _report(vulnerabilities=vulns)
        result = notify_critical_alert("https://ntfy.sh", "my-topic", report)
        assert result is None
        mock_post.assert_not_called()

    def test_fires_with_urgent_priority_when_critical_present(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL, title="Crit vuln")]
        notify_critical_alert("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "urgent"
        assert "crítica" in kwargs["headers"]["Title"]

    def test_fires_with_high_priority_when_only_high_present(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.HIGH, title="High vuln")]
        notify_critical_alert("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "high"
        assert "alta severidade" in kwargs["headers"]["Title"]

    def test_tags_include_warning_and_rotating_light(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        notify_critical_alert("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Tags"] == "warning,rotating_light"

    def test_message_lists_critical_findings(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL, title="Weak auth"), _vulnerability(SeverityLevel.HIGH, title="Plaintext DB link")]
        notify_critical_alert("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        message = kwargs["data"].decode("utf-8")
        assert "Weak auth" in message
        assert "Plaintext DB link" in message

    def test_falls_back_to_derived_findings_when_critical_findings_cleared(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL, title="Weak auth")]
        report = _report(vulnerabilities=vulns)
        report.critical_findings = []  # simulate it being explicitly emptied
        notify_critical_alert("https://ntfy.sh", "my-topic", report)
        _, kwargs = mock_post.call_args
        message = kwargs["data"].decode("utf-8")
        assert "Weak auth" in message
        assert "CRITICAL" in message

    def test_returns_none_on_http_failure(self, mocker):
        _mock_response(mocker, status_code=500)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        result = notify_critical_alert("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        assert result is None

    def test_returns_response_on_success(self, mocker):
        mock_post, response = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        result = notify_critical_alert("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        assert result is response


class TestNotifyAllFindings:
    def test_skips_when_topic_is_empty(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW)]
        result = notify_all_findings("https://ntfy.sh", "", _report(vulnerabilities=vulns))
        assert result is None
        mock_post.assert_not_called()

    def test_skips_when_no_vulnerabilities(self, mocker):
        mock_post, _ = _mock_response(mocker)
        result = notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=[]))
        assert result is None
        mock_post.assert_not_called()

    def test_fires_even_for_low_only_findings(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW, title="Low finding")]
        result = notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        assert result is not None
        mock_post.assert_called_once()

    def test_priority_urgent_when_critical_present(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW), _vulnerability(SeverityLevel.CRITICAL)]
        notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "urgent"

    def test_priority_high_when_only_high_present(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.HIGH), _vulnerability(SeverityLevel.LOW)]
        notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "high"

    def test_priority_default_when_only_low_or_below_present(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW), _vulnerability(SeverityLevel.INFORMATIONAL)]
        notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "default"

    def test_message_lists_every_vulnerability_regardless_of_severity(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [
            _vulnerability(SeverityLevel.CRITICAL, title="Crit finding"),
            _vulnerability(SeverityLevel.MEDIUM, title="Medium finding"),
            _vulnerability(SeverityLevel.INFORMATIONAL, title="Info finding"),
        ]
        notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        _, kwargs = mock_post.call_args
        message = kwargs["data"].decode("utf-8")
        assert "Crit finding" in message
        assert "Medium finding" in message
        assert "Info finding" in message

    def test_returns_none_on_http_failure(self, mocker):
        _mock_response(mocker, status_code=500)
        vulns = [_vulnerability(SeverityLevel.LOW)]
        result = notify_all_findings("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns))
        assert result is None


class TestNotifyReport:
    def test_empty_topic_returns_empty_list(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        result = notify_report("https://ntfy.sh", "", _report(vulnerabilities=vulns))
        assert result == []
        mock_post.assert_not_called()

    def test_always_mode_fires_both_when_severe_findings_exist(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        result = notify_report("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns), notify_mode="always")
        assert len(result) == 2
        assert mock_post.call_count == 2

    def test_always_mode_fires_only_summary_when_no_severe_findings(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW)]
        result = notify_report("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns), notify_mode="always")
        assert len(result) == 1
        assert mock_post.call_count == 1

    def test_critical_high_only_mode_skips_summary_when_nothing_severe(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW)]
        result = notify_report("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns), notify_mode="critical_high_only")
        assert result == []
        mock_post.assert_not_called()

    def test_critical_high_only_mode_still_fires_alert_when_applicable(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.CRITICAL)]
        result = notify_report("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns), notify_mode="critical_high_only")
        assert len(result) == 1
        assert mock_post.call_count == 1
        _, kwargs = mock_post.call_args
        assert kwargs["headers"]["Priority"] == "urgent"

    def test_all_mode_fires_summary_and_all_findings_even_when_only_low_severity(self, mocker):
        mock_post, _ = _mock_response(mocker)
        vulns = [_vulnerability(SeverityLevel.LOW, title="Low finding")]
        result = notify_report("https://ntfy.sh", "my-topic", _report(vulnerabilities=vulns), notify_mode="all")
        assert len(result) == 2
        assert mock_post.call_count == 2
        # Second call is the all-findings alert; must include the low-severity finding.
        _, kwargs = mock_post.call_args_list[1]
        assert "Low finding" in kwargs["data"].decode("utf-8")

    def test_all_mode_skips_findings_alert_when_no_vulnerabilities(self, mocker):
        mock_post, _ = _mock_response(mocker)
        result = notify_report("https://ntfy.sh", "my-topic", _report(vulnerabilities=[]), notify_mode="all")
        assert len(result) == 1
        assert mock_post.call_count == 1
