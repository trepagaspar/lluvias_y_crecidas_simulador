#!/usr/bin/env python3
"""
Construye el proyecto maestro QGIS (`qgis/auditoria_hidrica_santa_fe.qgz`) mediante PyQGIS headless:
  - 5 grupos ordenados (Auditoria Defensas/Bombeo, Validacion IDESF, Socio-Habitacional INDEC, FABDEM/D8, Mapa Base)
  - Defensa unificada sin superposicion visual naranja/roja (`defensas_unificadas.geojson`)
  - Capas de auditoria hidrologica (`microcuencas_estaciones_fijas.gpkg` + `depresiones_fabdem.tif`) e IVSH compuesto
  - 5 Temas de Mapa listos para alternar analisis en un clic
  - 4 Laminas A4 apaisadas (300 DPI) guardadas en el .qgz y exportadas a `qgis/laminas/`

Ejecutar con Python de QGIS:
  & "C:\\Program Files\\QGIS 3.40.13\\bin\\python-qgis-ltr.bat" scripts/construir_proyecto_qgis.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsCategorizedSymbolRenderer,
    QgsColorRampShader,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFillSymbol,
    QgsGraduatedSymbolRenderer,
    QgsLayerTreeModel,
    QgsLayoutExporter,
    QgsLayoutItemLabel,
    QgsLayoutItemLegend,
    QgsLayoutItemMap,
    QgsLayoutItemScaleBar,
    QgsLayoutPoint,
    QgsLayoutSize,
    QgsLegendRenderer,
    QgsLegendStyle,
    QgsLineSymbol,
    QgsMapLayerLegendUtils,
    QgsMapRendererSequentialJob,
    QgsMapSettings,
    QgsMapThemeCollection,
    QgsMarkerSymbol,
    QgsPrintLayout,
    QgsProject,
    QgsRasterLayer,
    QgsRasterShader,
    QgsRectangle,
    QgsReferencedRectangle,
    QgsRendererCategory,
    QgsRendererRange,
    QgsSingleBandPseudoColorRenderer,
    QgsSingleSymbolRenderer,
    QgsUnitTypes,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QRectF, QSize, Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QFont  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "region_santa_fe.json"
OUT_QGZ = ROOT / "qgis" / "auditoria_hidrica_santa_fe.qgz"
OUT_PREVIEW = ROOT / "qgis" / "preview_auditoria_defensas.png"
LAMINAS_DIR = ROOT / "qgis" / "laminas"

BASIN_PALETTE = [
    ("EB0", "#ef4444"),
    ("EB0-S", "#f97316"),
    ("EB1", "#f59e0b"),
    ("EB1-S", "#eab308"),
    ("EB2", "#84cc16"),
    ("EB3", "#22c55e"),
    ("EB4", "#10b981"),
    ("EB5", "#14b8a6"),
    ("EB6", "#06b6d4"),
    ("EB-PS", "#0ea5e9"),
    ("EB-EP", "#3b82f6"),
    ("EB-AV", "#6366f1"),
    ("EB-LG", "#8b5cf6"),
    ("EB-CS", "#ec4899"),
]


def _set_pseudocolor(
    layer: QgsRasterLayer,
    stops: list[tuple[float, str, int, str]],
    mode=QgsColorRampShader.Interpolated,
) -> None:
    shader = QgsRasterShader()
    ramp = QgsColorRampShader()
    ramp.setColorRampType(mode)
    items = []
    for val, hex_col, alpha, lbl in stops:
        col = QColor(hex_col)
        col.setAlpha(alpha)
        items.append(QgsColorRampShader.ColorRampItem(val, col, lbl))
    ramp.setColorRampItemList(items)
    ramp.setMinimumValue(stops[0][0])
    ramp.setMaximumValue(stops[-1][0])
    shader.setRasterShaderFunction(ramp)
    renderer = QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader)
    layer.setRenderer(renderer)


def _add_vec(project: QgsProject, group, path: Path, name: str, visible: bool = False) -> QgsVectorLayer:
    lyr = QgsVectorLayer(str(path), name, "ogr")
    if not lyr.isValid():
        raise RuntimeError(f"Capa vectorial invalida: {path} ({lyr.error().summary()})")
    project.addMapLayer(lyr, False)
    node = group.addLayer(lyr)
    node.setItemVisibilityChecked(visible)
    return lyr


def _add_ras(
    project: QgsProject,
    group,
    uri: str,
    name: str,
    provider: str = "gdal",
    crs_auth: str | None = None,
    visible: bool = False,
) -> QgsRasterLayer:
    lyr = QgsRasterLayer(uri, name, provider)
    if not lyr.isValid():
        raise RuntimeError(f"Capa raster invalida: {uri} ({lyr.error().summary()})")
    if crs_auth:
        lyr.setCrs(QgsCoordinateReferenceSystem(crs_auth))
    project.addMapLayer(lyr, False)
    node = group.addLayer(lyr)
    node.setItemVisibilityChecked(visible)
    return lyr


def _build_layout(
    project: QgsProject,
    name: str,
    title: str,
    subtitle: str,
    rect_3857: QgsRectangle,
    crs3857: QgsCoordinateReferenceSystem,
    map_layers: list,
    legend_layers: list,
    out_png: Path,
    legend_cols: int = 1,
) -> None:
    manager = project.layoutManager()
    existing = manager.layoutByName(name)
    if existing is not None:
        manager.removeLayout(existing)

    layout = QgsPrintLayout(project)
    layout.initializeDefaults()
    layout.setName(name)

    # Titulo principal
    lbl_title = QgsLayoutItemLabel(layout)
    lbl_title.setText(title)
    lbl_title.setFont(QFont("Arial", 13, QFont.Bold))
    lbl_title.setFontColor(QColor("#0f172a"))
    lbl_title.attemptMove(QgsLayoutPoint(10, 6, QgsUnitTypes.LayoutMillimeters))
    lbl_title.attemptResize(QgsLayoutSize(277, 8, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(lbl_title)

    # Subtitulo tecnico
    lbl_sub = QgsLayoutItemLabel(layout)
    lbl_sub.setText(subtitle)
    lbl_sub.setFont(QFont("Arial", 9))
    lbl_sub.setFontColor(QColor("#475569"))
    lbl_sub.attemptMove(QgsLayoutPoint(10, 14, QgsUnitTypes.LayoutMillimeters))
    lbl_sub.attemptResize(QgsLayoutSize(277, 6, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(lbl_sub)

    # Mapa principal acotado a y=22..188 mm para dejar aire limpio sobre el pie
    map_item = QgsLayoutItemMap(layout)
    layout.addLayoutItem(map_item)
    map_item.attemptSetSceneRect(QRectF(10, 22, 198, 166))
    map_item.setCrs(crs3857)
    map_item.setKeepLayerSet(True)
    map_item.setLayers(map_layers)
    map_item.zoomToExtent(rect_3857)
    map_item.setFrameEnabled(True)
    map_item.setFrameStrokeColor(QColor("#94a3b8"))
    map_item.setFrameStrokeWidth(QgsLayoutMeasurement_safe(0.35))
    map_item.setBackgroundEnabled(True)
    map_item.setBackgroundColor(QColor("#0f172a"))

    # Indicador Norte simple arriba a la derecha del mapa
    lbl_north = QgsLayoutItemLabel(layout)
    lbl_north.setText("N ^")
    lbl_north.setFont(QFont("Arial", 10, QFont.Bold))
    lbl_north.setFontColor(QColor("#0f172a"))
    lbl_north.setHAlign(Qt.AlignCenter)
    lbl_north.setVAlign(Qt.AlignVCenter)
    lbl_north.setBackgroundEnabled(True)
    lbl_north.setBackgroundColor(QColor(255, 255, 255, 225))
    lbl_north.setFrameEnabled(True)
    lbl_north.setFrameStrokeWidth(QgsLayoutMeasurement_safe(0.25))
    lbl_north.attemptMove(QgsLayoutPoint(194, 25, QgsUnitTypes.LayoutMillimeters))
    lbl_north.attemptResize(QgsLayoutSize(11, 8, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(lbl_north)

    # Leyenda filtrada a capas tematicas clave en barra lateral derecha (x=213..291 mm)
    legend = QgsLayoutItemLegend(layout)
    legend.setTitle("Referencias")
    legend.setLinkedMap(map_item)
    legend.setAutoUpdateModel(False)
    legend.setColumnCount(legend_cols)
    legend.setSplitLayer(legend_cols > 1)
    if legend_cols > 1:
        legend.setColumnSpace(2.5)
    legend.setResizeToContents(True)

    keep_ids = {l.id() for l in legend_layers}
    leg_root = legend.model().rootGroup()

    def _prune(group) -> None:
        for child in list(group.children()):
            if hasattr(child, "layerId"):
                if child.layerId() not in keep_ids:
                    group.removeChildNode(child)
                else:
                    if "19-01-1998" in child.name():
                        child.setCustomProperty("legend/title-label", "Cobertura 19/01/1998 (SCIT verde-cian)")
                        QgsMapLayerLegendUtils.setLegendNodeOrder(child, [])
                        legend.model().refreshLayerLegend(child)
                    elif legend_cols > 1:
                        nm = child.name()
                        if "Estaciones de bombeo" in nm:
                            child.setCustomProperty("legend/title-label", "Estaciones de bombeo")
                        elif "Microcuencas" in nm:
                            child.setCustomProperty("legend/title-label", "Microcuencas fijas (14)")
                        elif "Depresiones" in nm:
                            child.setCustomProperty("legend/title-label", "Depresiones (m)")
            else:
                _prune(child)
                if not child.children():
                    group.removeChildNode(child)
                else:
                    QgsLegendRenderer.setNodeLegendStyle(child, QgsLegendStyle.Hidden)

    _prune(leg_root)

    legend.rstyle(QgsLegendStyle.Title).setFont(QFont("Arial", 9, QFont.Bold))
    legend.rstyle(QgsLegendStyle.Group).setFont(QFont("Arial", 8, QFont.Bold))
    if legend_cols > 1:
        legend.rstyle(QgsLegendStyle.Subgroup).setFont(QFont("Arial", 7, QFont.Bold))
        legend.rstyle(QgsLegendStyle.SymbolLabel).setFont(QFont("Arial", 6))
        legend.setSymbolWidth(4.2)
        legend.setSymbolHeight(2.3)
    else:
        legend.rstyle(QgsLegendStyle.Subgroup).setFont(QFont("Arial", 8, QFont.Bold))
        legend.rstyle(QgsLegendStyle.SymbolLabel).setFont(QFont("Arial", 7))
        legend.setSymbolWidth(5.0)
        legend.setSymbolHeight(2.8)
    legend.attemptMove(QgsLayoutPoint(213, 22, QgsUnitTypes.LayoutMillimeters))
    legend.attemptResize(QgsLayoutSize(78, 148, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(legend)

    # Escala grafica en km
    scalebar = QgsLayoutItemScaleBar(layout)
    scalebar.setLinkedMap(map_item)
    scalebar.setStyle("Single Box")
    scalebar.setUnits(QgsUnitTypes.DistanceKilometers)
    scalebar.setUnitLabel("km")
    scalebar.setNumberOfSegments(3)
    scalebar.setNumberOfSegmentsLeft(0)
    scalebar.setUnitsPerSegment(2.0)
    scalebar.setFont(QFont("Arial", 8))
    scalebar.setHeight(2.5)
    scalebar.attemptMove(QgsLayoutPoint(213, 176, QgsUnitTypes.LayoutMillimeters))
    scalebar.attemptResize(QgsLayoutSize(74, 13, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(scalebar)

    # Pie de fuentes en franja blanca inferior (y=194 mm, libre del mapa)
    lbl_foot = QgsLayoutItemLabel(layout)
    lbl_foot.setText(
        "Fuentes: FABDEM 30 m (Bare-Earth) · IDESF / SCIT Santa Fe · INDEC Censo 2022 / IPEC · "
        "Sistema Santa Fe 3D (EPSG:3857, 300 DPI)"
    )
    lbl_foot.setFont(QFont("Arial", 7))
    lbl_foot.setFontColor(QColor("#64748b"))
    lbl_foot.attemptMove(QgsLayoutPoint(10, 194, QgsUnitTypes.LayoutMillimeters))
    lbl_foot.attemptResize(QgsLayoutSize(277, 8, QgsUnitTypes.LayoutMillimeters))
    layout.addLayoutItem(lbl_foot)

    manager.addLayout(layout)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    exporter = QgsLayoutExporter(layout)
    settings = QgsLayoutExporter.ImageExportSettings()
    settings.dpi = 300
    res = exporter.exportToImage(str(out_png), settings)
    if res != QgsLayoutExporter.Success:
        raise RuntimeError(f"Error exportando lamina {out_png}: codigo {res}")


def QgsLayoutMeasurement_safe(mm: float):
    from qgis.core import QgsLayoutMeasurement
    return QgsLayoutMeasurement(mm, QgsUnitTypes.LayoutMillimeters)


def main() -> int:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    bb = cfg["bbox"]

    qgs = QgsApplication([], False)
    qgs.initQgis()
    try:
        project = QgsProject.instance()
        project.clear()
        project.setTitle("Santa Fe 3D - Auditoria Hidrica Maestra")
        crs3857 = QgsCoordinateReferenceSystem("EPSG:3857")
        crs4326 = QgsCoordinateReferenceSystem("EPSG:4326")
        project.setCrs(crs3857)
        project.setEllipsoid("EPSG:7030")
        project.writeEntryBool("Paths", "/Absolute", False)

        root = project.layerTreeRoot()
        g_aud = root.addGroup("01 - Auditoria Defensas y Bombeo")
        g_idesf = root.addGroup("02 - Validacion Oficial IDESF")
        g_socio = root.addGroup("03 - Vulnerabilidad Socio-Habitacional (INDEC)")
        g_dem = root.addGroup("04 - Relieve e Hidrologia FABDEM")
        g_base = root.addGroup("05 - Mapa Base")

        aux = ROOT / "qgis" / "capas_auxiliares"
        vec = ROOT / "datos" / "vectores"
        dem_dir = ROOT / "datos" / "dem"
        idesf_dir = ROOT / "datos" / "idesf_ref"

        # --- Grupo 01: Auditoria Defensas y Bombeo ---
        pumps_meta = json.loads((aux / "estaciones_bombeo_enriquecidas.geojson").read_text(encoding="utf-8"))
        n_total_pumps = len(pumps_meta.get("features", []))
        n_fixed_pumps = sum(
            1 for f in pumps_meta.get("features", []) if (f.get("properties") or {}).get("tipo") == "fija"
        )
        n_mov_pumps = max(0, n_total_pumps - n_fixed_pumps)
        lyr_pumps = _add_vec(
            project,
            g_aud,
            aux / "estaciones_bombeo_enriquecidas.geojson",
            f"Estaciones de bombeo ({n_fixed_pumps} fijas + {n_mov_pumps} moviles)",
            True,
        )
        lyr_pumps.setRenderer(
            QgsCategorizedSymbolRenderer(
                "tipo",
                [
                    QgsRendererCategory(
                        "fija",
                        QgsMarkerSymbol.createSimple({
                            "name": "diamond",
                            "color": "#10f09e",
                            "size": "3.6",
                            "outline_color": "#020617",
                            "outline_width": "0.5",
                        }),
                        "Fija principal (EB0-EB6)",
                    ),
                    QgsRendererCategory(
                        "movil",
                        QgsMarkerSymbol.createSimple({
                            "name": "circle",
                            "color": "#facc15",
                            "size": "2.0",
                            "outline_color": "#020617",
                            "outline_width": "0.4",
                        }),
                        "Movil / complementaria",
                    ),
                ],
            )
        )

        lyr_crit = _add_vec(project, g_aud, aux / "puntos_criticos_empiricos.geojson", "Puntos criticos empiricos", True)
        lyr_crit.setRenderer(
            QgsSingleSymbolRenderer(
                QgsMarkerSymbol.createSimple({
                    "name": "triangle",
                    "color": "#fb7185",
                    "size": "3.2",
                    "outline_color": "#ffffff",
                    "outline_width": "0.45",
                })
            )
        )

        lyr_def_unif = _add_vec(project, g_aud, aux / "defensas_unificadas.geojson", "Sistema Defensivo Unificado", True)
        lyr_def_unif.setRenderer(
            QgsCategorizedSymbolRenderer(
                "clase",
                [
                    QgsRendererCategory(
                        "consolidada",
                        QgsLineSymbol.createSimple({"color": "#dc2626", "width": "1.1", "line_style": "solid"}),
                        "Defensa consolidada (modelo)",
                    ),
                    QgsRendererCategory(
                        "oficial_idesf_pendiente",
                        QgsLineSymbol.createSimple({"color": "#dc2626", "width": "0.95", "line_style": "solid"}),
                        "Defensa oficial IDESF (a integrar)",
                    ),
                    QgsRendererCategory(
                        "sin_defensa",
                        QgsLineSymbol.createSimple({"color": "#fca5a5", "width": "0.85", "line_style": "dash"}),
                        "Sector extramuros sin defensa",
                    ),
                ],
            )
        )

        lyr_res = _add_vec(project, g_aud, vec / "reservorios_santa_fe.geojson", "Reservorios y cuencos", True)
        lyr_res.setRenderer(
            QgsSingleSymbolRenderer(
                QgsFillSymbol.createSimple({"color": "#14b8a6", "outline_color": "#0f766e", "outline_width": "0.45"})
            )
        )
        lyr_res.setOpacity(0.55)

        lyr_tramos = _add_vec(project, g_aud, aux / "defensas_modelo_tramos.geojson", "Referencia modelo - Tramos (defensas.json)", False)
        lyr_tramos.setRenderer(
            QgsCategorizedSymbolRenderer(
                "tipologia",
                [
                    QgsRendererCategory(
                        "consolidada",
                        QgsLineSymbol.createSimple({"color": "#f59e0b", "width": "0.95", "line_style": "solid"}),
                        "Defensa consolidada",
                    ),
                    QgsRendererCategory(
                        "sin_defensa",
                        QgsLineSymbol.createSimple({"color": "#f43f5e", "width": "0.9", "line_style": "dash"}),
                        "Sector extramuros sin defensa",
                    ),
                ],
            )
        )

        lyr_anillos = _add_vec(project, g_aud, aux / "defensas_modelo_anillos.geojson", "Referencia modelo - Anillos protegidos", False)
        lyr_anillos.setRenderer(
            QgsSingleSymbolRenderer(
                QgsFillSymbol.createSimple({"color": "#fbbf24", "outline_color": "#d97706", "outline_width": "0.4"})
            )
        )
        lyr_anillos.setOpacity(0.20)

        lyr_osm = _add_vec(project, g_aud, vec / "osm_canales_defensas.geojson", "Canales y defensas OSM", False)
        lyr_osm.setRenderer(
            QgsCategorizedSymbolRenderer(
                "tipo",
                [
                    QgsRendererCategory("canal_zanja", QgsLineSymbol.createSimple({"color": "#0ea5e9", "width": "0.6"}), "Canal / zanja OSM"),
                    QgsRendererCategory("defensa_terraplen", QgsLineSymbol.createSimple({"color": "#fb923c", "width": "0.8"}), "Terraplen / defensa OSM"),
                ],
            )
        )

        # --- Grupo 02: Validacion Oficial IDESF ---
        lyr_saguas_def = _add_ras(project, g_idesf, str(idesf_dir / "saguas_defensas.png"), "Defensas oficiales IDESF (raster raw)", "gdal", "EPSG:4326", False)
        _add_ras(project, g_idesf, str(idesf_dir / "MACanales.png"), "Red de Canales de Drenaje IDESF (MACanales)", "gdal", "EPSG:4326", False)
        _add_ras(project, g_idesf, str(idesf_dir / "MACurvasHistoricas.png"), "Crecidas Historicas IDESF (1973-2003)", "gdal", "EPSG:4326", False)
        _add_ras(project, g_idesf, str(idesf_dir / "MACurvasTeoricas.png"), "Recurrencias Teoricas IDESF (Tr 2-100)", "gdal", "EPSG:4326", False)
        lyr_1998 = _add_ras(project, g_idesf, str(idesf_dir / "scit_cobertura_agua_190198.png"), "Cobertura Agua 19-01-1998 (Parana 5.89m INA)", "gdal", "EPSG:4326", False)
        lyr_1998.setOpacity(0.55)
        s1_2016 = ROOT / "datos" / "sentinel1_ref" / "s1_agua_abril_2016.png"
        if s1_2016.exists():
            lyr_s1_2016 = _add_ras(project, g_idesf, str(s1_2016), "Cobertura Agua Sentinel-1 SAR (19-04-2016)", "gdal", "EPSG:4326", False)
            lyr_s1_2016.setOpacity(0.55)

        lyr_riesgo = _add_vec(project, g_idesf, vec / "riesgo hidrico - Santa Fe ciudad.gpkg", "Riesgo Hidrico Base (Zonas I-IV)", False)
        lyr_riesgo.setRenderer(
            QgsCategorizedSymbolRenderer(
                "zonafinal",
                [
                    QgsRendererCategory("I", QgsFillSymbol.createSimple({"color": "#1d4ed8", "outline_style": "no"}), "Zona I - Extramuros"),
                    QgsRendererCategory("II", QgsFillSymbol.createSimple({"color": "#38bdf8", "outline_style": "no"}), "Zona II - Terraza baja"),
                    QgsRendererCategory("II/III", QgsFillSymbol.createSimple({"color": "#2dd4bf", "outline_style": "no"}), "Zona II/III - Transicion"),
                    QgsRendererCategory("III", QgsFillSymbol.createSimple({"color": "#34d399", "outline_style": "no"}), "Zona III - Defendida / periurbana"),
                    QgsRendererCategory("IV", QgsFillSymbol.createSimple({"color": "#e2e8f0", "outline_style": "no"}), "Zona IV - Intramuros"),
                ],
            )
        )
        lyr_riesgo.setOpacity(0.40)

        # --- Grupo 03: Desague Cloacal (INDEC) ---
        lyr_radios = _add_vec(project, g_socio, aux / "radios_cloacas_santafe.gpkg", "Radios censales - % Sin red cloacal (566)", False)
        lyr_radios.setRenderer(
            QgsGraduatedSymbolRenderer(
                "sin_red_pct",
                [
                    QgsRendererRange(0.0, 20.0, QgsFillSymbol.createSimple({"color": "#fef0d9", "outline_color": "#64748b", "outline_width": "0.15"}), "0 - 20% sin red"),
                    QgsRendererRange(20.0, 40.0, QgsFillSymbol.createSimple({"color": "#fdcc8a", "outline_color": "#64748b", "outline_width": "0.15"}), "20 - 40% sin red"),
                    QgsRendererRange(40.0, 60.0, QgsFillSymbol.createSimple({"color": "#fc8d59", "outline_color": "#64748b", "outline_width": "0.15"}), "40 - 60% sin red"),
                    QgsRendererRange(60.0, 80.0, QgsFillSymbol.createSimple({"color": "#d7301f", "outline_color": "#64748b", "outline_width": "0.15"}), "60 - 80% sin red"),
                    QgsRendererRange(80.0, 100.0, QgsFillSymbol.createSimple({"color": "#7f1d1d", "outline_color": "#64748b", "outline_width": "0.15"}), "80 - 100% sin red (critico)"),
                ],
            )
        )
        lyr_radios.setOpacity(0.62)

        lyr_manz = _add_vec(project, g_socio, ROOT / "datos" / "manzanas.shp", "Manzanas urbanas (5397)", False)
        lyr_manz.setRenderer(
            QgsSingleSymbolRenderer(
                QgsFillSymbol.createSimple({"color": "#94a3b8", "outline_color": "#475569", "outline_width": "0.15"})
            )
        )
        lyr_manz.setOpacity(0.30)

        # --- Grupo 04: Relieve e Hidrologia FABDEM ---
        lyr_cuencas = _add_vec(project, g_dem, aux / "microcuencas_estaciones_fijas.gpkg", "Microcuencas estaciones fijas (14)", False)
        lyr_cuencas.setRenderer(
            QgsCategorizedSymbolRenderer(
                "codigo",
                [
                    QgsRendererCategory(
                        code,
                        QgsFillSymbol.createSimple({"color": col, "outline_color": "#0f172a", "outline_width": "0.35"}),
                        code,
                    )
                    for code, col in BASIN_PALETTE
                ],
            )
        )
        lyr_cuencas.setOpacity(0.45)

        lyr_sinks = _add_ras(project, g_dem, str(aux / "depresiones_fabdem.tif"), "Depresiones cerradas FABDEM (DepthInSink m)", "gdal", None, False)
        _set_pseudocolor(
            lyr_sinks,
            [
                (0.0, "#000000", 0, "0.0 m"),
                (0.20, "#f472b6", 130, "0.20 m (bajo)"),
                (0.60, "#c026d3", 190, "0.60 m"),
                (1.50, "#6b21a8", 230, "1.50+ m (critico)"),
            ],
        )

        lyr_bin = _add_ras(project, g_dem, str(dem_dir / "flujo_binario_fabdem.tif"), "Flujo binario D8 (FABDEM)", "gdal", None, False)
        _set_pseudocolor(
            lyr_bin,
            [(0.0, "#000000", 0, "Sin flujo"), (255.0, "#0ea5e9", 220, "Corredor D8")],
            mode=QgsColorRampShader.Exact,
        )

        lyr_acum = _add_ras(project, g_dem, str(dem_dir / "acumulacion_flujo_fabdem.tif"), "Acumulacion flujo D8 (log10)", "gdal", None, False)
        _set_pseudocolor(
            lyr_acum,
            [
                (0.0, "#0f172a", 0, "0"),
                (2.5, "#38bdf8", 110, "2.5"),
                (3.8, "#0284c7", 190, "3.8"),
                (5.0, "#1d4ed8", 230, "5.0"),
            ],
        )

        lyr_fab = _add_ras(project, g_dem, str(dem_dir / "fabdem_santa_fe.tif"), "FABDEM Relieve Suelo Desnudo (m)", "gdal", None, False)
        _set_pseudocolor(
            lyr_fab,
            [
                (9.0, "#1e3a8a", 255, "9 m (cauce)"),
                (11.5, "#0d9488", 255, "11.5 m (valle)"),
                (14.5, "#84cc16", 255, "14.5 m (terraza)"),
                (18.0, "#eab308", 255, "18 m (urbano)"),
                (24.0, "#b45309", 255, "24+ m"),
            ],
        )

        lyr_agua = _add_vec(project, g_dem, vec / "cuerpos_agua_santa_fe.geojson", "Cuerpos de agua (Parana / Salado)", False)
        lyr_agua.setRenderer(
            QgsCategorizedSymbolRenderer(
                "sistema",
                [
                    QgsRendererCategory("parana_setubal", QgsFillSymbol.createSimple({"color": "#2563eb", "outline_style": "no"}), "Parana / Setubal"),
                    QgsRendererCategory("salado", QgsFillSymbol.createSimple({"color": "#0284c7", "outline_style": "no"}), "Rio Salado"),
                ],
            )
        )
        lyr_agua.setOpacity(0.45)

        # --- Grupo 05: Mapa Base ---
        lyr_sat = _add_ras(
            project,
            g_base,
            "type=xyz&url=https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/%7Bz%7D/%7By%7D/%7Bx%7D&zmax=18&zmin=0",
            "Esri Satelite HD",
            "wms",
            None,
            True,
        )
        _add_ras(
            project,
            g_base,
            "type=xyz&url=https://tile.openstreetmap.org/%7Bz%7D/%7Bx%7D/%7By%7D.png&zmax=19&zmin=0",
            "OpenStreetMap",
            "wms",
            None,
            False,
        )

        # --- Temas de Mapa (4 configuraciones) ---
        model = QgsLayerTreeModel(root)
        themes = project.mapThemeCollection()

        def set_vis(mapping: dict[object, bool]) -> None:
            for lyr_obj, vis in mapping.items():
                node = root.findLayer(lyr_obj.id())
                if node is not None:
                    node.setItemVisibilityChecked(vis)

        all_layers = list(project.mapLayers().values())
        base_off = {l: False for l in all_layers}

        t1 = dict(base_off)
        t1.update({lyr_pumps: True, lyr_crit: True, lyr_def_unif: True, lyr_res: True, lyr_sat: True})
        set_vis(t1)
        themes.insert("01 - Sistema Defensivo y Bombeo", QgsMapThemeCollection.createThemeFromCurrentState(root, model))

        t2 = dict(base_off)
        t2.update({lyr_pumps: True, lyr_def_unif: True, lyr_1998: True, lyr_sat: True})
        set_vis(t2)
        themes.insert("02 - Validacion Crecida 19-01-1998", QgsMapThemeCollection.createThemeFromCurrentState(root, model))

        t3 = dict(base_off)
        t3.update({lyr_pumps: True, lyr_res: True, lyr_radios: True, lyr_bin: True, lyr_fab: True})
        set_vis(t3)
        themes.insert("03 - Relieve FABDEM + D8 + Cloacas", QgsMapThemeCollection.createThemeFromCurrentState(root, model))

        t4 = dict(base_off)
        t4.update({lyr_pumps: True, lyr_def_unif: True, lyr_cuencas: True, lyr_sinks: True, lyr_agua: True, lyr_fab: True})
        set_vis(t4)
        themes.insert("04 - Microcuencas Bombeo y Depresiones", QgsMapThemeCollection.createThemeFromCurrentState(root, model))

        # Restaurar Tema 1 activo al guardar
        set_vis(t1)

        # Extension inicial del proyecto en EPSG:3857
        tr = QgsCoordinateTransform(crs4326, crs3857, project)
        rect_wgs = QgsRectangle(float(bb["lon_min"]), float(bb["lat_min"]), float(bb["lon_max"]), float(bb["lat_max"]))
        rect_3857 = tr.transformBoundingBox(rect_wgs)
        project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(rect_3857, crs3857))

        # --- 4 Laminas A4 apaisadas (300 DPI) con fondos locales (sin red XYZ) ---
        _build_layout(
            project,
            "Lamina 01 - Sistema Defensivo y Bombeo",
            "Gran Santa Fe: Sistema Defensivo Unificado, Reservorios y Estaciones de Bombeo",
            f"Anillos de defensa modelados + red oficial IDESF unificada, 24 reservorios pluviales (144,4 ha) y {n_total_pumps} estaciones",
            rect_3857,
            crs3857,
            [lyr_pumps, lyr_crit, lyr_def_unif, lyr_res, lyr_agua, lyr_fab],
            [lyr_def_unif, lyr_pumps, lyr_crit, lyr_res, lyr_agua],
            LAMINAS_DIR / "lamina_01_defensas_y_bombeo.png",
        )

        _build_layout(
            project,
            "Lamina 02 - Microcuencas Bombeo y Depresiones",
            "Microcuencas D8 de Estaciones Fijas y Depresiones Cerradas (FABDEM 30 m)",
            "Area de aporte pluvial por estacion (EB0-EB6, insulares y La Costa) y bajos sin salida hidrologica",
            rect_3857,
            crs3857,
            [lyr_pumps, lyr_def_unif, lyr_sinks, lyr_cuencas, lyr_agua, lyr_fab],
            [lyr_cuencas, lyr_sinks, lyr_def_unif, lyr_pumps],
            LAMINAS_DIR / "lamina_02_microcuencas_y_depresiones.png",
            legend_cols=2,
        )

        _build_layout(
            project,
            "Lamina 03 - Validacion 1998 y Vulnerabilidad Cloacal",
            "Cobertura Fluvial 19/01/1998 (Parana 5,89 m INA) y Deficit Cloacal (INDEC 2022)",
            "Contraste entre mancha historica SCIT-IDESF, cordones defensivos y hogares sin red cloacal por radio censal",
            rect_3857,
            crs3857,
            [lyr_pumps, lyr_def_unif, lyr_1998, lyr_radios, lyr_agua, lyr_fab],
            [lyr_1998, lyr_radios, lyr_def_unif, lyr_pumps],
            LAMINAS_DIR / "lamina_03_validacion_1998_y_cloacas.png",
        )

        OUT_QGZ.parent.mkdir(parents=True, exist_ok=True)
        ok = project.write(str(OUT_QGZ))
        if not ok:
            raise RuntimeError(f"No se pudo guardar {OUT_QGZ}")

        # Preview rapida de verificacion local
        ms = QgsMapSettings()
        ms.setDestinationCrs(crs3857)
        ms.setExtent(rect_3857)
        ms.setOutputSize(QSize(1040, 857))
        ms.setBackgroundColor(QColor("#0f172a"))
        ms.setLayers([lyr_pumps, lyr_crit, lyr_def_unif, lyr_res, lyr_agua, lyr_fab])
        job = QgsMapRendererSequentialJob(ms)
        job.start()
        job.waitForFinished()
        job.renderedImage().save(str(OUT_PREVIEW), "PNG")

        print(
            f"[qgis-proj] Guardado {OUT_QGZ.relative_to(ROOT)} ({OUT_QGZ.stat().st_size // 1024} KB) | "
            f"capas={len(all_layers)} | temas={themes.mapThemes()} | laminas=4"
        )
        return 0
    finally:
        qgs.exitQgis()


if __name__ == "__main__":
    raise SystemExit(main())
