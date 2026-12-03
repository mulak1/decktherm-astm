"""Command-line interface for DeckTherm ASTM Stage 1 and Stage 2 pipelines."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from PIL import Image
from pypdfium2 import PdfiumError
from rasterio.errors import RasterioError

from decktherm.cli_validation import parse_xy_pair
from decktherm.models import Point2D, WeatherFetchError
from decktherm.stage1_engine import run_stage1
from decktherm.stage2_engine import run_stage2


def _parse_xy_arg(raw: str) -> Point2D:
    try:
        return parse_xy_pair(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="decktherm",
        description="DeckTherm ASTM C1153 two-stage roof moisture survey pipeline",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # Stage 1 subcommand
    s1 = sub.add_parser("stage1", help="Run Stage-1 pre-ground-truth anomaly & field plan export")
    s1.add_argument("--mode", required=True, choices=("geotiff", "b-lite"))
    s1.add_argument("--input", type=Path, help="Path to 16-bit radiometric GeoTIFF (--mode geotiff)")
    s1.add_argument("--base-plan", type=Path, help="Path to roof base-plan PDF/PNG/JPG (--mode b-lite)")
    s1.add_argument("--pins-json", type=Path, help="Path to pinned IR/RGB JSON (--mode b-lite)")
    s1.add_argument("--lat", required=True, type=float, help="Site latitude (WGS84)")
    s1.add_argument("--lon", required=True, type=float, help="Site longitude (WGS84)")
    s1.add_argument("--survey-date", required=True, help="Survey date YYYY-MM-DD")
    s1.add_argument("--cad-p1", required=True, type=_parse_xy_arg, help="CAD control point 1 (x,y)")
    s1.add_argument("--cad-p2", required=True, type=_parse_xy_arg, help="CAD control point 2 (x,y)")
    s1.add_argument(
        "--img-p1",
        required=True,
        type=_parse_xy_arg,
        help="Image pixel (u,v) or CRS point 1 matching --cad-p1",
    )
    s1.add_argument(
        "--img-p2",
        required=True,
        type=_parse_xy_arg,
        help="Image pixel (u,v) or CRS point 2 matching --cad-p2",
    )
    s1.add_argument("--out-dir", required=True, type=Path, help="Output directory")
    s1.add_argument("--img-coord-space", choices=("image_pixel", "crs_xy"), default="image_pixel")
    s1.add_argument("--cad-units", choices=("ft", "m"), default="ft")
    s1.add_argument("--offline-weather", type=Path, default=None)
    s1.add_argument("--on-roof-json", type=Path, default=None)
    s1.add_argument("--survey-hour", type=int, default=None)
    s1.add_argument("--grid-spacing-ft", type=float, default=10.0)
    s1.add_argument("--roof-sqft", type=float, default=None)
    s1.add_argument(
        "--thermal-unit",
        choices=("auto", "kelvin_x100", "kelvin_x10", "celsius_x100", "kelvin", "celsius", "fahrenheit", "relative"),
        default="auto",
    )
    s1.add_argument("--strict-weather", action="store_true")

    # Stage 2 subcommand
    s2 = sub.add_parser("stage2", help="Run Stage-2 ground-truth lock and final deliverable export")
    s2.add_argument("--stage1-manifest", required=True, type=Path, help="Path to stage1_manifest.json")
    s2.add_argument("--ground-truth", required=True, type=Path, help="Path to Tramex CSV, PWA JSON, or batch-close file")
    s2.add_argument("--out-dir", required=True, type=Path, help="Output directory")
    s2.add_argument("--ibc-threshold", type=float, default=25.0, help="IBC roof recover threshold %% (default 25.0)")
    s2.add_argument("--ground-truth-format", choices=("auto", "pwa", "tramex", "batch"), default="auto")
    s2.add_argument("--on-roof-json", type=Path, default=None)
    s2.add_argument("--tramex-wet-pct", type=float, default=70.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "stage1":
            if args.mode == "geotiff" and args.input is None:
                parser.error("--input is required when --mode geotiff")
            if args.mode == "b-lite" and (args.base_plan is None or args.pins_json is None):
                parser.error("--base-plan and --pins-json are required when --mode b-lite")

            manifest = run_stage1(
                mode=args.mode,
                lat=args.lat,
                lon=args.lon,
                survey_date=args.survey_date,
                cad_p1=args.cad_p1,
                cad_p2=args.cad_p2,
                img_p1=args.img_p1,
                img_p2=args.img_p2,
                out_dir=args.out_dir,
                input_tif=args.input,
                base_plan=args.base_plan,
                pins_json=args.pins_json,
                img_coord_space=args.img_coord_space,
                cad_units=args.cad_units,
                offline_weather=args.offline_weather,
                on_roof_json=args.on_roof_json,
                survey_hour=args.survey_hour,
                grid_spacing_ft=args.grid_spacing_ft,
                roof_sqft_override=args.roof_sqft,
                thermal_unit=args.thermal_unit,
                strict_weather=args.strict_weather,
            )
            print(
                f"[stage1] mode={manifest.mode} zones={len(manifest.suspect_zones)} "
                f"pins={len(manifest.core_cut_pins)} station={manifest.weather.station_id} "
                f"out={args.out_dir}"
            )
            return 0

        if args.command == "stage2":
            s2_manifest = run_stage2(
                stage1_manifest_path=args.stage1_manifest,
                ground_truth_path=args.ground_truth,
                out_dir=args.out_dir,
                ibc_threshold_pct=args.ibc_threshold,
                ground_truth_format=args.ground_truth_format,
                on_roof_json=args.on_roof_json,
                tramex_wet_pct=args.tramex_wet_pct,
            )
            print(
                f"[stage2] wet_sqft={s2_manifest.verified_wet_sqft:.1f} "
                f"({s2_manifest.verified_wet_pct:.2f}%) "
                f"exceeds_ibc={s2_manifest.exceeds_ibc_threshold} "
                f"out={args.out_dir}"
            )
            return 0
    except (
        ValueError,
        OSError,
        WeatherFetchError,
        RasterioError,
        PdfiumError,
        Image.DecompressionBombError,
    ) as exc:
        msg = str(exc).strip() or exc.__class__.__name__
        print(f"Error: {msg}", file=sys.stderr)
        return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
