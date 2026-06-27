# GeoLens — Agent Runtime

FastAPI + LangGraph (self-built LangGraph API on `/threads/*`) backend for the
GeoLens AI WebGIS Agent. Part of the `geolens` monorepo (`../web/` is the Vite SPA).

## Run (local dev)

```bash
cd agent
cp ../.env.example ../.env          # fill DEEPSEEK_API_KEY + GAODE (+ optional model keys)
uv run uvicorn ai_webgis_agent.main:app --host 0.0.0.0 --port 2024

# health
curl http://127.0.0.1:2024/system/health
```

The web dev server (`../web/`, `pnpm dev` on :5173) proxies `/api/langgraph/*` →
`localhost:2024/threads/*` plus the other `/api/*` and `/data/.../generated|uploads`
routes (see `../web/vite.config.ts`). In production the nginx container
reverse-proxies the same paths so the browser sees one origin (no CORS).

## Configuration

Runtime keys live in `../.env` (gitignored): `DEEPSEEK_API_KEY`, `GAODE`, and the
optional heavy-model vars (`AI_WEBGIS_SAM_*`, `AI_WEBGIS_MOONDREAM_*`,
`AI_WEBGIS_GEOAI_*`). Cesium / 天地图 tokens are build-time `VITE_*` in the same file.
See `../.env.example`.

Backend root and data dirs resolve through
`ai_webgis_agent/lib/paths.py: backend_root()` (Docker `/app`, local `agent/`).

## Heavy vision models (optional, local-only)

Building recognition (WHU via geoai), water segmentation (SAM ViT-B), and local
moondream run in isolated venvs via a subprocess boundary:

```bash
bash scripts/setup-model-venvs.sh          # builds .venvs/{geoai,sam,moondream}
```

The default deploy is cloud-light (`AI_WEBGIS_MOONDREAM_LOCAL=0`): DeepSeek + 高德 +
moondream cloud — no torch needed. SAM/geoai require a machine with enough RAM
(peak inference ~1 GB).

## Test

```bash
cd agent
uv run --extra test pytest -q
```

## Docs

- `docs/target-recognition-design.md` — target-recognition (SAM / geoai) design.
- `../README.md` — overall architecture + the two-container layout.
