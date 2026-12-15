"""Build the offline QGIS project for the ADIS package (step 5): data/eoc_demo/ADIS EOC map.qgz.

The ADIS obstacle layers sit inside an EXERCISE common operating picture (gis/make_cop_scenario.py, all SIMULATED):
supply routes, incident facilities, friendly units, flooding, power outage, search divisions, area of operations,
plus real hospitals, fire stations, police and power substations from OpenStreetMap.

Map themes:
  EOC map              the full COP over OpenStreetMap
  ADIS obstacles only  obstacles on the map, with hospitals / fire stations
  Reviewer             the review queue and held detections over the drone imagery and Esri satellite imagery;
                       review_queue has a decision dropdown (verify / reject / clear / reopen) that the next ADIS run
                       applies
Route status (open / restricted / blocked) is computed live from the obstacles on the EOC map, so a verified
blockage on a supply route turns it red after the next run; shelters, hospitals and the EOC flag ACCESS BLOCKED
when a confirmed blockage is within 200 m. Roads cleared today show as green checks.
Clearing order (step 6) as numbered badges, in two themes: the SAS network optimization run's ranking, and the
offline solve on the laptop (network/offline_priority.py, same method), redone on every ADIS run. The title bar counts obstacles live too.
Basemaps (OpenStreetMap, Esri World Imagery) are toggleable online tile layers; QGIS keeps viewed tiles on disk, so
an area looked at once online still shows offline. The streets layer is the fully offline fallback.
Right-click action on every obstacle and facility: open Google Street View there (browser, needs internet).
Package layers reload once when ADIS rewrites the package (project macro watching package/updated.txt).
Impact card on the clearing-order badges and obstacles (Run Feature Action tool, or Identify → right-click): street,
routes, facilities in reach, what was detected, response impact, and the drone photo crop; also set as map tips.
Print layout "COP briefing" (A3) for a one-page export. Paths are relative, so the folder can move to any laptop.

Run with QGIS's Python, from the "SAS Hackathon" folder, after gis/aftermath_flights.py, gis/eoc_demo.py reset
and gis/make_cop_scenario.py:
  "C:\\Program Files\\QGIS 3.44.15\\bin\\python-qgis-ltr.bat" gis/make_qgis_project.py
"""

import os
import sys
from urllib.parse import quote

from qgis.core import (Qgis, QgsAction, QgsApplication, QgsBookmark, QgsCategorizedSymbolRenderer,
                       QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsEditorWidgetSetup, QgsField,
                       QgsFillSymbol, QgsLayerTreeLayer, QgsLayerTreeModel, QgsLayoutItemLabel, QgsLayoutItemLegend,
                       QgsLayoutItemMap, QgsLayoutItemPage, QgsLayoutItemPicture, QgsLayoutItemScaleBar, QgsLayoutPoint, QgsLayoutSize,
                       QgsLegendStyle, QgsLinePatternFillSymbolLayer, QgsLineSymbol, QgsMarkerLineSymbolLayer,
                       QgsMarkerSymbol, QgsPalLayerSettings, QgsPrintLayout, QgsProject, QgsRasterLayer,
                       QgsReadWriteContext, QgsRectangle, QgsReferencedRectangle, QgsRendererCategory,
                       QgsRuleBasedRenderer, QgsSimpleLineSymbolLayer, QgsSvgMarkerSymbolLayer, QgsTextBackgroundSettings,
                       QgsTextBufferSettings, QgsTextFormat, QgsUnitTypes, QgsVectorLayer,
                       QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtCore import QMetaType, QPointF, QSizeF
from qgis.PyQt.QtGui import QColor, QFont
from qgis.PyQt.QtXml import QDomDocument

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cop_symbols import CLEARED, FACILITIES, INFRASTRUCTURE, UNITS, data_uri  # noqa: E402

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "data/eoc_demo")
PKG = os.path.join(ROOT, "package", "adis_package.gpkg")
COP = os.path.join(ROOT, "cop", "cop_scenario.gpkg")
OUT = os.path.join(ROOT, "ADIS EOC map.qgz")
RED, AMBER, GREY, BLUE, GREEN = "#d62728", "#f39c12", "#8c8c8c", "#1f6fd1", "#2e7d32"
STATUS_COLORS = {"On EOC map": RED, "Review queue": AMBER, "Held (low confidence)": GREY}
SITES = {"Site 1 · West 14th Street": "site1_west_14th_street.tif", "Site 2 · Sherman Avenue": "site2_sherman_avenue.tif"}
UTM = QgsCoordinateReferenceSystem("EPSG:32616")
BASEMAPS = {"OpenStreetMap": ("https://tile.openstreetmap.org/{z}/{x}/{y}.png", 19),
            "Satellite (Esri World Imagery)":
                ("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", 19)}
OBSTACLE_LABEL = ("if(\"source_channels\" = 'simulated', 'SIMULATED · ' || \"type_label\", "
                  "'Drone · ' || \"type_label\" || ' · ' || round(\"footprint_area_m2\") || ' m²')")
CREDITS = ("EXERCISE · scenario layers SIMULATED · Basemaps: © OpenStreetMap contributors · "
           "Esri World Imagery (Esri, Maxar, Earthstar Geographics)")
STREET_VIEW = ("https://www.google.com/maps/@?api=1&map_action=pano&viewpoint="
               "[% y(transform(centroid($geometry), @layer_crs, 'EPSG:4326')) %],"
               "[% x(transform(centroid($geometry), @layer_crs, 'EPSG:4326')) %]")
# Reload once per ADIS run, not on a timer (a timer redraws, and flickers, every few seconds): a project macro
# watches package/updated.txt, which the export writes last, and reloads the package layers when it changes.
# QGIS asks once to enable macros; without them, close and reopen the project after a run.
RELOAD_MACRO = """
import os
from qgis.PyQt.QtCore import QFileSystemWatcher, QTimer
from qgis.core import QgsProject

_adis = {}


def _adis_reload():
    from qgis.utils import iface
    for lyr in QgsProject.instance().mapLayers().values():
        if "adis_package.gpkg" in lyr.source():
            lyr.reload()
    iface.mapCanvas().refreshAllLayers()


def _adis_changed(path):
    if os.path.exists(path) and path not in _adis["watch"].files():
        _adis["watch"].addPath(path)  # the file is rewritten, not edited: watch the new one
    _adis["timer"].start()  # a run writes it twice (package, then priority): reload once, after the last


def openProject():
    stamp = os.path.join(QgsProject.instance().homePath(), "package", "updated.txt")
    timer = QTimer()
    timer.setSingleShot(True)
    timer.setInterval(4000)
    timer.timeout.connect(_adis_reload)
    watch = QFileSystemWatcher([stamp, os.path.dirname(stamp)])
    watch.fileChanged.connect(_adis_changed)
    watch.directoryChanged.connect(lambda d: _adis_changed(stamp))
    _adis.update(timer=timer, watch=watch)
    try:  # the review panel (gis/qgis_review_panel.py, two folders up from the project)
        import importlib
        import sys
        from qgis.utils import iface
        root = os.path.abspath(os.path.join(QgsProject.instance().homePath(), "..", ".."))
        if os.path.join(root, "gis") not in sys.path:
            sys.path.insert(0, os.path.join(root, "gis"))
        import qgis_review_panel
        importlib.reload(qgis_review_panel)
        qgis_review_panel.start(iface, root)
    except Exception as e:
        from qgis.core import QgsMessageLog
        QgsMessageLog.logMessage(f"ADIS review panel did not open: {e}", "ADIS")


def saveProject():
    pass


def closeProject():
    _adis.clear()
    try:
        import qgis_review_panel
        qgis_review_panel.stop()
    except Exception:
        pass
"""
PHOTO = ("if(file_exists(@project_folder || '/package/thumbs/' || \"obstacle_id\" || '.jpg'), "
         "'<img src=\"file:///' || replace(@project_folder, '\\\\', '/') || '/package/thumbs/' || \"obstacle_id\" || "
         "'.jpg\" width=\"320\">', '<i>No imagery: SIMULATED report</i>')")
PRIORITY_TIP = """<div style="font-family:Segoe UI; font-size:9pt; width:330px">
<b style="font-size:13pt">[% "rank_label" %]</b> &nbsp;clearing order · [% "solver" %]<br>
<b>[% "detected" %]</b><br>
on [% "street" %][% if("routes" <> '', ' · <b>route ' || "routes" || '</b>', '') %]<br>
[% if("near_facilities" <> '', '<span style="color:#c62828">⚠ within 200 m: ' || "near_facilities" || '</span><br>', '') %]
<hr>
<b>Why it matters:</b> it slows emergency response to <b>[% "intersections_slower" %] intersections</b>; the worst
gets <b>[% format_number("worst_delay_min", 1) %] min</b> later[% if("isolated_cut_off" > 0, ', and <b>' ||
"isolated_cut_off" || '</b> can no longer be reached at all', '') %].<br>
<b>Clearing it next</b> takes <b>[% format_number("clearing_benefit_min", 0) %] min</b> off the city's total response
time (every intersection's delay added up).<br>
Last seen [% "last_seen" %] · [% "reports" %] report(s)<br>
[% PHOTO %]
</div>"""
OBSTACLE_TIP = """<div style="font-family:Segoe UI; font-size:9pt; width:330px">
<b>[% "type_label" %]</b> · [% "status_label" %] · confidence [% format_number("confidence", 2) %]
[% if("source_channels" = 'vision', ' · ' || round("footprint_area_m2") || ' m²', ' · SIMULATED report') %]<br>
[% "report_count" %] report(s) · last seen [% format_date(to_datetime("last_confirmed_at"), 'ddd HH:mm') %]<br>
[% PHOTO %]
</div>"""
ALIASES = {"rank_label": "Clearing order",
           "clearing_benefit_min": "Clearing it next: min off total response time (all intersections added up)",
           "isolated_added_min": "On its own: min added to total response time",
           "isolated_cut_off": "Intersections no longer reachable",
           "intersections_slower": "Intersections where response gets slower",
           "worst_delay_min": "Worst extra delay at one intersection (min)",
           "priority_score": "Priority score (0-100)", "impact_summary": "Impact", "street": "Street",
           "routes": "On route", "near_facilities": "Critical facilities within 200 m", "detected": "Detected",
           "reports": "Reports", "last_seen": "Last seen", "solver": "Ranked by", "photo": "Photo"}
ROUTE_STATUS = {"Open": GREEN, "Restricted": AMBER, "Blocked": RED}
ROUTE_WIDTH = {"MSR": 2.0, "EVAC": 2.0, "ASR": 1.2, "HOSP": 1.3}
ROUTE_DASH = {"EVAC": "7;1;1.5;1", "ASR": "4;1.5", "HOSP": "1.5;1"}
ROUTE_KIND = {"MSR": "MSR", "EVAC": "Evacuation route", "ASR": "ASR", "HOSP": "Hospital access"}
ACCESS_M = 200  # a confirmed blockage this close flags the facility "access blocked"
ACCESS = (f"if(array_length(overlay_nearest('EOC map: road blockages', \"obstacle_id\", max_distance:={ACCESS_M})) > 0, "
          "'<br><span style=\"color:#c62828\">⚠ ACCESS BLOCKED</span>', '')")
DIVISION_FILL = {"Searched": "46,125,50,40", "In progress": "241,196,15,55", "Not started": "0,0,0,0"}


def package_layer(layer, name):
    lyr = QgsVectorLayer(f"{PKG}|layername={layer}", name, "ogr")
    assert lyr.isValid(), layer
    return lyr  # reloaded by RELOAD_MACRO when ADIS rewrites the package


def tip(lyr, template):
    """Hover card (View → Show Map Tips) and readable names in the Identify panel."""
    lyr.setMapTipTemplate(template.replace("[% PHOTO %]", "[% " + PHOTO + " %]"))
    lyr.setMapTipsEnabled(True)  # per-layer switch since QGIS 3.32; off unless set
    for f, alias in ALIASES.items():
        if lyr.fields().indexOf(f) >= 0:
            lyr.setFieldAlias(lyr.fields().indexOf(f), alias)
    lyr.setDisplayExpression('"rank_label"' if lyr.fields().indexOf("rank_label") >= 0 else '"type_label"')


CARD_ACTION = """from qgis.utils import iface
from qgis.PyQt.QtWidgets import QMessageBox
box = QMessageBox(iface.mainWindow())
box.setWindowTitle("ADIS · obstacle")
box.setText(\"\"\"{card}\"\"\")
box.exec_()
"""


def card_actions(lyr, template):
    """Click-to-open card (Run Feature Action tool, default action): map tips need a web view some QGIS builds lack;
    a message box renders the same HTML and photo everywhere."""
    card = template.replace("[% PHOTO %]", "[% " + PHOTO + " %]")
    a = QgsAction(Qgis.AttributeActionType.GenericPython, "Impact card", CARD_ACTION.format(card=card), "", False,
                  "", {"Feature", "Canvas"})
    lyr.actions().addAction(a)
    lyr.actions().setDefaultAction("Canvas", a.id())
    lyr.actions().addAction(QgsAction(Qgis.AttributeActionType.OpenUrl, "Open obstacle photo",
                                      "file:///[% replace(@project_folder, '\\', '/') %]/package/thumbs/"
                                      "[% \"obstacle_id\" %].jpg", "", False, "", {"Feature", "Canvas"}))


def aftermath_imagery():
    """One layer for all the early-aftermath photos (gis/aftermath_flights.py): a VRT mosaic next to them."""
    from osgeo import gdal
    here = os.getcwd()
    os.chdir(os.path.join(ROOT, "imagery"))  # relative source paths, so the folder can move
    try:
        tifs = sorted(os.path.join("aftermath", f) for f in os.listdir("aftermath") if f.endswith(".tif"))
        gdal.BuildVRT("aftermath.vrt", tifs, addAlpha=True).FlushCache()
    finally:
        os.chdir(here)
    r = QgsRasterLayer(os.path.join(ROOT, "imagery", "aftermath.vrt"),
                       "Drone imagery · aftermath flights (RescueNet, SIMULATED locations)")
    assert r.isValid()
    return r


def cop_layer(layer, name):
    lyr = QgsVectorLayer(f"{COP}|layername={layer}", name, "ogr")
    assert lyr.isValid(), layer
    return lyr


def basemap(name):
    url, zmax = BASEMAPS[name]
    lyr = QgsRasterLayer(f"type=xyz&url={quote(url, safe=':/')}&zmin=0&zmax={zmax}", name, "wms")
    assert lyr.isValid(), name
    return lyr


def street_view(lyr):
    lyr.actions().addAction(QgsAction(Qgis.AttributeActionType.OpenUrl, "Open Google Street View here", STREET_VIEW,
                                      "", False, "", {"Feature", "Canvas"}))


def text_format(size, color="#202020", bold=True, buffer=True):
    fmt = QgsTextFormat()
    fmt.setFont(QFont("Segoe UI", size, QFont.Bold if bold else QFont.Normal))
    fmt.setSize(size)
    fmt.setColor(QColor(color))
    if buffer:
        b = QgsTextBufferSettings()
        b.setEnabled(True)
        b.setSize(1.2)
        b.setColor(QColor("white"))
        fmt.setBuffer(b)
    return fmt


def label(lyr, expression, size=10, color="#202020", buffer=True, line=False, placement=None, priority=5,
          bold=None, background=None, html=False):
    s = QgsPalLayerSettings()
    s.fieldName, s.isExpression = expression, True
    s.placement = placement or (Qgis.LabelPlacement.Curved if line else Qgis.LabelPlacement.OrderedPositionsAroundPoint)
    s.priority = priority
    fmt = text_format(size, color, not line if bold is None else bold, buffer)
    fmt.setAllowHtmlFormatting(html)
    if background:
        bg = QgsTextBackgroundSettings()
        bg.setEnabled(True)
        bg.setFillColor(QColor(background))
        bg.setStrokeColor(QColor("#000"))
        bg.setStrokeWidth(0.3)
        bg.setSize(QSizeF(1.0, 0.6))
        fmt.setBackground(bg)
        fmt.setBuffer(QgsTextBufferSettings())
    s.setFormat(fmt)
    if line:
        ls = s.lineSettings()
        ls.setMergeLines(True)  # one label per stretch of route, not per street segment
        s.setLineSettings(ls)
    lyr.setLabeling(QgsVectorLayerSimpleLabeling(s))
    lyr.setLabelsEnabled(True)


def outline_symbol(color, alpha=70):
    c = QColor(color)
    return QgsFillSymbol.createSimple({"color": f"{c.red()},{c.green()},{c.blue()},{alpha}", "outline_color": color,
                                       "outline_width": "0.7"})


def marker(color, size, shape="circle"):
    return QgsMarkerSymbol.createSimple({"name": shape, "color": color, "size": str(size),
                                         "outline_color": "white", "outline_width": "0.6"})


def priority_layer(layer, name, color):
    """Clearing-order badges (#1, #2, ...) beside the obstacles, from step 6 (network/offline_priority.py)."""
    lyr = package_layer(layer, name)
    lyr.setRenderer(lyr.renderer().__class__(QgsMarkerSymbol.createSimple(  # the badge sits on the obstacle, so
        {"name": "circle", "color": color, "size": "7", "outline_color": "white", "outline_width": "0.6"})))  # hover hits
    s = QgsPalLayerSettings()
    s.fieldName, s.isExpression = "rank_label", False
    s.placement = Qgis.LabelPlacement.OverPoint
    s.priority = 10
    ps = s.placementSettings()
    ps.setOverlapHandling(Qgis.LabelOverlapHandling.AllowOverlapIfRequired)  # a rank is never dropped
    s.setPlacementSettings(ps)
    s.setFormat(text_format(8, "#ffffff", buffer=False))
    lyr.setLabeling(QgsVectorLayerSimpleLabeling(s))
    lyr.setLabelsEnabled(True)
    return lyr


def svg_symbol(svg, size):
    sym = QgsMarkerSymbol()
    sym.changeSymbolLayer(0, QgsSvgMarkerSymbolLayer(data_uri(svg), size))
    return sym


def svg_categories(lyr, field, svgs, size, labels=None):
    lyr.setRenderer(QgsCategorizedSymbolRenderer(field, [
        QgsRendererCategory(k, svg_symbol(v, size), (labels or {}).get(k, k)) for k, v in svgs.items()]))


def route_symbol(kind, status):
    w = ROUTE_WIDTH[kind]
    casing = {"color": "white", "width": str(w + 0.9), "capstyle": "round", "joinstyle": "round"}
    line = {"color": ROUTE_STATUS[status], "width": str(w), "capstyle": "round", "joinstyle": "round"}
    if kind in ROUTE_DASH:
        line.update({"use_custom_dash": "1", "customdash": ROUTE_DASH[kind], "capstyle": "flat"})
    sym = QgsLineSymbol.createSimple(casing)
    sym.appendSymbolLayer(QgsSimpleLineSymbolLayer.create(line))
    if status == "Blocked":  # a red X on every blocked stretch
        ml = QgsMarkerLineSymbolLayer()
        ml.setPlacements(Qgis.MarkerLinePlacement.CentralPoint)
        ml.setSubSymbol(QgsMarkerSymbol.createSimple({"name": "cross2", "color": RED, "size": "5",
                                                      "outline_color": RED, "outline_width": "1.1"}))
        sym.appendSymbolLayer(ml)
    return sym


def route_layer(active):
    routes = cop_layer("routes", "Routes (MSR / ASR, evacuation, hospital access)")
    near = f"overlay_nearest('{active.id()}', \"obstacle_id\", max_distance:=15"  # obstacles on the EOC map
    routes.addExpressionField(f"CASE WHEN array_length({near}, filter:=\"passability\" = 'blocked')) > 0 "
                              f"THEN 'Blocked' WHEN array_length({near})) > 0 THEN 'Restricted' ELSE 'Open' END",
                              QgsField("status", QMetaType.Type.QString))
    root = QgsRuleBasedRenderer.Rule(None)
    for kind in ROUTE_WIDTH:
        for status in ROUTE_STATUS:
            root.appendChild(QgsRuleBasedRenderer.Rule(route_symbol(kind, status),
                                                       filterExp=f"\"kind\" = '{kind}' AND \"status\" = '{status}'",
                                                       label=f"{ROUTE_KIND[kind]} · {status.lower()}"))
    routes.setRenderer(QgsRuleBasedRenderer(root))
    label(routes, "\"route_id\" || if(\"status\" = 'Open', '', ' · ' || upper(\"status\"))", size=8, line=True,
          bold=True, background="#ffffff", priority=8, placement=Qgis.LabelPlacement.Line)
    return routes


def hazard_layers():
    ao = cop_layer("area_of_operations", "Area of operations")
    ao.setRenderer(ao.renderer().__class__(QgsFillSymbol.createSimple(
        {"color": "0,0,0,0", "outline_color": "#111", "outline_width": "1.1", "outline_style": "dash dot"})))

    divisions = cop_layer("search_divisions", "Search divisions (USAR)")
    divisions.setRenderer(QgsCategorizedSymbolRenderer("status", [QgsRendererCategory(
        k, QgsFillSymbol.createSimple({"color": c, "outline_color": "#333", "outline_width": "0.5",
                                       "outline_style": "dash"}), f"Search: {k.lower()}")
        for k, c in DIVISION_FILL.items()]))
    label(divisions, "\"label\"", size=9, color="#444", placement=Qgis.LabelPlacement.OverPoint, priority=1)

    flooding = cop_layer("flooding", "Flooding reported")
    sym = QgsFillSymbol.createSimple({"color": "79,163,224,80", "outline_color": BLUE, "outline_width": "0.4"})
    hatch = QgsLinePatternFillSymbolLayer()
    hatch.setLineAngle(45)
    hatch.setDistance(1.6)
    hatch.setSubSymbol(QgsLineSymbol.createSimple({"color": BLUE, "width": "0.25"}))
    sym.appendSymbolLayer(hatch)
    flooding.setRenderer(flooding.renderer().__class__(sym))
    label(flooding, "'FLOODING'", size=8, color=BLUE, placement=Qgis.LabelPlacement.OverPoint, priority=2)

    outage = cop_layer("power_outage", "Power outage")
    outage.setRenderer(outage.renderer().__class__(QgsFillSymbol.createSimple(
        {"color": "142,68,173,18", "outline_color": "#8e44ad", "outline_width": "0.9", "outline_style": "dash"})))
    label(outage, "'POWER OUT · ' || \"detail\"", size=8, color="#6c3483", placement=Qgis.LabelPlacement.Line,
          priority=2)
    return ao, divisions, flooding, outage


def add_bookmark(mgr, name, extent):
    b = QgsBookmark()
    b.setName(name)
    b.setExtent(QgsReferencedRectangle(extent, UTM))
    mgr.addBookmark(b)


def decorations(proj, active, queue):
    """Title bar with live counts, north arrow, scale bar, credits: what a COP screen carries."""
    count = lambda lyr: f"[% aggregate('{lyr.id()}', 'count', \"obstacle_id\") %]"
    title = (f"EXERCISE · SIMULATED SCENARIO    Panama City EOC · Common operating picture    "
             f"ADIS road obstacles: {count(active)} on the map · {count(queue)} awaiting review")
    fmt = text_format(11, "#ffffff", buffer=False)
    doc = QDomDocument()
    doc.appendChild(fmt.writeXml(doc, QgsReadWriteContext()))
    for key, value in [("/Enabled", True), ("/Label", title), ("/BackgroundColor", "20,33,61,235"),
                       ("/Placement", 4), ("/MarginH", 0), ("/MarginV", 0), ("/Font", doc.toString())]:
        proj.writeEntry("TitleLabel", key, value)
    proj.writeEntry("Macros", "/pythonCode", RELOAD_MACRO)
    proj.writeEntry("CopyrightLabel", "/Enabled", True)
    proj.writeEntry("CopyrightLabel", "/Label", CREDITS)
    proj.writeEntry("CopyrightLabel", "/Placement", 3)
    for key, value in [("/Enabled", True), ("/Placement", 2), ("/Size", 30), ("/MarginV", 6)]:
        proj.writeEntry("NorthArrow", key, value)
    for key, value in [("/Enabled", True), ("/Placement", 0), ("/Style", 1), ("/PreferredSize", 500),
                       ("/Snapping", True)]:
        proj.writeEntry("ScaleBar", key, value)


def briefing_layout(proj, extent, hide):
    """One-page A3 COP briefing: map on the EOC map theme, legend, scale, north arrow, exercise marking."""
    lay = QgsPrintLayout(proj)
    lay.initializeDefaults()
    lay.setName("COP briefing")
    page = lay.pageCollection().page(0)
    page.setPageSize("A3", QgsLayoutItemPage.Landscape)
    mm = QgsUnitTypes.LayoutMillimeters

    def text(s, x, y, w, h, size, color="#111", bg=None, bold=True):
        t = QgsLayoutItemLabel(lay)
        t.setText(s)
        t.setTextFormat(text_format(size, color, bold, buffer=False))
        if bg:
            t.setBackgroundEnabled(True)
            t.setBackgroundColor(QColor(bg))
        t.setMarginX(3)
        lay.addLayoutItem(t)
        t.attemptMove(QgsLayoutPoint(x, y, mm))
        t.attemptResize(QgsLayoutSize(w, h, mm))
        return t

    text("EXERCISE · EXERCISE · EXERCISE    All scenario layers SIMULATED", 0, 0, 420, 9, 12, "#ffffff", "#b71c1c")
    text("Panama City EOC · Common operating picture · ADIS road obstacles", 8, 11, 400, 10, 16)
    text("Situation as of Sat 10 Oct 2026 · Obstacles from ADIS (drone + simulated reports) · "
         "MSR / ASR status computed from obstacles on the map", 8, 21, 300, 7, 8, "#444", bold=False)

    m = QgsLayoutItemMap(lay)
    m.setFrameEnabled(True)
    lay.addLayoutItem(m)
    m.attemptMove(QgsLayoutPoint(8, 30, mm))
    m.attemptResize(QgsLayoutSize(290, 258, mm))
    m.setCrs(UTM)
    m.setExtent(extent)
    m.setFollowVisibilityPreset(True)
    m.setFollowVisibilityPresetName("EOC map")

    leg = QgsLayoutItemLegend(lay)
    leg.setTitle("Legend")
    leg.setLinkedMap(m)
    lay.addLayoutItem(leg)
    leg.setAutoUpdateModel(False)
    group = leg.model().rootGroup()
    for node in list(group.findLayers()):
        if node.layer() in hide:
            node.parent().removeChildNode(node)
    for g in [c for c in group.children() if hasattr(c, "findLayers") and not c.findLayers()]:
        group.removeChildNode(g)  # groups left empty (drone imagery, basemaps)
    leg.setLegendFilterByMapEnabled(True)
    leg.setSymbolHeight(4)
    leg.setSymbolWidth(6)
    for st in (QgsLegendStyle.Style.Group, QgsLegendStyle.Style.Subgroup):
        leg.rstyle(st).setTextFormat(text_format(8, bold=True, buffer=False))
    leg.rstyle(QgsLegendStyle.Style.SymbolLabel).setTextFormat(text_format(7, bold=False, buffer=False))
    leg.setColumnCount(2)
    leg.setSplitLayer(True)
    leg.attemptMove(QgsLayoutPoint(302, 30, mm))
    leg.attemptResize(QgsLayoutSize(114, 232, mm))
    leg.setResizeToContents(False)

    sb = QgsLayoutItemScaleBar(lay)
    sb.setStyle("Single Box")
    sb.setLinkedMap(m)
    sb.applyDefaultSize()
    lay.addLayoutItem(sb)
    sb.attemptMove(QgsLayoutPoint(12, 276, mm))

    arrow = QgsLayoutItemPicture(lay)
    arrow.setPicturePath(os.path.join(QgsApplication.svgPaths()[0], "arrows", "NorthArrow_04.svg"))
    lay.addLayoutItem(arrow)
    arrow.attemptMove(QgsLayoutPoint(280, 34, mm))
    arrow.attemptResize(QgsLayoutSize(14, 14, mm))
    arrow.setLinkedMap(m)

    text(CREDITS, 302, 266, 114, 20, 6, "#555", bold=False)
    proj.layoutManager().addLayout(lay)


def main():
    app = QgsApplication([], False)
    app.initQgis()
    proj = QgsProject.instance()
    proj.setCrs(UTM)
    proj.setFilePathStorage(Qgis.FilePathType.Relative)
    proj.setTitle("ADIS · EOC common operating picture (offline, EXERCISE)")
    root = proj.layerTreeRoot()

    # basemap: streets + facilities, both offline
    bases = [basemap(n) for n in BASEMAPS]
    osm, satellite = bases
    streets = QgsVectorLayer(os.path.join(ROOT, "basemap", "panama_city_streets.geojson"), "Streets (offline)", "ogr")
    streets.setRenderer(streets.renderer().__class__(QgsLineSymbol.createSimple({"color": "#c8c8c8", "width": "0.7"})))
    label(streets, '"name"', size=8, color="#606060", line=True, priority=0)
    fac_uri = "file:///" + os.path.join(ROOT, "basemap", "facilities.csv").replace("\\", "/") + \
              "?delimiter=,&xField=lon&yField=lat&crs=EPSG:4326"
    facilities = QgsVectorLayer(fac_uri, "Hospitals and fire stations", "delimitedtext")
    svg_categories(facilities, "kind", {k: INFRASTRUCTURE[k] for k in ("hospital", "fire_station")}, 4.6,
                   {"hospital": "Hospital", "fire_station": "Fire station"})
    label(facilities, "coalesce(nullif(\"name\", ''), if(\"kind\" = 'hospital', 'Hospital', 'Fire station')) || "
          + ACCESS, size=7, color="#0d47a1", priority=7, html=True)

    # drone imagery
    imagery = []
    for name, f in SITES.items():
        r = QgsRasterLayer(os.path.join(ROOT, "imagery", f), f"Drone imagery · {name} (RescueNet, SIMULATED location)")
        assert r.isValid(), f
        imagery.append(r)
    imagery.append(aftermath_imagery())

    # ADIS package layers
    coverage = package_layer("coverage", "Drone coverage")
    coverage.setRenderer(coverage.renderer().__class__(QgsFillSymbol.createSimple(
        {"color": "0,0,0,0", "outline_color": BLUE, "outline_width": "0.5", "outline_style": "dash"})))
    outlines = package_layer("obstacle_footprints", "Obstacle outlines")
    outlines.setRenderer(QgsCategorizedSymbolRenderer("status_label", [
        QgsRendererCategory(k, outline_symbol(c), k) for k, c in STATUS_COLORS.items()]))
    eoc_outlines = package_layer("obstacle_footprints", "EOC map: blockage outlines")
    eoc_outlines.setSubsetString("\"status\" IN ('active', 'verified')")  # unconfirmed never reaches the EOC map
    eoc_outlines.setRenderer(eoc_outlines.renderer().__class__(outline_symbol(RED)))
    held = package_layer("held", "Held (low confidence)")
    held.setRenderer(held.renderer().__class__(marker(GREY, 3)))
    label(held, "\"type_label\" || ' · ' || format_number(\"confidence\", 2)", size=8, color="#505050")
    queue = package_layer("review_queue", "Review queue")
    queue.setRenderer(queue.renderer().__class__(marker(AMBER, 4.5)))
    label(queue, OBSTACLE_LABEL + " || ' · ' || format_number(\"confidence\", 2)", color="#8a5a00", priority=9)
    queue.setEditorWidgetSetup(queue.fields().indexOf("decision"), QgsEditorWidgetSetup(
        "ValueMap", {"map": [{"(not decided)": ""}, {"Verify: road is blocked": "verify"},
                             {"Reject: not a blockage": "reject"}, {"Clear: road is open again": "clear"},
                             {"Reopen": "reopen"}]}))
    cleared = package_layer("cleared", "Cleared today (road open again)")
    cleared.setRenderer(cleared.renderer().__class__(svg_symbol(CLEARED, 4.2)))
    label(cleared, "'Cleared ' || format_date(to_datetime(\"updated_at\"), 'HH:mm')", size=7, color=GREEN, priority=3)
    prio_sas = priority_layer("priority_sas", "Clearing order · SAS network optimization", "#14213d")
    prio_off = priority_layer("priority_offline", "Clearing order · offline (field laptop)", "#6a1b9a")
    active = package_layer("eoc_active", "EOC map: road blockages")
    active.setRenderer(active.renderer().__class__(marker(RED, 5)))
    label(active, OBSTACLE_LABEL, size=9, color="#8b0000", priority=10)

    # EXERCISE COP layers (all SIMULATED except the OSM infrastructure)
    routes = route_layer(active)
    ao, divisions, flooding, outage = hazard_layers()
    incident = cop_layer("incident_facilities", "Incident facilities (SIMULATED)")
    svg_categories(incident, "kind", FACILITIES, 5)
    label(incident, "\"name\" || '<br>' || \"status\" || if(\"kind\" IN ('Shelter', 'EOC', 'Alternate care site'), "
          + ACCESS + ", '')", size=7, color="#222", priority=7, html=True)
    units = cop_layer("units", "Friendly units (SIMULATED)")
    svg_categories(units, "unit_type", UNITS, 7)
    label(units, "\"designation\"", size=7, color="#00334d", priority=6)
    infra = cop_layer("osm_infrastructure", "Police and power substations (OpenStreetMap)")
    infra.setSubsetString("\"kind\" IN ('Police', 'Power substation')")
    svg_categories(infra, "kind", {k: INFRASTRUCTURE[k] for k in ("Police", "Power substation")}, 4.2)

    for lyr in (facilities, held, queue, active, outlines, eoc_outlines, incident, units, infra, prio_sas, prio_off):
        street_view(lyr)
    for lyr in (prio_sas, prio_off):
        tip(lyr, PRIORITY_TIP)
        card_actions(lyr, PRIORITY_TIP)
    for lyr in (active, queue, held):
        tip(lyr, OBSTACLE_TIP)
        card_actions(lyr, OBSTACLE_TIP)
    cop = [units, incident, facilities, infra, routes, flooding, outage, divisions, ao]
    for lyr in (*bases, streets, *imagery, coverage, outlines, eoc_outlines, held, cleared, queue, active, prio_sas,
                prio_off, *cop):
        proj.addMapLayer(lyr, False)
    groups = {}
    for gname, layers in [("Clearing priority (step 6)", (prio_sas, prio_off)),
                          ("ADIS · road obstacles", (active, eoc_outlines, queue, held, cleared, outlines, coverage)),
                          ("Units and incident facilities", (units, incident)),
                          ("Critical infrastructure", (facilities, infra)),
                          ("Routes", (routes,)),
                          ("Hazards and search", (flooding, outage, divisions)),
                          ("Boundaries", (ao,)),
                          ("Drone imagery", imagery),
                          ("Streets", (streets,)),
                          ("Basemaps (online, cached)", bases)]:
        grp = groups[gname] = root.addGroup(gname)
        for lyr in layers:
            grp.addLayer(lyr)

    # map themes
    model = QgsLayerTreeModel(root)
    themes = proj.mapThemeCollection()
    show = {"EOC map": {active, eoc_outlines, cleared, *cop, osm},
            "EOC map · clearing order (SAS)": {active, eoc_outlines, cleared, prio_sas, *cop, osm},
            "EOC map · clearing order (offline)": {active, eoc_outlines, cleared, prio_off, *cop, osm},
            "ADIS obstacles only": {active, eoc_outlines, facilities, osm},
            "Reviewer": {queue, held, outlines, coverage, satellite, *imagery}}

    def apply_theme(visible):
        for node in root.findLayers():
            node.setItemVisibilityChecked(node.layer() in visible)
        for grp in groups.values():
            grp.setItemVisibilityChecked(any(n.layer() in visible for n in grp.findLayers()))

    for theme, visible in show.items():
        apply_theme(visible)
        themes.insert(theme, themes.createThemeFromCurrentState(root, model))
    apply_theme(show["EOC map"])  # open on the full COP
    decorations(proj, active, queue)

    # bookmarks: each drone site, both, and the whole area; start on the whole area
    mgr = proj.bookmarkManager()
    for name, r in zip(SITES, imagery):
        e = r.extent()
        e.scale(1.6)
        add_bookmark(mgr, name, e)
    both = QgsRectangle(imagery[0].extent())
    both.combineExtentWith(imagery[1].extent())
    both.grow(450)
    add_bookmark(mgr, "Both drone sites", both)
    every = QgsCoordinateTransform(outlines.crs(), UTM, proj).transformBoundingBox(outlines.extent())
    every.combineExtentWith(both)
    every.scale(1.15)  # room for labels at the edges
    add_bookmark(mgr, "All obstacles", every)
    city = QgsRectangle(ao.extent())
    city.scale(1.03)
    add_bookmark(mgr, "Whole AO", city)
    proj.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(every, UTM))

    briefing_layout(proj, city, hide={streets, *bases, *imagery, coverage, outlines, held, queue, prio_sas, prio_off})
    assert proj.write(OUT), OUT
    print("wrote", OUT)
    app.exitQgis()


if __name__ == "__main__":
    main()
