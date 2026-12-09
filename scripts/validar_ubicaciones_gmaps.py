#!/usr/bin/env python3
"""
Validador de ubicaciones de estaciones de bombeo fijas (14) y puntos criticos empiricos (5)
del Gran Santa Fe mediante auditoria geometrica local + Google Maps Platform:
  - Geocoding API v4 (Reverse Geocoding): direccion, barrio/localidad, Plus Code y placeId
  - Places API (New) Text Search: cruce contra POIs indexados en Google Maps y desfasaje en metros

Cumplimiento de Terminos de Servicio (Google Maps Platform ToS):
  - No hardcodea credenciales; lee `GOOGLE_MAPS_API_KEY` desde entorno (o `.env` local).
  - Usa exclusivamente endpoints vigentes (Geocoding API v4 y Places API New v1) con
    FieldMasks minimos (tier Pro) y cabecera de atribucion `X-Goog-Maps-Solution-ID`.
  - No exporta coordenadas devueltas por Google Maps como capas GIS permanentes en mapas
    no-Google ni para entrenamiento de modelos; solo conserva `place_id` de forma indefinida
    y marca cualquier diagnostico con fecha de expiracion de cache a 30 dias calendario.

Uso:
  # Fase A (offline, sin API key): auditoria interna + links directos de inspeccion
  python scripts/validar_ubicaciones_gmaps.py --offline

  # Fase A + B (online, con GOOGLE_MAPS_API_KEY o Maps Demo Key en el entorno):
  $env:GOOGLE_MAPS_API_KEY="TU_CLAVE"
  python scripts/validar_ubicaciones_gmaps.py
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REGION_CFG_PATH = ROOT / "config" / "region_santa_fe.json"
PUMPS_GJ_PATH = ROOT / "qgis" / "capas_auxiliares" / "estaciones_bombeo_enriquecidas.geojson"
PUMPS_SRC_PATH = ROOT / "datos" / "vectores" / "estaciones_bombeo_aprox.geojson"
CRITICAL_PTS_PATH = ROOT / "config" / "puntos_criticos_empiricos.json"
OUT_MD_PATH = ROOT / "qgis" / "reporte_validacion_ubicaciones.md"
OUT_JSON_PATH = ROOT / "qgis" / "reporte_validacion_ubicaciones.json"

GMP_ATTRIBUTION_ID = "gmp_git_agentskills_v1"
GEOCODE_V4_URL = "https://geocode.googleapis.com/v4/geocode/location"
PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def load_dotenv_key(env_path: Path) -> str | None:
    if not env_path.exists():
        return None
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == "GOOGLE_MAPS_API_KEY":
            return v.strip().strip('"').strip("'")
    return None


def resolve_api_key() -> str | None:
    key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if key:
        return key
    return load_dotenv_key(ROOT / ".env")


def gmaps_inspect_url(lat: float, lon: float) -> str:
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"


def http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str],
    body: dict[str, Any] | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"HTTP {exc.code} en {url}: {detail}") from exc


def reverse_geocode_v4(lat: float, lon: float, api_key: str) -> dict[str, Any]:
    # Doc: https://developers.google.com/maps/documentation/geocoding?utm_campaign=gmp_git_agentskills_v1
    params = urllib.parse.urlencode(
        {
            "location.latitude": f"{lat:.6f}",
            "location.longitude": f"{lon:.6f}",
            "languageCode": "es",
            "regionCode": "AR",
        }
    )
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "results.placeId,results.formattedAddress,"
            "results.addressComponents,results.types,results.granularity,plusCode"
        ),
        "X-Goog-Maps-Solution-ID": GMP_ATTRIBUTION_ID,
    }
    return http_json(f"{GEOCODE_V4_URL}?{params}", method="GET", headers=headers)


def places_text_search_new(
    query: str, lat: float, lon: float, api_key: str, radius_m: float = 1500.0
) -> dict[str, Any]:
    # Doc: https://developers.google.com/maps/documentation/places/web-service/text-search?utm_campaign=gmp_git_agentskills_v1
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.formattedAddress,"
            "places.location,places.googleMapsUri,places.primaryType"
        ),
        "X-Goog-Maps-Solution-ID": GMP_ATTRIBUTION_ID,
    }
    payload = {
        "textQuery": query,
        "languageCode": "es",
        "regionCode": "AR",
        "pageSize": 3,
        "locationBias": {
            "circle": {
                "center": {"latitude": lat, "longitude": lon},
                "radius": radius_m,
            }
        },
    }
    return http_json(PLACES_TEXT_SEARCH_URL, method="POST", headers=headers, body=payload)


def extract_locality_neighborhood(components: list[dict[str, Any]]) -> str:
    picks = []
    wanted = ("neighborhood", "sublocality", "sublocality_level_1", "locality")
    for w in wanted:
        for comp in components:
            if w in comp.get("types", []):
                txt = comp.get("longText") or comp.get("shortText")
                if txt and txt not in picks:
                    picks.append(txt)
    return ", ".join(picks[:2])


def load_targets() -> tuple[dict[str, float], list[dict[str, Any]], list[dict[str, Any]]]:
    cfg = json.loads(REGION_CFG_PATH.read_text(encoding="utf-8"))
    bb = cfg["bbox"]

    gj_path = PUMPS_GJ_PATH if PUMPS_GJ_PATH.exists() else PUMPS_SRC_PATH
    pumps_gj = json.loads(gj_path.read_text(encoding="utf-8"))
    fixed_pumps: list[dict[str, Any]] = []
    all_prop_mismatches: list[dict[str, Any]] = []

    for ft in pumps_gj["features"]:
        p = ft["properties"]
        glon, glat = ft["geometry"]["coordinates"]
        plon, plat = p.get("lon"), p.get("lat")
        prop_diff = haversine_m(glon, glat, plon, plat) if (plon is not None and plat is not None) else 0.0
        in_bbox = bb["lon_min"] <= glon <= bb["lon_max"] and bb["lat_min"] <= glat <= bb["lat_max"]

        if prop_diff > 1.0:
            all_prop_mismatches.append(
                {
                    "id": p.get("id"),
                    "codigo": p.get("codigo", f"ID-{p.get('id')}"),
                    "tipo": p.get("tipo", "desconocido"),
                    "nombre": p.get("nombre_estacion") or p.get("nombre"),
                    "geom_lat": round(glat, 6),
                    "geom_lon": round(glon, 6),
                    "prop_lat": round(plat, 6),
                    "prop_lon": round(plon, 6),
                    "diff_m": round(prop_diff, 1),
                }
            )

        if p.get("tipo") == "fija":
            codigo = p.get("codigo", "")
            nombre = p.get("nombre_estacion") or p.get("nombre", "")
            fixed_pumps.append(
                {
                    "grupo": "estacion_fija",
                    "id": str(p.get("id")),
                    "codigo": codigo,
                    "nombre": nombre,
                    "sector": p.get("sector", ""),
                    "reservorio": p.get("reservorio", ""),
                    "caudal_m3s": p.get("caudal_m3s"),
                    "cota_fabdem_m": p.get("cota_fabdem_m"),
                    "lat": round(glat, 6),
                    "lon": round(glon, 6),
                    "prop_diff_m": round(prop_diff, 1),
                    "in_bbox": in_bbox,
                    "search_query": f"{nombre}, Santa Fe, Argentina",
                    "inspect_url": gmaps_inspect_url(glat, glon),
                }
            )

    crit_raw = json.loads(CRITICAL_PTS_PATH.read_text(encoding="utf-8"))
    critical_pts: list[dict[str, Any]] = []
    for pt in crit_raw.get("puntos", []):
        lat, lon = float(pt["lat"]), float(pt["lon"])
        in_bbox = bb["lon_min"] <= lon <= bb["lon_max"] and bb["lat_min"] <= lat <= bb["lat_max"]
        critical_pts.append(
            {
                "grupo": "punto_critico",
                "id": pt["id"],
                "codigo": pt["id"],
                "nombre": pt["nombre"],
                "umbral": (
                    f"{pt['umbral_rio']} >= {pt['umbral_hidrometrico_m']} m"
                    if pt.get("umbral_hidrometrico_m") is not None
                    else f"lluvia >= {pt.get('umbral_lluvia_mm')} mm"
                ),
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "prop_diff_m": 0.0,
                "in_bbox": in_bbox,
                "search_query": f"{pt['nombre']}, Santa Fe, Argentina",
                "inspect_url": gmaps_inspect_url(lat, lon),
            }
        )

    all_prop_mismatches.sort(key=lambda x: x["diff_m"], reverse=True)
    return bb, fixed_pumps + critical_pts, all_prop_mismatches


def run_online_validation(items: list[dict[str, Any]], api_key: str) -> None:
    for item in items:
        lat, lon = item["lat"], item["lon"]
        gmaps: dict[str, Any] = {}
        try:
            rev = reverse_geocode_v4(lat, lon, api_key)
            results = rev.get("results", [])
            top = results[0] if results else {}
            gmaps["reverse_place_id"] = top.get("placeId")
            gmaps["reverse_address"] = top.get("formattedAddress")
            gmaps["reverse_granularity"] = top.get("granularity")
            gmaps["reverse_area"] = extract_locality_neighborhood(top.get("addressComponents", []))
            gmaps["plus_code"] = (rev.get("plusCode") or {}).get("compoundCode")
        except Exception as exc:
            gmaps["reverse_error"] = str(exc)

        try:
            srch = places_text_search_new(item["search_query"], lat, lon, api_key, radius_m=1500.0)
            places = srch.get("places", [])
            best = None
            best_dist = None
            for pl in places:
                loc = pl.get("location") or {}
                if "latitude" in loc and "longitude" in loc:
                    dist = haversine_m(lon, lat, float(loc["longitude"]), float(loc["latitude"]))
                    if best_dist is None or dist < best_dist:
                        best_dist = dist
                        best = pl
            if best is not None and best_dist is not None:
                gmaps["poi_place_id"] = best.get("id")
                gmaps["poi_name"] = (best.get("displayName") or {}).get("text")
                gmaps["poi_address"] = best.get("formattedAddress")
                gmaps["poi_type"] = best.get("primaryType")
                gmaps["poi_distance_m"] = round(best_dist, 1)
                gmaps["poi_maps_uri"] = best.get("googleMapsUri")
                if best_dist <= 150:
                    gmaps["estado"] = "OK (<=150 m)"
                elif best_dist <= 400:
                    gmaps["estado"] = "REVISAR (150-400 m)"
                else:
                    gmaps["estado"] = "DESFASAJE (>400 m)"
            else:
                gmaps["estado"] = "SIN POI INDEXADO"
        except Exception as exc:
            gmaps["places_error"] = str(exc)

        item["gmaps"] = gmaps


def build_markdown(
    items: list[dict[str, Any]],
    mismatches: list[dict[str, Any]],
    online_ran: bool,
    generated_at: datetime,
) -> str:
    expires_at = generated_at + timedelta(days=30)
    fijas = [x for x in items if x["grupo"] == "estacion_fija"]
    criticos = [x for x in items if x["grupo"] == "punto_critico"]

    lines: list[str] = [
        "# Validacion de Ubicaciones: Estaciones de Bombeo Fijas y Puntos Criticos Empiricos",
        "",
        f"- **Generado (UTC):** `{generated_at.strftime('%Y-%m-%d %H:%M:%SZ')}`",
        f"- **Modo ejecutado:** `{'Online (Google Maps Platform: Geocoding API v4 + Places API New)' if online_ran else 'Offline (Auditoria geometrica interna + enlaces de inspeccion)'}`",
        f"- **Estaciones fijas auditadas:** {len(fijas)} | **Puntos criticos empiricos:** {len(criticos)}",
        f"- **Inconsistencias internas `geometry` vs `properties.lon/lat` (>1 m) en todo el inventario (75 puntos):** **{len(mismatches)}**",
    ]
    if online_ran:
        lines.append(
            f"- **Aviso ToS Google Maps Platform:** cualquier direccion/distancia derivada de Geocoding/Places "
            f"caduca el `{expires_at.strftime('%Y-%m-%d')}` (limite de cache 30 dias). Solo `place_id` puede conservarse indefinidamente."
        )

    lines += [
        "",
        "## 1. Hallazgo Critico Interno: Desfasaje `geometry.coordinates` vs `properties.lon/lat`",
        "",
        "En `datos/vectores/estaciones_bombeo_aprox.geojson` y `qgis/capas_auxiliares/estaciones_bombeo_enriquecidas.geojson`, "
        "los campos de atributo `properties.lon` / `properties.lat` quedaron desactualizados respecto de `geometry.coordinates` (y `u/v`) en **15 puntos** (9 de ellos estaciones fijas):",
        "",
        "| Codigo | Tipo | Estacion | `geometry` (lat, lon) | `properties` (lat, lon) | Desfasaje |",
        "|---|---|---|---|---|---:|",
    ]
    for m in mismatches:
        lines.append(
            f"| `{m['codigo']}` | {m['tipo']} | {m['nombre']} | "
            f"`{m['geom_lat']:.5f}, {m['geom_lon']:.5f}` | "
            f"`{m['prop_lat']:.5f}, {m['prop_lon']:.5f}` | **{m['diff_m']:.1f} m** |"
        )

    lines += [
        "",
        "## 2. Estaciones de Bombeo Fijas (14)",
        "",
    ]
    if online_ran:
        lines += [
            "| Codigo | Estacion | Coord. `geometry` | Desf. attr | Reverse Geocoding (Google) | POI mas cercano (Places New) | Dist. POI | Estado |",
            "|---|---|---|---:|---|---|---:|---|",
        ]
        for x in fijas:
            gm = x.get("gmaps", {})
            rev_addr = gm.get("reverse_address") or gm.get("reverse_error") or "-"
            poi_txt = gm.get("poi_name") or gm.get("places_error") or "-"
            if gm.get("poi_maps_uri"):
                poi_txt = f"[{poi_txt}]({gm['poi_maps_uri']})"
            dist_txt = f"{gm['poi_distance_m']:.0f} m" if "poi_distance_m" in gm else "-"
            lines.append(
                f"| `{x['codigo']}` | {x['nombre']} | [{x['lat']:.5f}, {x['lon']:.5f}]({x['inspect_url']}) | "
                f"{x['prop_diff_m']:.1f} m | {rev_addr} | {poi_txt} | {dist_txt} | {gm.get('estado', '-')} |"
            )
    else:
        lines += [
            "| Codigo | Estacion | Sector | Cota FABDEM | Coord. `geometry` | Desf. attr | Inspeccion satelital |",
            "|---|---|---|---:|---|---:|---|",
        ]
        for x in fijas:
            flag = f"**{x['prop_diff_m']:.1f} m**" if x["prop_diff_m"] > 1.0 else "0.0 m"
            lines.append(
                f"| `{x['codigo']}` | {x['nombre']} | {x['sector']} | {x['cota_fabdem_m']} m | "
                f"`{x['lat']:.5f}, {x['lon']:.5f}` | {flag} | [Abrir en Google Maps]({x['inspect_url']}) |"
            )

    lines += [
        "",
        "## 3. Puntos Criticos Empiricos (5)",
        "",
    ]
    if online_ran:
        lines += [
            "| ID | Nombre | Umbral | Coord. | Reverse Geocoding (Google) | POI Places New | Dist. POI | Estado |",
            "|---|---|---|---|---|---|---:|---|",
        ]
        for x in criticos:
            gm = x.get("gmaps", {})
            rev_addr = gm.get("reverse_address") or gm.get("reverse_error") or "-"
            poi_txt = gm.get("poi_name") or gm.get("places_error") or "-"
            if gm.get("poi_maps_uri"):
                poi_txt = f"[{poi_txt}]({gm['poi_maps_uri']})"
            dist_txt = f"{gm['poi_distance_m']:.0f} m" if "poi_distance_m" in gm else "-"
            lines.append(
                f"| `{x['id']}` | {x['nombre']} | {x['umbral']} | [{x['lat']:.5f}, {x['lon']:.5f}]({x['inspect_url']}) | "
                f"{rev_addr} | {poi_txt} | {dist_txt} | {gm.get('estado', '-')} |"
            )
    else:
        lines += [
            "| ID | Nombre | Umbral | Coord. | Dentro BBOX | Inspeccion satelital |",
            "|---|---|---|---|---|---|",
        ]
        for x in criticos:
            lines.append(
                f"| `{x['id']}` | {x['nombre']} | {x['umbral']} | `{x['lat']:.5f}, {x['lon']:.5f}` | "
                f"{'Si' if x['in_bbox'] else 'NO'} | [Abrir en Google Maps]({x['inspect_url']}) |"
            )

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Valida estaciones de bombeo fijas y puntos criticos empiricos."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Ejecuta solo la auditoria geometrica interna sin llamar a Google Maps Platform.",
    )
    args = parser.parse_args(argv)

    _bb, items, mismatches = load_targets()
    api_key = None if args.offline else resolve_api_key()
    online_ran = False

    if not args.offline:
        if not api_key:
            print(
                "AVISO: GOOGLE_MAPS_API_KEY no esta definida en el entorno ni en .env.\n"
                "Se ejecutara la Fase A (auditoria interna offline). Para activar la Fase B\n"
                "(Reverse Geocoding v4 + Places API New), defini GOOGLE_MAPS_API_KEY y re-ejecuta.",
                file=sys.stderr,
            )
        else:
            run_online_validation(items, api_key)
            online_ran = True

    now = datetime.now(timezone.utc)
    md = build_markdown(items, mismatches, online_ran, now)
    OUT_MD_PATH.write_text(md, encoding="utf-8")

    payload = {
        "generated_at_utc": now.isoformat(),
        "cache_expires_at_utc": (now + timedelta(days=30)).isoformat() if online_ran else None,
        "online_validation": online_ran,
        "tos_notice": (
            "Solo place_id puede conservarse indefinidamente. Datos geoespaciales temporales "
            "de Google Maps Platform caducan a los 30 dias y no deben persistirse en capas no-Google."
        ),
        "property_vs_geometry_mismatches": mismatches,
        "items": items,
    }
    OUT_JSON_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        f"OK validacion ({'ONLINE' if online_ran else 'OFFLINE'}) | "
        f"items={len(items)} | mismatches_attr_geom={len(mismatches)} | "
        f"reporte={OUT_MD_PATH.relative_to(ROOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
