import os
from pathlib import Path

import geopandas as gpd
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = ROOT / "results"
AOI_DIR = ROOT / "data" / "aoi"


def _load_union_geometry(path: Path):
    gdf = gpd.read_file(path)
    if gdf.crs is None:
        raise ValueError(f"CRS ausente em {path}")
    if str(gdf.crs) != "EPSG:4326":
        gdf = gdf.to_crs("EPSG:4326")
    geom = gdf.geometry.union_all() if hasattr(gdf.geometry, "union_all") else gdf.geometry.unary_union
    return gpd.GeoDataFrame({"geometry": [geom]}, crs="EPSG:4326")


def _safe_cols(df: pd.DataFrame):
    rename_map = {}
    used = set()
    for col in df.columns:
        base = "".join(ch if ch.isalnum() else "_" for ch in str(col)).strip("_")
        if not base:
            base = "field"
        short = base[:10]
        candidate = short
        i = 1
        while candidate.lower() in used:
            suffix = str(i)
            candidate = f"{short[:10-len(suffix)]}{suffix}"
            i += 1
        rename_map[col] = candidate
        used.add(candidate.lower())
    return df.rename(columns=rename_map)


def _csv_to_gdf(csv_path: Path):
    df = pd.read_csv(csv_path)

    if "park_name" in df.columns:
        parks = gpd.read_file(AOI_DIR / "parks_limpopo_banhine_zinave.gpkg")
        if parks.crs is None:
            raise ValueError("CRS ausente no arquivo de parques")
        if str(parks.crs) != "EPSG:4326":
            parks = parks.to_crs("EPSG:4326")
        parks = parks[["NAME", "geometry"]].rename(columns={"NAME": "park_name"})
        gdf = parks.merge(df, on="park_name", how="right")
        return gpd.GeoDataFrame(gdf, geometry="geometry", crs="EPSG:4326")

    name = csv_path.name.lower()
    if "mapai" in name:
        base = _load_union_geometry(AOI_DIR / "mapai.gpkg")
    elif "parks" in name:
        base = _load_union_geometry(AOI_DIR / "parks_limpopo_banhine_zinave.gpkg")
    else:
        base = _load_union_geometry(AOI_DIR / "aoi.gpkg")

    attrs = pd.concat([df.reset_index(drop=True), pd.DataFrame({"_tmp": [1] * len(df)})], axis=1)
    geom = base.assign(_tmp=1)
    gdf = geom.merge(attrs, on="_tmp", how="right").drop(columns=["_tmp"])
    return gpd.GeoDataFrame(gdf, geometry="geometry", crs="EPSG:4326")


def main():
    if not RESULTS_DIR.exists():
        raise FileNotFoundError(f"Pasta de resultados nao encontrada: {RESULTS_DIR}")

    converted = []

    for csv_path in sorted(RESULTS_DIR.glob("*.csv")):
        gdf = _csv_to_gdf(csv_path)
        out_path = csv_path.with_suffix(".shp")
        gdf = _safe_cols(gdf)
        gdf.to_file(out_path, driver="ESRI Shapefile")
        converted.append(out_path.name)

    for gpkg_path in sorted(RESULTS_DIR.glob("*.gpkg")):
        gdf = gpd.read_file(gpkg_path)
        out_path = gpkg_path.with_suffix(".shp")
        gdf = _safe_cols(gdf)
        gdf.to_file(out_path, driver="ESRI Shapefile")
        converted.append(out_path.name)

    print("Converted files:")
    for name in converted:
        print(f"- {name}")


if __name__ == "__main__":
    main()