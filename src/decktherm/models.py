"""Pydantic v2 data models and ASTM C1153 Stage-1/Stage-2 domain invariants."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

STAGE1_ANOMALY_LABEL: Literal["Unverified Suspect Thermal Anomalies"] = (
    "Unverified Suspect Thermal Anomalies"
)

WET_CLAIM_REGEX = re.compile(r"\bwet[\s_-]*insulation\b", re.IGNORECASE)

CANONICAL_CLASSIFICATIONS: tuple[str, ...] = (
    "Wet",
    "Dry",
    "False Positive (Ponding)",
    "False Positive (Thermal Bridge)",
    "False Positive (Ballast)",
    "False Positive (HVAC)",
)

Stage2Classification = Literal[
    "Wet",
    "Dry",
    "False Positive (Ponding)",
    "False Positive (Thermal Bridge)",
    "False Positive (Ballast)",
    "False Positive (HVAC)",
]


class ComplianceError(ValueError):
    """Raised when an ASTM C1153 Stage-1 invariant is violated."""


class WeatherFetchError(RuntimeError):
    """Raised when strict NWS/IEM ASOS weather retrieval fails."""


def contains_wet_claim(text: str | None) -> bool:
    """Return True if text asserts 'wet insulation' (case/separator insensitive)."""
    if not text:
        return False
    return bool(WET_CLAIM_REGEX.search(text))


class Point2D(BaseModel):
    """2D point in image pixel, CRS, or CAD coordinate space."""

    x: float
    y: float


class GeoPoint(BaseModel):
    """WGS84 geographic coordinate."""

    lat: float
    lon: float


class RubberSheetTransform(BaseModel):
    """2-point 4-DOF proper similarity transform from image/CRS space to CAD space."""

    img_p1: Point2D
    img_p2: Point2D
    cad_p1: Point2D
    cad_p2: Point2D
    coord_space: Literal["image_pixel", "crs_xy"] = "image_pixel"
    scale: float
    rotation_rad: float
    rotation_deg: float
    translation_x: float
    translation_y: float
    cad_units: Literal["ft", "m"] = "ft"
    baseline_img_length: float
    baseline_cad_length: float
    rms_residual_cad: float = 0.0


class RadiometricInfo(BaseModel):
    """Metadata describing GeoTIFF radiometric decoding and area calibration."""

    dtype: str
    unit_detected: str
    calibrated: bool
    baseline_temp_c: float | None = None
    sigma_mad_c: float | None = None
    pixel_area_sqft: float
    crs_epsg_or_wkt: str | None = None
    area_source: str


class SuspectZone(BaseModel):
    """Stage-1 unverified thermal anomaly region (NEVER labeled as wet insulation)."""

    zone_id: str
    label: Literal["Unverified Suspect Thermal Anomalies"] = STAGE1_ANOMALY_LABEL
    polygon_img: list[Point2D]
    polygon_cad: list[Point2D]
    centroid_img: Point2D
    centroid_cad: Point2D
    centroid_geo: GeoPoint | None = None
    peak_img: Point2D | None = None
    peak_cad: Point2D | None = None
    area_sqft: float
    max_temp_c: float | None = None
    mean_temp_c: float | None = None
    delta_t_c: float | None = None
    z_score: float | None = None
    confidence: str = "medium"
    source_mode: Literal["geotiff", "b-lite"]
    photo_refs: list[str] = Field(default_factory=list)
    notes: str = ""

    @field_validator("notes")
    @classmethod
    def _reject_wet_claim_in_notes(cls, value: str) -> str:
        if contains_wet_claim(value):
            raise ComplianceError(
                f"Stage-1 SuspectZone notes cannot claim wet insulation: {value!r}"
            )
        return value


class DryControlZone(BaseModel):
    """Baseline dry-control roof zone used for core/Tramex comparison."""

    zone_id: str
    label: str = "Dry Control Baseline"
    polygon_img: list[Point2D]
    polygon_cad: list[Point2D]
    centroid_img: Point2D
    centroid_cad: Point2D
    centroid_geo: GeoPoint | None = None
    area_sqft: float
    mean_temp_c: float | None = None

    @field_validator("label")
    @classmethod
    def _reject_wet_claim(cls, value: str) -> str:
        if contains_wet_claim(value):
            raise ComplianceError("Stage-1 DryControlZone label cannot claim wet insulation.")
        return value


class CoreCutPin(BaseModel):
    """Physical core-cut or reference pin in the Stage-1 GPS Field Verification Plan."""

    pin_id: str
    zone_id: str
    zone_type: Literal["suspect", "dry_control"]
    img_xy: Point2D
    cad_xy: Point2D
    geo: GeoPoint | None = None
    recommended_action: str

    @field_validator("recommended_action")
    @classmethod
    def _reject_wet_claim(cls, value: str) -> str:
        if contains_wet_claim(value):
            raise ComplianceError(
                f"Stage-1 CoreCutPin action cannot claim wet insulation: {value!r}"
            )
        return value


class TramexPoint(BaseModel):
    """Bounded Tramex impedance grid sampling location."""

    point_id: str
    zone_id: str | None = None
    near_suspect_zone_id: str | None = None
    img_xy: Point2D
    cad_xy: Point2D
    geo: GeoPoint | None = None
    grid_row: int
    grid_col: int


class WeatherObservation(BaseModel):
    """Normalized hourly/SPECI METAR observation from NWS/IEM ASOS."""

    timestamp_utc: str
    tmpf: float | None = None
    dwpf: float | None = None
    relh: float | None = None
    drct: float | None = None
    wind_mph: float | None = None
    gust_mph: float | None = None
    precip_in: float | None = None
    precip_trace: bool = False
    sky_cover: str | None = None
    raw_metar: str = ""


class WeatherSummary(BaseModel):
    """ASTM C1153 weather log with explicit Nearest Station Reference & editable fields."""

    source_label: str = "Nearest Station Reference"
    fetch_status: Literal["LIVE_NWS_IEM", "LIVE_IEM_CA", "OFFLINE_FIXTURE", "FALLBACK_OFFLINE"] = (
        "LIVE_NWS_IEM"
    )
    station_id: str
    station_name: str
    distance_m: float | None = None
    bearing_deg: float | None = None
    timezone: str
    survey_date: str
    sunrise_local: str | None = None
    sunset_local: str | None = None
    recommended_window_local: dict[str, str] = Field(default_factory=dict)
    observations: list[WeatherObservation] = Field(default_factory=list)
    astm_checks: dict[str, Any] = Field(default_factory=dict)
    on_roof_editable_fields: dict[str, Any] = Field(
        default_factory=lambda: {
            "ambient_temp_f": None,
            "dew_point_f": None,
            "wind_speed_mph": None,
            "surface_dryness": "",
            "notes": "",
        }
    )


class Stage1Manifest(BaseModel):
    """Canonical Stage-1 pre-ground-truth manifest."""

    schema_version: str = "1.0"
    stage: Literal["STAGE_1_PRE_VERIFICATION"] = "STAGE_1_PRE_VERIFICATION"
    mode: Literal["geotiff", "b-lite"]
    anomaly_label: Literal["Unverified Suspect Thermal Anomalies"] = STAGE1_ANOMALY_LABEL
    project_meta: dict[str, Any] = Field(default_factory=dict)
    source_image_path: str
    rendered_base_plan_path: str | None = None
    source_width_px: int
    source_height_px: int
    total_roof_sqft: float = Field(gt=0)
    roof_outline_img: list[Point2D]
    roof_outline_cad: list[Point2D]
    weather: WeatherSummary
    suspect_zones: list[SuspectZone]
    dry_control_zones: list[DryControlZone]
    core_cut_pins: list[CoreCutPin]
    tramex_grid_points: list[TramexPoint]
    grid_spacing_ft: float = 10.0
    rubber_sheet_transform: RubberSheetTransform
    radiometric_info: RadiometricInfo | None = None
    artifacts: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _enforce_no_stage1_wet_claim(self) -> "Stage1Manifest":
        if contains_wet_claim(self.anomaly_label):
            raise ComplianceError("Stage-1 anomaly_label cannot assert wet insulation.")
        for k, v in self.project_meta.items():
            if isinstance(v, str) and contains_wet_claim(v):
                raise ComplianceError(
                    f"Stage-1 project_meta[{k!r}] cannot assert wet insulation."
                )
        for k, v in self.weather.on_roof_editable_fields.items():
            if isinstance(v, str) and contains_wet_claim(v):
                raise ComplianceError(
                    f"Stage-1 weather.on_roof_editable_fields[{k!r}] cannot assert wet insulation."
                )
        for z in self.suspect_zones:
            if contains_wet_claim(z.label) or contains_wet_claim(z.notes):
                raise ComplianceError(f"Stage-1 zone {z.zone_id} cannot assert wet insulation.")
        for p in self.core_cut_pins:
            if contains_wet_claim(p.recommended_action):
                raise ComplianceError(f"Stage-1 pin {p.pin_id} cannot assert wet insulation.")
        return self


class PinResolution(BaseModel):
    """Stage-2 verified physical ground-truth record for a pin."""

    pin_id: str
    zone_id: str | None = None
    status: Stage2Classification
    source: Literal["tramex_csv", "pwa_json", "batch_close_json"]
    moisture_reading: float | None = None
    core_photo_ref: str | None = None
    cad_xy: Point2D | None = None
    notes: str = ""


class ZoneResolution(BaseModel):
    """Stage-2 aggregated resolution for a Stage-1 suspect thermal zone."""

    zone_id: str
    status: str
    area_sqft: float
    verified_wet_sqft: float
    resolved_pin_count: int
    wet_pin_count: int
    non_wet_pin_count: int
    mixed_pins: bool = False
    polygon_cad: list[Point2D]
    polygon_img: list[Point2D]
    notes: str = ""


class Stage2Manifest(BaseModel):
    """Canonical Stage-2 ground-truth verified manifest."""

    schema_version: str = "1.0"
    stage: Literal["STAGE_2_VERIFIED"] = "STAGE_2_VERIFIED"
    stage1_manifest_path: str
    mode: Literal["geotiff", "b-lite"]
    project_meta: dict[str, Any] = Field(default_factory=dict)
    source_image_path: str
    rendered_base_plan_path: str | None = None
    source_width_px: int
    source_height_px: int
    roof_outline_img: list[Point2D]
    roof_outline_cad: list[Point2D]
    total_roof_sqft: float = Field(gt=0)
    suspect_total_sqft: float
    verified_wet_sqft: float
    verified_wet_pct: float
    ibc_threshold_pct: float = 25.0
    exceeds_ibc_threshold: bool
    recommendation: str
    dry_sqft: float = 0.0
    unresolved_suspect_sqft: float = 0.0
    unresolved_zone_ids: list[str] = Field(default_factory=list)
    false_positive_sqft_total: float = 0.0
    false_positive_breakdown_sqft: dict[str, float] = Field(default_factory=dict)
    verified_wet_zones: list[ZoneResolution] = Field(default_factory=list)
    cleared_zones: list[ZoneResolution] = Field(default_factory=list)
    unresolved_zones: list[ZoneResolution] = Field(default_factory=list)
    pin_resolutions: list[PinResolution] = Field(default_factory=list)
    dry_control_zones: list[DryControlZone] = Field(default_factory=list)
    core_cut_pins: list[CoreCutPin] = Field(default_factory=list)
    weather: WeatherSummary
    rubber_sheet_transform: RubberSheetTransform
    artifacts: dict[str, str] = Field(default_factory=dict)
