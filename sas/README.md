# SAS Viya steps

Scripts that move ADIS results into the SAS Viya tenant (Phase 6 of `docs/ml_plan.md`). Run from the
project folder with `cv/.venv/Scripts/python.exe`, inside the SAS access window (2 pm – 2 am).
REST scripts read the access token cached by the SAS MCP server; if it is about to expire, run any SAS MCP
call first (the server refreshes it).

| Order | Script | Does |
|---|---|---|
| 1 | `build_model_metrics.py` | Collects test/val metrics + model fingerprints → `data/model_metrics.csv`, `data/model_files.json` |
| 2 | `register_models.py` | Model Manager project + 3 models with properties; uploads the champion ONNX (idempotent) |
| 3 | `set_champion.py` | Adds ONNX I/O variables, flags champion and challenger |
| — | `upload_tiles.py` | Operator laptop: tiles + orthophoto → appended to CAS `Public.KL_TILES` (planned ESP feed, not built), verified byte-identical |
| — | `sync_ledger.py` | Field laptop ↔ SAS: pull `adis_ledger.zip` from My Folder, merge + replay locally, push the merged ledger back; `ADIS process batch` replays the same ledger (one record online and offline). `--restart` after a demo reset (replaces this laptop's history, keeps SAS's) |
| 4 | `build_va_tables.py` | Wide/per-view CSVs for VA → uploaded to CAS `Public` as `KL_*` tables (SAS MCP `upload_data`) |

The VA report "KeyLucent - Model before vs after" was built through the SAS MCP report tools; PNG exports
are in `exports/`.
