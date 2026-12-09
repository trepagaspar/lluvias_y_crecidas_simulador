#!/usr/bin/env python3
"""
Auditoria hidro-topografica sobre FABDEM 30 m para el proyecto maestro QGIS (Colina B - Paso 5B).

Genera:
  1) qgis/capas_auxiliares/depresiones_fabdem.tif
       Profundidad de depresiones cerradas (DepthInSink = DEM rellenado Priority-Flood - DEM ruteo).
  2) qgis/capas_auxiliares/microcuencas_estaciones_fijas.gpkg
       Delimitacion D8 de las 14 estaciones de bombeo fijas (config/bombeo_capacidades.json),
       con estadisticas topograficas, capacidad especifica, tiempo de evacuacion 100 mm
       y hogares/deficit cloacal proporcional por cuenca (assets/radios_idx.png + radios_stats.json).
  3) qgis/capas_auxiliares/defensas_unificadas.geojson
       Capa unificada sin superposicion visual: tramos/anillos modelados + esqueleto vectorizado
       de segmentos oficiales IDESF (saguas_defensas.png) aun no cubiertos en defensas.json.
  4) qgis/reporte_auditoria_hidrologica.json y qgis/reporte_auditoria_hidrologica.md
       Perfiles de defensas sobre FABDEM, auditoria de reservorios, microcuencas y bajos urbanos.

Ejecutar con Python de QGIS:
  & "C:\\Program Files\\QGIS 3.40.13\\bin\\python-qgis-ltr.bat" scripts/auditar_hidrologia_qgis.py
"""

from __future__ import annotations

import heapq
import json
import math
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr
from PIL import Image, ImageDraw

gdal.UseExceptions()
ogr.UseExceptions()

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

from construir_visor_fabdem import (  # noqa: E402
    rasterize_layers_from_vectors,
    save_geotiff,
    warp_fabdem,
)
from descargar_idesf import (  # noqa: E402
    _classify_sector,
    decode_png_rgba,
    extract_saguas_defensas_mask,
)

CONFIG_PATH = ROOT / "config" / "region_santa_fe.json"
DEFENSAS_PATH = ROOT / "config" / "defensas.json"
BOMBEO_CFG_PATH = ROOT / "config" / "bombeo_capacidades.json"
CITY_PUMPS_PATH = ROOT / "assets" / "city_pumps.json"
RADIOS_IDX_PATH = ROOT / "assets" / "radios_idx.png"
RADIOS_STATS_PATH = ROOT / "assets" / "radios_stats.json"
OSM_VECTORS_PATH = ROOT / "datos" / "vectores" / "osm_canales_defensas.geojson"
RESERVOIRS_PATH = ROOT / "datos" / "vectores" / "reservorios_santa_fe.geojson"
SAGUAS_DEF_PNG = ROOT / "datos" / "idesf_ref" / "saguas_defensas.png"

OUT_AUX_DIR = ROOT / "qgis" / "capas_auxiliares"
OUT_SINK_TIF = OUT_AUX_DIR / "depresiones_fabdem.tif"
OUT_BASINS_GPKG = OUT_AUX_DIR / "microcuencas_estaciones_fijas.gpkg"
OUT_UNIFIED_DEF = OUT_AUX_DIR / "defensas_unificadas.geojson"
OUT_JSON = ROOT / "qgis" / "reporte_auditoria_hidrologica.json"
OUT_MD = ROOT / "qgis" / "reporte_auditoria_hidrologica.md"

CERO_IGN_PARANA_M = 8.20
COTA_CRECIDA_1998_M = 5.89 + CERO_IGN_PARANA_M  # 14.09 m IGN
COTA_UMBRAL_CRITICO_M = 15.50


def _lonlat_to_rc(lon: float, lat: float, bb: dict, w: int, h: int) -> tuple[int, int]:
    u = (lon - float(bb["lon_min"])) / (float(bb["lon_max"]) - float(bb["lon_min"]))
    v = (float(bb["lat_max"]) - lat) / (float(bb["lat_max"]) - float(bb["lat_min"]))
    c = int(round(u * (w - 1)))
    r = int(round(v * (h - 1)))
    return max(0, min(h - 1, r)), max(0, min(w - 1, c))


def _rc_to_lonlat(r: float, c: float, bb: dict, w: int, h: int) -> list[float]:
    lon = float(bb["lon_min"]) + (c + 0.5) / w * (float(bb["lon_max"]) - float(bb["lon_min"]))
    lat = float(bb["lat_max"]) - (r + 0.5) / h * (float(bb["lat_max"]) - float(bb["lat_min"]))
    return [lon, lat]


def _uv_to_lonlat(u: float, v: float, bb: dict) -> list[float]:
    lon = float(bb["lon_min"]) + float(u) * (float(bb["lon_max"]) - float(bb["lon_min"]))
    lat = float(bb["lat_max"]) - float(v) * (float(bb["lat_max"]) - float(bb["lat_min"]))
    return [lon, lat]


def _polyline_length_m(pts_lonlat: list[list[float]], cos_lat: float) -> float:
    total = 0.0
    for i in range(1, len(pts_lonlat)):
        dx = (pts_lonlat[i][0] - pts_lonlat[i - 1][0]) * 111320.0 * cos_lat
        dy = (pts_lonlat[i][1] - pts_lonlat[i - 1][1]) * 111320.0
        total += math.hypot(dx, dy)
    return total


def _build_routing_dem(dem_hi: np.ndarray, bb: dict, w: int, h: int) -> np.ndarray:
    """Clona FABDEM y graba canal_zanja (-0.35 m) igual que construir_visor_fabdem.py."""
    dem_route = dem_hi.astype(np.float64, copy=True)
    if not OSM_VECTORS_PATH.exists():
        return dem_route

    gj = json.loads(OSM_VECTORS_PATH.read_text(encoding="utf-8"))
    mask_img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask_img)

    for feat in gj.get("features", []):
        props = feat.get("properties") or {}
        if props.get("tipo") != "canal_zanja":
            continue
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords_list = []
        if gtype == "LineString":
            coords_list = [geom.get("coordinates") or []]
        elif gtype == "MultiLineString":
            coords_list = geom.get("coordinates") or []
        for coords in coords_list:
            if len(coords) < 2:
                continue
            pix = []
            for pt in coords:
                r, c = _lonlat_to_rc(float(pt[0]), float(pt[1]), bb, w, h)
                pix.append((c, r))
            draw.line(pix, fill=1, width=2)

    canal_mask = np.asarray(mask_img, dtype=np.uint8) > 0
    dem_route[canal_mask] -= 0.35
    return dem_route


def run_priority_flood(dem_route: np.ndarray, ctx_u8: np.ndarray) -> dict[str, np.ndarray]:
    """
    Ejecuta Priority-Flood exacto sobre grilla 8-vecinos:
      - fill_m: cota rellenada sin incremento epsilon (para DepthInSink)
      - depth_in_sink: max(0, fill_m - dem_route), 0 en cauces abiertos
      - parent: indice plano del receptor aguas abajo (-1 en semillas)
      - acc_cells: acumulacion D8 exacta en cantidad de celdas
      - visit_order: orden topologico de salida desde el drenaje hacia cabecera
    """
    h, w = dem_route.shape
    n = h * w
    dem_flat = np.nan_to_num(dem_route.ravel(), nan=12.0, posinf=40.0, neginf=0.0)
    ctx_flat = ctx_u8.ravel()

    # Semillas hidrologicas: rios principales (1 = Parana/lagunas, 9 = Salado) y bordes de dominio
    row_idx = np.repeat(np.arange(h), w)
    col_idx = np.tile(np.arange(w), h)
    is_border = (row_idx == 0) | (row_idx == h - 1) | (col_idx == 0) | (col_idx == w - 1)
    is_seed = (ctx_flat == 1) | (ctx_flat == 9) | is_border

    visited = np.zeros(n, dtype=bool)
    parent = np.full(n, -1, dtype=np.int32)
    fill_m = dem_flat.copy()
    visit_order = np.empty(n, dtype=np.int32)

    heap: list[tuple[int, int]] = []
    for idx in np.flatnonzero(is_seed):
        visited[idx] = True
        z_int = int(round(float(dem_flat[idx]) * 100000.0))
        heapq.heappush(heap, (z_int, int(idx)))

    # 8 vecinos con desplazamientos precalculados y chequeo rapido de bordes
    dr = (-1, -1, -1, 0, 0, 1, 1, 1)
    dc = (-1, 0, 1, -1, 1, -1, 0, 1)
    ptr = 0

    while heap:
        z_cur, idx = heapq.heappop(heap)
        visit_order[ptr] = idx
        ptr += 1

        r = idx // w
        c = idx - r * w
        cur_fill = fill_m[idx]

        for k in range(8):
            nr = r + dr[k]
            nc = c + dc[k]
            if 0 <= nr < h and 0 <= nc < w:
                nidx = nr * w + nc
                if not visited[nidx]:
                    visited[nidx] = True
                    parent[nidx] = idx
                    nf = float(dem_flat[nidx])
                    fill_m[nidx] = nf if nf > cur_fill else cur_fill
                    dz = int(round(nf * 100000.0))
                    nz = dz if dz > z_cur else z_cur + 1
                    heapq.heappush(heap, (nz, nidx))

    acc_cells = np.ones(n, dtype=np.int32)
    for k in range(ptr - 1, -1, -1):
        idx = int(visit_order[k])
        p = int(parent[idx])
        if p >= 0:
            acc_cells[p] += acc_cells[idx]

    depth_in_sink = np.clip(fill_m - dem_flat, 0.0, 15.0).astype(np.float32)
    is_open_water = np.isin(ctx_flat, [1, 2, 9, 10])
    depth_in_sink[is_open_water] = 0.0

    return {
        "fill_m": fill_m.reshape(h, w).astype(np.float32),
        "depth_in_sink": depth_in_sink.reshape(h, w),
        "parent": parent,
        "acc_cells": acc_cells.reshape(h, w),
        "visit_order": visit_order[:ptr],
    }


def compute_depressions_outputs(
    dem_hi: np.ndarray,
    depth_in_sink: np.ndarray,
    ctx_u8: np.ndarray,
    region: dict,
    cell_area_m2: float,
) -> dict:
    h, w = dem_hi.shape
    bb = region["bbox"]

    # Enmascarar cauces abiertos como NoData -9999.0 en el GeoTIFF auxiliar para visualizacion limpia en QGIS
    tif_arr = depth_in_sink.copy()
    open_water = np.isin(ctx_u8, [1, 2, 9, 10])
    tif_arr[open_water] = -9999.0
    try:
        save_geotiff(OUT_SINK_TIF, tif_arr, gdal.GDT_Float32)
    except (PermissionError, RuntimeError) as exc:
        if OUT_SINK_TIF.exists():
            print(f"[aviso] {OUT_SINK_TIF.name} bloqueado por QGIS ({exc}); se conserva existente")
        else:
            raise

    valid_land = (~open_water) & np.isfinite(depth_in_sink)
    land_vals = depth_in_sink[valid_land]
    sinks_ge_20 = land_vals >= 0.20
    sinks_ge_50 = land_vals >= 0.50
    sinks_ge_100 = land_vals >= 1.00

    barrios = []
    for pl in region.get("places", []):
        r, c = _lonlat_to_rc(float(pl["lon"]), float(pl["lat"]), bb, w, h)
        r0, r1 = max(0, r - 1), min(h, r + 2)
        c0, c1 = max(0, c - 1), min(w, c + 2)
        win_sink = depth_in_sink[r0:r1, c0:c1]
        win_dem = dem_hi[r0:r1, c0:c1]
        barrios.append({
            "nombre": pl["name"],
            "lon": float(pl["lon"]),
            "lat": float(pl["lat"]),
            "dem_centro_m": round(float(dem_hi[r, c]), 2),
            "dem_min_3x3_m": round(float(np.min(win_dem)), 2),
            "sink_centro_m": round(float(depth_in_sink[r, c]), 2),
            "sink_max_3x3_m": round(float(np.max(win_sink)), 2),
        })

    barrios_sorted = sorted(barrios, key=lambda x: (-x["sink_max_3x3_m"], x["dem_centro_m"]))

    return {
        "tif_path": str(OUT_SINK_TIF.relative_to(ROOT)).replace("\\", "/"),
        "superficie_tierra_ha": round(float(np.sum(valid_land)) * cell_area_m2 / 10000.0, 1),
        "bajos_gt_20cm_ha": round(float(np.sum(sinks_ge_20)) * cell_area_m2 / 10000.0, 1),
        "bajos_gt_50cm_ha": round(float(np.sum(sinks_ge_50)) * cell_area_m2 / 10000.0, 1),
        "bajos_gt_100cm_ha": round(float(np.sum(sinks_ge_100)) * cell_area_m2 / 10000.0, 1),
        "profundidad_max_global_m": round(float(np.max(land_vals)) if land_vals.size else 0.0, 2),
        "barrios_muestreados": barrios_sorted,
    }


def audit_defense_profiles(dem_hi: np.ndarray, region: dict, cos_lat: float) -> dict:
    h, w = dem_hi.shape
    bb = region["bbox"]

    # Matriz de max 3x3 sobre FABDEM para separar efecto borde 30 m de brechas reales
    padded = np.pad(dem_hi, 1, mode="edge")
    dem_3x3_max = np.maximum.reduce([
        padded[0:h, 0:w], padded[0:h, 1:w + 1], padded[0:h, 2:w + 2],
        padded[1:h + 1, 0:w], padded[1:h + 1, 1:w + 1], padded[1:h + 1, 2:w + 2],
        padded[2:h + 2, 0:w], padded[2:h + 2, 1:w + 1], padded[2:h + 2, 2:w + 2],
    ])

    # 1. Sectores saguas_defensas.png sobre FABDEM
    idesf_sectors: list[dict] = []
    if SAGUAS_DEF_PNG.exists():
        _, _, rgba = decode_png_rgba(SAGUAS_DEF_PNG)
        mask = extract_saguas_defensas_mask(rgba, w, h)
        by_sec: dict[str, list[tuple[int, int]]] = {}
        for r in range(h):
            v = (r + 0.5) / h
            off = r * w
            for c in range(w):
                if mask[off + c]:
                    u = (c + 0.5) / w
                    sec = _classify_sector(u, v)
                    by_sec.setdefault(sec, []).append((r, c))

        for sec, rc_list in sorted(by_sec.items(), key=lambda kv: -len(kv[1])):
            rows = np.array([p[0] for p in rc_list], dtype=np.int32)
            cols = np.array([p[1] for p in rc_list], dtype=np.int32)
            z_raw = dem_hi[rows, cols]
            z_crest = dem_3x3_max[rows, cols]
            idesf_sectors.append({
                "sector": sec,
                "px": len(rc_list),
                "fabdem_min_m": round(float(np.min(z_raw)), 2),
                "fabdem_p10_m": round(float(np.percentile(z_raw, 10)), 2),
                "fabdem_med_m": round(float(np.median(z_raw)), 2),
                "fabdem_p90_m": round(float(np.percentile(z_raw, 90)), 2),
                "fabdem_crest3x3_med_m": round(float(np.median(z_crest)), 2),
                "px_crest3x3_bajo_14_09_m": int(np.sum(z_crest < COTA_CRECIDA_1998_M)),
                "px_crest3x3_bajo_15_50_m": int(np.sum(z_crest < COTA_UMBRAL_CRITICO_M)),
            })

    # 2. Tramos de config/defensas.json
    def_doc = json.loads(DEFENSAS_PATH.read_text(encoding="utf-8"))
    tramos_report: list[dict] = []
    for tr in def_doc.get("tramos", []):
        pts = tr.get("lonlat") or ([_uv_to_lonlat(u, v, bb) for u, v in tr["uv"]] if tr.get("uv") else [])
        if len(pts) < 2:
            continue
        length_m = _polyline_length_m(pts, cos_lat)
        cota_nom = tr.get("cota_coronamiento_m")

        # Densificar cada ~15 m para muestrear todos los pixeles sin saltos
        samples_rc = []
        for i in range(1, len(pts)):
            x0, y0 = pts[i - 1]
            x1, y1 = pts[i]
            seg_m = _polyline_length_m([pts[i - 1], pts[i]], cos_lat)
            n_steps = max(2, int(math.ceil(seg_m / 15.0)) + 1)
            for s in range(n_steps):
                t = s / (n_steps - 1)
                rc = _lonlat_to_rc(x0 + t * (x1 - x0), y0 + t * (y1 - y0), bb, w, h)
                if not samples_rc or samples_rc[-1] != rc:
                    samples_rc.append(rc)

        rows = np.array([p[0] for p in samples_rc], dtype=np.int32)
        cols = np.array([p[1] for p in samples_rc], dtype=np.int32)
        z_raw = dem_hi[rows, cols]
        z_crest = dem_3x3_max[rows, cols]

        brecha_1409 = int(np.sum(z_crest < COTA_CRECIDA_1998_M))
        brecha_1550 = int(np.sum(z_crest < COTA_UMBRAL_CRITICO_M))
        brecha_nom = (
            int(np.sum(z_crest < (float(cota_nom) - 1.50)))
            if cota_nom is not None else 0
        )

        tramos_report.append({
            "nombre": tr.get("nombre"),
            "tipologia": tr.get("tipologia"),
            "longitud_km": round(length_m / 1000.0, 2),
            "cota_nominal_m": cota_nom,
            "muestras": len(samples_rc),
            "fabdem_min_m": round(float(np.min(z_raw)), 2),
            "fabdem_med_m": round(float(np.median(z_raw)), 2),
            "fabdem_crest3x3_min_m": round(float(np.min(z_crest)), 2),
            "fabdem_crest3x3_med_m": round(float(np.median(z_crest)), 2),
            "fabdem_crest3x3_max_m": round(float(np.max(z_crest)), 2),
            "muestras_bajo_14_09_m": brecha_1409,
            "muestras_bajo_15_50_m": brecha_1550,
            "muestras_bajo_nominal_menos_1_5m": brecha_nom,
        })

    return {
        "cota_referencia_crecida_1998_m": COTA_CRECIDA_1998_M,
        "cota_umbral_critico_m": COTA_UMBRAL_CRITICO_M,
        "sectores_idesf": idesf_sectors,
        "tramos_defensas_json": tramos_report,
    }


def _dilate_bin(mask: np.ndarray, radius_px: int) -> np.ndarray:
    h, w = mask.shape
    out = mask.copy()
    for dr in range(-radius_px, radius_px + 1):
        for dc in range(-radius_px, radius_px + 1):
            if dr * dr + dc * dc > radius_px * radius_px:
                continue
            r_src0 = max(0, -dr)
            r_src1 = min(h, h - dr)
            c_src0 = max(0, -dc)
            c_src1 = min(w, w - dc)
            r_dst0 = max(0, dr)
            r_dst1 = min(h, h + dr)
            c_dst0 = max(0, dc)
            c_dst1 = min(w, w + dc)
            out[r_dst0:r_dst1, c_dst0:c_dst1] |= mask[r_src0:r_src1, c_src0:c_src1]
    return out


def _zhang_suen_thinning(bin_img: np.ndarray) -> np.ndarray:
    """Esqueletizacion topologica 1-px (Zhang-Suen) en NumPy puro (~50 ms en 1040x857)."""
    img = np.pad(bin_img.astype(np.uint8), 1, mode="constant")
    changed = True
    while changed:
        changed = False
        for step in (0, 1):
            p2 = img[:-2, 1:-1]
            p3 = img[:-2, 2:]
            p4 = img[1:-1, 2:]
            p5 = img[2:, 2:]
            p6 = img[2:, 1:-1]
            p7 = img[2:, :-2]
            p8 = img[1:-1, :-2]
            p9 = img[:-2, :-2]
            center = img[1:-1, 1:-1]

            neighbors = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9
            cond_b = (neighbors >= 2) & (neighbors <= 6)

            seq = (p2, p3, p4, p5, p6, p7, p8, p9, p2)
            transitions = np.zeros_like(center, dtype=np.uint8)
            for a, b in zip(seq[:-1], seq[1:]):
                transitions += ((a == 0) & (b == 1)).astype(np.uint8)
            cond_a = transitions == 1

            if step == 0:
                cond_c = (p2 * p4 * p6) == 0
                cond_d = (p4 * p6 * p8) == 0
            else:
                cond_c = (p2 * p4 * p8) == 0
                cond_d = (p2 * p6 * p8) == 0

            to_del = (center == 1) & cond_b & cond_a & cond_c & cond_d
            if np.any(to_del):
                center[to_del] = 0
                changed = True
    return img[1:-1, 1:-1] > 0


def _trace_skeleton_lines(skel: np.ndarray) -> list[list[tuple[int, int]]]:
    """Convierte pixeles de esqueleto 8-vecinos en cadenas ordenadas sin cruces."""
    h, w = skel.shape
    pts = set(zip(*np.nonzero(skel)))
    if not pts:
        return []

    offs = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
    adj: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for r, c in pts:
        nbs = [(r + dr, c + dc) for dr, dc in offs if (r + dr, c + dc) in pts]
        adj[(r, c)] = nbs

    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    chains: list[list[tuple[int, int]]] = []

    def edge_key(a, b):
        return (a, b) if a < b else (b, a)

    # Primero trazar desde extremos (deg == 1) y nodos de ramificacion (deg >= 3)
    starts = [p for p, nbs in adj.items() if len(nbs) != 2]
    for s in starts:
        for nb in adj[s]:
            ek = edge_key(s, nb)
            if ek in visited_edges:
                continue
            chain = [s, nb]
            visited_edges.add(ek)
            prev, cur = s, nb
            while len(adj[cur]) == 2:
                nbs = adj[cur]
                nxt = nbs[0] if nbs[1] == prev else nbs[1]
                ek2 = edge_key(cur, nxt)
                if ek2 in visited_edges:
                    break
                visited_edges.add(ek2)
                chain.append(nxt)
                prev, cur = cur, nxt
            chains.append(chain)

    # Luego ciclos cerrados puros (todos deg == 2)
    for p in adj:
        for nb in adj[p]:
            ek = edge_key(p, nb)
            if ek in visited_edges:
                continue
            chain = [p, nb]
            visited_edges.add(ek)
            prev, cur = p, nb
            while len(adj[cur]) == 2:
                nbs = adj[cur]
                nxt = nbs[0] if nbs[1] == prev else nbs[1]
                ek2 = edge_key(cur, nxt)
                if ek2 in visited_edges:
                    break
                visited_edges.add(ek2)
                chain.append(nxt)
                prev, cur = cur, nxt
                if cur == p:
                    break
            chains.append(chain)

    return chains


def _chaikin_smooth(pts: list[list[float]], iterations: int = 2) -> list[list[float]]:
    if len(pts) < 3:
        return pts
    cur = pts
    for _ in range(iterations):
        nxt = [cur[0]]
        for i in range(len(cur) - 1):
            p0, p1 = cur[i], cur[i + 1]
            nxt.append([0.75 * p0[0] + 0.25 * p1[0], 0.75 * p0[1] + 0.25 * p1[1]])
            nxt.append([0.25 * p0[0] + 0.75 * p1[0], 0.25 * p0[1] + 0.75 * p1[1]])
        nxt.append(cur[-1])
        cur = nxt
    return cur


def _dp_simplify(pts: list[list[float]], eps: float) -> list[list[float]]:
    if len(pts) <= 2:
        return pts
    ax, ay = pts[0]
    bx, by = pts[-1]
    dx, dy = bx - ax, by - ay
    denom = math.hypot(dx, dy)
    max_d = -1.0
    max_i = 0
    for i in range(1, len(pts) - 1):
        px, py = pts[i]
        if denom == 0.0:
            d = math.hypot(px - ax, py - ay)
        else:
            d = abs(dy * px - dx * py + bx * ay - by * ax) / denom
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > eps:
        left = _dp_simplify(pts[: max_i + 1], eps)
        right = _dp_simplify(pts[max_i:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def build_unified_defenses_geojson(region: dict, cos_lat: float) -> dict:
    """
    Construye una unica capa de defensas limpia (sin superposicion naranja/roja):
      - tramos de config/defensas.json (consolidada / sin_defensa)
      - contornos lineales de anillos insulares no duplicados con tramos (Alto Verde / El Pozo)
      - esqueleto vectorizado y suavizado de segmentos IDESF (saguas_defensas.png) aun no cubiertos
    """
    bb = region["bbox"]
    gr = region["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    def_doc = json.loads(DEFENSAS_PATH.read_text(encoding="utf-8"))

    features: list[dict] = []
    raster_img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(raster_img)

    def draw_lonlat_line(coords: list[list[float]]) -> None:
        pix = []
        for lon, lat in coords:
            r, c = _lonlat_to_rc(lon, lat, bb, w, h)
            pix.append((c, r))
        if len(pix) >= 2:
            draw.line(pix, fill=1, width=2)

    fid = 1
    tramos_count = 0
    for tr in def_doc.get("tramos", []):
        pts = tr.get("lonlat") or ([_uv_to_lonlat(u, v, bb) for u, v in tr["uv"]] if tr.get("uv") else [])
        if len(pts) < 2:
            continue
        tip = tr.get("tipologia") or "consolidada"
        clase = "sin_defensa" if tip == "sin_defensa" else "consolidada"
        coords = [[float(x), float(y)] for x, y in pts]
        length_km = round(_polyline_length_m(coords, cos_lat) / 1000.0, 2)
        features.append({
            "type": "Feature",
            "properties": {
                "fid_item": fid,
                "nombre": tr.get("nombre") or f"Tramo {fid}",
                "clase": clase,
                "tipologia": tip,
                "origen": "config/defensas.json",
                "cota_coronamiento_m": tr.get("cota_coronamiento_m"),
                "longitud_km": length_km,
            },
            "geometry": {"type": "LineString", "coordinates": coords},
        })
        fid += 1
        tramos_count += 1
        if clase != "sin_defensa":
            draw_lonlat_line(coords)

    # Anillos insulares: omitir Cordon Oeste (poligono interior ya representado por tramos[0])
    # y verificar cobertura contra tramos ya dibujados para no superponer lineas duplicadas.
    base_dil = _dilate_bin(np.asarray(raster_img, dtype=np.uint8) > 0, 5)
    anillos_count = 0
    for an in def_doc.get("anillos_protegidos", []):
        nombre_an = (an.get("nombre") or "").strip()
        low = nombre_an.lower()
        if "cordón oeste" in low or "cordon oeste" in low:
            continue
        pts = an.get("polygon_lonlat") or (
            [_uv_to_lonlat(u, v, bb) for u, v in an["polygon_uv"]] if an.get("polygon_uv") else []
        )
        if len(pts) < 3:
            continue
        ring = [[float(x), float(y)] for x, y in pts]
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        hits = 0
        for lon, lat in ring:
            r, c = _lonlat_to_rc(lon, lat, bb, w, h)
            if base_dil[r, c]:
                hits += 1
        # Si >= 65% de los vertices del anillo coinciden con tramos lineales existentes, evitar duplicado visual
        if hits / len(ring) >= 0.65:
            continue
        length_km = round(_polyline_length_m(ring, cos_lat) / 1000.0, 2)
        features.append({
            "type": "Feature",
            "properties": {
                "fid_item": fid,
                "nombre": nombre_an or f"Anillo {fid}",
                "clase": "consolidada",
                "tipologia": "anillo_insular",
                "origen": "config/defensas.json",
                "cota_coronamiento_m": an.get("cota_coronamiento_m"),
                "longitud_km": length_km,
            },
            "geometry": {"type": "LineString", "coordinates": ring},
        })
        fid += 1
        anillos_count += 1
        draw_lonlat_line(ring)

    # Extraer segmentos oficiales IDESF aun no cubiertos en defensas.json como esqueleto vectorial limpio
    idesf_added = 0
    idesf_km = 0.0
    if SAGUAS_DEF_PNG.exists():
        _, _, rgba = decode_png_rgba(SAGUAS_DEF_PNG)
        idesf_raw = np.frombuffer(extract_saguas_defensas_mask(rgba, w, h), dtype=np.uint8).reshape(h, w) > 0
        covered_dil = _dilate_bin(np.asarray(raster_img, dtype=np.uint8) > 0, 5)
        uncovered = idesf_raw & (~covered_dil)
        # Cierre morfologico suave (dilatar 1, erosionar 1) para unir cortes de etiquetas WMS
        d1 = _dilate_bin(uncovered, 1)
        closed = ~_dilate_bin(~d1, 1)
        skel = _zhang_suen_thinning(closed & d1)
        chains = _trace_skeleton_lines(skel)

        for ch in chains:
            if len(ch) < 6:
                continue
            raw_ll = [_rc_to_lonlat(r, c, bb, w, h) for r, c in ch]
            length_m = _polyline_length_m(raw_ll, cos_lat)
            if length_m < 220.0:
                continue
            smoothed = _dp_simplify(_chaikin_smooth(raw_ll, iterations=2), 0.00022)
            if len(smoothed) < 2:
                continue
            mid_r, mid_c = ch[len(ch) // 2]
            sec = _classify_sector((mid_c + 0.5) / w, (mid_r + 0.5) / h)
            km = round(length_m / 1000.0, 2)
            idesf_km += km
            features.append({
                "type": "Feature",
                "properties": {
                    "fid_item": fid,
                    "nombre": f"IDESF oficial - {sec}",
                    "clase": "oficial_idesf_pendiente",
                    "tipologia": "defensa_oficial_idesf",
                    "origen": "IDESF WMS saguas_defensas",
                    "cota_coronamiento_m": None,
                    "longitud_km": km,
                },
                "geometry": {"type": "LineString", "coordinates": smoothed},
            })
            fid += 1
            idesf_added += 1

    fc = {
        "type": "FeatureCollection",
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }
    OUT_UNIFIED_DEF.write_text(json.dumps(fc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "geojson_path": str(OUT_UNIFIED_DEF.relative_to(ROOT)).replace("\\", "/"),
        "tramos_modelo": tramos_count,
        "anillos_insulares_modelo": anillos_count,
        "segmentos_idesf_pendientes": idesf_added,
        "longitud_idesf_pendiente_km": round(idesf_km, 2),
        "total_features": len(features),
    }


def compute_fixed_pump_watersheds(
    dem_hi: np.ndarray,
    depth_in_sink: np.ndarray,
    ctx_u8: np.ndarray,
    pf: dict[str, np.ndarray],
    region: dict,
    cell_area_m2: float,
) -> list[dict]:
    """
    Encaja cada una de las 14 estaciones fijas a un collector D8 local (<= 180 m) fuera de cauce
    abierto, propaga cuencas aguas arriba por el arbol Priority-Flood, cruza radios censales
    y poligoniza a qgis/capas_auxiliares/microcuencas_estaciones_fijas.gpkg.
    """
    h, w = dem_hi.shape
    n = h * w
    bb = region["bbox"]
    dx_m = float(bb["world_w_km"]) * 1000.0 / w
    dy_m = float(bb["world_h_km"]) * 1000.0 / h

    cap_doc = json.loads(BOMBEO_CFG_PATH.read_text(encoding="utf-8"))
    fixed_meta = [s for s in cap_doc.get("estaciones", []) if s and s.get("tipo") == "fija"]
    city_pumps = {int(p["id"]): p for p in json.loads(CITY_PUMPS_PATH.read_text(encoding="utf-8"))}

    acc = pf["acc_cells"]
    parent = pf["parent"]
    visit_order = pf["visit_order"]
    open_water = np.isin(ctx_u8, [1, 2, 9, 10])

    # Mascara de interior protegido (anillos_protegidos + reservorios) para evitar
    # que el encaje salte hacia la planicie exterior del Salado o Parana.
    prot_img = Image.new("L", (w, h), 0)
    prot_draw = ImageDraw.Draw(prot_img)
    if DEFENSAS_PATH.exists():
        def_doc = json.loads(DEFENSAS_PATH.read_text(encoding="utf-8"))
        for an in def_doc.get("anillos_protegidos", []):
            pts = an.get("polygon_lonlat") or (
                [_uv_to_lonlat(u, v, bb) for u, v in an["polygon_uv"]] if an.get("polygon_uv") else []
            )
            if len(pts) >= 3:
                ring_pix = [_lonlat_to_rc(float(p[0]), float(p[1]), bb, w, h)[::-1] for p in pts]
                prot_draw.polygon(ring_pix, fill=1)
    if RESERVOIRS_PATH.exists():
        res_gj = json.loads(RESERVOIRS_PATH.read_text(encoding="utf-8"))
        for feat in res_gj.get("features", []):
            geom = feat.get("geometry") or {}
            polys = (
                [geom.get("coordinates") or []]
                if geom.get("type") == "Polygon"
                else (geom.get("coordinates") or [])
            )
            for poly in polys:
                if poly and len(poly[0]) >= 3:
                    ring_pix = [_lonlat_to_rc(float(p[0]), float(p[1]), bb, w, h)[::-1] for p in poly[0]]
                    prot_draw.polygon(ring_pix, fill=1)
    prot_mask = np.asarray(prot_img, dtype=np.uint8) > 0

    basin_grid = np.zeros(n, dtype=np.int32)
    claimed_pixels: set[int] = set()
    station_infos: list[dict] = []

    for label_idx, st in enumerate(fixed_meta, start=1):
        sid = int(st["id"])
        cp = city_pumps[sid]
        u, v = float(cp["u"]), float(cp["v"])
        r0 = max(1, min(h - 2, int(round(v * (h - 1)))))
        c0 = max(1, min(w - 2, int(round(u * (w - 1)))))

        # Buscar mejor celda colectora interior (<= 12 px si cae en prot_mask; fallback <= 6 px)
        best_idx = r0 * w + c0
        best_score = -1
        best_dist = 0.0
        for max_rad, require_prot in ((12, True), (6, False)):
            r2 = max_rad * max_rad
            found = False
            for dr in range(-max_rad, max_rad + 1):
                for dc in range(-max_rad, max_rad + 1):
                    if dr * dr + dc * dc > r2:
                        continue
                    rr, cc = r0 + dr, c0 + dc
                    if rr <= 0 or rr >= h - 1 or cc <= 0 or cc >= w - 1:
                        continue
                    if open_water[rr, cc]:
                        continue
                    if require_prot and not prot_mask[rr, cc]:
                        continue
                    cand_idx = rr * w + cc
                    if cand_idx in claimed_pixels:
                        continue
                    score = int(acc[rr, cc])
                    if score > best_score:
                        best_score = score
                        best_idx = cand_idx
                        best_dist = math.hypot(dc * dx_m, dr * dy_m)
                        found = True
            if found:
                break

        claimed_pixels.add(best_idx)
        basin_grid[best_idx] = label_idx
        station_infos.append({
            "label_idx": label_idx,
            "id_estacion": sid,
            "codigo": st["codigo"],
            "nombre": st["nombre"],
            "caudal_m3s": float(st["caudal_m3s"]),
            "bombas_ref": st.get("bombas_ref") or "",
            "reservorio": st.get("reservorio") or "",
            "snap_dist_m": round(best_dist, 1),
            "snap_acc_cells": int(acc.ravel()[best_idx]),
            "pour_rc": [int(best_idx // w), int(best_idx % w)],
        })

    # Propagacion topologica directa desde desembocaduras hacia cabeceras:
    # Si un pixel no es otra estacion fija, hereda la cuenca de su padre aguas abajo.
    for idx in visit_order:
        i = int(idx)
        if basin_grid[i] != 0:
            continue
        p = int(parent[i])
        if p >= 0 and basin_grid[p] != 0:
            basin_grid[i] = basin_grid[p]

    basin_2d = basin_grid.reshape(h, w)

    # Cargar cruce socio-hidrico de radios censales (R = hi byte, G = lo byte)
    radios_grid = np.zeros((h, w), dtype=np.int32)
    radios_by_idx: dict[int, dict] = {}
    if RADIOS_IDX_PATH.exists() and RADIOS_STATS_PATH.exists():
        img_r = np.asarray(Image.open(RADIOS_IDX_PATH).convert("RGB"), dtype=np.int32)
        radios_grid = (img_r[:, :, 0] << 8) | img_r[:, :, 1]
        rstats = json.loads(RADIOS_STATS_PATH.read_text(encoding="utf-8"))
        radios_by_idx = {int(r["idx"]): r for r in rstats.get("radios", [])}

    # Calcular metricas por estacion
    info_by_label = {s["label_idx"]: s for s in station_infos}
    for label_idx, info in info_by_label.items():
        mask = basin_2d == label_idx
        px = int(np.sum(mask))
        area_m2 = px * cell_area_m2
        area_ha = area_m2 / 10000.0
        area_km2 = area_m2 / 1_000_000.0
        q_m3s = info["caudal_m3s"]

        if area_km2 > 0.0:
            q_esp_km2 = q_m3s / area_km2
            # Capacidad de evacuacion en mm/h y tiempo para laminar 100 mm de lluvia efectiva
            cap_mm_h = (q_m3s * 3600.0 / area_m2) * 1000.0
            t_100mm_h = (0.10 * area_m2) / (q_m3s * 3600.0)
        else:
            q_esp_km2 = 0.0
            cap_mm_h = 0.0
            t_100mm_h = 0.0

        z_vals = dem_hi[mask]
        s_vals = depth_in_sink[mask]

        hog_est = 0.0
        sin_cloaca_est = 0.0
        if radios_by_idx and px > 0:
            r_ids, r_counts = np.unique(radios_grid[mask], return_counts=True)
            for rid, cnt in zip(r_ids.tolist(), r_counts.tolist()):
                if rid == 0 or rid not in radios_by_idx:
                    continue
                rad = radios_by_idx[rid]
                frac = min(1.0, float(cnt) / max(1, int(rad["px"])))
                h_rad = float(rad["hogares"]) * frac
                hog_est += h_rad
                sin_cloaca_est += h_rad * (float(rad["sin_red_pct"]) / 100.0)

        info.update({
            "px": px,
            "area_ha": round(area_ha, 1),
            "area_km2": round(area_km2, 3),
            "caudal_especifico_m3s_km2": round(q_esp_km2, 2),
            "cap_evacuacion_mm_h": round(cap_mm_h, 2),
            "tiempo_evac_100mm_h": round(t_100mm_h, 1),
            "z_min_m": round(float(np.min(z_vals)) if px else 0.0, 2),
            "z_med_m": round(float(np.median(z_vals)) if px else 0.0, 2),
            "z_max_m": round(float(np.max(z_vals)) if px else 0.0, 2),
            "sink_max_m": round(float(np.max(s_vals)) if px else 0.0, 2),
            "sink_med_m": round(float(np.median(s_vals)) if px else 0.0, 2),
            "hogares_cuenca": int(round(hog_est)),
            "hogares_sin_cloaca_cuenca": int(round(sin_cloaca_est)),
        })

    # Poligonizar basin_2d a GeoPackage disolviendo multiparte por estacion
    mem_drv = gdal.GetDriverByName("MEM")
    src_ds = mem_drv.Create("", w, h, 1, gdal.GDT_Int32)
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])
    dx_deg = (lon_max - lon_min) / w
    dy_deg = -(lat_max - lat_min) / h
    src_ds.SetGeoTransform([lon_min, dx_deg, 0.0, lat_max, 0.0, dy_deg])
    src_ds.SetProjection(srs.ExportToWkt())
    band = src_ds.GetRasterBand(1)
    band.SetNoDataValue(0)
    band.WriteArray(basin_2d)

    poly_mem = ogr.GetDriverByName("Memory").CreateDataSource("")
    poly_lyr = poly_mem.CreateLayer("raw", srs, ogr.wkbPolygon)
    poly_lyr.CreateField(ogr.FieldDefn("label_idx", ogr.OFTInteger))
    gdal.Polygonize(band, band, poly_lyr, 0)

    geoms_by_label: dict[int, ogr.Geometry] = {}
    for feat in poly_lyr:
        lbl = int(feat.GetField("label_idx"))
        if lbl <= 0 or lbl not in info_by_label:
            continue
        geom = feat.GetGeometryRef().Clone()
        if lbl not in geoms_by_label:
            geoms_by_label[lbl] = geom
        else:
            geoms_by_label[lbl] = geoms_by_label[lbl].Union(geom)

    try:
        if OUT_BASINS_GPKG.exists():
            OUT_BASINS_GPKG.unlink()
        gpkg_drv = ogr.GetDriverByName("GPKG")
        out_ds = gpkg_drv.CreateDataSource(str(OUT_BASINS_GPKG))
        out_lyr = out_ds.CreateLayer("microcuencas_estaciones_fijas", srs, ogr.wkbMultiPolygon)
        fields = [
            ("id_estacion", ogr.OFTInteger),
            ("codigo", ogr.OFTString),
            ("nombre", ogr.OFTString),
            ("caudal_m3s", ogr.OFTReal),
            ("area_ha", ogr.OFTReal),
            ("area_km2", ogr.OFTReal),
            ("q_esp_m3s_km2", ogr.OFTReal),
            ("cap_mm_h", ogr.OFTReal),
            ("tiempo_evac_100mm_h", ogr.OFTReal),
            ("z_min_m", ogr.OFTReal),
            ("z_med_m", ogr.OFTReal),
            ("z_max_m", ogr.OFTReal),
            ("sink_max_m", ogr.OFTReal),
            ("hogares_cuenca", ogr.OFTInteger),
            ("hogares_sin_cloaca_cuenca", ogr.OFTInteger),
        ]
        for fname, ftype in fields:
            out_lyr.CreateField(ogr.FieldDefn(fname, ftype))

        for lbl in sorted(geoms_by_label):
            info = info_by_label[lbl]
            g = ogr.ForceToMultiPolygon(geoms_by_label[lbl])
            feat = ogr.Feature(out_lyr.GetLayerDefn())
            feat.SetField("id_estacion", info["id_estacion"])
            feat.SetField("codigo", info["codigo"])
            feat.SetField("nombre", info["nombre"])
            feat.SetField("caudal_m3s", info["caudal_m3s"])
            feat.SetField("area_ha", info["area_ha"])
            feat.SetField("area_km2", info["area_km2"])
            feat.SetField("q_esp_m3s_km2", info["caudal_especifico_m3s_km2"])
            feat.SetField("cap_mm_h", info["cap_evacuacion_mm_h"])
            feat.SetField("tiempo_evac_100mm_h", info["tiempo_evac_100mm_h"])
            feat.SetField("z_min_m", info["z_min_m"])
            feat.SetField("z_med_m", info["z_med_m"])
            feat.SetField("z_max_m", info["z_max_m"])
            feat.SetField("sink_max_m", info["sink_max_m"])
            feat.SetField("hogares_cuenca", info["hogares_cuenca"])
            feat.SetField("hogares_sin_cloaca_cuenca", info["hogares_sin_cloaca_cuenca"])
            feat.SetGeometry(g)
            out_lyr.CreateFeature(feat)

        out_ds = None
    except (PermissionError, RuntimeError) as exc:
        if OUT_BASINS_GPKG.exists():
            print(f"[aviso] {OUT_BASINS_GPKG.name} bloqueado por QGIS ({exc}); se conserva existente")
        else:
            raise
    src_ds = None
    poly_mem = None

    return sorted(station_infos, key=lambda s: -s["tiempo_evac_100mm_h"])


def audit_reservoirs(dem_hi: np.ndarray, region: dict, cell_area_m2: float, cos_lat: float) -> dict:
    bb = region["bbox"]
    gr = region["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    gj = json.loads(RESERVOIRS_PATH.read_text(encoding="utf-8"))

    # Proyeccion Gauss-Kruger Faja 5 (EPSG:5347) para area exacta de cada poligono
    src_srs = osr.SpatialReference()
    src_srs.ImportFromEPSG(4326)
    src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    dst_srs = osr.SpatialReference()
    dst_srs.ImportFromEPSG(5347)
    dst_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(src_srs, dst_srs)

    items = []
    total_area_m2 = 0.0
    total_vol_1_2_m3 = 0.0
    total_vol_2_0_m3 = 0.0

    for feat in gj.get("features", []):
        props = feat.get("properties") or {}
        geom_json = feat.get("geometry") or {}
        ogr_g = ogr.CreateGeometryFromJson(json.dumps(geom_json))
        area_m2 = 0.0
        if ogr_g is not None:
            g_proj = ogr_g.Clone()
            g_proj.Transform(ct)
            area_m2 = float(g_proj.GetArea())

        # Rasterizar poligono en grilla para muestrear FABDEM
        img = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(img)
        polys = (
            [geom_json.get("coordinates") or []]
            if geom_json.get("type") == "Polygon"
            else (geom_json.get("coordinates") or [])
        )
        for poly in polys:
            if poly and len(poly[0]) >= 3:
                ring_pix = [_lonlat_to_rc(pt[0], pt[1], bb, w, h)[::-1] for pt in poly[0]]
                draw.polygon(ring_pix, fill=1)
        mask = np.asarray(img, dtype=np.uint8) > 0
        if np.any(mask):
            z_vals = dem_hi[mask]
            z_min = round(float(np.min(z_vals)), 2)
            z_med = round(float(np.median(z_vals)), 2)
            z_p90 = round(float(np.percentile(z_vals, 90)), 2)
        else:
            r, c = _lonlat_to_rc(polys[0][0][0][0], polys[0][0][0][1], bb, w, h)
            z_min = z_med = z_p90 = round(float(dem_hi[r, c]), 2)

        area_ha = area_m2 / 10000.0
        prof_nom = float(props.get("profundidad_util_m") or 1.2)
        vol_1_2 = area_m2 * prof_nom
        vol_2_0 = area_m2 * 2.0
        total_area_m2 += area_m2
        total_vol_1_2_m3 += vol_1_2
        total_vol_2_0_m3 += vol_2_0

        items.append({
            "id": props.get("id") or "",
            "nombre": props.get("nombre") or "",
            "area_exacta_ha": round(area_ha, 2),
            "area_aprox_cfg_ha": props.get("area_aprox_ha"),
            "profundidad_nom_m": prof_nom,
            "vol_nom_hm3": round(vol_1_2 / 1_000_000.0, 3),
            "vol_2_0m_hm3": round(vol_2_0 / 1_000_000.0, 3),
            "fabdem_min_m": z_min,
            "fabdem_med_m": z_med,
            "fabdem_p90_m": z_p90,
        })

    return {
        "cantidad_poligonos": len(items),
        "superficie_total_ha": round(total_area_m2 / 10000.0, 2),
        "volumen_nominal_hm3": round(total_vol_1_2_m3 / 1_000_000.0, 2),
        "volumen_a_2m_hm3": round(total_vol_2_0_m3 / 1_000_000.0, 2),
        "items": items,
    }


def write_markdown_report(report: dict) -> None:
    lines: list[str] = [
        "# Auditoria Hidro-Topografica QGIS sobre FABDEM 30 m",
        "",
        f"- **Region:** {report['meta']['region']} ({report['meta']['grid_w']}x{report['meta']['grid_h']} px, celda ~{report['meta']['dx_m']}x{report['meta']['dy_m']} m)",
        f"- **Cota referencia crecida 19/01/1998 (Parana SF 5,89 m INA):** `{report['defensas']['cota_referencia_crecida_1998_m']:.2f} m IGN`",
        f"- **Umbral critico crestas principales:** `{report['defensas']['cota_umbral_critico_m']:.2f} m IGN`",
        "",
        "## 1. Perfiles de Defensas sobre FABDEM 30 m",
        "",
        "### Tramos configurados en `config/defensas.json`",
        "",
        "| Tramo | Tipologia | Long. (km) | Cota nom. (m) | Crest 3x3 min/med/max (m) | Muestras < 14,09 m | Muestras < nom-1,5 m |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for tr in report["defensas"]["tramos_defensas_json"]:
        nom_str = f"{tr['cota_nominal_m']:.2f}" if tr["cota_nominal_m"] is not None else "-"
        lines.append(
            f"| {tr['nombre']} | {tr['tipologia']} | {tr['longitud_km']:.2f} | {nom_str} | "
            f"{tr['fabdem_crest3x3_min_m']:.2f} / {tr['fabdem_crest3x3_med_m']:.2f} / {tr['fabdem_crest3x3_max_m']:.2f} | "
            f"{tr['muestras_bajo_14_09_m']} | {tr['muestras_bajo_nominal_menos_1_5m']} |"
        )

    lines += [
        "",
        "### Sectores oficiales IDESF (`saguas_defensas.png`)",
        "",
        "| Sector | Pixeles | FABDEM min / med / p90 (m) | Crest 3x3 med (m) | Px crest < 14,09 m | Px crest < 15,50 m |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for sc in report["defensas"]["sectores_idesf"]:
        lines.append(
            f"| {sc['sector']} | {sc['px']} | {sc['fabdem_min_m']:.2f} / {sc['fabdem_med_m']:.2f} / {sc['fabdem_p90_m']:.2f} | "
            f"{sc['fabdem_crest3x3_med_m']:.2f} | {sc['px_crest3x3_bajo_14_09_m']} | {sc['px_crest3x3_bajo_15_50_m']} |"
        )

    ud = report["defensas_unificadas"]
    lines += [
        "",
        f"### Capa unificada sin superposiciones (`{ud['geojson_path']}`)",
        f"- Tramos modelo (`defensas.json`): **{ud['tramos_modelo']}** + Anillos insulares no duplicados: **{ud['anillos_insulares_modelo']}**.",
        f"- Segmentos IDESF faltantes vectorizados por esqueleto: **{ud['segmentos_idesf_pendientes']}** (**{ud['longitud_idesf_pendiente_km']:.2f} km**, Defensa Este / Santo Tome / Rincón NE).",
        "- Todo representado como una **unica linea roja unificada** en QGIS (`consolidada` + `oficial_idesf_pendiente`) y discontinua roja clara (`sin_defensa`).",
        "",
        "## 2. Microcuencas de Aporte por Estacion de Bombeo Fija (14 estaciones)",
        "",
        "| Codigo | Estacion | Caudal (m3/s) | Area (ha) | Q esp. (m3/s/km2) | Cap. (mm/h) | Evac. 100 mm (h) | Z min/med (m) | Sink max (m) | Hogares / Sin cloaca |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for s in report["microcuencas_bombeo"]:
        lines.append(
            f"| {s['codigo']} | {s['nombre']} | {s['caudal_m3s']:.2f} | {s['area_ha']:.1f} | "
            f"{s['caudal_especifico_m3s_km2']:.2f} | {s['cap_evacuacion_mm_h']:.2f} | {s['tiempo_evac_100mm_h']:.1f} | "
            f"{s['z_min_m']:.2f} / {s['z_med_m']:.2f} | {s['sink_max_m']:.2f} | "
            f"{s['hogares_cuenca']:,} / {s['hogares_sin_cloaca_cuenca']:,} |"
        )

    res = report["reservorios"]
    lines += [
        "",
        "## 3. Auditoria de Reservorios Pluviales (`reservorios_santa_fe.geojson`)",
        "",
        f"- **Poligonos auditados:** {res['cantidad_poligonos']} | **Superficie total:** {res['superficie_total_ha']:.2f} ha",
        f"- **Volumen de regulacion nominal (prof. util ~1,20 m):** `{res['volumen_nominal_hm3']:.2f} hm3` (`{res['volumen_a_2m_hm3']:.2f} hm3` a 2,00 m).",
        "",
        "| ID | Reservorio | Area geom. (ha) | Area cfg (ha) | Vol. nom. (hm3) | Vol. 2 m (hm3) | FABDEM min / med / p90 (m) |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for it in res["items"]:
        cfg_ha = f"{it['area_aprox_cfg_ha']}" if it["area_aprox_cfg_ha"] is not None else "-"
        lines.append(
            f"| {it['id']} | {it['nombre']} | {it['area_exacta_ha']:.2f} | {cfg_ha} | "
            f"{it['vol_nom_hm3']:.3f} | {it['vol_2_0m_hm3']:.3f} | "
            f"{it['fabdem_min_m']:.2f} / {it['fabdem_med_m']:.2f} / {it['fabdem_p90_m']:.2f} |"
        )

    dep = report["depresiones_cerradas"]
    lines += [
        "",
        "## 4. Depresiones Cerradas y Bajos Urbanos (`depresiones_fabdem.tif`)",
        "",
        f"- Bajos > 0,20 m: **{dep['bajos_gt_20cm_ha']:.1f} ha** | > 0,50 m: **{dep['bajos_gt_50cm_ha']:.1f} ha** | > 1,00 m: **{dep['bajos_gt_100cm_ha']:.1f} ha** (max global: `{dep['profundidad_max_global_m']:.2f} m`).",
        "",
        "| Barrio / Referencia | DEM centro (m) | DEM min 3x3 (m) | Sink centro (m) | Sink max 3x3 (m) |",
        "|---|---:|---:|---:|---:|",
    ]
    for b in dep["barrios_muestreados"][:15]:
        lines.append(
            f"| {b['nombre']} | {b['dem_centro_m']:.2f} | {b['dem_min_3x3_m']:.2f} | "
            f"{b['sink_centro_m']:.2f} | {b['sink_max_3x3_m']:.2f} |"
        )

    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    t0 = time.time()
    OUT_AUX_DIR.mkdir(parents=True, exist_ok=True)
    region = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    bb = region["bbox"]
    gr = region["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    lat_mid = 0.5 * (float(bb["lat_min"]) + float(bb["lat_max"]))
    cos_lat = math.cos(math.radians(lat_mid))
    dx_m = float(bb["world_w_km"]) * 1000.0 / w
    dy_m = float(bb["world_h_km"]) * 1000.0 / h
    cell_area_m2 = dx_m * dy_m

    print("[1/6] Remuestreando FABDEM 30 m y rasterizando vectores...")
    dem_hi = warp_fabdem(w, h)
    _risk_u8, ctx_u8 = rasterize_layers_from_vectors(dem_hi)
    dem_route = _build_routing_dem(dem_hi, bb, w, h)

    print("[2/6] Ejecutando Priority-Flood exacto y acumulacion D8...")
    pf = run_priority_flood(dem_route, ctx_u8)

    print("[3/6] Exportando depresiones_fabdem.tif y estadisticas de barrios...")
    dep_report = compute_depressions_outputs(dem_hi, pf["depth_in_sink"], ctx_u8, region, cell_area_m2)

    print("[4/6] Auditando perfiles de defensas sobre FABDEM y construyendo defensas_unificadas.geojson...")
    def_report = audit_defense_profiles(dem_hi, region, cos_lat)
    unified_report = build_unified_defenses_geojson(region, cos_lat)

    print("[5/6] Delimitando 14 microcuencas de bombeo fijo + cruce socio-hidrico...")
    basins_report = compute_fixed_pump_watersheds(
        dem_hi, pf["depth_in_sink"], ctx_u8, pf, region, cell_area_m2
    )

    print("[6/6] Auditando reservorios pluviales y escribiendo reportes...")
    res_report = audit_reservoirs(dem_hi, region, cell_area_m2, cos_lat)

    report = {
        "meta": {
            "region": region.get("name") or "Gran Santa Fe",
            "grid_w": w,
            "grid_h": h,
            "dx_m": round(dx_m, 2),
            "dy_m": round(dy_m, 2),
            "cell_area_m2": round(cell_area_m2, 1),
            "elapsed_s": round(time.time() - t0, 2),
        },
        "defensas": def_report,
        "defensas_unificadas": unified_report,
        "depresiones_cerradas": dep_report,
        "microcuencas_bombeo": basins_report,
        "reservorios": res_report,
    }
    OUT_JSON.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_markdown_report(report)

    print(
        f"OK auditoria completada en {report['meta']['elapsed_s']}s | "
        f"cuencas={len(basins_report)} | defensas_unif={unified_report['total_features']} | "
        f"res={res_report['cantidad_poligonos']} ({res_report['superficie_total_ha']} ha)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
