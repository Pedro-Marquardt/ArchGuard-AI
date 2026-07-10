"""Unit tests for app.core.mermaid_generator.

Pure function, no mocks needed -- exercises node shapes, trust-boundary
subgraphs, explicit vs. derived edges, and defensive handling of malformed
input (dangling references, self-loops, duplicate edges, special characters).
"""
from __future__ import annotations

from app.core.mermaid_generator import generate_mermaid_dfd
from app.core.schemas import ArchitectureComponent, ComponentType, TrustBoundary


def _component(comp_id: str, name: str, comp_type: ComponentType, connected_to=None) -> ArchitectureComponent:
    return ArchitectureComponent(id=comp_id, name=name, type=comp_type, connected_to=connected_to or [])


class TestEmptyAndBasicRendering:
    def test_empty_components_returns_placeholder(self):
        result = generate_mermaid_dfd([])
        assert result == 'graph LR\n    empty["Nenhum componente detectado"]'

    def test_single_component_no_edges(self):
        comp = _component("comp-1", "Web App", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([comp])
        assert result.startswith("graph LR")
        assert 'n_comp_1["Web App"]' in result

    def test_output_always_starts_with_graph_lr(self):
        comp = _component("comp-1", "X", ComponentType.ACTOR)
        assert generate_mermaid_dfd([comp]).startswith("graph LR")


class TestNodeShapesByType:
    def test_actor_uses_stadium_shape(self):
        comp = _component("comp-1", "User", ComponentType.ACTOR)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1(["User"])' in result

    def test_gateway_uses_hexagon_shape(self):
        comp = _component("comp-1", "API GW", ComponentType.GATEWAY)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1{{"API GW"}}' in result

    def test_compute_uses_rectangle_shape(self):
        comp = _component("comp-1", "App Server", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1["App Server"]' in result

    def test_database_uses_cylinder_shape(self):
        comp = _component("comp-1", "Postgres", ComponentType.DATABASE)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1[("Postgres")]' in result

    def test_storage_uses_cylinder_shape(self):
        comp = _component("comp-1", "S3 Bucket", ComponentType.STORAGE)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1[("S3 Bucket")]' in result

    def test_message_bus_uses_parallelogram_shape(self):
        comp = _component("comp-1", "Kafka", ComponentType.MESSAGE_BUS)
        result = generate_mermaid_dfd([comp])
        assert "n_comp_1[/Kafka/]" in result

    def test_unknown_uses_rectangle_shape(self):
        comp = _component("comp-1", "Mystery", ComponentType.UNKNOWN)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1["Mystery"]' in result


class TestDerivedEdgesFromConnectedTo:
    def test_edge_derived_from_connected_to_by_id(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE, connected_to=["comp-2"])
        b = _component("comp-2", "B", ComponentType.DATABASE)
        result = generate_mermaid_dfd([a, b])
        assert "n_comp_1 --> n_comp_2" in result

    def test_edge_derived_from_connected_to_by_name(self):
        a = _component("comp-1", "Frontend", ComponentType.COMPUTE, connected_to=["Backend"])
        b = _component("comp-2", "Backend", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([a, b])
        assert "n_comp_1 --> n_comp_2" in result

    def test_self_loop_is_skipped(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE, connected_to=["comp-1"])
        result = generate_mermaid_dfd([a])
        assert "-->" not in result

    def test_dangling_reference_is_skipped_silently(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE, connected_to=["comp-does-not-exist"])
        result = generate_mermaid_dfd([a])
        assert "-->" not in result

    def test_duplicate_edges_rendered_once(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE, connected_to=["comp-2", "comp-2"])
        b = _component("comp-2", "B", ComponentType.DATABASE)
        result = generate_mermaid_dfd([a, b])
        assert result.count("n_comp_1 --> n_comp_2") == 1


class TestExplicitFlows:
    def test_explicit_flows_override_connected_to(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE, connected_to=["comp-2"])
        b = _component("comp-2", "B", ComponentType.DATABASE)
        # explicit flows say the opposite direction and connected_to must be ignored
        result = generate_mermaid_dfd([a, b], flows=[("comp-2", "comp-1")])
        assert "n_comp_2 --> n_comp_1" in result
        assert "n_comp_1 --> n_comp_2" not in result

    def test_tuple_flow_with_label(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE)
        b = _component("comp-2", "B", ComponentType.DATABASE)
        result = generate_mermaid_dfd([a, b], flows=[("comp-1", "comp-2", "reads/writes")])
        assert 'n_comp_1 -->|"reads/writes"| n_comp_2' in result

    def test_dict_flow_with_from_id_to_id_label(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE)
        b = _component("comp-2", "B", ComponentType.DATABASE)
        flow = {"from_id": "comp-1", "to_id": "comp-2", "label": "publishes to"}
        result = generate_mermaid_dfd([a, b], flows=[flow])
        assert 'n_comp_1 -->|"publishes to"| n_comp_2' in result

    def test_dict_flow_with_alternate_from_to_keys(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE)
        b = _component("comp-2", "B", ComponentType.DATABASE)
        flow = {"from": "comp-1", "to": "comp-2"}
        result = generate_mermaid_dfd([a, b], flows=[flow])
        assert "n_comp_1 --> n_comp_2" in result

    def test_flow_with_dangling_reference_skipped(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([a], flows=[("comp-1", "comp-ghost")])
        assert "-->" not in result

    def test_empty_flows_list_falls_back_to_connected_to(self):
        # An empty list is treated the same as omitted (None): the LLM may
        # return "data_flows": [] rather than omitting the key entirely, and
        # degrading to connected_to-derived edges is the desired resilience
        # behavior (never silently lose all edges over a technicality).
        a = _component("comp-1", "A", ComponentType.COMPUTE, connected_to=["comp-2"])
        b = _component("comp-2", "B", ComponentType.DATABASE)
        result = generate_mermaid_dfd([a, b], flows=[])
        assert "n_comp_1 --> n_comp_2" in result


class TestTrustBoundaries:
    def test_boundary_wraps_member_components(self):
        a = _component("comp-1", "User", ComponentType.ACTOR)
        b = _component("comp-2", "App", ComponentType.COMPUTE)
        boundary = TrustBoundary(id="tb-1", name="Internet", boundary_type="internet", components_inside=["comp-1"])
        result = generate_mermaid_dfd([a, b], trust_boundaries=[boundary])
        assert 'subgraph n_tb_1 ["Internet"]' in result
        # component inside the boundary is indented within the subgraph block
        lines = result.split("\n")
        subgraph_start = next(i for i, line in enumerate(lines) if "subgraph n_tb_1" in line)
        subgraph_end = next(i for i, line in enumerate(lines) if i > subgraph_start and line.strip() == "end")
        assert any("n_comp_1" in lines[i] for i in range(subgraph_start, subgraph_end))

    def test_component_not_in_any_boundary_renders_top_level(self):
        a = _component("comp-1", "User", ComponentType.ACTOR)
        b = _component("comp-2", "App", ComponentType.COMPUTE)
        boundary = TrustBoundary(id="tb-1", name="Internet", boundary_type="internet", components_inside=["comp-1"])
        result = generate_mermaid_dfd([a, b], trust_boundaries=[boundary])
        lines = result.split("\n")
        # comp-2's node line must NOT be indented (top-level, 4-space indent not 8-space)
        comp2_line = next(line for line in lines if "n_comp_2" in line and "[" in line)
        assert comp2_line.startswith("    n_comp_2")
        assert not comp2_line.startswith("        ")

    def test_boundary_with_no_valid_members_is_skipped(self):
        a = _component("comp-1", "User", ComponentType.ACTOR)
        boundary = TrustBoundary(id="tb-1", name="Ghost", boundary_type="internet", components_inside=["comp-ghost"])
        result = generate_mermaid_dfd([a], trust_boundaries=[boundary])
        assert "subgraph" not in result

    def test_no_boundaries_renders_all_components_top_level(self):
        a = _component("comp-1", "User", ComponentType.ACTOR)
        b = _component("comp-2", "App", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([a, b])
        assert "subgraph" not in result
        assert "n_comp_1" in result
        assert "n_comp_2" in result


class TestSanitizationAndEscaping:
    def test_node_id_with_special_characters_is_sanitized(self):
        comp = _component("comp:1@x!", "Weird Id", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([comp])
        assert 'n_comp_1_x_["Weird Id"]' in result

    def test_label_with_double_quotes_is_escaped(self):
        comp = _component("comp-1", 'The "Main" App', ComponentType.COMPUTE)
        result = generate_mermaid_dfd([comp])
        assert "\"Main\"" not in result  # original double-quotes must be gone
        assert "'Main'" in result

    def test_label_with_newline_is_flattened(self):
        comp = _component("comp-1", "Multi\nLine\nName", ComponentType.COMPUTE)
        result = generate_mermaid_dfd([comp])
        assert "Multi Line Name" in result

    def test_boundary_id_is_sanitized(self):
        a = _component("comp-1", "A", ComponentType.COMPUTE)
        boundary = TrustBoundary(id="tb:weird!", name="B", boundary_type="internet", components_inside=["comp-1"])
        result = generate_mermaid_dfd([a], trust_boundaries=[boundary])
        assert "subgraph n_tb_weird_ " in result


class TestDottedEdges:
    def test_explicit_dotted_flow_renders_with_dash_arrow(self):
        a = _component("comp-1", "App", ComponentType.COMPUTE)
        b = _component("comp-2", "SIEM", ComponentType.COMPUTE)
        flows = [{"from_id": "comp-1", "to_id": "comp-2", "label": "logs", "style": "dotted"}]
        result = generate_mermaid_dfd([a, b], flows=flows)
        assert 'n_comp_1 -.->|"logs"| n_comp_2' in result


class TestHardenedMermaidDfd:
    def test_category_fallback_inserts_kms_for_database_tampering(self):
        from app.core.schemas import StrideReport, StrideVulnerability, StrideCategory, SeverityLevel

        gw = _component("gw-1", "API GW", ComponentType.GATEWAY, connected_to=["db-1"])
        db = _component("db-1", "Postgres", ComponentType.DATABASE)
        vuln = StrideVulnerability(
            category=StrideCategory.TAMPERING,
            severity=SeverityLevel.MEDIUM,
            title="SQLi",
            description="Injection risk",
            affected_component_id="db-1",
            attack_vector="SQL injection",
            impact="Data leak",
            countermeasures=["Validate input", "Use prepared statements", "Least privilege DB user"],
            implementation_priority=2,
        )
        report = StrideReport(
            overall_risk_score=5.0,
            executive_summary="e",
            components=[gw, db],
            vulnerabilities=[vuln],
        )
        from app.core.mermaid_generator import generate_hardened_mermaid_dfd

        result = generate_hardened_mermaid_dfd(report)
        assert 'n_mit_kms_db_1["KMS / Criptografia"]' in result
        assert "classDef mitigation" in result
        assert "n_gw_1 --> n_db_1" in result

    def test_data_flows_used_when_connected_to_empty(self):
        from app.core.schemas import StrideReport, StrideVulnerability, StrideCategory, SeverityLevel

        actor = _component("actor-1", "User", ComponentType.ACTOR)
        gw = _component("gw-1", "API GW", ComponentType.GATEWAY)
        vuln = StrideVulnerability(
            category=StrideCategory.SPOOFING,
            severity=SeverityLevel.HIGH,
            title="Spoofing",
            description="d",
            affected_component_id="gw-1",
            attack_vector="av",
            impact="imp",
            countermeasures=["Contramedida genérica", "Outra genérica", "Terceira genérica"],
            implementation_priority=1,
        )
        report = StrideReport(
            overall_risk_score=7.0,
            executive_summary="e",
            components=[actor, gw],
            vulnerabilities=[vuln],
            data_flows=[{"from_id": "actor-1", "to_id": "gw-1", "label": "HTTPS"}],
        )
        from app.core.mermaid_generator import generate_hardened_mermaid_dfd

        result = generate_hardened_mermaid_dfd(report)
        assert 'n_mit_waf_gw_1{{"WAF"}}' in result
        assert "n_actor_1 --> n_mit_waf_gw_1" in result
        assert "n_mit_waf_gw_1 -->" in result and "n_gw_1" in result

    def test_waf_inserted_inline_before_gateway(self):
        from app.core.schemas import StrideReport, StrideVulnerability, StrideCategory, SeverityLevel

        actor = _component("actor-1", "User", ComponentType.ACTOR, connected_to=["gw-1"])
        gw = _component("gw-1", "API GW", ComponentType.GATEWAY)
        vuln = StrideVulnerability(
            category=StrideCategory.SPOOFING,
            severity=SeverityLevel.HIGH,
            title="Spoofing",
            description="d",
            affected_component_id="gw-1",
            attack_vector="av",
            impact="imp",
            countermeasures=["Deploy WAF in front of API", "Enable MFA", "Monitor with SIEM"],
            implementation_priority=1,
        )
        report = StrideReport(
            overall_risk_score=7.0,
            executive_summary="e",
            components=[actor, gw],
            vulnerabilities=[vuln],
        )
        from app.core.mermaid_generator import generate_hardened_mermaid_dfd

        result = generate_hardened_mermaid_dfd(report)
        assert 'n_mit_waf_gw_1{{"WAF"}}' in result
        assert "n_actor_1 --> n_mit_waf_gw_1" in result
        assert "n_mit_waf_gw_1 -->" in result and "n_gw_1" in result
        assert "Camada de Proteção" in result
        assert "classDef mitigation" in result
        assert "class n_mit_waf_gw_1" in result

    def test_kms_adjacent_to_database_with_dotted_edge(self):
        from app.core.schemas import StrideReport, StrideVulnerability, StrideCategory, SeverityLevel

        db = _component("db-1", "Postgres", ComponentType.DATABASE)
        vuln = StrideVulnerability(
            category=StrideCategory.INFORMATION_DISCLOSURE,
            severity=SeverityLevel.HIGH,
            title="Data at rest",
            description="d",
            affected_component_id="db-1",
            attack_vector="av",
            impact="imp",
            countermeasures=["Use KMS encryption at rest", "Rotate keys", "Restrict key access"],
            implementation_priority=1,
        )
        report = StrideReport(
            overall_risk_score=6.0,
            executive_summary="e",
            components=[db],
            vulnerabilities=[vuln],
        )
        from app.core.mermaid_generator import generate_hardened_mermaid_dfd

        result = generate_hardened_mermaid_dfd(report)
        assert 'n_mit_kms_db_1["KMS / Criptografia"]' in result
        assert 'n_mit_kms_db_1 -.->|"at rest"| n_db_1' in result


class TestNormalizeMermaidSource:
    def test_normalize_mermaid_strips_fence(self):
        from app.core.mermaid_generator import normalize_mermaid_source, is_valid_mermaid_dfd

        raw = """```mermaid
graph LR
    a["A"] --> b["B"]
```"""
        out = normalize_mermaid_source(raw)
        assert out.startswith("graph LR")
        assert is_valid_mermaid_dfd(out)

    def test_normalize_json_wrapper(self):
        from app.core.mermaid_generator import normalize_mermaid_source

        raw = '{"mermaid": "graph LR\n    x[\"Node\"]"}'
        out = normalize_mermaid_source(raw)
        assert "graph LR" in out
        assert "Node" in out
