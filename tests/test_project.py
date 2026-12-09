#!/usr/bin/env python3
"""
Suite de pruebas unitarias e integridad del proyecto Santa Fe 3D.
Compatible con `python -m unittest` y `pytest` (solo biblioteca estandar).
"""

import copy
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import actualizar_datos_vivo as adv  # noqa: E402
import build_offline as boff  # noqa: E402
import descargar_osm as dosm  # noqa: E402
import sync_assets_json as saj  # noqa: E402


class TestConfigAndAssets(unittest.TestCase):
    def test_region_config_schema(self):
        cfg = json.loads((ROOT / "config" / "region_santa_fe.json").read_text(encoding="utf-8"))
        for key in ("bbox", "grid", "entre_rios_filter", "hydrometry", "weather", "places", "research_overrides"):
            self.assertIn(key, cfg)
        self.assertIn("puntos_criticos_empiricos", cfg["research_overrides"])
        self.assertEqual(len(cfg["hydrometry"]["stations"]), 3)
        self.assertGreaterEqual(len(cfg["places"]), 19)
        self.assertGreaterEqual(sum(1 for p in cfg["places"] if p.get("barrio_ref")), 19)
        places_by_name = {p["name"]: p for p in cfg["places"]}
        self.assertIn("Alto Verde", places_by_name)
        av = places_by_name["Alto Verde"]
        self.assertGreaterEqual(av["lon"], -60.705)
        self.assertLessEqual(av["lon"], -60.690)
        self.assertGreaterEqual(av["lat"], -31.675)
        self.assertLessEqual(av["lat"], -31.652)
        self.assertIn("La Boca (Alto Verde)", places_by_name)

    def test_geojson_and_assets_sync(self):
        ln_gj = json.loads((ROOT / "datos/vectores/osm_canales_defensas.geojson").read_text(encoding="utf-8"))
        pm_gj = json.loads((ROOT / "datos/vectores/estaciones_bombeo_aprox.geojson").read_text(encoding="utf-8"))
        rs_gj = json.loads((ROOT / "datos/vectores/reservorios_santa_fe.geojson").read_text(encoding="utf-8"))

        ln_as = json.loads((ROOT / "assets/osm_lines.json").read_text(encoding="utf-8"))
        pm_as = json.loads((ROOT / "assets/city_pumps.json").read_text(encoding="utf-8"))

        self.assertFalse((ROOT / "assets/osm_facilities.json").exists())
        self.assertFalse((ROOT / "datos/vectores/osm_equipamiento_critico.geojson").exists())
        self.assertEqual(len(ln_gj["features"]), len(ln_as))
        self.assertEqual(len(pm_gj["features"]), len(pm_as))
        self.assertGreater(len(rs_gj["features"]), 0)

        for f in ln_gj["features"]:
            self.assertIn("longitud_m", f["properties"])
            self.assertIn("cota_media_fabdem_m", f["properties"])
        for f in pm_gj["features"]:
            self.assertIn("cota_fabdem_m", f["properties"])

    def test_osm_lines_strictly_inside_unit_bbox(self):
        ln_as = json.loads((ROOT / "assets/osm_lines.json").read_text(encoding="utf-8"))
        for item in ln_as:
            self.assertGreaterEqual(len(item["p"]), 2)
            for u, v in item["p"]:
                self.assertGreaterEqual(u, 0.0, f"u fuera de rango: {u}")
                self.assertLessEqual(u, 1.0, f"u fuera de rango: {u}")
                self.assertGreaterEqual(v, 0.0, f"v fuera de rango: {v}")
                self.assertLessEqual(v, 1.0, f"v fuera de rango: {v}")

    def test_phase6_overrides_valid(self):
        cfg = json.loads((ROOT / "config" / "region_santa_fe.json").read_text(encoding="utf-8"))
        parana_st = next(s for s in cfg["hydrometry"]["stations"] if s["key"] == "parana_santa_fe")
        self.assertAlmostEqual(parana_st["cero_ign_m"], 8.20, places=2)
        ov = cfg.get("research_overrides") or {}
        for key in ("defensas", "bombeo_capacidades", "reservorios", "puntos_criticos_empiricos", "eventos_calibracion"):
            rel = ov.get(key)
            self.assertTrue(rel, f"Override {key} debe estar configurado")
            p = ROOT / rel
            self.assertTrue(p.exists(), f"Falta archivo override {p}")
            doc = json.loads(p.read_text(encoding="utf-8"))
            self.assertIsInstance(doc, dict)
        res_doc = json.loads((ROOT / ov["reservorios"]).read_text(encoding="utf-8"))
        cuencos = res_doc.get("cuencos", [])
        self.assertGreaterEqual(len(cuencos), 24)
        depths = [float(c["profundidad_util_m"]) for c in cuencos]
        self.assertLess(min(depths), max(depths), "Reservorios deben tener profundidades diferenciadas")
        def_doc = json.loads((ROOT / ov["defensas"]).read_text(encoding="utf-8"))
        tramo_names = [t.get("nombre", "") for t in def_doc.get("tramos", [])]
        self.assertGreaterEqual(len(tramo_names), 3)
        self.assertFalse(any("El Pozo" in n or "Alto Verde" in n for n in tramo_names))
        self.assertGreaterEqual(len(def_doc.get("anillos_protegidos", [])), 5)

    def test_city_pumps_not_on_open_water(self):
        from validar_eventos import decode_png_rgba

        cfg = json.loads((ROOT / "config" / "region_santa_fe.json").read_text(encoding="utf-8"))
        w, h = cfg["grid"]["w"], cfg["grid"]["h"]
        lay = decode_png_rgba(ROOT / "assets" / "layers.png")
        pumps = json.loads((ROOT / "assets" / "city_pumps.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(pumps), 59)
        for p in pumps:
            px, py = round(p["u"] * (w - 1)), round(p["v"] * (h - 1))
            cid = lay[(py * w + px) * 4 + 1]
            self.assertNotIn(cid, (1, 2, 9, 10), f"Estacion de bombeo #{p['id']} cae sobre espejo de agua (ctxId={cid})")
        audit_p = ROOT / "datos" / "idesf_ref" / "auditoria_defensas.json"
        if audit_p.exists():
            aud = json.loads(audit_p.read_text(encoding="utf-8"))
            self.assertGreaterEqual((aud.get("bombeo_vs_idesf") or {}).get("matched_250m", 0), 24)

    def test_impermeabilidad_asset_valid(self):
        import struct
        from validar_eventos import decode_png_rgba

        cfg = json.loads((ROOT / "config" / "region_santa_fe.json").read_text(encoding="utf-8"))
        sw, sh = int(cfg["grid"]["sw"]), int(cfg["grid"]["sh"])
        bb = cfg["bbox"]
        p = ROOT / "assets" / "impermeabilidad.png"
        self.assertTrue(p.exists(), f"Falta {p}")
        data = p.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        pw, ph = struct.unpack(">II", data[16:24])
        self.assertEqual((pw, ph), (sw, sh))
        rgba = decode_png_rgba(p)
        self.assertEqual(min(rgba[3::4]), 255)
        def sample_imp(lon: float, lat: float) -> float:
            c = max(0, min(sw - 1, round(((lon - bb["lon_min"]) / (bb["lon_max"] - bb["lon_min"])) * (sw - 1))))
            r = max(0, min(sh - 1, round(((bb["lat_max"] - lat) / (bb["lat_max"] - bb["lat_min"])) * (sh - 1))))
            return rgba[(r * sw + c) * 4] / 255.0
        self.assertGreater(sample_imp(-60.7080, -31.6495), 0.70, "Microcentro debe tener alta impermeabilidad")
        self.assertLess(sample_imp(-60.6480, -31.5880), 0.15, "Laguna Setubal debe tener baja impermeabilidad")

    def test_png_assets_exist_and_valid_header(self):
        for name in ("dem.png", "layers.png", "acum.png"):
            p = ROOT / "assets" / name
            self.assertTrue(p.exists(), f"Falta {p}")
            data = p.read_bytes()
            self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", f"{name} no es PNG valido")

    def test_idesf_riesgo_asset_valid(self):
        import struct
        from validar_eventos import decode_png_rgba

        cfg = json.loads((ROOT / "config" / "region_santa_fe.json").read_text(encoding="utf-8"))
        w, h = int(cfg["grid"]["w"]), int(cfg["grid"]["h"])
        p = ROOT / "assets" / "idesf_riesgo.png"
        self.assertTrue(p.exists(), f"Falta {p}")
        data = p.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", "idesf_riesgo.png no es PNG valido")
        pw, ph = struct.unpack(">II", data[16:24])
        self.assertEqual((pw, ph), (w, h))

        rgba = decode_png_rgba(p)
        self.assertEqual(len(rgba), w * h * 4)

        alpha = rgba[3::4]
        self.assertEqual(min(alpha), 255)
        self.assertEqual(max(alpha), 255)

        ch_r = rgba[0::4]
        ch_g = rgba[1::4]
        ch_b = rgba[2::4]
        self.assertTrue(set(ch_r).issubset({0, 140, 255}))
        self.assertTrue(set(ch_g).issubset({0, 140, 255}))
        self.assertTrue(set(ch_b).issubset({0, 255}))
        self.assertGreater(ch_r.count(255), 500)
        self.assertGreater(ch_r.count(140), 500)
        self.assertGreater(ch_g.count(255), 500)
        self.assertGreater(ch_g.count(140), 500)
        self.assertGreater(ch_b.count(255), 500)

    def test_radios_censales_assets_valid(self):
        import struct
        from validar_eventos import decode_png_rgba

        cfg = json.loads((ROOT / "config" / "region_santa_fe.json").read_text(encoding="utf-8"))
        w, h = int(cfg["grid"]["w"]), int(cfg["grid"]["h"])

        png_path = ROOT / "assets" / "radios_idx.png"
        json_path = ROOT / "assets" / "radios_stats.json"
        self.assertTrue(png_path.exists(), f"Falta {png_path}")
        self.assertTrue(json_path.exists(), f"Falta {json_path}")

        data = png_path.read_bytes()
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n", "radios_idx.png no es PNG valido")
        pw, ph = struct.unpack(">II", data[16:24])
        self.assertEqual((pw, ph), (w, h))

        stats = json.loads(json_path.read_text(encoding="utf-8"))
        radios = stats.get("radios", [])
        n_radios = len(radios)
        self.assertGreaterEqual(stats.get("total_radios", 0), 560)
        self.assertEqual(n_radios, stats["total_radios"])
        self.assertGreater(stats.get("total_hogares", 0), 100000)
        for pos, item in enumerate(radios, start=1):
            self.assertEqual(item["idx"], pos)
            self.assertGreaterEqual(item["cob_pct"], 0.0)
            self.assertLessEqual(item["cob_pct"], 100.0)
            self.assertLessEqual(abs(item["cob_pct"] + item["sin_red_pct"] - 100.0), 0.2)

        rgba = decode_png_rgba(png_path)
        self.assertEqual(len(rgba), w * h * 4)
        alpha = rgba[3::4]
        self.assertEqual(min(alpha), 255)
        self.assertEqual(max(alpha), 255)

        valid_px = 0
        checked_samples = 0
        step = 19
        for i in range(0, w * h, step):
            j = i * 4
            idx = (rgba[j] << 8) | rgba[j + 1]
            b_val = rgba[j + 2]
            self.assertLessEqual(idx, n_radios)
            if idx == 0:
                self.assertEqual(b_val, 0)
            else:
                valid_px += 1
                if checked_samples < 50:
                    exp_sin_red = radios[idx - 1]["sin_red_pct"]
                    got_sin_red = (b_val / 255.0) * 100.0
                    self.assertLessEqual(abs(got_sin_red - exp_sin_red), 1.0)
                    checked_samples += 1
        self.assertGreater(valid_px * step, 10000)
        self.assertGreater(checked_samples, 20)


class TestFrontendQualityAndSecurity(unittest.TestCase):
    def test_zero_emojis_in_ui_and_src(self):
        emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
        targets = [ROOT / "index.html", *sorted((ROOT / "src").glob("*.js")), ROOT / "src" / "styles.css"]
        for path in targets:
            txt = path.read_text(encoding="utf-8")
            found = emoji_re.findall(txt)
            self.assertEqual(found, [], f"Se encontraron emojis en {path.name}: {found}")

    def test_no_innerhtml_in_src(self):
        unsafe_re = re.compile(r"\.(?:innerHTML|outerHTML|insertAdjacentHTML)\b")
        for js in sorted((ROOT / "src").glob("*.js")):
            txt = js.read_text(encoding="utf-8")
            self.assertIsNone(unsafe_re.search(txt), f"Uso inseguro de DOM HTML en {js.name}")

    def test_sim_engine_math_in_node(self):
        code = """
        import {
          stormIntensityFactor,
          scaleToParanaRise,
          scaleToSaladoRise,
          isRiverElevated,
          pumpHeadEfficiency,
          WATER_THRESHOLDS,
        } from './src/sim-engine.js';
        import { isValidRiverStage } from './src/live-data.js';

        let sumU = 0, sumC = 0;
        const N = 1000;
        for (let i = 0; i < N; i++) {
          const p = (i + 0.5) / N;
          sumU += stormIntensityFactor(p, 'uniform');
          sumC += stormIntensityFactor(p, 'convective');
        }
        const avgU = sumU / N, avgC = sumC / N;
        if (Math.abs(avgU - 1.0) > 1e-4) throw new Error('uniform integral != 1: ' + avgU);
        if (Math.abs(avgC - 1.0) > 1e-3) throw new Error('convective integral != 1: ' + avgC);
        if (WATER_THRESHOLDS.VISIBLE_M !== 0.04 || WATER_THRESHOLDS.MED_M !== 0.15 || WATER_THRESHOLDS.DEEP_M !== 0.40) {
          throw new Error('Unexpected thresholds');
        }

        // Verificar continuidad C0 hasta 10,00 m (sin saltos > 1 cm) y datum 1:1 exacto en Parana y Salado > 6,2 m
        for (let s = 2.0; s <= 9.995; s += 0.005) {
          const dp = Math.abs(scaleToParanaRise(s + 0.005) - scaleToParanaRise(s));
          const ds = Math.abs(scaleToSaladoRise(s + 0.005) - scaleToSaladoRise(s));
          if (dp > 0.01) throw new Error(`Discontinuidad en Paraná alrededor de ${s.toFixed(3)}: dp=${dp}`);
          if (ds > 0.01) throw new Error(`Discontinuidad en Salado alrededor de ${s.toFixed(3)}: ds=${ds}`);
        }
        if (Math.abs(scaleToParanaRise(10.0) - 6.70) > 1e-6) {
          throw new Error('Datum Parana 10.0 m debe ser +6.70 m sobre base 3.30 m');
        }
        if (Math.abs(scaleToSaladoRise(10.0) - 6.41) > 1e-6) {
          throw new Error('Datum Salado 10.0 m debe ser +6.41 m (pendiente 1.0 arriba de 6.20 m)');
        }
        if (Math.abs(pumpHeadEfficiency(3.30, 3.20) - 1.0) > 1e-6) {
          throw new Error('Eficiencia de bombeo normal debe ser 1.0');
        }
        const effMed = pumpHeadEfficiency(6.50, 6.00);
        const effMax = pumpHeadEfficiency(10.0, 10.0);
        if (effMed >= 0.90 || effMed <= 0.78 || Math.abs(effMax - 0.68) > 1e-6) {
          throw new Error(`Derate manometrico fuera de rango: effMed=${effMed}, effMax=${effMax}`);
        }
        if (isRiverElevated(3.30, 3.20)) throw new Error('Ríos normales no deben figurar elevados');
        if (!isRiverElevated(5.30, 3.20)) throw new Error('Paraná en alerta debe figurar elevado');

        // Verificar filtro de valores centinela corruptos del INA
        if (isValidRiverStage(-9999) || isValidRiverStage(99.9) || isValidRiverStage(null)) {
          throw new Error('Filtro hidrométrico aceptó valor inválido');
        }
        if (!isValidRiverStage(5.83) || !isValidRiverStage(0.25)) {
          throw new Error('Filtro hidrométrico rechazó valor válido');
        }
        console.log('OK sim-engine & live-data math:', avgU.toFixed(4), avgC.toFixed(4));
        """
        res = subprocess.run(["node", "--input-type=module", "-e", code], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_socio_impact_math_in_node(self):
        from validar_eventos import decode_png_rgba

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            for name in ("dem", "layers", "acum", "radios_idx"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            import {{ createSocioImpact }} from "{(ROOT / 'src' / 'socio-impact.js').resolve().as_uri()}";

            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const radiosIdxRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "radios_idx.rgba"));
            const radiosStats = JSON.parse(fs.readFileSync("./assets/radios_stats.json", "utf8"));

            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
              }},
            }});
            const socio = createSocioImpact({{ cfg, radiosIdxRGBA, radiosStats }});
            if (!socio.enabled) throw new Error("socioImpact no habilitado");

            const uv = (lon, lat) => [(lon - cfg.lonMin) / (cfg.lonMax - cfg.lonMin), (cfg.latMax - lat) / (cfg.latMax - cfg.latMin)];
            const radCentro = socio.sampleRadioAtUV(...uv(-60.7080, -31.6495));
            const radLoyola = socio.sampleRadioAtUV(...uv(-60.7420, -31.5765));
            if (!radCentro || radCentro.cob_pct < 80) throw new Error("Microcentro debe tener cobertura >= 80%: " + JSON.stringify(radCentro));
            if (!radLoyola || radLoyola.cob_pct > 40) throw new Error("Loyola debe tener cobertura <= 40%: " + JSON.stringify(radLoyola));

            sim.resetWaterOnly();
            sim.updateWaterBytes();
            const exp0 = socio.computeExposure(sim.waterTexBytes, 0.10);
            if (exp0.radiosAfectados !== 0 || exp0.hogaresSinCloaca !== 0) {{
              throw new Error("Sin agua no debe haber exposicion: " + JSON.stringify(exp0));
            }}

            sim.state.targetMm = 120;
            sim.state.durationHr = 2.0;
            sim.state.drainMode = "saturated";
            sim.state.running = true;
            sim.stepSubsteps(180, true);
            sim.updateWaterBytes();
            const exp1 = socio.computeExposure(sim.waterTexBytes, 0.10);
            if (exp1.radiosAfectados <= 0 || exp1.hogaresSinCloaca <= 0 || exp1.hogaresSinCloaca > exp1.hogaresExpuestos || exp1.hogaresExpuestos > radiosStats.total_hogares) {{
              throw new Error("Exposicion invalida tras tormenta 120 mm: " + JSON.stringify(exp1));
            }}
            console.log("OK socio-impact:", JSON.stringify(exp1));
            """
            mp = td / "check_socio.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_js_syntax_all_modules(self):
        for js in sorted((ROOT / "src").glob("*.js")):
            res = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Error de sintaxis en {js.name}: {res.stderr}")

    def test_default_layers_unchecked_and_no_carto(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        for chk_id in ("chk-risk-layer", "chk-idesf-pot", "chk-bin", "chk-socio-layer"):
            m = re.search(rf'<input[^>]*id="{chk_id}"[^>]*>', html)
            self.assertIsNotNone(m, f"Falta el checkbox {chk_id} en index.html")
            self.assertNotIn("checked", m.group(0), f"{chk_id} debe iniciar desactivado por defecto")
        self.assertRegex(html, r'<button[^>]*class="[^"]*active[^"]*"[^>]*data-idesf="off"')
        for removed in ("chk-osm-salud", "chk-osm-escuelas", "chk-osm-emerg", "pill-salud", "pill-esc", "pill-emerg"):
            self.assertNotIn(removed, html, f"{removed} fue removido y no debe existir en index.html")
        self.assertRegex(html, r'<button[^>]*data-preset="top"[^>]*class="[^"]*active[^"]*"')
        self.assertRegex(html, r'<option[^>]*value="top"[^>]*selected')
        self.assertRegex(html, r'<button[^>]*class="[^"]*active[^"]*"[^>]*data-wvis="uncertainty"')
        self.assertRegex(html, r'<button[^>]*class="[^"]*active[^"]*"[^>]*data-base="sat"')
        self.assertIn('id="sim-banner"', html)
        self.assertIn('id="sl-recreo"', html)
        ui_src = (ROOT / "src" / "ui.js").read_text(encoding="utf-8")
        self.assertNotIn("Sin riesgo", html)
        self.assertNotIn("Sin riesgo", ui_src)
        self.assertIn('p.set("recreo"', ui_src)
        self.assertIn('p.set("base"', ui_src)
        for js in sorted((ROOT / "src").glob("*.js")):
            txt = js.read_text(encoding="utf-8")
            self.assertNotIn("cartocdn.com", txt, f"Referencia rota cartocdn.com en {js.name}")

    def test_validar_eventos_mass_balance(self):
        res = subprocess.run([sys.executable, str(ROOT / "scripts" / "validar_eventos.py")], cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)
        errors = [float(x) for x in re.findall(r"Error:\s*([0-9.]+)%", res.stdout)]
        self.assertGreaterEqual(len(errors), 2, res.stdout)
        for err in errors:
            self.assertLess(err, 1.0)
        self.assertIn("[Test C - Eventos historicos]", res.stdout)
        self.assertNotIn("omitido", res.stdout)
        obs98 = ROOT / "datos" / "idesf_ref" / "scit_cobertura_agua_190198.png"
        if obs98.exists():
            self.assertIn("[Test D - Validacion fluvial 19/01/1998", res.stdout)
            m = re.search(r"\[Test D - Validacion fluvial 19/01/1998[^\n]*\n[^\n]*IoU/CSI=([0-9.]+)%", res.stdout)
            self.assertIsNotNone(m, res.stdout)
            self.assertGreaterEqual(float(m.group(1)), 55.0)

    def test_current_flood_realism_at_580_586_291(self):
        """Verifica que con Parana 5,80 m, Salado Sto. Tome 5,86 m y Recreo 2,91 m no haya efecto banera ni anillos defendidos sumergidos."""
        from validar_eventos import decode_png_rgba

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            for name in ("dem", "layers", "acum"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
              }},
            }});
            sim.state.paranaScale = 5.80;
            sim.state.saladoScale = 5.86;
            sim.state.recreoScale = 2.91;
            sim.stepSubsteps(240, false);

            if (sim.state.resFillPct !== 0) throw new Error("Reservorios deben estar desacoplados del Salado: " + sim.state.resFillPct);
            if (sim.state.urbanFloodHa !== 0) throw new Error("Casco urbano defendido debe estar seco: " + sim.state.urbanFloodHa);
            if (sim.state.extFloodHa < 5000) throw new Error("Valle aluvial extramuros debe reflejar crecida: " + sim.state.extFloodHa);

            const dryMust = [
              ["Reservorios Oeste", -60.7450, -31.5889],
              ["Reservorio Norte", -60.7526, -31.5726],
              ["Relleno Sanitario", -60.7540, -31.5942],
              ["Terraza Salado frente a Relleno (sin onda Recreo)", -60.7640, -31.5930],
              ["Alto Verde Centro", -60.6980, -31.6650],
              ["Alto Verde Sector CAI 1", -60.7001, -31.6589],
              ["Alto Verde Sector CAI 2", -60.6929, -31.6772],
              ["Colastiné Sur (casco defendido)", -60.6045, -31.6630],
              ["La Guardia (anillo La Costa)", -60.6315, -31.6425],
              ["El Pozo / UNL", -60.6605, -31.6365],
              ["Colastiné Norte", -60.6060, -31.6250],
              ["San José del Rincón", -60.5700, -31.6060],
              ["Puerto / Diques", -60.7038, -31.6495],
            ];
            for (const [name, lon, lat] of dryMust) {{
              const u = (lon - cfg.lonMin) / (cfg.lonMax - cfg.lonMin);
              const v = (cfg.latMax - lat) / (cfg.latMax - cfg.latMin);
              const wCm = Math.round(sim.sampleWaterAtUV(u, v) * 100);
              if (wCm > 0) throw new Error(`${{name}} debe estar seco (0 cm), obtuvo ${{wCm}} cm`);
            }}
            """
            mp = td / "check_580.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_bugfix_entre_rios_and_river_isolation(self):
        """Verifica que la barranca entrerriana nunca reciba agua y que Salado alto con Parana normal no inunde el valle del Parana."""
        from validar_eventos import decode_png_rgba

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            for name in ("dem", "layers", "acum"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
                bombeo_capacidades: JSON.parse(fs.readFileSync("./config/bombeo_capacidades.json", "utf8")),
              }},
            }});

            // 1) Crecida extrema (Parana 7,10 + Salado 7,30 + 120 mm) -> luego bajar Parana a 3,28 m
            sim.state.paranaScale = 7.10;
            sim.state.saladoScale = 7.30;
            sim.state.targetMm = 120;
            sim.state.durationHr = 2.5;
            sim.state.drainMode = "saturated";
            sim.state.running = true;
            sim.stepSubsteps(200, true);

            // Barranca Entre Rios debe estar 100% seca incluso con 120 mm
            const uEr = (-60.560 - cfg.lonMin) / (cfg.lonMax - cfg.lonMin);
            const vEr = (cfg.latMax - (-31.710)) / (cfg.latMax - cfg.latMin);
            const erCm = Math.round(sim.sampleWaterAtUV(uEr, vEr) * 100);
            if (erCm > 0) throw new Error("Barranca Entre Rios no debe acumular agua: " + erCm + " cm");

            // Bajar Parana a 3,28 m y reconciliar: valle del Parana (isla este) no debe quedar con > 70 cm
            sim.state.paranaScale = 3.28;
            sim.reconcileRiverDrop();
            const uIsl = (-60.625 - cfg.lonMin) / (cfg.lonMax - cfg.lonMin);
            const vIsl = (cfg.latMax - (-31.658)) / (cfg.latMax - cfg.latMin);
            const islCm = Math.round(sim.sampleWaterAtUV(uIsl, vIsl) * 100);
            if (islCm > 75) throw new Error("Agua del Parana quedo congelada tras bajar slider a 3,28 m: " + islCm + " cm");

            // 2) Sin lluvia, Salado 7,30 m + Parana normal 3,28 m: isla del Parana debe estar seca (sin fuga BFS)
            sim.resetWaterOnly();
            sim.state.paranaScale = 3.28;
            sim.state.saladoScale = 7.30;
            sim.stepSubsteps(120, false);
            const islNoRainCm = Math.round(sim.sampleWaterAtUV(uIsl, vIsl) * 100);
            if (islNoRainCm > 0) throw new Error("Salado se filtro por el cauce del Parana normal: " + islNoRainCm + " cm");
            """
            mp = td / "check_bugs.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_extreme_river_overtopping_up_to_10m(self):
        """Verifica que la extension hasta 10,00 m produzca sobrepaso real de defensas, codifique >6 m sin recorte y se recupere al bajar."""
        from validar_eventos import decode_png_rgba

        html = (ROOT / "index.html").read_text(encoding="utf-8")
        for sid in ("sl-parana", "sl-salado", "sl-recreo"):
            m = re.search(rf'<input[^>]*id="{sid}"[^>]*max="10\.0"', html)
            self.assertIsNotNone(m, f"{sid} debe tener max=\"10.0\" en index.html")
        renderer_src = (ROOT / "src" / "webgl-renderer.js").read_text(encoding="utf-8")
        self.assertGreaterEqual(renderer_src.count("/ 65535.0) * 12.0"), 2, "Vertex y fragment shader deben decodificar uWater sobre 12.0 m")

        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            for name in ("dem", "layers", "acum"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine, WATER_TEX_MAX_M }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            if (WATER_TEX_MAX_M < 12.0) throw new Error("WATER_TEX_MAX_M debe ser >= 12.0");
            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
                bombeo_capacidades: JSON.parse(fs.readFileSync("./config/bombeo_capacidades.json", "utf8")),
              }},
            }});

            sim.state.paranaScale = 10.0;
            sim.state.saladoScale = 10.0;
            sim.state.recreoScale = 10.0;
            sim.stepSubsteps(30, false);
            const urbEarly = sim.state.urbanFloodHa;
            sim.stepSubsteps(150, false);
            sim.updateWaterBytes();
            const urbLate = sim.state.urbanFloodHa;

            const over = sim.getOvertoppedDefenses().filter(o => o.overtopped);
            if (over.length < 5) {{
              throw new Error("A 10,00 m deberian sobrepasarse >=5 tramos de defensa, solo hubo: " + over.length);
            }}
            if (!(urbEarly > 0 && urbLate > urbEarly + 200)) {{
              throw new Error(`Sobrepaso debe ser progresivo por vertedero (early=${{urbEarly}} ha, late=${{urbLate}} ha)`);
            }}
            if (urbLate < 300) {{
              throw new Error("A 10,00 m tras 180 subpasos deberia inundarse casco urbano (>300 ha), dio: " + urbLate);
            }}
            if (sim.state.pumpHeadEffPct !== 68) {{
              throw new Error("Derate manometrico a 10 m debe ser 68%, dio: " + sim.state.pumpHeadEffPct);
            }}
            let maxU16 = 0;
            for (let i = 0; i < sim.waterTexBytes.length; i += 4) {{
              const u16 = (sim.waterTexBytes[i] << 8) | sim.waterTexBytes[i + 1];
              if (u16 > maxU16) maxU16 = u16;
            }}
            const maxEncM = (maxU16 / 65535.0) * WATER_TEX_MAX_M;
            if (maxEncM <= 6.5) {{
              throw new Error("Textura de agua recorto profundidades >6,5 m a 10 m de crecida: " + maxEncM.toFixed(2));
            }}

            sim.state.paranaScale = 3.30;
            sim.state.saladoScale = 3.20;
            sim.state.recreoScale = 2.90;
            sim.reconcileRiverDrop();
            if (sim.state.urbanFloodHa > 1 || sim.state.extFloodHa > 1) {{
              throw new Error("Al bajar de 10 m a nivel normal no se limpio el agua: " + JSON.stringify({{urb: sim.state.urbanFloodHa, ext: sim.state.extFloodHa}}));
            }}
            """
            mp = td / "check_10m.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_elastic_defenses_seepage_weir_and_breach(self):
        """Verifica filtracion por revancha critica, sobrepaso progresivo por vertedero y brechas puntuales interactivas."""
        from validar_eventos import decode_png_rgba

        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('data-tool="breach"', html)
        self.assertIn('id="btn-clear-breaches"', html)

        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            for name in ("dem", "layers", "acum"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
                bombeo_capacidades: JSON.parse(fs.readFileSync("./config/bombeo_capacidades.json", "utf8")),
              }},
            }});

            // 1) Revancha critica (~7,60 m Parana => wl ~16,04 m vs Colastine Sur 16,40 m): activa filtracion sin sobrepaso masivo
            sim.state.paranaScale = 7.60;
            sim.state.saladoScale = 3.20;
            sim.state.cityPumpsActive = false;
            sim.stepSubsteps(80, false);
            if (sim.state.seepageCells <= 0) {{
              throw new Error("Con revancha critica (<0,9 m) deberia registrarse filtracion en pie de defensa");
            }}
            const seepAlerts = sim.getOvertoppedDefenses().filter(o => o.seepage);
            if (seepAlerts.length === 0) {{
              throw new Error("getOvertoppedDefenses() debe reportar tramos en filtracion por revancha critica");
            }}

            // 2) Sobrepaso progresivo (10 m): a los 12 subpasos debe haber menos inundacion urbana que a los 120 subpasos (no instantaneo)
            sim.resetWaterOnly();
            sim.state.paranaScale = 10.0;
            sim.state.saladoScale = 10.0;
            sim.state.recreoScale = 10.0;
            sim.stepSubsteps(12, false);
            const haEarly = sim.state.urbanFloodHa;
            sim.stepSubsteps(108, false);
            const haLate = sim.state.urbanFloodHa;
            if (haLate <= haEarly) {{
              throw new Error(`El sobrepaso debe ser progresivo (12 pasos=${{haEarly}} ha vs 120 pasos=${{haLate}} ha)`);
            }}

            // 3) Brecha puntual interactiva sobre Defensa Oeste (Santa Rosa de Lima) con Salado 6,80 m
            sim.resetWaterOnly();
            sim.state.paranaScale = 3.30;
            sim.state.saladoScale = 6.80;
            sim.state.recreoScale = 5.00;
            sim.state.cityPumpsActive = false;
            sim.stepSubsteps(60, false);
            const haIntact = sim.state.urbanFloodHa;

            const uDef = (-60.7415 - cfg.lonMin) / (cfg.lonMax - cfg.lonMin);
            const vDef = (cfg.latMax - (-31.6440)) / (cfg.latMax - cfg.latMin);
            const br = sim.addBreach(uDef, vDef);
            if (!br.ok || sim.breaches.length !== 1) {{
              throw new Error("addBreach debe enganchar sobre la Defensa Oeste: " + JSON.stringify(br));
            }}
            sim.stepSubsteps(120, false);
            const haBreached = sim.state.urbanFloodHa;
            if (haBreached <= haIntact) {{
              throw new Error(`Brecha en Defensa Oeste deberia dejar entrar agua al polder (intacto=${{haIntact}} ha, brecha=${{haBreached}} ha)`);
            }}

            // Reparar brecha limpia el estado
            sim.clearBreaches();
            if (sim.breaches.length !== 0) throw new Error("clearBreaches no limpio la lista");
            sim.reconcileRiverDrop();
            console.log("OK elastic defenses:", JSON.stringify({{ seepCells: sim.state.seepageCells, haEarly, haLate, haIntact, haBreached }}));
            """
            mp = td / "check_elastic.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_city_pumps_realistic_rain_and_seepage_effect(self):
        """Verifica efecto perceptible y fisicamente acotado de las 75 estaciones ante lluvia y filtraciones por crecida."""
        from validar_eventos import decode_png_rgba

        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            for name in ("dem", "layers", "acum"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            (td / "imperv.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / "impermeabilidad.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const impervRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "imperv.rgba"));
            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA, impervRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
                bombeo_capacidades: JSON.parse(fs.readFileSync("./config/bombeo_capacidades.json", "utf8")),
                reservorios: JSON.parse(fs.readFileSync("./config/reservorios.json", "utf8")),
                canales_idesf: JSON.parse(fs.readFileSync("./config/canales_idesf.json", "utf8")),
              }},
            }});

            // 1) Lluvia 90 mm/2h: bombeo ON debe evacuar >0,8 hm3 y reducir >=20% el area urbana anegada frente a OFF
            sim.resetWaterOnly();
            sim.state.cityPumpsActive = true;
            sim.state.targetMm = 90;
            sim.state.durationHr = 2.0;
            sim.state.soilMode = "wet";
            sim.state.drainMode = "partial";
            sim.state.running = true;
            sim.stepSubsteps(160, true);
            const haOn = sim.state.urbanFloodHa;
            const actOn = sim.state.activePumpM3s;
            const outOn = sim.state.massBalance.pumpOutM3;

            sim.resetWaterOnly();
            sim.state.cityPumpsActive = false;
            sim.state.targetMm = 90;
            sim.state.durationHr = 2.0;
            sim.state.soilMode = "wet";
            sim.state.drainMode = "partial";
            sim.state.running = true;
            sim.stepSubsteps(160, true);
            const haOff = sim.state.urbanFloodHa;

            if (outOn < 750000 || actOn <= 0 || actOn > 165) {{
              throw new Error(`Caudal de bombeo fuera de rango esperado: out=${{outOn}} m3, active=${{actOn}} m3/s`);
            }}
            if (haOn > haOff * 0.80) {{
              throw new Error(`Bombeo ON debe reducir >=20% el anegamiento urbano en 90 mm/2h (ON=${{haOn}} ha vs OFF=${{haOff}} ha)`);
            }}

            // 2) Crecida alta (7,50 m): sin bombeo las filtraciones por revancha acumulan mas agua interna que con bombeo activo
            sim.resetWaterOnly();
            sim.state.paranaScale = 7.50;
            sim.state.saladoScale = 7.50;
            sim.state.recreoScale = 6.50;
            sim.state.cityPumpsActive = true;
            sim.stepSubsteps(240, false);
            const seepHaOn = sim.state.urbanFloodHa;

            sim.resetWaterOnly();
            sim.state.paranaScale = 7.50;
            sim.state.saladoScale = 7.50;
            sim.state.recreoScale = 6.50;
            sim.state.cityPumpsActive = false;
            sim.stepSubsteps(240, false);
            const seepHaOff = sim.state.urbanFloodHa;
            if (seepHaOff <= seepHaOn) {{
              throw new Error(`Con crecida 7,50 m y bombas OFF debe acumularse mas agua filtrada (OFF=${{seepHaOff}} ha vs ON=${{seepHaOn}} ha)`);
            }}
            console.log("OK pumps calibration:", JSON.stringify({{ haOn, haOff, actOn, outOn: Math.round(outOn), seepHaOn, seepHaOff }}));
            """
            mp = td / "check_pumps_cal.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)

    def test_velocity_bridge_and_1d_dual_drainage(self):
        """Verifica red pluvial dual 1D/2D conservativa, constricciones de puentes y velocidad Manning en getQuickSample."""
        from validar_eventos import decode_png_rgba

        cuencas_p = ROOT / "config" / "cuencas_pluviales_1d.json"
        self.assertTrue(cuencas_p.exists(), "Falta config/cuencas_pluviales_1d.json")
        cuencas_cfg = json.loads(cuencas_p.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(cuencas_cfg.get("cuencas", [])), 8)

        with tempfile.TemporaryDirectory() as td_str:
            td = Path(td_str)
            for name in ("dem", "layers", "acum"):
                (td / f"{name}.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / f"{name}.png"))
            (td / "imperv.rgba").write_bytes(decode_png_rgba(ROOT / "assets" / "impermeabilidad.png"))
            js = f"""
            import fs from "node:fs";
            import path from "node:path";
            import {{ createSimEngine }} from "{(ROOT / 'src' / 'sim-engine.js').resolve().as_uri()}";
            const cfgRaw = JSON.parse(fs.readFileSync("./config/region_santa_fe.json", "utf8"));
            const bb = cfgRaw.bbox, gr = cfgRaw.grid, hy = cfgRaw.hydrometry;
            const cfg = {{
              W: gr.w, H: gr.h, MW: gr.mw, MH: gr.mh, SW: gr.sw, SH: gr.sh,
              lonMin: bb.lon_min, lonMax: bb.lon_max, latMin: bb.lat_min, latMax: bb.lat_max,
              worldW: bb.world_w_km, worldH: bb.world_h_km, demMin: gr.dem_min_m, demMax: gr.dem_max_m,
              PARANA_NORMAL: hy.parana_normal_m, SALADO_NORMAL: hy.salado_normal_m
            }};
            const demRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "dem.rgba"));
            const layersRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "layers.rgba"));
            const acumRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "acum.rgba"));
            const impervRGBA = fs.readFileSync(path.join({json.dumps(str(td))}, "imperv.rgba"));
            const heightsM = new Float32Array(cfg.MW * cfg.MH);
            for (let i = 0; i < cfg.MW * cfg.MH; i++) {{
              heightsM[i] = cfg.demMin + (((demRGBA[i*4]<<8)|demRGBA[i*4+1])/65535.0)*(cfg.demMax-cfg.demMin);
            }}
            const sim = createSimEngine({{
              cfg, heightsM, layersRGBA, acumRGBA, impervRGBA,
              cityPumps: JSON.parse(fs.readFileSync("./assets/city_pumps.json", "utf8")),
              osmLines: JSON.parse(fs.readFileSync("./assets/osm_lines.json", "utf8")),
              researchOverrides: {{
                defensas: JSON.parse(fs.readFileSync("./config/defensas.json", "utf8")),
                bombeo_capacidades: JSON.parse(fs.readFileSync("./config/bombeo_capacidades.json", "utf8")),
                reservorios: JSON.parse(fs.readFileSync("./config/reservorios.json", "utf8")),
                canales_idesf: JSON.parse(fs.readFileSync("./config/canales_idesf.json", "utf8")),
                cuencas_pluviales_1d: JSON.parse(fs.readFileSync("./config/cuencas_pluviales_1d.json", "utf8")),
              }},
            }});

            sim.resetWaterOnly();
            sim.state.targetMm = 110;
            sim.state.durationHr = 2.0;
            sim.state.soilMode = "saturated";
            sim.state.drainMode = "partial";
            sim.state.running = true;
            sim.stepSubsteps(150, true);

            const mb = sim.state.massBalance;
            const totalIn = mb.rainInM3 + mb.riverInM3;
            const accounted = mb.storedM3 + mb.drainOutM3 + mb.pumpOutM3 + mb.borderOutM3 + mb.riverOutM3;
            if (!Number.isFinite(totalIn) || !Number.isFinite(accounted) || totalIn <= 0) {{
              throw new Error(`Balance de masa invalido (NaN o cero): in=${{totalIn}}, out=${{accounted}}`);
            }}
            const errPct = Math.abs(totalIn - accounted) / totalIn * 100;
            if (errPct >= 0.01) {{
              throw new Error(`Error balance de masa con red 1D/2D: ${{errPct.toFixed(4)}}%`);
            }}
            if (!(sim.state.pipeFillPct > 0 && sim.state.pipeFillPct <= 100)) {{
              throw new Error(`pipeFillPct fuera de rango en tormenta: ${{sim.state.pipeFillPct}}`);
            }}

            // Buscar celda inundada urbana y verificar speedMs / hazardM2s finitos >= 0
            let foundVel = false;
            for (let v = 0.2; v <= 0.8 && !foundVel; v += 0.02) {{
              for (let u = 0.2; u <= 0.7 && !foundVel; u += 0.02) {{
                const q = sim.getQuickSample(u, v);
                if (q.wM >= 0.10 && Number.isFinite(q.speedMs) && Number.isFinite(q.hazardM2s) && q.speedMs > 0) {{
                  foundVel = true;
                }}
              }}
            }}
            if (!foundVel) {{
              throw new Error("No se detecto velocidad Manning > 0 en celdas urbanas inundadas");
            }}
            console.log("OK 1D/2D + velocity:", JSON.stringify({{ errPct, pipeFillPct: sim.state.pipeFillPct }}));
            """
            mp = td / "check_1d_vel.mjs"
            mp.write_text(js, encoding="utf-8")
            res = subprocess.run(["node", str(mp)], cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)


class TestScriptsBehavior(unittest.TestCase):
    def test_live_data_meaningful_change_ignores_timestamp(self):
        live = json.loads((ROOT / "datos_en_vivo.json").read_text(encoding="utf-8"))
        same = copy.deepcopy(live)
        same["actualizado_utc"] = "2099-01-01T00:00:00+00:00"
        same["clima"]["fecha_local"] = "2099-01-01T12:00"
        self.assertFalse(adv.has_meaningful_change(live, same))

        changed = copy.deepcopy(live)
        changed["rios"]["parana_santa_fe"]["valor_m"] = 6.12
        self.assertTrue(adv.has_meaningful_change(live, changed))

    def test_live_data_all_fail_returns_nonzero_without_overwriting(self):
        orig = (ROOT / "datos_en_vivo.json").read_bytes()
        with mock.patch.object(adv, "fetch_ina_series", side_effect=RuntimeError("down")), \
             mock.patch.object(adv, "fetch_open_meteo", side_effect=RuntimeError("down")):
            rc = adv.main(["--dry-run"])
        self.assertEqual(rc, 1)
        self.assertEqual((ROOT / "datos_en_vivo.json").read_bytes(), orig)

    def test_osm_helpers(self):
        self.assertTrue(dosm.is_entre_rios(-60.58, -31.70))
        self.assertFalse(dosm.is_entre_rios(-60.70, -31.64))
        self.assertGreater(dosm.compute_line_length_m([[-60.70, -31.64], [-60.71, -31.64]]), 900.0)
        clipped = saj.clip_polyline_uv([[0.5, 0.9], [0.6, 1.2]])
        self.assertEqual(len(clipped), 2)
        self.assertAlmostEqual(clipped[1][1], 1.0, places=6)

    def test_ina_stage_bounds_filter(self):
        self.assertTrue(adv.is_valid_river_stage(5.83))
        self.assertTrue(adv.is_valid_river_stage(-0.4))
        self.assertFalse(adv.is_valid_river_stage(-9999))
        self.assertFalse(adv.is_valid_river_stage(42.0))
        self.assertFalse(adv.is_valid_river_stage(None))

    def test_offline_script_escapes_closing_script_tag(self):
        payload = {"evil": "Sector </script><script>alert(1)</script>", "comment": "<!-- test"}
        encoded = boff.safe_json_for_inline_script(payload)
        self.assertNotIn("</script>", encoded.lower())
        self.assertNotIn("<!--", encoded)
        # Sigue siendo una expresion JS valida que devuelve el objeto original
        code = f"const x = {encoded}; if (x.evil !== {json.dumps(payload['evil'])}) process.exit(1);"
        res = subprocess.run(["node", "-e", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_offline_bundle_builds_valid_js(self):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_offline.py")], check=True)
        out_html = (ROOT / "dist" / "visor_offline.html").read_text(encoding="utf-8")
        scripts = [s for s in re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", out_html, re.S) if s.strip()]
        self.assertEqual(len(scripts), 1)
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(scripts[0])
            js_path = Path(tf.name)
        try:
            res = subprocess.run(["node", "--check", str(js_path)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stderr)
        finally:
            js_path.unlink(missing_ok=True)

    def test_optional_desague_only_and_didactic_language(self):
        """Verifica que solo exista desague cloacal opcional (sin IVSH) y lenguaje didactico sin jerga en la interfaz."""
        radios_stats = json.loads((ROOT / "assets" / "radios_stats.json").read_text(encoding="utf-8"))
        radios = radios_stats.get("radios", [])
        self.assertEqual(len(radios), 566)
        for r in radios:
            self.assertIn("cob_pct", r)
            self.assertIn("sin_red_pct", r)
            self.assertNotIn("ivsh", r)
            self.assertNotIn("ivsh_clase", r)

        self.assertFalse((ROOT / "assets" / "escuelas.json").exists())
        self.assertFalse((ROOT / "scripts" / "procesar_vulnerabilidad_compuesta.py").exists())
        self.assertFalse((ROOT / "scripts" / "exportar_assets_sociales_web.py").exists())

        html = (ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="scope-note"', html)
        self.assertIn("vereda norte o a la sur", html)
        self.assertIn('id="author-watermark"', html)
        self.assertIn("Desarrollo · Gaspar Trepá", html)
        self.assertRegex(html, r'<div[^>]*id="socio-controls"[^>]*class="[^"]*hidden[^"]*"')
        self.assertRegex(html, r'<div[^>]*id="socio-impact-wrap"[^>]*class="[^"]*hidden[^"]*"')

        forbidden_jargon = (
            "IVSH",
            "ivsh",
            "Falta de cloaca",
            "Sentinel-1",
            "1D/2D",
            "colectores",
            "trazas D8",
            "drenaje D8",
            "escurrimiento D8",
            "pólder",
            "hietograma",
            "FABDEM",
            "Intramuros",
            "Extramuros",
        )
        for ui_path in (ROOT / "index.html", ROOT / "src" / "story.js", ROOT / "src" / "ui.js"):
            txt = ui_path.read_text(encoding="utf-8")
            for term in forbidden_jargon:
                self.assertNotIn(term, txt, f"Termino confuso o eliminado '{term}' encontrado en {ui_path.name}")


if __name__ == "__main__":
    unittest.main()
