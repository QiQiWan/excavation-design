"""M3 spatial/physical Agent assurance tests.

All fixtures are synthetic software-verification data. They exercise archive
identity, durable task state, role isolation and numerical integration only.
They do not qualify the M3 soil model or any real excavation design.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import json
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.agents.m3_runtime import SpatialAgentStore
from app.agents.store import ConflictError
from app.main import app
from app.services.m3_physical_evidence import M3PhysicalStudy, read_physical_bundle
from app.services.m3_project_import import validate_project_import
from app.services.m3_physical_solver import (
    ContactSpringSegment, hermite_line_load_local, physical_candidates, solve_contact_newton, solve_physical_candidate,
)
from app.services.m3_spatial_frame import Section3D, beam_local_k, element_matrix


def _canonical(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _synthetic_study_payload(*, project_id: str, pressure_kpa: float) -> tuple[dict, dict[str, bytes]]:
    vertices = [
        {"x": 0.0, "y": 0.0},
        {"x": 24.0, "y": 0.0},
        {"x": 24.0, "y": 16.0},
        {"x": 0.0, "y": 16.0},
    ]
    topology = {
        "schemaVersion": "pitguard.m3-plan-input/1",
        "project_id": project_id,
        "support_level": 0,
        "excavation": {"id": "EXC-01", "vertices": vertices},
        "forbidden_zones": [],
        "min_support_spacing_m": 4.0,
        "target_spacing_m": 9.0,
        "end_inset_m": 4.0,
        "corner_brace_offset_m": 3.0,
        "minimum_member_length_m": 3.0,
        "obstacle_clearance_m": 0.6,
    }
    section = {
        "E_kn_m2": 30_000_000.0,
        "G_kn_m2": 12_000_000.0,
        "area_m2": 0.52,
        "Iy_m4": 0.018,
        "Iz_m4": 0.018,
        "J_m4": 0.03,
        "mass_kg_per_m": 1300.0,
    }
    frame = {
        "schemaVersion": "pitguard.m3-spatial-frame/1",
        "topology": topology,
        "crown_z_m": 0.0,
        "strut_z_m": -3.0,
        "toe_z_m": -13.0,
        "max_wall_mesh_m": 8.0,
        "wall_pile_spacing_m": 0.9,
        "wall_section": section,
        "wale_section": section,
        "crown_section": section,
        "strut_section": section,
        "column_sites": [],
        "toe_condition": "ideal_fixed_toe_reference",
        "stages": [
            {
                "id": "S1",
                "excavation_depth_m": 3.0,
                "struts_installed": True,
                "lateral_soil_spring_kn_per_m2": 0.0,
                "face_tractions": [
                    {
                        "face_index": face,
                        "net_pressure_kpa": 0.0,
                        "source_sha256": "0" * 64,
                        "method_reference": "synthetic zero legacy traction",
                    }
                    for face in range(4)
                ],
            }
        ],
        "evidence_level": "synthetic_benchmark",
        "max_evaluations": 2,
        "max_runtime_seconds": 30.0,
    }

    source_files: dict[str, bytes] = {}
    profiles = []
    for face in range(4):
        samples = [
            {"zM": 0.0, "pressureKpa": float(pressure_kpa)},
            {"zM": -13.0, "pressureKpa": float(pressure_kpa)},
        ]
        source_record = {
            "schemaVersion": "pitguard.m3-physical-source/1",
            "projectId": project_id,
            "stageId": "S1",
            "faceIndex": face,
            "coordinateDatum": "project_local_z_m",
            "evidenceLevel": "synthetic_benchmark",
            "methodReference": "Synthetic constant pressure profile",
            "kind": "net_pressure_profile",
            "pressureBasis": "external_net_traction_excluding_winkler_reaction",
            "pressureUnit": "kPa",
            "samples": samples,
        }
        source_bytes = _canonical(source_record)
        digest = sha256(source_bytes).hexdigest()
        source_files[f"sources/{digest}.json"] = source_bytes
        profiles.append(
            {
                "pressure_basis": "external_net_traction_excluding_winkler_reaction",
                "face_index": face,
                "samples": [
                    {"z_m": 0.0, "pressure_kpa": float(pressure_kpa)},
                    {"z_m": -13.0, "pressure_kpa": float(pressure_kpa)},
                ],
                "source_sha256": digest,
                "method_reference": "Synthetic constant pressure profile",
            }
        )

    study_payload = {
        "schemaVersion": "pitguard.m3-physical-study/1",
        "frame": frame,
        "boundary": {
            "model_kind": "unilateral_winkler_with_distributed_net_pressure_reference",
            "max_vertical_mesh_m": 3.0,
            "stages": [{"stage_id": "S1", "profiles": profiles, "contacts": []}],
        },
    }
    return study_payload, source_files


def _bundle_from_payload(payload: dict, sources: dict[str, bytes]) -> bytes:
    study = M3PhysicalStudy.model_validate(payload)
    study_bytes = _canonical(study.model_dump(mode="json", by_alias=True))
    buffer = BytesIO()
    with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("study.json", study_bytes)
        for name, raw in sorted(sources.items()):
            archive.writestr(name, raw)
    return buffer.getvalue()


def _add_contact(payload, sources, *, face: int, side: str, top: float, bottom: float,
                 stiffness: float = 100_000.0, gap: float = 0.0):
    project_id = payload["frame"]["topology"]["project_id"]
    record = {
        "schemaVersion": "pitguard.m3-physical-source/1",
        "projectId": project_id,
        "stageId": "S1",
        "faceIndex": face,
        "coordinateDatum": "project_local_z_m",
        "evidenceLevel": "synthetic_benchmark",
        "methodReference": "Synthetic layered soil contact profile",
        "kind": "unilateral_soil_contact",
        "side": side,
        "zTopM": float(top),
        "zBottomM": float(bottom),
        "stiffnessKnM3": float(stiffness),
        "gapMm": float(gap),
    }
    raw = _canonical(record)
    digest = sha256(raw).hexdigest()
    sources[f"sources/{digest}.json"] = raw
    payload["boundary"]["stages"][0]["contacts"].append({
        "face_index": face,
        "side": side,
        "z_top_m": float(top),
        "z_bottom_m": float(bottom),
        "stiffness_kn_m3": float(stiffness),
        "gap_mm": float(gap),
        "source_sha256": digest,
        "method_reference": "Synthetic layered soil contact profile",
    })


def make_physical_bundle(*, project_id: str = "M3-SYNTH-001", pressure_kpa: float = 5.0) -> bytes:
    payload, sources = _synthetic_study_payload(project_id=project_id, pressure_kpa=pressure_kpa)
    return _bundle_from_payload(payload, sources)


def make_staged_contact_bundle() -> bytes:
    payload, sources = _synthetic_study_payload(project_id="M3-STAGE-001", pressure_kpa=5.0)
    sources.clear()
    stages = [
        ("S1", 3.0, False, 5.0),
        ("S2", 3.0, True, 5.0),
        ("S3", 4.0, True, 7.0),
        ("S4", 4.0, False, 7.0),
        ("S5", 4.0, True, 7.0),
    ]
    frame_stages = []
    physical_stages = []
    project_id = payload["frame"]["topology"]["project_id"]
    for stage_id, depth, struts_installed, pressure in stages:
        frame_stages.append({
            "id": stage_id,
            "excavation_depth_m": depth,
            "struts_installed": struts_installed,
            "lateral_soil_spring_kn_per_m2": 0.0,
            "face_tractions": [
                {
                    "face_index": face,
                    "net_pressure_kpa": 0.0,
                    "source_sha256": "0" * 64,
                    "method_reference": "synthetic zero legacy traction",
                }
                for face in range(4)
            ],
        })
        profiles = []
        contacts = []
        for face in range(4):
            pressure_record = {
                "schemaVersion": "pitguard.m3-physical-source/1",
                "projectId": project_id,
                "stageId": stage_id,
                "faceIndex": face,
                "coordinateDatum": "project_local_z_m",
                "evidenceLevel": "synthetic_benchmark",
                "methodReference": "Synthetic staged constant pressure profile",
                "kind": "net_pressure_profile",
                "pressureBasis": "external_net_traction_excluding_winkler_reaction",
                "pressureUnit": "kPa",
                "samples": [
                    {"zM": 0.0, "pressureKpa": pressure},
                    {"zM": -13.0, "pressureKpa": pressure},
                ],
            }
            pressure_raw = _canonical(pressure_record)
            pressure_sha = sha256(pressure_raw).hexdigest()
            sources[f"sources/{pressure_sha}.json"] = pressure_raw
            profiles.append({
                "pressure_basis": "external_net_traction_excluding_winkler_reaction",
                "face_index": face,
                "samples": [
                    {"z_m": 0.0, "pressure_kpa": pressure},
                    {"z_m": -13.0, "pressure_kpa": pressure},
                ],
                "source_sha256": pressure_sha,
                "method_reference": "Synthetic staged constant pressure profile",
            })

            contact_record = {
                "schemaVersion": "pitguard.m3-physical-source/1",
                "projectId": project_id,
                "stageId": stage_id,
                "faceIndex": face,
                "coordinateDatum": "project_local_z_m",
                "evidenceLevel": "synthetic_benchmark",
                "methodReference": "Synthetic staged inside soil contact",
                "kind": "unilateral_soil_contact",
                "side": "inside",
                "zTopM": -depth,
                "zBottomM": -13.0,
                "stiffnessKnM3": 100000.0,
                "gapMm": 0.0,
            }
            contact_raw = _canonical(contact_record)
            contact_sha = sha256(contact_raw).hexdigest()
            sources[f"sources/{contact_sha}.json"] = contact_raw
            contacts.append({
                "face_index": face,
                "side": "inside",
                "z_top_m": -depth,
                "z_bottom_m": -13.0,
                "stiffness_kn_m3": 100000.0,
                "gap_mm": 0.0,
                "source_sha256": contact_sha,
                "method_reference": "Synthetic staged inside soil contact",
            })
        physical_stages.append({
            "stage_id": stage_id,
            "profiles": profiles,
            "contacts": contacts,
        })
    payload["frame"]["stages"] = frame_stages
    payload["boundary"]["stages"] = physical_stages
    return _bundle_from_payload(payload, sources)


def _rewrite_zip(raw: bytes, mutate) -> bytes:
    source = BytesIO(raw)
    target = BytesIO()
    with ZipFile(source, "r") as original, ZipFile(target, "w", ZIP_DEFLATED) as changed:
        files = {name: original.read(name) for name in original.namelist()}
        mutate(files)
        for name, content in files.items():
            changed.writestr(name, content)
    return target.getvalue()


def _project_import_fixture():
    project_id = "M3-IMPORT-001"
    study_bundle = make_physical_bundle(project_id=project_id)
    documents = {
        "survey-01": b"synthetic survey source bytes",
        "geo-01": b"synthetic geotechnical report source bytes",
        "water-01": b"synthetic groundwater monitoring source bytes",
        "stage-01": b"synthetic construction stage record bytes",
    }
    source_documents = [
        {
            "document_id": document_id,
            "file_name": file_name,
            "document_type": document_type,
            "sha256": sha256(raw).hexdigest(),
            "revision": "A",
        }
        for document_id, file_name, document_type, raw in (
            ("survey-01", "survey.dwg", "survey", documents["survey-01"]),
            ("geo-01", "geotechnical.pdf", "geotechnical_report", documents["geo-01"]),
            ("water-01", "groundwater.xlsx", "groundwater_monitoring", documents["water-01"]),
            ("stage-01", "stage-record.pdf", "construction_stage_record", documents["stage-01"]),
        )
    ]
    manifest = {
        "schemaVersion": "pitguard.m3-project-import/1",
        "project_id": project_id,
        "project_name": "Synthetic project import acceptance",
        "coordinate_system": "project_local_xy_m",
        "vertical_datum": "synthetic_local_datum",
        "survey_origin_x_m": 1000.0,
        "survey_origin_y_m": 2000.0,
        "study_archive_sha256": sha256(study_bundle).hexdigest(),
        "source_documents": source_documents,
        "wall_faces": [
            {
                "face_index": face,
                "face_name": f"Wall face {face + 1}",
                "source_document_id": "survey-01",
                "source_locator": f"Survey drawing layer WALL_{face + 1}",
            }
            for face in range(4)
        ],
        "soil_layers": [
            {
                "profile_id": "BH-01",
                "layer_id": "SOIL-01",
                "top_elevation_m": 0.0,
                "bottom_elevation_m": -5.0,
                "unit_weight_kn_m3": 18.5,
                "cohesion_kpa": 12.0,
                "friction_angle_deg": 22.0,
                "elastic_modulus_mpa": 12.0,
                "poisson_ratio": 0.32,
                "horizontal_subgrade_modulus_kn_m3": 12000.0,
                "source_document_id": "geo-01",
                "source_locator": "Borehole BH-01, layer 1, page 8",
            },
            {
                "profile_id": "BH-01",
                "layer_id": "SOIL-02",
                "top_elevation_m": -5.0,
                "bottom_elevation_m": -13.0,
                "unit_weight_kn_m3": 20.0,
                "cohesion_kpa": 28.0,
                "friction_angle_deg": 28.0,
                "elastic_modulus_mpa": 35.0,
                "poisson_ratio": 0.28,
                "horizontal_subgrade_modulus_kn_m3": 45000.0,
                "source_document_id": "geo-01",
                "source_locator": "Borehole BH-01, layer 2, page 9",
            },
        ],
        "rock_layers": [],
        "groundwater_observations": [
            {
                "observation_id": "GW-OBS-01",
                "monitoring_point_id": "GW-01",
                "observed_at": "2026-10-01T08:00:00+08:00",
                "water_level_elevation_m": -2.4,
                "source_document_id": "water-01",
                "source_locator": "Monitoring point GW-01, row 12",
            }
        ],
        "stages": [
            {
                "stage_id": "S1",
                "excavation_depth_m": 3.0,
                "struts_installed": True,
                "source_document_id": "stage-01",
                "source_locator": "Construction stage record, step 1",
            }
        ],
    }
    return manifest, study_bundle, documents


def test_project_import_validates_original_documents_and_frozen_m3_identity():
    manifest, study_bundle, documents = _project_import_fixture()
    manifest_bytes = _canonical(manifest)

    imported, receipt = validate_project_import(manifest_bytes, study_bundle, documents)

    assert imported.project_id == "M3-IMPORT-001"
    assert receipt["status"] == "project_source_bytes_and_identity_verified_only"
    assert receipt["sourceDocumentCount"] == 4
    assert receipt["wallFaceCount"] == 4
    assert receipt["soilLayerCount"] == 2
    assert receipt["groundwaterObservationCount"] == 1
    assert receipt["parameterDerivationPerformed"] is False
    assert receipt["engineeringQualified"] is False
    assert receipt["formalConstructionIssue"] is False


def test_project_import_api_requires_designer_and_validates_uploaded_files(tmp_path, monkeypatch):
    manifest, study_bundle, documents = _project_import_fixture()
    monkeypatch.setenv("PITGUARD_AGENT_WORKER", "external")
    monkeypatch.setenv("PITGUARD_AGENT_DB_PATH", str(tmp_path / "m3-project-import-api.sqlite3"))
    monkeypatch.setenv(
        "PITGUARD_API_KEYS",
        json.dumps({
            "designer-token": {"role": "designer", "actor": "designer-import"},
            "viewer-token": {"role": "viewer", "actor": "viewer-import"},
        }),
    )
    uploads = [
        ("manifest_file", ("manifest.json", _canonical(manifest), "application/json")),
        ("study_bundle", ("study.zip", study_bundle, "application/zip")),
    ]
    for item in manifest["source_documents"]:
        uploads.append((
            "source_documents",
            (item["file_name"], documents[item["document_id"]], "application/octet-stream"),
        ))

    with TestClient(app) as client:
        denied = client.post(
            "/api/agents/m3/project-import/validate",
            headers={"X-PitGuard-Key": "viewer-token"},
            files=uploads,
        )
        assert denied.status_code == 403

        accepted = client.post(
            "/api/agents/m3/project-import/validate",
            headers={"X-PitGuard-Key": "designer-token"},
            files=uploads,
        )
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["projectId"] == "M3-IMPORT-001"
        assert accepted.json()["parameterDerivationPerformed"] is False
        assert accepted.json()["formalConstructionIssue"] is False

def test_project_import_rejects_tampered_source_document_bytes():
    manifest, study_bundle, documents = _project_import_fixture()
    documents["geo-01"] += b"tampered"

    with pytest.raises(ValueError, match="source document SHA256 mismatch"):
        validate_project_import(_canonical(manifest), study_bundle, documents)


def test_project_import_rejects_study_archive_digest_mismatch():
    manifest, study_bundle, documents = _project_import_fixture()
    manifest["study_archive_sha256"] = "0" * 64

    with pytest.raises(ValueError, match="study archive SHA256"):
        validate_project_import(_canonical(manifest), study_bundle, documents)


def test_project_import_rejects_missing_wall_face_and_stage_mismatch():
    manifest, study_bundle, documents = _project_import_fixture()
    manifest["wall_faces"] = manifest["wall_faces"][:-1]

    with pytest.raises(ValidationError):
        validate_project_import(_canonical(manifest), study_bundle, documents)

    manifest, study_bundle, documents = _project_import_fixture()
    manifest["stages"][0]["excavation_depth_m"] = 4.0
    with pytest.raises(ValueError, match="excavation depth differs"):
        validate_project_import(_canonical(manifest), study_bundle, documents)


def test_project_import_rejects_overlapping_soil_layers_and_unsafe_file_names():
    manifest, study_bundle, documents = _project_import_fixture()
    manifest["soil_layers"][1]["top_elevation_m"] = -4.0

    with pytest.raises(ValidationError, match="Overlapping soil layers"):
        validate_project_import(_canonical(manifest), study_bundle, documents)

    manifest, study_bundle, documents = _project_import_fixture()
    manifest["source_documents"][0]["file_name"] = "../survey.dwg"
    with pytest.raises(ValidationError, match="safe basename"):
        validate_project_import(_canonical(manifest), study_bundle, documents)


def test_physical_bundle_verifies_source_bytes_and_input_identity():
    raw = make_physical_bundle()
    study, audit = read_physical_bundle(raw)

    assert study.frame.topology.project_id == "M3-SYNTH-001"
    assert audit["archiveSha256"] == sha256(raw).hexdigest()
    assert audit["studySha256"]
    assert audit["sourceCount"] == 4
    assert len(audit["verifiedSources"]) == 4
    assert audit["status"] == "byte_integrity_and_input_identity_verified_only"
    assert audit["sourceAuthenticityReviewed"] is False
    assert audit["engineeringQualified"] is False
    assert audit["formalConstructionIssue"] is False


def test_physical_bundle_rejects_tampered_source_bytes():
    raw = make_physical_bundle()

    def tamper(files):
        name = next(path for path in files if path.startswith("sources/"))
        files[name] = files[name] + b" "

    corrupted = _rewrite_zip(raw, tamper)
    with pytest.raises(ValueError, match="SHA mismatch"):
        read_physical_bundle(corrupted)


def test_physical_bundle_rejects_changed_pressure_with_old_source_receipt():
    raw = make_physical_bundle()

    def tamper(files):
        payload = json.loads(files["study.json"])
        payload["boundary"]["stages"][0]["profiles"][0]["samples"][0]["pressure_kpa"] = 99.0
        files["study.json"] = _canonical(payload)

    corrupted = _rewrite_zip(raw, tamper)
    with pytest.raises(ValueError, match="source content differs"):
        read_physical_bundle(corrupted)


def test_physical_bundle_rejects_path_traversal_and_unreferenced_files():
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("../study.json", b"{}")
    with pytest.raises(ValueError, match="Unsafe or duplicate"):
        read_physical_bundle(buffer.getvalue())

    raw = make_physical_bundle()
    corrupted = _rewrite_zip(raw, lambda files: files.update({"extra.json": b"{}"}))
    with pytest.raises(ValueError, match="Unexpected file"):
        read_physical_bundle(corrupted)


def test_physical_bundle_rejects_duplicate_json_keys():
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr("study.json", b'{"schemaVersion":"x","schemaVersion":"y"}')
    with pytest.raises(ValueError, match="Duplicate JSON field"):
        read_physical_bundle(buffer.getvalue())


def test_physical_bundle_rejects_non_monotone_pressure_profile():
    payload, _ = _synthetic_study_payload(project_id="M3-SYNTH-002", pressure_kpa=5.0)
    payload["boundary"]["stages"][0]["profiles"][0]["samples"] = [
        {"z_m": -13.0, "pressure_kpa": 5.0},
        {"z_m": 0.0, "pressure_kpa": 5.0},
    ]
    with pytest.raises(ValidationError):
        M3PhysicalStudy.model_validate(payload)


def test_physical_bundle_accepts_layered_non_overlapping_contact_segments():
    payload, sources = _synthetic_study_payload(project_id="M3-LAYERED-001", pressure_kpa=5.0)
    _add_contact(payload, sources, face=0, side="outside", top=0.0, bottom=-5.0, stiffness=80_000.0)
    _add_contact(payload, sources, face=0, side="outside", top=-5.0, bottom=-13.0, stiffness=160_000.0)

    study, audit = read_physical_bundle(_bundle_from_payload(payload, sources))

    assert len(study.boundary.stages[0].contacts) == 2
    assert audit["sourceCount"] == 6
    assert len(audit["verifiedSources"]) == 6


def test_physical_bundle_rejects_overlapping_contact_segments():
    payload, sources = _synthetic_study_payload(project_id="M3-LAYERED-002", pressure_kpa=5.0)
    _add_contact(payload, sources, face=0, side="outside", top=0.0, bottom=-5.0)
    _add_contact(payload, sources, face=0, side="outside", top=-4.0, bottom=-13.0)

    with pytest.raises(ValidationError, match="Overlapping soil contact segments"):
        M3PhysicalStudy.model_validate(payload)


def test_geometry_candidates_are_research_only_and_bounded():
    study, audit = read_physical_bundle(make_physical_bundle())
    candidates = physical_candidates(study, optimizer=False)

    assert candidates
    assert len(candidates) <= study.frame.max_evaluations
    assert all(row["formalConstructionIssue"] is False for row in candidates)
    assert all(row["engineeringQualified"] is False for row in candidates)
    assert all(row["requiredEngineeringChecks"] for row in candidates)
    assert audit["engineeringQualified"] is False


def test_consistent_line_winkler_tangent_matches_closed_form_matrix():
    K = np.eye(12)
    rhs = np.zeros(12)
    rhs[0] = 30.0
    rhs[6] = 30.0
    free = np.asarray([0, 6], dtype=int)
    segment = ContactSpringSegment(
        node_start=0,
        node_end=1,
        stiffness_kn_m3=10.0,
        tributary_width_m=2.0,
        direction=(1.0, 0.0),
        gap_m=0.0,
        source_sha256="c" * 64,
        side="inside",
        length_m=3.0,
    )

    displacement, info = solve_contact_newton(K, rhs, free, [segment])

    line_k = 10.0 * 2.0
    expected_tangent = line_k * 3.0 / 6.0 * np.asarray([[2.0, 1.0], [1.0, 2.0]])
    actual_tangent = info["contactTangent"][np.ix_(free, free)]
    expected_displacement = np.linalg.solve(np.eye(2) + expected_tangent, np.asarray([30.0, 30.0]))
    assert np.allclose(actual_tangent, expected_tangent, atol=1e-10)
    assert np.allclose(displacement[free], expected_displacement, atol=1e-10)
    assert np.allclose(info["contactInternalForces"][free], expected_tangent @ expected_displacement, atol=1e-10)
    assert info["activeContacts"] == 1


def test_consistent_soil_spring_mesh_reaction_converges_for_quadratic_wall_displacement():
    length = 8.0
    soil_stiffness = 100.0
    tributary_width = 2.0
    line_stiffness = soil_stiffness * tributary_width
    base_displacement = 0.01
    curvature = 0.02
    exact_reaction = line_stiffness * length * (base_displacement + curvature / 6.0)
    errors = []

    for elements in (4, 8, 16):
        node_count = elements + 1
        dof_count = node_count * 6
        free = np.asarray([6 * node for node in range(node_count)], dtype=int)
        coordinate = np.linspace(0.0, 1.0, node_count)
        desired = base_displacement + curvature * coordinate * (1.0 - coordinate)
        stiffness = np.eye(dof_count)
        foundation_matrix = np.zeros((node_count, node_count))
        springs = []
        element_length = length / elements
        for element in range(elements):
            local = line_stiffness * element_length / 6.0 * np.asarray([
                [2.0, 1.0],
                [1.0, 2.0],
            ])
            foundation_matrix[element:element + 2, element:element + 2] += local
            springs.append(ContactSpringSegment(
                node_start=element,
                node_end=element + 1,
                stiffness_kn_m3=soil_stiffness,
                tributary_width_m=tributary_width,
                direction=(1.0, 0.0),
                gap_m=0.0,
                source_sha256="d" * 64,
                side="inside",
                length_m=element_length,
            ))
        rhs = np.zeros(dof_count)
        rhs[free] = desired + foundation_matrix @ desired
        warmstart = np.zeros(dof_count)
        warmstart[free] = desired
        solved, info = solve_contact_newton(
            stiffness, rhs, free, springs, warmstart=warmstart
        )
        assert np.allclose(solved[free], desired, atol=1e-10)
        assert np.allclose(
            info["contactTangent"][np.ix_(free, free)],
            foundation_matrix,
            atol=1e-10,
        )
        reaction = float(np.sum(info["contactInternalForces"][free]))
        errors.append(abs(reaction / exact_reaction - 1.0))

    assert errors[1] < errors[0]
    assert errors[2] < errors[1]
    assert errors[2] < 0.005


def _cantilever_tip_response(elements: int):
    length = 8.0
    q0 = 10.0
    section = Section3D(
        E_kn_m2=30_000_000.0,
        G_kn_m2=12_000_000.0,
        area_m2=0.52,
        Iy_m4=0.018,
        Iz_m4=0.02,
        J_m4=0.03,
        mass_kg_per_m=1300.0,
    )
    node_count = elements + 1
    dof_count = node_count * 6
    stiffness = np.zeros((dof_count, dof_count))
    load = np.zeros(dof_count)
    for element in range(elements):
        x0 = length * element / elements
        x1 = length * (element + 1) / elements
        p = np.asarray([x0, 0.0, 0.0])
        q = np.asarray([x1, 0.0, 0.0])
        global_k, transform, _, element_length = element_matrix("beam", p, q, section)
        dofs = np.r_[np.arange(6 * element, 6 * element + 6),
                     np.arange(6 * (element + 1), 6 * (element + 1) + 6)]
        stiffness[np.ix_(dofs, dofs)] += global_k
        qa = q0 * (1.0 - x0 / length) ** 2
        qb = q0 * (1.0 - x1 / length) ** 2
        local_load = hermite_line_load_local(
            element_length, [(0.0, 1.0, qa, qb)], np.asarray([0.0, 1.0, 0.0])
        )
        load[dofs] += transform.T @ local_load
    free = np.arange(6, dof_count, dtype=int)
    displacement = np.zeros(dof_count)
    displacement[free] = np.linalg.solve(
        stiffness[np.ix_(free, free)], load[free]
    )
    tip = 6 * elements
    return float(displacement[tip + 1]), float(displacement[tip + 5])


def test_m3_spatial_beam_matches_openseespy_elastic_beam_column():
    ops = pytest.importorskip("openseespy.opensees")
    length = 8.0
    uniform_load = 10.0
    section = Section3D(
        E_kn_m2=30_000_000.0,
        G_kn_m2=12_000_000.0,
        area_m2=0.52,
        Iy_m4=0.018,
        Iz_m4=0.02,
        J_m4=0.03,
        mass_kg_per_m=1300.0,
    )
    p = np.asarray([0.0, 0.0, 0.0])
    q = np.asarray([length, 0.0, 0.0])
    global_k, transform, _, _ = element_matrix("beam", p, q, section)
    local_load = hermite_line_load_local(
        length, [(0.0, 1.0, uniform_load, uniform_load)],
        np.asarray([0.0, 1.0, 0.0]),
    )
    global_load = transform.T @ local_load
    free = np.asarray([7, 11], dtype=int)
    m3_displacement = np.zeros(12)
    m3_displacement[free] = np.linalg.solve(
        global_k[np.ix_(free, free)], global_load[free]
    )

    ops.wipe()
    try:
        ops.model("basic", "-ndm", 2, "-ndf", 3)
        ops.node(1, 0.0, 0.0)
        ops.node(2, length, 0.0)
        ops.fix(1, 1, 1, 1)
        ops.geomTransf("Linear", 1)
        ops.element(
            "elasticBeamColumn", 1, 1, 2,
            section.area_m2, section.E_kn_m2, section.Iz_m4, 1,
        )
        ops.timeSeries("Linear", 1)
        ops.pattern("Plain", 1, 1)
        ops.eleLoad("-ele", 1, "-type", "-beamUniform", uniform_load)
        ops.constraints("Plain")
        ops.numberer("Plain")
        ops.system("BandGeneral")
        ops.algorithm("Linear")
        ops.integrator("LoadControl", 1.0)
        ops.analysis("Static")
        assert ops.analyze(1) == 0
        opensees_tip_displacement = float(ops.nodeDisp(2, 2))
        opensees_tip_rotation = float(ops.nodeDisp(2, 3))
    finally:
        ops.wipe()

    assert abs(m3_displacement[7]) == pytest.approx(abs(opensees_tip_displacement), rel=1e-8)
    assert abs(m3_displacement[11]) == pytest.approx(abs(opensees_tip_rotation), rel=1e-8)


def test_cantilever_linear_pressure_mesh_converges_to_closed_form_solution():
    length = 8.0
    q0 = 10.0
    EIz = 30_000_000.0 * 0.02
    exact_tip_displacement = q0 * length**4 / (72.0 * EIz)
    exact_tip_rotation = q0 * length**3 / (60.0 * EIz)
    responses = [_cantilever_tip_response(n) for n in (4, 8, 16)]
    errors = [
        max(
            abs(value[0] / exact_tip_displacement - 1.0),
            abs(value[1] / exact_tip_rotation - 1.0),
        )
        for value in responses
    ]
    assert errors[1] < errors[0]
    assert errors[2] < errors[1]
    assert errors[2] < 0.01


def test_m3_staged_support_install_remove_and_reinstall_is_stress_free():
    study, _ = read_physical_bundle(make_staged_contact_bundle())
    candidates = physical_candidates(study, optimizer=False)
    result = solve_physical_candidate(study, candidates, candidates[0])

    assert result["engineeringQualified"] is False
    assert result["formalConstructionIssue"] is False
    stages = {row["stageId"]: row for row in result["stages"]}
    assert stages["S1"]["supportStateAudit"]["activeStrutCount"] == 0
    assert stages["S2"]["supportStateAudit"]["newlyInstalledStrutCount"] > 0
    assert stages["S2"]["supportStateAudit"]["stressFreeInstallationReferenceApplied"] is True
    assert stages["S2"]["maxBraceAxialKn"] < 1e-3
    assert stages["S3"]["maxBraceAxialKn"] > 1e-3
    assert stages["S4"]["supportStateAudit"]["removedStrutCount"] > 0
    assert stages["S5"]["supportStateAudit"]["newlyInstalledStrutCount"] > 0
    assert stages["S5"]["maxBraceAxialKn"] < 1e-3
    for stage in stages.values():
        audit = stage["nodeEquilibriumAudit"]
        assert audit["memberAssemblyResidual"] < 1e-4
        assert audit["worstNodeForceResidualKn"] < 1e-4
        assert audit["worstNodeMomentResidualKnM"] < 1e-4


def test_hermite_line_load_preserves_resultant_for_constant_and_linear_pressure():
    direction = np.asarray([0.0, 1.0, 0.0])
    constant = hermite_line_load_local(5.0, [(0.0, 1.0, 10.0, 10.0)], direction)
    assert constant[1] + constant[7] == pytest.approx(50.0, abs=1e-10)

    linear = hermite_line_load_local(5.0, [(0.0, 1.0, 10.0, 20.0)], direction)
    assert linear[1] + linear[7] == pytest.approx(75.0, abs=1e-10)


def test_spatial_beam_matrix_is_symmetric_and_has_six_rigid_body_modes():
    section = Section3D(
        E_kn_m2=30_000_000.0, G_kn_m2=12_000_000.0, area_m2=0.52,
        Iy_m4=0.018, Iz_m4=0.018, J_m4=0.03, mass_kg_per_m=1300.0,
    )
    local = beam_local_k(section, 5.0)
    assert np.allclose(local, local.T, rtol=0.0, atol=1e-8)
    scale = float(np.max(np.abs(np.linalg.eigvalsh(local))))
    assert np.linalg.matrix_rank(local, tol=scale * 1e-10) == 6
    assert np.linalg.eigvalsh(local).min() >= -scale * 1e-10


def test_spatial_element_transform_is_orthonormal_and_truss_is_axial_only():
    section = Section3D(
        E_kn_m2=30_000_000.0, G_kn_m2=12_000_000.0, area_m2=0.52,
        Iy_m4=0.018, Iz_m4=0.018, J_m4=0.03, mass_kg_per_m=1300.0,
    )
    p = np.asarray([1.0, 2.0, 3.0])
    q = np.asarray([4.0, 6.0, 15.0])
    global_k, transform, local_k, length = element_matrix("beam", p, q, section)
    rotation = transform[:3, :3]
    assert np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-12)
    assert np.linalg.det(rotation) == pytest.approx(1.0, abs=1e-12)
    assert np.allclose(global_k, global_k.T, atol=1e-7)
    assert np.allclose(global_k, transform.T @ local_k @ transform, atol=1e-7)
    assert length == pytest.approx(float(np.linalg.norm(q - p)))

    _, _, truss_local, truss_length = element_matrix("truss", p, q, section)
    axial = section.E_kn_m2 * section.area_m2 / truss_length
    assert truss_local[0, 0] == pytest.approx(axial)
    assert truss_local[0, 6] == pytest.approx(-axial)
    assert np.linalg.matrix_rank(truss_local, tol=axial * 1e-10) == 1


def test_unilateral_contact_solver_enforces_compression_only_complementarity():
    K = np.eye(2)
    free = np.asarray([0, 1], dtype=int)
    spring = (0, 10.0, np.asarray([1.0, 0.0]), 0.0, "a" * 64, "outside")

    compressed, info = solve_contact_newton(K, np.asarray([2.0, 0.0]), free, [spring])
    assert compressed[0] == pytest.approx(2.0 / 11.0, abs=1e-9)
    assert info["activeContacts"] == 1
    assert info["contactInternalForces"][0] == pytest.approx(20.0 / 11.0, abs=1e-9)

    tension, tension_info = solve_contact_newton(K, np.asarray([-2.0, 0.0]), free, [spring])
    assert tension[0] == pytest.approx(-2.0)
    assert tension_info["activeContacts"] == 0
    assert tension_info["contactInternalForces"][0] == pytest.approx(0.0)

    gap_spring = (0, 10.0, np.asarray([1.0, 0.0]), 1.0, "b" * 64, "outside")
    within_gap, gap_info = solve_contact_newton(K, np.asarray([0.5, 0.0]), free, [gap_spring])
    assert within_gap[0] == pytest.approx(0.5)
    assert gap_info["activeContacts"] == 0


def test_physical_solver_blocks_a_stage_without_source_bound_soil_contacts():
    study, _ = read_physical_bundle(make_physical_bundle())
    candidates = physical_candidates(study, optimizer=False)
    with pytest.raises(ValueError, match="No source-bound unilateral soil-contact segments"):
        solve_physical_candidate(study, candidates, candidates[0])


def test_m3_store_is_idempotent_and_persists_source_blob(tmp_path):
    raw = make_physical_bundle()
    db_path = tmp_path / "m3-agent.sqlite3"
    store = SpatialAgentStore(db_path)
    first = store.create(raw, actor="designer-a", client_request_id="m3-request-0001", optimizer=False)
    second = store.create(raw, actor="designer-a", client_request_id="m3-request-0001", optimizer=False)

    assert first["id"] == second["id"]
    assert first["status"] == "queued"
    assert first["formalConstructionIssue"] is False
    assert len(store.events(first["id"])) == 1
    assert store.load_blob(first)[1]["archiveSha256"] == first["bundleSha256"]

    reopened = SpatialAgentStore(db_path)
    assert reopened.get(first["id"])["bundleSha256"] == first["bundleSha256"]
    assert reopened.events(first["id"])[0]["type"] == "study_submitted"

    with pytest.raises(ConflictError, match="Idempotency request conflicts"):
        store.create(
            make_physical_bundle(pressure_kpa=6.0),
            actor="designer-a",
            client_request_id="m3-request-0001",
            optimizer=False,
        )


def test_m3_store_detects_modified_content_addressed_blob(tmp_path):
    raw = make_physical_bundle()
    store = SpatialAgentStore(tmp_path / "m3-agent.sqlite3")
    run = store.create(raw, actor="designer-a", optimizer=False)
    path = store._source_path(run["bundleSha256"])
    path.write_bytes(path.read_bytes() + b"tamper")

    with pytest.raises(ValueError, match="Stored M3 source archive bytes differ"):
        store.load_blob(run)

def test_m3_store_repairs_interrupted_content_addressed_blob(tmp_path):
    raw = make_physical_bundle()
    store = SpatialAgentStore(tmp_path / "m3-agent.sqlite3")
    digest = sha256(raw).hexdigest()
    path = store._source_path(digest)
    path.write_bytes(b"partial write left by an interrupted process")

    run = store.create(raw, actor="designer-a", optimizer=False)

    assert path.read_bytes() == raw
    assert store.load_blob(run)[1]["archiveSha256"] == digest
    assert not list(path.parent.glob("." + path.name + ".*.tmp"))



def test_m3_runtime_renews_lease_during_long_candidate(tmp_path, monkeypatch):
    import time as time_module
    import app.agents.m3_runtime as m3_runtime

    store = SpatialAgentStore(tmp_path / "m3-heartbeat.sqlite3")
    run = store.create(make_physical_bundle(), actor="designer-a", optimizer=False)
    heartbeat_calls = []
    competitor_claims = []
    original_heartbeat = store.heartbeat

    def tracked_heartbeat(*args, **kwargs):
        heartbeat_calls.append(args[1])
        return original_heartbeat(*args, **kwargs)

    def slow_solver(study, candidates, candidate):
        time_module.sleep(0.15)  # Longer than the deliberately short lease.
        competitor_claims.append(
            store.claim("competing-worker", run_id=run["id"], lease_seconds=0.05)
        )
        return {"candidateId": candidate["candidateId"], "status": "solved"}

    def fake_metrics(result, frame):
        return {
            "candidateId": result["candidateId"],
            "status": "nonlinear_contact_reference_solved_only",
            "engineeringQualified": False,
            "formalConstructionIssue": False,
        }

    monkeypatch.setattr(store, "heartbeat", tracked_heartbeat)
    monkeypatch.setattr(m3_runtime, "solve_physical_candidate", slow_solver)
    monkeypatch.setattr(m3_runtime, "objective_metrics", fake_metrics)

    runtime = m3_runtime.SpatialAgentRuntime(
        store, lease_seconds=0.05, heartbeat_interval_seconds=0.01
    )
    progressed = runtime.process_one(run["id"])

    assert heartbeat_calls
    assert competitor_claims == [None]
    assert progressed["nextIndex"] == 1
    assert progressed["status"] == "queued"
    assert store.candidates(run["id"])[0]["result"]["engineeringQualified"] is False


def test_m3_store_lease_recovery_rejects_stale_worker(tmp_path, monkeypatch):
    import app.agents.m3_runtime as m3_runtime

    clock = [1000.0]
    monkeypatch.setattr(m3_runtime, "time", lambda: clock[0])
    store = SpatialAgentStore(tmp_path / "m3-agent.sqlite3")
    run = store.create(make_physical_bundle(), actor="designer-a", optimizer=False)

    first = store.claim("worker-a", run_id=run["id"], lease_seconds=10)
    assert first is not None
    assert first["attempt"] == 1
    assert store.claim("worker-b", run_id=run["id"], lease_seconds=10) is None

    clock[0] = 1011.0
    second = store.claim("worker-b", run_id=run["id"], lease_seconds=10)
    assert second is not None
    assert second["attempt"] == 2

    with pytest.raises(ConflictError, match="lease or cursor was lost"):
        store.commit_candidate(
            first, "worker-a",
            {"candidateId": "M3-C1", "status": "blocked"},
            0.01, done=True,
        )

    committed = store.commit_candidate(
        second, "worker-b",
        {"candidateId": "M3-C1", "status": "blocked"},
        0.01, done=True,
    )
    assert committed["nextIndex"] == 1
    assert store.candidates(run["id"])[0]["result"]["status"] == "blocked"


def test_m3_store_pause_resume_cancel_state_machine(tmp_path):
    store = SpatialAgentStore(tmp_path / "m3-agent.sqlite3")
    run = store.create(make_physical_bundle(), actor="designer-a", optimizer=False)

    paused = store.change_state(run["id"], "pause")
    assert paused["status"] == "paused"
    assert store.claim("worker-a", run_id=run["id"]) is None

    resumed = store.change_state(run["id"], "resume")
    assert resumed["status"] == "queued"
    assert store.claim("worker-a", run_id=run["id"]) is not None

    store2 = SpatialAgentStore(tmp_path / "m3-cancel.sqlite3")
    queued = store2.create(make_physical_bundle(project_id="M3-CANCEL-001"), actor="designer-a", optimizer=False)
    cancelled = store2.change_state(queued["id"], "cancel")
    assert cancelled["status"] == "cancelled"
    assert store2.claim("worker-b", run_id=queued["id"]) is None
    with pytest.raises(ConflictError):
        store2.change_state(queued["id"], "resume")


def test_m3_api_enforces_authentication_and_project_actor_isolation(tmp_path, monkeypatch):
    monkeypatch.setenv("PITGUARD_AGENT_WORKER", "external")
    monkeypatch.setenv("PITGUARD_AGENT_DB_PATH", str(tmp_path / "m3-api.sqlite3"))
    monkeypatch.setenv(
        "PITGUARD_API_KEYS",
        json.dumps(
            {
                "designer-a-token": {"role": "designer", "actor": "designer-a"},
                "designer-b-token": {"role": "designer", "actor": "designer-b"},
                "viewer-token": {"role": "viewer", "actor": "viewer-a"},
                "checker-token": {"role": "checker", "actor": "checker-a"},
            }
        ),
    )
    raw = make_physical_bundle(project_id="M3-API-001")

    with TestClient(app) as client:
        assert client.get("/api/agents/m3/schema").status_code == 401
        viewer = {"X-PitGuard-Key": "viewer-token"}
        designer = {"X-PitGuard-Key": "designer-a-token"}
        other_designer = {"X-PitGuard-Key": "designer-b-token"}
        checker = {"X-PitGuard-Key": "checker-token"}

        assert client.get("/api/agents/m3/schema", headers=viewer).status_code == 200
        denied = client.post(
            "/api/agents/m3/runs",
            headers=viewer,
            files={"bundle": ("study.zip", raw, "application/zip")},
        )
        assert denied.status_code == 403

        created = client.post(
            "/api/agents/m3/runs",
            headers=designer,
            params={"optimizer": "false", "client_request_id": "m3-api-req-0001"},
            files={"bundle": ("study.zip", raw, "application/zip")},
        )
        assert created.status_code == 201, created.text
        run_id = created.json()["id"]
        assert created.json()["formalConstructionIssue"] is False

        assert client.get(f"/api/agents/m3/runs/{run_id}", headers=other_designer).status_code == 403
        assert client.get(f"/api/agents/m3/runs/{run_id}", headers=checker).status_code == 200
        own_runs = client.get(
            "/api/agents/m3/runs",
            headers=designer,
            params={"project_id": "M3-API-001"},
        )
        assert own_runs.status_code == 200
        assert [row["id"] for row in own_runs.json()["runs"]] == [run_id]
