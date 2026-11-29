"""Regression tests for the current source/version validation entry points."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "services/api"))

from verify_current_version_contract import collect_versions, validate_versions
from app.agents.catalog import catalog
from app.version import SOFTWARE_VERSION
from app.main import app


def test_current_component_versions_are_synchronized():
    versions = collect_versions(ROOT)
    assert validate_versions(versions) == SOFTWARE_VERSION
    assert versions["historical_release_manifest"] == "3.88.0"


def test_version_contract_rejects_frontend_backend_drift():
    versions = {
        "runtime": "3.89.11",
        "frontend_package": "3.88.0",
        "frontend_lock": "3.88.0",
        "frontend_lock_root": "3.88.0",
        "backend_pyproject": "3.89.11",
        "backend_uv_lock": "3.89.11",
        "readme": "3.89.11",
        "changelog": "3.89.11",
    }
    try:
        validate_versions(versions)
    except ValueError as exc:
        assert "frontend_package=3.88.0" in str(exc)
    else:
        raise AssertionError("Version drift must fail the current release gate")


def test_agent_catalog_uses_runtime_version():
    assert catalog()["softwareVersion"] == SOFTWARE_VERSION


def test_m3_routes_are_registered_but_do_not_issue_construction_drawings():
    paths = {getattr(route, "path", "") for route in app.routes}
    assert "/api/agents/m3/schema" in paths
    assert "/api/agents/m3/runs" in paths
    schema_route = next(route for route in app.routes if getattr(route, "path", "") == "/api/agents/m3/schema")
    result = schema_route.endpoint()
    assert result["formalConstructionIssue"] is False
    assert result["readOnlyDesign"] is True
