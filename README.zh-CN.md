# GeoLens

[English](./README.md) | **[中文](./README.zh-CN.md)**

独立部署的 **AI WebGIS Agent** —— 一个智能地图交互界面：你用自然语言对话，Agent
在 Cesium 3D 地球上执行结构化的地图操作（加载 GeoJSON 图层、经高德/Amap 搜索 POI、
规划路线、从影像中识别建筑 / 分割水体等）。

## 演示效果

当前 demo 的截图。把图片放到 [`docs/images/`](./docs/images/) 下，下方即自动渲染。

![GeoLens 总览](docs/images/demo-overview.png)
> 整体界面 —— 左侧自然语言对话，右侧 Cesium 3D 地球。

| 加载数据（选择卡片） | POI 搜索（高德） | 目标识别（水体 / 建筑） |
|:---:|:---:|:---:|
| ![数据卡片](docs/images/demo-data-card.png) | ![POI 搜索](docs/images/demo-poi-search.png) | ![目标识别](docs/images/demo-target-recognition.png) |

## 技术栈

- **web/** —— React + Vite + TypeScript + Zod + Tailwind v4 + Cesium（+ zustand、lucide-react、react-markdown）
- **backend/** —— Python + Pydantic + FastAPI + LangGraph（自建 LangGraph API，挂在 `/threads/*`）

## 架构（两个容器，同源）

```
browser ──> nginx (web, :8080)
              ├── 静态 SPA          (web/dist)
              ├── 静态 geojson      (web/public/data/ai-webgis-agent)
              └── /api/*  反向代理 ──> FastAPI (agent, :8000)
                       /api/langgraph/<rest>  -> /threads/<rest>
                       /api/runtime/<rest>    -> /<rest>
                       /api/ai-webgis-health  -> /system/health
```

生产同源 → 无 CORS。开发时 `web/vite.config.ts` 的 `server.proxy` 做同样的 rewrite
（默认指向 `localhost:2024`，可用 `VITE_AGENT_TARGET` 覆盖）。

## 本地开发快速开始

两个终端：

```bash
# 1) 后端
cd backend
uv sync                                    # 创建 .venv 并按 uv 锁文件装依赖
uv run uvicorn geolens.main:app --host 0.0.0.0 --port 2024

# 2) 前端
cd web
pnpm install
pnpm dev                                   # http://localhost:5173
```

> 若后端跑在非 2024 端口（如 8000），告诉 dev server：
> `VITE_AGENT_TARGET=http://127.0.0.1:8000 pnpm dev`。

冒烟检查：`curl http://localhost:5173/api/ai-webgis-health` → `{"status":"ok",...}`。

## Docker（类生产）

```bash
cp .env.example .env                       # 填入配置
docker compose up --build                  # http://localhost:8080
```

## 环境变量

见 [`.env.example`](./.env.example)。要点：

- **后端**：`DEEPSEEK_API_KEY`、`GAODE`（高德）、`AI_WEBGIS_FRONTEND_ORIGINS`、
  `AI_WEBGIS_BACKEND_ROOT`（数据目录根；默认 Docker 下为 `/app`、本地为 `backend/`），
  以及 SAM / Moondream / GeoAI 模型配置。
- **前端**（构建期 `VITE_*`）：`VITE_CESIUM_ION_TOKEN`、`VITE_TIANDITU_TOKEN`、
  `VITE_API_BASE_URL`（空 = 同源）。

## 重型视觉模型（可选，仅本地）

建筑提取（WHU，经 `geoai-py`）与水体分割（SAM ViT-B）在隔离的 GPU venv 中以子进程
方式运行；Moondream VLM **默认走云端**（`AI_WEBGIS_MOONDREAM_LOCAL=0`）。这些需要
内存/显存足够的机器 —— **不是**默认 cloud-light 链路（DeepSeek + 高德 + moondream 云端）所必需。

```bash
cd backend
bash scripts/setup-runtimes.sh            # 按 runtimes/ 锁文件构建 .venvs/{gpu,vlm}
# SAM 权重：下载 sam_vit_b_01ec64.pth 放到 backend/data/models/sam/
```

每个 runtime 由编译产出的 `requirements.lock`（`runtimes/{gpu,vlm}/`）固定版本，保证
可复现。详见 [`backend/README.md`](./backend/README.md)。

## 目录结构

```
geolens/
├── web/          # Vite SPA (src/components/ai-webgis-agent, src/lib/ai-webgis-agent)
└── backend/      # FastAPI + LangGraph (geolens/)
    ├── runtimes/   # 锁定的模型 runtime：gpu（geoai+sam，cu124）/ vlm（moondream 云端）
    └── scripts/    # setup-runtimes.sh、识别/QA 脚本
```

## 备注

- MapAction 契约只在 Zod 中定义一次（`web/src/lib/ai-webgis-agent/schemas.ts`），
  与后端 Pydantic schema（`backend/geolens/schemas/action.py`）对齐，类型由 `z.infer` 推导。
- Cesium 经 `vite-plugin-cesium` 接入（服务 `/cesium` 资源，设置 `CESIUM_BASE_URL`）。
- SSE 协议 / thread-id / interrupt 的细节目前内联在
  `backend/geolens/modules/langgraph_api/router.py`。
