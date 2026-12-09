#!/usr/bin/env python3
"""
Descarga offline desde el WMS oficial de IDESF (https://aswe.santafe.gov.ar/idesf/wms)
las capas de referencia hidrica para el BBOX de config/region_santa_fe.json:
  - MACurvasHistoricas + MACurvasTeoricas -> assets/idesf_riesgo.png (1040x857 RGBA, A=255)
  - scit_cobertura_agua_190198, saguas_defensas, saguas_estaciones_bombeo -> datos/idesf_ref/
  - Auditoria geometrica de config/defensas.json + assets/osm_lines.json vs saguas_defensas

100% biblioteca estandar de Python (sin Pillow/NumPy), compatible con Windows y CI Linux.
"""

from __future__ import annotations

import argparse
import collections
import json
import math
import ssl
import struct
import sys
import time
import urllib.request
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "region_santa_fe.json"
DEFENSAS_PATH = ROOT / "config" / "defensas.json"
OSM_LINES_PATH = ROOT / "assets" / "osm_lines.json"
PUMPS_PATH = ROOT / "assets" / "city_pumps.json"
OUT_ASSET = ROOT / "assets" / "idesf_riesgo.png"
OUT_CANALES_CFG = ROOT / "config" / "canales_idesf.json"
REF_DIR = ROOT / "datos" / "idesf_ref"

WMS_BASE = "https://aswe.santafe.gov.ar/idesf/wms"
PNG_SIG = b"\x89PNG\r\n\x1a\n"

WMS_LAYERS = [
    ("MACurvasHistoricas", "MACurvasHistoricas.png", True),
    ("MACurvasTeoricas", "MACurvasTeoricas.png", True),
    ("MACanales", "MACanales.png", True),
    ("scit_cobertura_agua_190198", "scit_cobertura_agua_190198.png", True),
    ("saguas_defensas", "saguas_defensas.png", False),
    ("saguas_estaciones_bombeo", "saguas_estaciones_bombeo.png", False),
]


def decode_png_rgba(path: Path) -> tuple[int, int, bytearray]:
    """Decodifica un PNG 8-bit RGB/RGBA no entrelazado a (width, height, bytearray RGBA)."""
    data = path.read_bytes()
    if data[:8] != PNG_SIG:
        raise ValueError(f"{path} no es un PNG valido")

    pos = 8
    w = h = bd = ct = 0
    idat_parts: list[bytes] = []
    while pos < len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        ctype = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bd, ct, _comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if bd != 8 or ct not in (2, 6) or inter != 0:
                raise ValueError(f"Formato PNG no soportado en {path}: bd={bd} ct={ct} inter={inter}")
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break

    bpp = 4 if ct == 6 else 3
    stride = w * bpp
    raw = zlib.decompress(b"".join(idat_parts))
    out = bytearray(w * h * 4)
    prev = bytearray(stride)
    src = 0

    for row in range(h):
        ftype = raw[src]
        src += 1
        scan = bytearray(raw[src : src + stride])
        src += stride

        if ftype == 1:
            for i in range(bpp, stride):
                scan[i] = (scan[i] + scan[i - bpp]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = scan[i - bpp] if i >= bpp else 0
                scan[i] = (scan[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = scan[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                scan[i] = (scan[i] + pr) & 0xFF
        elif ftype != 0:
            raise ValueError(f"Filtro PNG desconocido: {ftype}")

        prev = scan
        dst = row * w * 4
        if bpp == 4:
            out[dst : dst + stride] = scan
        else:
            for x in range(w):
                si = x * 3
                di = dst + x * 4
                out[di] = scan[si]
                out[di + 1] = scan[si + 1]
                out[di + 2] = scan[si + 2]
                out[di + 3] = 255

    return w, h, out


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)


def encode_png_rgba(w: int, h: int, rgba: bytes | bytearray) -> bytes:
    """Codifica un buffer RGBA (w*h*4) como PNG valido usando solo zlib."""
    if len(rgba) != w * h * 4:
        raise ValueError(f"Longitud RGBA invalida: {len(rgba)} != {w * h * 4}")
    stride = w * 4
    raw = bytearray((stride + 1) * h)
    mv = memoryview(rgba)
    for row in range(h):
        d = row * (stride + 1)
        raw[d] = 0
        raw[d + 1 : d + 1 + stride] = mv[row * stride : (row + 1) * stride]
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    compressed = zlib.compress(bytes(raw), level=9)
    return PNG_SIG + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", compressed) + _png_chunk(b"IEND", b"")


def is_valid_png_file(path: Path, expected_wh: tuple[int, int] | None = None) -> bool:
    if not path.exists() or path.stat().st_size < 64:
        return False
    data = path.read_bytes()
    if data[:8] != PNG_SIG or b"IHDR" not in data[:40]:
        return False
    if expected_wh is not None:
        w, h = struct.unpack(">II", data[16:24])
        if (w, h) != expected_wh:
            return False
    return True


def fetch_wms_bytes(url: str, retries: int = 5, timeout: int = 35) -> bytes:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                data = resp.read()
            if data[:8] != PNG_SIG:
                snippet = data[:180].decode("utf-8", "ignore").replace("\n", " ")
                raise RuntimeError(f"Respuesta no-PNG del WMS: {snippet}")
            return data
        except Exception as exc:
            last_err = exc
            if attempt < retries:
                wait_s = 2 * attempt
                print(f"  Reintento {attempt}/{retries} tras error ({exc}); esperando {wait_s}s...", flush=True)
                time.sleep(wait_s)
    raise RuntimeError(f"Fallo WMS tras {retries} intentos: {last_err}")


def download_idesf_layers(cfg: dict, force: bool = False) -> dict[str, Path]:
    REF_DIR.mkdir(parents=True, exist_ok=True)
    bb = cfg["bbox"]
    gr = cfg["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    bbox_str = f"{bb['lon_min']},{bb['lat_min']},{bb['lon_max']},{bb['lat_max']}"

    saved: dict[str, Path] = {}
    for layer, filename, fetch_legend in WMS_LAYERS:
        out_path = REF_DIR / filename
        if not force and is_valid_png_file(out_path, (w, h)):
            print(f"[cache] {layer} -> {out_path.relative_to(ROOT)}")
        else:
            url = (
                f"{WMS_BASE}?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetMap"
                f"&LAYERS={layer}&STYLES=&SRS=EPSG:4326&BBOX={bbox_str}"
                f"&WIDTH={w}&HEIGHT={h}&FORMAT=image/png&TRANSPARENT=true"
            )
            print(f"[wms] Descargando {layer} ({w}x{h})...", flush=True)
            data = fetch_wms_bytes(url)
            out_path.write_bytes(data)
            print(f"      OK {len(data):,} bytes -> {out_path.relative_to(ROOT)}")
        saved[layer] = out_path

        if fetch_legend:
            leg_path = REF_DIR / f"legend_{filename}"
            if force or not is_valid_png_file(leg_path):
                leg_url = (
                    f"{WMS_BASE}?SERVICE=WMS&VERSION=1.1.1&REQUEST=GetLegendGraphic"
                    f"&LAYER={layer}&FORMAT=image/png"
                )
                try:
                    leg_data = fetch_wms_bytes(leg_url, retries=3, timeout=20)
                    leg_path.write_bytes(leg_data)
                except Exception as exc:
                    print(f"      Aviso: leyenda {layer} omitida ({exc})")

    return saved


def classify_curves_channel(rgba: bytearray, w: int, h: int, filter_blue_text: bool = False) -> bytearray:
    """
    Clasifica cada pixel de una capa WMS de lineas en:
      0   = vacio
      140 = trazo fino (POT / sin defensa o contorno tenue)
      255 = trazo fuerte (curva historica o teorica contenida)
    """
    n = w * h
    painted = bytearray(n)
    core = bytearray(n)
    for i in range(n):
        j = i * 4
        a = rgba[j + 3]
        if a <= 20:
            continue
        if filter_blue_text:
            r, g, b = rgba[j], rgba[j + 1], rgba[j + 2]
            if r < 50 and g < 50 and b > 180:
                continue
        painted[i] = 1
        if a >= 180:
            core[i] = 1

    # Detectar bloques 2x2 de nucleo opaco (alpha >= 180) para separar trazos gruesos vs trazos finos POT
    block = bytearray(n)
    for row in range(h - 1):
        off = row * w
        for col in range(w - 1):
            idx = off + col
            if core[idx] and core[idx + 1] and core[idx + w] and core[idx + w + 1]:
                block[idx] = 1

    out = bytearray(n)
    for row in range(h):
        off = row * w
        for col in range(w):
            idx = off + col
            if not painted[idx]:
                continue
            is_thick = block[idx]
            if not is_thick and col > 0:
                is_thick = block[idx - 1]
            if not is_thick and row > 0:
                is_thick = block[idx - w]
            if not is_thick and row > 0 and col > 0:
                is_thick = block[idx - w - 1]
            out[idx] = 255 if is_thick else 140
    return out


def extract_saguas_defensas_mask(rgba: bytearray, w: int, h: int) -> bytearray:
    """Extrae unicamente los trazos azules de saguas_defensas (excluyendo rotulos oscuros)."""
    n = w * h
    mask = bytearray(n)
    for i in range(n):
        j = i * 4
        if rgba[j + 3] > 20 and rgba[j + 2] > 120 and rgba[j] < 50 and rgba[j + 1] < 50:
            mask[i] = 1
    return mask


def build_idesf_riesgo_asset(paths: dict[str, Path], w: int, h: int) -> dict[str, int]:
    """Compila assets/idesf_riesgo.png (RGBA con A=255 siempre)."""
    wh, hh, hist_rgba = decode_png_rgba(paths["MACurvasHistoricas"])
    wt, ht, teor_rgba = decode_png_rgba(paths["MACurvasTeoricas"])
    wd, hd, def_rgba = decode_png_rgba(paths["saguas_defensas"])
    if (wh, hh) != (w, h) or (wt, ht) != (w, h) or (wd, hd) != (w, h):
        raise ValueError("Dimensiones incompatibles entre capas IDESF descargadas")

    ch_r = classify_curves_channel(hist_rgba, w, h, filter_blue_text=False)
    ch_g = classify_curves_channel(teor_rgba, w, h, filter_blue_text=True)
    def_mask = extract_saguas_defensas_mask(def_rgba, w, h)

    n = w * h
    out = bytearray(n * 4)
    r_thin = r_thick = g_thin = g_thick = b_cnt = 0
    for i in range(n):
        j = i * 4
        rv = ch_r[i]
        gv = ch_g[i]
        bv = 255 if def_mask[i] else 0
        out[j] = rv
        out[j + 1] = gv
        out[j + 2] = bv
        out[j + 3] = 255
        if rv == 140:
            r_thin += 1
        elif rv == 255:
            r_thick += 1
        if gv == 140:
            g_thin += 1
        elif gv == 255:
            g_thick += 1
        if bv:
            b_cnt += 1

    OUT_ASSET.parent.mkdir(parents=True, exist_ok=True)
    OUT_ASSET.write_bytes(encode_png_rgba(w, h, out))
    return {
        "r_thin": r_thin,
        "r_thick": r_thick,
        "g_thin": g_thin,
        "g_thick": g_thick,
        "b_def": b_cnt,
        "bytes": OUT_ASSET.stat().st_size,
    }


def _rasterize_polyline_uv(mask: bytearray, w: int, h: int, pts_uv: list[list[float]], val: int = 1) -> None:
    for k in range(len(pts_uv) - 1):
        u0, v0 = pts_uv[k]
        u1, v1 = pts_uv[k + 1]
        x0, y0 = u0 * (w - 1), v0 * (h - 1)
        x1, y1 = u1 * (w - 1), v1 * (h - 1)
        steps = max(1, int(math.ceil(math.hypot(x1 - x0, y1 - y0) * 2.0)))
        for s in range(steps + 1):
            t = s / steps
            ut = u0 + (u1 - u0) * t
            vt = v0 + (v1 - v0) * t
            if 0.0 <= ut <= 1.0 and 0.0 <= vt <= 1.0:
                c = min(w - 1, max(0, round(ut * (w - 1))))
                r = min(h - 1, max(0, round(vt * (h - 1))))
                mask[r * w + c] = val


def _dilate_mask(mask: bytearray, w: int, h: int, radius: int) -> bytearray:
    """Dilatacion euclidiana rapida via BFS multi-fuente en grilla (O(N))."""
    n = w * h
    dist = [-1] * n
    q: collections.deque[int] = collections.deque()
    for i in range(n):
        if mask[i]:
            dist[i] = 0
            q.append(i)
    while q:
        cur = q.popleft()
        d = dist[cur]
        if d >= radius:
            continue
        r = cur // w
        c = cur - r * w
        nd = d + 1
        if c > 0 and dist[cur - 1] == -1:
            dist[cur - 1] = nd
            q.append(cur - 1)
        if c < w - 1 and dist[cur + 1] == -1:
            dist[cur + 1] = nd
            q.append(cur + 1)
        if r > 0 and dist[cur - w] == -1:
            dist[cur - w] = nd
            q.append(cur - w)
        if r < h - 1 and dist[cur + w] == -1:
            dist[cur + w] = nd
            q.append(cur + w)
    return bytearray(1 if d != -1 else 0 for d in dist)


def _classify_sector(u: float, v: float) -> str:
    if u < 0.28 and v > 0.72:
        return "Santo Tome (Oeste Salado)"
    if u < 0.38:
        return "Defensa Oeste (RN A007 / Salado)"
    if u < 0.56 and v > 0.69 and u > 0.39:
        return "Alto Verde"
    if u < 0.55:
        return "Defensa Este (Costanera / Puerto / Sur)"
    if u < 0.62 and v >= 0.58:
        return "El Pozo / UNL"
    if v >= 0.71:
        return "Colastine Sur"
    return "La Guardia / Colastine Norte / Rincon"


def audit_defenses_and_pumps(cfg: dict, paths: dict[str, Path], tol_px: int = 6) -> dict:
    bb = cfg["bbox"]
    gr = cfg["grid"]
    w, h = int(gr["w"]), int(gr["h"])
    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])

    def lonlat_to_uv(pts):
        return [[(lon - lon_min) / (lon_max - lon_min), (lat_max - lat) / (lat_max - lat_min)] for lon, lat in pts]

    _, _, def_rgba = decode_png_rgba(paths["saguas_defensas"])
    idesf_def = extract_saguas_defensas_mask(def_rgba, w, h)

    # 1. Rasterizar defensas configuradas (tramos consolidados + perimetros de anillos) y defensas OSM
    model_cfg_mask = bytearray(w * h)
    if DEFENSAS_PATH.exists():
        def_doc = json.loads(DEFENSAS_PATH.read_text(encoding="utf-8"))
        for tr in def_doc.get("tramos", []):
            if tr.get("tipologia") == "sin_defensa":
                continue
            pts = tr.get("uv") or (lonlat_to_uv(tr["lonlat"]) if tr.get("lonlat") else [])
            if len(pts) >= 2:
                _rasterize_polyline_uv(model_cfg_mask, w, h, pts, 1)
        for an in def_doc.get("anillos_protegidos", []):
            nombre_an = (an.get("nombre") or "").lower()
            # El poligono "Cordon Oeste" es una mascara interior hasta lon -60.706; su defensa real ya viene en tramos[0]
            if "cordón oeste" in nombre_an or "cordon oeste" in nombre_an:
                continue
            pts = an.get("polygon_uv") or (lonlat_to_uv(an["polygon_lonlat"]) if an.get("polygon_lonlat") else [])
            if len(pts) >= 3:
                _rasterize_polyline_uv(model_cfg_mask, w, h, pts + [pts[0]], 1)

    model_osm_mask = bytearray(w * h)
    if OSM_LINES_PATH.exists():
        for ln in json.loads(OSM_LINES_PATH.read_text(encoding="utf-8")):
            if ln.get("t") == "d" and len(ln.get("p", [])) >= 2:
                _rasterize_polyline_uv(model_osm_mask, w, h, ln["p"], 1)

    combined_mask = bytearray(1 if (model_cfg_mask[i] or model_osm_mask[i]) else 0 for i in range(w * h))
    cfg_dil = _dilate_mask(model_cfg_mask, w, h, tol_px)
    comb_dil = _dilate_mask(combined_mask, w, h, tol_px)

    # 2. Estadisticas globales y por sector
    sectors: dict[str, dict[str, int]] = {}
    total_px = cov_cfg = cov_comb = 0
    uncovered_mask = bytearray(w * h)

    for row in range(h):
        v = (row + 0.5) / h
        off = row * w
        for col in range(w):
            idx = off + col
            if not idesf_def[idx]:
                continue
            u = (col + 0.5) / w
            sec = _classify_sector(u, v)
            st = sectors.setdefault(sec, {"total_px": 0, "cubierto_defensas_json": 0, "cubierto_con_osm": 0})
            st["total_px"] += 1
            total_px += 1
            if cfg_dil[idx]:
                st["cubierto_defensas_json"] += 1
                cov_cfg += 1
            if comb_dil[idx]:
                st["cubierto_con_osm"] += 1
                cov_comb += 1
            else:
                uncovered_mask[idx] = 1

    # 3. Comparacion saguas_estaciones_bombeo vs assets/city_pumps.json
    pump_report: dict = {}
    if "saguas_estaciones_bombeo" in paths and PUMPS_PATH.exists():
        _, _, pb_rgba = decode_png_rgba(paths["saguas_estaciones_bombeo"])
        city_pumps = json.loads(PUMPS_PATH.read_text(encoding="utf-8"))
        # Marcadores cuadrados/circulares marrones de estaciones de bombeo (R>90, G>35, B<30)
        pb_mask = bytearray(w * h)
        for i in range(w * h):
            j = i * 4
            if pb_rgba[j + 3] > 20 and pb_rgba[j] > 90 and pb_rgba[j + 1] > 35 and pb_rgba[j + 2] < 30:
                pb_mask[i] = 1
        # Componentes conexas
        seen = bytearray(w * h)
        clusters = []
        for i in range(w * h):
            if not pb_mask[i] or seen[i]:
                continue
            q = collections.deque([i])
            seen[i] = 1
            pts = []
            while q:
                c_idx = q.popleft()
                pts.append(c_idx)
                rr = c_idx // w
                cc = c_idx - rr * w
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

        world_w = float(bb["world_w_km"]) * 1000.0
        world_h = float(bb["world_h_km"]) * 1000.0
        matched_250 = 0
        matched_500 = 0
        unmatched = []
        for cu, cv in clusters:
            best_m = min(math.hypot((cu - p["u"]) * world_w, (cv - p["v"]) * world_h) for p in city_pumps)
            if best_m <= 250.0:
                matched_250 += 1
            if best_m <= 500.0:
                matched_500 += 1
            else:
                lon = lon_min + cu * (lon_max - lon_min)
                lat = lat_max - cv * (lat_max - lat_min)
                unmatched.append({"lon": round(lon, 5), "lat": round(lat, 5), "nearest_m": round(best_m)})
        pump_report = {
            "idesf_clusters": len(clusters),
            "city_pumps_total": len(city_pumps),
            "matched_250m": matched_250,
            "matched_500m": matched_500,
            "unmatched_gt_500m": unmatched,
        }

    # 4. Generar imagen visual auditoria_defensas.png sobre fondo agua 1998
    _, _, w98_rgba = decode_png_rgba(paths["scit_cobertura_agua_190198"])
    vis = bytearray(w * h * 4)
    cfg_vis = _dilate_mask(model_cfg_mask, w, h, 1)
    osm_vis = _dilate_mask(model_osm_mask, w, h, 1)
    def_vis = _dilate_mask(idesf_def, w, h, 1)
    unc_vis = _dilate_mask(uncovered_mask, w, h, 1)

    for i in range(w * h):
        j = i * 4
        # Fondo suave de cobertura agua 1998 (agua azul grisaceo claro vs tierra oscura)
        is_water_98 = w98_rgba[j + 1] > w98_rgba[j + 2] + 20
        r, g, b = (28, 62, 92) if is_water_98 else (22, 26, 33)
        if def_vis[i]:
            r, g, b = (56, 189, 248)  # Azul claro: saguas_defensas IDESF
        if osm_vis[i]:
            r, g, b = (163, 230, 53)  # Verde lima: defensas OSM
        if cfg_vis[i]:
            r, g, b = (251, 146, 60)  # Naranja: defensas.json actual
        if unc_vis[i]:
            r, g, b = (244, 63, 94)   # Rojo: saguas_defensas NO cubierto (> tol_px)
        vis[j] = r
        vis[j + 1] = g
        vis[j + 2] = b
        vis[j + 3] = 255

    audit_img_path = REF_DIR / "auditoria_defensas.png"
    audit_img_path.write_bytes(encode_png_rgba(w, h, vis))

    sector_summary = {}
    for sec, st in sorted(sectors.items()):
        tot = st["total_px"]
        sector_summary[sec] = {
            **st,
            "pct_defensas_json": round(st["cubierto_defensas_json"] / tot * 100.0, 1) if tot else 0.0,
            "pct_con_osm": round(st["cubierto_con_osm"] / tot * 100.0, 1) if tot else 0.0,
        }

    report = {
        "tolerancia_px": tol_px,
        "tolerancia_m_aprox": round(tol_px * (float(bb["world_w_km"]) * 1000.0 / w)),
        "saguas_defensas_px": total_px,
        "cubierto_defensas_json_px": cov_cfg,
        "cubierto_defensas_json_pct": round(cov_cfg / total_px * 100.0, 1) if total_px else 0.0,
        "cubierto_con_osm_px": cov_comb,
        "cubierto_con_osm_pct": round(cov_comb / total_px * 100.0, 1) if total_px else 0.0,
        "por_sector": sector_summary,
        "bombeo_vs_idesf": pump_report,
    }
    (REF_DIR / "auditoria_defensas.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def export_idesf_canales_grid(paths: dict[str, Path], cfg: dict) -> int:
    """Proyecta los trazos cian-azul de MACanales.png a la grilla de simulacion SWxSH."""
    if "MACanales" not in paths:
        return 0
    bb = cfg["bbox"]
    gr = cfg["grid"]
    sw, sh = int(gr["sw"]), int(gr["sh"])
    lon_min, lon_max = float(bb["lon_min"]), float(bb["lon_max"])
    lat_min, lat_max = float(bb["lat_min"]), float(bb["lat_max"])

    w, h, rgba = decode_png_rgba(paths["MACanales"])
    cells: set[int] = set()
    for row in range(h):
        lat = lat_max - ((row + 0.5) / h) * (lat_max - lat_min)
        sr = min(sh - 1, (row * sh) // h)
        off = row * w
        for col in range(w):
            j = (off + col) * 4
            a = rgba[j + 3]
            if a < 80:
                continue
            r, g, b = rgba[j], rgba[j + 1], rgba[j + 2]
            if b >= 190 and g >= 100 and r <= 60:
                lon = lon_min + ((col + 0.5) / w) * (lon_max - lon_min)
                if lon >= -60.62 and lat <= -31.65:
                    continue
                sc = min(sw - 1, (col * sw) // w)
                cells.add(sr * sw + sc)

    ordered = sorted(cells)
    doc = {
        "fuente": "IDESF WMS MACanales (Red de Canales de Drenaje)",
        "sw": sw,
        "sh": sh,
        "celdas": ordered,
    }
    OUT_CANALES_CFG.parent.mkdir(parents=True, exist_ok=True)
    OUT_CANALES_CFG.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    return len(ordered)


def main() -> int:
    parser = argparse.ArgumentParser(description="Descarga capas WMS de IDESF, compila assets/idesf_riesgo.png y audita defensas.")
    parser.add_argument("--force", action="store_true", help="Re-descargar todas las capas aunque existan en cache local.")
    parser.add_argument("--no-audit", action="store_true", help="Omitir auditoria de config/defensas.json vs saguas_defensas.")
    parser.add_argument("--tol-px", type=int, default=6, help="Tolerancia en pixeles para auditoria de defensas (default: 6 ~150m).")
    args = parser.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    w, h = int(cfg["grid"]["w"]), int(cfg["grid"]["h"])

    paths = download_idesf_layers(cfg, force=args.force)
    stats = build_idesf_riesgo_asset(paths, w, h)
    n_can = export_idesf_canales_grid(paths, cfg)
    print(
        f"[asset] {OUT_ASSET.relative_to(ROOT)} ({w}x{h}, {stats['bytes'] // 1024} KB) | "
        f"R_hist={stats['r_thick']}+{stats['r_thin']} px | "
        f"G_teor={stats['g_thick']}+{stats['g_thin']} px | "
        f"B_def={stats['b_def']} px | MACanales_celdas={n_can}"
    )

    if not args.no_audit:
        rep = audit_defenses_and_pumps(cfg, paths, tol_px=args.tol_px)
        print(
            f"[audit] saguas_defensas={rep['saguas_defensas_px']} px | "
            f"defensas.json={rep['cubierto_defensas_json_pct']}% | "
            f"defensas+OSM={rep['cubierto_con_osm_pct']}% (tol ~{rep['tolerancia_m_aprox']} m)"
        )
        for sec, st in rep["por_sector"].items():
            print(f"  - {sec}: {st['pct_defensas_json']}% json / {st['pct_con_osm']}% con OSM ({st['total_px']} px)")
        if rep["bombeo_vs_idesf"]:
            pb = rep["bombeo_vs_idesf"]
            print(
                f"[audit] bombeos IDESF={pb['idesf_clusters']} clusters | "
                f"<=250m: {pb['matched_250m']} | <=500m: {pb['matched_500m']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
