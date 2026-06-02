import argparse
import csv
import os
import sys
from datetime import date

import ee
import geopandas as gpd

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from src.processor import calculate_deforestation_gee, init_gee


FIELDNAMES = ["park_name", "year", "month", "year_month", "area_ha", "status", "message", "tiff_path"]


def month_iter(start_year, start_month, end_year, end_month):
    year = start_year
    month = start_month
    while (year < end_year) or (year == end_year and month <= end_month):
        yield year, month
        if month == 12:
            year += 1
            month = 1
        else:
            month += 1


def to_key(park_name, year_month):
    return f"{park_name}|{year_month}"


def safe_name(value):
    text = str(value).strip()
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in text)
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    cleaned = cleaned.strip("_")
    return cleaned or "aoi"


def detect_name_column(gdf):
    for candidate in ("NAME", "Distrito", "name", "district"):
        if candidate in gdf.columns:
            return candidate
    return None


def load_aoi_features(aoi_path):
    gdf = gpd.read_file(aoi_path)
    if gdf.empty:
        raise ValueError(f"AOI vazio: {aoi_path}")
    if gdf.crs is None:
        raise ValueError("AOI sem CRS. Defina um CRS valido no arquivo vetorial.")
    if str(gdf.crs) != "EPSG:4326":
        gdf = gdf.to_crs("EPSG:4326")

    name_col = detect_name_column(gdf)

    features = []
    for idx, row in gdf.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        if name_col:
            raw_name = row.get(name_col)
            park_name = str(raw_name).strip() if raw_name is not None else ""
        else:
            park_name = ""
        if not park_name:
            park_name = f"AOI_{idx + 1}"
        features.append({"park_name": park_name, "roi": ee.Geometry(geom.__geo_interface__)})

    if not features:
        raise ValueError(f"AOI sem geometrias validas: {aoi_path}")

    return gdf, features


def load_existing_rows(output_path):
    if not os.path.exists(output_path):
        return {}

    with open(output_path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return {
            to_key(row.get("park_name", "AOI"), row["year_month"]): {
                "park_name": row.get("park_name", "AOI"),
                "year": int(row["year"]),
                "month": row["month"],
                "year_month": row["year_month"],
                "area_ha": row["area_ha"],
                "status": row["status"],
                "message": row["message"],
                "tiff_path": row.get("tiff_path", ""),
            }
            for row in reader
            if row.get("year_month")
        }


def write_rows(output_path, rows_by_month):
    ordered_rows = sorted(
        rows_by_month.values(),
        key=lambda row: (row["year_month"], row["park_name"]),
    )
    with open(output_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(ordered_rows)


def summarize_rows(rows_by_month):
    rows = list(rows_by_month.values())
    success_count = sum(1 for row in rows if row["status"] == "success")
    error_count = sum(1 for row in rows if row["status"] == "error")
    total_area = sum(
        float(row["area_ha"])
        for row in rows
        if row["status"] == "success" and row["area_ha"] not in ("", None)
    )
    return success_count, error_count, total_area


def build_vector_output_path(csv_output):
    base, _ = os.path.splitext(csv_output)
    return f"{base}_summary.gpkg"


def write_summary_vector(source_gdf, rows_by_month, vector_output_path):
    name_col = detect_name_column(source_gdf)
    if name_col is None:
        source_gdf = source_gdf.copy()
        source_gdf["park_name"] = [f"AOI_{idx + 1}" for idx in range(len(source_gdf))]
    else:
        source_gdf = source_gdf.copy()
        source_gdf["park_name"] = source_gdf[name_col].astype(str).str.strip()

    summary = {}
    for row in rows_by_month.values():
        park_name = row.get("park_name", "AOI")
        park_info = summary.setdefault(
            park_name,
            {"total_area_ha": 0.0, "months_success": 0, "months_error": 0},
        )
        if row.get("status") == "success":
            park_info["months_success"] += 1
            area = row.get("area_ha")
            if area not in ("", None):
                park_info["total_area_ha"] += float(area)
        elif row.get("status") == "error":
            park_info["months_error"] += 1

    dissolved = source_gdf[["park_name", "geometry"]].dissolve(by="park_name", as_index=False)
    dissolved["total_area_ha"] = dissolved["park_name"].map(
        lambda name: summary.get(name, {}).get("total_area_ha", 0.0)
    )
    dissolved["months_success"] = dissolved["park_name"].map(
        lambda name: summary.get(name, {}).get("months_success", 0)
    )
    dissolved["months_error"] = dissolved["park_name"].map(
        lambda name: summary.get(name, {}).get("months_error", 0)
    )

    os.makedirs(os.path.dirname(vector_output_path), exist_ok=True)
    dissolved.to_file(vector_output_path, driver="GPKG")


def main():
    parser = argparse.ArgumentParser(description="Generate monthly deforestation report for an AOI.")
    parser.add_argument("--aoi", required=True, help="Path to AOI vector file.")
    parser.add_argument("--start-year", type=int, default=2025)
    parser.add_argument("--start-month", type=int, default=1)
    parser.add_argument("--end-year", type=int)
    parser.add_argument("--end-month", type=int)
    parser.add_argument("--output", required=True, help="Output CSV path.")
    parser.add_argument("--vector-output", help="Optional summary vector output (GPKG).")
    parser.add_argument("--tiff-dir", help="Optional folder to store monthly deforestation TIFF files.")
    parser.add_argument("--tiff-scale", type=int, default=30, help="Pixel scale for TIFF exports (default: 30).")
    args = parser.parse_args()

    today = date.today()
    end_year = args.end_year or today.year
    end_month = args.end_month or today.month

    init_gee()
    source_gdf, features = load_aoi_features(args.aoi)
    vector_output_path = args.vector_output or build_vector_output_path(args.output)
    tiff_root = args.tiff_dir
    if tiff_root:
        os.makedirs(tiff_root, exist_ok=True)

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    rows_by_month = load_existing_rows(args.output)

    for year, month in month_iter(args.start_year, args.start_month, end_year, end_month):
        year_month = f"{year}-{month:02d}"
        for feature in features:
            park_name = feature["park_name"]
            key = to_key(park_name, year_month)

            existing_row = rows_by_month.get(key)
            needs_tiff_export = bool(tiff_root)
            has_existing_tiff = bool(existing_row and existing_row.get("tiff_path") and os.path.exists(existing_row["tiff_path"]))

            if existing_row and existing_row.get("status") == "success" and (not needs_tiff_export or has_existing_tiff):
                print(f"Skipping {year_month} / {park_name}; already completed.")
                continue

            print(f"Processing {year_month} / {park_name}...")
            try:
                tiff_path = ""
                if tiff_root:
                    park_folder = safe_name(park_name)
                    month_folder = safe_name(year_month)
                    export_dir = os.path.join(tiff_root, month_folder, park_folder)
                else:
                    export_dir = None

                result = calculate_deforestation_gee(
                    feature["roi"],
                    month,
                    year,
                    export_change_map=bool(tiff_root),
                    export_dir=export_dir,
                    export_timestamped=False,
                    export_scale=args.tiff_scale,
                )
                tiff_path = result.get("change_map_path") or ""

                rows_by_month[key] = {
                    "park_name": park_name,
                    "year": year,
                    "month": f"{month:02d}",
                    "year_month": year_month,
                    "area_ha": float(result.get("area_ha", 0) or 0),
                    "status": result.get("status", "unknown"),
                    "message": result.get("message", ""),
                    "tiff_path": tiff_path,
                }
            except BaseException as exc:
                rows_by_month[key] = {
                    "park_name": park_name,
                    "year": year,
                    "month": f"{month:02d}",
                    "year_month": year_month,
                    "area_ha": "",
                    "status": "error",
                    "message": f"{type(exc).__name__}: {exc}",
                    "tiff_path": existing_row.get("tiff_path", "") if existing_row else "",
                }
            finally:
                write_rows(args.output, rows_by_month)

    success_count, error_count, total_area = summarize_rows(rows_by_month)
    write_summary_vector(source_gdf, rows_by_month, vector_output_path)
    print(f"Completed. Success={success_count} Error={error_count}")
    if success_count:
        print(f"Total area (ha): {total_area:.2f}")
    print(args.output)
    print(vector_output_path)


if __name__ == "__main__":
    main()