# AI WebGIS Agent Dockerfile
# Build context is this agent/ directory:  docker build -f agent/Dockerfile agent/
# (or `docker compose build` from the repo root, which sets context: ./agent)

FROM python:3.11-slim AS builder
WORKDIR /app

# 安装 uv
RUN pip install uv

# 复制依赖配置
COPY pyproject.toml uv.lock ./

# 安装依赖
RUN uv sync --frozen --no-dev

# 阶段2：运行
FROM python:3.11-slim AS runner
WORKDIR /app

# 复制虚拟环境
COPY --from=builder /app/.venv /app/.venv

# 复制应用代码
COPY ai_webgis_agent ./ai_webgis_agent

# 静态 demo GeoJSON（StaticDatasetRepository 经 backend_root() 读取）
COPY public/data/ai-webgis-agent/*.geojson ./public/data/ai-webgis-agent/

# Trusted imagery (catalog 生产读 /app/data/imagery/*.tif；tif gitignored 但 build context 有)
COPY data/imagery/*.tif ./data/imagery/

# 创建动态生成目录（generated / uploads；compose 用 volume 覆盖以持久化）
RUN mkdir -p /app/public/data/ai-webgis-agent/uploads /app/public/data/ai-webgis-agent/generated

# Moondream 云端 VLM (NAIP 视角 QA). 独立 venv 与主服务隔离,避免 kestrel/torch 污染服务进程.
# --no-deps moondream 避开 kestrel→torch(云端只走 stdlib+PIL,见 cloud_vl.py).
# 含 rasterio/numpy 供 NAIP preview 渲染(render_naip_roi_preview.py)复用此 venv.
RUN python -m venv /app/.venvs/moondream \
 && /app/.venvs/moondream/bin/pip install --no-cache-dir --upgrade pip \
 && /app/.venvs/moondream/bin/pip install --no-cache-dir rasterio numpy pillow \
 && /app/.venvs/moondream/bin/pip install --no-cache-dir --no-deps moondream

# 创建非 root 用户
RUN addgroup --system --gid 1001 agent && \
    adduser --system --uid 1001 --ingroup agent agentuser

# 设置权限
RUN chown -R agentuser:agent /app

USER agentuser

ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1

EXPOSE 8000

# 启动
CMD ["uvicorn", "ai_webgis_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
