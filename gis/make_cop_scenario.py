"""EXERCISE ONLY: the rest of the EOC's common operating picture around the ADIS obstacle layers, for the QGIS demo.

An EOC map is more than obstacles: supply routes, incident facilities, friendly units, hazards, search progress.
ADIS produces none of these; the EOC's own staff would. This builds a plausible SIMULATED set for Panama City so the
obstacle layers sit in context, and every feature says SIMULATED / EXERCISE in its attributes.

  real (OpenStreetMap)  streets, police, power substations, helipads, schools, coastline / bayous (context only)
  simulated             MSR / ASR, evacuation and hospital access routes (along real streets), EOC, ICP, staging, shelters (at real schools), PODs,
                        helispots, debris site, fuel, alternate care site, traffic control points, units
                        (engineer, USAR, medical, law enforcement, utility, aviation), flooding, power outage,
                        search divisions, area of operations

Route status (open / restricted / blocked) is not stored: the QGIS project works it out live from the ADIS obstacles
on the EOC map, so a reviewer's decision changes the route colour on the next run.

Output: data/eoc_demo/cop/cop_scenario.gpkg (EPSG:32616). OSM context is fetched once into
data/network/panama_city/osm_context.json; later runs are offline.
Run from the "SAS Hackathon" folder:  cv/.venv/Scripts/python.exe gis/make_cop_scenario.py
"""

import json
import os

import geopandas as gpd
import networkx as nx
import pandas as pd
import requests
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

NET = "data/network/panama_city"
OSM = f"{NET}/osm_context.json"
OUT = "data/eoc_demo/cop/cop_scenario.gpkg"
UTM = 32616
BBOX = (30.12, -85.71, 30.21, -85.61)  # s, w, n, e
OVERPASS = "https://overpass-api.de/api/interpreter"
AS_OF = "2026-10-10T21:30:00+00:00"
SIM = "SIMULATED (exercise)"

# routes along real streets: (id, kind, road, preferred street names, waypoints...); a waypoint is a lon/lat or a
# street segment id: the routes that serve hospitals and evacuation run through the segments step 6's obstacles sit on
ROUTES = [("MSR 1", "MSR", "15th Street (US-98)", {"West 15th Street", "East 15th Street"},
           (-85.7012, 30.1753), (-85.6196, 30.1750)),
          ("MSR 2", "MSR", "Harrison Avenue", {"Harrison Avenue", "West Government Street"}, "S95840551_95850895",
           (-85.6600, 30.1952)),
          ("ASR 1", "ASR", "11th Street", {"West 11th Street", "East 11th Street"},
           (-85.7012, 30.1680), (-85.6211, 30.1677)),
          ("ASR 2", "ASR", "Sherman Avenue", {"Sherman Avenue"}, (-85.6330, 30.1500), (-85.6330, 30.1850)),
          ("EVAC 1", "EVAC", "SR 390 · Frankford Ave / St Andrews Blvd", {"Frankford Avenue", "Saint Andrews Boulevard"},
           (-85.6920, 30.1652), (-85.7005, 30.1898)),
          ("HOSP 1", "HOSP", "Sacred Heart access · west", {"East 8th Street", "East 6th Street"},
           (-85.6600, 30.1626), "S95836061_95847853", (-85.6484, 30.1594)),
          ("HOSP 2", "HOSP", "Sacred Heart access · east", {"East 9th Street"}, (-85.6330, 30.1645),
           "S95842516_95844227", (-85.6484, 30.1594))]

# incident facilities: (kind, name, lon, lat, status)
FACILITIES = [
    ("EOC", "City EOC", -85.6447, 30.1768, "Activated · Level 1"),
    ("ICP", "ICP · Route clearance", -85.6612, 30.1764, "Operational"),
    ("Staging area", "Staging 1 · North", -85.6705, 30.1880, "Open"),
    ("Staging area", "Staging 2 · East", -85.6262, 30.1765, "Open"),
    ("Shelter", "Shelter 1", -85.6683, 30.1697, "Open · 240 / 400"),
    ("Shelter", "Shelter 2", -85.6407, 30.1659, "Open · 310 / 350"),
    ("Shelter", "Shelter 3", -85.6885, 30.1800, "At capacity · 200 / 200"),
    ("POD", "POD 1 · water, MREs", -85.6862, 30.1862, "Open 07:00–19:00"),
    ("POD", "POD 2 · water, MREs, tarps", -85.6468, 30.1802, "Open 07:00–19:00"),
    ("POD", "POD 3 · water", -85.6252, 30.1648, "Opening 08:00"),
    ("Helispot", "HLZ 1", -85.6497, 30.1578, "Open · hospital pad"),
    ("Helispot", "HLZ 2", -85.6575, 30.1720, "Open · school field"),
    ("Debris site", "Debris management site", -85.6955, 30.1905, "Receiving"),
    ("Fuel point", "Fuel point", -85.6650, 30.1882, "Open · diesel, gasoline"),
    ("Alternate care site", "Alternate care site", -85.6712, 30.1795, "Open · 40 beds"),
]

# friendly units: (type, designation, lon, lat, tasking)
UNITS = [
    ("Engineer", "ENG TM 1 · route clearance", -85.6722, 30.1890, "Staged · awaiting clearing order"),
    ("Engineer", "ENG TM 2 · route clearance", -85.6688, 30.1870, "Staged · awaiting clearing order"),
    ("Engineer", "ENG TM 3 · route clearance", -85.6245, 30.1778, "Staged · awaiting clearing order"),
    ("USAR", "USAR TF 1", -85.6560, 30.1560, "Searching DIV E"),
    ("USAR", "USAR TF 2", -85.6960, 30.1725, "Searching DIV A"),
    ("Medical", "Ambulance strike team 1", -85.6470, 30.1606, "Available at hospital"),
    ("Medical", "Ambulance strike team 2", -85.6690, 30.1808, "At alternate care site"),
    ("Law enforcement", "LE · traffic control", -85.6420, 30.1780, "Manning traffic control points"),
    ("Utility", "Utility line crew 1", -85.6350, 30.1620, "Restoring feeders, east"),
    ("Utility", "Utility line crew 2", -85.6440, 30.1530, "Restoring feeders, waterfront"),
    ("Aviation", "Rotary wing · MEDEVAC", -85.6512, 30.1588, "On call at HLZ 1"),
]

# search divisions: AO split 3 x 2, (name, status, team)
DIVISIONS = [("DIV A", "In progress", "USAR TF 2"), ("DIV B", "Searched", "USAR TF 1"), ("DIV C", "Not started", ""),
             ("DIV D", "Searched", "USAR TF 2"), ("DIV E", "In progress", "USAR TF 1"), ("DIV F", "Not started", "")]


def fetch_osm():
    """Real context from OpenStreetMap, once: points of interest and water edges."""
    s, w, n, e = BBOX
    q = (f"[out:json][timeout:120];("
         f'nwr["amenity"~"^(police|school)$"]({s},{w},{n},{e});nwr["power"="substation"]({s},{w},{n},{e});'
         f'nwr["aeroway"="helipad"]({s},{w},{n},{e});way["natural"="coastline"]({s},{w},{n},{e});'
         f'nwr["natural"="water"]["name"~"Bayou"]({s},{w},{n},{e}););out geom tags;')
    r = requests.post(OVERPASS, data={"data": q}, headers={"User-Agent": "ADIS-hackathon-demo/1.0"}, timeout=180)
    r.raise_for_status()
    json.dump(r.json(), open(OSM, "w"))


def osm_layers():
    els = json.load(open(OSM))["elements"]
    pois, water = [], []
    for el in els:
        t = el.get("tags", {})
        kind = {"police": "Police", "school": "School"}.get(t.get("amenity")) or \
               ("Power substation" if t.get("power") == "substation" else None) or \
               ("Helipad" if t.get("aeroway") == "helipad" else None)
        if kind:
            if "lat" in el:
                c = el
            else:  # way / relation: centre of its bounds
                b = el["bounds"]
                c = {"lat": (b["minlat"] + b["maxlat"]) / 2, "lon": (b["minlon"] + b["maxlon"]) / 2}
            pois.append({"kind": kind, "name": t.get("name", ""), "source": "OpenStreetMap",
                         "geometry": Point(c["lon"], c["lat"])})
        elif el["type"] == "way" and el.get("geometry"):
            water.append(LineString([(p["lon"], p["lat"]) for p in el["geometry"]]))
        elif el["type"] == "relation":
            for m in el.get("members", []):
                if m.get("geometry"):
                    water.append(LineString([(p["lon"], p["lat"]) for p in m["geometry"]]))
    pois = gpd.GeoDataFrame(pois, crs=4326).to_crs(UTM)
    pois = pois[~((pois["kind"] == "School") & pois.geometry.duplicated())]
    return pois, gpd.GeoSeries(water, crs=4326).to_crs(UTM)


def street_graph(links):
    g = nx.Graph()
    for i, r in links.iterrows():
        a, b = r.geometry.coords[0], r.geometry.coords[-1]
        g.add_edge(a, b, idx=i, length=r.geometry.length, name=r["name"])
    return g


def nearest_node(g, pt):
    return min(g.nodes, key=lambda n: (n[0] - pt.x) ** 2 + (n[1] - pt.y) ** 2)


def to_utm(lon, lat):
    return gpd.GeoSeries([Point(lon, lat)], crs=4326).to_crs(UTM).iloc[0]


def routes(links, g):
    rows = []
    for rid, kind, road, names, *waypoints in ROUTES:
        w = lambda u, v, d: d["length"] * (1 if d["name"] in names else 25)  # stay on the named street
        stops = []
        for wp in waypoints:
            if isinstance(wp, str):  # traverse this segment, entering at the end nearer the previous stop
                geom = links.loc[links["seg_id"] == wp].geometry.iloc[0]
                ends = [geom.coords[0], geom.coords[-1]]
                if stops:
                    ends.sort(key=lambda n: Point(n).distance(Point(stops[-1])))
                stops += ends
            else:
                stops.append(nearest_node(g, to_utm(*wp)))
        path = [stops[0]]
        for a, b in zip(stops, stops[1:]):
            path += nx.shortest_path(g, a, b, weight=w)[1:]
        for u, v in zip(path, path[1:]):
            seg = links.loc[g[u][v]["idx"]]
            rows.append({"route_id": rid, "kind": kind, "road": road, "street": seg["name"], "seg_id": seg["seg_id"],
                         "label": f"{rid} · {road}", "scenario": SIM, "geometry": seg.geometry})
    return gpd.GeoDataFrame(rows, crs=UTM)


def points(rows, cols):
    d = pd.DataFrame(rows, columns=cols)
    d["scenario"], d["as_of"] = SIM, AS_OF
    return gpd.GeoDataFrame(d.drop(columns=["lon", "lat"]), geometry=[to_utm(x, y) for x, y in zip(d.lon, d.lat)],
                            crs=UTM)


def main():
    if not os.path.exists(OSM):
        fetch_osm()
    links = gpd.read_file(f"{NET}/links.geojson").to_crs(UTM)
    pois, water = osm_layers()
    g = street_graph(links)

    ao = Polygon(box(*links.total_bounds).buffer(120, join_style=2).exterior)
    ao_gdf = gpd.GeoDataFrame([{"name": "AO · Panama City (exercise)", "scenario": SIM, "geometry": ao}], crs=UTM)

    x0, y0, x1, y1 = ao.bounds
    cells = [box(x0 + (x1 - x0) * c / 3, y0 + (y1 - y0) * r / 2, x0 + (x1 - x0) * (c + 1) / 3,
                 y0 + (y1 - y0) * (r + 1) / 2) for r in (1, 0) for c in range(3)]  # A-C north, D-F south
    divisions = gpd.GeoDataFrame([{"division": d, "status": s, "team": t, "label": f"{d} · {s.upper()}",
                                   "scenario": SIM, "as_of": AS_OF, "geometry": c}
                                  for (d, s, t), c in zip(DIVISIONS, cells)], crs=UTM)

    # flooding: streets within 250 m of the bay and bayous, as storm surge would leave it
    shore = unary_union(water.geometry).buffer(250)
    wet = links[links.intersects(shore)].geometry.buffer(55)
    flood = unary_union(wet).buffer(25).buffer(-25).simplify(8)
    flood = [p for p in getattr(flood, "geoms", [flood]) if p.area > 60_000]
    flooding = gpd.GeoDataFrame([{"name": "Flooding reported", "detail": "Storm surge, roads impassable to cars",
                                  "scenario": SIM, "as_of": AS_OF, "geometry": p} for p in flood], crs=UTM)

    east = box(-85.6500, 30.1440, -85.6150, 30.1830)
    outage = gpd.GeoDataFrame([{"name": "Power outage", "detail": "≈ 62 % of customers out",
                                "scenario": SIM, "as_of": AS_OF,
                                "geometry": gpd.GeoSeries([east], crs=4326).to_crs(UTM).iloc[0].intersection(ao)}],
                              crs=UTM)

    rts = routes(links, g)
    facilities = points(FACILITIES, ["kind", "name", "lon", "lat", "status"])
    tcps = []  # traffic control points where each MSR enters the AO
    for rid in ("MSR 1", "MSR 2"):
        segs = rts[rts.route_id == rid].geometry  # in path order
        for seg, at in ((segs.iloc[0], 0.0), (segs.iloc[-1], 1.0)):
            tcps.append({"kind": "Traffic control point", "name": f"TCP · {rid}", "status": "Manned · LE",
                         "scenario": SIM, "as_of": AS_OF,
                         "geometry": seg.interpolate(at, normalized=True)})
    facilities = pd.concat([facilities, gpd.GeoDataFrame(tcps, crs=UTM)], ignore_index=True)
    units = points(UNITS, ["unit_type", "designation", "lon", "lat", "tasking"])

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    for name, layer in [("area_of_operations", ao_gdf), ("search_divisions", divisions), ("flooding", flooding),
                        ("power_outage", outage), ("routes", rts), ("incident_facilities", facilities),
                        ("units", units), ("osm_infrastructure", pois)]:
        layer.to_file(OUT, layer=name)  # replaced in place: QGIS can keep the file open
        print(f"{name}: {len(layer)}")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
