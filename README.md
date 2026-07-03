# GeoLens

**A Multi-Agent System for Conversational Geospatial Analysis**

**[English](./README.md)** | [中文](./README.zh-CN.md)

Standalone **AI WebGIS Agent** — an intelligent map interface where you chat in natural
language and the agent executes structured map actions on a Cesium 3D globe (load
GeoJSON layers, search POIs via 高德/Amap, plan routes, recognize buildings / segment
water from imagery, and more).

> 📐 Architecture decisions & design notes: see [docs/design.md](./docs/design.md).

## Demo

Screenshots of the current demo (images under [`docs/`](./docs/)).

![GeoLens overview](docs/简介.png)
> Overall interface — natural-language chat on the left, Cesium 3D globe on the right.

| POI search (Amap) | Building recognition | Water segmentation | View description (VLM) |
|:---:|:---:|:---:|:---:|
| ![POI search](docs/POI搜索.png) | ![building recognition](docs/建筑物识别.png) | ![water segmentation](docs/水体识别.png) | ![view description](docs/自然语言描述.png) |

## Stack

- **web/** — React + Vite + TypeScript + Zod + Tailwind v4 + Cesium (+ zustand, lucide-react, react-markdown)
- **backend/** — Python + Pydantic + FastAPI + LangGraph (self-built LangGraph API on `/threads/*`)

## Architecture (two containers, one origin)

Prod is a **single-origin, two-container** setup: nginx serves only the SPA; every API call and all map data are reverse-proxied to FastAPI, so the browser stays same-origin (no CORS).

```
browser ──> nginx (:8080)
              ├── SPA static assets               web/dist
              └── reverse-proxy ───────────────> FastAPI (:8000)
                    /api/langgraph/*       ->  /threads/*        self-built LangGraph API
                    /api/runtime/*         ->  /<rest>           runtime API
                    /api/ai-webgis-health  ->  /system/health    health check
                    /data/ai-webgis-agent/*                   static / generated / uploaded GeoJSON
```

All map data (preset + recognition/POI generated + user-uploaded) is served by **FastAPI as the single source** under `/data/ai-webgis-agent/*`; `web/public` holds no data copy, avoiding duplication drift.

In dev, `web/vite.config.ts` `server.proxy` mirrors the same rewrites (`/api/*` and `/data/*` both proxied to the backend; default `localhost:2024`, override with `VITE_AGENT_TARGET`).

## Agent orchestration

The backend is a LangGraph multi-agent graph — essentially the popular **Planner–Executor–Reflector** loop, plus an **InteractionAgent** as the user-facing boundary (intent understanding + clarification + final wording):

```
user message
   ▼
InteractionAgent ── understand intent / clarify (card or ask) / final wording
   │  executable_task
   ▼
Manager ── plan + dispatch + converge results (planner & orchestrator)
   │  routes by task_type
   ├──────────────┬──────────────┐
   ▼              ▼              ▼
AmapAgent     CoderAgent     done → Executor
Amap POI/route data load / target recognition
   │              │
   ▼              ▼
Reviewer ── review output: REVISION (rework, max 2 retries) / CONTINUE
   │
   ▼  CONTINUE
Manager converges → Executor (structured result → map action + SSE push)
   ▼
InteractionAgent (final user reply) → END
```

- **InteractionAgent** — user boundary. Classifies intent (executable task / data-inventory question / needs clarification / out-of-scope), emits candidate cards or follow-up questions to clarify, and owns the final user-facing wording after execution. Free-text intent is decided by a single LLM pass; control flow (cancel / confirm / revise / card click) is deterministic.
- **Manager** — planning & dispatch. Breaks the understood need into subtasks, routes each to the right subagent by `task_type`, and converges Reviewer-approved results; hands off to Executor once all subtasks are done.
- **Subagents** (AmapAgent / CoderAgent) — domain executors. AmapAgent calls Amap (POI search / geocode / route); CoderAgent handles data loading and target recognition dispatch (building extraction / water segmentation / view description).
- **Reviewer** — the reflector. Reviews subagent output; returns REVISION to send the Manager back to rework (capped at 2 retries to avoid loops), or CONTINUE to accept.
- **Executor** — turns Reviewer-approved structured results into frontend-executable map actions (load layer / POI / route / recognition output) and pushes them to the browser via SSE.

> Single data contract: the map action is aligned between frontend Zod and backend Pydantic; the Executor only passes it through and materializes — the Cesium executor consumes the same schema.

## Highlight: CoderAgent — a code-generating executor

CoderAgent goes beyond calling pre-built tools: for GIS needs that aren't pre-coded, it **writes Python on the fly, executes it in a sandbox, and self-repairs on error**:

1. **Generate** — the LLM emits code changes in aider editblock format (`<<<<<< file ------- old ======= new >>>>>>`).
2. **Apply** — `apply_edit` writes the change into a trusted directory (`trusted_write_roots` sandbox).
3. **Execute** — `execute_python_script` runs it in a subprocess (command allowlist + timeout).
4. **Self-repair** — on error, loop back to step 1 and regenerate, until it passes Reviewer.

This makes the capability boundary **extensible** — custom buffers, projection transforms, overlay stats, etc. don't each need a pre-built tool; the agent writes the code. High-frequency known tasks (e.g. buffer analysis, target recognition) have materialized fast-paths so they aren't regenerated every time.

## The map as a shared interface — bidirectional state awareness

The map is both the agent's **output canvas** and its **input context**:

- **agent → map**: results flow through the Executor into map actions (load layer / POI / route / recognition output), pushed via SSE and rendered live by Cesium.
- **map → agent**: the frontend sends the current viewport (bounds, selected region) with each message; say "extract buildings in this view" or "describe this area" and the agent crops the imagery to what you're looking at and runs recognition on it.

You pick a view or draw a region on the map, and the agent acts on it; its output lands back on the same map. The map is a shared workspace between you and the agent, not just a screen for results.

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
