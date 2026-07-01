# GeoLens

**[English](./README.md)** | [中文](./README.zh-CN.md)

Standalone **AI WebGIS Agent** — an intelligent map interface where you chat in natural
language and the agent executes structured map actions on a Cesium 3D globe (load
GeoJSON layers, search POIs via 高德/Amap, plan routes, recognize buildings / segment
water from imagery, and more).

## Demo

Screenshots of the current demo. Drop images under [`docs/images/`](./docs/images/) and
they will render below.

![GeoLens overview](docs/images/demo-overview.png)
> Overall interface — natural-language chat on the left, Cesium 3D globe on the right.

| Data loading (selection card) | POI search (Amap) | Target recognition (water / buildings) |
|:---:|:---:|:---:|
| ![data card](docs/images/demo-data-card.png) | ![poi search](docs/images/demo-poi-search.png) | ![target recognition](docs/images/demo-target-recognition.png) |

## Stack

- **web/** — React + Vite + TypeScript + Zod + Tailwind v4 + Cesium (+ zustand, lucide-react, react-markdown)
- **backend/** — Python + Pydantic + FastAPI + LangGraph (self-built LangGraph API on `/threads/*`)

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
same rewrites (default target `localhost:2024`; override with `VITE_AGENT_TARGET`).

## Quick start (local dev)

Two terminals:

```bash
# 1) backend
cd backend
uv sync                                    # create .venv + install deps (uv lockfile)
uv run uvicorn geolens.main:app --host 0.0.0.0 --port 2024

# 2) web
cd web
pnpm install
pnpm dev                                   # http://localhost:5173
```

> If you run the backend on a port other than 2024 (e.g. 8000), tell the dev server:
> `VITE_AGENT_TARGET=http://127.0.0.1:8000 pnpm dev`.

Smoke check: `curl http://localhost:5173/api/ai-webgis-health` → `{"status":"ok",...}`.

## Docker (prod-like)

```bash
cp .env.example .env                       # fill values
docker compose up --build                  # http://localhost:8080
```

## Environment

See [`.env.example`](./.env.example). Highlights:

- **backend**: `DEEPSEEK_API_KEY`, `GAODE` (高德), `AI_WEBGIS_FRONTEND_ORIGINS`,
  `AI_WEBGIS_BACKEND_ROOT` (data-dir root; defaults to Docker `/app` or local `backend/`),
  plus SAM / Moondream / GeoAI model config.
- **web** (build-time `VITE_*`): `VITE_CESIUM_ION_TOKEN`, `VITE_TIANDITU_TOKEN`,
  `VITE_API_BASE_URL` (empty = same-origin).

## Heavy vision models (optional, local-only)

Building extraction (WHU via `geoai-py`) and water segmentation (SAM ViT-B) run in an
isolated GPU venv behind a subprocess boundary; Moondream VLM is **cloud-only** by default
(`AI_WEBGIS_MOONDREAM_LOCAL=0`). These need a machine with enough RAM/VRAM — **not**
required for the default cloud-light path (DeepSeek + Amap + moondream cloud).

```bash
cd backend
bash scripts/setup-runtimes.sh            # builds .venvs/{gpu,vlm} from locked runtimes/
# SAM weights: download sam_vit_b_01ec64.pth into backend/data/models/sam/
```

Each runtime is pinned via a compiled `requirements.lock` (`runtimes/{gpu,vlm}/`) for
reproducibility. See [`backend/README.md`](./backend/README.md) for runtime details.

## Project layout

```
geolens/
├── web/          # Vite SPA (src/components/ai-webgis-agent, src/lib/ai-webgis-agent)
└── backend/      # FastAPI + LangGraph (geolens/)
    ├── runtimes/   # locked model runtimes: gpu (geoai+sam, cu124) / vlm (moondream cloud)
    └── scripts/    # setup-runtimes.sh, recognition/QA scripts
```

## Notes

- The MapAction contract is defined once in Zod (`web/src/lib/ai-webgis-agent/schemas.ts`),
  mirroring the backend Pydantic schemas (`backend/geolens/schemas/action.py`); types are
  derived via `z.infer`.
- Cesium is wired through `vite-plugin-cesium` (serves `/cesium` assets, sets `CESIUM_BASE_URL`).
- The SSE protocol / thread-id / interrupt details live inline in
  `backend/geolens/modules/langgraph_api/router.py`.
