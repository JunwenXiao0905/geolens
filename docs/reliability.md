# GeoLens 可靠性升级方案（Eval + 可观测 + 成本）

> 配套 [design.md](./design.md)（现状）、[security.md](./security.md)（CoderAgent 沙箱）。
> 本文是可靠性三件套的**「及格线」升级方案**——上一个台阶、不追求全尔美。行业调研见个人知识库 `Agent可靠性.md`。
> **PoC 已完成文档级验证（2026-07-03）**，结论与接入配方见下；Step 0 smoke test 为最终 go/no-go 闸门。

## 定位（现状 vs 目标）

当前是 **"事前硬阻断 + 事后审计"**，缺 **"事中可观测 + 持续质量回归 + 真实成本"**：

| 已有 | 差距 |
|---|---|
| `build_run_summary` per-run 摘要 + 25 次内存 deque | 非 span 级 trace（无法定位某次工具调用参数错 / LLM 幻觉）；内存态、不持久、不可查询、无趋势 |
| `guardrails` 硬预算护栏（步数/LLM/工具/动作超限即终止） | 粗粒度——按调用次数计，不按 token 成本计；无实时归集 |
| pytest | 无 eval 集、无 LLM-judge |

## PoC 验证结论（文档级，2026-07-03）

**部分通**：框架能接，但 GeoLens 的栈（FastAPI async + `astream` + DeepSeek 经 `ChatOpenAI`）正好踩中 Langfuse 两个 confirmed bug。

- ✅ **能正常拿到**：工具调用 span、agent step span、per-step 延迟、嵌套子图 span。
- 🔴 **#13023（async 根 span 丢失）**：`LangchainCallbackHandler` 在 async/`astream` 下根 trace 只在进程退出时才出现 → **生产里永不可见**。Workaround：`start_as_current_observation` 显式包根 + 请求末尾 `langfuse.flush()`。
- 🔴 **#8025 / #8293（DeepSeek token 降级）**：`ChatOpenAI + 自定义 base_url` 走 callback 可能只产 span 不产 generation → **token/cost 全丢**，DeepSeek 被点名。Workaround：节点层从 `AIMessage.usage_metadata` 手动 `span.update(usage=...)` 兜底；若仍不行，Plan B 改 `langfuse.openai.OpenAI` 直包（代价大，丢 LangChain tool-calling 自动化）。
- 🟡 **#3491（handler 复用串 trace）**：`CallbackHandler` 必须每请求新建，不能提为模块级单例。

**净结论**：trace + 延迟稳；**成本——Smoke 实测（2026-07-03）已确认自动捕获**：DeepSeek 调用以 `GENERATION` 落库、usage（input/output token）自动记录，**#8025 未命中、无需手动兜底**；配 per-token 单价后即出成本。

## 接入配方（Step 1 落地用）

### 自托管 Langfuse（6 服务）
```bash
git clone https://github.com/langfuse/langfuse.git && cd langfuse
# 改 docker-compose.yml 里所有 # CHANGEME 密钥
docker compose up -d          # langfuse-web / worker / postgres / clickhouse / redis / minio
# 打开 http://localhost:3000，建项目，拿 PUBLIC_KEY / SECRET_KEY
```
OSS Apache-2.0、无 trace 量上限；官方 compose 无 HA/水平扩展（PoC 与小规模够用，上量迁 K8s）。

### Python 改动点
1. **`model/llm.py` `create_llm`**：给 `ChatOpenAI` 加 `model_name=config["model"]`（Langfuse 解析非原生模型名需要）。
2. **`langgraph_api/service.py` `stream_generator`（主接入）**：
   ```python
   from langfuse import get_client
   from langfuse.langchain import CallbackHandler
   from langfuse import propagate_attributes

   lf = get_client()
   handler = CallbackHandler()                      # 每请求新建（#3491）
   config = {"configurable": {...}, "callbacks": [handler], "metadata": {...}}
   with lf.start_as_current_observation(as_type="span", name="geolens-run") as root, \
        propagate_attributes(trace_name=f"run {thread_id}", session_id=thread_id, tags=["geolens"]):
       root.update(input={...})
       async for state in graph.astream(run_input, config, stream_mode="values"): ...
       root.update(output={...})
   lf.flush()                                        # 绕过 #13023
   ```
3. **节点层（`amap_node` / `coder_wrapper` 等）**：若 Step 0 显示 DeepSeek 不产 generation，从 `AIMessage.usage_metadata` 手动 `root.update(usage={"input":..,"output":..})`。
4. **Langfuse UI 配 DeepSeek 定价**：Project Settings → Models，`match_pattern` 用 `(?i)^deepseek-chat$`，填 input/output 单价（USD/1M tokens）。**只对新 trace 生效**，老 trace 不回溯。

### span 覆盖
| 粒度 | 能否捕获 | 接法 |
|---|---|---|
| LLM 调用（generation） | ⚠️ 需验 | `CallbackHandler` 自动产；DeepSeek 可能降级为 span（#8025），手动 usage 兜底 |
| 工具调用 | ✅ | `CallbackHandler` 自动产 |
| agent step（节点） | ✅ | `CallbackHandler` 自动产（节点 = runnable） |
| 根 trace | ⚠️ 需手动 | `start_as_current_observation` + `flush`（绕 #13023） |
| 嵌套子图 | ✅ | 共享 trace_id + `trace_context` |

## 实现路线

| 步骤 | 内容 | 闸门/产出 | 工时 |
|---|---|---|---|
| **Step 0｜smoke test（闸门）✅ 已通过（2026-07-03）** | 跑 `backend/scripts/smoke_langfuse.py` | ① trace 实时落库（#13023 workaround `start_as_current_observation`+`flush` 有效）② DeepSeek 以 **GENERATION** 落库、usage **自动捕获**（#8025 未命中）→ cost 走自动，无需手动兜底 | 1–2h |
| **Step 1｜Langfuse 接入（带 workaround）** | 按配方改 `create_llm` / `stream_generator` / 节点 usage 兜底 + 配定价 | trace + 成本 + 延迟上线 | ~1 天 |
| **Step 2｜eval 集** | 20–30 题 GIS 任务（POI/路径/数据加载/识别/缓冲）+ 二元 judge，脚本跑、改 prompt 前过 | 回归基线（独立于 Langfuse，不受 bug 影响） | ~1–1.5 天 |
| **Step 3｜简历更新** | Step 0 确认 cost 可靠后，可靠性 bullet 换 target 版（含或不含 cost） | 简历"落地后"口径 | 10 min |

## 故意不做（留"优秀"档）
judge 校准 Pearson r>0.7、CI 门控自动化、per-tool 成本（C_unified = c_token + Σ c_i·P_i）、spend alert、模型分层路由、软+硬双层预算、dashboard 定制、在线抽样 judge。

## 不动的部分
**硬预算护栏保留现状**——调研确认方向正确（与 arXiv Budget Tracker 论文一致：预算感知是降本前提，1/10 预算达成相当准确率、-31.3% 成本）。

## 简历落地（实现后）
"可靠性设计"那条可升成（**cost 半句取决于 Step 0**）：
> 硬预算护栏（步数/LLM/工具/动作超限强制终止）+ 超时；AsyncSqliteSaver checkpoint + interrupt/resume；接入 **Langfuse 自托管**做 per-agent / per-tool / per-LLM 的 **trace + token 成本 + 延迟可观测**；建 **N 题 GIS 回归 eval（LLM-judge）**作为改动验收基线。

Step 0 若确认 DeepSeek token 抓不到且兜底也失败 → 删 "token 成本"、保留 "trace + 延迟"，不硬写。

## 参考
- 调研全文：个人知识库 `Areas/Harness Engineering/Agent可靠性.md`
- Langfuse：[LangGraph cookbook](https://langfuse.com/guides/cookbook/example_langgraph_agents) · [LangChain 集成](https://langfuse.com/integrations/frameworks/langchain) · [token & cost tracking](https://langfuse.com/docs/observability/features/token-and-cost-tracking) · [docker-compose 自托管](https://langfuse.com/self-hosting/deployment/docker-compose)
- 关键 issue：[#13023 async 根 span 丢失](https://github.com/langfuse/langfuse/issues/13023) · [#8025 ChatOpenAI 只产 span](https://github.com/langfuse/langfuse/issues/8025) · [#8293 非 OpenAI LLM token 丢失](https://github.com/langfuse/langfuse/issues/8293) · [#3491 handler 复用串 trace](https://github.com/langfuse/langfuse/issues/3491)
- 方法论：[LangChain 评估框架](https://langchain.com/resources/llm-evaluation-framework) · [EvidentlyAI LLM-as-judge](https://www.evidentlyai.com/llm-guide/llm-as-a-judge) · [arXiv Budget Tracker](https://arxiv.org/html/2511.17006v1)
