"""Deterministic synthetic fixture generator for DeckTherm ASTM M1 tests."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import rasterio
from PIL import Image, ImageDraw
from rasterio.crs import CRS
from rasterio.transform import from_origin
from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas as rl_canvas

FIXTURE_DIR = Path(__file__).resolve().parent


def generate_geotiffs() -> None:
    # 1. sample_roof_kelvin100.tif: 400x300 uint16 K*100, EPSG:32616 (0.5m px)
    # S-01 (upper): 90x240 = 21,600 px = 18.0% of 120,000 px
    # S-02 (lower): 90x160 = 14,400 px = 12.0% of 120,000 px
    h, w = 300, 400
    arr_k100 = np.full((h, w), 28815, dtype=np.uint16)  # 15.0 C background
    arr_k100[35:125, 45:285] = 29365  # ~20.5 C (S-01, 18%)
    arr_k100[170:260, 150:310] = 29465  # ~21.5 C (S-02, 12%)

    transform = from_origin(447500.0, 4636500.0, 0.5, 0.5)
    with rasterio.open(
        FIXTURE_DIR / "sample_roof_kelvin100.tif",
        "w",
        driver="GTiff",
        height=h,
        width=w,
        count=1,
        dtype="uint16",
        crs=CRS.from_epsg(32616),
        transform=transform,
    ) as dst:
        dst.write(arr_k100, 1)

    # 2. sample_roof_celsius100.tif: uint16 C*100 (15.0 C bg, 20.5 C hot zone)
    arr_c100 = np.full((200, 240), 1500, dtype=np.uint16)
    arr_c100[40:100, 50:150] = 2050
    with rasterio.open(
        FIXTURE_DIR / "sample_roof_celsius100.tif",
        "w",
        driver="GTiff",
        height=200,
        width=240,
        count=1,
        dtype="uint16",
        crs=CRS.from_epsg(32616),
        transform=transform,
        nodata=0,
    ) as dst:
        dst.update_tags(UNITS="celsius_x100")
        dst.write(arr_c100, 1)

    # 3. sample_roof_float32.tif: unprojected relative DN (no CRS)
    rng = np.random.default_rng(42)
    arr_rel = rng.normal(loc=1000.0, scale=12.0, size=(180, 240)).astype(np.float32)
    arr_rel[35:85, 45:130] = 1120.0
    with rasterio.open(
        FIXTURE_DIR / "sample_roof_float32.tif",
        "w",
        driver="GTiff",
        height=180,
        width=240,
        count=1,
        dtype="float32",
    ) as dst:
        dst.write(arr_rel, 1)


def generate_blite_assets() -> None:
    # Base plan PNG (800x600) with roof rectangle (50,50)-(750,550)
    png_path = FIXTURE_DIR / "sample_base_plan.png"
    img = Image.new("RGB", (800, 600), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([50, 50, 750, 550], outline=(15, 23, 42), width=4)
    for x in range(150, 750, 100):
        draw.line([(x, 50), (x, 550)], fill=(226, 232, 240), width=1)
    for y in range(150, 550, 100):
        draw.line([(50, y), (750, y)], fill=(226, 232, 240), width=1)
    draw.rectangle([500, 90, 580, 150], outline=(100, 116, 139), width=2)
    draw.text((512, 112), "RTU-1", fill=(51, 65, 85))
    draw.text((62, 62), "COMMERCIAL ROOF BASE PLAN (BLDG-A)", fill=(15, 23, 42))
    img.save(png_path)

    # Base plan PDF (800x600 pt) via ReportLab
    pdf_path = FIXTURE_DIR / "sample_base_plan.pdf"
    c = rl_canvas.Canvas(str(pdf_path), pagesize=(800, 600))
    c.setStrokeColor(HexColor("#0F172A"))
    c.setLineWidth(3)
    c.rect(50, 50, 700, 500)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(65, 520, "COMMERCIAL ROOF BASE PLAN — BLDG A (UN-GEOREFERENCED CAD)")
    c.setStrokeColor(HexColor("#94A3B8"))
    c.setLineWidth(1)
    c.rect(500, 450, 80, 60)
    c.setFont("Helvetica", 10)
    c.drawString(520, 475, "RTU-1")
    c.showPage()
    c.save()

    # Paired IR & RGB photos (2 pairs)
    for idx in (1, 2):
        ir = Image.new("RGB", (320, 240), (35, 18, 72))
        d_ir = ImageDraw.Draw(ir)
        d_ir.ellipse([70, 50, 240, 185], fill=(250, 165, 32))
        d_ir.text((12, 12), f"FLIR IR PAIR #{idx}", fill=(255, 255, 255))
        ir.save(FIXTURE_DIR / f"sample_ir_photo_{idx}.png")

        rgb = Image.new("RGB", (320, 240), (195, 200, 206))
        d_rgb = ImageDraw.Draw(rgb)
        d_rgb.rectangle([40, 40, 280, 200], outline=(100, 116, 139), width=3)
        d_rgb.text((12, 12), f"RGB CONTEXT PAIR #{idx}", fill=(15, 23, 42))
        rgb.save(FIXTURE_DIR / f"sample_rgb_photo_{idx}.png")

    pins_payload = {
        "project_meta": {
            "project_name": "Midwest Logistics Center — Redacted Roof B",
            "camera_model": "FLIR E8xt",
            "emissivity": 0.95,
        },
        "base_plan_page": 0,
        "cad_units": "ft",
        "roof_outline_img": [[50, 50], [750, 50], [750, 550], [50, 550]],
        "total_roof_sqft": 56000.0,
        "suspect_pins": [
            {
                "zone_id": "S-01",
                "u": 240.0,
                "v": 220.0,
                "polygon_img": [[170, 160], [310, 160], [310, 280], [170, 280]],
                "approx_sqft": 9520.0,
                "ir_image_path": "sample_ir_photo_1.png",
                "rgb_image_path": "sample_rgb_photo_1.png",
                "max_temp_c": 26.8,
                "ambient_or_ref_temp_c": 21.4,
                "notes": "Warm thermal signature near west parapet scupper",
            },
            {
                "zone_id": "S-02",
                "u": 540.0,
                "v": 340.0,
                "approx_sqft": 3200.0,
                "ir_image_path": "sample_ir_photo_2.png",
                "rgb_image_path": "sample_rgb_photo_2.png",
                "max_temp_c": 24.9,
                "ambient_or_ref_temp_c": 21.4,
                "notes": "Elevated signature adjacent to RTU-1 curb",
            },
        ],
        "dry_control_pins": [
            {"zone_id": "DC-01", "u": 140.0, "v": 460.0, "approx_sqft": 120.0, "mean_temp_c": 21.2},
            {"zone_id": "DC-02", "u": 650.0, "v": 460.0, "approx_sqft": 120.0, "mean_temp_c": 21.3},
        ],
    }
    (FIXTURE_DIR / "sample_pins_blite.json").write_text(
        json.dumps(pins_payload, indent=2), encoding="utf-8"
    )


def generate_weather_fixtures() -> None:
    # 1. Chicago clear night (2025-10-15, sunset ~18:08 CDT = 23:08 UTC)
    chi_bundle = {
        "nws_points": {"properties": {"timeZone": "America/Chicago"}},
        "nws_stations": {
            "features": [
                {
                    "properties": {
                        "stationIdentifier": "KMDW",
                        "name": "Chicago, Chicago Midway Airport",
                        "provider": "ASOS-HFM",
                        "distance": {"unitCode": "wmoUnit:m", "value": 15409.8},
                    },
                    "geometry": {"coordinates": [-87.7522, 41.7868]},
                }
            ]
        },
        "iem_csv": "\n".join([
            "station,valid,tmpf,dwpf,relh,drct,sknt,gust,p01i,skyc1,skyc2,skyc3,skyc4,vsby,metar",
            "MDW,2025-10-15 14:53,58.00,44.00,59.7,180.0,8.00,M,0.00,CLR,M,M,M,10.0,KMDW 151453Z 18008KT 10SM CLR",
            "MDW,2025-10-15 17:53,64.00,45.00,50.0,190.0,9.00,M,0.00,FEW,M,M,M,10.0,KMDW 151753Z 19009KT 10SM FEW250",
            "MDW,2025-10-15 20:53,66.00,46.00,48.5,190.0,8.00,M,0.00,CLR,M,M,M,10.0,KMDW 152053Z 19008KT 10SM CLR",
            "MDW,2025-10-16 00:53,59.00,46.00,62.0,170.0,6.00,M,0.00,CLR,M,M,M,10.0,KMDW 160053Z 17006KT 10SM CLR",
            "MDW,2025-10-16 02:53,56.00,45.00,66.5,160.0,5.00,M,0.00,CLR,M,M,M,10.0,KMDW 160253Z 16005KT 10SM CLR",
        ]),
    }
    (FIXTURE_DIR / "weather_chicago_clear.json").write_text(
        json.dumps(chi_bundle, indent=2), encoding="utf-8"
    )

    # 2. SF rainy/windy with SFOC1 HADS first, T trace, M missing, OVC in skyc3
    sf_bundle = {
        "nws_points": {"properties": {"timeZone": "America/Los_Angeles"}},
        "nws_stations": {
            "features": [
                {
                    "properties": {
                        "stationIdentifier": "SFOC1",
                        "name": "San Francisco Hydro Gauge",
                        "provider": "HADS",
                        "distance": {"unitCode": "wmoUnit:m", "value": 1531.86},
                    },
                    "geometry": {"coordinates": [-122.41, 37.78]},
                },
                {
                    "properties": {
                        "stationIdentifier": "D3169",
                        "name": "Citizen Weather Station",
                        "provider": "APRSWXNET",
                        "distance": {"unitCode": "wmoUnit:m", "value": 4200.0},
                    },
                    "geometry": {"coordinates": [-122.42, 37.76]},
                },
                {
                    "properties": {
                        "stationIdentifier": "KSFO",
                        "name": "San Francisco International Airport",
                        "provider": "ASOS-HFM",
                        "distance": {"unitCode": "wmoUnit:m", "value": 17445.91},
                    },
                    "geometry": {"coordinates": [-122.375, 37.6188]},
                },
            ]
        },
        "iem_csv": "\n".join([
            "station,valid,tmpf,dwpf,relh,drct,sknt,gust,p01i,skyc1,skyc2,skyc3,skyc4,vsby,metar",
            "SFO,2025-11-13 18:56,60.00,56.00,86.5,220.0,14.00,20.00,T,FEW,SCT,OVC,M,8.0,KSFO 131856Z 22014G20KT FEW012 SCT020 OVC026",
            "SFO,2025-11-13 21:56,59.00,57.00,93.0,230.0,16.00,26.00,0.12,BKN,OVC,M,M,5.0,KSFO 132156Z 23016G26KT +RA BKN010 OVC018",
            "SFO,2025-11-14 02:56,56.00,55.00,96.5,240.0,15.00,22.00,0.06,OVC,M,M,M,6.0,KSFO 140256Z 24015G22KT RA OVC012",
            "SFO,2025-11-14 04:56,55.00,54.00,96.5,230.0,14.00,M,0.00,BKN,M,M,M,9.0,KSFO 140456Z 23014KT BKN015",
        ]),
    }
    (FIXTURE_DIR / "weather_sf_rain_windy.json").write_text(
        json.dumps(sf_bundle, indent=2), encoding="utf-8"
    )


def generate_ground_truth_fixtures() -> None:
    # 1. Tramex Meters CSV export (S-01 Wet -> 18% < 25%; S-02 False Positive Ponding)
    with (FIXTURE_DIR / "tramex_export.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["Point_ID", "Zone_ID", "Moisture_Pct", "Status", "Notes"])
        writer.writerow(["CC-01", "S-01", "84.5", "Wet", "Saturated polyiso core confirmed"])
        writer.writerow(["CC-06", "S-02", "22.0", "False Positive (Ponding)", "Standing water in low bay"])
        writer.writerow(["DC-01", "DC-01", "14.2", "Dry", "Dry baseline verified"])

    # 2. Offline PWA JSON taps
    pwa_payload = {
        "source": "pwa_offline_field_app",
        "taps": [
            {"pin_id": "CC-01", "zone_id": "S-01", "classification": "Wet", "tramex_pct": 88.0, "timestamp": "2025-10-16T14:12:00Z", "notes": "Wet core cut"},
            {"pin_id": "CC-06", "zone_id": "S-02", "classification": "False Positive (HVAC)", "tramex_pct": 18.0, "timestamp": "2025-10-16T14:25:00Z", "notes": "RTU exhaust plume"},
            {"pin_id": "DC-01", "zone_id": "DC-01", "classification": "Dry", "tramex_pct": 12.0, "timestamp": "2025-10-16T14:30:00Z"},
        ],
    }
    (FIXTURE_DIR / "pwa_taps.json").write_text(json.dumps(pwa_payload, indent=2), encoding="utf-8")

    # 3. 2-min desktop batch-close JSON (Both S-01 & S-02 Wet -> 30% > 25% IBC)
    batch_full = {
        "pins": [
            {"pin_id": "CC-01", "zone_id": "S-01", "classification": "Wet", "notes": "Core photo #1 wet"},
            {"pin_id": "CC-06", "zone_id": "S-02", "classification": "Wet", "notes": "Core photo #2 wet"},
        ]
    }
    (FIXTURE_DIR / "batch_close.json").write_text(json.dumps(batch_full, indent=2), encoding="utf-8")

    # 4. Partial batch-close JSON (only S-01 Wet, S-02 left unresolved!)
    batch_partial = {
        "resolutions": {
            "S-01": "Wet",
        }
    }
    (FIXTURE_DIR / "batch_close_partial.json").write_text(json.dumps(batch_partial, indent=2), encoding="utf-8")


def main() -> None:
    generate_geotiffs()
    generate_blite_assets()
    generate_weather_fixtures()
    generate_ground_truth_fixtures()
    print(f"Generated fixtures in {FIXTURE_DIR}")


if __name__ == "__main__":
    main()
