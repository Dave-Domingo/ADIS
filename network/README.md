# Network impact

Solver-agnostic inputs (CSV) built on the laptop, solved in SAS Viya (`optNetwork`). Design and outputs:
`docs/stage_contracts.md` §2.2. Run from the project folder with `cv/.venv/Scripts/python.exe`.

```
build_network.py data/network/panama_city --lat 30.16 --lon -85.66 --dist 4000   # OSM roads + facilities
simulate_obstacles.py data/network/panama_city                                   # DEMO ONLY: simulated obstacles
build_demo_obstacles.py data/network/panama_city data/consolidation_test          # DEMO: drone obstacles + simulated
snap_obstacles.py data/network/panama_city <obstacles.csv>                       # any export-schema obstacles
```

Upload `nodes.csv`, `links.csv`, `facilities.csv`, `obstacles_snapped.csv` to CAS `Public` as `KL_NET_NODES`,
`KL_NET_LINKS`, `KL_NET_FACILITIES`, `KL_NET_OBSTACLES` (SAS MCP `upload_data`), then submit
`network_impact.sas` (SAS Studio or MCP `execute_sas_code`). Results: `Public.KL_NET_RESULTS`, `KL_NET_RECOVERY`.
OSM data © OpenStreetMap contributors (ODbL).
