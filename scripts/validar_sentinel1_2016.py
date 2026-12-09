# -*- coding: utf-8 -*-
"""
Descarga y clasificacion satelital SAR Sentinel-1 (abril 2016 vs referencia seca)
desde Microsoft Planetary Computer (`sentinel-1-rtc`) via GDAL /vsicurl/.
Genera mascara raster georreferenciada y reporte JSON para validar el modelo 3D.
"""
import json
import math
import os
import ssl
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image
from osgeo import gdal

gdal.UseExceptions()

BASE = Path(__file__).resolve().parent.parent
CFG_PATH = BASE / "config" / "region_santa_fe.json"
OUT_DIR = BASE / "datos" / "sentinel1_ref"
OUT_PNG = OUT_DIR / "s1_agua_abril_2016.png"
OUT_PGW = OUT_DIR / "s1_agua_abril_2016.pgw"
OUT_PRJ = OUT_DIR / "s1_agua_abril_2016.prj"
OUT_JSON = OUT_DIR / "reporte_sentinel1_2016.json"

STAC_SEARCH_URL = "https://planetarycomputer.microsoft.com/api/stac/v1/search"
SAS_TOKEN_URL = "https://planetarycomputer.microsoft.com/api/sas/v1/token/sentinel-1-rtc"
WGS84_WKT = (
    'GEOGCS["WGS 84",DATUM["WGS_1984",'
    'SPHEROID["WGS 84",6378137,298.257223563]],'
    'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]'
)


def _ssl_ctx():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _http_json(url, payload=None, timeout=45):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"User-Agent": "SantaFe3D-Sentinel1-Validator/1.0"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, context=_ssl_ctx(), timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_sas_token():
    data = _http_json(SAS_TOKEN_URL)
    token = data.get("token", "")
    if not token:
        raise RuntimeError("No se obtuvo SAS token de Planetary Computer para sentinel-1-rtc")
    return token


def sign_href(href, sas_token):
    sep = "&" if "?" in href else "?"
    return f"{href}{sep}{sas_token}"


def stac_search_s1(bbox, datetime_range, limit=30):
    payload = {
        "collections": ["sentinel-1-rtc"],
        "bbox": bbox,
        "datetime": datetime_range,
        "limit": limit,
    }
    res = _http_json(STAC_SEARCH_URL, payload=payload)
    return res.get("features", [])


def bbox_intersection_area(item_bbox, target_bbox):
    if not item_bbox or len(item_bbox) < 4:
        return 0.0
    ix0 = max(item_bbox[0], target_bbox[0])
    iy0 = max(item_bbox[1], target_bbox[1])
    ix1 = min(item_bbox[2], target_bbox[2])
    iy1 = min(item_bbox[3], target_bbox[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    t_area = max(1e-12, (target_bbox[2] - target_bbox[0]) * (target_bbox[3] - target_bbox[1]))
    return ((ix1 - ix0) * (iy1 - iy0)) / t_area


def select_best_mosaic_group(features, target_bbox, prefer_orbit=None):
    """Agrupa escenas por fecha + sat:orbit_state y elige la de mayor cobertura."""
    groups = {}
    for f in features:
        props = f.get("properties", {})
        dt = str(props.get("datetime", ""))[:10]
        orbit = str(props.get("sat:orbit_state", "unknown")).lower()
        rel_orbit = props.get("sat:relative_orbit", "")
        assets = f.get("assets", {})
        if "vv" not in assets:
            continue
        key = (dt, orbit, str(rel_orbit))
        groups.setdefault(key, []).append(f)

    best_key = None
    best_score = -1.0
    for key, items in groups.items():
        # Cobertura aproximada sumada sobre BBOX (acotada a 1.0)
        cov = min(1.0, sum(bbox_intersection_area(it.get("bbox"), target_bbox) for it in items))
        orbit_bonus = 0.05 if (prefer_orbit and key[1] == prefer_orbit.lower()) else 0.0
        score = cov + orbit_bonus
        if score > best_score:
            best_score = score
            best_key = key

    if best_key is None:
        return None, []
    return best_key, groups[best_key]


def warp_and_mosaic_vv(items, sas_token, target_bbox, width, height):
    """Recorta y mosaica banda VV (RTC gamma0 lineal) al BBOX y grilla exacta."""
    gdal.SetConfigOption("GDAL_HTTP_UNSAFESSL", "YES")
    gdal.SetConfigOption("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.tiff,.TIF,.TIFF")
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("VSI_CACHE", "TRUE")

    mosaic = np.zeros((height, width), dtype=np.float32)
    counts = np.zeros((height, width), dtype=np.uint8)
    used_ids = []

    for it in items:
        href = it["assets"]["vv"]["href"]
        vsicurl_path = "/vsicurl/" + sign_href(href, sas_token)
        ds = gdal.Warp(
            "",
            vsicurl_path,
            format="MEM",
            width=width,
            height=height,
            outputBounds=target_bbox,
            dstSRS="EPSG:4326",
            srcNodata=0,
            dstNodata=0,
            resampleAlg=gdal.GRA_Bilinear,
            outputType=gdal.GDT_Float32,
        )
        if ds is None:
            continue
        arr = ds.GetRasterBand(1).ReadAsArray()
        ds = None
        if arr is None:
            continue
        valid = np.isfinite(arr) & (arr > 1e-6)
        if not np.any(valid):
            continue
        mosaic[valid] += arr[valid]
        counts[valid] += 1
        used_ids.append(it.get("id", ""))

    valid_all = counts > 0
    mosaic[valid_all] /= counts[valid_all]
    return mosaic, valid_all, used_ids


def median_filter_3x3(arr, valid_mask):
    """Filtro de mediana 3x3 vectorizado en NumPy para reducir speckle SAR."""
    h, w = arr.shape
    pad = np.pad(arr, 1, mode="edge")
    stack = np.stack(
        [
            pad[0:h, 0:w],
            pad[0:h, 1:w + 1],
            pad[0:h, 2:w + 2],
            pad[1:h + 1, 0:w],
            pad[1:h + 1, 1:w + 1],
            pad[1:h + 1, 2:w + 2],
            pad[2:h + 2, 0:w],
            pad[2:h + 2, 1:w + 1],
            pad[2:h + 2, 2:w + 2],
        ],
        axis=0,
    )
    med = np.nanmedian(stack, axis=0).astype(np.float32)
    med[~valid_mask] = np.nan
    return med


def to_db(linear_arr, valid_mask):
    db = np.full(linear_arr.shape, np.nan, dtype=np.float32)
    good = valid_mask & (linear_arr > 1e-6)
    db[good] = 10.0 * np.log10(linear_arr[good])
    return db


def write_world_file(pgw_path, lon_min, lat_max, width, height, lon_max, lat_min):
    dx = (lon_max - lon_min) / float(width)
    dy = (lat_max - lat_min) / float(height)
    lines = [
        f"{dx:.12f}",
        "0.0",
        "0.0",
        f"{-dy:.12f}",
        f"{lon_min + dx * 0.5:.12f}",
        f"{lat_max - dy * 0.5:.12f}",
    ]
    pgw_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    bbox_d = cfg["bbox"]
    grid_d = cfg["grid"]
    target_bbox = [
        float(bbox_d["lon_min"]),
        float(bbox_d["lat_min"]),
        float(bbox_d["lon_max"]),
        float(bbox_d["lat_max"]),
    ]
    w, h = int(grid_d["w"]), int(grid_d["h"])

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("Consultando STAC Microsoft Planetary Computer (sentinel-1-rtc)...")
    sas_token = fetch_sas_token()

    flood_feats = stac_search_s1(target_bbox, "2016-04-15T00:00:00Z/2016-04-23T23:59:59Z", limit=30)
    flood_key, flood_items = select_best_mosaic_group(flood_feats, target_bbox)
    if not flood_items:
        raise RuntimeError("No se encontraron escenas sentinel-1-rtc en abril 2016 sobre Gran Santa Fe")

    flood_orbit = flood_key[1]
    print(f"Escena crecida seleccionada: fecha={flood_key[0]}, orbita={flood_orbit}, rel={flood_key[2]}, tiles={len(flood_items)}")

    dry_feats = stac_search_s1(target_bbox, "2020-05-01T00:00:00Z/2021-10-31T23:59:59Z", limit=40)
    dry_key, dry_items = select_best_mosaic_group(dry_feats, target_bbox, prefer_orbit=flood_orbit)
    if dry_items:
        print(f"Escena referencia seca: fecha={dry_key[0]}, orbita={dry_key[1]}, rel={dry_key[2]}, tiles={len(dry_items)}")
    else:
        print("Advertencia: sin escena seca en 2020-2021; se usara umbral absoluto dB.")

    print("Recortando banda VV (crecida abril 2016) via /vsicurl/...")
    flood_lin, flood_valid, flood_ids = warp_and_mosaic_vv(flood_items, sas_token, target_bbox, w, h)
    flood_db_raw = to_db(flood_lin, flood_valid)
    flood_db = median_filter_3x3(flood_db_raw, flood_valid)

    dry_ids = []
    dry_valid = np.zeros((h, w), dtype=bool)
    dry_db = np.full((h, w), np.nan, dtype=np.float32)
    if dry_items:
        print("Recortando banda VV (referencia seca) via /vsicurl/...")
        dry_lin, dry_valid, dry_ids = warp_and_mosaic_vv(dry_items, sas_token, target_bbox, w, h)
        dry_db_raw = to_db(dry_lin, dry_valid)
        dry_db = median_filter_3x3(dry_db_raw, dry_valid)

    both_valid = flood_valid & dry_valid
    # Clasificacion dual SAR:
    # 1) Agua abierta por baja retrodispersion absoluta (VV < -15.5 dB)
    # 2) Caida significativa respecto a epoca seca (-3.0 dB) bajo techo -12.0 dB
    abs_water = flood_valid & (flood_db < -15.5)
    change_water = both_valid & ((flood_db - dry_db) < -3.0) & (flood_db < -12.0)
    water_mask = abs_water | change_water

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    dry_only = flood_valid & (~water_mask)
    rgba[dry_only] = [20, 40, 90, 255]
    rgba[water_mask] = [30, 220, 180, 255]

    Image.fromarray(rgba, mode="RGBA").save(OUT_PNG, optimize=True)
    write_world_file(OUT_PGW, target_bbox[0], target_bbox[3], w, h, target_bbox[2], target_bbox[1])
    OUT_PRJ.write_text(WGS84_WKT + "\n", encoding="utf-8")

    # Pixel area aproximada (m2) -> ha
    world_w_m = float(bbox_d["world_w_km"]) * 1000.0
    world_h_m = float(bbox_d["world_h_km"]) * 1000.0
    cell_ha = ((world_w_m / w) * (world_h_m / h)) / 10000.0

    valid_px = int(np.count_nonzero(flood_valid))
    water_px = int(np.count_nonzero(water_mask))
    coverage_pct = round(100.0 * valid_px / float(w * h), 2)
    water_ha = round(water_px * cell_ha, 1)

    report = {
        "fuente": "Microsoft Planetary Computer STAC (sentinel-1-rtc, Copernicus Sentinel-1)",
        "fecha_crecida": flood_key[0],
        "orbita_crecida": flood_orbit,
        "escenas_crecida": flood_ids,
        "fecha_referencia_seca": dry_key[0] if dry_key else None,
        "orbita_referencia_seca": dry_key[1] if dry_key else None,
        "escenas_referencia_seca": dry_ids,
        "dimensiones_px": [w, h],
        "cobertura_valida_pct": coverage_pct,
        "pixeles_validos": valid_px,
        "pixeles_agua_sar": water_px,
        "agua_sar_ha": water_ha,
        "umbral_abs_db": -15.5,
        "umbral_cambio_db": -3.0,
        "umbral_cambio_techo_db": -12.0,
        "archivo_png": str(OUT_PNG.relative_to(BASE)).replace("\\", "/"),
    }
    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Listo: {OUT_PNG.name} | cobertura={coverage_pct}% | agua SAR={water_ha} ha ({water_px} px)")


if __name__ == "__main__":
    main()
