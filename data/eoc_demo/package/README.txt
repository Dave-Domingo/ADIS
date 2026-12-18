ADIS obstacle package
=====================
obstacles.csv      Every obstacle ADIS tracks. lat/lon = a point on the obstacle; footprint_wkt = its outline.
eoc_active.csv     Obstacles on the EOC map (confirmed, or seen often enough to publish).
review_queue.csv   Obstacles waiting for a person. Fill in decision (verify / reject / clear / reopen),
                   reviewer and note; the next ADIS run applies them.
reports.csv        The detections behind each obstacle (evidence).
events.csv         Audit trail: every status change and why.
adis_package.gpkg  The same as map layers for QGIS (other GIS such as ArcGIS should read it, untested). Edit review_queue there instead of the CSV if easier.
*.geojson, shapefile/   Map layers for other tools.
Coordinates: WGS 84 (EPSG:4326).
