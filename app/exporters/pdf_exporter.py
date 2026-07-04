"""PDF exporter: renders a StrideReport into a formatted PDF via reportlab.platypus.

Layout (per PROMPT_MASTER_ARCHGUARD.md Fase 6, Tarefa 6.3):
    1. Cover page: title + risk score colored by band (green/yellow/orange/red).
    2. Architecture components table.
    3. Vulnerabilities, grouped by severity (most severe first): a compact
       summary table per band followed by a detailed write-up per finding.
    4. Prioritized action plan section.
"""
from __future__ import annotations

import io

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..core.schemas import SeverityLevel, StrideReport, risk_band

# risk_band() -> "critical"|"high"|"medium"|"low"
_RISK_BAND_HEX = {
    "critical": "#d32f2f",  # red
    "high": "#f57c00",  # orange
    "medium": "#fbc02d",  # yellow
    "low": "#388e3c",  # green
}

_SEVERITY_HEX = {
    SeverityLevel.CRITICAL.value: "#d32f2f",
    SeverityLevel.HIGH.value: "#f57c00",
    SeverityLevel.MEDIUM.value: "#fbc02d",
    SeverityLevel.LOW.value: "#388e3c",
    SeverityLevel.INFORMATIONAL.value: "#1976d2",
}

# Rendering order: most severe first.
_SEVERITY_ORDER = [
    SeverityLevel.CRITICAL,
    SeverityLevel.HIGH,
    SeverityLevel.MEDIUM,
    SeverityLevel.LOW,
    SeverityLevel.INFORMATIONAL,
]

_HEADER_BG = colors.HexColor("#1a1a2e")
_ALT_ROW_BG = colors.HexColor("#f2f2f7")
_GRID_COLOR = colors.HexColor("#cccccc")


def _escape(text: str) -> str:
    """Escape free text for safe embedding inside a reportlab Paragraph, which
    parses a mini-XML markup subset (so raw '&'/'<'/'>' from LLM output would
    otherwise break rendering or silently swallow content)."""
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _build_styles():
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="CoverTitle", fontSize=26, leading=30, alignment=TA_CENTER, textColor=_HEADER_BG, spaceAfter=6))
    styles.add(ParagraphStyle(name="CoverSubtitle", fontSize=14, leading=18, alignment=TA_CENTER, textColor=colors.HexColor("#555555"), spaceAfter=24))
    styles.add(ParagraphStyle(name="RiskScoreBig", fontSize=48, leading=54, alignment=TA_CENTER, spaceAfter=4))
    styles.add(ParagraphStyle(name="RiskBandLabel", fontSize=16, leading=20, alignment=TA_CENTER, spaceAfter=20))
    styles.add(ParagraphStyle(name="MetaLine", fontSize=10, leading=14, alignment=TA_CENTER, textColor=colors.HexColor("#555555")))
    styles.add(ParagraphStyle(name="SectionHeading", fontSize=16, leading=20, spaceBefore=18, spaceAfter=10, textColor=_HEADER_BG))
    styles.add(ParagraphStyle(name="SubHeading", fontSize=12, leading=16, spaceBefore=12, spaceAfter=6))
    styles.add(ParagraphStyle(name="FindingTitle", fontSize=11, leading=14, spaceBefore=10, spaceAfter=2, fontName="Helvetica-Bold"))
    styles.add(ParagraphStyle(name="FindingBody", fontSize=9, leading=12, spaceAfter=2))
    styles.add(ParagraphStyle(name="CellText", fontSize=8, leading=10))
    return styles


def _table_style() -> TableStyle:
    return TableStyle(
        [
            ("BACKGROUND", (0, 0), (-1, 0), _HEADER_BG),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, 0), 9),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, _ALT_ROW_BG]),
            ("GRID", (0, 0), (-1, -1), 0.5, _GRID_COLOR),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )


def _cover_page(report: StrideReport, styles) -> list:
    band = risk_band(report.overall_risk_score)
    band_hex = _RISK_BAND_HEX.get(band, "#555555")

    return [
        Spacer(1, 4 * cm),
        Paragraph("ArchGuard-AI", styles["CoverTitle"]),
        Paragraph("STRIDE Threat Model Report", styles["CoverSubtitle"]),
        Paragraph(f'<font color="{band_hex}">{report.overall_risk_score:.1f} / 10</font>', styles["RiskScoreBig"]),
        Paragraph(f'<font color="{band_hex}">Overall Risk: {band.upper()}</font>', styles["RiskBandLabel"]),
        Paragraph(f"Analysis ID: {_escape(report.analysis_id)}", styles["MetaLine"]),
        Paragraph(f"Generated at: {report.generated_at.isoformat()}", styles["MetaLine"]),
        Paragraph(f"LLM Provider: {_escape(report.llm_provider_used) or 'n/a'}", styles["MetaLine"]),
        Paragraph(f"Detection confidence (avg): {report.detection_confidence_avg * 100:.0f}%", styles["MetaLine"]),
        Spacer(1, 1.2 * cm),
        Paragraph("Executive Summary", styles["SectionHeading"]),
        Paragraph(_escape(report.executive_summary) or "-", styles["Normal"]),
        PageBreak(),
    ]


def _components_section(report: StrideReport, styles) -> list:
    elements: list = [Paragraph(f"Architecture Components ({len(report.components)})", styles["SectionHeading"])]
    if not report.components:
        elements.append(Paragraph("No components were detected.", styles["Normal"]))
        return elements

    rows = [["Name", "Type", "Trust Level", "Source", "Confidence"]]
    for c in report.components:
        rows.append(
            [
                Paragraph(_escape(c.name), styles["CellText"]),
                Paragraph(_escape(c.type.value), styles["CellText"]),
                Paragraph(_escape(c.trust_level), styles["CellText"]),
                Paragraph(_escape(c.source.value), styles["CellText"]),
                Paragraph(f"{c.confidence * 100:.0f}%", styles["CellText"]),
            ]
        )

    table = Table(rows, colWidths=[4 * cm, 2.5 * cm, 3 * cm, 2.5 * cm, 2.5 * cm], repeatRows=1)
    table.setStyle(_table_style())
    elements.append(table)
    return elements


def _vulnerability_detail(vuln, component_names: dict[str, str], styles) -> list:
    comp_name = component_names.get(vuln.affected_component_id, vuln.affected_component_id)
    elements = [
        Paragraph(f"[{_escape(vuln.category.value)}] {_escape(vuln.title)}", styles["FindingTitle"]),
        Paragraph(f"<b>Affected:</b> {_escape(comp_name)}", styles["FindingBody"]),
        Paragraph(f"<b>Description:</b> {_escape(vuln.description)}", styles["FindingBody"]),
        Paragraph(f"<b>Attack vector:</b> {_escape(vuln.attack_vector)}", styles["FindingBody"]),
        Paragraph(f"<b>Impact:</b> {_escape(vuln.impact)}", styles["FindingBody"]),
        Paragraph(
            f"<b>Countermeasures:</b> {'; '.join(_escape(cm) for cm in vuln.countermeasures)}", styles["FindingBody"]
        ),
    ]
    if vuln.cve_references:
        elements.append(Paragraph(f"<b>CVE:</b> {_escape(', '.join(vuln.cve_references))}", styles["FindingBody"]))
    if vuln.cwe_references:
        elements.append(Paragraph(f"<b>CWE:</b> {_escape(', '.join(vuln.cwe_references))}", styles["FindingBody"]))
    elements.append(Spacer(1, 0.15 * cm))
    return elements


def _vulnerabilities_section(report: StrideReport, styles) -> list:
    elements: list = [Paragraph(f"Vulnerabilities ({len(report.vulnerabilities)})", styles["SectionHeading"])]
    if not report.vulnerabilities:
        elements.append(Paragraph("No vulnerabilities were identified.", styles["Normal"]))
        return elements

    component_names = {c.id: c.name for c in report.components}
    by_severity: dict[str, list] = {sev.value: [] for sev in _SEVERITY_ORDER}
    for vuln in report.vulnerabilities:
        by_severity.setdefault(vuln.severity.value, []).append(vuln)

    for severity in _SEVERITY_ORDER:
        vulns = by_severity.get(severity.value, [])
        if not vulns:
            continue

        sev_hex = _SEVERITY_HEX.get(severity.value, "#333333")
        elements.append(Paragraph(f'<font color="{sev_hex}">{severity.value.upper()} ({len(vulns)})</font>', styles["SubHeading"]))

        rows = [["Category", "Title", "Affected Component", "Priority"]]
        for vuln in vulns:
            comp_name = component_names.get(vuln.affected_component_id, vuln.affected_component_id)
            rows.append(
                [
                    Paragraph(_escape(vuln.category.value), styles["CellText"]),
                    Paragraph(_escape(vuln.title), styles["CellText"]),
                    Paragraph(_escape(comp_name), styles["CellText"]),
                    Paragraph(f"{vuln.implementation_priority}/5", styles["CellText"]),
                ]
            )
        table = Table(rows, colWidths=[3.5 * cm, 5 * cm, 4 * cm, 2 * cm], repeatRows=1)
        table.setStyle(_table_style())
        elements.append(table)
        elements.append(Spacer(1, 0.3 * cm))

        for vuln in vulns:
            elements.extend(_vulnerability_detail(vuln, component_names, styles))

    return elements


def _priority_actions_section(report: StrideReport, styles) -> list:
    elements: list = [Paragraph("Priority Action Plan", styles["SectionHeading"])]
    if not report.priority_actions:
        elements.append(Paragraph("No priority actions were provided.", styles["Normal"]))
        return elements
    for i, action in enumerate(report.priority_actions, start=1):
        elements.append(Paragraph(f"{i}. {_escape(action)}", styles["Normal"]))
    return elements


def export_pdf(report: StrideReport) -> bytes:
    """Render a StrideReport into a formatted PDF document, returned as bytes."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        title="ArchGuard-AI STRIDE Report",
    )
    styles = _build_styles()

    elements: list = []
    elements.extend(_cover_page(report, styles))
    elements.extend(_components_section(report, styles))
    elements.append(Spacer(1, 0.5 * cm))
    elements.extend(_vulnerabilities_section(report, styles))
    elements.append(Spacer(1, 0.5 * cm))
    elements.extend(_priority_actions_section(report, styles))

    doc.build(elements)
    return buffer.getvalue()


__all__ = ["export_pdf"]
