"""Markdown exporter: renders a StrideReport into a human-readable .md report.

Uses a Jinja2 template (`templates/report.md.j2`, loaded relative to this
module's own file location so it works regardless of the process's current
working directory -- important since this runs under Streamlit, pytest and
Docker with different CWDs).
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from ..core.schemas import SeverityLevel, StrideReport, risk_band

_TEMPLATES_DIR = Path(__file__).parent / "templates"

# Rendering order: most severe first, so the report reads worst-to-least-bad.
_SEVERITY_ORDER = [
    SeverityLevel.CRITICAL.value,
    SeverityLevel.HIGH.value,
    SeverityLevel.MEDIUM.value,
    SeverityLevel.LOW.value,
    SeverityLevel.INFORMATIONAL.value,
]

_env = Environment(
    loader=FileSystemLoader(str(_TEMPLATES_DIR)),
    autoescape=False,  # output is Markdown, not HTML -- escaping would corrupt it
    trim_blocks=True,
    lstrip_blocks=True,
)


def render_markdown(report: StrideReport) -> str:
    """Render a StrideReport into a Markdown-formatted string."""
    # model_dump(mode="json") gives plain dicts/strings (enums -> their .value,
    # datetimes -> ISO strings), which keeps the Jinja2 template simple.
    data = report.model_dump(mode="json")

    vulns_by_severity: dict[str, list[dict]] = {sev: [] for sev in _SEVERITY_ORDER}
    for vuln in data["vulnerabilities"]:
        vulns_by_severity.setdefault(vuln["severity"], []).append(vuln)

    component_names = {c["id"]: c["name"] for c in data["components"]}

    template = _env.get_template("report.md.j2")
    return template.render(
        report=data,
        risk_band=risk_band(report.overall_risk_score),
        severity_order=_SEVERITY_ORDER,
        vulns_by_severity=vulns_by_severity,
        component_names=component_names,
    )


def export_markdown(report: StrideReport) -> bytes:
    """Render a StrideReport to Markdown and encode as UTF-8 bytes."""
    return render_markdown(report).encode("utf-8")


__all__ = ["render_markdown", "export_markdown"]
