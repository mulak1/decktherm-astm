# DeckTherm ASTM — Concierge ASTM C1153 Pipeline

Two-stage ASTM C1153 commercial flat-roof infrared moisture survey pipeline supporting:
- **Path (a) Radiometric GeoTIFFs**: 16-bit Kelvin×100, Celsius×100, Kelvin×10, float32 °C/°F/K, and uncalibrated relative $\Delta T$ fallback via `rasterio` + `scikit-image`.
- **Path (b-lite) Roof Plan + Pinned IR/RGB Pairs**: Poppler-free `.pdf` rendering (`pypdfium2`) or `.png`/`.jpg` base plans paired with pinned handheld/drone IR+RGB photos (strictly excluding custom night-TPO RGB/thermal SfM co-registration).

## ASTM C1153 Two-Stage Compliance Model

1. **Stage 1 (`stage1`) — Pre-Ground-Truth Field Plan**
   - Strictly labels thermal masks as **`"Unverified Suspect Thermal Anomalies"`** and **never** emits `"Wet Insulation"` or an `IR_VERIFIED_WET` CAD layer prior to physical core/impedance verification.
   - Fetches nearest NWS/IEM ASOS airport station weather logs (filtering out `HADS`, `APRSWXNET`, and hydro gauges), explicitly labeled **`"Nearest Station Reference"`** beside blank editable on-roof fields (`ambient_temp_f`, `dew_point_f`, `wind_speed_mph`, `surface_dryness`).
   - Evaluates ASTM C1153 survey-window checks using `astral` sunset times (1–4h post-sunset, daytime solar load, 24h prior precipitation, wind <= 15 mph, dew-point spread).
   - Exports `stage1_manifest.json`, `stage1_field_plan.json`, `stage1_field_plan.csv`, `stage1_field_plan.dxf` (`ROOF_OUTLINE`, `IR_SUSPECT`, `CORE_CUT_PINS`, `DRY_CONTROL`), and `stage1_appendix_b.docx`.

2. **Stage 2 (`stage2`) — Ground-Truth Verification & Deliverables**
   - Auto-detects and ingests ground-truth inputs from **(1)** offline PWA JSON taps, **(2)** Tramex Meters App CSV exports, or **(3)** 2-minute desktop batch-close JSON/CSV files.
   - Enforces the 6 canonical classifications:
     `Wet`, `Dry`, `False Positive (Ponding)`, `False Positive (Thermal Bridge)`, `False Positive (Ballast)`, `False Positive (HVAC)`.
   - Excludes `Dry`, all `False Positive (...)`, and unresolved zones from `verified_wet_sqft`, computing `verified_wet_pct` against a configurable IBC threshold (default `25.0%`).
   - Exports `stage2_manifest.json`, `deliverable_aligned.dxf` (adding `IR_VERIFIED_WET`), `deliverable_appendix_b.docx`, and `deliverable_client_report.pdf`.

## Setup (`uv`)

```bash
cd /Users/kadermula/Downloads/Ideas/decktherm-astm
uv venv
uv pip install -e ".[dev]"
```

## CLI Usage

### Stage 1 — Path (a) GeoTIFF
```bash
uv run --project /Users/kadermula/Downloads/Ideas/decktherm-astm python -m decktherm stage1 \
  --mode geotiff \
  --input tests/fixtures/sample_roof_kelvin100.tif \
  --lat 41.8781 --lon -87.6298 --survey-date 2025-10-15 \
  --cad-p1 0,0 --cad-p2 200,150 \
  --img-p1 0,300 --img-p2 400,0 \
  --out-dir outputs/stage1_geo
```

### Stage 1 — Path (b-lite) Roof PDF/PNG + Pinned Photos
```bash
uv run --project /Users/kadermula/Downloads/Ideas/decktherm-astm python -m decktherm stage1 \
  --mode b-lite \
  --base-plan tests/fixtures/sample_base_plan.pdf \
  --pins-json tests/fixtures/sample_pins_blite.json \
  --lat 41.8781 --lon -87.6298 --survey-date 2025-10-15 \
  --cad-p1 0,0 --cad-p2 280,200 \
  --img-p1 50,550 --img-p2 750,50 \
  --out-dir outputs/stage1_blite
```

### Stage 2 — Ground-Truth Resolution & Deliverables
```bash
uv run --project /Users/kadermula/Downloads/Ideas/decktherm-astm python -m decktherm stage2 \
  --stage1-manifest outputs/stage1_geo/stage1_manifest.json \
  --ground-truth tests/fixtures/tramex_export.csv \
  --ibc-threshold 25.0 \
  --out-dir outputs/stage2_geo
```

## CAD & Weather Conventions

- **2-Point Rubber-Sheet Alignment**: Image pixel coordinates `(u, v)` are left-handed (`v` increases downward) and internally normalized to `(u, -v)` before computing the 4-DOF proper similarity transform into right-handed CAD `(x, y)` feet (`$INSUNITS = FT`), preventing mirrored DXF output. Pass `--img-coord-space crs_xy` if supplying right-handed CRS coordinates directly.
- **NWS + IEM ASOS Weather**: Stations are filtered strictly for 4-character ICAO ASOS/AWOS stations (`HADS` / `APRSWXNET` / hydro gauges excluded) and queried via IEM `report_type=3,4` with exclusive `day2` offset, `T` trace precipitation handling, `M` missing value handling, and `1.15078` kt-to-mph wind conversion.

## Running Tests

```bash
# Offline unit & integration suite (default)
uv run --project /Users/kadermula/Downloads/Ideas/decktherm-astm pytest -v -m "not live_network"

# Live NWS + IEM ASOS verification test
uv run --project /Users/kadermula/Downloads/Ideas/decktherm-astm pytest -v -m live_network
```
