#!/usr/bin/env python3
"""
Genera `config/reservorios.json` con profundidades utiles y cotas de solera diferenciadas
para los 24 poligonos de `datos/vectores/reservorios_santa_fe.geojson`, cruzados con las
estadisticas geometricas/FABDEM de `qgis/reporte_auditoria_hidrologica.json`.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RES_GJ = ROOT / "datos" / "vectores" / "reservorios_santa_fe.geojson"
AUDIT_JSON = ROOT / "qgis" / "reporte_auditoria_hidrologica.json"
OUT_JSON = ROOT / "config" / "reservorios.json"


def _centroid_lonlat(coords: list) -> tuple[float, float]:
    ring = coords[0]
    if len(ring) > 1 and ring[0] == ring[-1]:
        ring = ring[:-1]
    n = max(1, len(ring))
    return sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n


def main() -> int:
    gj = json.loads(RES_GJ.read_text(encoding="utf-8"))
    audit = json.loads(AUDIT_JSON.read_text(encoding="utf-8"))
    by_id = {int(it["id"]): it for it in audit["reservorios"]["items"]}

    cuencos = []
    tot_hm3 = 0.0
    for feat in gj["features"]:
        props = feat["properties"]
        rid = int(props["id"])
        geom = feat["geometry"]
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
        lon, lat = _centroid_lonlat(polys[0])
        it = by_id[rid]
        area_ha = float(it["area_exacta_ha"])
        z_min = float(it["fabdem_min_m"])
        z_p90 = float(it["fabdem_p90_m"])
        relief = max(0.0, z_p90 - z_min)

        # Profundidad util diferenciada por escala fisica del cuenco y relieve FABDEM:
        #   - Macrocuencos principales (>= 14 ha: Oeste #4/#10 y Parque del Sur #18): 1,90 - 2,20 m
        #   - Reservorios intermedios (5 - 14 ha): 1,45 - 1,75 m
        #   - Cuencos menores (< 5 ha): 1,10 - 1,35 m
        if area_ha >= 14.0:
            depth_m = min(2.20, max(1.90, 1.75 + 0.15 * relief))
        elif area_ha >= 5.0:
            depth_m = min(1.75, max(1.45, 1.35 + 0.12 * relief))
        else:
            depth_m = min(1.35, max(1.10, 1.10 + 0.10 * relief))

        depth_m = round(depth_m, 2)
        vol_hm3 = round((area_ha * 10000.0 * depth_m) / 1_000_000.0, 3)
        tot_hm3 += vol_hm3

        cuencos.append({
            "id": rid,
            "nombre": props["nombre"],
            "lon": round(lon, 6),
            "lat": round(lat, 6),
            "area_ha": round(area_ha, 2),
            "cota_solera_fabdem_m": z_min,
            "profundidad_util_m": depth_m,
            "volumen_util_hm3": vol_hm3,
        })

    doc = {
        "profundidad_defecto_m": 1.2,
        "volumen_total_util_hm3": round(tot_hm3, 2),
        "fuente": "Poligonos reservorios_santa_fe.geojson (144,37 ha) + relieve FABDEM 30 m (profundidad diferenciada por cuenco)",
        "cuencos": cuencos,
    }
    OUT_JSON.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"OK {OUT_JSON.relative_to(ROOT)} | cuencos={len(cuencos)} | vol_util={doc['volumen_total_util_hm3']} hm3")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
