import os
from datetime import datetime, timezone

import ee
import geopandas as gpd


REDUCTION_SCALES = (10, 20, 30, 60)


def export_change_map_tif(change_mask_image, roi, out_path, scale=10):
    """Exporta a mascara de mudanca para GeoTIFF local usando geemap."""
    import geemap

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    geemap.ee_export_image(
        change_mask_image,
        filename=out_path,
        scale=scale,
        region=roi,
        file_per_band=False,
    )


def build_change_map_path(export_dir, year, month, timestamped=True):
    """Monta o caminho de exportacao do mapa de mudanca."""
    if timestamped:
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        filename = f"change_map_{year}_{month:02d}_{ts}.tif"
    else:
        filename = f"change_map_{year}_{month:02d}.tif"
    return os.path.join(export_dir, filename)

def init_gee():
    """Inicializa o Google Earth Engine sem fluxo interativo."""
    project = os.getenv("GEE_PROJECT")
    try:
        if project:
            ee.Initialize(project=project)
        else:
            ee.Initialize()
    except Exception as exc:
        raise RuntimeError(
            "Falha ao inicializar o GEE. Execute 'earthengine authenticate' antes do teste "
            "e configure GEE_PROJECT quando necessario."
        ) from exc


def month_date_range(year, month):
    """Retorna inicio do mes e o primeiro dia do mes seguinte (fim exclusivo)."""
    year = int(year)
    month = int(month)
    if month < 1 or month > 12:
        raise ValueError("Mes invalido. Use valores entre 1 e 12.")

    start_date = f"{year}-{month:02d}-01"
    if month == 12:
        next_year = year + 1
        next_month = 1
    else:
        next_year = year
        next_month = month + 1
    end_exclusive = f"{next_year}-{next_month:02d}-01"
    return start_date, end_exclusive

def vector_to_gee(vector_path):
    """Lê um arquivo vetorial e converte para ee.Geometry compatível com GEE."""
    gdf = gpd.read_file(vector_path)
    if gdf.empty:
        raise ValueError(f"Arquivo vetorial sem geometrias: {vector_path}")

    # Garante que está em WGS84 para o GEE
    if gdf.crs is None:
        raise ValueError("CRS ausente no arquivo vetorial. Defina um CRS valido antes de processar.")
    if str(gdf.crs) != "EPSG:4326":
        gdf = gdf.to_crs("EPSG:4326")

    # Une todas as geometrias da AOI para evitar truncamento no primeiro feature.
    geometries = gdf.geometry.dropna()
    if geometries.empty:
        raise ValueError(f"Arquivo vetorial sem geometrias validas: {vector_path}")

    merged_geometry = geometries.union_all() if hasattr(geometries, "union_all") else geometries.unary_union
    return ee.Geometry(merged_geometry.__geo_interface__)


def _mask_s2_clouds_and_shadows(image):
    """Remove nuvens/sombras usando banda SCL do Sentinel-2 SR."""
    scl = image.select("SCL")
    clear_mask = (
        scl.neq(3)   # cloud shadow
        .And(scl.neq(8))   # cloud medium probability
        .And(scl.neq(9))   # cloud high probability
        .And(scl.neq(10))  # thin cirrus
        .And(scl.neq(11))  # snow/ice
    )
    return image.updateMask(clear_mask)

def get_sentinel_mosaic(geometry, start_date, end_date):
    """Obtém um mosaico Sentinel-2 com máscara de nuvens."""
    base_collection = ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED") \
        .filterBounds(geometry) \
        .filterDate(start_date, end_date)

    strict_collection = base_collection.filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', 20))
    relaxed_collection = base_collection.filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', 80))

    filtered_collection = ee.ImageCollection(
        ee.Algorithms.If(strict_collection.size().gt(0), strict_collection, relaxed_collection)
    )

    s2 = filtered_collection \
        .map(_mask_s2_clouds_and_shadows) \
        .median() \
        .clip(geometry)
    
    # Calcular NDVI
    ndvi = s2.normalizedDifference(['B8', 'B4']).rename('NDVI')
    return ndvi


def _is_retryable_gee_error(exc):
    exc_name = type(exc).__name__
    if exc_name in {"KeyboardInterrupt", "TimeoutError", "ConnectionError", "SSLError"}:
        return True

    message = str(exc).lower()
    retry_markers = (
        "timed out",
        "timeout",
        "ssl",
        "connection aborted",
        "connection reset",
        "temporarily unavailable",
    )
    return any(marker in message for marker in retry_markers)


def _reduce_loss_area_ha(deforestation_mask, roi):
    last_error = None
    area_image = deforestation_mask.multiply(ee.Image.pixelArea()).divide(10000)

    for scale in REDUCTION_SCALES:
        try:
            stats = area_image.reduceRegion(
                reducer=ee.Reducer.sum(),
                geometry=roi,
                scale=scale,
                maxPixels=1e13,
                bestEffort=True,
                tileScale=4,
            ).getInfo()
            return (stats or {}).get('loss', 0) or 0
        except BaseException as exc:
            if not _is_retryable_gee_error(exc):
                raise
            last_error = exc

    raise RuntimeError(
        "Falha ao calcular a area de desmatamento no GEE apos tentar escalas "
        f"{', '.join(str(scale) for scale in REDUCTION_SCALES)}. Ultimo erro: {last_error}"
    ) from last_error

def calculate_deforestation_gee(
    roi,
    month,
    year,
    export_change_map=False,
    export_dir=None,
    export_timestamped=True,
    export_scale=10,
):
    """
    Compara o NDVI do mês atual com o mês anterior via GEE.
    roi: Objeto ee.Geometry
    """
    init_gee()

    month = int(month)
    year = int(year)
    if year < 1900:
        raise ValueError("Ano invalido.")

    # Datas com fim exclusivo para cobrir o mes inteiro.
    start_curr, end_curr = month_date_range(year, month)

    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    start_prev, end_prev = month_date_range(prev_year, prev_month)

    # Obter NDVIs
    ndvi_curr = get_sentinel_mosaic(roi, start_curr, end_curr)
    ndvi_prev = get_sentinel_mosaic(roi, start_prev, end_prev)

    # Diferença (Queda no NDVI)
    diff = ndvi_prev.subtract(ndvi_curr)
    
    # Máscara: Mudança maior que 0.2 no NDVI
    deforestation_mask = diff.gt(0.2).rename('loss')

    # Tenta primeiro na resolução original e afrouxa a escala sob quota/rede restritas.
    area_ha = _reduce_loss_area_ha(deforestation_mask, roi)

    change_map_path = None
    if export_change_map:
        target_dir = export_dir or os.path.join(os.getcwd(), "results")
        change_map_path = build_change_map_path(target_dir, year, month, timestamped=export_timestamped)
        export_change_map_tif(deforestation_mask, roi, change_map_path, scale=export_scale)

    return {
        "status": "success",
        "area_ha": area_ha,
        "month": f"{month:02d}",
        "year": str(year),
        "message": f"GEE: {area_ha:.2f} ha detectados para {month}/{year}",
        "change_map_path": change_map_path,
    }
