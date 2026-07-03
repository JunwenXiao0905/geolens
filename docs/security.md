# CoderAgent 代码执行沙箱升级方案

> 配套 [design.md](./design.md)（当前架构）与 [README](../README.zh-CN.md)。
> 本文是 CoderAgent 代码执行隔离的**升级方案与落地计划**；当前实现见 design.md「难点 2」，行业调研结论见个人知识库 `Agent隔离.md`。
> 威胁模型：**单用户、自有服务器、LLM 自生成的非敌对 GIS 代码**（非多租户公网）。

> **进展（2026-07-04）：P1 已落地（Dev-first）** — 新增 `backend/docker/coder/Dockerfile`（python:3.11-slim + libexpat1 + 完整 CPU GIS 栈 + 非 root uid 1001）与 `agents/coder/runner.py`（加固 `docker run`：network=none / read-only 根 / cap-drop ALL / 非 root / 资源限额 / **env 白名单**），docker 或镜像不可用时自动降级到 env-白名单 subprocess（顺带修掉旧路径的密钥泄露）。已验证：镜像 GIS 栈齐；runner 容器执行 + cwd 契约（`output/` 相对路径）保持；沙箱三道守住（env 隔离 `DEEPSEEK_API_KEY=None`、写 `/etc` 被 read-only 根挡、连网被 `--network none` 挡）。**仍待**：P1.5（prod Linux + gVisor）、prod agent-in-container（docker socket + 命名卷共享 coder-workspaces）。

## 背景与定位

当前 CoderAgent 用 `subprocess + trusted_write_roots 路径白名单 + 命令白名单 + 超时`——纯应用层，处于隔离谱系最弱端。核心洞：子进程派生后失去可见性（间接调用可绕过白名单）、**网络完全敞开**、配置文件可写（投毒可持久化）、凭据可读。

调研结论：**纯应用层不够，必须 OS 层强制**。而 **Docker 容器本身就是 OS 级隔离（namespace + seccomp + cgroups）的打包封装**——选 Docker 不是跳过 OS 级，而是用最方便、跨平台的形式采用它。对本项目（dev Windows / prod Linux、单用户、CPU 代码），加固 Docker 是 ROI 最优解；microVM 仅在多租户/公网时才需要。

## 目标架构

```
LLM 生成代码(aider editblock)
   ▼
apply_edit 写脚本到 host 工作目录              ← 不变
   ▼
【执行：subprocess → 加固 docker run】          ← 只换这一步
   ▼
捕获 stdout / stderr / exit                    ← 不变
   ▼
stderr 回灌 → 自修复 / 通过 → Reviewer          ← 不变
```

三条原则：
- **镜像 = 稳定运行时**（GIS CPU 栈装死、版本钉死 → 可复现，顺带补"工业级可复现"要求）
- **挂载 = 变化工作区**（生成的脚本 + 数据，bind mount，不拷进镜像）
- **每次执行一个 `--rm` 新容器**（per-exec 模式，最强隔离、无状态漂移）

## 1. 镜像 `geolens-coder:cpu`

```dockerfile
# geolens-coder:cpu-v1 —— CoderAgent 代码执行运行时
FROM ghcr.io/osgeo/gdal:ubuntu-small-3.8          # GDAL 装好，免去自编 gdal-dev 的痛

RUN pip install --no-cache-dir \
    "rasterio==1.4.*" "shapely==2.*" geopandas pyproj pydantic numpy

RUN useradd -m -u 1000 coder
USER 1000                  # 非 root
WORKDIR /work
# 不带固定 CMD，启动命令由 docker run 传入
```

- **不含 torch**：GPU 识别（SAM / geoai）走 target_recognition 的独立子进程路径，不经 CoderAgent 代码执行。
- **GDAL 是主要摩擦**：用 GDAL 官方基础镜像最省事；若需精简可改 `python:slim + apt gdal-dev + 编译 rasterio`。
- **版本 tag + CI build**：和 backend 镜像一起在 CI 出，`geolens-coder:cpu-v1` 钉版本。
- **不装 geolens**：已确认生成的脚本不 `import geolens.*`——geolens 是 agent 编排层、不提供 GIS 服务，脚本只用 shapely/rasterio 等库 + 文件 I/O，自包含。镜像最干净。

## 2. 加固执行命令

```bash
docker run --rm \
  --network none \                              # ① 默认断网（第一攻击面）
  --cap-drop ALL --security-opt no-new-privileges \   # ② 丢所有能力 + 禁提权
  --read-only --tmpfs /tmp:rw,size=64m \        # ③ 只读根 + tmpfs 写区
  --user 1000:1000 \                            # ④ 非 root
  --memory 1g --cpus 1 --pids-limit 64 \        # ⑤ 资源限额（防 fork 炸弹/耗尽）
  --security-opt seccomp=geolens-seccomp.json \ # ⑥ syscall 过滤（可选，收紧）
  -v "$WORKDIR:/work:rw" \                      # ⑦ 工作目录读写（脚本在这）
  -v "$DATA_DIR:/data:ro" \                     # ⑧ 预置数据只读
  geolens-coder:cpu-v1 \
  python /work/agent_script.py                  # 容器启动命令 = 跑脚本
```

对应 NVIDIA Red Team 三项强制：
- ① `--network none`（或 egress 代理）→ **限制网络出口**
- ③⑦⑧ 只挂工作目录与只读数据、根只读 → **工作区外不可写**
- 容器根本看不见 `~/.ssh`、`.env`、`.claude/` 等 → **agent 配置文件与凭据天然不可读/不可写**（不挂即隔离）

## 3. 后端改造点

只动 `execute_python_script`（`backend/geolens/agents/coder/agent.py`），把内部那条 `subprocess.run(["python", script])` 换成：

```python
result = subprocess.run([
    "docker", "run", "--rm",
    "--network", "none",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
    "--read-only", "--tmpfs", "/tmp:rw,size=64m",
    "--user", "1000:1000",
    "--memory", "1g", "--cpus", "1", "--pids-limit", "64",
    "-v", f"{workdir}:/work:rw",
    "-v", f"{data_dir}:/data:ro",
    "geolens-coder:cpu-v1",
    "python", "/work/agent_script.py",
], capture_output=True, text=True, timeout=settings.ai_webgis_coder_timeout_seconds)
# result.stdout / result.stderr / result.returncode —— 后续自修复/Reviewer 逻辑完全不动
```

- **超时**：外层 `subprocess.run(timeout=...)` 超时抛 `TimeoutExpired`，捕获后 `docker kill` 容器，并入现有 guardrails `run_with_timeout` 的 `GuardrailFailure`。
- **guardrails 不变**：`tool_calls` 计数、`max_tool_calls` 等照常；docker 调用本身计一次 tool call。
- **不变**：generate（aider editblock）/ apply_edit（trusted_write_roots）/ 自修复循环 / Reviewer。
- **`trusted_write_roots` 的角色**：从"应用层路径白名单"退化为"挂载边界"——决定哪些 host 目录可见，真正的写入限制交给容器的 read-only + 挂载策略。

## 4. 数据流

- **脚本读**：`/data/*`（预置 GeoJSON，只读）、`/work/*`（本次生成的，读写）。
- **脚本写结果**：写 `/work/xxx.geojson` → 落到 host 工作目录 → Executor 直接读 → SSE 推送。
- **回传 agent**：stdout（脚本 print 的摘要 / 数值）+ 退出码 + 落盘文件路径。和现在一致。

## 5. 执行模式：per-exec

- **选定**：`docker run --rm`，每次执行一个新容器，跑完即销毁。
- **取舍**：vs「常驻容器 + `docker exec`」（延迟更低，但运行间隔离弱、需自己 reset 状态、文件残留）。CoderAgent 非高频跑代码，per-exec 的 ~0.5–2s 冷启动可接受。
- **未来**：若延迟成瓶颈，再考虑 warm pool（预热几个容器待命），仍保持 per-exec 隔离语义。

## 6. 分阶段计划

| 阶段 | 内容 | 依赖 | 何时做 |
|---|---|---|---|
| **P0 应用层** | subprocess 前清空含密 env、强制走 allowlist 代理、`.env`/settings 设只读、凭据不可读 | 无（不依赖 Docker） | 立即可做，缩小攻击面 |
| **P1 Docker 加固（主菜）** | 建 `geolens-coder:cpu` 镜像 + `execute_python_script` 换 `docker run` + §2 加固 flags | Docker（dev 用 Desktop、prod 用 compose） | 主要工作 |
| **P1.5 gVisor（prod 可选）** | Linux prod 上 `--runtime=runsc`，近 VM 隔离、堵共享内核 LPE | Linux + runsc 装好 | 想要更强隔离时 |
| **P2 microVM（仅多租户/公网）** | Firecracker / Kata 或接 E2B | 仅当开放成多租户服务 | 远期 |

## 7. 待决策

1. **~~生成的脚本是否 `import geolens`？~~ 已确认：不需要。** geolens 是 agent 编排层、不提供 GIS 服务；生成的脚本只用 shapely/rasterio 等库 + 文件 I/O，自包含。镜像不带 geolens，最干净。
2. **网络策略**：`--network none`（断网）对 GIS 数据处理够用；若脚本需联网（拉底图 / 在线服务）则改走 egress 白名单代理。倾向默认断网、按需放开。
3. **Windows 开发机**：Docker Desktop 跑 Linux 容器即可（CPU，不需 GPU 直通，绕开 Desktop 不支持 GPU 的大坑）。

## 8. 已知风险与缓解

- **镜像体积 1–2GB**：分层缓存 + CI build，接受。
- **冷启动延迟 ~0.5–2s**：per-exec 可接受；瓶颈出现再 warm pool。
- **共享内核（Linux）**：P1.5 上 gVisor 缓解；microVM 留给多租户。
- **GDAL 兼容**：用 GDAL 官方基础镜像规避自编译；若脚本用冷门 GDAL 绑定需验证。

## 参考

- 调研全文（隔离谱系 / 各 agent 实况 / CVE / 来源）：个人知识库 `Areas/Harness Engineering/Agent隔离.md`
- 关键来源：[NVIDIA Red Team](https://developer.nvidia.com/blog/practical-security-guidance-for-sandboxing-agentic-workflows-and-managing-execution-risk/) · [Claude Code Sandboxing](https://code.claude.com/docs/en/sandboxing) · [Ptacek / fly.io](https://fly.io/blog/sandboxing-and-workload-isolation/) · [Cymulate CBSE](https://cymulate.com/blog/the-race-to-ship-ai-tools-left-security-behind-part-1-sandbox-escape/) · [Lasso](https://www.lasso.security/blog/sandboxed-ai-agents-attack-surface)
