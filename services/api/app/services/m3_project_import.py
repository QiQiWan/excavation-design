"""Evidence-preserving import contract for real M3 project data.

This module validates provenance, units, identities and raw document bytes.
It deliberately does not derive earth pressure, subgrade modulus, rock
restraint, groundwater actions or structural section properties.
"""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Literal
import json

from pydantic import Field, model_validator

from app.engineering.single_braced_pile.assurance.model import Strict
from app.services.m3_physical_evidence import M3PhysicalStudy, read_physical_bundle


HEX = r"^[a-f0-9]{64}$"
ID = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{1,79}$"


class M3ImportDocument(Strict):
    document_id: str = Field(pattern=ID)
    file_name: str = Field(min_length=1, max_length=255)
    document_type: Literal[
        "survey", "geotechnical_report", "borehole_log", "laboratory_test",
        "groundwater_monitoring", "pile_layout", "support_layout",
        "construction_stage_record", "monitoring_record", "calculation_report",
        "rock_core_log", "other"
    ]
    sha256: str = Field(pattern=HEX)
    revision: str | None = Field(default=None, max_length=80)


class M3SoilLayerEvidence(Strict):
    profile_id: str = Field(pattern=ID)
    layer_id: str = Field(pattern=ID)
    top_elevation_m: float = Field(ge=-500, le=500)
    bottom_elevation_m: float = Field(ge=-500, le=500)
    unit_weight_kn_m3: float = Field(gt=0, le=50)
    cohesion_kpa: float = Field(ge=0, le=5000)
    friction_angle_deg: float = Field(ge=0, le=60)
    elastic_modulus_mpa: float = Field(gt=0, le=1_000_000)
    poisson_ratio: float = Field(ge=0, lt=0.5)
    horizontal_subgrade_modulus_kn_m3: float | None = Field(default=None, gt=0, le=1e9)
    source_document_id: str = Field(pattern=ID)
    source_locator: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def elevation_order(self):
        if self.top_elevation_m <= self.bottom_elevation_m:
            raise ValueError("Soil layer top elevation must exceed bottom elevation")
        return self


class M3RockLayerEvidence(Strict):
    layer_id: str = Field(pattern=ID)
    top_elevation_m: float = Field(ge=-500, le=500)
    bottom_elevation_m: float = Field(ge=-500, le=500)
    rock_name: str = Field(min_length=1, max_length=120)
    elastic_modulus_gpa: float | None = Field(default=None, gt=0, le=500)
    poisson_ratio: float | None = Field(default=None, ge=0, lt=0.5)
    rqd_percent: float | None = Field(default=None, ge=0, le=100)
    gsi: float | None = Field(default=None, ge=0, le=100)
    source_document_id: str = Field(pattern=ID)
    source_locator: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def elevation_order(self):
        if self.top_elevation_m <= self.bottom_elevation_m:
            raise ValueError("Rock layer top elevation must exceed bottom elevation")
        return self


class M3GroundwaterObservation(Strict):
    observation_id: str = Field(pattern=ID)
    monitoring_point_id: str = Field(pattern=ID)
    observed_at: datetime
    water_level_elevation_m: float = Field(ge=-500, le=500)
    source_document_id: str = Field(pattern=ID)
    source_locator: str = Field(min_length=1, max_length=300)


class M3WallFaceEvidence(Strict):
    face_index: int = Field(ge=0, le=127)
    face_name: str = Field(min_length=1, max_length=120)
    source_document_id: str = Field(pattern=ID)
    source_locator: str = Field(min_length=1, max_length=300)


class M3StageEvidence(Strict):
    stage_id: str = Field(min_length=2, max_length=80)
    excavation_depth_m: float = Field(gt=0, le=100)
    struts_installed: bool
    source_document_id: str = Field(pattern=ID)
    source_locator: str = Field(min_length=1, max_length=300)


class M3ProjectImportManifest(Strict):
    schema_version: Literal["pitguard.m3-project-import/1"] = Field(alias="schemaVersion")
    project_id: str = Field(min_length=2, max_length=160)
    project_name: str = Field(min_length=1, max_length=200)
    coordinate_system: Literal["project_local_xy_m"]
    vertical_datum: str = Field(min_length=1, max_length=120)
    survey_origin_x_m: float
    survey_origin_y_m: float
    study_archive_sha256: str = Field(pattern=HEX)
    source_documents: tuple[M3ImportDocument, ...] = Field(min_length=1, max_length=200)
    wall_faces: tuple[M3WallFaceEvidence, ...] = Field(min_length=4, max_length=128)
    soil_layers: tuple[M3SoilLayerEvidence, ...] = Field(min_length=1, max_length=256)
    rock_layers: tuple[M3RockLayerEvidence, ...] = Field(default=(), max_length=128)
    groundwater_observations: tuple[M3GroundwaterObservation, ...] = Field(default=(), max_length=2000)
    stages: tuple[M3StageEvidence, ...] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def cross_references(self):
        document_ids = [item.document_id for item in self.source_documents]
        if len(document_ids) != len(set(document_ids)):
            raise ValueError("Duplicate project source document ID")
        file_names = [item.file_name for item in self.source_documents]
        if len(file_names) != len(set(file_names)):
            raise ValueError("Duplicate project source file name")
        for item in self.source_documents:
            path = PurePosixPath(item.file_name)
            if (
                item.file_name != path.name
                or item.file_name in ("", ".", "..")
                or "/" in item.file_name
                or "\\" in item.file_name
            ):
                raise ValueError("Project source file name must be a safe basename")

        known = set(document_ids)
        references = []
        references.extend(item.source_document_id for item in self.wall_faces)
        references.extend(item.source_document_id for item in self.soil_layers)
        references.extend(item.source_document_id for item in self.rock_layers)
        references.extend(item.source_document_id for item in self.groundwater_observations)
        references.extend(item.source_document_id for item in self.stages)
        missing = sorted(set(references) - known)
        if missing:
            raise ValueError("Project evidence references unknown source documents: " + ",".join(missing))

        face_ids = [item.face_index for item in self.wall_faces]
        if len(face_ids) != len(set(face_ids)):
            raise ValueError("Duplicate wall face evidence index")

        stage_ids = [item.stage_id for item in self.stages]
        if len(stage_ids) != len(set(stage_ids)):
            raise ValueError("Duplicate project stage evidence ID")

        layer_ids = [(item.profile_id, item.layer_id) for item in self.soil_layers]
        if len(layer_ids) != len(set(layer_ids)):
            raise ValueError("Duplicate soil layer ID within profile")
        by_profile = {}
        for item in self.soil_layers:
            by_profile.setdefault(item.profile_id, []).append(item)
        for profile_id, layers in by_profile.items():
            ordered = sorted(layers, key=lambda item: item.top_elevation_m, reverse=True)
            for previous, current in zip(ordered, ordered[1:]):
                if current.top_elevation_m > previous.bottom_elevation_m + 1e-7:
                    raise ValueError("Overlapping soil layers in profile " + profile_id)

        rock_ids = [item.layer_id for item in self.rock_layers]
        if len(rock_ids) != len(set(rock_ids)):
            raise ValueError("Duplicate rock layer ID")
        return self


def _read_manifest_json(raw: bytes):
    def reject_pairs(pairs):
        record = {}
        for key, value in pairs:
            if key in record:
                raise ValueError("Duplicate project manifest JSON field: " + key)
            record[key] = value
        return record

    def reject_constant(value):
        raise ValueError("Nonfinite project manifest JSON number: " + value)

    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=reject_pairs,
        parse_constant=reject_constant,
    )


def parse_project_import_manifest(manifest_bytes: bytes) -> M3ProjectImportManifest:
    """Parse and validate the source inventory before file upload mapping."""
    return M3ProjectImportManifest.model_validate(_read_manifest_json(manifest_bytes))


def validate_project_import(
    manifest_bytes: bytes,
    study_bundle: bytes,
    source_documents: dict[str, bytes],
) -> tuple[M3ProjectImportManifest, dict]:
    """Verify project manifest, M3 bundle and original document byte identities.

    source_documents maps document_id to the exact original file bytes.
    No engineering parameters are derived or silently transferred.
    """
    manifest = parse_project_import_manifest(manifest_bytes)
    study_digest = sha256(study_bundle).hexdigest()
    if study_digest != manifest.study_archive_sha256:
        raise ValueError("M3 study archive SHA256 differs from project import manifest")

    study, study_audit = read_physical_bundle(study_bundle)
    if study.frame.topology.project_id != manifest.project_id:
        raise ValueError("Project ID differs between import manifest and M3 study")
    expected_faces = set(range(len(study.frame.topology.excavation.vertices)))
    if {item.face_index for item in manifest.wall_faces} != expected_faces:
        raise ValueError("Project wall-face evidence must cover every M3 geometry face")

    study_stages = {item.id: item for item in study.frame.stages}
    manifest_stages = {item.stage_id: item for item in manifest.stages}
    if set(study_stages) != set(manifest_stages):
        raise ValueError("Project stage evidence IDs differ from frozen M3 stages")
    for stage_id, frozen in study_stages.items():
        imported = manifest_stages[stage_id]
        if abs(frozen.excavation_depth_m - imported.excavation_depth_m) > 1e-7:
            raise ValueError("Project stage excavation depth differs from frozen M3 stage: " + stage_id)
        if frozen.struts_installed != imported.struts_installed:
            raise ValueError("Project stage support state differs from frozen M3 stage: " + stage_id)

    expected_document_ids = {item.document_id for item in manifest.source_documents}
    if set(source_documents) != expected_document_ids:
        raise ValueError("Original project document ID set differs from manifest inventory")
    document_audits = []
    for item in manifest.source_documents:
        raw = source_documents[item.document_id]
        if not isinstance(raw, bytes):
            raise TypeError("Project source document must be supplied as raw bytes")
        digest = sha256(raw).hexdigest()
        if digest != item.sha256:
            raise ValueError("Project source document SHA256 mismatch: " + item.document_id)
        document_audits.append({
            "documentId": item.document_id,
            "fileName": item.file_name,
            "documentType": item.document_type,
            "sha256": digest,
            "byteCount": len(raw),
        })

    receipt = {
        "schemaVersion": "pitguard.m3-project-import-receipt/1",
        "projectId": manifest.project_id,
        "manifestSha256": sha256(manifest_bytes).hexdigest(),
        "studyArchiveSha256": study_digest,
        "studyInputSha256": study_audit["studySha256"],
        "sourceDocumentCount": len(document_audits),
        "sourceDocuments": document_audits,
        "wallFaceCount": len(manifest.wall_faces),
        "soilLayerCount": len(manifest.soil_layers),
        "rockLayerCount": len(manifest.rock_layers),
        "groundwaterObservationCount": len(manifest.groundwater_observations),
        "stageCount": len(manifest.stages),
        "status": "project_source_bytes_and_identity_verified_only",
        "sourceAuthenticityReviewed": False,
        "parameterDerivationPerformed": False,
        "engineeringQualified": False,
        "formalConstructionIssue": False,
    }
    return manifest, receipt
