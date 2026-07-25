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
from reportlab.platypus import (
    Image,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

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


def _prepare_diagram_raster(diagram_bytes: bytes, content_type: str | None) -> bytes | None:
    """Normalize diagram bytes to PNG raster for reportlab Image."""
    if not diagram_bytes:
        return None
    mime = (content_type or "").lower()
    if mime == "image/svg+xml" or diagram_bytes[:5].lstrip().startswith(b"<"):
        try:
            import cairosvg

            return cairosvg.svg2png(bytestring=diagram_bytes)
        except Exception:  # noqa: BLE001
            return None
    if mime in ("image/png", "image/jpeg", "image/jpg", "") or diagram_bytes[:8] == b"\x89PNG\r\n\x1a\n":
        return diagram_bytes
    if mime == "image/jpeg" or diagram_bytes[:2] == b"\xff\xd8":
        return diagram_bytes
    return None


def _diagram_section(
    diagram_bytes: bytes | None,
    diagram_content_type: str | None,
    styles,
) -> list:
    elements: list = [Paragraph("Diagrama Analisado", styles["SectionHeading"])]
    raster = _prepare_diagram_raster(diagram_bytes or b"", diagram_content_type)
    if not raster:
        elements.append(
            Paragraph(
                "Diagrama não disponível para incorporação neste PDF.",
                styles["Normal"],
            )
        )
        return elements

    try:
        img = Image(io.BytesIO(raster))
        max_width = 16 * cm
        if img.drawWidth > max_width:
            scale = max_width / img.drawWidth
            img.drawWidth *= scale
            img.drawHeight *= scale
        elements.append(img)
    except Exception:  # noqa: BLE001
        elements.append(Paragraph("Não foi possível renderizar o diagrama.", styles["Normal"]))
    elements.append(Spacer(1, 0.4 * cm))
    return elements


def _cover_page(report: StrideReport, styles) -> list:
    band = risk_band(report.overall_risk_score)
    band_hex = _RISK_BAND_HEX.get(band, "#555555")

    items = [
        Spacer(1, 4 * cm),
        Paragraph("ArchGuard-AI", styles["CoverTitle"]),
        Paragraph("Relatório de Modelagem de Ameaças STRIDE", styles["CoverSubtitle"]),
        Paragraph(f'<font color="{band_hex}">{report.overall_risk_score:.1f} / 10</font>', styles["RiskScoreBig"]),
        Paragraph(f'<font color="{band_hex}">Risco Geral: {band.upper()}</font>', styles["RiskBandLabel"]),
        Paragraph(f"ID da Análise: {_escape(report.analysis_id)}", styles["MetaLine"]),
        Paragraph(f"Gerado em: {report.generated_at.isoformat()}", styles["MetaLine"]),
        Paragraph(f"Provedor LLM: {_escape(report.llm_provider_used) or 'n/a'}", styles["MetaLine"]),
        Paragraph(f"Confiança média de detecção: {report.detection_confidence_avg * 100:.0f}%", styles["MetaLine"]),
        Spacer(1, 1.2 * cm),
        Paragraph("Resumo Executivo", styles["SectionHeading"]),
        Paragraph(_escape(report.executive_summary) or "-", styles["Normal"]),
        PageBreak(),
    ]
    return items


def _components_section(report: StrideReport, styles) -> list:
    elements: list = [Paragraph(f"Componentes da Arquitetura ({len(report.components)})", styles["SectionHeading"])]
    if not report.components:
        elements.append(Paragraph("Nenhum componente foi detectado.", styles["Normal"]))
        return elements

    rows = [["Nome", "Tipo", "Nível de Confiança", "Origem", "Confiança"]]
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
        Paragraph(f"<b>Afetado:</b> {_escape(comp_name)}", styles["FindingBody"]),
        Paragraph(f"<b>Descrição:</b> {_escape(vuln.description)}", styles["FindingBody"]),
        Paragraph(f"<b>Vetor de ataque:</b> {_escape(vuln.attack_vector)}", styles["FindingBody"]),
        Paragraph(f"<b>Impacto:</b> {_escape(vuln.impact)}", styles["FindingBody"]),
        Paragraph(
            f"<b>Contramedidas:</b> {'; '.join(_escape(cm) for cm in vuln.countermeasures)}", styles["FindingBody"]
        ),
    ]
    if vuln.improvement_cost_estimate_by_provider:
        provider_costs = []
        for provider in ("AWS", "Azure", "GCP"):
            value = vuln.improvement_cost_estimate_by_provider.get(provider)
            if value:
                provider_costs.append(f"{provider}: {_escape(value)}")
        if provider_costs:
            elements.append(
                Paragraph(
                    f"<b>Estimativa de custo da melhoria por provedor:</b> {' | '.join(provider_costs)}",
                    styles["FindingBody"],
                )
            )
    elif vuln.improvement_cost_estimate:
        elements.append(
            Paragraph(
                f"<b>Estimativa de custo da melhoria:</b> {_escape(vuln.improvement_cost_estimate)}",
                styles["FindingBody"],
            )
        )
    if vuln.cve_references:
        elements.append(Paragraph(f"<b>CVE:</b> {_escape(', '.join(vuln.cve_references))}", styles["FindingBody"]))
    if vuln.cwe_references:
        elements.append(Paragraph(f"<b>CWE:</b> {_escape(', '.join(vuln.cwe_references))}", styles["FindingBody"]))
    elements.append(Spacer(1, 0.15 * cm))
    return elements


def _vulnerabilities_section(report: StrideReport, styles) -> list:
    elements: list = [Paragraph(f"Vulnerabilidades ({len(report.vulnerabilities)})", styles["SectionHeading"])]
    if not report.vulnerabilities:
        elements.append(Paragraph("Nenhuma vulnerabilidade foi identificada.", styles["Normal"]))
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

        rows = [["Categoria", "Título", "Componente Afetado", "Prioridade"]]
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
    elements: list = [Paragraph("Plano de Ação Priorizado", styles["SectionHeading"])]
    if not report.priority_actions:
        elements.append(Paragraph("Nenhuma ação prioritária foi fornecida.", styles["Normal"]))
        return elements
    for i, action in enumerate(report.priority_actions, start=1):
        elements.append(Paragraph(f"{i}. {_escape(action)}", styles["Normal"]))
    return elements


def _cost_estimation_section(report: StrideReport, styles) -> list:
    has_cost = bool(report.improvement_cost_total_estimate_by_provider or report.improvement_cost_total_estimate)
    if not has_cost:
        return []

    elements: list = [
        Paragraph(
            "Custo estimado de melhoria da arquitetura a partir das vulnerabilidades identificadas",
            styles["SectionHeading"],
        ),
        Paragraph(
            "As faixas abaixo consolidam o esforço mensal estimado para tratar as vulnerabilidades "
            "identificadas, com três opções por provedor de nuvem para apoiar decisões de "
            "priorização e orçamento.",
            styles["Normal"],
        ),
    ]

    provider_map = report.improvement_cost_total_estimate_by_provider or {}
    if provider_map:
        for provider in ("AWS", "Azure", "GCP"):
            value = provider_map.get(provider)
            if value:
                elements.append(Paragraph(f"<b>{provider}:</b> {_escape(value)}", styles["Normal"]))
    elif report.improvement_cost_total_estimate:
        elements.append(Paragraph(_escape(report.improvement_cost_total_estimate), styles["Normal"]))
    return elements


def _report_elements(
    report: StrideReport,
    styles,
    *,
    diagram_bytes: bytes | None = None,
    diagram_content_type: str | None = None,
) -> list:
    elements: list = []
    elements.extend(_cover_page(report, styles))
    elements.extend(_diagram_section(diagram_bytes, diagram_content_type, styles))
    elements.extend(_components_section(report, styles))
    elements.append(Spacer(1, 0.5 * cm))
    elements.extend(_vulnerabilities_section(report, styles))
    elements.append(Spacer(1, 0.5 * cm))
    elements.extend(_cost_estimation_section(report, styles))
    elements.append(Spacer(1, 0.5 * cm))
    elements.extend(_priority_actions_section(report, styles))
    return elements


def _build_pdf_document(title: str) -> tuple[io.BytesIO, SimpleDocTemplate]:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        topMargin=2 * cm,
        bottomMargin=2 * cm,
        leftMargin=2 * cm,
        rightMargin=2 * cm,
        title=title,
    )
    return buffer, doc


def export_pdf(
    report: StrideReport,
    *,
    diagram_bytes: bytes | None = None,
    diagram_content_type: str | None = None,
) -> bytes:
    """Render a StrideReport into a formatted PDF document, returned as bytes."""
    buffer, doc = _build_pdf_document("ArchGuard-AI STRIDE Report")
    styles = _build_styles()
    doc.build(
        _report_elements(
            report,
            styles,
            diagram_bytes=diagram_bytes,
            diagram_content_type=diagram_content_type,
        )
    )
    return buffer.getvalue()


def export_pdf_combined(
    items: list[tuple[StrideReport, bytes | None, str | None]],
) -> bytes:
    """Render multiple STRIDE reports into a single PDF (one report after another)."""
    if not items:
        return b""
    buffer, doc = _build_pdf_document("ArchGuard-AI STRIDE Reports")
    styles = _build_styles()
    elements: list = []
    for report, diagram_bytes, diagram_content_type in items:
        elements.extend(
            _report_elements(
                report,
                styles,
                diagram_bytes=diagram_bytes,
                diagram_content_type=diagram_content_type,
            )
        )
    doc.build(elements)
    return buffer.getvalue()


__all__ = ["export_pdf", "export_pdf_combined"]
