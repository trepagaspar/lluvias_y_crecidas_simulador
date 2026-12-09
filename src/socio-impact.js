// Cruce socio-hidrico por radio censal (INDEC Censo 2022 / IPEC):
// Calcula exposicion de radios y hogares sin red cloacal sin alterar las ecuaciones fisicas de sim-engine.js.

import { WATER_TEX_MAX_M } from "./sim-engine.js";

export function createSocioImpact({ cfg, radiosIdxRGBA, radiosStats }) {
  const radios = Array.isArray(radiosStats?.radios) ? radiosStats.radios : [];
  const nRadios = radios.length;

  const emptyExposure = () => ({
    radiosAfectados: 0,
    radiosCriticos: 0,
    hogaresExpuestos: 0,
    hogaresSinCloaca: 0,
  });

  if (!radiosIdxRGBA || nRadios === 0) {
    return {
      enabled: false,
      stats: radiosStats || null,
      sampleRadioAtUV: () => null,
      computeExposure: emptyExposure,
    };
  }

  const SW = cfg.SW;
  const SH = cfg.SH;
  const S_N = SW * SH;
  const W = cfg.W;
  const H = cfg.H;

  const simRadioIdx = new Uint16Array(S_N);
  const radioTotalCells = new Uint16Array(nRadios + 1);
  const wetCells = new Uint16Array(nRadios + 1);

  for (let sr = 0; sr < SH; sr++) {
    const py = Math.min(H - 1, Math.max(0, Math.round(((sr + 0.5) / SH) * (H - 1))));
    const sRow = sr * SW;
    const pRow = py * W;
    for (let sc = 0; sc < SW; sc++) {
      const px = Math.min(W - 1, Math.max(0, Math.round(((sc + 0.5) / SW) * (W - 1))));
      const j = (pRow + px) * 4;
      const idx = (radiosIdxRGBA[j] << 8) | radiosIdxRGBA[j + 1];
      if (idx >= 1 && idx <= nRadios) {
        simRadioIdx[sRow + sc] = idx;
        radioTotalCells[idx]++;
      }
    }
  }

  // Para radios muy angostos sin centro de celda propio en SWxSH, registrar su celda mas cercana
  let missingCount = 0;
  for (let r = 1; r <= nRadios; r++) {
    if (radioTotalCells[r] === 0) missingCount++;
  }
  if (missingCount > 0) {
    const sumX = new Float64Array(nRadios + 1);
    const sumY = new Float64Array(nRadios + 1);
    const cntP = new Uint32Array(nRadios + 1);
    for (let py = 0; py < H; py++) {
      const pRow = py * W;
      for (let px = 0; px < W; px++) {
        const j = (pRow + px) * 4;
        const idx = (radiosIdxRGBA[j] << 8) | radiosIdxRGBA[j + 1];
        if (idx >= 1 && idx <= nRadios && radioTotalCells[idx] === 0) {
          sumX[idx] += px;
          sumY[idx] += py;
          cntP[idx]++;
        }
      }
    }
    for (let r = 1; r <= nRadios; r++) {
      if (radioTotalCells[r] === 0 && cntP[r] > 0) {
        const sc = Math.min(SW - 1, Math.max(0, Math.round(((sumX[r] / cntP[r]) / (W - 1)) * (SW - 1))));
        const sr = Math.min(SH - 1, Math.max(0, Math.round(((sumY[r] / cntP[r]) / (H - 1)) * (SH - 1))));
        const si = sr * SW + sc;
        if (simRadioIdx[si] === 0) {
          simRadioIdx[si] = r;
          radioTotalCells[r] = 1;
        }
      }
    }
  }

  function sampleRadioAtUV(u, v) {
    if (u < 0 || u > 1 || v < 0 || v > 1) return null;
    const px = Math.min(W - 1, Math.max(0, Math.round(u * (W - 1))));
    const py = Math.min(H - 1, Math.max(0, Math.round(v * (H - 1))));
    const j = (py * W + px) * 4;
    const idx = (radiosIdxRGBA[j] << 8) | radiosIdxRGBA[j + 1];
    if (idx < 1 || idx > nRadios) return null;
    return radios[idx - 1];
  }

  function computeExposure(waterTexBytes, depthThresholdM = 0.10) {
    if (!waterTexBytes) {
      return emptyExposure();
    }
    const threshU16 = Math.round((depthThresholdM / WATER_TEX_MAX_M) * 65535);
    wetCells.fill(0);

    for (let i = 0; i < S_N; i++) {
      const rIdx = simRadioIdx[i];
      if (rIdx === 0) continue;
      const j = i << 2;
      const wU16 = (waterTexBytes[j] << 8) | waterTexBytes[j + 1];
      if (wU16 >= threshU16) {
        wetCells[rIdx]++;
      }
    }

    let radiosAfectados = 0;
    let radiosCriticos = 0;
    let hogaresExpuestos = 0;
    let hogaresSinCloaca = 0;

    for (let r = 1; r <= nRadios; r++) {
      const wet = wetCells[r];
      if (wet === 0) continue;
      const rad = radios[r - 1];
      const frac = Math.min(1.0, wet / Math.max(1, radioTotalCells[r]));
      const expHog = rad.hogares * frac;
      radiosAfectados++;
      hogaresExpuestos += expHog;
      hogaresSinCloaca += expHog * (rad.sin_red_pct / 100.0);
      if (rad.cob_pct < 40.0) radiosCriticos++;
    }

    return {
      radiosAfectados,
      radiosCriticos,
      hogaresExpuestos: Math.round(hogaresExpuestos),
      hogaresSinCloaca: Math.round(hogaresSinCloaca),
    };
  }

  return {
    enabled: true,
    stats: radiosStats,
    sampleRadioAtUV,
    computeExposure,
  };
}
