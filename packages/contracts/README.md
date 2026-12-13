# Shared manuscript contract

`manuscript-v1.schema.json` is the JSON Schema 2020-12 contract generated from the API's Pydantic `BookManifest` model. Web, Android, iOS, and format renderers consume this contract rather than defining their own manuscript shapes.

Regenerate it after changing the canonical model:

```powershell
$env:PYTHONPATH = "apps/api/src"
python apps/api/scripts/export_manuscript_schema.py
```

The API exposes the same schema at `GET /api/v1/manuscripts/schema`; the example in `examples/manuscript-v1.json` is validated by the API contract tests.

Schema version 1.0.0 uses stable UUID node identities and a flat, ordered node collection with parent references. Revisions are append-only snapshots with per-node sequence numbers and content hashes. Breaking changes require a new schema version and an explicit import migration; render-specific page geometry and typography do not belong in this semantic contract.
