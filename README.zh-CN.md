# GeoLens

**面向对话式地理空间分析的多智能体系统**

[English](./README.md) | **[中文](./README.zh-CN.md)**

**GeoLens**—— 一个智能地图交互应用：你用自然语言对话，Agent
在 Cesium 3D 地球上执行地图操作（加载 GeoJSON 图层、经高德/Amap 搜索 POI、
规划路线、从影像中识别建筑 / 分割水体等）。

> 📐 架构决策与踩坑细节详见 [设计文档](./docs/design.md)。

## 演示效果

![GeoLens 总览](docs/简介.png)
| POI 搜索（高德） | 建筑识别 | 水体分割 | 视角描述（VLM） |
|:---:|:---:|:---:|:---:|
| ![POI 搜索](docs/POI搜索.png) | ![建筑识别](docs/建筑物识别.png) | ![水体分割](docs/水体识别.png) | ![视角描述](docs/自然语言描述.png) |

## 技术栈

- **web/** —— React + Vite + TypeScript + Zod + Tailwind v4 + Cesium（+ zustand、lucide-react、react-markdown）
- **backend/** —— Python + Pydantic + FastAPI + LangGraph

## 架构（两个容器，同源）

生产部署为**单源双容器**：nginx 只吐 SPA，所有 API 与地图数据都反代到 FastAPI，浏览器全程同源、无 CORS。

```
browser ──> nginx (:8080)
              ├── SPA 静态资源                 web/dist
              └── 反向代理 ──────────────────> FastAPI (:8000)
                    /api/langgraph/*       ->  /threads/*         自建 LangGraph 对话 API
                    /api/runtime/*         ->  /<rest>            运行时 API
                    /api/ai-webgis-health  ->  /system/health     健康检查
                    /data/ai-webgis-agent/*                     静态 / 生成 / 上传 GeoJSON
```

所有地图数据（预置 + 识别 / POI 生成 + 用户上传）由 **FastAPI 单一来源**提供，挂在 `/data/ai-webgis-agent/*`。

开发态由 `web/vite.config.ts` 的 `server.proxy` 复刻同样的 rewrite（`/api/*` 与 `/data/*` 都代理到后端，默认 `localhost:2024`，用 `VITE_AGENT_TARGET` 覆盖）。

## 智能体编排

后端是一个 LangGraph 多智能体图，本质即流行的 **Planner–Executor–Reflector** 循环，再加一个面向用户的 **InteractionAgent** 作为边界（意图理解 + 澄清 + 最终措辞）：

```
用户消息
   ▼
InteractionAgent ── 理解意图 / 澄清（卡片或追问） / 最终措辞
   │  executable_task
   ▼
Manager ── 规划 + 调度 + 结果收敛（planner & orchestrator）
   │  按 task_type 路由
   ├──────────────┬──────────────┐
   ▼              ▼              ▼
AmapAgent     CoderAgent     完成 → Executor
高德 POI/路线   数据加载/目标识别
   │              │
   ▼              ▼
Reviewer ── 审阅产物：REVISION 返工（最多 2 次）/ CONTINUE 放行
   │
   ▼  CONTINUE
Manager 收敛 → Executor（结构化结果 → 地图 action + SSE 推送）
   ▼
InteractionAgent（最终用户回复）→ END
```

- **InteractionAgent**：用户边界。判定意图（可执行任务 / 数据清单提问 / 需澄清 / 超范围），澄清时发候选卡片或追问，执行完成后负责最终面向用户的措辞。自由文本意图由 LLM 单一判定，控制流（取消 / 确认 / 修订 / 卡片点击）确定性处理。
- **Manager**：规划与调度。把已理解需求拆成子任务，按 `task_type` 路由到对应 subagent；收集 Reviewer 通过的结果做收敛，全部完成后交 Executor。
- **Subagent**（AmapAgent / CoderAgent）：领域执行者。AmapAgent 走高德（POI 搜索 / 地理编码 / 路线规划）；CoderAgent 负责数据加载与目标识别（建筑提取 / 水体分割 / 视角描述）的派发。
- **Reviewer**：Reflector。审阅 subagent 产物，不合格返回 REVISION 让 Manager 返工（上限 2 次防死循环），合格 CONTINUE。
- **Executor**：把通过审阅的结构化结果落成前端可执行的 map actions（加载图层 / POI / 路线 / 识别产物），并经 SSE 推给浏览器。

> 单一数据契约：map action 由前端 Zod 与后端 Pydantic 共同对齐，Executor 只做透传与 materialize，前端 Cesium 执行器消费同一份 schema。

## CoderAgent —— 会写代码的执行 agent

CoderAgent 不止调用预制工具——遇到没预制过的 GIS 需求时，它能**当场写 Python、沙箱执行、报错自修复**：

1. **生成**：LLM 按 aider editblock 格式产出代码改动（`<<<<<< file ------- old ======= new >>>>>>`）。
2. **落盘**：`apply_edit` 把改动写入可信目录（`trusted_write_roots` 沙箱）。
3. **执行**：`execute_python_script` 在子进程里运行（命令白名单 + 超时）。
4. **自修复**：执行报错则回到第 1 步重新生成，直到通过 Reviewer 审阅。

这让能力边界**可扩展**——自定义缓冲、投影转换、叠加统计等不必逐一预制，agent 自己写代码实现。对已知高频任务（如缓冲分析、目标识别）另有 materialized 快路径，免去每次重新生成。

## 地图即界面 —— 双向状态感知

地图既是 agent 的**输出画布**，也是它的**输入上下文**：

- **agent → 地图**：执行结果经 Executor 落成 map action（加载图层 / POI / 路线 / 识别产物），SSE 推送，Cesium 实时渲染。
- **地图 → agent**：前端把当前视角（视口 bounds、选中区域）随消息带给后端；你说"识别当前视角的建筑"或"描述这片区域"，agent 就在你正看的范围内裁剪影像、跑识别。

人在地图上选一个视角、画一片区域，agent 据此行动；agent 的产出又回到同一张地图。地图是人与 agent 共享的工作台，而不只是展示结果的屏幕。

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
