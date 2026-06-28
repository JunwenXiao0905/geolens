# GeoLens

Standalone **AI WebGIS Agent** — an intelligent map interface where you chat in natural
language and the agent executes structured map actions on a Cesium 3D globe (load
GeoJSON layers, search POIs via 高德/Amap, plan routes, recognize buildings / segment
water from imagery, and more).

Extracted from the `x-dimension` showcase to run as a self-contained, local-first app on
machines with enough memory for the optional heavy vision models.

## Stack

- **web/** — React + Vite + TypeScript + Zod + Tailwind v4 + Cesium (+ zustand, lucide-react, react-markdown)
- **agent/** — Python + Pydantic + FastAPI + LangGraph (self-built LangGraph API on `/threads/*`)

## Architecture (two containers, one origin)

```
browser ──> nginx (web, :8080)
              ├── static SPA        (web/dist)
              ├── static geojson    (web/public/data/ai-webgis-agent)
              └── /api/*  reverse-proxy ──> FastAPI (agent, :8000)
                       /api/langgraph/<rest>  -> /threads/<rest>
                       /api/runtime/<rest>    -> /<rest>
                       /api/ai-webgis-health  -> /system/health
```

Same-origin in prod → no CORS. In dev, `web/vite.config.ts` `server.proxy` mirrors the
same rewrites to `localhost:2024`.

## Quick start (local dev)

Two terminals:

```bash
# 1) agent
cd agent
cp ../.env.example ../.env          # fill DEEPSEEK_API_KEY, GAODE, tokens
uv run uvicorn ai_webgis_agent.main:app --host 0.0.0.0 --port 2024

# 2) web
cd web
pnpm install
pnpm dev                            # http://localhost:5173
```

Smoke check: `curl http://localhost:5173/api/ai-webgis-health` → 200.

## Docker (prod-like)

```bash
cp .env.example .env                # fill values
docker compose up --build           # http://localhost:8080
```

## Environment

See [`.env.example`](./.env.example). Highlights:

- **agent**: `DEEPSEEK_API_KEY`, `GAODE` (高德), `AI_WEBGIS_FRONTEND_ORIGINS`,
  `AI_WEBGIS_BACKEND_ROOT` (data-dir root; defaults to Docker `/app` or local `agent/`),
  plus SAM/Moondream/GeoAI model config.
- **web** (build-time `VITE_*`): `VITE_CESIUM_ION_TOKEN`, `VITE_TIANDITU_TOKEN`,
  `VITE_API_BASE_URL` (empty = same-origin).

## Heavy vision models (optional, local-only)

Building recognition (WHU via geoai), water segmentation (SAM ViT-B), and local Moondream
run in isolated venvs via a subprocess boundary. They need a machine with enough RAM
(peak inference ~1 GB) — **not** required for the default cloud-light path
(`AI_WEBGIS_MOONDREAM_LOCAL=0`, DeepSeek + Amap + moondream cloud).

```bash
cd agent
bash scripts/setup-model-venvs.sh           # builds .venvs/{geoai,sam,moondream}
# SAM weights: download sam_vit_b_01ec64.pth into agent/data/models/sam/
```

See [`agent/README.md`](./agent/README.md) for the backend runbook (local dev, proxy
behavior, health check). The SSE protocol / thread-id / interrupt details currently
live inline in `agent/ai_webgis_agent/modules/langgraph_api/router.py`.

## Project layout

```
geolens/
├── web/          # Vite SPA (src/components/ai-webgis-agent, src/lib/ai-webgis-agent)
└── agent/        # FastAPI + LangGraph (ai_webgis_agent/)
```

## Notes

- The MapAction contract is defined once in Zod (`web/src/lib/ai-webgis-agent/schemas.ts`),
  mirroring the backend Pydantic schemas (`agent/ai_webgis_agent/schemas/action.py`); types
  are derived via `z.infer`.
- Cesium is wired through `vite-plugin-cesium` (serves `/cesium` assets, sets `CESIUM_BASE_URL`).
