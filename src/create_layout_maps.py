import argparse
import csv
import os
import re
from datetime import datetime
from pathlib import Path
from io import BytesIO

import geopandas as gpd
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.features import shapes
import requests
from shapely.geometry import shape
from matplotlib.gridspec import GridSpec
from matplotlib.patches import Patch
from rasterio.plot import show

from PIL import Image


MONTH_PATTERN = re.compile(r"^\d{4}-\d{2}$")


def add_basemap(ax, bounds):
    minx, miny, maxx, maxy = bounds
    url = "https://services.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
    params = {
        "bbox": f"{minx},{miny},{maxx},{maxy}",
        "bboxSR": 4326,
        "imageSR": 4326,
        "size": "1400,1000",
        "format": "jpg",
        "f": "image",
    }
    try:
        response = requests.get(url, params=params, timeout=25)
        response.raise_for_status()
        img = Image.open(BytesIO(response.content)).convert("RGB")
        ax.imshow(np.asarray(img), extent=[minx, maxx, miny, maxy], origin="upper", zorder=0)
        return True
    except Exception:
        return False


def list_month_dirs(tiff_root: Path):
    month_dirs = [p for p in tiff_root.iterdir() if p.is_dir() and MONTH_PATTERN.match(p.name)]
    return sorted(month_dirs, key=lambda p: p.name)


def list_park_tiffs(month_dir: Path):
    month_token = month_dir.name.replace("-", "_")
    rows = []
    for park_dir in sorted(month_dir.iterdir(), key=lambda p: p.name):
        if not park_dir.is_dir():
            continue
        tif_path = park_dir / f"change_map_{month_token}.tif"
        if tif_path.exists():
            rows.append((park_dir.name, tif_path))
    return rows


def load_stats(csv_path: Path):
    stats = {}
    cumulative = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("status") != "success":
                continue
            park = row["park_name"]
            ym = row["year_month"]
            area_ha = float(row.get("area_ha", 0.0) or 0.0)
            cumulative.setdefault(park, 0.0)
            cumulative[park] += area_ha
            stats[(park, ym)] = {
                "area_ha": area_ha,
                "cumulative_ha": cumulative[park],
            }
    return stats


def month_label(ym: str):
    dt = datetime.strptime(ym, "%Y-%m")
    return dt.strftime("%B %Y")


def render_layout(
    parks_gdf,
    park_name: str,
    ym: str,
    tif_path: Path,
    stat_row: dict,
    park_area_ha: float,
    output_path: Path,
    use_basemap: bool,
    dpi: int = 180,
):
    fig = plt.figure(figsize=(14, 8), dpi=dpi, constrained_layout=True)
    gs = GridSpec(1, 2, width_ratios=[2.2, 1.0], wspace=0.02)
    ax_map = fig.add_subplot(gs[0, 0])
    ax_info = fig.add_subplot(gs[0, 1])

    selected = parks_gdf[parks_gdf["NAME"] == park_name]
    if selected.empty:
        selected = parks_gdf

    minx, miny, maxx, maxy = selected.total_bounds
    pad_x = (maxx - minx) * 0.10
    pad_y = (maxy - miny) * 0.10
    ax_map.set_xlim(minx - pad_x, maxx + pad_x)
    ax_map.set_ylim(miny - pad_y, maxy + pad_y)

    if use_basemap:
        added = add_basemap(ax_map, (minx - pad_x, miny - pad_y, maxx + pad_x, maxy + pad_y))
        if not added:
            ax_map.set_facecolor("#e6eef3")

    parks_gdf.plot(ax=ax_map, color="#d3d3d3", edgecolor="#555555", linewidth=0.8, alpha=0.55, zorder=1)

    selected.boundary.plot(ax=ax_map, color="black", linewidth=2.0, zorder=4)

    for _, row in parks_gdf.iterrows():
        pt = row.geometry.representative_point()
        ax_map.text(
            pt.x,
            pt.y,
            str(row["NAME"]),
            fontsize=8,
            ha="center",
            va="center",
            color="black",
            bbox={"facecolor": "white", "alpha": 0.7, "edgecolor": "none", "pad": 1.2},
            zorder=5,
        )

    with rasterio.open(tif_path) as src:
        arr = src.read(1, masked=True)
        defor = np.ma.masked_where(arr != 1, arr)
        defor_pixels = int(np.sum(~defor.mask)) if hasattr(defor, "mask") else 0
        if defor_pixels > 0:
            # Strong red raster overlay for quick visual detection of change sites.
            show(defor, transform=src.transform, ax=ax_map, cmap="Reds", vmin=1, vmax=1, zorder=3)

            # Convert change pixels to polygons so change locations are explicit on the map.
            defor_mask = (~defor.mask).astype(np.uint8)
            geom_gen = (
                shape(geom)
                for geom, value in shapes(defor_mask, mask=defor_mask == 1, transform=src.transform)
                if value == 1
            )
            change_polygons = gpd.GeoDataFrame(geometry=list(geom_gen), crs=src.crs)
            if not change_polygons.empty:
                if change_polygons.crs is not None and change_polygons.crs != parks_gdf.crs:
                    change_polygons = change_polygons.to_crs(parks_gdf.crs)
                change_polygons.plot(
                    ax=ax_map,
                    facecolor="#ff0000",
                    edgecolor="#7f0000",
                    linewidth=0.35,
                    alpha=0.9,
                    zorder=6,
                )

    ax_map.set_xlabel("Longitude")
    ax_map.set_ylabel("Latitude")
    ax_map.set_title(f"Monthly Deforestation Layout - {park_name} ({ym})", fontsize=13)

    legend = [
        Patch(facecolor="#d3d3d3", edgecolor="#555555", label="Non-deforestation"),
        Patch(facecolor="#e31a1c", edgecolor="#e31a1c", label="Deforestation"),
    ]
    ax_map.legend(handles=legend, loc="lower left", framealpha=0.95)

    area_ha = float(stat_row.get("area_ha", 0.0))
    cumulative_ha = float(stat_row.get("cumulative_ha", area_ha))
    pct = (area_ha / park_area_ha * 100.0) if park_area_ha > 0 else 0.0

    ax_info.axis("off")
    info_lines = [
        "DEFORESTATION STATISTICS",
        "",
        f"Park: {park_name}",
        f"Time: {month_label(ym)}",
        f"Year-Month: {ym}",
        "",
        f"Monthly deforestation: {area_ha:,.2f} ha",
        f"Cumulative deforestation: {cumulative_ha:,.2f} ha",
        f"Park area: {park_area_ha:,.2f} ha",
        f"Monthly rate in park: {pct:.4f}%",
        f"Deforestation pixels: {defor_pixels:,}",
        f"Detected sites: {'Yes' if defor_pixels > 0 else 'No'}",
        "",
        "Symbology:",
        "Light grey = non-deforestation",
        "Red = deforestation",
        "",
        "Source: Sentinel-2 NDVI change",
        "Method: monthly NDVI drop threshold",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
    ]
    ax_info.text(
        0.02,
        0.98,
        "\n".join(info_lines),
        va="top",
        ha="left",
        fontsize=10,
        linespacing=1.45,
        family="DejaVu Sans",
        bbox={"facecolor": "#f7f7f7", "edgecolor": "#cccccc", "boxstyle": "round,pad=0.6"},
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, format="jpeg", dpi=dpi, bbox_inches="tight")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description="Create layout JPEG maps for every monthly TIFF.")
    parser.add_argument("--tiff-root", default="results/monthly_tiff_parks", help="Monthly TIFF root folder")
    parser.add_argument("--parks", default="data/aoi/parks_limpopo_banhine_zinave.gpkg", help="Parks boundary file")
    parser.add_argument(
        "--stats-csv",
        default="results/monthly_deforestation_parks_by_name_2025_01_to_2026_05.csv",
        help="CSV with monthly area statistics",
    )
    parser.add_argument("--output-dir", default="layout", help="Output folder for layout JPEGs")
    parser.add_argument("--no-basemap", action="store_true", help="Disable basemap tiles")
    args = parser.parse_args()

    tiff_root = Path(args.tiff_root)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    parks_gdf = gpd.read_file(args.parks)
    if parks_gdf.crs is None:
        raise ValueError("Parks layer has no CRS")
    if str(parks_gdf.crs) != "EPSG:4326":
        parks_gdf = parks_gdf.to_crs("EPSG:4326")

    parks_equal_area = parks_gdf.to_crs("EPSG:6933")
    area_lookup = {}
    for idx, row in parks_gdf.iterrows():
        area_ha = parks_equal_area.loc[idx].geometry.area / 10000.0
        area_lookup[str(row["NAME"])] = float(area_ha)

    stats = load_stats(Path(args.stats_csv))

    generated = 0
    for month_dir in list_month_dirs(tiff_root):
        ym = month_dir.name
        for park_name, tif_path in list_park_tiffs(month_dir):
            stat_row = stats.get((park_name, ym), {"area_ha": 0.0, "cumulative_ha": 0.0})
            out_file = output_dir / ym / park_name / f"layout_{park_name}_{ym}.jpg"
            render_layout(
                parks_gdf=parks_gdf,
                park_name=park_name,
                ym=ym,
                tif_path=tif_path,
                stat_row=stat_row,
                park_area_ha=area_lookup.get(park_name, 0.0),
                output_path=out_file,
                use_basemap=not args.no_basemap,
            )
            generated += 1
            print(f"Created {out_file}")

    print(f"Total JPEG layouts generated: {generated}")


if __name__ == "__main__":
    main()