#!/usr/bin/env python3
"""
Calcula la fraccion real de impermeabilidad urbana (0..1) por celda hidraulica (260x215)
a partir de las 5.397 manzanas urbanas de Santa Fe (`datos/manzanas.shp`),
desacoplando la fisica superficial de sim-engine.js de la zonificacion normativa.

Genera:
  - assets/impermeabilidad.png (260x215 RGBA, A=255, R=G=B=round(frac * 255))

Ejecutar con Python de QGIS:
  & "C:\\Program Files\\QGIS 3.40.13\\bin\\python-qgis-ltr.bat" scripts/procesar_impermeabilidad.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr
from PIL import Image

gdal.UseExceptions()
ogr.UseExceptions()

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "config" / "region_santa_fe.json"
MANZANAS_PATH = ROOT / "datos" / "manzanas.shp"
OUT_PNG = ROOT / "assets" / "impermeabilidad.png"


def main() -> int:
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    bb = cfg["bbox"]
    gr = cfg["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    sw, sh = int(gr["sw"]), int(gr["sh"])

    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])

    # Rasterizar manzanas a alta resolucion (w x h = 1040 x 857) en EPSG:4326 y luego promediar bloques a sw x sh
    src_ds = ogr.Open(str(MANZANAS_PATH))
    if src_ds is None:
        raise RuntimeError(f"No se pudo abrir {MANZANAS_PATH}")
    src_lyr = src_ds.GetLayer(0)
    src_srs = src_lyr.GetSpatialRef()
    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromEPSG(4326)
    dst_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if src_srs is not None:
        src_srs = src_srs.Clone()
        src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        tr = osr.CoordinateTransformation(src_srs, dst_srs) if not src_srs.IsSame(dst_srs) else None
    else:
        tr = None

    mem_vec = ogr.GetDriverByName("Memory").CreateDataSource("")
    tmp_lyr = mem_vec.CreateLayer("manz_4326", dst_srs, ogr.wkbMultiPolygon)
    for feat in src_lyr:
        g = feat.GetGeometryRef()
        if g is None:
            continue
        gc = g.Clone()
        if tr is not None:
            gc.Transform(tr)
        nf = ogr.Feature(tmp_lyr.GetLayerDefn())
        nf.SetGeometry(ogr.ForceToMultiPolygon(gc))
        tmp_lyr.CreateFeature(nf)
    src_ds = None

    # Raster 2x sobremuestreado (2080 x 1714) para capturar calles entre manzanas con suavidad exacta
    rw, rh = w * 2, h * 2
    ras_ds = gdal.GetDriverByName("MEM").Create("", rw, rh, 1, gdal.GDT_Byte)
    ras_ds.SetGeoTransform([lon_min, (lon_max - lon_min) / rw, 0.0, lat_max, 0.0, -(lat_max - lat_min) / rh])
    ras_ds.SetProjection(dst_srs.ExportToWkt())
    band = ras_ds.GetRasterBand(1)
    band.Fill(0)
    gdal.RasterizeLayer(ras_ds, [1], tmp_lyr, burn_values=[1])
    hi = band.ReadAsArray().astype(np.float32)
    ras_ds = None
    mem_vec = None

    # Agregar exactamente al tamaño de grilla hidraulica SW x SH
    y_bins = np.linspace(0, rh, sh + 1, dtype=int)
    x_bins = np.linspace(0, rw, sw + 1, dtype=int)
    frac = np.zeros((sh, sw), dtype=np.float32)
    for sr in range(sh):
        y0, y1 = y_bins[sr], max(y_bins[sr] + 1, y_bins[sr + 1])
        row_slice = hi[y0:y1, :]
        for sc in range(sw):
            x0, x1 = x_bins[sc], max(x_bins[sc] + 1, x_bins[sc + 1])
            frac[sr, sc] = float(np.mean(row_slice[:, x0:x1]))

    # Suavizar ligeramente bordes urbanos para representar viario perimetral y veredas (+15% por calles locales dentro de traza urbana)
    frac_eff = np.clip(frac * 1.18, 0.0, 1.0)
    u8 = np.clip(np.round(frac_eff * 255.0), 0, 255).astype(np.uint8)
    rgba = np.zeros((sh, sw, 4), dtype=np.uint8)
    rgba[:, :, 0] = u8
    rgba[:, :, 1] = u8
    rgba[:, :, 2] = u8
    rgba[:, :, 3] = 255

    Image.fromarray(rgba, mode="RGBA").save(OUT_PNG, optimize=True)
    urban_px = int(np.sum(frac_eff >= 0.25))
    mean_urban = float(np.mean(frac_eff[frac_eff >= 0.25])) if urban_px else 0.0
    print(
        f"OK {OUT_PNG.relative_to(ROOT)} ({sw}x{sh}, {OUT_PNG.stat().st_size} bytes) | "
        f"celdas_amanzanadas(>=25%)={urban_px} | media_urbana={mean_urban:.3f} | media_global={float(np.mean(frac_eff)):.3f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
