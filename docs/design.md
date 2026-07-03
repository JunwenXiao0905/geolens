# GeoLens 设计文档

> 配套 [README](../README.zh-CN.md)。README 讲「是什么、怎么跑」，本文讲「为什么这么设计、踩过什么坑」。
> 目标读者：想读源码、做二次开发，或评估架构的人。

---

## 一、架构设计

### 1.1 多智能体图编排

后端是一张 LangGraph `StateGraph`——**带反馈边的确定性状态机**，而非自由协商的多智能体。节点与拓扑：

```
START → InteractionAgent ─(answer-only / 最终回复)→ END
              │ (executable_task)
              ▼
            Manager ─(按 task_type 路由)─┐
              ▲                          ├── AmapAgent  → ReviewerAmap  ──┐
              │                          └── CoderAgent → ReviewerCoder ─┘
              │                                   │
              └────────── REVISION / CONTINUE ────┘  （二者都回 Manager）
              │ (全部子任务完成)
              ▼
           Executor → InteractionAgent（最终措辞）→ END
```

- **InteractionAgent**：用户边界。判定意图（可执行任务 / 数据清单提问 / 需澄清 / 超范围），澄清时发候选卡片或追问，执行完成后负责最终面向用户的措辞。
- **Manager**：规划调度 + 结果收敛。把需求拆成子任务，按 `task_type` 路由到 subagent；收集 Reviewer 通过的结果，全部完成后交 Executor。
- **AmapAgent / CoderAgent**：领域执行者（高德 POI/路线、数据加载/目标识别）。
- **Reviewer**：Reflector。`CONTINUE` 放行、`REVISION` 返工，**二者都回到 Manager**（不是直接到 Executor），返工次数有上限防死循环。
- **Executor**：materializer。把审阅通过的结构化结果落成前端地图动作 + SSE 推送。

> 命名提醒：「Executor」是这张图里的 materializer 节点，与「Planner–Executor–Reflector」范式里的 Executor 角色同名但不同义——这里的"执行"指把结果物化成地图动作，subagent 才是范式意义上的 executor。

**控制流 vs LLM 判定的分离原则**：自由文本意图由 LLM 单次分类（InteractionAgent），但取消 / 确认 / 修订 / 卡片点击等**用户已显式表达的交互**走确定性分支，不交给 LLM 二次猜。这是可靠性基线——能确定的事绝不让模型决定。

引用：`backend/geolens/agents/graph/build.py`（图与边）、`.../interaction/agent.py`（控制流）、`.../interaction/interaction_understand.py`（意图分类 prompt）。

### 1.2 单源双容器部署

生产为**单源双容器**：nginx 只吐 SPA，所有 API 与地图数据反代到 FastAPI，浏览器全程同源、无 CORS。所有地图数据（预置 + 识别/POI 生成 + 用户上传）由 FastAPI 统一来源挂在 `/data/ai-webgis-agent/*`，避免 `web/public` 留副本造成数据漂移。开发态由 `web/vite.config.ts` 的 `server.proxy` 复刻同样的 rewrite。

### 1.3 多模型管理

- **推理 LLM**：`create_llm(agent_name)` 按 agent 角色（planner / manager / coder / reviewer…）给不同 temperature 配置，统一走 OpenAI 兼容端点。
- **重型视觉模型**（建筑提取 / 水体分割）在隔离的 GPU venv 中以**子进程**方式运行，主进程不加载 torch；VLM 默认走云端。每个 runtime 由编译产出的 `requirements.lock` 固定版本，保证可复现。

引用：`backend/geolens/model/llm.py`、`backend/geolens/capabilities/target_recognition/service.py`、`backend/runtimes/`。

---

## 二、关键设计决策（ADR 式）

**D1 — StateGraph 而非自由 multi-agent 协商。** 地理空间分析对「可审计、可复现、不乱花 token」要求高，确定性状态图 + Reviewer 反馈环比「agent 之间自由对话涌现行为」更可控。社区共识亦是「无聊的确定性工作流胜过自主 agent」。

**D2 — CoderAgent 物化快路径。** LLM 现场生成代码能力强但贵且不稳。高频已知任务（缓冲分析、目标识别）落成 materialized 快路径，免去每次重新生成；只有未预制需求才走生成链路。兼顾能力可扩展与成本/稳定。

**D3 — subprocess 隔离而非 Python 软沙箱。** CoderAgent 要执行 LLM 生成的 Python，安全边界必须硬。采用子进程 + 路径白名单（`trusted_write_roots`）+ 命令白名单（`ensure_command_allowed`）+ 超时，而非受限的 Python eval——这是行业推荐做法（Docker/subprocess 而非软沙箱）。

**D4 — 单一 MapAction 契约（Zod ↔ Pydantic）。** 前端 Zod 与后端 Pydantic 共同对齐一份 discriminatedUnion（共 12 类动作），Executor 只透传与 materialize，前端 Cesium 执行器消费同一 schema。契约只定义一次，避免手写校验腐化。

**D5 — FastAPI single-source。** 见 1.2，所有数据走 FastAPI 单一来源，杜绝双副本漂移。

---

## 三、难点与解法

### 难点 1：意图分类的 split-brain
**现象**：交互层意图判定曾裂成两层——Tier1 关键字规则产 `intent`、Tier2 LLM 只在 `executable_task` 跑产 `clarity`。数据/能力清单类提问（"有啥可以加载的"）被关键字漏匹配 → 漏进 `executable_task` → Manager → CoderAgent → 被 Reviewer 反复拒掉。曾打两块硬补丁（关键字短路、veto）补偿，但 veto 会误伤合法数据问题、且只是在补偿 prompt 的不足。

**解法**：折叠成 **LLM 单一实质分类器 + 确定性控制流**。把 prompt 重写为严格决策树 + 反例对照表（铁律：点名【具体对象+动作】→ 一律 clear，绝不判成数据问题）；删除关键字数据路径与 veto；取消/确认/修订/卡片点击等控制流保留确定性。落地后两个真实 bug 浮现并修复：① stale 的 `current_user_message` 被喂给 LLM（状态未在本轮刷新）；② dataset 卡片 `entry_id` 用纯内容哈希导致前端按 id 去重时复用旧卡片，后加入 `run_id` 修复。

引用：`.../interaction/interaction_understand.py`、`.../interaction/agent.py`。

### 难点 2：CoderAgent 的安全与自修复
LLM 生成代码跑在服务端，风险是逃逸与失控。
**解法**：① 生成代码以 aider editblock 格式产出，`apply_edit` 落入 `trusted_write_roots` 可信目录；② `execute_python_script` 在子进程运行，命令白名单 + 超时；③ 执行失败把 stderr 回灌 LLM 自修复重试，直至通过 Reviewer；④ 高频任务物化为快路径减少生成。

引用：`.../coder/agent.py`、`.../lib/guardrails.py`。

### 难点 3：成本与死循环
公开事故（某团队 4 个 agent 通过 A2A 协调，两个进入 ping-pong 死循环，跑 11 天无人发现、账单 \$47K）的核心教训：**告警 ≠ 强制**——可观测有、强制执行无。

**解法**：硬性预算护栏——对步数 / LLM 调用 / 工具调用 / 动作数设上限，超限即抛 `GuardrailFailure` **终止运行**（而非仅记录），叠加各 agent 的超时；Reviewer 返工次数也有上限。这些是强制阻断，不是可观测指标。

引用：`.../lib/guardrails.py`（`increment_guardrail_counter` / `run_with_timeout`）、`build.py`（各 wrapper 注入护栏）。

### 难点 4：前后端契约漂移
手写校验器容易和 schema 脱节，字段一改就漏。
**解法**：契约只在 Zod 定义一次（`web/src/lib/ai-webgis-agent/schemas.ts`），类型由 `z.infer` 推导；后端 Pydantic（`backend/geolens/schemas/action.py`）对齐。Executor 不自造结构，只透传。新增动作类型只需扩展 discriminatedUnion。

### 难点 5：坐标系（GCJ-02 → WGS-84）
高德 POI / 路线返回 GCJ-02 坐标，直接喂 Cesium（WGS-84）会偏移。
**解法**：渲染前按数据来源做 GCJ-02→WGS-84 转换，转换集中在执行器层按来源标记触发。

引用：`web/src/lib/ai-webgis-agent/cesium-executor.ts`。

### 难点 6：空间上下文注入
要把"用户当前看的范围"变成 agent 可用的输入，而不是让用户口述坐标。
**解法**：地图状态建模为 agent 上下文——前端每轮把视口 bounds 与选中 ROI 序列化进图状态，下游识别节点按 ROI 裁剪影像再跑模型；产出经 MapAction 回到同一画布。空间状态在人机之间双向流转。

引用：`.../capabilities/target_recognition/service.py`、`web/.../cesium-executor.ts`。

---

## 四、已知限制与后续

诚实记录差距（对照行业「Agent 生产就绪 9 关口」自评）：

- **Eval 缺失**：有 pytest 确定性测试，但无回归评估集。计划建 20–30 题 GIS 任务集 + LLM-as-judge + 人工标注，作为每次架构/prompt 改动的验收基线。这是把项目从「合格 demo」推向「标杆案例」的最高杠杆。
- **可观测性只有日志深度**：`build_run_summary` 产出 per-run 摘要（状态 / 任务数 / 工具调用 / 产出动作），但未接 OpenTelemetry / Langfuse，无 tool-call span trace 与 token/成本追踪。
- **无精确重复检测**：现有步数/调用上限能拦死循环，但无哈希账本做精确重复识别（\$47K 案例复现时只花 \$0.20 的那层）。
- **模型 provider 抽象未做**：`create_llm` 直连单一供应商，无切换/回退层。
- **SAM 水体识别间歇失败**：偶发"输出为空"，已在识别服务加 viewport/coverage 诊断日志，但未复现到失败样本，根因待定位。

> CoderAgent 代码执行沙箱的加固升级方案（subprocess → 加固 Docker）见 [security.md](./security.md)。
>
> 可靠性三件套（Eval / 可观测 / 成本）的及格线升级方案见 [reliability.md](./reliability.md)。
