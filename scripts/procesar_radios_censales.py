#!/usr/bin/env python3
"""
Procesa la capa vectorial de radios censales (r8594.shp / fallback datos/radios_censales.shp)
y la cruza con % sin red cloacal publica (desaguelimpio2.csv) y cantidad de hogares (SFRADIOS_P.csv)
para generar:
  - assets/radios_idx.png (1040x857 RGBA, A=255):
      R = (idx >> 8) & 0xFF, G = idx & 0xFF (1..N, 0 = fuera de radio),
      B = round(proporcion_sinredpublica * 255)
  - assets/radios_stats.json: tabla compacta indexada para KPIs y diagnostico por punto.

Ejecutar con Python de QGIS (Windows) o entorno con GDAL/NumPy/Pillow:
  & "C:\\Program Files\\QGIS 3.40.13\\bin\\python-qgis-ltr.bat" scripts/procesar_radios_censales.py
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr
from PIL import Image

gdal.UseExceptions()
ogr.UseExceptions()

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "region_santa_fe.json"
DEFAULT_SHP_PRIMARY = ROOT.parent / "capa SF de IPEC" / "r8594.shp"
DEFAULT_SHP_FALLBACK = ROOT / "datos" / "radios_censales.shp"
DEFAULT_DESAGUE_CSV = ROOT / "datos" / "desaguelimpio2.csv"
DEFAULT_HOGARES_CSV = ROOT / "datos" / "SFRADIOS_P.csv"
OUT_PNG = ROOT / "assets" / "radios_idx.png"
OUT_JSON = ROOT / "assets" / "radios_stats.json"


def load_desague_csv(path: Path) -> dict[str, float]:
    out: dict[str, float] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        if not reader.fieldnames:
            return out
        # Normalizar encabezados (ej. "Codigo " con espacio final)
        field_map = {name.strip().lower(): name for name in reader.fieldnames}
        code_col = field_map.get("codigo") or field_map.get("cod_indec")
        val_col = field_map.get("proporcion_sinredpublica")
        if not code_col or not val_col:
            raise ValueError(f"Columnas esperadas no encontradas en {path}: {reader.fieldnames}")
        for row in reader:
            cod = (row.get(code_col) or "").strip()
            raw_val = (row.get(val_col) or "").strip()
            if not cod or not raw_val:
                continue
            val = float(raw_val.replace(",", "."))
            out[cod] = max(0.0, min(1.0, val))
    return out


def load_hogares_csv(path: Path) -> dict[str, int]:
    out: dict[str, int] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        if not reader.fieldnames:
            return out
        field_map = {name.strip().lower(): name for name in reader.fieldnames}
        code_col = field_map.get("cod_indec") or field_map.get("codigo")
        hog_col = field_map.get("hogares")
        if not code_col or not hog_col:
            raise ValueError(f"Columnas esperadas no encontradas en {path}: {reader.fieldnames}")
        for row in reader:
            cod = (row.get(code_col) or "").strip()
            raw_h = (row.get(hog_col) or "").strip()
            if not cod or not raw_h:
                continue
            out[cod] = int(round(float(raw_h.replace(",", "."))))
    return out


def extract_indec_code(feat: ogr.Feature, field_names: set[str]) -> str:
    if {"CODPROV", "CODDEPTO", "FRAC2020", "RAD2020"}.issubset(field_names):
        prov = str(feat.GetField("CODPROV") or "").strip().zfill(2)
        depto = str(feat.GetField("CODDEPTO") or "").strip().zfill(3)
        frac = str(feat.GetField("FRAC2020") or "").strip().zfill(2)
        rad = str(feat.GetField("RAD2020") or "").strip().zfill(2)
        return prov + depto + frac + rad
    if "cod_indec" in field_names:
        return str(feat.GetField("cod_indec") or "").strip()
    raise ValueError(f"El shapefile no tiene esquema de codigo INDEC reconocido: {sorted(field_names)}")


def resolve_shp_path(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise FileNotFoundError(f"No existe shapefile: {p}")
        return p
    if DEFAULT_SHP_PRIMARY.exists():
        return DEFAULT_SHP_PRIMARY
    if DEFAULT_SHP_FALLBACK.exists():
        return DEFAULT_SHP_FALLBACK
    raise FileNotFoundError(f"No se encontro ni {DEFAULT_SHP_PRIMARY} ni {DEFAULT_SHP_FALLBACK}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Rasteriza radios censales y cobertura cloacal a assets/.")
    parser.add_argument("--shp", help="Ruta al shapefile de radios censales (default: ../capa SF de IPEC/r8594.shp)")
    parser.add_argument("--desague-csv", default=str(DEFAULT_DESAGUE_CSV), help="CSV con proporcion_sinredpublica")
    parser.add_argument("--hogares-csv", default=str(DEFAULT_HOGARES_CSV), help="CSV con Hogares por radio")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    bb = cfg["bbox"]
    gr = cfg["grid"]
    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])
    w, h = int(gr["w"]), int(gr["h"])

    shp_path = resolve_shp_path(args.shp)
    desague_map = load_desague_csv(Path(args.desague_csv))
    hogares_map = load_hogares_csv(Path(args.hogares_csv))

    vec = ogr.Open(str(shp_path))
    if vec is None:
        raise RuntimeError(f"No se pudo abrir {shp_path}")
    src_lyr = vec.GetLayer(0)
    defn = src_lyr.GetLayerDefn()
    field_names = {defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())}

    src_srs = src_lyr.GetSpatialRef()
    if src_srs is None:
        raise RuntimeError(f"El shapefile {shp_path} no tiene SRS definido")
    src_srs = src_srs.Clone()
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromEPSG(4326)
    dst_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)

    transform = osr.CoordinateTransformation(src_srs, dst_srs) if not src_srs.IsSame(dst_srs) else None

    # Si es el shapefile nacional fallback, filtrar primero al BBOX en EPSG:4326
    if transform is None:
        src_lyr.SetSpatialFilterRect(lon_min, lat_min, lon_max, lat_max)

    records_by_cod: dict[str, dict] = {}
    total_src = 0
    matched_both = 0
    for feat in src_lyr:
        total_src += 1
        cod = extract_indec_code(feat, field_names)
        if cod not in desague_map or cod not in hogares_map:
            continue
        geom = feat.GetGeometryRef()
        if geom is None:
            continue
        g_wgs = geom.Clone()
        if transform is not None:
            g_wgs.Transform(transform)
        minx, maxx, miny, maxy = g_wgs.GetEnvelope()
        if maxx < lon_min or minx > lon_max or maxy < lat_min or miny > lat_max:
            continue
        matched_both += 1
        records_by_cod[cod] = {
            "cod": cod,
            "geom": g_wgs,
            "sin_red": desague_map[cod],
            "hogares": hogares_map[cod],
        }

    ordered_cods = sorted(records_by_cod.keys())
    if not ordered_cods:
        raise RuntimeError("No hubo radios coincidentes dentro del BBOX")
    if len(ordered_cods) > 65535:
        raise RuntimeError(f"Demasiados radios ({len(ordered_cods)}) para indice 16-bit")

    # Capa OGR en memoria con campo entero idx (1..N) en EPSG:4326
    mem_drv = ogr.GetDriverByName("MEM")
    mem_ds = mem_drv.CreateDataSource("")
    mem_lyr = mem_ds.CreateLayer("radios", srs=dst_srs, geom_type=ogr.wkbMultiPolygon)
    mem_lyr.CreateField(ogr.FieldDefn("idx", ogr.OFTInteger))
    mem_defn = mem_lyr.GetLayerDefn()

    for idx_1, cod in enumerate(ordered_cods, start=1):
        rec = records_by_cod[cod]
        rec["idx"] = idx_1
        out_feat = ogr.Feature(mem_defn)
        out_feat.SetField("idx", idx_1)
        out_feat.SetGeometry(rec["geom"])
        mem_lyr.CreateFeature(out_feat)

    # Rasterizar a grilla exacta (1040x857)
    r_drv = gdal.GetDriverByName("MEM")
    r_ds = r_drv.Create("", w, h, 1, gdal.GDT_UInt16)
    r_ds.SetGeoTransform([
        lon_min,
        (lon_max - lon_min) / w,
        0.0,
        lat_max,
        0.0,
        -(lat_max - lat_min) / h,
    ])
    r_ds.SetProjection(dst_srs.ExportToWkt())
    r_ds.GetRasterBand(1).Fill(0)
    gdal.RasterizeLayer(r_ds, [1], mem_lyr, options=["ATTRIBUTE=idx"])
    idx_grid = r_ds.GetRasterBand(1).ReadAsArray().astype(np.uint16)

    # Conteo de pixeles y construccion de RGBA (A=255 siempre)
    counts = np.bincount(idx_grid.ravel(), minlength=len(ordered_cods) + 1)
    sin_red_u8_lut = np.zeros(len(ordered_cods) + 1, dtype=np.uint8)

    radios_out = []
    total_hogares = 0
    total_hogares_sin_cloaca = 0.0
    rasterized_count = 0

    for idx_1, cod in enumerate(ordered_cods, start=1):
        rec = records_by_cod[cod]
        sin_red = rec["sin_red"]
        hog = int(rec["hogares"])
        px = int(counts[idx_1])
        if px > 0:
            rasterized_count += 1
        sin_red_u8_lut[idx_1] = int(round(sin_red * 255.0))

        sin_red_pct = round(sin_red * 100.0, 1)
        cob_pct = round(100.0 - sin_red_pct, 1)
        total_hogares += hog
        total_hogares_sin_cloaca += hog * sin_red

        radios_out.append({
            "idx": idx_1,
            "cod": cod,
            "hogares": hog,
            "cob_pct": cob_pct,
            "sin_red_pct": sin_red_pct,
            "px": px,
        })

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[..., 0] = ((idx_grid >> 8) & 0xFF).astype(np.uint8)
    rgba[..., 1] = (idx_grid & 0xFF).astype(np.uint8)
    rgba[..., 2] = sin_red_u8_lut[idx_grid]
    rgba[..., 3] = 255

    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgba, mode="RGBA").save(OUT_PNG, format="PNG", optimize=True)

    cob_media_pct = round((1.0 - (total_hogares_sin_cloaca / total_hogares)) * 100.0, 1) if total_hogares else 0.0
    stats_doc = {
        "schema_version": 1,
        "fuente": "INDEC Censo 2022 / IPEC Santa Fe (r8594.shp + desaguelimpio2.csv + SFRADIOS_P.csv)",
        "total_radios": len(radios_out),
        "radios_rasterizados": rasterized_count,
        "total_hogares": total_hogares,
        "total_hogares_sin_cloaca": int(round(total_hogares_sin_cloaca)),
        "cobertura_media_ponderada_pct": cob_media_pct,
        "radios": radios_out,
    }
    OUT_JSON.write_text(json.dumps(stats_doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")

    painted_px = int((idx_grid > 0).sum())
    ys, xs = np.where(idx_grid > 0)
    mean_u = float(xs.mean() / (w - 1))
    mean_v = float(ys.mean() / (h - 1))

    print(f"[shp] Fuente: {shp_path} ({total_src} features, match desague+hogares={matched_both})")
    print(
        f"[asset] {OUT_PNG.relative_to(ROOT)} ({w}x{h}, {OUT_PNG.stat().st_size // 1024} KB) | "
        f"painted={painted_px} px | centroide_uv=({mean_u:.3f}, {mean_v:.3f})"
    )
    print(
        f"[stats] {OUT_JSON.relative_to(ROOT)} ({OUT_JSON.stat().st_size // 1024} KB) | "
        f"radios={len(radios_out)} (rasterizados={rasterized_count}) | "
        f"hogares={total_hogares:,} | sin_cloaca={int(round(total_hogares_sin_cloaca)):,} | "
        f"cob_media={cob_media_pct:.1f}%"
    )
    # Muestra de control
    by_cod = {r["cod"]: r for r in radios_out}
    for sample_cod in ("820630511", "820630402", "820630312"):
        if sample_cod in by_cod:
            print(f"  muestra {sample_cod}: {by_cod[sample_cod]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
