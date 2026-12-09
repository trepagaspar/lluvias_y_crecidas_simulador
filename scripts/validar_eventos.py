#!/usr/bin/env python3
"""
Validador hidraulico y benchmark de rendimiento de Fase 6 (solo Python estandar + Node.js).
Ejecuta `src/sim-engine.js` sobre los assets reales del proyecto para verificar:
  - Test A: Cierre de balance de masa (< 1% error) en tormenta 90 mm / 2 h.
  - Test B: Benchmark CPU (ms por subpaso y ms por frame).
  - Test C: Evaluacion de escenarios base (3,30 m / Rios hoy) y eventos historicos si existen.
"""

import json
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def decode_png_rgba(path: Path) -> bytes:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} no es un PNG valido")

    pos = 8
    w = h = bd = ct = 0
    idat_parts = []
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

    return bytes(out)


NODE_RUNNER = r"""
import fs from "node:fs";
import path from "node:path";
import { performance } from "node:perf_hooks";
import { createSimEngine } from "./src/sim-engine.js";

const tmpDir = process.argv[2];
const regionCfg = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
const cityPumps = JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8"));
const osmLines = JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8"));
const liveData = fs.existsSync("./datos_en_vivo.json")
  ? JSON.parse(fs.readFileSync("./datos_en_vivo.json", "utf8"))
  : null;

const ov = regionCfg.research_overrides || {};
const loadOv = key => (ov[key] && fs.existsSync(ov[key]) ? JSON.parse(fs.readFileSync(ov[key], "utf8")) : null);

const demRGBA = fs.readFileSync(path.join(tmpDir, "dem.rgba"));
const layersRGBA = fs.readFileSync(path.join(tmpDir, "layers.rgba"));
const acumRGBA = fs.readFileSync(path.join(tmpDir, "acum.rgba"));
const impervPath = path.join(tmpDir, "imperv.rgba");
const impervRGBA = fs.existsSync(impervPath) ? fs.readFileSync(impervPath) : null;

const bb = regionCfg.bbox;
const gr = regionCfg.grid;
const hy = regionCfg.hydrometry;
const cfg = {
  W: gr.w,
  H: gr.h,
  MW: gr.mw,
  MH: gr.mh,
  SW: gr.sw,
  SH: gr.sh,
  lonMin: bb.lon_min,
  lonMax: bb.lon_max,
  latMin: bb.lat_min,
  latMax: bb.lat_max,
  worldW: bb.world_w_km,
  worldH: bb.world_h_km,
  demMin: gr.dem_min_m,
  demMax: gr.dem_max_m,
  PARANA_NORMAL: hy.parana_normal_m,
  SALADO_NORMAL: hy.salado_normal_m,
};

const heightsM = new Float32Array(cfg.MW * cfg.MH);
for (let i = 0; i < cfg.MW * cfg.MH; i++) {
  const u16 = (demRGBA[i * 4] << 8) | demRGBA[i * 4 + 1];
  heightsM[i] = cfg.demMin + (u16 / 65535.0) * (cfg.demMax - cfg.demMin);
}

const sim = createSimEngine({
  cfg,
  heightsM,
  layersRGBA,
  acumRGBA,
  impervRGBA,
  cityPumps,
  osmLines,
  researchOverrides: {
    defensas: loadOv("defensas"),
    bombeo_capacidades: loadOv("bombeo_capacidades"),
    reservorios: loadOv("reservorios"),
    canales_idesf: loadOv("canales_idesf"),
    cuencas_pluviales_1d: loadOv("cuencas_pluviales_1d"),
    puntos_criticos_empiricos: loadOv("puntos_criticos_empiricos"),
  },
});

// 1. Escenarios fluviales base (sin lluvia)
sim.resetWaterOnly();
sim.state.paranaScale = cfg.PARANA_NORMAL;
sim.state.saladoScale = cfg.SALADO_NORMAL;
sim.stepSubsteps(210, false);
const normalState = {
  urbanFloodHa: sim.state.urbanFloodHa,
  extFloodHa: sim.state.extFloodHa,
  maxUrbanCm: sim.state.maxUrbanCm,
};

const liveParana = liveData?.rios?.parana_santa_fe?.valor_m ?? cfg.PARANA_NORMAL;
const liveSalado = liveData?.rios?.salado_santo_tome?.valor_m ?? cfg.SALADO_NORMAL;
sim.resetWaterOnly();
sim.state.paranaScale = liveParana;
sim.state.saladoScale = liveSalado;
sim.stepSubsteps(210, false);
const todayState = {
  parana: liveParana,
  salado: liveSalado,
  urbanFloodHa: sim.state.urbanFloodHa,
  extFloodHa: sim.state.extFloodHa,
  maxUrbanCm: sim.state.maxUrbanCm,
};

// 2. Test A: Balance de masa cerrado (90 mm / 2 h, rios normales, bombeo activo)
sim.resetWaterOnly();
sim.state.paranaScale = cfg.PARANA_NORMAL;
sim.state.saladoScale = cfg.SALADO_NORMAL;
sim.state.targetMm = 90;
sim.state.durationHr = 2.0;
sim.state.drainMode = "partial";
sim.state.stormProfile = "uniform";
sim.state.soilMode = "wet";
sim.state.cityPumpsActive = true;
sim.state.running = true;
sim.stepSubsteps(260, true);

const mb = { ...sim.state.massBalance };
const totalIn = mb.rainInM3 + (mb.riverInM3 || 0);
const accounted = mb.storedM3 + mb.drainOutM3 + mb.pumpOutM3 + mb.borderOutM3 + mb.riverOutM3;
const errAbs = Math.abs(totalIn - accounted);
const errPct = totalIn > 0 ? (errAbs / totalIn) * 100 : 0;

// 2b. Test A2: Balance de masa combinado (crecida actual + tormenta 90 mm / 2 h)
sim.resetWaterOnly();
sim.state.paranaScale = liveParana;
sim.state.saladoScale = liveSalado;
sim.state.targetMm = 90;
sim.state.durationHr = 2.0;
sim.state.drainMode = "saturated";
sim.state.stormProfile = "convective";
sim.state.soilMode = "saturated";
sim.state.cityPumpsActive = true;
sim.state.running = true;
sim.stepSubsteps(260, true);

const mb2 = { ...sim.state.massBalance };
const totalIn2 = mb2.rainInM3 + (mb2.riverInM3 || 0);
const accounted2 = mb2.storedM3 + mb2.drainOutM3 + mb2.pumpOutM3 + mb2.borderOutM3 + mb2.riverOutM3;
const errAbs2 = Math.abs(totalIn2 - accounted2);
const errPct2 = totalIn2 > 0 ? (errAbs2 / totalIn2) * 100 : 0;

// 3. Test B: Benchmark CPU (100 frames x 4 substeps + 25 updateMetrics)
sim.resetWaterOnly();
sim.state.paranaScale = cfg.PARANA_NORMAL;
sim.state.saladoScale = cfg.SALADO_NORMAL;
sim.state.drainMode = "partial";
sim.state.stormProfile = "uniform";
sim.state.soilMode = "wet";
sim.state.targetMm = 90;
sim.state.durationHr = 2.0;
sim.state.running = true;
const t0 = performance.now();
for (let f = 0; f < 100; f++) {
  sim.stepSubsteps(4, true, { skipMetrics: f % 4 !== 0 });
}
const dtMs = performance.now() - t0;

// 4. Test C: Eventos historicos de calibracion (si existen)
// Evalua profundidad pico al cierre de tormenta en radio barrial (~450 m) para evitar sesgo de 1 solo pixel
function sampleBarrioPeakCm(u, v, radKm = 0.45) {
  let maxM = sim.sampleWaterAtUV(u, v);
  const du = radKm / cfg.worldW;
  const dv = radKm / cfg.worldH;
  for (let dy = -2; dy <= 2; dy++) {
    for (let dx = -2; dx <= 2; dx++) {
      if (dx === 0 && dy === 0) continue;
      const dist2 = (dx * 0.5) * (dx * 0.5) + (dy * 0.5) * (dy * 0.5);
      if (dist2 > 1.05) continue;
      const su = Math.max(0, Math.min(1, u + dx * 0.5 * du));
      const sv = Math.max(0, Math.min(1, v + dy * 0.5 * dv));
      const w = sim.sampleWaterAtUV(su, sv);
      if (w > maxM) maxM = w;
    }
  }
  return Math.round(maxM * 100);
}

const eventosCfg = loadOv("eventos_calibracion");
const eventosOut = [];
if (eventosCfg && Array.isArray(eventosCfg.eventos)) {
  for (const ev of eventosCfg.eventos) {
    sim.resetWaterOnly();
    sim.state.paranaScale = Number(ev.parana_m ?? cfg.PARANA_NORMAL);
    sim.state.saladoScale = Number(ev.salado_m ?? cfg.SALADO_NORMAL);
    sim.state.targetMm = Number(ev.lluvia_mm ?? 0);
    sim.state.durationHr = Number(ev.duracion_h ?? 2.0);
    sim.state.stormProfile = ev.perfil || "uniform";
    sim.state.drainMode = ev.drenaje || "partial";
    sim.state.soilMode = ev.suelo || (ev.drenaje === "saturated" ? "saturated" : "wet");
    sim.state.running = true;
    // Evaluar envolvente maxima de tormenta en 6 intervalos hasta durationHr + 0,25 h
    const steps = Math.max(120, Math.ceil(((sim.state.durationHr + 0.25) / 0.015)));
    const nChunks = 6;
    const chunkSteps = Math.max(1, Math.ceil(steps / nChunks));
    const peakByPlace = new Map();
    const barrioPlaces = regionCfg.places.filter(p => p.barrio_ref);
    for (let c = 0; c < nChunks; c++) {
      sim.stepSubsteps(chunkSteps, sim.state.targetMm > 0);
      for (const p of barrioPlaces) {
        const u = (p.lon - cfg.lonMin) / (cfg.lonMax - cfg.lonMin);
        const v = (cfg.latMax - p.lat) / (cfg.latMax - cfg.latMin);
        const wCm = sampleBarrioPeakCm(u, v, 0.45);
        const prev = peakByPlace.get(p.name) || 0;
        if (wCm > prev) peakByPlace.set(p.name, wCm);
      }
    }
    const affectedPlaces = [];
    for (const p of barrioPlaces) {
      const wCm = peakByPlace.get(p.name) || 0;
      if (wCm >= 8) affectedPlaces.push({ name: p.name, wCm });
    }
    affectedPlaces.sort((a, b) => b.wCm - a.wCm);
    const realSet = new Set(ev.barrios_anegados_reales || []);
    const allRealDetail = (ev.barrios_anegados_reales || []).map(name => {
      const p = regionCfg.places.find(x => x.name === name);
      if (!p) return `${name} (sin coord)`;
      return `${name}: ${peakByPlace.get(p.name) || 0} cm`;
    });
    const hits = affectedPlaces.filter(x => realSet.has(x.name)).map(x => `${x.name} (${x.wCm} cm)`);
    eventosOut.push({
      nombre: ev.nombre,
      urbanFloodHa: sim.state.urbanFloodHa,
      extFloodHa: sim.state.extFloodHa,
      hits,
      allRealDetail,
      hitRate: realSet.size > 0 ? Math.round((hits.length / realSet.size) * 100) : null,
      affectedPlaces: affectedPlaces.slice(0, 10),
      barrios_reales: ev.barrios_anegados_reales || [],
    });
  }
}

  // 5. Test D: Validacion fluvial cuantitativa 19/01/1998 (INA Parana Puerto SF = 5,89 m vs scit_cobertura_agua_190198)
const obs98Path = path.join(tmpDir, "obs_1998.bin");
let test1998 = null;
if (fs.existsSync(obs98Path)) {
  const obs98 = fs.readFileSync(obs98Path);
  const cellAreaHa = ((cfg.worldW * 1000) / cfg.SW) * ((cfg.worldH * 1000) / cfg.SH) / 10000.0;

  function eval1998(paranaM, saladoM, recreoM) {
    sim.resetWaterOnly();
    sim.state.paranaScale = paranaM;
    sim.state.saladoScale = saladoM;
    sim.state.recreoScale = recreoM;
    sim.stepSubsteps(240, false);

    let tp = 0, fp = 0, fn = 0, tn = 0;
    let fpNoCh = 0, tpNoCh = 0, fnNoCh = 0, tnNoCh = 0;
    let intramurosFpCells = 0;
    const quad = {
      NO: [0, 0, 0], NE: [0, 0, 0], SO: [0, 0, 0], SE: [0, 0, 0],
    };

    for (let sr = 0; sr < cfg.SH; sr++) {
      const v = (sr + 0.5) / cfg.SH;
      const rowOff = sr * cfg.SW;
      const south = v >= 0.5;
      for (let sc = 0; sc < cfg.SW; sc++) {
        const u = (sc + 0.5) / cfg.SW;
        const q = sim.getQuickSample(u, v);
        if (q.zoneCat.includes("Entre R")) continue;
        const obs = obs98[rowOff + sc] === 1;
        const isChannel = q.cId === 1 || q.cId === 2 || q.cId === 9 || q.cId === 10;
        const simWater = isChannel || q.wM >= 0.04;

        if (simWater && obs) tp++;
        else if (simWater && !obs) fp++;
        else if (!simWater && obs) fn++;
        else tn++;

        const qk = (south ? "S" : "N") + (u >= 0.5 ? "E" : "O");
        if (simWater && obs) quad[qk][0]++;
        else if (simWater && !obs) quad[qk][1]++;
        else if (!simWater && obs) quad[qk][2]++;

        if (!isChannel) {
          if (simWater && obs) tpNoCh++;
          else if (simWater && !obs) fpNoCh++;
          else if (!simWater && obs) fnNoCh++;
          else tnNoCh++;
        }
        if (q.protected && !isChannel && q.wM >= 0.10) {
          intramurosFpCells++;
        }
      }
    }

    const metrics = (a, b, c) => {
      const iou = a + b + c > 0 ? (a / (a + b + c)) * 100 : 0;
      const prec = a + b > 0 ? (a / (a + b)) * 100 : 0;
      const rec = a + c > 0 ? (a / (a + c)) * 100 : 0;
      const f1 = 2 * a + b + c > 0 ? ((2 * a) / (2 * a + b + c)) * 100 : 0;
      return {
        tp: a, fp: b, fn: c,
        iouPct: Math.round(iou * 10) / 10,
        precisionPct: Math.round(prec * 10) / 10,
        recallPct: Math.round(rec * 10) / 10,
        f1Pct: Math.round(f1 * 10) / 10,
      };
    };

    const quadOut = {};
    for (const [k, [a, b, c]] of Object.entries(quad)) {
      quadOut[k] = metrics(a, b, c).iouPct;
    }

    return {
      paranaM, saladoM, recreoM,
      fullDomain: { ...metrics(tp, fp, fn), tn },
      floodplainOnly: { ...metrics(tpNoCh, fpNoCh, fnNoCh), tn: tnNoCh },
      quadrantsIoU: quadOut,
      intramurosFpCells,
      intramurosFpHa: Math.round(intramurosFpCells * cellAreaHa),
    };
  }

  test1998 = {
    remansoBase: eval1998(5.89, 5.89, 2.90),
    ondaSaladoRef: eval1998(5.89, 5.89, 4.20),
  };
}

// 6. Test E: Validacion multi-evento (MACurvasHistoricas IDESF, Salado 2003 con Defensa Oeste y sensibilidad)
const obsHistPath = path.join(tmpDir, "obs_hist.bin");
let testMulti = {};
if (fs.existsSync(obsHistPath)) {
  const obsHist = fs.readFileSync(obsHistPath);
  sim.resetWaterOnly();
  sim.state.paranaScale = 6.80;
  sim.state.saladoScale = 6.80;
  sim.state.recreoScale = 6.50;
  sim.stepSubsteps(240, false);

  let curveTotal = 0, curveHits = 0;
  for (let sr = 1; sr < cfg.SH - 1; sr++) {
    const rowOff = sr * cfg.SW;
    for (let sc = 1; sc < cfg.SW - 1; sc++) {
      if (obsHist[rowOff + sc] !== 1) continue;
      const u = (sc + 0.5) / cfg.SW, v = (sr + 0.5) / cfg.SH;
      const qCenter = sim.getQuickSample(u, v);
      if (qCenter.zoneCat.includes("Entre R")) continue;
      curveTotal++;
      let wetNear = false;
      for (let dr = -1; dr <= 1 && !wetNear; dr++) {
        for (let dc = -1; dc <= 1; dc++) {
          const nu = ((sc + dc) + 0.5) / cfg.SW;
          const nv = ((sr + dr) + 0.5) / cfg.SH;
          const qn = sim.getQuickSample(nu, nv);
          if (qn.cId === 1 || qn.cId === 2 || qn.cId === 9 || qn.cId === 10 || qn.wM >= 0.04) {
            wetNear = true;
            break;
          }
        }
      }
      if (wetNear) curveHits++;
    }
  }
  testMulti.idesfHist680 = {
    curveCells: curveTotal,
    curveHits,
    recallTol1CellPct: curveTotal > 0 ? Math.round((curveHits / curveTotal) * 1000) / 10 : 0,
    urbanFloodHa: sim.state.urbanFloodHa,
    extFloodHa: sim.state.extFloodHa,
  };
}

// E2: Onda Salado extraordinaria (tipo Abril 2003) con Defensa Oeste moderna cerrada (17,8 m)
sim.resetWaterOnly();
sim.state.paranaScale = 4.60;
sim.state.saladoScale = 6.80;
sim.state.recreoScale = 7.00;
sim.stepSubsteps(160, false);
testMulti.salado2003ModernDef = {
  urbanFloodHa: sim.state.urbanFloodHa,
  extFloodHa: sim.state.extFloodHa,
  maxUrbanCm: sim.state.maxUrbanCm,
};

// E3: Sensibilidad suelo (dry / wet / saturated) en tormenta 180 mm / 6 h
const sensOut = {};
for (const sm of ["dry", "wet", "saturated"]) {
  sim.resetWaterOnly();
  sim.state.paranaScale = 4.20;
  sim.state.saladoScale = 4.10;
  sim.state.recreoScale = 2.90;
  sim.state.targetMm = 180;
  sim.state.durationHr = 6.0;
  sim.state.stormProfile = "convective";
  sim.state.drainMode = sm === "saturated" ? "saturated" : "partial";
  sim.state.soilMode = sm;
  sim.state.running = true;
  sim.stepSubsteps(417, true);
  sensOut[sm] = sim.state.urbanFloodHa;
}
testMulti.sensibilidadSuelo = sensOut;

// 7. Test F: Validacion satelital independiente Sentinel-1 SAR Abril 2016
const obsSarPath = path.join(tmpDir, "obs_2016_sar.bin");
let testSar2016 = null;
if (fs.existsSync(obsSarPath)) {
  const obsSar = fs.readFileSync(obsSarPath);
  const cellAreaHaSar = ((cfg.worldW * 1000) / cfg.SW) * ((cfg.worldH * 1000) / cfg.SH) / 10000.0;
  sim.resetWaterOnly();
  sim.state.paranaScale = 6.62;
  sim.state.saladoScale = 6.20;
  sim.state.recreoScale = 4.80;
  sim.stepSubsteps(240, false);

  let tp = 0, fp = 0, fn = 0, tn = 0;
  let tpNoCh = 0, fpNoCh = 0, fnNoCh = 0, tnNoCh = 0;
  let validCells = 0, intramurosFpCells = 0;
  for (let sr = 0; sr < cfg.SH; sr++) {
    const v = (sr + 0.5) / cfg.SH;
    const rowOff = sr * cfg.SW;
    for (let sc = 0; sc < cfg.SW; sc++) {
      const code = obsSar[rowOff + sc];
      if (code === 255) continue;
      const u = (sc + 0.5) / cfg.SW;
      const q = sim.getQuickSample(u, v);
      if (q.zoneCat.includes("Entre R")) continue;
      validCells++;
      const obs = code === 1;
      const isChannel = q.cId === 1 || q.cId === 2 || q.cId === 9 || q.cId === 10;
      const simWater = isChannel || q.wM >= 0.04;

      if (simWater && obs) tp++;
      else if (simWater && !obs) fp++;
      else if (!simWater && obs) fn++;
      else tn++;

      if (!isChannel) {
        if (simWater && obs) tpNoCh++;
        else if (simWater && !obs) fpNoCh++;
        else if (!simWater && obs) fnNoCh++;
        else tnNoCh++;
      }
      if (q.protected && !isChannel && q.wM >= 0.10 && !obs) {
        intramurosFpCells++;
      }
    }
  }
  const metricsSar = (a, b, c) => {
    const iou = a + b + c > 0 ? (a / (a + b + c)) * 100 : 0;
    const prec = a + b > 0 ? (a / (a + b)) * 100 : 0;
    const rec = a + c > 0 ? (a / (a + c)) * 100 : 0;
    const f1 = 2 * a + b + c > 0 ? ((2 * a) / (2 * a + b + c)) * 100 : 0;
    return {
      tp: a, fp: b, fn: c,
      iouPct: Math.round(iou * 10) / 10,
      precisionPct: Math.round(prec * 10) / 10,
      recallPct: Math.round(rec * 10) / 10,
      f1Pct: Math.round(f1 * 10) / 10,
    };
  };
  testSar2016 = {
    validCells,
    fullDomain: { ...metricsSar(tp, fp, fn), tn },
    floodplainOnly: { ...metricsSar(tpNoCh, fpNoCh, fnNoCh), tn: tnNoCh },
    intramurosFpCells,
    intramurosFpHa: Math.round(intramurosFpCells * cellAreaHaSar),
  };
}

console.log(JSON.stringify({
  normalState,
  todayState,
  massBalance: { ...mb, totalIn: Math.round(totalIn), accounted: Math.round(accounted), errAbs: Math.round(errAbs), errPct },
  massBalanceFloodStorm: { ...mb2, totalIn: Math.round(totalIn2), accounted: Math.round(accounted2), errAbs: Math.round(errAbs2), errPct: errPct2 },
  benchmark: { totalMs100Frames: dtMs, msPerFrame4Substeps: dtMs / 100, msPerSubstep: dtMs / 400 },
  eventos: eventosOut,
  test1998,
  testMulti,
  testSar2016,
}, null, 2));
"""


def build_obs_1998_grid(img_path: Path, cfg_path: Path) -> bytes:
    """Convierte scit_cobertura_agua_190198.png (verde menta = Agua, azul = No Agua) a grilla SWxSH por voto mayoritario."""
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    w, h = int(cfg["grid"]["w"]), int(cfg["grid"]["h"])
    sw, sh = int(cfg["grid"]["sw"]), int(cfg["grid"]["sh"])
    rgba = decode_png_rgba(img_path)
    out = bytearray(sw * sh)
    for sr in range(sh):
        r0 = int((sr * h) / sh)
        r1 = max(r0 + 1, int(((sr + 1) * h) / sh))
        for sc in range(sw):
            c0 = int((sc * w) / sw)
            c1 = max(c0 + 1, int(((sc + 1) * w) / sw))
            wet = 0
            tot = 0
            for py in range(r0, r1):
                row_off = py * w
                for px in range(c0, c1):
                    j = (row_off + px) * 4
                    # Leyenda oficial IDESF: verde menta (G > B + 20) = Agua; azul (B > G + 40) = No Agua
                    if rgba[j + 1] > rgba[j + 2] + 20:
                        wet += 1
                    tot += 1
            out[sr * sw + sc] = 1 if wet * 2 >= tot else 0
    return bytes(out)


def build_obs_hist_grid(img_path: Path, cfg_path: Path) -> bytes:
    """Convierte assets/idesf_riesgo.png (canal R==255 = curvas historicas mayores) a grilla SWxSH."""
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    w, h = int(cfg["grid"]["w"]), int(cfg["grid"]["h"])
    sw, sh = int(cfg["grid"]["sw"]), int(cfg["grid"]["sh"])
    rgba = decode_png_rgba(img_path)
    out = bytearray(sw * sh)
    for sr in range(sh):
        r0 = int((sr * h) / sh)
        r1 = max(r0 + 1, int(((sr + 1) * h) / sh))
        for sc in range(sw):
            c0 = int((sc * w) / sw)
            c1 = max(c0 + 1, int(((sc + 1) * w) / sw))
            hit = False
            for py in range(r0, r1):
                row_off = py * w
                for px in range(c0, c1):
                    if rgba[(row_off + px) * 4] >= 240:
                        hit = True
                        break
                if hit:
                    break
            out[sr * sw + sc] = 1 if hit else 0
    return bytes(out)


def build_obs_2016_sar_grid(img_path: Path, cfg_path: Path) -> bytes:
    """Convierte s1_agua_abril_2016.png a grilla SWxSH (1=agua SAR, 0=seco valido, 255=nodata)."""
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    w, h = int(cfg["grid"]["w"]), int(cfg["grid"]["h"])
    sw, sh = int(cfg["grid"]["sw"]), int(cfg["grid"]["sh"])
    rgba = decode_png_rgba(img_path)
    out = bytearray(sw * sh)
    for sr in range(sh):
        r0 = int((sr * h) / sh)
        r1 = max(r0 + 1, int(((sr + 1) * h) / sh))
        for sc in range(sw):
            c0 = int((sc * w) / sw)
            c1 = max(c0 + 1, int(((sc + 1) * w) / sw))
            wet = 0
            valid = 0
            for py in range(r0, r1):
                row_off = py * w
                for px in range(c0, c1):
                    j = (row_off + px) * 4
                    if rgba[j + 3] <= 128:
                        continue
                    valid += 1
                    if rgba[j + 1] > rgba[j + 2] + 20:
                        wet += 1
            if valid == 0:
                out[sr * sw + sc] = 255
            else:
                out[sr * sw + sc] = 1 if wet * 2 >= valid else 0
    return bytes(out)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for name in ("dem", "layers", "acum"):
            raw = decode_png_rgba(ROOT / "assets" / f"{name}.png")
            (tmp_dir / f"{name}.rgba").write_bytes(raw)
        imp_png = ROOT / "assets" / "impermeabilidad.png"
        if imp_png.exists():
            (tmp_dir / "imperv.rgba").write_bytes(decode_png_rgba(imp_png))

        obs98_img = ROOT / "datos" / "idesf_ref" / "scit_cobertura_agua_190198.png"
        if obs98_img.exists():
            (tmp_dir / "obs_1998.bin").write_bytes(
                build_obs_1998_grid(obs98_img, ROOT / "config" / "region_santa_fe.json")
            )
        idesf_img = ROOT / "assets" / "idesf_riesgo.png"
        if idesf_img.exists():
            (tmp_dir / "obs_hist.bin").write_bytes(
                build_obs_hist_grid(idesf_img, ROOT / "config" / "region_santa_fe.json")
            )
        sar16_img = ROOT / "datos" / "sentinel1_ref" / "s1_agua_abril_2016.png"
        if sar16_img.exists():
            (tmp_dir / "obs_2016_sar.bin").write_bytes(
                build_obs_2016_sar_grid(sar16_img, ROOT / "config" / "region_santa_fe.json")
            )

        runner_path = tmp_dir / "validate_sim.mjs"
        # Import relativo al repo desde temp no resuelve bien en ESM, pasamos path absoluto
        node_code = NODE_RUNNER.replace('./src/sim-engine.js', (ROOT / "src" / "sim-engine.js").as_uri())
        runner_path.write_text(node_code, encoding="utf-8")

        res = subprocess.run(
            ["node", str(runner_path), str(tmp_dir)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            print("ERROR ejecutando runner Node:", res.stderr, file=sys.stderr)
            return 1

        report = json.loads(res.stdout)

    ns = report["normalState"]
    ts = report["todayState"]
    mb = report["massBalance"]
    mb_fs = report["massBalanceFloodStorm"]
    bm = report["benchmark"]

    print(f"[Base Normal 3,30/3,20 m] Ciudad >10cm: {ns['urbanFloodHa']} ha | Costa/Islas: {ns['extFloodHa']} ha | Max ciudad: {ns['maxUrbanCm']} cm")
    print(f"[Rios Hoy {ts['parana']:.2f}/{ts['salado']:.2f} m] Ciudad >10cm: {ts['urbanFloodHa']} ha | Costa/Islas: {ts['extFloodHa']} ha | Max ciudad: {ts['maxUrbanCm']} cm")
    print(
        f"[Test A - Balance de masa 90 mm/2h] Ingreso: {mb['totalIn']:,} m3 | "
        f"Salidas+Almac.: {mb['accounted']:,} m3 (almac={mb['storedM3']:,}, dren={mb['drainOutM3']:,.0f}, "
        f"bomb={mb['pumpOutM3']:,.0f}, borde={mb['borderOutM3']:,.0f}, rios={mb['riverOutM3']:,.0f}) | "
        f"Error: {mb['errPct']:.4f}%"
    )
    print(
        f"[Test A2 - Balance crecida+tormenta] Ingreso total: {mb_fs['totalIn']:,} m3 | "
        f"Salidas+Almac.: {mb_fs['accounted']:,} m3 | Error: {mb_fs['errPct']:.4f}%"
    )
    print(
        f"[Test B - Benchmark CPU] 100 frames (4 subpasos c/u): {bm['totalMs100Frames']:.1f} ms | "
        f"{bm['msPerFrame4Substeps']:.2f} ms/frame | {bm['msPerSubstep']:.2f} ms/subpaso"
    )
    if report["eventos"]:
        print("[Test C - Eventos historicos]")
        for ev in report["eventos"]:
            hr = f" | aciertos={ev['hitRate']}% ({ev['hits']})" if ev.get("hitRate") is not None else ""
            print(f"  - {ev['nombre']}: ciudad={ev['urbanFloodHa']} ha, costa={ev['extFloodHa']} ha{hr}")
            if ev.get("allRealDetail"):
                print(f"    Desglose barrios reales: {' | '.join(ev['allRealDetail'])}")
    else:
        print("[Test C - Eventos historicos] Sin config/eventos_calibracion.json configurado (omitido).")

    t98 = report.get("test1998")
    if t98:
        rb = t98["remansoBase"]
        fd = rb["fullDomain"]
        fp = rb["floodplainOnly"]
        qd = rb.get("quadrantsIoU", {})
        print("[Test D - Validacion fluvial 19/01/1998 (Parana 5,89 m INA vs scit_cobertura_agua_190198)]")
        print(
            f"  - Dominio Santa Fe (cauces+llanura): IoU/CSI={fd['iouPct']:.1f}% | "
            f"Prec={fd['precisionPct']:.1f}% | Rec={fd['recallPct']:.1f}% | F1={fd['f1Pct']:.1f}% "
            f"(TP={fd['tp']}, FP={fd['fp']}, FN={fd['fn']})"
        )
        print(
            f"  - Solo llanura aluvial (sin cauces): IoU/CSI={fp['iouPct']:.1f}% | "
            f"Prec={fp['precisionPct']:.1f}% | Rec={fp['recallPct']:.1f}% | "
            f"Falsos pos. intramuros={rb['intramurosFpHa']} ha ({rb['intramurosFpCells']} cel.) | "
            f"Cuadrantes IoU: NO={qd.get('NO',0):.1f}% NE={qd.get('NE',0):.1f}% SO={qd.get('SO',0):.1f}% SE={qd.get('SE',0):.1f}%"
        )
        os_ref = t98["ondaSaladoRef"]
        print(
            f"  - Comparativa onda Salado (Recreo 4,20 m): IoU/CSI={os_ref['fullDomain']['iouPct']:.1f}% "
            f"(llanura={os_ref['floodplainOnly']['iouPct']:.1f}%, intramuros FP={os_ref['intramurosFpHa']} ha)"
        )
    else:
        print("[Test D - Validacion fluvial 19/01/1998] Sin datos/idesf_ref/scit_cobertura_agua_190198.png (omitido).")

    tm = report.get("testMulti") or {}
    if tm:
        print("[Test E - Multi-evento IDESF 1973-2003, Salado 2003 y sensibilidad]")
        if "idesfHist680" in tm:
            ih = tm["idesfHist680"]
            print(
                f"  - E1 MACurvasHistoricas IDESF (6,80 m): cobertura={ih['recallTol1CellPct']:.1f}% "
                f"({ih['curveHits']}/{ih['curveCells']} cel. ±1) | ciudad={ih['urbanFloodHa']} ha, costa={ih['extFloodHa']} ha"
            )
        if "salado2003ModernDef" in tm:
            s03 = tm["salado2003ModernDef"]
            print(
                f"  - E2 Onda Salado 2003 (Sto. Tome 6,80 / Recreo 7,00 m con Defensa Oeste): "
                f"ciudad={s03['urbanFloodHa']} ha (max={s03['maxUrbanCm']} cm), costa={s03['extFloodHa']} ha"
            )
        if "sensibilidadSuelo" in tm:
            sn = tm["sensibilidadSuelo"]
            print(
                f"  - E3 Sensibilidad humedad Marzo 2007: dry={sn.get('dry')} ha < wet={sn.get('wet')} ha < saturated={sn.get('saturated')} ha"
            )

    ts = report.get("testSar2016")
    if ts:
        fd = ts["fullDomain"]
        fp = ts["floodplainOnly"]
        print("[Test F - Validacion satelital Sentinel-1 SAR Abril 2016 (Parana 6,62 / Salado 6,20 / Recreo 4,80 m)]")
        print(
            f"  - Dominio Santa Fe (cel. validas={ts['validCells']}): IoU/CSI={fd['iouPct']:.1f}% | "
            f"Prec={fd['precisionPct']:.1f}% | Rec={fd['recallPct']:.1f}% | F1={fd['f1Pct']:.1f}%"
        )
        print(
            f"  - Solo llanura aluvial (sin cauces): IoU/CSI={fp['iouPct']:.1f}% | "
            f"Prec={fp['precisionPct']:.1f}% | Rec={fp['recallPct']:.1f}% | "
            f"Falsos pos. intramuros={ts['intramurosFpHa']} ha ({ts['intramurosFpCells']} cel.)"
        )
    else:
        print("[Test F - Validacion satelital Sentinel-1 SAR Abril 2016] Sin datos/sentinel1_ref/s1_agua_abril_2016.png (omitido).")

    if mb["errPct"] >= 1.0 or mb_fs["errPct"] >= 1.0:
        print(f"FALLO: error de balance de masa ({mb['errPct']:.4f}% / {mb_fs['errPct']:.4f}%) >= 1.0%", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
