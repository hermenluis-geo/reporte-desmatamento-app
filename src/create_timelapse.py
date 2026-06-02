import argparse
import csv
import os
import re
from io import BytesIO
from pathlib import Path

import geopandas as gpd
import imageio.v2 as imageio
import matplotlib.pyplot as plt
import numpy as np
import rasterio
import requests
from matplotlib.gridspec import GridSpec
from rasterio.features import shapes
from matplotlib.patches import Patch
from rasterio.plot import show
from PIL import Image
from shapely.geometry import shape

# Force PROJ to use the virtual environment data directory to avoid conflicts
# with system installations (e.g., PostGIS-provided proj.db on Windows PATH).
_proj_dir = Path(__file__).resolve().parents[1] / ".venv" / "Lib" / "site-packages" / "pyproj" / "proj_dir" / "share" / "proj"
if _proj_dir.exists():
    os.environ["PROJ_DATA"] = str(_proj_dir)
    os.environ["PROJ_LIB"] = str(_proj_dir)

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


def read_month_park_tiffs(month_dir: Path):
    park_tiffs = {}
    month_token = month_dir.name.replace("-", "_")
    for park_dir in month_dir.iterdir():
        if not park_dir.is_dir():
            continue
        tif = park_dir / f"change_map_{month_token}.tif"
        if tif.exists():
            park_tiffs[park_dir.name] = tif
    return park_tiffs


def load_stats(stats_csv: Path):
    by_month = {}
    by_month_park = {}
    cumulative = {}
    with stats_csv.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if row.get("status") != "success":
                continue
            ym = row["year_month"]
            park = row["park_name"]
            area_ha = float(row.get("area_ha", 0.0) or 0.0)
            by_month[ym] = by_month.get(ym, 0.0) + area_ha
            by_month_park.setdefault(ym, {})
            by_month_park[ym][park] = area_ha
            cumulative[ym] = cumulative.get(ym, 0.0) + area_ha

    running = 0.0
    cumulative_by_month = {}
    for ym in sorted(by_month.keys()):
        running += by_month[ym]
        cumulative_by_month[ym] = running

    return by_month, by_month_park, cumulative_by_month


def render_frame(
    parks_gdf,
    month_label: str,
    park_tiffs: dict,
    month_total: float,
    cumulative_total: float,
    per_park: dict,
    use_basemap: bool,
    dpi: int = 160,
):
    fig = plt.figure(figsize=(13, 8), dpi=dpi)
    gs = GridSpec(1, 2, width_ratios=[2.15, 1.0], wspace=0.03)
    ax = fig.add_subplot(gs[0, 0])
    ax_info = fig.add_subplot(gs[0, 1])

    minx, miny, maxx, maxy = parks_gdf.total_bounds
    pad_x = (maxx - minx) * 0.05
    pad_y = (maxy - miny) * 0.05
    ax.set_xlim(minx - pad_x, maxx + pad_x)
    ax.set_ylim(miny - pad_y, maxy + pad_y)

    if use_basemap:
        added = add_basemap(ax, (minx - pad_x, miny - pad_y, maxx + pad_x, maxy + pad_y))
        if not added:
            ax.set_facecolor("#e6eef3")

    parks_gdf.boundary.plot(ax=ax, color="black", linewidth=1.2, zorder=4)
    parks_gdf.plot(ax=ax, color="#d3d3d3", edgecolor="black", linewidth=1.2, alpha=0.55, zorder=1)

    for _, row in parks_gdf.iterrows():
        centroid = row.geometry.representative_point()
        ax.text(
            centroid.x,
            centroid.y,
            str(row["NAME"]),
            fontsize=9,
            ha="center",
            va="center",
            color="black",
            bbox={"facecolor": "white", "alpha": 0.7, "edgecolor": "none", "pad": 1.5},
            zorder=5,
        )

    for _, tif_path in park_tiffs.items():
        with rasterio.open(tif_path) as src:
            data = src.read(1, masked=True)
            if data.count() == 0:
                continue
            defor = np.ma.masked_where(data != 1, data)
            defor_pixels = int(np.sum(~defor.mask)) if hasattr(defor, "mask") else 0
            if defor_pixels <= 0:
                continue

            show(defor, transform=src.transform, ax=ax, cmap="Reds", vmin=1, vmax=1, zorder=3)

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
                    ax=ax,
                    facecolor="#ff0000",
                    edgecolor="#7f0000",
                    linewidth=0.25,
                    alpha=0.9,
                    zorder=6,
                )

    ax.set_title(f"Deforestation Timelapse - {month_label}", fontsize=14)
    ax.set_xlabel("Longitude")
    ax.set_ylabel("Latitude")

    legend_items = [
        Patch(facecolor="#d3d3d3", edgecolor="black", label="Non-deforestation"),
        Patch(facecolor="#e31a1c", edgecolor="#e31a1c", label="Deforestation"),
    ]
    ax.legend(handles=legend_items, loc="lower left")

    ax_info.axis("off")
    per_park_lines = [f"- {park}: {float(value):,.2f} ha" for park, value in sorted(per_park.items())]
    if not per_park_lines:
        per_park_lines = ["- No data"]
    info_lines = [
        "DEFORESTATION STATISTICS",
        "",
        f"Month: {month_label}",
        f"Monthly total: {month_total:,.2f} ha",
        f"Cumulative total: {cumulative_total:,.2f} ha",
        "",
        "Monthly by park:",
        *per_park_lines,
    ]
    ax_info.text(
        0.02,
        0.98,
        "\n".join(info_lines),
        va="top",
        ha="left",
        fontsize=10,
        linespacing=1.4,
        family="DejaVu Sans",
        bbox={"facecolor": "#f7f7f7", "edgecolor": "#cccccc", "boxstyle": "round,pad=0.6"},
    )

    fig.canvas.draw()
    frame = np.frombuffer(fig.canvas.buffer_rgba(), dtype=np.uint8)
    frame = frame.reshape(fig.canvas.get_width_height()[::-1] + (4,))[:, :, :3]
    plt.close(fig)
    return frame


def main():
    parser = argparse.ArgumentParser(description="Create monthly deforestation timelapse from TIFFs.")
    parser.add_argument("--tiff-root", default="results/monthly_tiff_parks", help="Root folder containing monthly TIFF subfolders.")
    parser.add_argument("--parks", default="data/aoi/parks_limpopo_banhine_zinave.gpkg", help="Parks boundary file.")
    parser.add_argument("--output-dir", default="Timelapse", help="Folder where timelapse outputs will be stored.")
    parser.add_argument("--output-name", default="deforestation_monthly_timelapse.gif", help="Timelapse GIF filename.")
    parser.add_argument("--stats-csv", default="results/monthly_deforestation_parks_by_name_2025_01_to_2026_05.csv", help="CSV with monthly deforestation statistics.")
    parser.add_argument("--fps", type=int, default=2, help="Frames per second for GIF.")
    parser.add_argument("--no-basemap", action="store_true", help="Disable basemap tiles.")
    args = parser.parse_args()

    tiff_root = Path(args.tiff_root)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    parks_gdf = gpd.read_file(args.parks)
    if parks_gdf.crs is None:
        raise ValueError("Parks file has no CRS.")
    if str(parks_gdf.crs) != "EPSG:4326":
        parks_gdf = parks_gdf.to_crs("EPSG:4326")

    by_month, by_month_park, cumulative_by_month = load_stats(Path(args.stats_csv))

    month_dirs = list_month_dirs(tiff_root)
    if not month_dirs:
        raise FileNotFoundError(f"No month folders found in {tiff_root}")

    frames = []
    for month_dir in month_dirs:
        park_tiffs = read_month_park_tiffs(month_dir)
        if not park_tiffs:
            continue
        month_total = by_month.get(month_dir.name, 0.0)
        cumulative_total = cumulative_by_month.get(month_dir.name, 0.0)
        per_park = by_month_park.get(month_dir.name, {})
        frame = render_frame(
            parks_gdf,
            month_dir.name,
            park_tiffs,
            month_total,
            cumulative_total,
            per_park,
            use_basemap=not args.no_basemap,
        )
        frames.append(frame)
        print(f"Added frame for {month_dir.name} ({len(park_tiffs)} park TIFFs)")

    if not frames:
        raise RuntimeError("No frames generated. Check TIFF input folders.")

    output_gif = output_dir / args.output_name
    imageio.mimsave(output_gif, frames, fps=args.fps)
    print(f"Saved timelapse: {output_gif}")
    print(f"Total frames: {len(frames)}")


if __name__ == "__main__":
    main()