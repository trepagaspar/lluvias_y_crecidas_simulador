#!/usr/bin/env python3
"""
Prepara las capas vectoriales auxiliares y los worldfiles (.pgw / .prj EPSG:4326)
para el proyecto maestro de auditoria hidrica en QGIS (qgis/auditoria_hidrica_santa_fe.qgz):
  1) .pgw + .prj en datos/idesf_ref/ para todos los PNG 1040x857 descargados de IDESF.
  2) qgis/capas_auxiliares/defensas_modelo_tramos.geojson
  3) qgis/capas_auxiliares/defensas_modelo_anillos.geojson
  4) qgis/capas_auxiliares/puntos_criticos_empiricos.geojson
  5) qgis/capas_auxiliares/estaciones_bombeo_enriquecidas.geojson
  6) qgis/capas_auxiliares/radios_cloacas_santafe.gpkg

Ejecutar con Python de QGIS:
  & "C:\\Program Files\\QGIS 3.40.13\\bin\\python-qgis-ltr.bat" scripts/exportar_capas_qgis.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from osgeo import ogr, osr

ogr.UseExceptions()

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
from procesar_radios_censales import (  # noqa: E402
    DEFAULT_DESAGUE_CSV,
    DEFAULT_HOGARES_CSV,
    extract_indec_code,
    load_desague_csv,
    load_hogares_csv,
    resolve_shp_path,
)

CONFIG_PATH = ROOT / "config" / "region_santa_fe.json"
DEFENSAS_PATH = ROOT / "config" / "defensas.json"
BOMBEO_META_PATH = ROOT / "config" / "bombeo_capacidades.json"
PUNTOS_CRIT_PATH = ROOT / "config" / "puntos_criticos_empiricos.json"
PUMPS_GJ_PATH = ROOT / "datos" / "vectores" / "estaciones_bombeo_aprox.geojson"
IDESF_DIR = ROOT / "datos" / "idesf_ref"
OUT_DIR = ROOT / "qgis" / "capas_auxiliares"


def _uv_to_lonlat(u: float, v: float, bb: dict) -> list[float]:
    lon = float(bb["lon_min"]) + float(u) * (float(bb["lon_max"]) - float(bb["lon_min"]))
    lat = float(bb["lat_max"]) - float(v) * (float(bb["lat_max"]) - float(bb["lat_min"]))
    return [lon, lat]


def _write_geojson(path: Path, features: list[dict]) -> None:
    fc = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }
    path.write_text(json.dumps(fc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_idesf_worldfiles(bb: dict, gr: dict) -> int:
    w, h = int(gr["w"]), int(gr["h"])
    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])
    dx = (lon_max - lon_min) / w
    dy = -(lat_max - lat_min) / h
    x0 = lon_min + dx * 0.5
    y0 = lat_max + dy * 0.5
    pgw_txt = f"{dx:.12f}\n0.0\n0.0\n{dy:.12f}\n{x0:.12f}\n{y0:.12f}\n"

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    prj_txt = srs.ExportToWkt()

    targets = [
        "MACurvasHistoricas.png",
        "MACurvasTeoricas.png",
        "MACanales.png",
        "scit_cobertura_agua_190198.png",
        "saguas_defensas.png",
        "saguas_estaciones_bombeo.png",
        "auditoria_defensas.png",
    ]
    count = 0
    for name in targets:
        png = IDESF_DIR / name
        if not png.exists():
            continue
        png.with_suffix(".pgw").write_text(pgw_txt, encoding="utf-8")
        png.with_suffix(".prj").write_text(prj_txt, encoding="utf-8")
        count += 1
    return count


def export_defenses_and_critical_points(bb: dict) -> tuple[int, int, int]:
    def_doc = json.loads(DEFENSAS_PATH.read_text(encoding="utf-8"))

    tramo_feats = []
    for idx, tr in enumerate(def_doc.get("tramos", []), start=1):
        pts = tr.get("lonlat")
        if not pts and tr.get("uv"):
            pts = [_uv_to_lonlat(u, v, bb) for u, v in tr["uv"]]
        if not pts or len(pts) < 2:
            continue
        tramo_feats.append({
            "type": "Feature",
            "properties": {
                "id": idx,
                "nombre": tr.get("nombre") or f"Tramo {idx}",
                "tipologia": tr.get("tipologia") or "consolidada",
                "cota_coronamiento_m": tr.get("cota_coronamiento_m"),
                "fuente": tr.get("fuente") or "",
            },
            "geometry": {"type": "LineString", "coordinates": [[float(x), float(y)] for x, y in pts]},
        })
    _write_geojson(OUT_DIR / "defensas_modelo_tramos.geojson", tramo_feats)

    anillo_feats = []
    for idx, an in enumerate(def_doc.get("anillos_protegidos", []), start=1):
        pts = an.get("polygon_lonlat")
        if not pts and an.get("polygon_uv"):
            pts = [_uv_to_lonlat(u, v, bb) for u, v in an["polygon_uv"]]
        if not pts or len(pts) < 3:
            continue
        ring = [[float(x), float(y)] for x, y in pts]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        anillo_feats.append({
            "type": "Feature",
            "properties": {
                "id": idx,
                "nombre": an.get("nombre") or f"Anillo {idx}",
                "cota_coronamiento_m": an.get("cota_coronamiento_m"),
                "desacoplar_cauce": bool(an.get("desacoplar_cauce")),
            },
            "geometry": {"type": "Polygon", "coordinates": [ring]},
        })
    _write_geojson(OUT_DIR / "defensas_modelo_anillos.geojson", anillo_feats)

    crit_doc = json.loads(PUNTOS_CRIT_PATH.read_text(encoding="utf-8"))
    crit_feats = []
    for pt in crit_doc.get("puntos", []):
        if pt.get("lon") is None or pt.get("lat") is None:
            continue
        crit_feats.append({
            "type": "Feature",
            "properties": {
                "id": pt.get("id") or "",
                "nombre": pt.get("nombre") or "",
                "umbral_rio": pt.get("umbral_rio") or "",
                "umbral_hidrometrico_m": pt.get("umbral_hidrometrico_m"),
                "umbral_lluvia_mm": pt.get("umbral_lluvia_mm"),
                "efecto_operativo": pt.get("efecto_operativo") or "",
            },
            "geometry": {"type": "Point", "coordinates": [float(pt["lon"]), float(pt["lat"])]},
        })
    _write_geojson(OUT_DIR / "puntos_criticos_empiricos.geojson", crit_feats)
    return len(tramo_feats), len(anillo_feats), len(crit_feats)


def export_enriched_pumps() -> int:
    gj = json.loads(PUMPS_GJ_PATH.read_text(encoding="utf-8"))
    meta_doc = json.loads(BOMBEO_META_PATH.read_text(encoding="utf-8"))
    by_id = {int(s["id"]): s for s in meta_doc.get("estaciones", []) if s and s.get("id") is not None}

    feats = []
    for feat in gj.get("features", []):
        props = dict(feat.get("properties") or {})
        pid = int(props.get("id", 0))
        meta = by_id.get(pid)
        props["tipo"] = meta.get("tipo", "movil") if meta else "movil"
        props["codigo"] = meta.get("codigo", f"M-{pid}") if meta else f"M-{pid}"
        props["nombre_estacion"] = meta.get("nombre", props.get("sector", f"Bombeo #{pid}")) if meta else f"Movil #{pid} ({props.get('sector', '')})"
        props["caudal_m3s"] = float(meta["caudal_m3s"]) if (meta and meta.get("caudal_m3s") is not None) else 0.45
        props["caudal_m3h"] = int(meta["caudal_m3h"]) if (meta and meta.get("caudal_m3h") is not None) else 1620
        props["reservorio"] = meta.get("reservorio", "") if meta else ""
        props["bombas_ref"] = meta.get("bombas_ref", "Bombeo movil/complementario") if meta else "Bombeo movil/complementario"
        feats.append({"type": "Feature", "properties": props, "geometry": feat["geometry"]})

    _write_geojson(OUT_DIR / "estaciones_bombeo_enriquecidas.geojson", feats)
    return len(feats)


def export_radios_gpkg(bb: dict) -> int:
    shp_path = resolve_shp_path(None)
    desague_map = load_desague_csv(DEFAULT_DESAGUE_CSV)
    hogares_map = load_hogares_csv(DEFAULT_HOGARES_CSV)

    src_ds = ogr.Open(str(shp_path))
    src_lyr = src_ds.GetLayer(0)
    defn = src_lyr.GetLayerDefn()
    field_names = {defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())}

    src_srs = src_lyr.GetSpatialRef().Clone()
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromEPSG(4326)
    dst_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    tr = osr.CoordinateTransformation(src_srs, dst_srs) if not src_srs.IsSame(dst_srs) else None
    if tr is None:
        src_lyr.SetSpatialFilterRect(float(bb["lon_min"]), float(bb["lat_min"]), float(bb["lon_max"]), float(bb["lat_max"]))

    out_gpkg = OUT_DIR / "radios_cloacas_santafe.gpkg"
    if out_gpkg.exists():
        try:
            out_gpkg.unlink()
        except PermissionError:
            print(f"[aviso] {out_gpkg.name} bloqueado por QGIS; se conserva archivo existente")
            ds_ro = ogr.Open(str(out_gpkg))
            if ds_ro is not None:
                cnt = ds_ro.GetLayer(0).GetFeatureCount()
                ds_ro = None
                return cnt
            return 0
    drv = ogr.GetDriverByName("GPKG")
    out_ds = drv.CreateDataSource(str(out_gpkg))
    out_lyr = out_ds.CreateLayer("radios_cloacas", srs=dst_srs, geom_type=ogr.wkbMultiPolygon)
    out_lyr.CreateField(ogr.FieldDefn("cod_indec", ogr.OFTString))
    out_lyr.CreateField(ogr.FieldDefn("hogares", ogr.OFTInteger))
    out_lyr.CreateField(ogr.FieldDefn("cob_pct", ogr.OFTReal))
    out_lyr.CreateField(ogr.FieldDefn("sin_red_pct", ogr.OFTReal))
    out_lyr.CreateField(ogr.FieldDefn("hogares_sin_cloaca", ogr.OFTInteger))
    out_defn = out_lyr.GetLayerDefn()

    written = 0
    for feat in src_lyr:
        cod = extract_indec_code(feat, field_names)
        if cod not in desague_map or cod not in hogares_map:
            continue
        geom = feat.GetGeometryRef()
        if geom is None:
            continue
        g = geom.Clone()
        if tr is not None:
            g.Transform(tr)
        minx, maxx, miny, maxy = g.GetEnvelope()
        if maxx < float(bb["lon_min"]) or minx > float(bb["lon_max"]) or maxy < float(bb["lat_min"]) or miny > float(bb["lat_max"]):
            continue
        if g.GetGeometryType() == ogr.wkbPolygon:
            g = ogr.ForceToMultiPolygon(g)

        sin_red = desague_map[cod]
        hog = int(hogares_map[cod])
        sin_red_pct = round(sin_red * 100.0, 1)
        cob_pct = round(100.0 - sin_red_pct, 1)

        out_f = ogr.Feature(out_defn)
        out_f.SetField("cod_indec", cod)
        out_f.SetField("hogares", hog)
        out_f.SetField("cob_pct", cob_pct)
        out_f.SetField("sin_red_pct", sin_red_pct)
        out_f.SetField("hogares_sin_cloaca", int(round(hog * sin_red)))
        out_f.SetGeometry(g)
        out_lyr.CreateFeature(out_f)
        written += 1

    out_ds = None
    return written


def main() -> int:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    bb, gr = cfg["bbox"], cfg["grid"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    n_pgw = write_idesf_worldfiles(bb, gr)
    n_tr, n_an, n_cr = export_defenses_and_critical_points(bb)
    n_pm = export_enriched_pumps()
    n_rad = export_radios_gpkg(bb)
    print(
        f"[qgis-prep] worldfiles={n_pgw} | tramos={n_tr}, anillos={n_an}, criticos={n_cr} | "
        f"bombeos={n_pm} | radios_gpkg={n_rad}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
