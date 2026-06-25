# AI WebGIS Agent Runtime

FastAPI + LangGraph (self-built API) runtime for the x-dimension AI WebGIS Agent demo.

## Run

```bash
# Backend (port 2024)
cd agents/ai-webgis-agent
uv run uvicorn ai_webgis_agent.main:app --host 0.0.0.0 --port 2024

# Health check
curl http://127.0.0.1:2024/system/health

# Frontend (port 3000, from repo root)
pnpm dev
```

Next.js proxies `app/api/langgraph/[[...path]]` → `http://127.0.0.1:2024`.

Requires `DEEPSEEK_API_KEY` and `GAODE` in `.env` (both gitignored).

## Docs

- **`../../CLAUDE.md`** — auto-loaded cross-session entry point (run, status, known issues, key files)
- **`../../docs/ai-webgis-agent/ARCHITECTURE.md`** — authoritative design doc
- **`../../docs/ai-webgis-agent/DECISIONS.md`** — key decisions & why
- **`../../docs/ai-webgis-agent/DEMO-ACCEPTANCE.md`** — demo verification checklist
- **`../../docs/ai-webgis-agent/technical/`** — deeper sub-topics (graph-structure, agents, data)

## Test

```bash
cd agents/ai-webgis-agent
uv run --extra test pytest -q
```
