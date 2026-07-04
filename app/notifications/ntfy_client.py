"""ntfy.sh notification client (PROMPT_MASTER_ARCHGUARD.md Fase 7).

Two layers:
    - `publish()` -- thin wrapper around a single ntfy.sh HTTP POST (Tarefa
      7.1). Mirrors the master prompt's reference implementation closely and
      does not swallow errors: it returns whatever `requests.post` returns
      and lets the caller decide how to handle non-2xx responses.
    - `notify_analysis_complete()` / `notify_critical_alert()` / `notify_report()`
      -- the trigger rules from Tarefa 7.2, composing message/title/priority/
      tags from a StrideReport. These NEVER raise: a notification failure
      (empty topic, unreachable server, invalid credentials, ...) must never
      abort or block the STRIDE pipeline, so exceptions are caught and
      logged, and `None`/`[]` is returned instead.
"""
from __future__ import annotations

import requests
from loguru import logger

from ..core.schemas import SeverityLevel, StrideReport, severity_weight

DEFAULT_TIMEOUT = 10


def publish(
    base_url: str,
    topic: str,
    message: str,
    title: str | None = None,
    priority: str = "default",
    tags: list[str] | None = None,
    markdown: bool = False,
) -> requests.Response:
    """POST a single notification to an ntfy.sh-compatible server.

    Raises whatever `requests.post` raises (e.g. connection errors) and does
    NOT check the HTTP status code -- callers that must never propagate
    failures should go through `notify_analysis_complete`/`notify_critical_alert`/
    `notify_report` instead, which wrap this in a best-effort try/except.
    """
    headers: dict[str, str] = {}
    if title:
        headers["Title"] = title
    if priority:
        headers["Priority"] = priority
    if tags:
        headers["Tags"] = ",".join(tags)
    if markdown:
        headers["Markdown"] = "yes"

    url = f"{base_url.rstrip('/')}/{topic}"
    return requests.post(url, data=message.encode("utf-8"), headers=headers, timeout=DEFAULT_TIMEOUT)


def _safe_publish(base_url: str, topic: str, **kwargs) -> requests.Response | None:
    """Best-effort publish: logs and swallows any exception/HTTP error instead
    of raising, so a broken ntfy config can never break the STRIDE pipeline."""
    try:
        response = publish(base_url, topic, **kwargs)
        response.raise_for_status()
        return response
    except Exception as exc:  # noqa: BLE001 - deliberately broad: notifications must never crash the pipeline
        logger.warning(f"ntfy: failed to publish notification to topic '{topic}': {exc}")
        return None


def notify_analysis_complete(
    base_url: str, topic: str | None, report: StrideReport
) -> requests.Response | None:
    """Rule 1 (Tarefa 7.2): always notify a short summary when an analysis
    finishes -- risk score + threat/component counts. Silently skipped
    (returns None, no HTTP call made) if `topic` is empty/None."""
    if not topic:
        return None

    message = (
        f"Pontuação de risco: {report.overall_risk_score:.1f}/10 ({report.risk_band.upper()})\n"
        f"Ameaças encontradas: {len(report.vulnerabilities)}\n"
        f"Componentes analisados: {len(report.components)}"
    )
    return _safe_publish(
        base_url,
        topic,
        message=message,
        title="ArchGuard-AI: Análise concluída",
        priority="default",
        tags=["shield"],
    )


def notify_critical_alert(
    base_url: str, topic: str | None, report: StrideReport
) -> requests.Response | None:
    """Rule 2 (Tarefa 7.2): if Critical or High findings exist, fire an extra
    alert listing them -- priority "urgent" if any Critical, else "high".
    No-op (returns None) if there are no Critical/High findings, or if
    `topic` is empty/None."""
    if not topic:
        return None

    severe = [
        v
        for v in report.vulnerabilities
        if severity_weight(v.severity) >= severity_weight(SeverityLevel.HIGH)
    ]
    if not severe:
        return None

    has_critical = any(v.severity == SeverityLevel.CRITICAL for v in severe)
    priority = "urgent" if has_critical else "high"
    title = (
        "ArchGuard-AI: Alerta de ameaça crítica"
        if has_critical
        else "ArchGuard-AI: Alerta de ameaça de alta severidade"
    )
    # Prefer the report's own critical_findings (already ranked/labelled by
    # schemas.StrideReport._derive_consistency_fields); fall back to deriving
    # the same "[SEVERITY] title" format directly in case it was cleared.
    findings = report.critical_findings or [
        f"[{v.severity.value.upper()}] {v.title}" for v in severe
    ]
    message = "\n".join(findings)

    return _safe_publish(
        base_url,
        topic,
        message=message,
        title=title,
        priority=priority,
        tags=["warning", "rotating_light"],
    )


def notify_all_findings(
    base_url: str, topic: str | None, report: StrideReport
) -> requests.Response | None:
    """Rule 3 ("notificar tudo"): fires an extra alert listing EVERY
    vulnerability found, regardless of severity (Critical down to
    Informational) -- unlike `notify_critical_alert`, which only fires for
    Critical/High findings. Priority scales with the single most severe
    finding present (urgent for Critical, high for High, default otherwise).
    No-op (returns None) if there are no vulnerabilities at all, or if
    `topic` is empty/None."""
    if not topic:
        return None

    if not report.vulnerabilities:
        return None

    most_severe = max(report.vulnerabilities, key=lambda v: severity_weight(v.severity))
    if most_severe.severity == SeverityLevel.CRITICAL:
        priority = "urgent"
    elif most_severe.severity == SeverityLevel.HIGH:
        priority = "high"
    else:
        priority = "default"

    findings = [f"[{v.severity.value.upper()}] {v.title}" for v in report.vulnerabilities]
    message = "\n".join(findings)

    return _safe_publish(
        base_url,
        topic,
        message=message,
        title="ArchGuard-AI: Todas as ameaças encontradas",
        priority=priority,
        tags=["mag", "memo"],
    )


def notify_report(
    base_url: str,
    topic: str | None,
    report: StrideReport,
    notify_mode: str = "always",
) -> list[requests.Response]:
    """High-level entrypoint wiring the trigger rules together. Meant to be
    called once per completed pipeline run (from the UI, after
    `stride_engine.run_pipeline` returns).

    notify_mode:
        "always"              -- Rule 1 always fires, plus Rule 2 if Critical/High exist (default).
        "all"                 -- Rule 1 always fires, plus Rule 3: an alert listing EVERY
                                  vulnerability found regardless of severity (if any exist).
        "critical_high_only"  -- Rule 1 is skipped; only Rule 2 fires (and only if Critical/High exist).

    Returns the list of successful `requests.Response` objects -- failures
    are already logged and excluded, never raised.
    """
    responses: list[requests.Response] = []

    if notify_mode != "critical_high_only":
        resp = notify_analysis_complete(base_url, topic, report)
        if resp is not None:
            responses.append(resp)

    if notify_mode == "all":
        resp = notify_all_findings(base_url, topic, report)
        if resp is not None:
            responses.append(resp)
    else:
        resp = notify_critical_alert(base_url, topic, report)
        if resp is not None:
            responses.append(resp)

    return responses


__all__ = [
    "publish",
    "notify_analysis_complete",
    "notify_critical_alert",
    "notify_all_findings",
    "notify_report",
]
