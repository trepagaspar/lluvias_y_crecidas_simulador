#!/usr/bin/env python3
"""
Audita y concilia `datos/vectores/estaciones_bombeo_aprox.geojson` y `assets/city_pumps.json`
contra los 28 clusters oficiales de `datos/idesf_ref/saguas_estaciones_bombeo.png`.

Reglas:
  - Preserva los IDs y ubicaciones de las 14 estaciones fijas (`config/bombeo_capacidades.json`),
    reubicandolas solo si existe un cluster IDESF coincidente a <= 350 m.
  - Reubica puntos moviles/complementarios sin pareja fija cercana si coinciden a <= 900 m.
  - Incorpora los clusters IDESF remanentes (> 250 m de toda estacion) como nuevas estaciones
    complementarias, verificando siempre en `assets/layers.png` que caigan en tierra firme
    (`ctxId not in (1, 2, 9, 10)`).
  - Escribe `datos/idesf_ref/auditoria_bombeos.json` y actualiza el GeoJSON fuente.

Uso:
  python scripts/auditar_bombeos_idesf.py
  python scripts/sync_assets_json.py
"""

from __future__ import annotations

import collections
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from descargar_idesf import _classify_sector, decode_png_rgba  # noqa: E402
from sync_assets_json import sync_all  # noqa: E402

CFG_PATH = ROOT / "config" / "region_santa_fe.json"
CAP_PATH = ROOT / "config" / "bombeo_capacidades.json"
LAYERS_PNG = ROOT / "assets" / "layers.png"
DEM_PNG = ROOT / "assets" / "dem.png"
SAGUAS_PUMPS_PNG = ROOT / "datos" / "idesf_ref" / "saguas_estaciones_bombeo.png"
GEOJSON_PATH = ROOT / "datos" / "vectores" / "estaciones_bombeo_aprox.geojson"
OUT_AUDIT = ROOT / "datos" / "idesf_ref" / "auditoria_bombeos.json"

WATER_CTX = {1, 2, 9, 10}


def extract_idesf_clusters(rgba: bytearray, w: int, h: int) -> list[tuple[float, float]]:
    pb_mask = bytearray(w * h)
    for i in range(w * h):
        j = i * 4
        if rgba[j + 3] > 20 and rgba[j] > 90 and rgba[j + 1] > 35 and rgba[j + 2] < 30:
            pb_mask[i] = 1
    seen = bytearray(w * h)
    clusters: list[tuple[float, float]] = []
    for i in range(w * h):
        if not pb_mask[i] or seen[i]:
            continue
        q = collections.deque([i])
        seen[i] = 1
        pts = []
        while q:
            cur = q.popleft()
            pts.append(cur)
            rr = cur // w
            cc = cur - rr * w
            for nr, nc in ((rr - 1, cc), (rr + 1, cc), (rr, cc - 1), (rr, cc + 1)):
                if 0 <= nr < h and 0 <= nc < w:
                    ni = nr * w + nc
                    if pb_mask[ni] and not seen[ni]:
                        seen[ni] = 1
                        q.append(ni)
        if len(pts) >= 4:
            cu = sum((p % w + 0.5) / w for p in pts) / len(pts)
            cv = sum((p // w + 0.5) / h for p in pts) / len(pts)
            clusters.append((cu, cv))
    return clusters


def snap_to_dry_uv(
    u: float,
    v: float,
    lay_rgba: bytearray,
    w: int,
    h: int,
    max_rad_px: int = 5,
) -> tuple[float, float] | None:
    c0 = max(0, min(w - 1, round(u * (w - 1))))
    r0 = max(0, min(h - 1, round(v * (h - 1))))
    if lay_rgba[(r0 * w + c0) * 4 + 1] not in WATER_CTX:
        return u, v
    best = None
    best_d2 = 1e9
    for dr in range(-max_rad_px, max_rad_px + 1):
        for dc in range(-max_rad_px, max_rad_px + 1):
            d2 = dr * dr + dc * dc
            if d2 == 0 or d2 > max_rad_px * max_rad_px:
                continue
            rr, cc = r0 + dr, c0 + dc
            if 0 <= rr < h and 0 <= cc < w:
                if lay_rgba[(rr * w + cc) * 4 + 1] not in WATER_CTX:
                    if d2 < best_d2:
                        best_d2 = d2
                        best = (cc / (w - 1), rr / (h - 1))
    return best


def sample_dem_z(u: float, v: float, dem_rgba: bytearray, gr: dict) -> float:
    mw, mh = int(gr["mw"]), int(gr["mh"])
    zmin, zmax = float(gr["dem_min_m"]), float(gr["dem_max_m"])
    c = max(0, min(mw - 1, round(u * (mw - 1))))
    r = max(0, min(mh - 1, round(v * (mh - 1))))
    j = (r * mw + c) * 4
    u16 = (dem_rgba[j] << 8) | dem_rgba[j + 1]
    return round(zmin + (u16 / 65535.0) * (zmax - zmin), 2)


def main() -> int:
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    bb, gr = cfg["bbox"], cfg["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])
    world_w = float(bb["world_w_km"]) * 1000.0
    world_h = float(bb["world_h_km"]) * 1000.0

    cap_doc = json.loads(CAP_PATH.read_text(encoding="utf-8"))
    fixed_ids = {
        int(s["id"]) for s in cap_doc.get("estaciones", []) if s and s.get("tipo") == "fija"
    }

    _, _, pb_rgba = decode_png_rgba(SAGUAS_PUMPS_PNG)
    _, _, lay_rgba = decode_png_rgba(LAYERS_PNG)
    _, _, dem_rgba = decode_png_rgba(DEM_PNG)
    clusters = extract_idesf_clusters(pb_rgba, w, h)

    gj = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))
    feats = gj["features"]

    def feat_uv(f: dict) -> tuple[float, float]:
        lon, lat = f["geometry"]["coordinates"]
        return (lon - lon_min) / (lon_max - lon_min), (lat_max - lat) / (lat_max - lat_min)

    # Pareo greedy por distancia minima respetando radio estricto en fijas (350 m) y amplio en moviles (900 m)
    pairs = []
    for ci, (cu, cv) in enumerate(clusters):
        for fi, f in enumerate(feats):
            fid = int(f["properties"]["id"])
            fu, fv = feat_uv(f)
            d_m = math.hypot((cu - fu) * world_w, (cv - fv) * world_h)
            max_m = 350.0 if fid in fixed_ids else 900.0
            if d_m <= max_m:
                pairs.append((d_m, ci, fi))
    pairs.sort()

    used_c: set[int] = set()
    used_f: set[int] = set()
    snapped_log = []
    for d_m, ci, fi in pairs:
        if ci in used_c or fi in used_f:
            continue
        dry = snap_to_dry_uv(*clusters[ci], lay_rgba, w, h)
        if dry is None:
            continue
        du, dv = dry
        lon = round(lon_min + du * (lon_max - lon_min), 6)
        lat = round(lat_max - dv * (lat_max - lat_min), 6)
        f = feats[fi]
        fid = int(f["properties"]["id"])
        f["geometry"]["coordinates"] = [lon, lat]
        f["properties"]["lon"] = lon
        f["properties"]["lat"] = lat
        f["properties"]["u"] = round(du, 5)
        f["properties"]["v"] = round(dv, 5)
        f["properties"]["cota_fabdem_m"] = sample_dem_z(du, dv, dem_rgba, gr)
        if fid not in fixed_ids:
            f["properties"]["fuente"] = "Conciliado con IDESF WMS saguas_estaciones_bombeo"
        used_c.add(ci)
        used_f.add(fi)
        snapped_log.append({
            "cluster_idx": ci,
            "station_id": fid,
            "is_fixed": fid in fixed_ids,
            "shift_m": round(d_m, 1),
        })

    next_id = max(int(f["properties"]["id"]) for f in feats) + 1
    added_log = []
    for ci, (cu, cv) in enumerate(clusters):
        if ci in used_c:
            continue
        # Verificar si ya quedo alguna estacion a <= 250 m tras el pareo
        best_m = min(
            math.hypot((cu - feat_uv(f)[0]) * world_w, (cv - feat_uv(f)[1]) * world_h)
            for f in feats
        )
        if best_m <= 250.0:
            continue
        dry = snap_to_dry_uv(cu, cv, lay_rgba, w, h)
        if dry is None:
            continue
        du, dv = dry
        lon = round(lon_min + du * (lon_max - lon_min), 6)
        lat = round(lat_max - dv * (lat_max - lat_min), 6)
        sec = _classify_sector(du, dv)
        z_m = sample_dem_z(du, dv, dem_rgba, gr)
        feats.append({
            "type": "Feature",
            "properties": {
                "id": next_id,
                "nombre": f"Estación IDESF #{next_id} ({sec})",
                "sector": sec,
                "fuente": "IDESF WMS saguas_estaciones_bombeo",
                "lon": lon,
                "lat": lat,
                "u": round(du, 5),
                "v": round(dv, 5),
                "cota_fabdem_m": z_m,
            },
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
        })
        added_log.append({"cluster_idx": ci, "new_id": next_id, "sector": sec, "lon": lon, "lat": lat})
        next_id += 1

    GEOJSON_PATH.write_text(json.dumps(gj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _ln, pm_out = sync_all()

    matched_250 = sum(
        1 for cu, cv in clusters
        if min(math.hypot((cu - p["u"]) * world_w, (cv - p["v"]) * world_h) for p in pm_out) <= 250.0
    )
    report = {
        "idesf_clusters": len(clusters),
        "estaciones_totales": len(feats),
        "fijas_preservadas": len(fixed_ids),
        "reubicadas": len(snapped_log),
        "agregadas_desde_idesf": len(added_log),
        "matched_250m_final": matched_250,
        "snapped_detail": snapped_log,
        "added_detail": added_log,
    }
    OUT_AUDIT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        f"OK bombeos conciliados | clusters={len(clusters)} | matched<=250m={matched_250}/{len(clusters)} | "
        f"reubicadas={len(snapped_log)} | agregadas={len(added_log)} | total={len(feats)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
